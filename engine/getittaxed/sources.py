"""Content-addressed, local evidence snapshots and a read-only DuckDB row catalog."""

import csv
import datetime as dt
import hashlib
import io
import itertools
import json
import os
import posixpath
import shutil
import stat
import tempfile
import zipfile
from collections import OrderedDict
from pathlib import Path

import duckdb
from lxml import etree as ET
from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel

from . import workbooks as wb
from .source_grid import grid_tables as _grid_tables

INDEX_VERSION = "v10"
FORMATS = {
    ".xlsx",
    ".xlsm",
    ".xltx",
    ".xltm",
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".ndjson",
    ".txt",
    ".pdf",
    ".docx",
    ".ods",
    ".xml",
}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def inventory_fingerprint(files, errors, index_version=None):
    """The versioned wire commitment without a second million-entry JSON copy."""
    digest = hashlib.sha256()
    digest.update(b"[")
    if index_version is not None:
        digest.update((encoded(index_version) + ",").encode())
    digest.update(b"[")
    for i, entry in enumerate(files):
        if i:
            digest.update(b",")
        digest.update(encoded([entry["path"], entry.get("sha256"), entry["status"]]).encode())
    digest.update(b"],")
    digest.update(encoded(errors).encode())
    digest.update(b"]")
    return digest.hexdigest()


def _exists(value):
    return value is not None and value != ""


def _csv_delimiter(sample):
    first = sample.splitlines()[0] if sample else ""
    if first.startswith("sep=") and len(first) == 5 and first[-1] in ",;\t|":
        return first[-1]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    # Export titles do not share the report body's column count. Infer from an
    # actual textual heading and consistent body, preserving the title as a row.
    # In particular, commas in semicolon-delimited decimal amounts are values.
    candidates = []
    for delimiter in ",;\t|":
        try:
            rows = list(csv.reader(io.StringIO(sample), delimiter=delimiter, strict=True))
        except csv.Error:
            continue
        for i, row in enumerate(rows):
            present = [v for v in row if v]
            if len(present) < 2:
                continue
            if all(any(character.isalpha() for character in value) for value in present):
                following = [value for value in rows[i + 1:] if any(value)]
                if not following or any(len(value) == len(row) for value in following):
                    candidates.append(delimiter)
            break
    if len(candidates) > 1:
        raise ValueError("CSV delimiter is ambiguous. Supply an explicit sep= delimiter directive in the export.")
    return candidates[0] if candidates else ","


def _csv_tables(path, fmt):
    with open(path, "rb") as binary:
        prefix = binary.read(4)
    encoding = (
        "utf-32" if prefix.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"))
        else "utf-16" if prefix.startswith((b"\xff\xfe", b"\xfe\xff"))
        else "utf-8-sig"
    )
    with open(path, "r", encoding=encoding, newline="") as source:
        sample = source.read(65536)
        source.seek(0)
        delimiter = "\t" if fmt == ".tsv" else _csv_delimiter(sample)
        reader = csv.reader(
            source, delimiter=delimiter, strict=True
        )

        def rows():
            while True:
                start = reader.line_num + 1
                row = next(reader, None)
                if row is None:
                    return
                yield start, row, {"line_end": reader.line_num}

        for sheet, columns, meta, records in _grid_tables(rows(), None, fmt[1:]):
            meta.update(encoding=encoding, delimiter=delimiter)
            yield sheet, columns, meta, records


def _outside_native_row(row, ranges):
    """Retain every physical cell not owned by an explicit Excel Table."""
    rn, values, evidence = row
    values, evidence = list(values), dict(evidence)
    covered = [(c1, c2) for r1, c1, r2, c2 in ranges if r1 <= rn <= r2]
    for c1, c2 in covered:
        for c in range(c1, min(c2, len(values)) + 1):
            values[c - 1] = None
    unavailable = {
        cell: value for cell, value in evidence.get("unavailable_cells", {}).items()
        if not any(c1 <= wb.coordinates(cell)[1] <= c2 for c1, c2 in covered)
    }
    evidence.pop("unavailable_cells", None)
    if unavailable:
        evidence["unavailable_cells"] = unavailable
    if "horizontal_merges" in evidence:
        evidence["horizontal_merges"] = [
            ref for ref in evidence["horizontal_merges"]
            if not any(wb.bounds(ref)[1] <= c2 and wb.bounds(ref)[3] >= c1 for c1, c2 in covered)
        ]
    while values and values[-1] is None:
        values.pop()
    return rn, values, evidence


