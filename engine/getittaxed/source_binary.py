"""Read BIFF8 source constants without accepting stored formula caches.

xlrd supplies typed constant cells and the CFB workbook stream. Its ordinary
cell API also exposes formula caches, so a separate bounded BIFF record scan
identifies every formula coordinate before any value enters the evidence grid.
No macro, external reference, embedded object or workbook calculation executes.
"""
import datetime as dt
import io
import math
import struct
from decimal import Decimal

import xlrd
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel

from .source_grid import grid_tables


class UnsupportedBinaryWorkbook(ValueError):
    """Recognized legacy workbook feature outside this reader's contract."""


_FORMULAS = {0x0006, 0x0206, 0x0406}
_SINGLE_CELLS = _FORMULAS | {0x0203, 0x0204, 0x0205, 0x0201, 0x027E, 0x00FD, 0x00D6}


def _formula_cells(book, sheet_number):
    """Validate the actual BIFF worksheet stream and return formula locations.

    These stream offsets are deliberately tied to the pinned xlrd 2.0.2
    implementation. A missing stream or unsupported version fails explicitly;
    it never falls back to treating the library's cached cells as constants.
    """
    memory = book.mem
    position = book._sh_abs_posn[sheet_number]
    end = book.base + book.stream_len
    if not book.base <= position < end <= len(memory):
        raise ValueError("Invalid BIFF worksheet stream bounds")
    formulas, cells, depth = set(), set(), 0
    first = True

    def retain(row, col, formula=False):
        if not 0 <= row < 65536 or not 0 <= col < 256:
            raise ValueError("BIFF cell coordinate is outside the binary worksheet grid")
        coordinate = (row, col)
        if coordinate in cells:
            raise ValueError("Repeated BIFF cell coordinate cannot establish source evidence")
        cells.add(coordinate)
        if formula:
            formulas.add(coordinate)

    while position < end:
        if position + 4 > end:
            raise ValueError("Truncated BIFF record header")
        opcode, size = struct.unpack_from("<HH", memory, position)
        position += 4
        if position + size > end:
            raise ValueError("Truncated BIFF record payload")
        payload = memory[position:position + size]
        position += size
        if first and opcode != 0x0809:
            raise ValueError("BIFF worksheet does not start with BOF")
        first = False
        if opcode == 0x0809:
            if size < 4:
                raise ValueError("Truncated BIFF BOF record")
            version, stream_type = struct.unpack_from("<HH", payload)
            if version != 0x0600 or (depth == 0 and stream_type != 0x0010):
                raise UnsupportedBinaryWorkbook("Only BIFF8 worksheet streams are supported")
            if depth and stream_type != 0x0020:
                raise UnsupportedBinaryWorkbook("Embedded non-chart BIFF substreams are unsupported")
            depth += 1
            continue
        if opcode == 0x000A:
            depth -= 1
            if depth == 0:
                return formulas
            continue
        if depth != 1:
            continue
        if opcode in _SINGLE_CELLS:
            if size < (22 if opcode in _FORMULAS else 4):
                raise ValueError("Truncated BIFF cell record")
            row, col = struct.unpack_from("<HH", payload)
            retain(row, col, opcode in _FORMULAS)
        elif opcode in {0x00BD, 0x00BE}:  # MULRK / MULBLANK
            if size < 6:
                raise ValueError("Truncated BIFF multiple-cell record")
            row, first_col = struct.unpack_from("<HH", payload)
            last_col, = struct.unpack_from("<H", payload, size - 2)
            stride = 6 if opcode == 0x00BD else 2
            if last_col < first_col or size != 6 + stride * (last_col - first_col + 1):
                raise ValueError("Inconsistent BIFF multiple-cell bounds")
            for col in range(first_col, last_col + 1):
                retain(row, col)
    raise ValueError("BIFF worksheet is missing its EOF record")


