"""Versioned, source-isolated SQLite row shards with legacy index read support.

New scans can freely add or change input files. A mutable lookup cache finds
completed shards; an audit records the exact shard hash and source namespace it
used. Creating a later shard never changes the bytes used by an earlier audit.
No filesystem immutable flags or editing restrictions are applied.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path


BACKEND = "sqlite-shard-v1"
APPLICATION_ID = 0x47495453
SHARD_MEMBERS = 256
SHARD_ROWS = 100_000
ROW_BATCH_BYTES = 4 * 1024**2
ROW_BATCH_ROWS = 2048
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_WINDOWS = os.name == "nt"


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _encoded_batches(records, key, number):
    """Bound the batch by payload as well as row count.

    A single valid oversized record stays intact, but cannot accumulate with
    thousands of other large records. Four bytes per Unicode code point is a
    conservative bound for its encoded content; include per-row overhead.
    """
    body, structural, count, size = [], [], 0, 0
    for row_no, values, evidence in records:
        payload, proof = encoded(values), encoded(evidence)
        weight = 4 * (len(payload) + len(proof)) + 256
        if count and (size + weight > ROW_BATCH_BYTES or count >= ROW_BATCH_ROWS):
            yield body, structural, count
            body, structural, count, size = [], [], 0, 0
        item = (key, number, row_no, payload, proof)
        role = evidence.get("row_role", "detail")
        if role != "detail":
            structural.append(item)
        if role == "detail" or role.startswith("ambiguous_"):
            body.append(item)
        count += 1
        size += weight
    if count:
        yield body, structural, count


def member_key(source_sha256, source_format, index_version):
    if not isinstance(source_sha256, str) or not _HEX.fullmatch(source_sha256):
        raise ValueError("Source index requires a valid source hash")
    if not isinstance(source_format, str) or not re.fullmatch(r"\.[a-z0-9]+", source_format):
        raise ValueError("Source index requires its actual source format")
    if not isinstance(index_version, str) or not index_version:
        raise ValueError("Source index requires an extraction version")
    return hashlib.sha256(encoded([source_sha256, source_format, index_version]).encode()).hexdigest()


def content_digest(path):
    """Hash retained cache bytes, allowing a brief Windows publication overlap.

    The CRT reports a conflicting rename handle as EACCES, sometimes without a
    winerror. Retry only that Windows read denial, for at most one second. A
    persistent denial still fails; every successful attempt hashes all bytes.
    Original source reads and extraction errors do not use this retry.
    """
    deadline = time.monotonic() + 1.0 if _WINDOWS else 0.
    delay = .01
    while True:
        try:
            with Path(path).open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").hexdigest()
        except PermissionError as error:
            if (not _WINDOWS or error.errno != errno.EACCES
                    or getattr(error, "winerror", None) not in {None, 5, 32, 33}):
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(.1, delay * 2)


def _regular(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Source index is not a regular local file")
    return path


def publish_content(staged, target, digest):
    """Publish a checked content file, accepting only an identical race winner.

    Windows cannot replace a destination while another scan reads it. Two
    successful scans may nevertheless publish exactly the same hash-named file.
    Windows rename refuses an existing destination, so an absence-check race
    cannot replace bytes another scan has already opened. Check the winner's
    regular-file type and full digest; arbitrary access errors are not hits.
    """
    staged, target = Path(staged), Path(target)

    def checked_existing():
        if content_digest(_regular(target)) != digest:
            raise ValueError("Concurrent source cache publication differs from its expected content hash")

    if target.exists() or target.is_symlink():
        checked_existing()
        return
    try:
        if _WINDOWS:
            os.rename(staged, target)
        else:
            os.replace(staged, target)
    except OSError:
        if not target.exists() and not target.is_symlink():
            raise
        checked_existing()


def _sqlite_read(path):
    path = _regular(path)
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    connection.execute("PRAGMA query_only=ON")
    connection.execute("PRAGMA trusted_schema=OFF")
    return connection


def _validate_shard(connection):
    if connection.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
        raise ValueError("Source row-store identity is invalid")
    if connection.execute("PRAGMA user_version").fetchone()[0] != 1:
        raise ValueError("Source row-store schema is unsupported")
    objects = connection.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    tables = {name for kind, name in objects if kind == "table"}
    if tables != {"members", "catalog", "records", "structural"} or any(
        kind not in {"table", "index"} for kind, _ in objects
    ):
        raise ValueError("Source row-store contains an unexpected schema object")


def _member_catalog(connection, key, source_sha256, source_format, index_version):
    expected = member_key(source_sha256, source_format, index_version)
    if key != expected:
        raise ValueError("Source row-store namespace differs from its source hash, format or extraction version")
    row = connection.execute(
        "SELECT source_sha256,format,index_version FROM members WHERE member_key=?", (key,)
    ).fetchall()
    if row != [(source_sha256, source_format, index_version)]:
        raise ValueError("Source row-store lacks the exact source member")
    records = connection.execute(
        "SELECT table_no,details FROM catalog WHERE member_key=? ORDER BY table_no", (key,)
    ).fetchall()
    return [(number, json.loads(details)) for number, details in records]


def _table_namespace(table):
    key = table.get("index_member")
    source_format = table.get("detected_format", Path(table["path"]).suffix.lower())
    version = table.get("index_version")
    if key != member_key(table["sha256"], source_format, version):
        raise ValueError("Source table has a mismatched row-store member")
    return key, table["sha256"], source_format, version


@contextmanager
def _open_table(table):
    path = _regular(table["data_path"])
    with path.open("rb") as stream:
        signature = stream.read(16)
    backend = table.get("index_backend")
    if backend == BACKEND:
        if signature != b"SQLite format 3\x00":
            raise ValueError("Source row-store bytes do not match the declared backend")
        connection = _sqlite_read(path)
        try:
            _validate_shard(connection)
            _member_catalog(connection, *_table_namespace(table))
            yield connection, table["index_member"]
        finally:
            connection.close()
    elif backend is None and "index_member" not in table and "index_version" not in table:
        # A new SQLite shard cannot silently downgrade to a legacy reader if its
        # namespace/backend fields are removed from an inventory.
        if signature[8:12] != b"DUCK":
            raise ValueError("Legacy source row-store bytes are not a DuckDB index")
        try:
            import duckdb
        except ImportError as exc:
            raise RuntimeError("Reading this historical audit requires its legacy DuckDB index reader") from exc
        connection = duckdb.connect(str(path), read_only=True, config={"threads": 1})
        try:
            yield connection, None
        finally:
            connection.close()
    else:
        raise ValueError("Source row-store backend or namespace declaration is unsupported")


def read_catalog(table):
    with _open_table(table) as (connection, key):
        if key is None:
            rows = connection.execute("SELECT table_no,details FROM catalog ORDER BY table_no").fetchall()
        else:
            rows = connection.execute(
                "SELECT table_no,details FROM catalog WHERE member_key=? ORDER BY table_no", (key,)
            ).fetchall()
        return [(number, json.loads(details)) for number, details in rows]


def iter_rows(table, relation):
    if relation not in {"records", "structural"}:
        raise ValueError("Unknown source row relation")
    if type(table.get("table_no")) is not int or table["table_no"] < 0:
        raise ValueError("Source table ordinal is invalid")
    with _open_table(table) as (connection, key):
        if key is None:
            cursor = connection.execute(
                f"SELECT row_no,payload,location FROM {relation} WHERE table_no=? ORDER BY row_no",
                [table["table_no"]],
            )
        else:
            cursor = connection.execute(
                f"SELECT row_no,payload,location FROM {relation} WHERE member_key=? AND table_no=? ORDER BY row_no",
                (key, table["table_no"]),
            )
        while batch := cursor.fetchmany(2048):
            yield from batch


@dataclass
class Descriptor:
    key: str
    source_sha256: str
    source_format: str
    index_version: str
    details: list
    path: str | None = None
    digest: str | None = None
    bindings: list = field(default_factory=list)

    def bind(self, table):
        table.update(index_backend=BACKEND, index_member=self.key, index_version=self.index_version)
        if self.path is None:
            self.bindings.append(table)
        else:
            table.update(data_path=self.path, index_sha256=self.digest)

    def complete(self, path, digest):
        self.path, self.digest = str(path), digest
        for table in self.bindings:
            table.update(data_path=self.path, index_sha256=digest)
        self.bindings.clear()


class ShardWriter:
    """Publish completed shards before updating a reconstructible lookup cache."""

    def __init__(self, cache, index_version, *, max_members=SHARD_MEMBERS, max_rows=SHARD_ROWS):
        if any(type(value) is not int or value <= 0 for value in (max_members, max_rows)):
            raise ValueError("Source row-store batch sizes must be positive integers")
        self.cache, self.index_version = Path(cache), index_version
        self.shards = self.cache / "shards"
        if self.shards.is_symlink():
            raise ValueError("Source row-store directory is not a regular local directory")
        self.shards.mkdir(parents=True, exist_ok=True)
        lookup_path = self.cache / "source-index-locations.sqlite3"
        if lookup_path.is_symlink():
            raise ValueError("Source lookup cache is not a regular local file")
        self.lookup = sqlite3.connect(lookup_path, timeout=30, isolation_level=None)
        self.lookup.execute("PRAGMA trusted_schema=OFF")
        self.lookup.execute("""CREATE TABLE IF NOT EXISTS locations(
            member_key TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL, format TEXT NOT NULL,
            index_version TEXT NOT NULL, shard TEXT NOT NULL, digest TEXT NOT NULL)""")
        self.max_members, self.max_rows = max_members, max_rows
        self.connection = self.temporary = self.staged = None
        self.pending = {}
        self.rows = 0
        self.checked = OrderedDict()
        self.failure = None

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        try:
            if kind is None:
                self.flush()
        finally:
            if self.connection is not None:
                self.connection.close()
            if self.temporary is not None:
                self.temporary.cleanup()
            self.lookup.close()

    def _checked_file(self, path, digest):
        path = _regular(path)
        info = path.stat()
        stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        previous = self.checked.get(str(path))
        if previous != (digest, stamp):
            if content_digest(path) != digest:
                raise ValueError("Cached source shard failed its recorded hash")
            self.checked[str(path)] = (digest, stamp)
            self.checked.move_to_end(str(path))
            if len(self.checked) > 256:
                self.checked.popitem(last=False)

    def find(self, source_sha256, source_format):
        key = member_key(source_sha256, source_format, self.index_version)
        if key in self.pending:
            return self.pending[key]
        row = self.lookup.execute(
            "SELECT source_sha256,format,index_version,shard,digest FROM locations WHERE member_key=?", (key,)
        ).fetchone()
        if row is None:
            return None
        sha, fmt, version, name, digest = row
        if (sha, fmt, version) != (source_sha256, source_format, self.index_version):
            raise ValueError("Cached source member identity changed")
        if not isinstance(digest, str) or not _HEX.fullmatch(digest) or name != digest + ".sqlite3":
            raise ValueError("Cached source shard path is invalid")
        path = self.shards / name
        self._checked_file(path, digest)
        connection = _sqlite_read(path)
        try:
            _validate_shard(connection)
            details = _member_catalog(connection, key, sha, fmt, version)
        finally:
            connection.close()
        return Descriptor(key, sha, fmt, version, details, str(path), digest)

    def _begin(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="source-stage-", dir=self.cache)
        self.staged = Path(self.temporary.name) / "rows.sqlite3"
        self.connection = sqlite3.connect(self.staged)
        db = self.connection
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.execute("PRAGMA user_version=1")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("""CREATE TABLE members(member_key TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL,
            format TEXT NOT NULL, index_version TEXT NOT NULL)""")
        db.execute("""CREATE TABLE catalog(member_key TEXT NOT NULL, table_no INTEGER NOT NULL,
            details TEXT NOT NULL, PRIMARY KEY(member_key,table_no))""")
        for relation in ("records", "structural"):
            db.execute(f"""CREATE TABLE {relation}(member_key TEXT NOT NULL,table_no INTEGER NOT NULL,
                row_no INTEGER NOT NULL,payload TEXT NOT NULL,location TEXT NOT NULL)""")
            db.execute(f"CREATE INDEX {relation}_member ON {relation}(member_key,table_no,row_no)")
        db.commit()
        db.execute("BEGIN")

    def add(self, source_sha256, source_format, tables):
        if self.failure is not None:
            raise RuntimeError("Source row-store publication previously failed") from self.failure
        key = member_key(source_sha256, source_format, self.index_version)
        if key in self.pending:
            return self.pending[key]
        if self.connection is None:
            self._begin()
        db = self.connection
        details, added_rows = [], 0
        db.execute("SAVEPOINT source_member")
        try:
            db.execute("INSERT INTO members VALUES(?,?,?,?)", (key, source_sha256, source_format, self.index_version))
            for number, (sheet, columns, metadata, records) in enumerate(tables):
                count = 0
                for body, structural, physical_count in _encoded_batches(records, key, number):
                    for relation, batch in (("records", body), ("structural", structural)):
                        if batch:
                            db.executemany(f"INSERT INTO {relation} VALUES(?,?,?,?,?)", batch)
                    count += len(body)
                    added_rows += physical_count
                if len(columns) != len(set(columns)):
                    raise ValueError("Ambiguous column names")
                description = {"sheet": sheet, "columns": columns, "metadata": metadata, "row_count": count}
                db.execute("INSERT INTO catalog VALUES(?,?,?)", (key, number, encoded(description)))
                details.append((number, description))
            db.execute("RELEASE source_member")
        except BaseException:
            db.execute("ROLLBACK TO source_member")
            db.execute("RELEASE source_member")
            raise
        descriptor = Descriptor(key, source_sha256, source_format, self.index_version, details)
        self.pending[key] = descriptor
        self.rows += added_rows
        if len(self.pending) >= self.max_members or self.rows >= self.max_rows:
            self.flush()
        return descriptor

    def flush(self):
        if self.failure is not None:
            raise RuntimeError("Source row-store publication failed; no complete inventory is available") from self.failure
        if self.connection is None:
            return
        if not self.pending:
            self.connection.close()
            self.connection = None
            self.temporary.cleanup()
            self.temporary = self.staged = None
            return
        try:
            self.connection.commit()
            self.connection.close()
            self.connection = None
            digest = content_digest(self.staged)
            target = self.shards / (digest + ".sqlite3")
            publish_content(self.staged, target, digest)
            rows = [(entry.key, entry.source_sha256, entry.source_format, entry.index_version, target.name, digest)
                    for entry in self.pending.values()]
            self.lookup.execute("BEGIN IMMEDIATE")
            try:
                self.lookup.executemany("INSERT OR REPLACE INTO locations VALUES(?,?,?,?,?,?)", rows)
                self.lookup.execute("COMMIT")
            except BaseException:
                self.lookup.execute("ROLLBACK")
                raise
            for entry in self.pending.values():
                entry.complete(target, digest)
            self.pending.clear()
            self.rows = 0
            self.temporary.cleanup()
            self.temporary = self.staged = None
        except BaseException as exc:
            self.failure = exc
            raise