def _merged_headers(package, part):
    """Stream physical horizontal merges without keeping a worksheet tree."""
    result = {}
    with package.open(part) as stream:
        for _, node in ET.iterparse(stream, events=("end",), tag=(wb.tag("row"), wb.tag("mergeCell")),
                                    resolve_entities=False, no_network=True, load_dtd=False):
            if node.tag == wb.tag("mergeCell"):
                ref = node.get("ref")
                r1, c1, r2, c2 = wb.bounds(ref)
                if r1 == r2 and c1 != c2:
                    result.setdefault(r1, []).append(ref)
            node.clear()
            while node.getprevious() is not None:
                del node.getparent()[0]
    return result


def _worksheet_rows(package, part, strings, date_styles, epoch, merged=None):
    with package.open(part) as stream:
        previous_row = 0
        for _, row in ET.iterparse(
            stream,
            events=("end",),
            tag=wb.tag("row"),
            resolve_entities=False,
            no_network=True,
            load_dtd=False,
        ):
            rn = int(row.get("r"))
            if not previous_row < rn <= 1048576:
                raise ValueError("Source worksheet contains repeated, unordered or out-of-range rows")
            previous_row = rn
            vals, unavailable, previous_col = [], {}, 0
            for node in row.findall(wb.tag("c")):
                c = wb.read_cell(node, strings)
                n, col = wb.coordinates(c["address"])
                if n != rn or col <= previous_col:
                    raise ValueError("Source worksheet cell coordinate differs from its row or repeats an earlier column")
                previous_col = col
                val = c["value"]
                if c["formula"] or c["data_type"] == "e":
                    unavailable[c["address"]] = c["formula"] or str(val)
                    val = None
                elif val is None:
                    continue
                elif c["data_type"] == "n" and c["style"] in date_styles:
                    stamp = from_excel(float(val), epoch)
                    val = (
                        stamp.date().isoformat()
                        if isinstance(stamp, dt.datetime) and stamp.time() == dt.time()
                        else stamp.isoformat()
                    )
                if col > len(vals):
                    vals.extend([None] * (col - len(vals)))
                vals[col - 1] = val
            row.clear()
            while row.getprevious() is not None:
                del row.getparent()[0]
            info = {"unavailable_cells": unavailable} if unavailable else {}
            if merged and rn in merged:
                info["horizontal_merges"] = merged[rn]
            yield rn, vals, info


