"""Bounded archive evidence, with no extraction to archive-supplied paths.

Archives remain immutable evidence. Members are streamed to content-addressed
snapshots; a separate reconstruction checks every member before financial reuse.
Only the packaged, hash-checked UnRAR decoder can handle compressed RAR data.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import struct
import subprocess
import tarfile
import tempfile
import threading
import time
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .source_store import publish_content

ARCHIVE_CONTRACT = 1
ARCHIVE_SUFFIXES = (".zip", ".rar", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")
LIMITS = {"members": 100_000, "expanded_bytes": 8 * 1024**3, "member_bytes": 2 * 1024**3,
          "metadata_bytes": 32 * 1024**2, "depth": 4, "ratio": 10_000, "seconds": 300,
          "disk_reserve": 512 * 1024**2}


class ArchiveEvidenceError(ValueError):
    """The archive cannot establish a complete, safe source population."""


def archive_format(name):
    name = str(name).lower()
    return next((suffix for suffix in ARCHIVE_SUFFIXES if name.endswith(suffix)), None)


@dataclass
class ArchiveBudget:
    limits: dict = field(default_factory=lambda: dict(LIMITS))
    members: int = 0
    expanded: int = 0
    metadata: int = 0
    started: float = field(default_factory=time.monotonic)
    _decoder_finished: float | None = field(default=None, init=False)

    @contextmanager
    def decoding(self):
        """Charge all archive decoding, including failed attempts, to one clock.

        A caller must consume and close the complete decoder in this window.
        Between windows no stream is open. Workbook parsing and row indexing
        remain subject to the separate end-to-end audit deadline.
        """
        if self._decoder_finished is not None:
            self.started += time.monotonic() - self._decoder_finished
        try:
            self.check_time()
            yield
            self.check_time()
        finally:
            self._decoder_finished = time.monotonic()

    def check_time(self):
        if time.monotonic() - self.started > self.limits["seconds"]:
            raise ArchiveEvidenceError("Archive processing reached its time limit; the population is incomplete")

    def admit(self, name, size, compressed=None):
        self.check_time()
        self.members += 1
        self.metadata += len(name.encode("utf-8")) + 256
        self.expanded += size
        if (self.members > self.limits["members"] or self.metadata > self.limits["metadata_bytes"]
                or not 0 <= size <= self.limits["member_bytes"] or self.expanded > self.limits["expanded_bytes"]):
            raise ArchiveEvidenceError("Archive exceeds the retained member, metadata or expanded-size budget")
        if compressed is not None and size > max(1, compressed) * self.limits["ratio"]:
            raise ArchiveEvidenceError("Archive member exceeds the allowed expansion ratio")


def checked_name(name, seen, *, directory=False):
    if not isinstance(name, str) or not name or len(name.encode("utf-8")) > 4096:
        raise ArchiveEvidenceError("Archive member has an invalid or oversized name")
    # Backslashes, drives, ADS, NUL, controls and wildcards have conflicting
    # meanings on Windows and native decoders. No archive name becomes a path.
    if any(ord(c) < 32 or ord(c) == 127 for c in name) or any(c in name for c in "\\:*?[]"):
        raise ArchiveEvidenceError("Archive member contains an unsafe path or wildcard")
    normalized = name[:-1] if directory and name.endswith("/") else name
    parts = normalized.split("/")
    if (name.startswith(("/", "@")) or any(p in {"", ".", ".."} or p.endswith((".", " ")) for p in parts)
            or PurePosixPath(normalized).is_absolute()):
        raise ArchiveEvidenceError("Archive member path is not a relative, unambiguous name")
    identity = normalized.casefold()
    if identity in seen:
        raise ArchiveEvidenceError("Archive repeats or case-collides a member name")
    seen.add(identity)
    return normalized


def _zip_preflight(path, budget):
    """Bound central-directory allocation before ZipFile constructs its list."""
    size = path.stat().st_size
    with path.open("rb") as source:
        source.seek(max(0, size - 65557))
        tail = source.read(65557)
        offset = tail.rfind(b"PK\x05\x06")
        if offset < 0 or len(tail) - offset < 22:
            raise ArchiveEvidenceError("ZIP has no complete end directory")
        _, disk, directory_disk, local_count, count, directory_bytes, directory_offset, comment = struct.unpack_from("<4s4H2LH", tail, offset)
        if offset + 22 + comment != len(tail) or disk or directory_disk or local_count != count:
            raise ArchiveEvidenceError("Split or trailing-data ZIP archives are not admitted")
        end_position = size - len(tail) + offset
        if count == 65535 or directory_bytes == 0xffffffff or directory_offset == 0xffffffff:
            if end_position < 20:
                raise ArchiveEvidenceError("ZIP64 directory locator is missing")
            source.seek(end_position - 20)
            locator = source.read(20)
            magic, disk, position, disks = struct.unpack("<4sLQL", locator)
            if magic != b"PK\x06\x07" or disk or disks != 1 or position > end_position - 56:
                raise ArchiveEvidenceError("ZIP64 directory locator is invalid")
            source.seek(position)
            record = source.read(56)
            if len(record) != 56:
                raise ArchiveEvidenceError("ZIP64 directory is incomplete")
            magic, record_size, _, _, disk, directory_disk, local_count, count, directory_bytes, directory_offset = struct.unpack("<4sQ2H2L4Q", record)
            if (magic != b"PK\x06\x06" or record_size < 44 or record_size > budget.limits["metadata_bytes"]
                    or disk or directory_disk or local_count != count):
                raise ArchiveEvidenceError("ZIP64 directory is invalid or split")
        if (count > budget.limits["members"] - budget.members or directory_bytes > budget.limits["metadata_bytes"]
                or directory_offset + directory_bytes > end_position):
            raise ArchiveEvidenceError("ZIP central directory exceeds the allowed bounds")


def packaged_rar_decoder():
    directory = Path(__file__).resolve().parents[1] / "tools"
    manifest_path = directory / "decoder.json"
    executable = directory / ("unrar.exe" if os.name == "nt" else "unrar")
    if manifest_path.is_symlink() or executable.is_symlink() or not manifest_path.is_file() or not executable.is_file():
        raise ArchiveEvidenceError("The private RAR decoder is unavailable; repair this installation to read RAR evidence")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    with executable.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if manifest.get("schema_version") != 1 or manifest.get("binary_sha256") != digest:
        raise ArchiveEvidenceError("The private RAR decoder failed its installation integrity check")
    return executable


@contextmanager
def _rar_stream(path, name, budget):
    # stdout only, configuration and @file expansion disabled; no extract command.
    command = [str(packaged_rar_decoder()), "p", "-inul", "-cfg-", "-@-", "-p-", "-limm256m",
               "-limt300", "--", str(path), name.replace("/", os.sep)]
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    remaining = max(.01, budget.limits["seconds"] - (time.monotonic() - budget.started))
    def stop():
        try:
            process.kill()
        except ProcessLookupError:
            pass
    timer = threading.Timer(remaining, stop)
    timer.daemon = True
    timer.start()
    try:
        yield process.stdout
        code = process.wait(timeout=max(.01, remaining))
        if code:
            raise ArchiveEvidenceError("RAR decompression or CRC verification failed within the resource limits")
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
        process.stdout.close()
        process.wait()


class _RarMember:
    """Bind the selected decoder output to the header we actually enumerated."""

    def __init__(self, stream, crc):
        self.stream, self.expected, self.crc = stream, crc, 0

    def read(self, size=-1):
        data = self.stream.read(size)
        self.crc = zlib.crc32(data, self.crc)
        if not data and self.expected is not None and self.crc != self.expected:
            raise ArchiveEvidenceError("RAR data does not match the selected member. Check the archive or select its extracted folder alone.")
        return data


class _HeaderReader:
    def __init__(self, stream, budget):
        self.stream, self.budget, self.read_bytes = stream, budget, 0

    def read(self, size=-1):
        self.budget.check_time()
        if size < 0 or size > self.budget.limits["metadata_bytes"]:
            raise ArchiveEvidenceError("RAR metadata exceeds its bounded reader")
        self.read_bytes += size
        if self.read_bytes > self.budget.limits["metadata_bytes"]:
            raise ArchiveEvidenceError("RAR metadata exceeds its aggregate budget")
        return self.stream.read(size)

    def seek(self, *args):
        return self.stream.seek(*args)

    def tell(self):
        return self.stream.tell()


def members(path, fmt, budget, depth=0):
    """Yield (safe name, declared size, stream-or-None), in stored order."""
    path = Path(path)
    if depth >= budget.limits["depth"]:
        raise ArchiveEvidenceError("Nested archive depth exceeds the permitted limit")
    seen = set()
    if fmt == ".zip":
        _zip_preflight(path, budget)
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                directory = item.is_dir()
                name = checked_name(item.orig_filename, seen, directory=directory)
                if item.orig_filename != item.filename or item.flag_bits & 1:
                    raise ArchiveEvidenceError("Encrypted or malformed ZIP members require an explicit readable export")
                mode = item.external_attr >> 16
                if stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR} or bool(stat.S_ISDIR(mode)) and not directory:
                    raise ArchiveEvidenceError("ZIP links and special files are not source members")
                budget.admit(name, item.file_size, item.compress_size)
                if directory:
                    if item.file_size:
                        raise ArchiveEvidenceError("Archive directory contains unexpected data")
                    yield name, 0, None
                else:
                    with archive.open(item) as stream:
                        yield name, item.file_size, stream
    elif fmt == ".rar":
        import rarfile
        header_count, last = 0, None

        def inspect(item):
            nonlocal header_count, last
            header_count += 1
            budget.check_time()
            if header_count > budget.limits["members"] + 128:
                raise ArchiveEvidenceError("RAR header count exceeds its bound")
            if ((item.type == rarfile.RAR_BLOCK_MAIN and item.flags & rarfile.RAR_MAIN_VOLUME)
                    or (item.type == rarfile.RAR_BLOCK_FILE and item.flags & (rarfile.RAR_FILE_SPLIT_BEFORE | rarfile.RAR_FILE_SPLIT_AFTER))
                    or (item.type == rarfile.RAR_BLOCK_ENDARC and item.flags & rarfile.RAR_ENDARC_NEXT_VOLUME)):
                raise ArchiveEvidenceError("Split RAR volumes must be exported as a complete single archive")
            last = item

        with path.open("rb") as binary:
            signature = binary.read(8)
            if not (signature.startswith(b"Rar!\x1a\x07\x00") or signature == b"Rar!\x1a\x07\x01\x00"):
                raise ArchiveEvidenceError("Only ordinary RAR3/RAR5 evidence archives are supported")
            binary.seek(0)
            with rarfile.RarFile(_HeaderReader(binary, budget), errors="strict", info_callback=inspect) as archive:
                if archive.needs_password():
                    raise ArchiveEvidenceError("Password-protected RAR evidence needs a readable local export")
                if last is None or last.type != rarfile.RAR_BLOCK_ENDARC or last.data_offset + last.add_size != path.stat().st_size:
                    raise ArchiveEvidenceError("RAR has missing headers or an unaccounted trailing population")
                for item in archive.infolist():
                    directory = item.is_dir()
                    name = checked_name(item.filename, seen, directory=directory)
                    if item.is_symlink() or getattr(item, "file_redir", None) or (not directory and not item.is_file()):
                        raise ArchiveEvidenceError("RAR links and special files are not source members")
                    budget.admit(name, item.file_size, item.compress_size)
                    if directory:
                        if item.file_size:
                            raise ArchiveEvidenceError("Archive directory contains unexpected data")
                        yield name, 0, None
                    else:
                        with _rar_stream(path, name, budget) as stream:
                            yield name, item.file_size, _RarMember(stream, item.CRC)
    else:
        # Bound extension records before tarfile reads their complete payload.
        class BoundedTarInfo(tarfile.TarInfo):
            @classmethod
            def fromtarfile(cls, archive):
                budget.check_time()
                buf = archive.fileobj.read(tarfile.BLOCKSIZE)
                item = cls.frombuf(buf, archive.encoding, archive.errors)
                item.offset = archive.fileobj.tell() - tarfile.BLOCKSIZE
                if item.size > budget.limits["member_bytes"]:
                    raise ArchiveEvidenceError("TAR declared member exceeds the allowed size")
                if item.type in {tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK}:
                    budget.metadata += item.size
                    if item.size > 1024**2 or budget.metadata > budget.limits["metadata_bytes"]:
                        raise ArchiveEvidenceError("TAR extended metadata exceeds the allowed size")
                return item._proc_member(archive)

        with tarfile.open(path, "r:*", tarinfo=BoundedTarInfo) as archive:
            for item in archive:
                directory = item.isdir()
                name = checked_name(item.name, seen, directory=directory)
                if not (directory or item.isreg()) or item.issparse():
                    raise ArchiveEvidenceError("TAR links, devices and sparse members are not admitted")
                budget.admit(name, item.size)
                if directory:
                    if item.size:
                        raise ArchiveEvidenceError("Archive directory contains unexpected data")
                    yield name, 0, None
                else:
                    with archive.extractfile(item) as stream:
                        yield name, item.size, stream
            # tarfile stops at its first zero block. A concatenated archive or
            # hidden trailing member must not disappear from population review.
            padding = 0
            while True:
                budget.check_time()
                remainder = archive.fileobj.read(1024**2)
                if not remainder:
                    break
                padding += len(remainder)
                if any(remainder) or padding > budget.limits["metadata_bytes"]:
                    raise ArchiveEvidenceError("TAR contains unaccounted trailing data or excessive padding")


def retain_member(stream, size, budget, cache=None):
    """Read every byte, with exact size and CRC/decoder completion, then publish."""
    digest, total, staged, temporary = hashlib.sha256(), 0, None, None
    if cache is not None:
        cache = Path(cache)
        if shutil.disk_usage(cache).free < size + budget.limits["disk_reserve"]:
            raise ArchiveEvidenceError("Not enough private evidence storage to retain the archive member")
        staged = tempfile.NamedTemporaryFile(dir=cache, delete=False)
        temporary = Path(staged.name)
    try:
        while True:
            budget.check_time()
            chunk = stream.read(min(1024**2, max(1, size - total + 1)))
            if not chunk:
                break
            total += len(chunk)
            if total > size:
                raise ArchiveEvidenceError("Archive member exceeded its declared size")
            digest.update(chunk)
            if staged is not None:
                staged.write(chunk)
        if total != size:
            raise ArchiveEvidenceError("Archive member ended before its declared size")
        sha = digest.hexdigest()
        target = None
        if staged is not None:
            staged.close()
            target = cache / (sha + ".source")
            publish_content(temporary, target, sha)
        return sha, target
    finally:
        if staged is not None:
            staged.close()
            temporary.unlink(missing_ok=True)


def _mirror_paths(parent):
    """Only an archive's own sibling folder is eligible, never equal bytes elsewhere."""
    path = parent["path"]
    stem = path[:-len(archive_format(path))]
    folder = stem.rpartition("/")[2]
    members = [m for m in parent["archive_members"] if not m["directory"]]
    if not folder or not members or parent.get("archive_parent") or any(archive_format(m["name"]) for m in members):
        return {}
    prefix = stem + "/"
    if all(m["name"].startswith(folder + "/") for m in members):
        prefix = stem[:-len(folder)]
    return {m["name"]: prefix + m["name"] for m in members}


