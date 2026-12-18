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
import re
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from collections import OrderedDict
from contextlib import closing, contextmanager
from contextvars import ContextVar
from decimal import Decimal
from time import monotonic as _progress_clock
from pathlib import Path

from lxml import etree as ET
from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel

from . import source_snapshots
from .source_signatures import detected_workbook
from .source_tree import walk_topdown
from . import workbooks as wb
from .source_grid import grid_tables as _grid_tables, retained_header_candidate
from .source_store import ShardWriter, content_digest, iter_rows, publish_content
from .source_archives import ARCHIVE_CONTRACT, ArchiveBudget, archive_format, members as archive_members, retain_member, verify_membership

INDEX_VERSION = "v25"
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
        identity = [entry["path"], entry.get("sha256"), entry["status"]]
        if "detected_format" in entry:
            identity.append(entry["detected_format"])
        if entry.get("extracted_copy"):
            identity.append({"extracted_copy": True})
        digest.update(encoded(identity).encode())
    digest.update(b"],")
    digest.update(encoded(errors).encode())
    digest.update(b"]")
    return digest.hexdigest()


def _exists(value):
    return value is not None and value != ""


def _declared_separator(sample, fmt):
    # A directive is the entire first physical line. It remains in the raw
    # row stream so source coordinates and the original evidence do not move.
    first = sample.partition("\n")[0].partition("\r")[0]
    if not first.casefold().startswith("sep="):
        return None
    value = first[4:]
    if (len(value) != 1 or value in {'"', '='} or value.isalnum()
            or (value != "\t" and not value.isprintable())):
        raise ValueError("Invalid sep= declaration. Use one printable separator or tab, excluding letters, digits, = and double quote.")
    if fmt == ".tsv" and value != "\t":
        raise ValueError("The sep= declaration conflicts with the tab-separated TSV format.")
    return value


def _csv_delimiter(sample):
    declared = _declared_separator(sample, ".csv")
    if declared is not None:
        return declared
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


def _csv_encoding(path):
    with open(path, "rb") as binary:
        prefix = binary.read(4)
    return (
        "utf-32" if prefix.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"))
        else "utf-16" if prefix.startswith((b"\xff\xfe", b"\xfe\xff"))
        else "utf-8-sig"
    )


def _csv_tables(path, fmt):
    encoding = _csv_encoding(path)
    with open(path, "r", encoding=encoding, newline="") as source:
        sample = source.read(65536)
        source.seek(0)
        declared = _declared_separator(sample, fmt)
        delimiter = declared or ("\t" if fmt == ".tsv" else _csv_delimiter(sample))
        reader = csv.reader(
            source, delimiter=delimiter, strict=True
        )

        def rows():
            split_body = False
            while True:
                start = reader.line_num + 1
                row = next(reader, None)
                if row is None:
                    if declared and not split_body:
                        raise ValueError("The sep= separator does not divide any following record into fields.")
                    return
                if start > 1 and len(row) > 1:
                    split_body = True
                yield start, row, {"line_end": reader.line_num}

        for sheet, columns, meta, records in _grid_tables(rows(), None, fmt[1:]):
            meta.update(encoding=encoding, delimiter=delimiter)
            if declared is not None:
                meta["separator_directive"] = {"row": 1, "separator": delimiter}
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
    fixed_width = {loc: detail for loc, detail in evidence.pop("fixed_width_cells", {}).items()
                   if not any(left <= wb.coordinates(loc)[1] <= right for left, right in covered)}
    if fixed_width:
        evidence["fixed_width_cells"] = fixed_width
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


_ZERO_SECTION = re.compile(
    r"(?:\[(?:black|blue|cyan|green|magenta|red|white|yellow|color ?(?:[1-9]|[1-4]\d|5[0-6])|[<>=][^\]]+)\])*"
    r"(0{2,255})", re.I)