def _xlsx_tables(path, fmt):
    with zipfile.ZipFile(path) as package:
        root, links, layout = wb.package_layout(package)
        strings = wb.shared_strings(package, links)
        props = root.find(wb.tag("workbookPr"))
        epoch = (
            CALENDAR_MAC_1904
            if props is not None and props.get("date1904") in ("1", "true")
            else CALENDAR_WINDOWS_1900
        )
        styles_part = next((p for t, p in links.values() if t == "styles"), None)
        date_styles = set()
        if styles_part:
            styles = wb.xml(package, styles_part)
            formats = {
                **BUILTIN_FORMATS,
                **{
                    int(n.get("numFmtId")): n.get("formatCode")
                    for n in styles.iter(wb.tag("numFmt"))
                },
            }
            xfs = styles.find(wb.tag("cellXfs"))
            if xfs is not None:
                date_styles = {
                    i
                    for i, x in enumerate(xfs)
                    if is_date_format(formats.get(int(x.get("numFmtId", "0")), ""))
                }
        for name, _, kind, part in layout:
            if kind != "worksheet":
                continue

            def sheet_rows():
                return _worksheet_rows(package, part, strings, date_styles, epoch)

            folder, base = posixpath.split(part)
            relpath = posixpath.join(folder, "_rels", base + ".rels")
            links = (
                wb.relationships(package, part) if relpath in package.namelist() else {}
            )
            native = [
                wb.xml(package, target)
                for rel, target in links.values()
                if rel == "table"
            ]
            if not native:
                merged = _merged_headers(package, part)
                rows = _worksheet_rows(package, part, strings, date_styles, epoch, merged)
                yield from _grid_tables(rows, name, fmt[1:])
                continue
            ranges = [wb.bounds(tbl.get("ref")) for tbl in native]
            for i, (ar1, ac1, ar2, ac2) in enumerate(ranges):
                if any(ar1 <= br2 and ar2 >= br1 and ac1 <= bc2 and ac2 >= bc1
                       for br1, bc1, br2, bc2 in ranges[i + 1:]):
                    raise ValueError("Overlapping native Excel tables duplicate source cells")
            for tbl in native:
                r1, c1, r2, c2 = wb.bounds(tbl.get("ref"))
                header_count = int(tbl.get("headerRowCount", "1"))
                totals = int(tbl.get("totalsRowCount", "0"))
                headings = [
                    item.get("name") for item in tbl.iter(wb.tag("tableColumn"))
                ]
                if (
                    len(headings) != c2 - c1 + 1
                    or not all(headings)
                    or len(set(headings)) != len(headings)
                ):
                    raise ValueError("Invalid native Excel table column definitions")
                if not 0 <= header_count <= 1 or not 0 <= totals <= 1:
                    raise ValueError("Unsupported native table header or total layout")
                meta = {
                    "format": fmt[1:],
                    "record_type": "table",
                    "structural_counts": {},
                    "ambiguous_structure_count": 0,
                    "native_name": tbl.get("displayName"),
                    "native_range": tbl.get("ref"),
                    "header_row": r1 if header_count else None,
                    "column_positions": dict(zip(headings, range(c1, c2 + 1))),
                    "preamble": [],
                    "limitations": "Population uses declared Excel table bounds; populated cells outside all named tables are indexed separately.",
                }

                def records():
                    for row, vals, extra in sheet_rows():
                        if row < r1 + header_count:
                            if row < r1:
                                context_row, context_values, context_evidence = _outside_native_row((row, vals, extra), ranges)
                                if any(_exists(value) for value in context_values) or context_evidence.get("unavailable_cells"):
                                    meta["preamble"].append({"row": context_row, "values": context_values, **context_evidence})
                            continue
                        if row > r2:
                            break
                        record = {
                            h: vals[c - 1] if c <= len(vals) else None
                            for c, h in enumerate(headings, c1)
                        }
                        unavailable = {}
                        for loc, value in extra.get("unavailable_cells", {}).items():
                            _, c = wb.coordinates(loc)
                            if c1 <= c <= c2:
                                unavailable[headings[c - c1]] = {
                                    "cell": loc,
                                    "category": "unsupported"
                                    if value.startswith("=")
                                    else "processing_failure",
                                    "detail": value,
                                }
                        if any(_exists(v) for v in record.values()) or unavailable:
                            evidence = {"unavailable_fields": unavailable} if unavailable else {}
                            if row > r2 - totals:
                                evidence.update(row_role="declared_total", role_reason="Native Excel table totalsRowCount")
                                meta["structural_counts"]["declared_total"] = 1
                            yield row, record, evidence

                yield name, headings, meta, records()
            # A named table does not turn the rest of the worksheet into an
            # authorized exclusion. Mask only declared cells, leaving physical
            # positions and unavailable formula locations intact.
            merged = _merged_headers(package, part)
            outside = (
                _outside_native_row(row, ranges)
                for row in _worksheet_rows(package, part, strings, date_styles, epoch, merged)
            )
            for sheet, columns, meta, records in _grid_tables(outside, name, fmt[1:]):
                first = next(records, None)
                # A sole title above all native ranges already exists verbatim
                # in each native table's preamble. It is context, not a second
                # empty transaction population. Every other residual stays.
                context_only = (
                    first is None and meta["header_row"] < min(r[0] for r in ranges)
                    and sum(_exists(v) for v in meta["header_values"]) == 1
                    and not meta.get("header_evidence", {}).get("unavailable_cells")
                )
                if context_only:
                    continue
                meta["outside_native_ranges"] = [tbl.get("ref") for tbl in native]
                yield sheet, columns, meta, itertools.chain(() if first is None else (first,), records)


