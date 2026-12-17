"""Recognize matching same-row arithmetic in a prior report, only as a review hint.

The matcher reads formula text, never evaluates it or copies a client value. A
source match can annotate an existing choice but cannot create or select one.
"""
from pathlib import Path
import re
import stat

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from . import comparison_reports as prices
from .paths import normalize_system_path
from .workbooks import digest_file


def _columns(values):
    keys = {label: key for key, names in {**prices._FIELDS["bill"], **prices._VARIATIONS["bill"]}.items()
            for label in names}
    positions = {}
    for number, name in enumerate(values, 1):
        if not isinstance(name, str) or name.startswith("="):
            continue
        role = keys.get(prices._key(name))
        if role:
            if role in positions:
                return None
            positions[role] = number
    if len(positions) == len(set(keys.values())):
        return positions
    return None


def _pattern(columns, row, cells):
    def ref(key):
        return r"\$?" + get_column_letter(columns[key]) + r"\$?" + str(row)

    def matches(key, left, operator, right):
        value = cells[columns[key] - 1]
        pattern = r"=[ \t]*" + ref(left) + r"[ \t]*" + re.escape(operator) + r"[ \t]*" + ref(right) + r"[ \t]*"
        return isinstance(value, str) and re.fullmatch(pattern, value, re.I | re.ASCII)

    if not (matches("value_gap", "quantity", "*", "unit_gap")
            or matches("value_gap", "unit_gap", "*", "quantity")):
        return None
    for benchmark in ("retail", "purchase"):
        for left, right in ((benchmark, "sale"), ("sale", benchmark)):
            if matches("unit_gap", left, "-", right):
                return left, right
    return None


def _observe(book):
    found, name, count = None, None, 0
    for sheet in book:
        if sheet.sheet_state != "visible":
            continue
        columns = None
        # Avoid allocating rectangular grids for deliberately oversized dimensions.
        if (not sheet.max_row or not sheet.max_column or sheet.max_column > 1024
                or sheet.max_row * sheet.max_column > 5_000_000):
            return None
        for n, cells in enumerate(sheet.iter_rows(values_only=True), 1):
            if columns is None:
                columns = _columns(cells)
                if columns:
                    if name is not None:
                        return None
                    name = sheet.title
                continue
            if all(cells[pos - 1] in (None, "") for pos in columns.values()):
                continue
            # Never infer the convention from a cached value, partial formula
            # column, mixed directions, crossing row or different arithmetic.
            pair = _pattern(columns, n, cells)
            if not pair or found and pair != found:
                return None
            found = pair
            count += 1
    return (found, name, count) if found and count >= 2 else None


def annotate(reference, choices):
    """Offer a convention only when both the old and new destinations are unique."""
    path = Path(reference)
    if (not path.is_absolute() or path.suffix.casefold() not in {".xlsx", ".xlsm"}
            or str(path).startswith(("//", "\\\\")) or ".." in path.parts):
        raise ValueError("Choose a local Excel copy of the earlier completed report.")
    path = normalize_system_path(path)
    # Windows may expand an existing 8.3 folder name during resolve(). Reject
    # actual redirects component by component instead of comparing spellings.
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISREG(info.st_mode) if part == path else stat.S_ISDIR(info.st_mode))):
            raise ValueError("Choose a report in a local folder without links or redirects.")
    resolved = path.resolve(strict=True)
    if not resolved.samefile(path):
        raise ValueError("The previous report changed during selection.")
    path = resolved
    options = [item for item in choices if prices._difference(item["instruction"])]
    if not options or len({(o["sheet"], o["cell"]) for o in options}) != 1:
        return
    before = digest_file(path)
    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        observation = _observe(book)
    finally:
        book.close()
    if digest_file(path) != before:
        raise ValueError("The previous report changed during review. Choose the file again.")
    if observation:
        pair, name, count = observation
        for option in options:
            if prices._difference(option["instruction"]) == pair:
                option.update(reference_sheet=name, reference_rows=count, reference_sha256=before)