def _section_width(code, value):
    """Only a pure zero mask with optional colour and validated condition."""
    from .number_formats import analyze_number_format

    section = analyze_number_format(code, value)
    match = _ZERO_SECTION.fullmatch(section.get("section_code", ""))
    return len(match[1]) if match else 0


def _zero_masks(styles):
    """Compile the positive and zero sections without rounding a source number."""
    if styles is None:
        return {}
    codes = {int(node.get("numFmtId")): node.get("formatCode", "")
             for node in styles.findall(wb.tag("numFmts") + "/" + wb.tag("numFmt"))}
    masks = {}
    for index, xf in enumerate(styles.findall(wb.tag("cellXfs") + "/" + wb.tag("xf"))):
        code = codes.get(int(xf.get("numFmtId", "0")), "")
        if 2 <= len(code) <= 255 and not code.strip("0"):
            masks[index] = len(code)
        elif "00" in code and len(code) <= 255 and (";" in code or "[" in code):
            # Preserve the parser's handling of escaped and quoted semicolons.
            # Only conditional masks need per-value section selection.
            if re.search(r"\[[<>=]", code):
                masks[index] = code
            else:
                widths = (_section_width(code, 1), _section_width(code, 0))
                if any(widths):
                    masks[index] = widths
    return masks


def _display_width(mask, value):
    if isinstance(mask, int):
        return mask
    if isinstance(mask, tuple):
        positive, zero = mask
        return zero if Decimal(value).is_zero() else positive
    return _section_width(mask, value)


def _date_styles(styles):
    formats = {**BUILTIN_FORMATS, **{int(n.get("numFmtId")): n.get("formatCode")
                                    for n in styles.iter(wb.tag("numFmt"))}}
    return {i for i, xf in enumerate(styles.findall(wb.tag("cellXfs") + "/" + wb.tag("xf")))
            if is_date_format(formats.get(int(xf.get("numFmtId", "0")), ""))}


def _fictitious_date(value, epoch):
    # Check the stored decimal before binary conversion or millisecond
    # rounding. Excel's 1900 leap-year bug spans the entire fictitious day.
    return epoch == CALENDAR_WINDOWS_1900 and 60 <= Decimal(value) < 61


def _padded_integer(value, width):
    from decimal import InvalidOperation
    if not isinstance(value, str) or not 2 <= width <= 255 or len(value) > 512:
        return value
    try:
        number = Decimal(value)
        if (not number.is_finite() or number.is_signed() or number.adjusted() >= width
                or number != number.to_integral_value()):
            return value
        return str(int(number)).zfill(width)
    except (InvalidOperation, ValueError):
        return value


