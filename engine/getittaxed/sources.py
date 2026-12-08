"""Content-addressed, local evidence snapshots and a read-only DuckDB row catalog."""

import csv
import datetime as dt
import hashlib
import itertools
import json
import os
import posixpath
import shutil
import tempfile
import zipfile
from pathlib import Path

import duckdb
from lxml import etree as ET
from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel

from . import workbooks as wb

INDEX_VERSION = "v6"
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
}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _exists(value):
    return value is not None and value != ""


def _grid_tables(rows, sheet, fmt):
    """Infer a candidate heading from the modal record width in a leading sample.

    Consider each row's observed width, including leading blank header cells, and expose
    source preamble verbatim. Reject wider subsequent records instead of discarding data.
    """
    rows = (
        r
        for r in rows
        if any(_exists(v) for v in r[1]) or r[2].get("unavailable_cells")
    )
    sample = list(itertools.islice(rows, 16))
    if not sample:
        return
    widths = [len(v) for _, v, _ in sample]
    # Prefer the earliest fully labelled candidate of the modal multi-column layout.
    typical = max(set(widths), key=lambda w: (widths.count(w), w))
    i = next(
        (
            i
            for i, (_, v, _) in enumerate(sample)
            if len(v) >= typical and (sum(_exists(x) for x in v) >= min(typical, 2))
        ),
        0,
    )
    rn, values, _ = sample[i]
    columns, synthetic, seen = [], [], set()
    for pos, val in enumerate(values, 1):
        name = str(val).strip() if _exists(val) else ""
        if not name or name in seen:
            name = f"Column {get_column_letter(pos)}"
            while name in seen or name in values:
                name += "_"
            synthetic.append(name)
        seen.add(name)
        columns.append(name)
    meta = {
        "format": fmt,
        "record_type": "table",
        "header_row": rn,
        "column_positions": dict(zip(columns, range(1, len(columns) + 1))),
        "header_values": values,
        "generated_headings": synthetic,
        "preamble": [{"row": n, "values": v} for n, v, _ in sample[:i]],
    }

    def records():
        for n, vals, extra in itertools.chain(sample[i + 1 :], rows):
            unavailable = extra.get("unavailable_cells", {})
            if unavailable:
                extra["unavailable_fields"] = {
                    columns[wb.coordinates(loc)[1] - 1]: {
                        "cell": loc,
                        "category": "unsupported"
                        if value.startswith("=")
                        else "processing_failure",
                        "detail": value,
                    }
                    for loc, value in unavailable.items()
                    if wb.coordinates(loc)[1] <= len(columns)
                }
            if len(vals) > len(columns):
                raise ValueError(f"Row {n} extends beyond detected header row {rn}")
            yield (
                n,
                {
                    key: (vals[j] if j < len(vals) else None)
                    for j, key in enumerate(columns)
                },
                extra,
            )

    yield sheet, columns, meta, records()


def _csv_tables(path, fmt):
    with open(path, "r", encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(
            source, delimiter="\t" if fmt == ".tsv" else ",", strict=True
        )

        def rows():
            while True:
                start = reader.line_num + 1
                row = next(reader, None)
                if row is None:
                    return
                yield start, row, {"line_end": reader.line_num}

        yield from _grid_tables(rows(), None, fmt[1:])


def _worksheet_rows(package, part, strings, date_styles, epoch):
    with package.open(part) as stream:
        for _, row in ET.iterparse(
            stream,
            events=("end",),
            tag=wb.tag("row"),
            resolve_entities=False,
            no_network=True,
            load_dtd=False,
        ):
            vals, unavailable = [], {}
            for node in row.findall(wb.tag("c")):
                c = wb.read_cell(node, strings)
                n, col = wb.coordinates(c["address"])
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
            rn = int(row.get("r"))
            row.clear()
            while row.getprevious() is not None:
                del row.getparent()[0]
            yield (
                rn,
                vals,
                {"unavailable_cells": unavailable} if unavailable else {},
            )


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
                yield from _grid_tables(sheet_rows(), name, fmt[1:])
                continue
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
                    "native_name": tbl.get("displayName"),
                    "native_range": tbl.get("ref"),
                    "header_row": r1 if header_count else None,
                    "column_positions": dict(zip(headings, range(c1, c2 + 1))),
                    "limitations": "Population uses the declared Excel table bounds. Cells outside named tables are preserved in the snapshot.",
                }

                def records():
                    for row, vals, extra in sheet_rows():
                        if row < r1 + header_count:
                            continue
                        if row > r2 - totals:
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
                            yield (
                                row,
                                record,
                                {"unavailable_fields": unavailable}
                                if unavailable
                                else {},
                            )

                yield name, headings, meta, records()