def _json_decoder():
    def pairs(items):
        obj = {}
        for key, val in items:
            if key in obj:
                raise ValueError(f"Duplicate JSON key {key!r}")
            obj[key] = val
        return obj

    def reject(s):
        raise ValueError(f"Invalid JSON number {s}")

    return json.JSONDecoder(
        parse_float=str,
        parse_int=str,
        parse_constant=reject,
        object_pairs_hook=pairs,
    )


def _load_json(text):
    return _json_decoder().decode(text)


def _json_tables(path, fmt):
    def table(name, rows):
        columns, seen = [], set()

        def records():
            for i, val in rows:
                if not isinstance(val, dict):
                    raise ValueError(f"Expected an object at record {i}")
                for key in val:
                    if key not in seen:
                        seen.add(key)
                        columns.append(key)
                yield i, val, {}

        return (
            name,
            columns,
            {
                "format": fmt[1:],
                "record_type": "table",
                "position": "line" if fmt != ".json" else "one_based_item",
            },
            records(),
        )

    with open(path, encoding="utf-8-sig") as source:
        if fmt != ".json":
            yield table(
                None,
                (
                    (i, _load_json(line))
                    for i, line in enumerate(source, 1)
                    if line.strip()
                ),
            )
            return
        first = source.read(1)
        while first and first in " \r\n\t":
            first = source.read(1)
        source.seek(0)
        if first == "[":
            from .source_json import iter_array

            yield table(None, enumerate(iter_array(source, _json_decoder()), 1))
            return
        payload = _load_json(source.read())
        if (
            isinstance(payload, dict)
            and payload
            and all(isinstance(v, list) for v in payload.values())
        ):
            for key, rows in payload.items():
                yield table(key, enumerate(rows, 1))
        else:
            rows = payload if isinstance(payload, list) else [payload]
            yield table(None, enumerate(rows, 1))


def _text_tables(path, fmt):
    def rows():
        if fmt == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            for i, page in enumerate(reader.pages, 1):
                content = page.extract_text() or None
                yield (
                    i,
                    {"text": content},
                    {
                        "page": i,
                        "extraction_status": "text"
                        if content
                        else "no_extractable_text",
                    },
                )
        elif fmt == ".docx":
            with zipfile.ZipFile(path) as package:
                document = wb.xml(package, "word/document.xml")
                ns = {
                    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                }
                for i, p in enumerate(
                    document.xpath("//w:body//w:p", namespaces=ns), 1
                ):
                    yield (
                        i,
                        {"text": "".join(p.xpath(".//w:t/text()", namespaces=ns))},
                        {"paragraph": i},
                    )
        else:
            with open(path, encoding="utf-8-sig") as source:
                for i, line in enumerate(source, 1):
                    yield i, {"text": line.rstrip("\r\n")}, {"line": i}

    yield (
        None,
        ["text"],
        {
            "format": fmt[1:],
            "record_type": "text",
            "limitations": "Text extraction only. Layout, completeness and tabular semantics unverified.",
        },
        rows(),
    )


def _tables(path, fmt):
    if fmt in {".csv", ".tsv"}:
        return _csv_tables(path, fmt)
    if fmt in {".xlsx", ".xlsm", ".xltx", ".xltm"}:
        return _xlsx_tables(path, fmt)
    if fmt in {".json", ".jsonl", ".ndjson"}:
        return _json_tables(path, fmt)
    if fmt in {".ods", ".xml"}:
        from .source_interchange import interchange_tables

        return interchange_tables(path, fmt)
    return _text_tables(path, fmt)


