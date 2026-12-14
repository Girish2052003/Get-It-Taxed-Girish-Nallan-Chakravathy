"""New-file-only XLSX export with text-safe cells and complete readback."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .paths import within_protected_path


def _text(value):
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    if value is not None:
        value = str(value)
        if len(value.encode("utf-16le")) > 2 * 32767:
            raise ValueError("A field exceeds Excel's cell length. No truncated export has been written.")
    return value or None


def _digest(hasher, values):
    hasher.update(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode())
    hasher.update(b"\n")


def _header(sheet, name):
    cell = WriteOnlyCell(sheet, name.replace("_", " ").capitalize())
    cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
    cell.fill = PatternFill(patternType="solid", fgColor="185464")
    return cell


def _lines(result):
    for group in result["rows"]:
        for evidence_type in ("evidence", "lookup_evidence"):
            for ref in group[evidence_type]:
                yield (group["dimension"], group["group"], evidence_type, ref)
    for cell in result["pivot_cells"]:
        for ref in cell["evidence"]:
            yield ("Pivot", cell["row"], cell["column"], ref)
    for window in result["comparisons"]:
        for evidence_type in ("current_evidence", "previous_evidence"):
            for ref in window[evidence_type]:
                yield ("Comparison", window["period"], evidence_type, ref)
    for entry in result["series_lineage"]:
        for ref in entry["evidence"]:
            yield ("Series", entry["date"], "evidence", ref)
    for ref in result["overview"]["evidence"]:
        yield ("Overall", result["metric"], "evidence", ref)
    for ref in result["excluded"]:
        yield ("Excluded", "Selection", "excluded", ref)


def _tabs(result):
    basis = result.get("date_basis") or {}
    summary = [("Metric", result["metric"]), ("Selected lines", result["lines"]),
               ("Selected total", result["total"]), ("Converted to", result["currency_to"]), ("Frequency", result["frequency"]),
               ("Date column", basis.get("column")), ("Date selection", basis.get("selection")),
               ("Date format", basis.get("format")),
               ("Pivot rows", result["pivot_totals"].get("row_field")),
               ("Pivot columns", result["pivot_totals"].get("column_field")),
               ("Verification scope", result["verification"]["scope"]),
               ("Input SHA-256", result["input_sha256"]),
               ("How to read", "Amounts are exact text. Blank means unavailable. Evidence S1:2 means row 2 in source S1."),
               ("Display", "Percentages are on a 0 to 100 scale. Ratios use half-even rounding."),
               *result["statistics"].items(),
               *((k, v) for k, v in result["overview"].items() if not k.endswith("evidence")),
               *result["policy"].items(),
               *(("Assumption or limitation", w) for w in result["warnings"])]
    yield "Overview", ["measure", "result"], summary
    if result.get("distribution"):
        yield "Distribution", ["measure", "result"], list(result["distribution"].items())
    profile = result.get("temporal_profile", {})
    if profile.get("status") == "observed":
        calendar = result["calendar"]
        yield "Calendar", ["setting", "value"], [
            *((k, v) for k, v in calendar.items() if not isinstance(v, list)),
            *((k, v) for k, values in calendar.items() if isinstance(values, list) for v in values)]
        yield "Time profile", ["measure", "result"], [
            (k, v) for k, v in profile.items() if k not in {"missing_ranges", "configured_holidays", "missing_date_ranges", "missing_source_ranges"}]
    margins = result["pivot_totals"]
    tabs = [("Breakdowns", result["rows"]), ("Ranking", result["ranking"]),
            ("Pivot cells", result["pivot_cells"]), ("Pivot rows", margins.get("rows")),
            ("Pivot columns", margins.get("columns")), ("Conversions", result["currency_conversions"]),
            ("Comparisons", result["comparisons"]),
            ("Group comparisons", result.get("group_comparisons")),
            ("Comparative KPIs", result.get("period_kpis")),
            ("Change attribution", result.get("change_attribution")),
            ("Change drivers", result.get("change_drivers")),
            ("Additional measures", result.get("additional_measures",{}).get("totals")),
            ("Measure groups", result.get("additional_measures",{}).get("groups")),
            ("Measure partitions", result.get("additional_measures",{}).get("partitions")),
            ("Measure history", result.get("additional_measures",{}).get("series")),
            ("Measure periods", result.get("additional_measures",{}).get("comparisons")),
            ("Lookup evidence", result.get("relationship_evidence")),
            ("Time series", [{**p, **s} for p, s in zip(result["series"], result["series_lineage"], strict=True)]),
            ("Accounting signs", result.get("accounting_evidence")),
            ("Original observations", result.get("time_evidence")),
            ("Calendar exclusions", result.get("calendar_exclusions")),
            ("Missing intervals", profile.get("missing_ranges")),
            ("Unobserved dates", profile.get("missing_date_ranges")),
            ("Source gaps", profile.get("missing_source_ranges")),
            ("Retention", result["retention"]), ("Advisory", result["diagnostics"]["models"]),
            ("Sources", result["sources"]), ("Report structure", result.get("structural_evidence")), ("Duplicates", result["duplicates"])]
    for name, data in tabs:
        if data:
            fields = list(dict.fromkeys(k for row in data for k in row if not k.endswith("evidence")))
            yield name, fields, ([row.get(k) for k in fields] for row in data)
    yield "Evidence", ["dimension", "group", "type", "source_row"], _lines(result)
    if result.get("group_comparisons"):
        fields = ["dimension", "group", "missing_group", "period", "side", "source_row"]
        yield "Group evidence", fields, (
            (w["dimension"], w["group"], w["missing_group"], w["period"], side, ref)
            for w in result["group_comparisons"] for side in ("current", "previous")
            for ref in w[side + "_evidence"])
    groups = result.get("group_series")
    if groups and groups[0]["series"] and groups[0]["series_lineage"][0]["cumulative"] is not None:
        keys = ["dimension", "group", "missing_group"]
        details = [k for k in groups[0]["series_lineage"][0] if k not in ("date", "evidence")]
        yield "Group time series", [*keys, "date", "value", *details], (
            (*[g[k] for k in keys], p["date"], p["value"], *[s[k] for k in details])
            for g in groups for p, s in zip(g["series"], g["series_lineage"], strict=True))
        yield "Group time evidence", [*keys, "date", "source_row"], (
            (*[g[k] for k in keys], item["date"], ref) for g in groups
            for item in g["series_lineage"] for ref in item["evidence"])


def _write(path, result):
    return _write_tables(path, _tabs(result))


def write_tabs(path, tabs, *, rows_per_part=1048575):
    """Write and reopen a NEW private staged .xlsx, splitting only on complete rows.

    The caller owns authorization, destination checks and atomic publication.
    Each item is (sheet title, field names, row iterable). Values are inert text.
    """
    if type(rows_per_part) is not int or not 1 <= rows_per_part <= 1048575:
        raise ValueError("Choose 1 to 1,048,575 data rows per worksheet part.")
    path = Path(path)
    with path.open("xb") as stream:
        expected = _write_tables(stream, tabs, rows_per_part)
    _verify(path, expected)
    return expected


def _write_tables(path, tables, rows_per_part=1048575):
    """Stream checked, literal-only worksheets; return expected readback commitments."""
    workbook = Workbook(write_only=True)
    expected = {}
    try:
        for name, fields, data in tables:
            count = 0
            part = 0
            for record in data:
                if count % rows_per_part == 0:
                    part += 1
                    title = name if part == 1 else f"{name} {part}"
                    if len(title) > 31 or title.casefold() in {t.casefold() for t in workbook.sheetnames}:
                        raise ValueError("Split sheet names exceed Excel limits or collide. Choose shorter unique names.")
                    sheet = workbook.create_sheet(title)
                    sheet.freeze_panes = "B2"
                    for i, key in enumerate(fields, 1):
                        sheet.column_dimensions[get_column_letter(i)].width = (
                            68 if key in {"result", "path", "sha256", "reason"} else max(18, len(key) + 4))
                    digest = hashlib.sha256()
                    header = [_header(sheet, k) for k in fields]
                    _digest(digest, [cell.value for cell in header])
                    sheet.append(header)
                values = [_text(value) for value in record]
                if len(values) != len(fields):
                    raise ValueError("The submitted row width does not match the worksheet schema.")
                cells = [WriteOnlyCell(sheet, value) for value in values]
                for cell in cells:
                    # An untrusted label may start with =, +, -, @ or an Excel
                    # error code. It must remain literal text, even on readback.
                    if cell.value is not None:
                        cell.data_type = "s"
                sheet.append(cells)
                _digest(digest, values)
                count += 1
                rows = (count - 1) % rows_per_part + 2
                if rows == rows_per_part + 1:
                    sheet.auto_filter.ref = f"A1:{get_column_letter(len(fields))}{rows}"
                    expected[title] = len(fields), rows, digest.digest()
            if count:
                sheet.auto_filter.ref = f"A1:{get_column_letter(len(fields))}{rows}"
                expected[title] = len(fields), rows, digest.digest()
        workbook.save(path)
    finally:
        workbook.close()
    return expected


def _verify(path, expected):
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        if book.sheetnames != list(expected):
            raise ValueError("Export sheet inventory mismatch")
        for sheet in book:
            width, rows, wanted = expected[sheet.title]
            digest = hashlib.sha256()
            count = 0
            for cells in sheet.iter_rows():
                if len(cells) > width or any(c.data_type in ("e", "f") for c in cells):
                    raise ValueError("Unexpected formula or cells in analysis workbook")
                _digest(digest, [c.value for c in cells] + [None] * (width-len(cells)))
                count += 1
            if count != rows or digest.digest() != wanted:
                raise ValueError("Export readback failed. Nothing published.")
    finally:
        book.close()


def save(target, source, result):
    path = Path(target).expanduser().absolute()
    root = Path(source).expanduser().resolve()
    if path.suffix.casefold() != ".xlsx":
        raise ValueError("Choose an Excel .xlsx filename")
    if path.exists() or path.is_symlink():
        raise ValueError("Choose a new export filename. Existing files are never replaced.")
    if root.is_dir() and within_protected_path(path, root):
        raise ValueError("Choose an export destination outside the source folder")
    if not result["verification"]["passed"]:
        raise ValueError("Analysis checks failed. No export allowed.")
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".analytics-") as directory:
        staged = Path(directory) / "checked.xlsx"
        expected = _write(staged, result)
        _verify(staged, expected)
        # A concurrent file creation must never be replaced between inspection
        # and publication. The staged workbook lives on the same filesystem.
        if os.name == "nt":
            os.rename(staged, path)
        else:
            os.link(staged, path)
    return str(path)