def _constant(cell, date_system):
    if cell.ctype in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
        return None
    if cell.ctype == xlrd.XL_CELL_TEXT:
        return cell.value
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        if cell.value not in (0, 1):
            raise ValueError("Invalid BIFF Boolean")
        return bool(cell.value)
    if cell.ctype in {xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE}:
        if not math.isfinite(cell.value):
            raise ValueError("Non-finite BIFF numeric source value")
        if cell.ctype == xlrd.XL_CELL_DATE:
            if date_system == 0 and 60 <= cell.value < 61:
                raise UnsupportedBinaryWorkbook("The fictitious Excel 1900-02-29 date cannot establish a real source date")
            stamp = from_excel(cell.value, CALENDAR_MAC_1904 if date_system else CALENDAR_WINDOWS_1900)
            return (stamp.date().isoformat() if isinstance(stamp, dt.datetime) and stamp.time() == dt.time()
                    else stamp.isoformat())
        # BIFF stores IEEE-754 binary64, not an original decimal spelling. The
        # shortest round-trip decimal preserves the stored value's identity;
        # subsequent financial calculations still use exact decimal strings.
        value = Decimal(repr(cell.value))
        return format(value, "f")
    raise ValueError("Unsupported BIFF constant type")


def binary_tables(path):
    try:
        book = xlrd.open_workbook(path, on_demand=True, formatting_info=True,
                                  use_mmap=False, logfile=io.StringIO())
    except xlrd.XLRDError as exc:
        if "encrypted" in str(exc).casefold():
            raise UnsupportedBinaryWorkbook("Encrypted binary Excel sources require a separately decrypted input") from exc
        raise
    try:
        if book.biff_version != 80:
            raise UnsupportedBinaryWorkbook("Only Excel 97-2003 BIFF8 .xls source workbooks are supported")
        if book.datemode not in (0, 1):
            raise ValueError("Unknown BIFF date system")
        for number in range(book.nsheets):
            formulas = _formula_cells(book, number)
            sheet = book.sheet_by_index(number)
            if any(row >= sheet.nrows or col >= sheet.row_len(row) for row, col in formulas):
                raise ValueError("A BIFF formula coordinate was not retained by the typed worksheet reader")
            merged = {}
            for r1, r2, c1, c2 in sheet.merged_cells:
                if r1 + 1 == r2 and c1 + 1 < c2:
                    merged.setdefault(r1, []).append(f"{get_column_letter(c1+1)}{r1+1}:{get_column_letter(c2)}{r1+1}")

            def rows():
                for row in range(sheet.nrows):
                    values, unavailable = [], {}
                    for col in range(sheet.row_len(row)):
                        cell = sheet.cell(row, col)
                        address = f"{get_column_letter(col+1)}{row+1}"
                        if (row, col) in formulas:
                            value = None
                            unavailable[address] = "=BIFF8 formula (stored result is unverified; not recalculated)"
                        elif cell.ctype == xlrd.XL_CELL_ERROR:
                            value = None
                            unavailable[address] = xlrd.error_text_from_code.get(cell.value, "Unknown BIFF error")
                        else:
                            value = _constant(cell, book.datemode)
                        values.append(value)
                    info = {"unavailable_cells": unavailable} if unavailable else {}
                    if row in merged:
                        info["horizontal_merges"] = merged[row]
                    yield row + 1, values, info

            for name, columns, metadata, records in grid_tables(rows(), sheet.name, "xls"):
                metadata.update(binary_format="BIFF8", sheet_visibility=sheet.visibility,
                                date_system="1904" if book.datemode else "1900",
                                formula_cell_count=len(formulas),
                                numeric_storage="IEEE-754 binary64; shortest round-trip decimal serialization",
                                limitations="Read-only constants. Formula caches, VBA, charts, external links and embedded-object behavior are not executed or accepted as calculated evidence.")
                yield name, columns, metadata, records
            book.unload_sheet(number)
    finally:
        book.release_resources()
