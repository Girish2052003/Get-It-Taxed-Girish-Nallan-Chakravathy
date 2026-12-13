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
    summary = [("Metric", result["metric"]), ("Selected lines", result["lines"]),
               ("Selected total", result["total"]), ("Converted to", result["currency_to"]), ("Frequency", result["frequency"]),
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
    margins = result["pivot_totals"]
    tabs = [("Breakdowns", result["rows"]), ("Ranking", result["ranking"]),
            ("Pivot cells", result["pivot_cells"]), ("Pivot rows", margins.get("rows")),
            ("Pivot columns", margins.get("columns")), ("Conversions", result["currency_conversions"]),
            ("Comparisons", result["comparisons"]),
            ("Time series", [{**p, **s} for p, s in zip(result["series"], result["series_lineage"], strict=True)]),
            ("Retention", result["retention"]), ("Advisory", result["diagnostics"]["models"]),
            ("Sources", result["sources"]), ("Duplicates", result["duplicates"])]
    for name, data in tabs:
        if data:
            fields = list(dict.fromkeys(k for row in data for k in row if not k.endswith("evidence")))
            yield name, fields, ([row.get(k) for k in fields] for row in data)
    yield "Evidence", ["dimension", "group", "type", "source_row"], _lines(result)


def _write(path, result):
    workbook = Workbook(write_only=True)
    expected = {}
    try:
        for name, fields, data in _tabs(result):
            count = 0
            part = 0
            for record in data:
                if count % 1048575 == 0:
                    part += 1
                    title = name if part == 1 else f"{name} {part}"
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
                cells = [WriteOnlyCell(sheet, value) for value in values]
                for cell in cells:
                    # An untrusted label may start with =, +, -, @ or an Excel
                    # error code. It must remain literal text, even on readback.
                    if cell.value is not None:
                        cell.data_type = "s"
                sheet.append(cells)
                _digest(digest, values)
                count += 1
                rows = (count - 1) % 1048575 + 2
                if rows == 1048576:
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
    if root.is_dir() and path.resolve().is_relative_to(root):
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
