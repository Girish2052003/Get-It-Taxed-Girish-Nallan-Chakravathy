"""Read-only, versioned readers for flat record snapshots.

The caller supplies a hash-verified private copy. Every reader yields the
existing (table, columns, metadata, physical rows) contract. ShardWriter rolls
back the entire file if a later record or table cannot be represented.
"""
from __future__ import annotations

from contextlib import closing
from datetime import date, time
from decimal import Decimal
import math
import json
from pathlib import Path
import re
import sqlite3

from lxml import etree

DATABASES = frozenset({".db", ".sqlite", ".sqlite3"})
FORMATS = DATABASES | {".fwf", ".html", ".htm", ".parquet", ".xmlrecords", ".erpjson"}
DOCUMENT_BYTES = 32 * 1024**2
RECORD_BYTES = 16 * 1024**2


class UnsupportedSnapshot(ValueError):
    """The snapshot uses an unsupported representation, not an empty population."""


def check_single_database(path):
    if path.suffix.lower() in DATABASES:
        for suffix in ("-wal", "-shm", "-journal"):
            companion = path.with_name(path.name + suffix)
            try:
                companion.lstat()
            except FileNotFoundError:
                continue
            raise UnsupportedSnapshot("Supply an exported standalone SQLite snapshot with no journal or WAL files")


def _schema(names, fmt, **extra):
    if not names or any(not isinstance(n, str) or not n.strip() for n in names):
        raise UnsupportedSnapshot("Nonempty field names are required")
    if len(set(names)) != len(names):
        raise UnsupportedSnapshot("Duplicate field names cannot be mapped safely")
    return {"format": fmt, "reader_contract": 1, "record_type": "table",
            "column_positions": {c: i for i, c in enumerate(names, 1)}, **extra}


def _value(value):
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return repr(value)
    if isinstance(value, (date, time)):
        return value.isoformat()
    raise UnsupportedSnapshot("A field is not a finite scalar. Supply a lossless, flat named export.")


def _record(number, names, data, **location):
    values = {k: _value(v) for k, v in zip(names, data, strict=True)}
    location["null_fields"] = [k for k, v in values.items() if v is None]
    return number, values, location


def _paged_export(path):
    """Read an authorized local capture of a versioned ERP/API page sequence."""
    def object_pairs(items):
        if len(dict(items)) != len(items):
            raise ValueError("Duplicate key in captured export")
        return dict(items)

    def reject_nonfinite(value):
        raise ValueError("A nonfinite export amount cannot be admitted")

    def decode(text):
        if len(text) > RECORD_BYTES:
            raise UnsupportedSnapshot("An ERP export page exceeds 16,777,216 characters")
        data = json.loads(text, object_pairs_hook=object_pairs, parse_float=Decimal,
                          parse_constant=reject_nonfinite)
        if not isinstance(data, dict):
            raise ValueError("Expected a complete JSON object on each export line")
        return data

    with open(path, encoding="utf-8-sig") as file:
        header = decode(file.readline(RECORD_BYTES + 1))
        if (set(header) != {"version", "snapshot", "table", "columns", "pages", "records"}
                or type(header["version"]) is not int or header["version"] != 1
                or not all(isinstance(header[k], str) and header[k].strip() for k in ("snapshot", "table"))
                or not isinstance(header["columns"], list)
                or any(type(header[k]) is not int or header[k] < 0 for k in ("pages", "records"))):
            raise UnsupportedSnapshot("A version 1 paginated export header with snapshot and counts is required")
        names = header["columns"]
        metadata = _schema(names, "erpjson", snapshot=header["snapshot"], page_count=header["pages"],
                           expected_records=header["records"], position="one-based record across pages")

        def records():
            count = 0
            for number in range(1, header["pages"] + 1):
                line = file.readline(RECORD_BYTES + 1)
                if not line:
                    raise ValueError("Missing required export page")
                page = decode(line)
                expected_next = number + 1 if number < header["pages"] else None
                if (set(page) != {"snapshot", "page", "next", "rows"} or page["snapshot"] != header["snapshot"]
                        or type(page["page"]) is not int or page["page"] != number
                        or type(page["next"]) is not type(expected_next) or page["next"] != expected_next
                        or not isinstance(page["rows"], list)):
                    raise ValueError(f"Export page {number} breaks the declared snapshot or pagination sequence")
                for index, row in enumerate(page["rows"], 1):
                    if not isinstance(row, dict) or set(row) != set(names):
                        raise ValueError(f"Export page {number} record {index} disagrees with the declared fields")
                    count += 1
                    yield _record(count, names, [row[k] for k in names], page=number, page_record=index, line=number + 1)
            if file.read(1) or count != header["records"]:
                raise ValueError("Export population differs from the declared counts")

        yield header["table"], names, metadata, records()