def _worksheet_rows(package, part, strings, date_styles, epoch, merged=None, computations=(), zero_masks=None):
    from .workbook_features import RowDependencies, unavailable_detail

    dependencies = RowDependencies(computations)
    cell_tag, formula_tag, value_tag, text_tag = map(wb.tag, ("c", "f", "v", "t"))

    def read_row(rn, row):
        cells, previous_col = [], 0
        suffix = str(rn)
        for node in row.iterchildren(cell_tag):
            location = node.get("r")
            # The next canonical address proves both row and column in a
            # contiguous run. Gaps and malformed addresses take the full check.
            col = previous_col + 1
            if col > 16384 or location != get_column_letter(col) + suffix:
                n, col = wb.coordinates(location)
                if n != rn or col <= previous_col:
                    raise ValueError("Source worksheet cell coordinate differs from its row or repeats an earlier column")
            previous_col = col
            # A style-only cell has no formula, value or inline text. Check
            # its address above even if there is no value to retain. An error
            # cell without a cache must still be recorded as unavailable.
            if not len(node) and node.get("t") != "e":
                continue
            cells.append((node, location, col))

        # Determine ownership before interpreting a cached value. Invalid date,
        # shared-string or Boolean caches owned by an unsupported calculation
        # are unavailable evidence, not a reason to discard unrelated tables.
        ownership = tuple(dependencies.for_row(rn))
        vals, unavailable, fixed_width = [], {}, {}
        for node, location, col in cells:
            literal = node[0] if len(node) == 1 and node[0].tag == value_tag else None
            formula = None if literal is not None else node.find(formula_tag)
            # A formatting-only cell does not establish a population member.
            # Preserve formula anchors and actual cached/stored content, while
            # representing wholly absent owned values through table metadata.
            owner = None
            if formula is None:
                kind = node.get("t", "n")
                raw = (literal.text or "") if literal is not None else node.findtext(value_tag)
                if kind != "e" and raw is None and not any(text.text for text in node.iter(text_tag)):
                    continue
                if ownership:
                    owner = next((f for first, last, f in ownership if first <= col <= last), None)
            if formula is not None or owner is not None:
                unavailable[location] = ("=" + (formula.text or "") if formula is not None
                                         else unavailable_detail(owner))
                val = None
            else:
                # Reuse the inspected XML without re-reading formula and
                # value nodes or materializing a full template cell record.
                val = wb.decode_cell_value(node, strings, kind, raw)
                style = int(node.get("s", "0"))
                if kind == "e":
                    unavailable[location] = str(val)
                    val = None
                elif val is None:
                    continue
                elif kind == "n" and style in date_styles:
                    if _fictitious_date(val, epoch):
                        unavailable[location] = f"Excel serial {val} falls on the fictitious date 1900-02-29"
                        val = None
                    else:
                        stamp = from_excel(float(val), epoch)
                        val = (
                            stamp.date().isoformat()
                            if isinstance(stamp, dt.datetime) and stamp.time() == dt.time()
                            else stamp.isoformat()
                        )
                elif kind == "n" and zero_masks and style in zero_masks:
                    width = _display_width(zero_masks[style], val)
                    displayed = _padded_integer(val, width)
                    if displayed != val:
                        fixed_width[location] = {"stored": val, "mask": "0" * width}
                        val = displayed
            if col > len(vals):
                vals.extend([None] * (col - len(vals)))
            vals[col - 1] = val
        info = {"unavailable_cells": unavailable} if unavailable else {}
        if fixed_width:
            info["fixed_width_cells"] = fixed_width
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


_row_progress = ContextVar("worksheet_progress", default=None)


def _sheet_progress(emit, field, label):
    """Throttle each worksheet pass without counting a file as finished."""
    previous = _progress_clock()

    def report(seen):
        nonlocal previous
        now = _progress_clock()
        if now - previous >= 2:
            emit({"phase": "indexing", field: seen,
                  "message": f"{label} · {seen:,} rows scanned in this worksheet pass."})
            previous = now

    return report


def _show_rows(rows, emit):
    report = _sheet_progress(emit, "worksheet_rows", "Reading Excel data")
    for seen, row in enumerate(rows, 1):
        if seen % 256 == 0:
            report(seen)
        yield row