def reconcile_mirrors(files, tables, errors, emit=None):
    """Collapse *representations* only after full decode and physical indexing.

    The archive remains committed and is decoded again on verification. A
    part-extracted or edited copy makes the population ambiguous, not additive.
    """
    entries = {item["path"]: item for item in files}
    remove = set()
    for parent in files:
        if parent["status"] != "archive":
            continue
        paths = _mirror_paths(parent)
        if not any(path in entries for path in paths.values()):
            continue
        children = {name: parent["path"] + "!/" + name for name in paths}
        if not all(path in entries and not entries[path].get("archive_parent")
                   and entries[path]["sha256"] == entries[children[name]]["sha256"]
                   and entries[path]["status"] == entries[children[name]]["status"]
                   and entries[path]["status"] in {"indexed", "text_only", "non_source"}
                   for name, path in paths.items()):
            message = "The archive and its extracted folder differ. Choose just one complete copy and start a new audit."
            parent.update(status="processing_failure", error=message, archive_members=[])
            errors.append({"path": parent["path"], "category": parent["status"], "message": message})
        else:
            parent["extracted_copy"] = True
            message = f"Checked {len(paths)} identical files in the archive and folder. Counting each file once."
        remove.update(children.values())
        if emit:
            emit({"message": message, "path": parent["path"], "status": parent["status"]})
    if remove:
        for collection in (files, tables, errors):
            collection[:] = [item for item in collection if item["path"] not in remove]