def _build_index(snapshot, fmt, target):
    if target.exists():
        return
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staged = Path(temp) / "rows.duckdb"
        db = duckdb.connect(str(staged), config={"threads": 1})
        try:
            db.execute(
                "CREATE TABLE records (table_no INTEGER, row_no BIGINT, payload VARCHAR, location VARCHAR)"
            )
            db.execute("CREATE TABLE structural AS SELECT * FROM records WHERE FALSE")
            db.execute("CREATE TABLE catalog (table_no INTEGER, details VARCHAR)")
            for n, (sheet, columns, meta, records) in enumerate(_tables(snapshot, fmt)):
                count = 0
                while chunk := list(itertools.islice(records, 2048)):
                    body, structural = [], []
                    for row_no, values, evidence in chunk:
                        item = (row_no, encoded(values), encoded(evidence))
                        role = evidence.get("row_role", "detail")
                        if role != "detail":
                            structural.append(item)
                        if role == "detail" or role.startswith("ambiguous_"):
                            body.append(item)
                    for relation, batch in (("records", body), ("structural", structural)):
                        if batch:
                            numbers, payload, loc = zip(*batch)
                            db.execute(
                                f"INSERT INTO {relation} SELECT ?, unnest(?::BIGINT[]), unnest(?::VARCHAR[]), unnest(?::VARCHAR[])",
                                [n, list(numbers), list(payload), list(loc)],
                            )
                    count += len(body)
                if len(columns) != len(set(columns)):
                    raise ValueError("Ambiguous column names")
                info = {
                    "sheet": sheet,
                    "columns": columns,
                    "metadata": meta,
                    "row_count": count,
                }
                db.execute("INSERT INTO catalog VALUES (?,?)", [n, encoded(info)])
        finally:
            db.close()
        if not target.exists():
            os.replace(staged, target)


def _stat_identity(value):
    # Compare this full signature only between calls to the SAME stat API.
    # CPython Windows 3.12 path stat reports birthtime in st_ctime_ns, while
    # fstat can report ChangeTime (python/cpython#157671). Cross-API file
    # identity is checked separately with samestat, not timestamp equality.
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _check_snapshot_source(path, source, handle_before, path_before):
    if (handle_before != _stat_identity(os.fstat(source.fileno()))
            or path_before != _stat_identity(path.stat(follow_symlinks=False))):
        raise ValueError("Source file changed during snapshot")


def _snapshot(path, cache, verified=None):
    # Hash each real source file, including equal-content copies. Only create a
    # retained file for new content; duplicate paths still get distinct IDs.
    with path.open("rb") as source:
        opened, located = os.fstat(source.fileno()), path.stat(follow_symlinks=False)
        if (not stat.S_ISREG(opened.st_mode) or not stat.S_ISREG(located.st_mode)
                or not os.path.samestat(opened, located)):
            raise ValueError("Source file changed during snapshot")
        handle_before, path_before = _stat_identity(opened), _stat_identity(located)
        sha = hashlib.file_digest(source, "sha256").hexdigest()
        _check_snapshot_source(path, source, handle_before, path_before)
    previous = verified.get(sha) if verified is not None else None
    target = previous[1] if previous else cache / (sha + ".source")
    if target.is_symlink():
        raise ValueError("Evidence snapshot is not a regular local file")
    if target.exists():
        stamp = _stat_identity(target.stat())
        if not previous or stamp != previous[2]:
            if wb.digest_file(target) != sha:
                raise ValueError("Existing evidence snapshot failed integrity check")
    else:
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as staged:
            name = Path(staged.name)
            try:
                with path.open("rb") as source:
                    _check_snapshot_source(path, source, handle_before, path_before)
                    shutil.copyfileobj(source, staged)
                    _check_snapshot_source(path, source, handle_before, path_before)
                staged.flush()
                if path_before != _stat_identity(path.stat(follow_symlinks=False)) or wb.digest_file(name) != sha:
                    raise ValueError("Source file changed during snapshot")
            except BaseException:
                staged.close()
                name.unlink(missing_ok=True)
                raise
        try:
            os.replace(name, target)
        finally:
            name.unlink(missing_ok=True)
        stamp = _stat_identity(target.stat())
    if verified is not None:
        if previous:
            sha = previous[0]
        verified[sha] = (sha, target, stamp)
        verified.move_to_end(sha)
        if len(verified) > 1024:
            verified.popitem(last=False)
    return sha, target