def _load_json(text):
    def pairs(items):
        obj = {}
        for key, val in items:
            if key in obj:
                raise ValueError(f"Duplicate JSON key {key!r}")
            obj[key] = val
        return obj

    def reject(s):
        raise ValueError(f"Invalid JSON number {s}")

    return json.loads(
        text,
        parse_float=str,
        parse_int=str,
        parse_constant=reject,
        object_pairs_hook=pairs,
    )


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
            db.execute("CREATE TABLE catalog (table_no INTEGER, details VARCHAR)")
            for n, (sheet, columns, meta, records) in enumerate(_tables(snapshot, fmt)):
                count = 0
                while chunk := list(itertools.islice(records, 2048)):
                    payload = [encoded(v) for _, v, _ in chunk]
                    loc = [encoded(loc) for _, _, loc in chunk]
                    db.execute(
                        "INSERT INTO records SELECT ?, unnest(?::BIGINT[]), unnest(?::VARCHAR[]), unnest(?::VARCHAR[])",
                        [n, [r for r, _, _ in chunk], payload, loc],
                    )
                    count += len(chunk)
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


def _snapshot(path, cache):
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            with path.open("rb") as src:
                before = os.fstat(src.fileno())
                shutil.copyfileobj(src, tmp)
                after = path.stat()
                if (
                    before.st_dev,
                    before.st_ino,
                    before.st_size,
                    before.st_mtime_ns,
                ) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                    raise ValueError("Source file changed during snapshot")
        except BaseException:
            tmp.close()
            name.unlink(missing_ok=True)
            raise
    try:
        sha = wb.digest_file(name)
        target = cache / (sha + ".source")
        if not target.exists():
            os.replace(name, target)
        elif wb.digest_file(target) != sha:
            raise ValueError("Existing evidence snapshot failed integrity check")
        return sha, target
    finally:
        name.unlink(missing_ok=True)


def index_sources(root, cache_dir, emit=None):
    folder = Path(root).resolve()
    cache = Path(cache_dir).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    if folder == cache:
        raise ValueError("Source and cache must be separate directories")
    if not folder.is_dir():
        raise ValueError("Source root is not an accessible directory")
    files, tables, errors = [], [], []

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
                sha, snapshot = _snapshot(path, cache)
                entry.update(sha256=sha, snapshot_path=str(snapshot))
                if fmt not in FORMATS:
                    entry.update(
                        status="unsupported",
                        error=f"Unsupported format {fmt or '(no extension)'}",
                    )
                else:
                    target = cache / (
                        sha + "-" + fmt[1:] + "-" + INDEX_VERSION + ".duckdb"
                    )
                    _build_index(snapshot, fmt, target)
                    db = duckdb.connect(
                        str(target), read_only=True, config={"threads": 1}
                    )
                    try:
                        details = db.execute(
                            "SELECT table_no,details FROM catalog ORDER BY table_no"
                        ).fetchall()
                    finally:
                        db.close()
                    index_digest = wb.digest_file(target)
                    for n, description in details:
                        table_id = hashlib.sha256(
                            encoded([rel, sha, n]).encode()
                        ).hexdigest()
                        table = {
                            **json.loads(description),
                            "id": table_id,
                            "path": rel,
                            "sha256": sha,
                            "data_path": str(target),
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
    fingerprint = hashlib.sha256(
        encoded(
            [[(f["path"], f["sha256"], f["status"]) for f in files], errors]
        ).encode()
    ).hexdigest()
    return {
        "root": str(folder),
        "sha256": fingerprint,
        "files": files,
        "tables": tables,
        "errors": errors,
    }


def iter_records(inventory, table_id):
    table = next((t for t in inventory["tables"] if t["id"] == table_id), None)
    if not table:
        raise KeyError(f"Unknown source table {table_id}")
    db = duckdb.connect(table["data_path"], read_only=True, config={"threads": 1})
    try:
        query = db.execute(
            "SELECT row_no,payload,location FROM records WHERE table_no=? ORDER BY row_no",
            [table["table_no"]],
        )
        while batch := query.fetchmany(2048):
            for row, values, extra in batch:
                yield {
                    "row": row,
                    "values": json.loads(values),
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
    expected_inventory = hashlib.sha256(encoded([
        [(f["path"], f.get("sha256"), f["status"]) for f in files],
        inventory.get("errors", []),
    ]).encode()).hexdigest()
    if expected_inventory != inventory.get("sha256"):
        raise ValueError("Evidence inventory identity failed its recorded commitment")
    by_path, checked = {}, {}

    def verify(path, expected, label):
        if not path or not expected:
            raise ValueError(f"{label} is missing its path or recorded hash")
        location = Path(path)
        if location.is_symlink() or not location.is_file():
            raise ValueError(f"{label} is not an available regular evidence file")
        key = str(location.resolve())
        if key not in checked:
            checked[key] = wb.digest_file(location)
        if checked[key] != expected:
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