def verify_membership(inventory, *, require_current_reader=False):
    """Reconstruct archive member bytes and membership, independently of indexes."""
    entries = {item["path"]: item for item in inventory["files"]}
    archives = [item for item in entries.values() if item.get("archive_contract") == ARCHIVE_CONTRACT]
    if not archives and not any(item.get("archive_parent") for item in entries.values()):
        return
    if inventory.get("archive_contract") != ARCHIVE_CONTRACT:
        raise ArchiveEvidenceError("Archived source population is missing its versioned contract")
    budget = ArchiveBudget()
    declared_children = set()
    for parent in archives:
        expected = parent.get("archive_members", [])
        if parent.get("status") != "archive":
            if expected:
                raise ArchiveEvidenceError("An incomplete archive retained unproved member identities")
            continue
        mirror = _mirror_paths(parent)
        if parent.get("extracted_copy"):
            if not mirror:
                raise ArchiveEvidenceError("Archive has no eligible extracted copy")
        elif require_current_reader and any(path in entries for path in mirror.values()):
            raise ArchiveEvidenceError("Archive and folder may be counted twice. Start a new audit to compare them.")
        actual = []
        for name, size, stream in members(parent["snapshot_path"], archive_format(parent["path"]), budget, parent.get("archive_depth", 0)):
            identity = {"name": name, "bytes": size, "directory": stream is None}
            if stream is not None:
                sha, _ = retain_member(stream, size, budget)
                identity["sha256"] = sha
                if parent.get("extracted_copy"):
                    child = entries.get(mirror.get(name))
                    if not child or child.get("archive_parent") or child.get("sha256") != sha:
                        raise ArchiveEvidenceError("Archive member differs from the declared extracted copy")
                else:
                    logical = parent["path"] + "!/" + name
                    child = entries.get(logical)
                    if (not child or child.get("sha256") != sha or child.get("archive_parent") != parent["path"]
                            or child.get("archive_parent_sha256") != parent["sha256"]):
                        raise ArchiveEvidenceError("Archive member bytes or ancestry differ from the retained population")
                    declared_children.add(logical)
            actual.append(identity)
        if actual != expected:
            raise ArchiveEvidenceError("Archive lost, added or changed a declared member")
    if declared_children != {key for key, entry in entries.items() if entry.get("archive_parent")}:
        raise ArchiveEvidenceError("Archived source population contains an undeclared member")
