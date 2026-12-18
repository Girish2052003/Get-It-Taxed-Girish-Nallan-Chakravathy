"""Equivalent source rows and provenance with and without Excel's style-only cells."""

import itertools
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.utils.cell import get_column_letter

from getittaxed import sources, workbooks as wb
from getittaxed.workbook_features import inspect_computations, unavailable_detail


def read_sheet(rows, tail=""):
    data = BytesIO()
    part = "sheet.xml"
    with ZipFile(data, "w", ZIP_DEFLATED) as archive:
        archive.writestr(part, f'<worksheet xmlns="{wb.NS}"><sheetData>{rows}</sheetData>{tail}</worksheet>')
    with ZipFile(data) as archive:
        features, merged = inspect_computations(archive, part)
        result = list(sources._worksheet_rows(archive, part, ["Item"], {1}, sources.CALENDAR_WINDOWS_1900,
                                             merged, features, {2: 4}))
        return result, features, merged


class FormattedSourceRows(unittest.TestCase):
    def test_padding_is_inert_across_value_types_and_formula_anchors(self):
        # Exhaust the three-column product, including internal and trailing
        # blanks, and compare the entire evidence stream, not just totals.
        forms = (
            None, '><v>0.0100</v></c>', ' t="b"><v>0</v></c>', ' t="s"><v>0</v></c>',
            ' t="inlineStr"><is><t>_x004B_</t></is></c>', ' s="1"><v>2</v></c>',
            ' s="2"><v>6</v></c>', ' t="e"/>', '><f>1+2</f><v>3</v></c>', ' t="str"><v/></c>',
        )
        def grid(padded):
            for number, combination in enumerate(itertools.product(forms, repeat=3), 1):
                cells = "".join(f'<c r="{letter}{number}"' + (form or ' s="3"/>')
                                for letter, form in zip("ABC", combination) if form or padded)
                yield f'<row r="{number}">{cells}</row>'

        sparse = read_sheet("".join(grid(False)))
        self.assertEqual(len(forms) ** 3, len(sparse[0]))
        self.assertEqual(sparse, read_sheet("".join(grid(True))))
        # Independent literal oracle. The third column cycles through every
        # form for every pair of preceding cells, including gaps and errors.
        expected = [None, "0.0100", False, "Item", "K", "1900-01-02", "0006", None, None, ""]
        for n, values, evidence in sparse[0]:
            index = (n - 1) % len(forms)
            self.assertEqual(expected[index], values[2] if len(values) >= 3 else None)
            self.assertEqual(index in (7, 8), f"C{n}" in evidence.get("unavailable_cells", {}))

    def test_only_direct_cell_formulas_can_claim_a_range(self):
        rows = ('<row r="7"><c r="A7"><v>5</v><extLst><ext>'
                '<f t="array" ref="A7:B7">X</f></ext></extLst></c>'
                '<c r="B7"><v>8</v></c></row>')
        self.assertEqual(([(7, ["5", "8"], {})], [], {}), read_sheet(rows))

    def test_full_excel_width_keeps_late_formula_ownership_and_merges(self):
        padding = "".join(f'<c r="{get_column_letter(i)}10" s="1"/>' for i in range(2, 16383))
        rows = (f'<row r="10"><c r="A10"><v>17</v></c>{padding}'
                '<c r="XFC10"><f t="array" ref="XFC10:XFD10">A10*2</f><v>34</v></c>'
                '<c r="XFD10" t="s"><v>-1</v></c></row>'
                '<row r="13"><c r="XFD13"><v>0.00</v></c></row>')
        records, features, merged = read_sheet(rows, '<mergeCells><mergeCell ref="A10:B10"/></mergeCells>')
        self.assertEqual({10: ["A10:B10"]}, merged)
        self.assertEqual(["XFC10:XFD10"], [f["range"] for f in features])
        self.assertEqual((10, ["17"] + [None] * 16383, {
            "unavailable_cells": {"XFC10": "=A10*2", "XFD10": unavailable_detail(features[0])},
            "horizontal_merges": ["A10:B10"]}), records[0])
        self.assertEqual((13, [None] * 16383 + ["0.00"], {}), records[1])

    def test_empty_styled_cells_still_require_valid_strictly_increasing_addresses(self):
        for bad in ["A1", "C1", "B1", "D2", "D01", "XFE1", "", "d1"]:
            with self.subTest(address=bad), self.assertRaises(ValueError):
                read_sheet(f'<row r="1"><c r="A1"/><c r="C1" s="2"/><c r="{bad}" s="3"/></row>')
        with self.assertRaises(ValueError):
            read_sheet('<row r="1"><c r="XFD1"/><c r="XFE1"/></row>')

    def test_feature_pass_reports_separately_and_never_completes_a_file_early(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "incoming"
            source.mkdir()
            book = Workbook()
            for i in range(1024):
                book.active.append(["Private", i])
            book.save(source / "Private.xlsx")
            book.close()
            events = []
            with patch.object(sources, "_progress_clock", side_effect=range(100)):
                inventory = sources.index_sources(source, root / "cache", events.append)
            self.assertFalse(inventory["errors"])
            self.assertEqual([512, 1024], [e["feature_rows"] for e in events if "feature_rows" in e])
            self.assertEqual([512, 1024], [e["worksheet_rows"] for e in events if "worksheet_rows" in e])
            self.assertEqual(1, events[-1]["completed"])
            self.assertTrue(all("completed" not in e and "Private" not in str(e) for e in events[:-1]))
            sources.verify_inventory_integrity(inventory, require_current_reader=True)