def _fixed(path):
    """An explicit Unicode code-point layout. Never infer widths from a sample."""
    with open(path, encoding="utf-8-sig", newline="") as stream:
        first = stream.readline(65537).rstrip("\r\n")
        if len(first) > 65536 or not re.fullmatch(r"#widths=[1-9][0-9]{0,7}(?:,[1-9][0-9]{0,7})*", first):
            raise UnsupportedSnapshot("Use a #widths=... declaration followed by a fixed-width field-name row")
        widths = [int(x) for x in first.split("=")[1].split(",")]
        width = sum(widths)
        if width > RECORD_BYTES:
            raise UnsupportedSnapshot("Fixed-width record exceeds 16,777,216 characters")
        spans, start = [], 0
        for size in widths:
            spans.append((start, start + size))
            start += size

        def fields(line, index):
            raw = line.rstrip("\r\n")
            if len(raw) != width:
                raise ValueError(f"Line {index} does not match the declared fixed width")
            return [raw[a:b].strip(" ") for a, b in spans]

        names = fields(stream.readline(width + 3), 2)
        metadata = _schema(names, "fwf", widths=widths, width_unit="Unicode code points", padding="space",
                           header_row=2, position="one-based line", encoding="utf-8-sig")

        def records():
            for number, line in enumerate(iter(lambda: stream.readline(width + 3), ""), 3):
                yield _record(number, names, fields(line, number), line=number)

        yield None, names, metadata, records()


def _document(path):
    with open(path, "rb") as stream:
        data = stream.read(DOCUMENT_BYTES + 1)
    if len(data) > DOCUMENT_BYTES:
        raise UnsupportedSnapshot("Partition the structured document into files of at most 32 MiB")
    return data


def _html(path):
    # No browser, script runtime, resource loading, CSS interpretation or remote requests.
    data = _document(path)
    data.decode("utf-8-sig", errors="strict")
    if b"\0" in data:
        raise ValueError("Invalid NUL in HTML source")
    parser = etree.HTMLParser(no_network=True, recover=False, encoding="utf-8")
    page = etree.fromstring(data, parser)
    tables = [] if page is None else page.xpath("//table")
    if not tables:
        raise UnsupportedSnapshot("No explicit HTML tables")
    for number, table in enumerate(tables, 1):
        if table.xpath(".//table|.//tfoot|.//script|.//style|.//template|.//input|.//noscript|.//select|.//textarea"):
            raise UnsupportedSnapshot("Supply flat HTML tables without dynamic cells, nested tables or footers")
        rows = table.xpath("./tr|./thead/tr|./tbody/tr")
        if not rows or len(rows) != len(table.xpath(".//tr")):
            raise UnsupportedSnapshot("Unsupported HTML row layout")

        def fields(row, tag):
            cells = row.xpath("./th|./td")
            if not cells or any(c.tag != tag or c.get("rowspan", "1") != "1" or c.get("colspan", "1") != "1"
                                or c.xpath(".//br|.//img|.//object|.//iframe") for c in cells):
                raise UnsupportedSnapshot("Expected one TH row and rectangular text-only TD rows")
            return ["".join(cell.itertext()).strip() for cell in cells]

        names = fields(rows[0], "th")
        metadata = _schema(names, "html", table_number=number, position="one-based table row", header_row=1,
                           encoding="utf-8", interpretation="DOM text, including CSS-hidden rows")

        def records():
            for index, row in enumerate(rows[1:], 2):
                values = fields(row, "td")
                if len(values) != len(names):
                    raise ValueError(f"HTML table {number} row {index} is not rectangular")
                yield _record(index, names, values, html_table=number, line=row.sourceline)

        yield f"Table {number}", names, metadata, records()