def _office_owner_record(name, snapshot):
    """Excel's fixed owner record: length + 54 ANSI bytes, WCHAR length + 54 WCHARs."""
    if not name.startswith("~$") or not name.lower().endswith((".xlsx", ".xlsm", ".xltx", ".xltm")):
        return False
    if snapshot.stat().st_size != 165:
        return False
    raw = snapshot.read_bytes()
    length = raw[0]
    if not 1 <= length <= 54 or int.from_bytes(raw[55:57], "little") != length:
        return False
    if raw[1+length:55] != b" " * (54-length) or raw[57+2*length:] != b" \x00" * (54-length):
        return False
    try:
        display = raw[57:57+2*length].decode("utf-16le")
        return display.isprintable() and raw[1:1+length].decode("cp1252") == display
    except UnicodeError:
        return False


def index_sources(root, cache_dir, emit=None):
    folder = Path(root).resolve()
    cache = Path(cache_dir).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    if folder == cache:
        raise ValueError("Source and cache must be separate directories")
    if not folder.is_dir():
        raise ValueError("Source root is not an accessible directory")
    files, tables, errors = [], [], []
    verified_snapshots, descriptors = OrderedDict(), OrderedDict()

    def traversal_error(exc):
        errors.append(
            {
                "path": os.path.relpath(exc.filename, folder),
                "category": "processing_failure",
                "message": str(exc),
            }
        )

    for sub, dirs, names in os.walk(folder, onerror=traversal_error):
        for d in list(dirs):
            loc = Path(sub) / d
            if loc.is_symlink():
                dirs.remove(d)
                errors.append(
                    {
                        "path": loc.relative_to(folder).as_posix(),
                        "category": "unsupported",
                        "message": "Directory symlink excluded",
                    }
                )
            elif loc.resolve() == cache:
                dirs.remove(d)
        dirs.sort()
        for name in sorted(names):
            path = Path(sub) / name
            rel = path.relative_to(folder).as_posix()
            fmt = path.suffix.lower()
            entry = {
                "path": rel,
                "sha256": None,
                "status": "indexed",
                "error": None,
                "table_ids": [],
            }
            files.append(entry)
            try:
                if path.is_symlink() or not path.is_file():
                    raise ValueError("Source is not a regular local file")
                sha, snapshot = _snapshot(path, cache, verified_snapshots)
                entry.update(sha256=sha, snapshot_path=str(snapshot))
                if _office_owner_record(name, snapshot):
                    entry.update(status="non_source", reason="Office owner metadata")
                elif fmt not in FORMATS:
                    entry.update(
                        status="unsupported",
                        error=f"Unsupported format {fmt or '(no extension)'}",
                    )
                else:
                    key = (sha, fmt)
                    cached = descriptors.get(key)
                    if cached is None:
                        target = cache / (sha + "-" + fmt[1:] + "-" + INDEX_VERSION + ".duckdb")
                        _build_index(snapshot, fmt, target)
                        with duckdb.connect(str(target), read_only=True, config={"threads": 1}) as db:
                            details = [(n, json.loads(description)) for n, description in db.execute(
                                "SELECT table_no,details FROM catalog ORDER BY table_no"
                            ).fetchall()]
                        cached = (str(target), wb.digest_file(target), details)
                        descriptors[key] = cached
                        if len(descriptors) > 256:
                            descriptors.popitem(last=False)
                    else:
                        descriptors.move_to_end(key)
                    target_path, index_digest, details = cached
                    for n, description in details:
                        table_id = hashlib.sha256(
                            encoded([rel, sha, n]).encode()
                        ).hexdigest()
                        table = {
                            **description,
                            "id": table_id,
                            "path": rel,
                            "sha256": sha,
                            "data_path": target_path,
                            "index_sha256": index_digest,
                            "table_no": n,
                        }
                        tables.append(table)
                        entry["table_ids"].append(table_id)
                    if not details:
                        entry.update(
                            status="empty", error="No table or text records available"
                        )
                    elif fmt in {".pdf", ".docx", ".txt"}:
                        entry.update(status="text_only")
            except Exception as exc:
                entry.update(status="processing_failure", error=str(exc))
            if entry["error"]:
                errors.append(
                    {
                        "path": rel,
                        "category": entry["status"],
                        "message": entry["error"],
                    }
                )
            if emit:
                emit(
                    {
                        "message": "Indexed source",
                        "path": rel,
                        "status": entry["status"],
                        "completed": len(files),
                    }
                )
    fingerprint = inventory_fingerprint(files, errors, INDEX_VERSION)
    return {
        "root": str(folder),
        "index_version": INDEX_VERSION,
        "sha256": fingerprint,
        "files": files,
        "tables": tables,
        "errors": errors,
    }


