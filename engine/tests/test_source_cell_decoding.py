"""Parity of streaming XLSX rows with stored OOXML values and ownership rules."""
from io import BytesIO
import unittest
from zipfile import ZipFile

from lxml import etree as ET

from getittaxed import sources, workbooks as wb
from getittaxed.workbook_features import unavailable_detail


def sheet(cells):
    return f'<worksheet xmlns="{wb.NS}"><sheetData><row r="1">{cells}</row></sheetData></worksheet>'.encode()


def rows(cells, **kwargs):
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("sheet.xml", sheet(cells))
    with ZipFile(stream) as archive:
        return list(sources._worksheet_rows(archive, "sheet.xml", ["shared"], {1},
                                            sources.CALENDAR_WINDOWS_1900, zero_masks={2: 4}, **kwargs))


class SourceCellDecoding(unittest.TestCase):
    def test_literal_values_match_template_decoding_including_inline_and_rich_runs(self):
        cells = """
            <c r="A1"><v>0.0100</v></c>
            <c r="B1" t="s"><v>0</v></c>
            <c r="C1" t="b"><v>0</v></c>
            <c r="D1" t="inlineStr"><is><t>_x0041_</t></is></c>
            <c r="E1" t="inlineStr"><is><r><t>foo</t></r><rPh><t>ignored</t></rPh><r><t>bar</t></r></is></c>
            <c r="F1" t="str"><v>_x005F_x0041_</v></c>
            <c r="G1" t="str"><v/></c>
            <c r="H1" s="1"/>
        """
        nodes = ET.fromstring(sheet(cells)).iter(wb.tag("c"))
        expected = [wb.read_cell(node, ["shared"])["value"] for node in nodes][:-1]
        self.assertEqual(["0.0100", "shared", False, "A", "foobar", "_x0041_", ""], expected)
        self.assertEqual([(1, expected, {})], rows(cells))

    def test_formula_and_range_caches_stay_unavailable_before_type_or_style_decoding(self):
        feature = {"feature": "array_formula", "range": "A1:C1", "part": "sheet.xml"}
        cells = """
            <c r="A1" t="b"><f>SUM(F1)</f><v>invalid</v></c>
            <c r="B1" t="s" s="invalid"><v>-1</v></c>
            <c r="C1" s="1"/>
            <c r="D1" t="e"><v>#REF!</v></c>
            <c r="E1" s="1"><v>2</v></c>
            <c r="F1" s="2"><v>6</v></c>
        """
        info = {"unavailable_cells": {"A1": "=SUM(F1)", "B1": unavailable_detail(feature), "D1": "#REF!"},
                "fixed_width_cells": {"F1": {"stored": "6", "mask": "0000"}}}
        self.assertEqual([(1, [None, None, None, None, "1900-01-02", "0006"], info)],
                         rows(cells, computations=[feature]))

    def test_malformed_stored_values_remain_errors_in_both_readers(self):
        for attrs, raw in [('t="s"', "-1"), ('t="s"', "1"), ('t="b"', "true"),
                           ('t="str"', "_xD800_"), ('t="e" s="bad"', "#N/A")]:
            with self.subTest(attrs=attrs, raw=raw):
                cells = f'<c r="A1" {attrs}><v>{raw}</v></c>'
                with self.assertRaises(ValueError) as original:
                    wb.read_cell(ET.fromstring(sheet(cells)).find(".//" + wb.tag("c")), ["shared"])
                with self.assertRaises(ValueError) as streamed:
                    rows(cells)
                self.assertEqual(str(original.exception), str(streamed.exception))