def _xml(path):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False,
                             remove_comments=True, remove_pis=True, recover=False)
    root = etree.fromstring(_document(path), parser=parser)
    if root.getroottree().docinfo.doctype:
        raise UnsupportedSnapshot("XML record exports must not contain a DTD")
    if root.attrib or (root.text or "").strip() or not len(root):
        raise UnsupportedSnapshot("Expected an XML root containing only records")
    record_tag = root[0].tag
    names = [cell.tag for cell in root[0]]
    metadata = _schema(names, "xmlrecords", root=root.tag, position="one-based record", field_names="expanded XML names")

    def records():
        for number, row in enumerate(root, 1):
            if (row.tag != record_tag or row.attrib or (row.text or "").strip() or (row.tail or "").strip()
                    or len(row) != len(names) or {c.tag for c in row} != set(names)
                    or any(len(c) or c.attrib or (c.tail or "").strip() for c in row)):
                raise UnsupportedSnapshot("XML records must have the same unique flat named text fields")
            values = {c.tag: c.text or "" for c in row}
            yield number, values, {"line": row.sourceline, "field_lines": {c.tag: c.sourceline for c in row}}

    yield record_tag, names, metadata, records()


def _quoted(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def _sqlite(path):
    with open(path, "rb") as stream:
        header = stream.read(20)
    if header[:16] != b"SQLite format 3\0":
        raise ValueError("Missing SQLite signature")
    if header[18:20] != b"\x01\x01":
        raise UnsupportedSnapshot("Export a single standalone SQLite database in rollback journal mode before import")
    uri = Path(path).resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, RECORD_BYTES)
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        objects = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
        if any(kind not in ("index", "table") or
               (kind == "table" and not re.match(r"^CREATE\s+TABLE\s+", sql or "", re.I))
               for kind, _, sql in objects):
            raise UnsupportedSnapshot("Export ordinary SQLite tables without views, triggers or virtual tables")
        if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
            raise ValueError("SQLite snapshot integrity check failed")
        for kind, name, _ in objects:
            if kind != "table" or name.lower().startswith("sqlite_"):
                continue
            quoted = _quoted(name)
            fields = db.execute(f"PRAGMA main.table_xinfo({quoted})").fetchall()
            if not fields or any(f[6] for f in fields):
                raise UnsupportedSnapshot("Export SQLite generated and hidden fields as confirmed stored values")
            names = [f[1] for f in fields]
            rowid = next((alias for alias in ("_rowid_", "rowid", "oid") if alias not in {n.lower() for n in names}), None)
            without_rowid = db.execute("SELECT wr FROM pragma_table_list WHERE schema='main' AND name=?", (name,)).fetchone()[0]
            if without_rowid:
                rowid = None
            elif not rowid:
                raise UnsupportedSnapshot("An unshadowed SQLite rowid is required")
            primary = [_quoted(f[1]) for f in sorted(fields, key=lambda x: x[5]) if f[5]]
            if not rowid and not primary:
                raise UnsupportedSnapshot("An unshadowed SQLite rowid or primary key is required")
            order = rowid or ",".join(primary)
            query = f"SELECT {rowid + ',' if rowid else ''}* FROM main.{quoted} ORDER BY {order}"
            metadata = _schema(names, "sqlite", position="one-based ordered record", query=query,
                               declared_types={f[1]: f[2] for f in fields}, numeric_storage="SQLite REAL is binary64")
            count = db.execute(f"SELECT count(*) FROM main.{quoted}").fetchone()[0]

            def records():
                seen = 0
                for seen, row in enumerate(db.execute(query), 1):
                    data = row[1:] if rowid else row
                    yield _record(seen, names, data, sqlite_rowid=str(row[0]) if rowid else None,
                                  storage={c: type(v).__name__ for c, v in zip(names, data)})
                if seen != count:
                    raise ValueError("SQLite snapshot count differs from extracted population")

            yield name, names, metadata, records()