def iter_records(inventory, table_id):
    yield from _indexed_records(inventory, table_id, "records")


def iter_structural_records(inventory, table_id):
    """Actual source row, values, role and reason for every classified non-detail row."""
    yield from _indexed_records(inventory, table_id, "structural")


def _indexed_records(inventory, table_id, relation):
    table = next((t for t in inventory["tables"] if t["id"] == table_id), None)
    if not table:
        raise KeyError(f"Unknown source table {table_id}")
    if relation == "structural" and not table.get("metadata", {}).get("structural_counts"):
        return
    db = duckdb.connect(table["data_path"], read_only=True, config={"threads": 1})
    try:
        query = db.execute(
            f"SELECT row_no,payload,location FROM {relation} WHERE table_no=? ORDER BY row_no",
            [table["table_no"]],
        )
        while batch := query.fetchmany(2048):
            for row, values, extra in batch:
                yield {
                    "row": row,
                    "values": {**dict.fromkeys(table["columns"]), **json.loads(values)},
                    "evidence": {
                        "path": table["path"],
                        "sheet": table["sheet"],
                        "row": row,
                        "sha256": table["sha256"],
                        **json.loads(extra),
                    },
                }
    finally:
        db.close()


def verify_inventory_integrity(inventory):
    """Check every persisted evidence and index byte before receipt reuse or commit.

    The application separately commits the inventory JSON itself. Original user
    source files may change after a run begins; the run's retained snapshots may not.
    Unsupported/text-only files are included because they belong to the inspected
    population even when no executable table refers to them.
    """
    files = inventory.get("files", [])
    expected_inventory = inventory_fingerprint(files, inventory.get("errors", []), inventory.get("index_version"))
    if expected_inventory != inventory.get("sha256"):
        raise ValueError("Evidence inventory identity failed its recorded commitment")
    by_path, checked = {}, {}

    def verify(path, expected, label):
        if not path or not expected:
            raise ValueError(f"{label} is missing its path or recorded hash")
        if path in checked:
            if checked[path] != expected:
                raise ValueError(f"{label} failed its recorded SHA-256 integrity check")
            return
        location = Path(path)
        if location.is_symlink() or not location.is_file():
            raise ValueError(f"{label} is not an available regular evidence file")
        checked[path] = wb.digest_file(location)
        if checked[path] != expected:
            raise ValueError(f"{label} failed its recorded SHA-256 integrity check")

    for source in files:
        if source["path"] in by_path:
            raise ValueError("Evidence inventory contains duplicate source identities")
        by_path[source["path"]] = source
        if source.get("sha256") or source.get("snapshot_path"):
            verify(source.get("snapshot_path"), source.get("sha256"), f"Source snapshot {source['path']}")
        elif source.get("status") != "processing_failure":
            raise ValueError(f"Source {source['path']} has no retained evidence snapshot")
    table_ids = set()
    for table in inventory.get("tables", []):
        source = by_path.get(table.get("path"))
        if (not source or source.get("sha256") != table.get("sha256")
                or table.get("id") not in source.get("table_ids", [])
                or table.get("id") in table_ids):
            raise ValueError("A source table does not match the retained source inventory")
        table_ids.add(table["id"])
        verify(table.get("data_path"), table.get("index_sha256"), f"Source index {table['path']}")
    if table_ids != {ident for source in files for ident in source.get("table_ids", [])}:
        raise ValueError("Evidence inventory has missing table identities")