@contextmanager
def _native_streams(sheet_rows, ranges):
    """Read a multi-table sheet once, preserving native table order and context.

    Each native iterator needs its own body and every unowned row above
    its heading. Keep those rows in separate ordered streams so a late
    table never walks the bodies of all earlier tables. A single native
    table retains the original streaming path without scratch storage.
    """
    if len(ranges) == 1:
        def single(first, last):
            for row in sheet_rows():
                if row[0] > last:
                    break
                yield _outside_native_row(row, ranges) if row[0] < first else row

        yield single, lambda: (_outside_native_row(row, ranges) for row in sheet_rows())
        return

    # An empty SQLite filename creates one private temporary database that
    # SQLite removes on close. Bound its page cache independently of sheet
    # length. Only strings, booleans and nulls occur in decoded cell data.
    with closing(sqlite3.connect("")) as spool:
        spool.execute("PRAGMA cache_size=-2048")
        spool.execute("CREATE TABLE body(n INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
        spool.execute("CREATE TABLE residual(n INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
        pending = iter(sorted(ranges))
        following = next(pending, None)
        active = []
        for number, values, evidence in sheet_rows():
            active = [area for area in active if area[2] >= number]
            while following is not None and following[0] <= number:
                if following[2] >= number:
                    active.append(following)
                following = next(pending, None)
            if not values and not evidence.get("unavailable_cells"):
                continue
            if active:
                spool.execute("INSERT INTO body VALUES(?, ?)", (number, encoded([values, evidence])))
            _, remaining, info = _outside_native_row((number, values, evidence), active)
            if any(_exists(value) for value in remaining) or info.get("unavailable_cells"):
                spool.execute("INSERT INTO residual VALUES(?, ?)", (number, encoded([remaining, info])))
        spool.commit()

        def residual(before=1048577):
            for number, data in spool.execute("SELECT n,payload FROM residual WHERE n < ? ORDER BY n", (before,)):
                values, evidence = json.loads(data)
                yield number, values, evidence

        def native(first, last):
            yield from residual(first)
            for number, data in spool.execute(
                    "SELECT n,payload FROM body WHERE n BETWEEN ? AND ? ORDER BY n", (first, last)):
                values, evidence = json.loads(data)
                yield number, values, evidence

        yield native, residual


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
        date_styles, zero_masks = set(), {}
        if styles_part:
            styles = wb.xml(package, styles_part)
            zero_masks = _zero_masks(styles)
            date_styles = _date_styles(styles)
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
            progress = _row_progress.get()
            report = _sheet_progress(progress, "feature_rows", "Checking Excel formulas and merges") if progress else None
            computations, merged = inspect_computations(package, part, table_parts, row_progress=report)

            def sheet_rows():
                rows = _worksheet_rows(package, part, strings, date_styles, epoch, merged, computations, zero_masks)
                return _show_rows(rows, progress) if progress else rows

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
            with _native_streams(sheet_rows, ranges) as (native_rows, residual_rows):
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
                        for row, vals, extra in native_rows(r1, r2):
                            if row < r1 + header_count:
                                if row < r1:
                                    if any(_exists(value) for value in vals) or extra.get("unavailable_cells"):
                                        meta["preamble"].append({"row": row, "values": vals, **extra})
                                continue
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
                                fixed_width = {loc: detail for loc, detail in extra.get("fixed_width_cells", {}).items()
                                               if c1 <= wb.coordinates(loc)[1] <= c2}
                                if fixed_width:
                                    evidence["fixed_width_cells"] = fixed_width
                                if row > r2 - totals:
                                    evidence.update(row_role="declared_total", role_reason="Native Excel table totalsRowCount")
                                    meta["structural_counts"]["declared_total"] = 1
                                yield row, record, evidence

                    body = (r1 + header_count, c1, r2 - totals, c2) if r1 + header_count <= r2 - totals else None
                    yield from with_features([(name, headings, meta, records())], native_part=table_part, native_body=body)
                # A named table does not turn the rest of the worksheet into an
                # authorized exclusion. Mask only declared cells, leaving physical
                # positions and unavailable formula locations intact.
                outside = residual_rows()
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
    from .source_json import nested_scalar_fields

    def table(name, rows):
        columns, seen = [], set()
        original_names, derived_names = set(), {}
        metadata = {
            "format": fmt[1:],
            "record_type": "table",
            "position": "line" if fmt != ".json" else "one_based_item",
        }

        def admit(key):
            if key not in seen:
                seen.add(key)
                columns.append(key)

        def records():
            for i, val in rows:
                if not isinstance(val, dict):
                    raise ValueError(f"Expected an object at record {i}")
                # Keep the original value and record grain. A reversible
                # JSON Pointer exposes nested object scalars; arrays are not
                # exploded, copied into other rows or silently summed.
                for key in val:
                    if key in derived_names:
                        raise ValueError("A literal JSON field collides with a derived JSON Pointer column")
                    original_names.add(key)
                    admit(key)
                fields, pointers = {}, {}
                for key, pointer, value in nested_scalar_fields(val):
                    if key in original_names:
                        raise ValueError("A derived JSON Pointer column collides with a literal JSON field")
                    if derived_names.setdefault(key, pointer) != pointer:
                        raise ValueError("Ambiguous nested JSON field identity")
                    admit(key)
                    fields[key] = value
                    pointers[key] = pointer
                if pointers:
                    metadata["json_pointer_columns"] = derived_names
                    yield i, {**val, **fields}, {"json_pointers": pointers}
                else:
                    yield i, val, {}

        return name, columns, metadata, records()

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
    if fmt == ".docx":
        from .source_word import word_tables
        return word_tables(path)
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


def index_sources(root, cache_dir, emit=None, *, include_hidden=True, generated_evidence=()):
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
        token = _row_progress.set(emit)
        try:
            return _index_sources(folder, cache, storage, emit, include_hidden=include_hidden, generated_evidence=generated_evidence)
        finally:
            _row_progress.reset(token)


def _index_sources(root, cache_dir, storage, emit=None, *, include_hidden=True, generated_evidence=()):
    from .source_artifacts import GeneratedArtifacts, MARKERS
    selected = GeneratedArtifacts(generated_evidence).selected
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

    def index_snapshot(entry, snapshot, artifacts, depth=0):
        nonlocal archive_budget
        if artifacts.classify(entry, snapshot):
            return
        rel, sha = entry["path"], entry["sha256"]
        fmt = Path(rel).suffix.lower()
        archived = archive_format(rel)
        if not archived:
            detected = detected_workbook(snapshot, fmt)
            if detected:
                entry["detected_format"] = fmt = detected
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
                member_artifacts = GeneratedArtifacts(selected)
                for member, member_sha, retained in children:
                    if member.rpartition("/")[2] in MARKERS:
                        member_artifacts.register(rel + "!/" + member, member_sha, retained)
                for member, member_sha, retained in children:
                    child = {"path": rel + "!/" + member, "sha256": member_sha, "snapshot_path": str(retained),
                             "status": "indexed", "error": None, "table_ids": [],
                             "archive_parent": rel, "archive_parent_sha256": sha}
                    files.append(child)
                    process_snapshot(child, retained, member_artifacts, depth + 1)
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
                if "detected_format" in entry:
                    table["detected_format"] = entry["detected_format"]
                cached.bind(table)
                tables.append(table)
                entry["table_ids"].append(table_id)
            if not details:
                entry.update(status="empty", error="No table or text records available")
            elif all(description["metadata"].get("record_type") == "text" for _, description in details):
                entry.update(status="text_only")

    def report_entry(entry):
        if entry["error"]:
            errors.append({"path": entry["path"], "category": entry["status"], "message": entry["error"]})
        if emit:
            emit({"message": "Indexed source", "path": entry["path"], "status": entry["status"], "completed": len(files)})

    def process_snapshot(entry, snapshot, artifacts, depth=0):
        try:
            index_snapshot(entry, snapshot, artifacts, depth)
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

    for sub, dirs, names in walk_topdown(folder, onerror=traversal_error):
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
        # Inventory markers before classifying siblings, without reordering
        # any source identities. Use the same retained bytes for both steps.
        artifacts = GeneratedArtifacts(selected)
        markers = {}
        for name in MARKERS.intersection(names):
            path = Path(sub) / name
            try:
                located = path.stat(follow_symlinks=False)
                if hidden(path, located) or _redirected_source(located) or not stat.S_ISREG(located.st_mode):
                    continue
                markers[name] = _snapshot(path, cache, verified_snapshots)
                artifacts.register(path.relative_to(folder).as_posix(), *markers[name])
            except (OSError, ValueError, source_snapshots.UnsupportedSnapshot) as exc:
                markers[name] = exc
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
                retained = markers.get(name)
                if isinstance(retained, Exception):
                    raise retained
                sha, snapshot = retained or _snapshot(path, cache, verified_snapshots)
                entry.update(sha256=sha, snapshot_path=str(snapshot))
                index_snapshot(entry, snapshot, artifacts)
            except Exception as exc:
                from .source_binary import UnsupportedBinaryWorkbook
                from .source_xlsb import UnsupportedXlsbWorkbook
                entry.update(status="unsupported" if isinstance(exc, (UnsupportedBinaryWorkbook, UnsupportedXlsbWorkbook, source_snapshots.UnsupportedSnapshot)) else "processing_failure",
                             error=str(exc))
            report_entry(entry)
    if archive_budget is not None:
        from .source_archives import reconcile_mirrors
        reconcile_mirrors(files, tables, errors, emit)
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
    with closing(iter_rows(table, relation)) as rows:
        for row, values, extra in rows:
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


def _changed_numeric_display(path, previous_version):
    """Scan retained literals only. An unused style or a formula cache is inert."""
    from .workbook_features import RowDependencies, _relationships, inspect_computations

    with zipfile.ZipFile(path) as package:
        root, links, sheets = wb.package_layout(package)
        part = next((name for kind, name in links.values() if kind == "styles"), None)
        if not part:
            return None
        styles = wb.xml(package, part)
        widths = _zero_masks(styles)
        if previous_version in {"v19", "v20", "v21", "v22", "v23", "v24"}:
            # v19 already handled plain masks like 0000.
            widths = {index: mask for index, mask in widths.items() if not isinstance(mask, int)}
        props = root.find(wb.tag("workbookPr"))
        mac = props is not None and props.get("date1904") in ("1", "true")
        dates = _date_styles(styles)
        if (mac or not dates) and not widths:
            return None
        for name, _, kind, part in sheets:
            if kind != "worksheet":
                continue
            dependencies = None
            with package.open(part) as stream:
                for _, node in ET.iterparse(stream, events=("end",), tag=wb.tag("row"),
                                            resolve_entities=False, no_network=True, load_dtd=False):
                    for cell in node.iterchildren(wb.tag("c")):
                        if cell.get("t", "n") != "n" or cell.find(wb.tag("f")) is not None:
                            continue
                        raw = cell.findtext(wb.tag("v"))
                        if not raw:
                            continue
                        style = int(cell.get("s", "0"))
                        if not mac and style in dates and _fictitious_date(raw, CALENDAR_WINDOWS_1900):
                            feature = {"feature": "fictitious_excel_date"}
                        elif style in widths and style not in dates:
                            width = _display_width(widths[style], raw)
                            if _padded_integer(raw, width) == raw:
                                continue
                            feature = {"feature": "fixed_width_numeric_display", "width": width}
                        else:
                            continue
                        # A follower of an array or computed column has no <f>
                        # of its own. Establish ownership before invalidating it.
                        if dependencies is None:
                            tables = [(target, wb.xml(package, target))
                                      for rel, target in _relationships(package, part).values() if rel == "table"]
                            dependencies = RowDependencies(inspect_computations(package, part, tables)[0])
                        row, col = wb.coordinates(cell.get("r"))
                        if not any(first <= col <= last for first, last, _ in dependencies.for_row(row)):
                            return {**feature, "sheet": name, "cell": cell.get("r")}
                    node.clear()
                    while node.getprevious() is not None:
                        del node.getparent()[0]
    return None


def _changed_grid_layout(inventory, table):
    """Detect prior short lookahead or split parent headings without revising stored evidence."""
    meta = table["metadata"]
    if "header_values" not in meta or meta.get("native_range"):
        return None
    from .source_grid import _merged_paths, _singleton_text

    candidate = meta.get("header_candidate") or {}
    merged = not meta.get("header_paths") and any(len(r.get("horizontal_merges", ())) >= 2
                                                  for r in [candidate, *meta.get("preamble", [])])
    long_prefix = (table.get("row_count", 0) > 64 and not meta.get("preamble_count")
                   and sum(v not in (None, "") for v in candidate.get("values", [])) <= 1)
    if merged or long_prefix:
        with closing(_retained_grid_rows(inventory, table)) as stream:
            for index, row in enumerate(stream):
                if _singleton_text(row):
                    continue
                if index >= 64 and long_prefix:
                    return {"feature": "long_source_preamble", "sheet": table.get("sheet"), "row": row[0]}
                if merged and _merged_paths([row, *itertools.islice(stream, 1)]):
                    return {"feature": "merged_header_hierarchy", "sheet": table.get("sheet"), "row": row[0]}
                break
    return None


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
            if "detected_format" in source:
                detected = detected_workbook(source["snapshot_path"], Path(source["path"]).suffix.lower())
                if archive_format(source["path"]) or not detected or detected != source["detected_format"]:
                    raise ValueError("Detected source format does not match the retained workbook signature")
        elif source.get("status") != "processing_failure":
            raise ValueError(f"Source {source['path']} has no retained evidence snapshot")
    table_ids = set()
    for table in inventory.get("tables", []):
        source = by_path.get(table.get("path"))
        if (not source or source.get("sha256") != table.get("sha256")
                or source.get("detected_format") != table.get("detected_format")
                or table.get("id") not in source.get("table_ids", [])
                or table.get("id") in table_ids):
            raise ValueError("A source table does not match the retained source inventory")
        table_ids.add(table["id"])
        verify(table.get("data_path"), table.get("index_sha256"), f"Source index {table['path']}")
    if table_ids != {ident for source in files for ident in source.get("table_ids", [])}:
        raise ValueError("Evidence inventory has missing table identities")
    verify_membership(inventory, require_current_reader=require_current_reader)
    previous_version = inventory.get("index_version")
    if require_current_reader and previous_version not in {INDEX_VERSION, "v24"}:
        from .source_artifacts import earlier_population_change
        changed = earlier_population_change(files)
        if changed:
            raise SourceCompatibilityError(inventory.get("index_version"), *changed)
    if require_current_reader:
        for source in files:
            if archive_format(source["path"]) and source.get("archive_contract") != ARCHIVE_CONTRACT and source.get("status") == "unsupported":
                raise SourceCompatibilityError(inventory.get("index_version"), source["path"],
                                               {"feature": "archive_member_population", "required_archive_contract": ARCHIVE_CONTRACT})
    if require_current_reader and previous_version != INDEX_VERSION:
        from .workbook_features import first_snapshot_computation, first_snapshot_text_difference

        inspected = set()
        word_populations = {t["path"] for t in inventory.get("tables", [])
                            if t.get("metadata", {}).get("word_table_contract") == 1}
        for source in files:
            fmt = source.get("detected_format", Path(source["path"]).suffix.lower())
            snapshot = source.get("snapshot_path")
            if previous_version != "v24" and snapshot and not archive_format(source["path"]):
                if not source.get("detected_format") and detected_workbook(snapshot, fmt):
                    raise SourceCompatibilityError(inventory.get("index_version"), source["path"],
                                                   {"feature": "workbook_signature_under_other_name"})
                if fmt == ".docx" and source["path"] not in word_populations:
                    from .source_word import has_word_tables
                    try:
                        has_tables = has_word_tables(snapshot)
                    except (ValueError, KeyError, OSError, ET.XMLSyntaxError, zipfile.BadZipFile):
                        has_tables = source.get("status") in {"indexed", "text_only"}
                    if has_tables:
                        raise SourceCompatibilityError(inventory.get("index_version"), source["path"],
                                                       {"feature": "word_table_population"})
                if fmt in {".html", ".htm"} and source.get("status") in {"processing_failure", "unsupported"}:
                    # An older flat-header reader could refuse an otherwise
                    # valid explicit spanning header. Check the first current
                    # table descriptor; late failures still need full indexing.
                    try:
                        with closing(source_snapshots.read(snapshot, fmt)) as current:
                            _, _, metadata, _ = next(current)
                        expanded_html = metadata.get("html_header_contract") == 1
                    except (ValueError, StopIteration, OSError, ET.XMLSyntaxError):
                        expanded_html = False
                    if expanded_html:
                        raise SourceCompatibilityError(inventory.get("index_version"), source["path"],
                                                       {"feature": "html_header_geometry"})
                if fmt in {".xml", ".xmlrecords"} and source.get("status") in {"processing_failure", "unsupported"}:
                    # Older record readers refused large or nested XML.
                    # Re-extract instead of relying on an old refusal.
                    from .source_interchange import xml_kind
                    try:
                        new_xml_reader = xml_kind(snapshot) == "records"
                    except (ValueError, OSError, ET.XMLSyntaxError):
                        new_xml_reader = False
                    if new_xml_reader:
                        raise SourceCompatibilityError(inventory.get("index_version"), source["path"],
                                                       {"feature": "xml_record_dispatch"})
                if fmt in {".csv", ".tsv"} and source.get("table_ids"):
                    try:
                        with open(snapshot, encoding=_csv_encoding(snapshot), newline="") as text:
                            declared = _declared_separator(text.readline(8), fmt)
                    except (ValueError, UnicodeError):
                        declared = "invalid"
                    if declared and (declared == "invalid" or any(
                            t["metadata"].get("delimiter") != declared for t in inventory["tables"]
                            if t["path"] == source["path"])):
                        raise SourceCompatibilityError(inventory.get("index_version"), source["path"],
                                                       {"feature": "explicit_separator"})
            identity = (source.get("sha256"), fmt)
            if (not source.get("table_ids") or fmt not in {".xlsx", ".xlsm", ".xltx", ".xltm"}
                    or identity in inspected):
                continue
            inspected.add(identity)
            try:
                feature = None
                if previous_version != "v24":
                    feature = first_snapshot_computation(snapshot, previous_index_version=previous_version)
                    if feature is None:
                        feature = first_snapshot_text_difference(snapshot)
                if feature is None:
                    feature = _changed_numeric_display(snapshot, previous_version)
            except (ValueError, ArithmeticError, KeyError, ET.XMLSyntaxError, zipfile.BadZipFile) as exc:
                feature = {"feature": "uninterpretable_source_declaration", "reason": str(exc)}
            if feature is not None:
                raise SourceCompatibilityError(inventory.get("index_version"), source["path"], feature)
        if previous_version == "v24":
            # All other v24 population, text and heading rules remain current.
            return
        for table in inventory.get("tables", []):
            if table.get("metadata", {}).get("format") in {"json", "jsonl", "ndjson"}:
                from .source_json import nested_scalar_fields
                pointers = table["metadata"].get("json_pointer_columns", {})
                # Read only retained indexed bytes. Preserve historical
                # readback, but do not execute against an older incomplete
                # column catalogue when nested scalar evidence now has a
                # distinct executable identity.
                with closing(iter_rows(table, "records")) as records:
                    for _, payload, _ in records:
                        values = json.loads(payload)
                        if any(pointers.get(key) != pointer or key not in values
                               or values[key] != value
                               for key, pointer, value in nested_scalar_fields(values)):
                            raise SourceCompatibilityError(inventory.get("index_version"), table["path"],
                                                           {"feature": "nested_json_scalar_columns",
                                                            "table_id": table["id"]})
            with closing(_retained_grid_rows(inventory, table)) as rows:
                candidate = retained_header_candidate(table.get("metadata", {}), rows)
            if candidate is not None:
                feature = {"feature": "inferred_header_boundary", "sheet": table.get("sheet"),
                           "row": candidate["row"], "table_id": table["id"],
                           "reason": "The retained header or preamble may contain source records omitted by its reader"}
                raise SourceCompatibilityError(inventory.get("index_version"), table["path"], feature)
            feature = _changed_grid_layout(inventory, table)
            if feature is not None:
                raise SourceCompatibilityError(inventory.get("index_version"), table["path"], feature)