def _parquet(path):
    try:
        import duckdb
    except ImportError as exc:
        raise UnsupportedSnapshot("Parquet requires the bundled DuckDB reader on a compatible platform") from exc
    # The only authorized path is the already captured data file. Never load
    # extensions or auto-discover directory columns from user path spelling.
    with duckdb.connect(":memory:", config={"threads": 1, "autoload_known_extensions": "false",
                        "autoinstall_known_extensions": "false", "memory_limit": "256MB",
                        "max_temp_directory_size": "0B", "preserve_insertion_order": "true"}) as db:
        filename = str(Path(path).resolve())
        db.execute("SET allowed_paths=?", [[filename]])
        db.execute("SET enable_external_access=false")
        schema = db.execute("SELECT name,type,num_children,logical_type FROM parquet_schema(?)", [filename]).fetchall()
        if (len(schema) < 2 or schema[0][2] != len(schema) - 1
                or any(n or kind == "INT96" or "NanoSeconds" in str(logical) for _, kind, n, logical in schema[1:])):
            raise UnsupportedSnapshot("Supply flat Parquet scalar fields without INT96 or nanosecond timestamps")
        names = [r[0] for r in schema[1:]]
        if "file_row_number" in {n.lower() for n in names}:
            raise UnsupportedSnapshot("Parquet field conflicts with physical row numbering")
        count, = db.execute("SELECT num_rows FROM parquet_file_metadata(?)", [filename]).fetchone()
        query = "SELECT * FROM read_parquet(?, hive_partitioning=false,filename=false,file_row_number=true)"
        result = db.execute(query, [filename])
        if [f[0] for f in result.description] != [*names, "file_row_number"]:
            raise UnsupportedSnapshot("Parquet field names or ordering cannot be represented losslessly")
        types = {f[0]: str(f[1]) for f in result.description[:-1]}
        if any(not re.fullmatch(r"U?(?:TINY|SMALL|BIG|HUGE)?INT(?:EGER)?|DECIMAL\(\d+,\d+\)|"
                                r"FLOAT|DOUBLE|VARCHAR|BOOLEAN|DATE|TIME|TIMESTAMP(?:_MS|_S)?", typ)
               for typ in types.values()):
            raise UnsupportedSnapshot("Unsupported Parquet logical type")
        metadata = _schema(names, "parquet", logical_types=types, physical_types={r[0]: r[1] for r in schema[1:]},
                           query=query, position="one-based file row", numeric_storage="FLOAT/DOUBLE are binary")

        def records():
            seen = 0
            while batch := result.fetchmany(1024):
                for row in batch:
                    if row[-1] != seen:
                        raise ValueError("Parquet physical row mismatch")
                    seen += 1
                    yield _record(seen, names, row[:-1], file_row_number=row[-1])
            if seen != count:
                raise ValueError("Parquet footer count differs from extracted population")

        yield None, names, metadata, records()


def read(path, fmt):
    if fmt in DATABASES:
        return _sqlite(path)
    return {".fwf": _fixed, ".html": _html, ".htm": _html,
            ".xmlrecords": _xml, ".parquet": _parquet, ".erpjson": _paged_export}[fmt](path)
