"""Local evidence snapshots and source-isolated, versioned row catalogs."""

import csv
import datetime as dt
import hashlib
import heapq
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
from contextlib import closing
from pathlib import Path

from lxml import etree as ET
from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel

from . import source_snapshots
from . import workbooks as wb
from .source_grid import grid_tables as _grid_tables, retained_header_candidate
from .source_store import ShardWriter, content_digest, iter_rows, publish_content
from .source_archives import ARCHIVE_CONTRACT, ArchiveBudget, archive_format, members as archive_members, retain_member, verify_membership

INDEX_VERSION = "v18"
FORMATS = {
    *source_snapshots.FORMATS,
    ".xls",
    ".xlsb",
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


class SourceCompatibilityError(ValueError):
    """Retained bytes are intact but their old extraction is unsafe to reuse."""

    category = "source_contract_incompatible"

    def __init__(self, recorded_version, path, feature):
        self.details = {"recorded_index_version": recorded_version, "required_index_version": INDEX_VERSION,
                        "source_path": path, "dependency": feature}
        super().__init__(
            f"Retained source {path!r} used extraction {recorded_version or 'legacy'}, which did not account for "
            f"the current {feature['feature']} dependency. Start a new audit to extract this source under "
            f"{INDEX_VERSION}; the previous evidence, receipts and attempt budgets remain unchanged.")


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


def _worksheet_rows(package, part, strings, date_styles, epoch, merged=None, computations=()):
    from .workbook_features import RowDependencies, unavailable_detail

    dependencies = RowDependencies(computations)

    def read_row(rn, row):
        cells, previous_col = [], 0
        for node in row.findall(wb.tag("c")):
            location = node.get("r")
            n, col = wb.coordinates(location)
            if n != rn or col <= previous_col:
                raise ValueError("Source worksheet cell coordinate differs from its row or repeats an earlier column")
            previous_col = col
            cells.append((node, location, col))

        # Determine ownership before interpreting a cached value. Invalid date,
        # shared-string or Boolean caches owned by an unsupported calculation
        # are unavailable evidence, not a reason to discard unrelated tables.
        ownership = tuple(dependencies.for_row(rn))
        vals, unavailable = [], {}
        for node, location, col in cells:
            formula = node.find(wb.tag("f"))
            # A formatting-only cell does not establish a population member.
            # Preserve formula anchors and actual cached/stored content, while
            # representing wholly absent owned values through table metadata.
            if (formula is None and node.get("t") != "e" and node.findtext(wb.tag("v")) is None
                    and not any(text.text for text in node.iter(wb.tag("t")))):
                continue
            owner = next((feature for first, last, feature in ownership if first <= col <= last), None)
            if formula is not None or owner is not None:
                unavailable[location] = ("=" + (formula.text or "") if formula is not None
                                         else unavailable_detail(owner))
                val = None
            else:
                c = wb.read_cell(node, strings)
                val = c["value"]
                if c["data_type"] == "e":
                    unavailable[location] = str(val)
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
        info = {"unavailable_cells": unavailable} if unavailable else {}
        if merged and rn in merged:
            info["horizontal_merges"] = merged[rn]
        return rn, vals, info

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
            result = read_row(rn, row)
            row.clear()
            while row.getprevious() is not None:
                del row.getparent()[0]
            yield result


def _xlsx_tables(path, fmt):
    from .workbook_features import RowCoverage, RowDependencies, inspect_computations, unavailable_detail, unresolved_populations

    with zipfile.ZipFile(path) as package:
        root, links, layout = wb.package_layout(package)
        workbook_features = wb.uninterpreted_parts(package)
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

            folder, base = posixpath.split(part)
            relpath = posixpath.join(folder, "_rels", base + ".rels")
            links = (
                wb.relationships(package, part) if relpath in package.namelist() else {}
            )
            table_parts = [
                (target, wb.xml(package, target))
                for rel, target in links.values()
                if rel == "table"
            ]
            native = [node for _, node in table_parts]
            computations, merged = inspect_computations(package, part, table_parts)

            def sheet_rows():
                return _worksheet_rows(package, part, strings, date_styles, epoch, merged, computations)

            def with_features(entries, *, native_part=None, native_body=None, excluded=()):
                def population_metadata(metadata, coverage):
                    if native_part is not None:
                        ownership = body = native_body
                        if body is not None and coverage.left is not None:
                            body = (body[0], coverage.left, body[2], coverage.right)
                    else:
                        first = (metadata.get("header_row") or 0) + 1
                        ownership = (first, 1, 1048576, 16384)
                        last = coverage.ends[-1] if coverage.ends else 0
                        body_first = first if metadata.get("header_row") else coverage.spans[0][0] if coverage.spans else first
                        body = ((body_first, coverage.left, last, coverage.right)
                                if body_first <= last and coverage.left is not None else None)
                    unresolved = unresolved_populations(computations, coverage, ownership=ownership, body=body,
                                                        table_part=native_part, excluded=excluded)
                    if unresolved:
                        metadata["unresolved_population_ranges"] = unresolved

                yielded = False
                for sheet, columns, metadata, records in entries:
                    yielded = True
                    if workbook_features:
                        metadata["workbook_features"] = workbook_features
                    if computations:
                        metadata["computation_features"] = computations

                    def retained_records(records=records, metadata=metadata):
                        dependencies = RowDependencies(computations)
                        coverage = RowCoverage()
                        for row, values, evidence in records:
                            # Generated padding and known structural rows are
                            # not independent source fields. Observe substantive
                            # columns before adding absent owned-field markers.
                            role = evidence.get("row_role", "detail")
                            observed = (column for field, column in metadata.get("column_positions", {}).items()
                                        if _exists(values.get(field)) or field in evidence.get("unavailable_fields", {}))
                            coverage.observe(row, observed if role == "detail" or role.startswith("ambiguous_") else ())
                            # A known field can be absent beyond this row's last
                            # stored cell. Mask its declared ownership without
                            # creating every intervening worksheet column.
                            for first, last, feature in dependencies.for_row(row):
                                for field, column in metadata.get("column_positions", {}).items():
                                    if first <= column <= last:
                                        values[field] = None
                                        evidence.setdefault("unavailable_fields", {}).setdefault(field, {
                                            "cell": wb.address(row, column), "category": "unsupported",
                                            "detail": unavailable_detail(feature)})
                            yield row, values, evidence
                        population_metadata(metadata, coverage)

                    yield sheet, columns, metadata, retained_records()
                if not yielded:
                    metadata = {"format": fmt[1:], "record_type": "table", "header_row": None,
                                "column_positions": {}, "preamble": [], "structural_counts": {},
                                "ambiguous_structure_count": 0}
                    population_metadata(metadata, RowCoverage())
                    if metadata.get("unresolved_population_ranges"):
                        metadata["computation_features"] = computations
                        if workbook_features:
                            metadata["workbook_features"] = workbook_features
                        yield name, [], metadata, iter(())

            if not native:
                yield from with_features(_grid_tables(sheet_rows(), name, fmt[1:]))
                continue
            ranges = [wb.bounds(tbl.get("ref")) for tbl in native]
            for i, (ar1, ac1, ar2, ac2) in enumerate(ranges):
                if any(ar1 <= br2 and ar2 >= br1 and ac1 <= bc2 and ac2 >= bc1
                       for br1, bc1, br2, bc2 in ranges[i + 1:]):
                    raise ValueError("Overlapping native Excel tables duplicate source cells")
            for table_part, tbl in table_parts:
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

                body = (r1 + header_count, c1, r2 - totals, c2) if r1 + header_count <= r2 - totals else None
                yield from with_features([(name, headings, meta, records())], native_part=table_part, native_body=body)
            # A named table does not turn the rest of the worksheet into an
            # authorized exclusion. Mask only declared cells, leaving physical
            # positions and unavailable formula locations intact.
            outside = (
                _outside_native_row(row, ranges)
                for row in sheet_rows()
            )
            for sheet, columns, meta, records in with_features(_grid_tables(outside, name, fmt[1:]), excluded=ranges):
                first = next(records, None)
                # A sole title above all native ranges already exists verbatim
                # in each native table's preamble. It is context, not a second
                # empty transaction population. Every other residual stays.
                context_only = (
                    first is None and meta["header_row"] is not None and meta["header_row"] < min(r[0] for r in ranges)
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
        if first == "{":
            from .source_json import has_named_arrays, iter_named_arrays

            if has_named_arrays(source, _json_decoder()):
                for name, rows in iter_named_arrays(source, _json_decoder()):
                    yield table(name, enumerate(rows, 1))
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
    if fmt in source_snapshots.FORMATS:
        return source_snapshots.read(path, fmt)
    if fmt in {".csv", ".tsv"}:
        return _csv_tables(path, fmt)
    if fmt == ".xls":
        from .source_binary import binary_tables

        return binary_tables(path)
    if fmt == ".xlsb":
        from .source_xlsb import xlsb_tables

        return xlsb_tables(path)
    if fmt in {".xlsx", ".xlsm", ".xltx", ".xltm"}:
        return _xlsx_tables(path, fmt)
    if fmt in {".json", ".jsonl", ".ndjson"}:
        return _json_tables(path, fmt)
    if fmt in {".ods", ".xml"}:
        from .source_interchange import interchange_tables

        return interchange_tables(path, fmt)
    return _text_tables(path, fmt)


def _build_index(snapshot, fmt, storage, sha):
    return storage.add(sha, fmt, _tables(snapshot, fmt))


def _stat_identity(value):
    # Compare this full signature only between calls to the SAME stat API.
    # CPython Windows 3.12 path stat reports birthtime in st_ctime_ns, while
    # fstat can report ChangeTime (python/cpython#157671). Cross-API file
    # identity is checked separately with samestat, not timestamp equality.
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _redirected_source(value):
    # Windows junctions and other reparse points are not necessarily reported
    # as symbolic links. A selected tree must not silently traverse them into
    # another folder, device or cloud placeholder. Inspect without following.
    return stat.S_ISLNK(value.st_mode) or bool(getattr(value, "st_file_attributes", 0) & 0x400)


def _check_snapshot_source(path, source, handle_before, path_before):
    if (handle_before != _stat_identity(os.fstat(source.fileno()))
            or path_before != _stat_identity(path.stat(follow_symlinks=False))):
        raise ValueError("Source file changed during snapshot")


def _snapshot(path, cache, verified=None):
    source_snapshots.check_single_database(path)
    # Hash each real source file, including equal-content copies. Only create a
    # retained file for new content; duplicate paths still get distinct IDs.
    with path.open("rb") as source:
        opened, located = os.fstat(source.fileno()), path.stat(follow_symlinks=False)
        if (not stat.S_ISREG(opened.st_mode) or not stat.S_ISREG(located.st_mode)
                or _redirected_source(located)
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
            if content_digest(target) != sha:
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
            publish_content(name, target, sha)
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
    source_snapshots.check_single_database(path)
    return sha, target


def _office_owner_record(name, snapshot):
    """Excel's fixed owner record: length + 54 ANSI bytes, WCHAR length + 54 WCHARs."""
    if not name.startswith("~$") or not name.lower().endswith((".xlsx", ".xlsm", ".xltx", ".xltm", ".xlsb")):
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


def index_sources(root, cache_dir, emit=None, *, include_hidden=True):
    folder, cache = Path(root).resolve(), Path(cache_dir).resolve()
    if folder == cache:
        raise ValueError("Source and cache must be separate directories")
    if not folder.is_dir():
        raise ValueError("Source root is not an accessible directory")
    cache.mkdir(parents=True, exist_ok=True)
    # Returning inside the context still finalizes every pending descriptor
    # before the caller can consume the inventory. Failed shard publication
    # raises instead of returning tables with incomplete commitments.
    with ShardWriter(cache, INDEX_VERSION) as storage:
        return _index_sources(folder, cache, storage, emit, include_hidden=include_hidden)


def _index_sources(root, cache_dir, storage, emit=None, *, include_hidden=True):
    folder = Path(root).resolve()
    cache = Path(cache_dir).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    if folder == cache:
        raise ValueError("Source and cache must be separate directories")
    if not folder.is_dir():
        raise ValueError("Source root is not an accessible directory")
    files, tables, errors = [], [], []
    verified_snapshots, descriptors = OrderedDict(), OrderedDict()
    archive_budget = None

    def index_snapshot(entry, snapshot, depth=0):
        nonlocal archive_budget
        rel, sha = entry["path"], entry["sha256"]
        fmt = Path(rel).suffix.lower()
        archived = archive_format(rel)
        if archived:
            if archive_budget is None:
                archive_budget = ArchiveBudget()
            entry.update(status="archive", archive_contract=ARCHIVE_CONTRACT, archive_depth=depth, archive_members=[])
            first_file, first_table, first_error = len(files), len(tables), len(errors)
            try:
                # Close every decoder, verify its exit/CRC and finish the
                # container before admitting even the first child. Slow row
                # indexing must not consume the shared decompression deadline.
                children = []
                with archive_budget.decoding():
                    for member, size, stream in archive_members(snapshot, archived, archive_budget, depth):
                        identity = {"name": member, "bytes": size, "directory": stream is None}
                        if stream is not None:
                            member_sha, retained = retain_member(stream, size, archive_budget, cache)
                            identity["sha256"] = member_sha
                            children.append((member, member_sha, retained))
                        entry["archive_members"].append(identity)
                for member, member_sha, retained in children:
                    child = {"path": rel + "!/" + member, "sha256": member_sha, "snapshot_path": str(retained),
                             "status": "indexed", "error": None, "table_ids": [],
                             "archive_parent": rel, "archive_parent_sha256": sha}
                    files.append(child)
                    process_snapshot(child, retained, depth + 1)
            except Exception:
                # An incomplete container cannot lend even a prefix population
                # to a financial task. Preserve its bytes and explicit failure.
                del files[first_file:]
                del tables[first_table:]
                del errors[first_error:]
                entry["archive_members"] = []
                raise
        elif _office_owner_record(Path(rel).name, snapshot):
            entry.update(status="non_source", reason="Office owner metadata")
        elif fmt not in FORMATS:
            entry.update(status="unsupported", error=f"Unsupported format {fmt or '(no extension)'}")
        else:
            key = (sha, fmt)
            cached = descriptors.get(key)
            if cached is None:
                cached = storage.find(sha, fmt)
                if cached is None:
                    cached = _build_index(snapshot, fmt, storage, sha)
                descriptors[key] = cached
                if len(descriptors) > 256:
                    descriptors.popitem(last=False)
            else:
                descriptors.move_to_end(key)
            details = cached.details
            for n, description in details:
                table_id = hashlib.sha256(encoded([rel, sha, n]).encode()).hexdigest()
                table = {**description, "id": table_id, "path": rel, "sha256": sha, "table_no": n}
                cached.bind(table)
                tables.append(table)
                entry["table_ids"].append(table_id)
            if not details:
                entry.update(status="empty", error="No table or text records available")
            elif fmt in {".pdf", ".docx", ".txt"}:
                entry.update(status="text_only")

    def report_entry(entry):
        if entry["error"]:
            errors.append({"path": entry["path"], "category": entry["status"], "message": entry["error"]})
        if emit:
            emit({"message": "Indexed source", "path": entry["path"], "status": entry["status"], "completed": len(files)})

    def process_snapshot(entry, snapshot, depth=0):
        try:
            index_snapshot(entry, snapshot, depth)
        except Exception as exc:
            from .source_binary import UnsupportedBinaryWorkbook
            from .source_xlsb import UnsupportedXlsbWorkbook
            entry.update(status="unsupported" if isinstance(exc, (UnsupportedBinaryWorkbook, UnsupportedXlsbWorkbook, source_snapshots.UnsupportedSnapshot)) else "processing_failure", error=str(exc))
        report_entry(entry)

    def traversal_error(exc):
        errors.append(
            {
                "path": os.path.relpath(exc.filename, folder),
                "category": "processing_failure",
                "message": str(exc),
            }
        )

    if type(include_hidden) is not bool:
        raise ValueError("Hidden source inclusion must be boolean")
    excluded_hidden = []

    def hidden(path, attributes):
        return not include_hidden and (path.name.startswith(".") or
            bool(getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN))

    for sub, dirs, names in os.walk(folder, onerror=traversal_error):
        for d in list(dirs):
            loc = Path(sub) / d
            try:
                attributes = loc.stat(follow_symlinks=False)
                if hidden(loc, attributes):
                    excluded_hidden.append(loc.relative_to(folder).as_posix() + "/")
                    dirs.remove(d)
                    continue
                redirected = _redirected_source(attributes)
            except OSError as exc:
                dirs.remove(d)
                traversal_error(exc)
                continue
            if redirected:
                dirs.remove(d)
                errors.append(
                    {
                        "path": loc.relative_to(folder).as_posix(),
                        "category": "unsupported",
                        "message": "Directory symlink or reparse point excluded",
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
                located = path.stat(follow_symlinks=False)
                if hidden(path, located):
                    files.pop()
                    excluded_hidden.append(rel)
                    continue
                if _redirected_source(located) or not stat.S_ISREG(located.st_mode):
                    raise ValueError("Source is not a regular local file")
                sha, snapshot = _snapshot(path, cache, verified_snapshots)
                entry.update(sha256=sha, snapshot_path=str(snapshot))
                index_snapshot(entry, snapshot)
            except Exception as exc:
                from .source_binary import UnsupportedBinaryWorkbook
                from .source_xlsb import UnsupportedXlsbWorkbook
                entry.update(status="unsupported" if isinstance(exc, (UnsupportedBinaryWorkbook, UnsupportedXlsbWorkbook, source_snapshots.UnsupportedSnapshot)) else "processing_failure",
                             error=str(exc))
            report_entry(entry)
    fingerprint = inventory_fingerprint(files, errors, INDEX_VERSION)
    return {
        "root": str(folder),
        **({"excluded_hidden": excluded_hidden, "include_hidden_sources": False} if not include_hidden else {}),
        "index_version": INDEX_VERSION,
        **({"archive_contract": ARCHIVE_CONTRACT} if archive_budget is not None else {}),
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
    for row, values, extra in iter_rows(table, relation):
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


def _retained_grid_rows(inventory, table):
    """Reconstruct only requested physical rows from the captured row store."""
    positions = table.get("metadata", {}).get("column_positions", {})
    if any(type(position) is not int or not 1 <= position <= 16384 for position in positions.values()):
        raise ValueError("Retained source header contains an invalid physical column")
    width = max(positions.values(), default=0)
    readers = (iter_records(inventory, table["id"]), iter_structural_records(inventory, table["id"]))
    previous = None
    try:
        for record in heapq.merge(*readers, key=lambda item: item["row"]):
            if record["row"] == previous:
                continue  # An ambiguous row belongs to both captured relations.
            previous = record["row"]
            values = [None] * width
            for name, position in positions.items():
                values[position - 1] = record["values"].get(name)
            evidence = dict(record["evidence"])
            evidence["unavailable_cells"] = {
                **{detail["cell"]: detail["detail"] for detail in evidence.get("unavailable_fields", {}).values()},
                **evidence.get("unavailable_cells", {}),
            }
            yield record["row"], values, evidence
    finally:
        for reader in readers:
            reader.close()


def verify_inventory_integrity(inventory, *, require_current_reader=False):
    """Check every persisted evidence and index byte before receipt reuse or commit.

    The application separately commits the inventory JSON itself. Original user
    source files may change after a run begins; the run's retained snapshots may not.
    Unsupported/text-only files are included because they belong to the inspected
    population even when no executable table refers to them.

    Ordinary historical readback keeps its byte-integrity contract. Execution
    and publication additionally set ``require_current_reader`` so an older
    extraction cannot silently reuse newly recognized computational caches or
    a header boundary that omitted possible source records.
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
    verify_membership(inventory)
    if require_current_reader:
        for source in files:
            if archive_format(source["path"]) and source.get("archive_contract") != ARCHIVE_CONTRACT and source.get("status") == "unsupported":
                raise SourceCompatibilityError(inventory.get("index_version"), source["path"],
                                               {"feature": "archive_member_population", "required_archive_contract": ARCHIVE_CONTRACT})
    if require_current_reader and inventory.get("index_version") != INDEX_VERSION:
        from .workbook_features import first_snapshot_computation, first_snapshot_text_difference

        inspected = set()
        for source in files:
            fmt = Path(source["path"]).suffix.lower()
            identity = (source.get("sha256"), fmt)
            if (not source.get("table_ids") or fmt not in {".xlsx", ".xlsm", ".xltx", ".xltm"}
                    or identity in inspected):
                continue
            inspected.add(identity)
            try:
                feature = first_snapshot_computation(source["snapshot_path"],
                                                     previous_index_version=inventory.get("index_version"))
                if feature is None:
                    feature = first_snapshot_text_difference(source["snapshot_path"])
            except (ValueError, KeyError, ET.XMLSyntaxError, zipfile.BadZipFile) as exc:
                feature = {"feature": "uninterpretable_source_declaration", "reason": str(exc)}
            if feature is not None:
                raise SourceCompatibilityError(inventory.get("index_version"), source["path"], feature)
        for table in inventory.get("tables", []):
            with closing(_retained_grid_rows(inventory, table)) as rows:
                candidate = retained_header_candidate(table.get("metadata", {}), rows)
            if candidate is not None:
                feature = {"feature": "inferred_header_boundary", "sheet": table.get("sheet"),
                           "row": candidate["row"], "table_id": table["id"],
                           "reason": "The retained header or preamble may contain source records omitted by its reader"}
                raise SourceCompatibilityError(inventory.get("index_version"), table["path"], feature)
