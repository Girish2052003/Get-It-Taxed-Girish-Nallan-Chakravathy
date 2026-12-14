"""Preserve and independently check an existing presentation when writing a larger table."""
from pathlib import Path
import struct
import tempfile
import unittest
from zipfile import ZipFile
import zlib

from lxml import etree as ET
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment
from openpyxl.drawing.image import Image
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.pagebreak import Break

from getittaxed import publication, workbooks
from getittaxed.contracts import PlanError


class Swatch(Image):
    """Write a real small RGB PNG with standard-library bytes, also on hosts without Pillow."""
    def __init__(self):
        self.width, self.height, self.format = 12, 8, "png"

    def _data(self):
        def chunk(name, body):
            return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
        image = (b"\x00" + b"\x2f\xb0\xc4" * self.width) * self.height
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(image)) + chunk(b"IEND", b"")


class WorkbookPreservation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.master = self.root / "author.xlsx"
        self.out = self.root / "published.xlsx"
        self.sheet = "xl/worksheets/sheet1.xml"
        book = Workbook()
        self.addCleanup(book.close)
        page = book.active
        page.title = "Totals"
        page.merge_cells("A1:D1")
        page["A1"] = "Dated amounts"
        page["A1"].font = Font(name="Georgia", italic=True, bold=True, size=17, color="FF234D71")
        page["A1"].alignment = Alignment(horizontal="center", wrap_text=True)
        page["A1"].fill = PatternFill("solid", fgColor="FFF8BA03")
        page["A1"].border = Border(top=Side(style="double", color="FF888888"))
        page["A3"] = "Opening"
        page["A3"].comment = Comment("Compare with prior period", "Reviewer")
        page["A3"].hyperlink = "https://example.invalid/summary"
        page["B3"] = 18.5
        page["B3"].number_format = '#,##0.000;[Red](#,##0.000)'
        page["B4"] = 22.25
        page["B6"].number_format = "0.00"
        page.column_dimensions["B"].width = 28
        page.row_dimensions[3].height = 36
        page.row_breaks.append(Break(id=14))
        page.col_breaks.append(Break(id=4))
        page.page_setup.orientation = "landscape"
        page.page_setup.fitToWidth = 1
        page.page_margins.left = .6
        page.print_area = "A1:H55"
        page.print_title_rows = "1:3"
        page.oddHeader.center.text = "Review page &P"
        rule = CellIsRule(operator="lessThan", formula=["0"], font=Font(color="FFCC3200"))
        page.conditional_formatting.add("B3:B4", rule)
        dv = DataValidation(type="list", formula1='"Open,Closed"', allow_blank=True)
        dv.add("E3")
        page.add_data_validation(dv)
        book.defined_names.add(DefinedName("initial", attr_text="'Totals'!$B$3:$B$4"))
        chart = BarChart()
        chart.add_data(Reference(page, min_col=2, min_row=3, max_row=4))
        page.add_chart(chart, "H1")
        page.add_image(Swatch(), "F2")
        book.save(self.master)
        self.writes = [dict(sheet=page.title, cell=f"B{6+i}", kind="value", value=f"{i-20}.25",
                            value_type="decimal") for i in range(40)]
        self.notes = [dict(sheet=page.title, cell="B6", text="First result", hyperlink="review.html#r1")]
        workbooks.write_report(self.master, self.out, self.writes, self.notes)
        report = publication.verify_saved_report(self.master, self.out, self.writes, self.notes)
        self.assertTrue(report["original_parts_preserved"])
        self.assertEqual(40, report["writes"])

    def reject(self, member, change):
        altered = self.root / "changed.xlsx"
        with ZipFile(self.out) as src, ZipFile(altered, "w") as target:
            self.assertIn(member, src.namelist())
            for path in src.namelist():
                body = src.read(path)
                if path == member:
                    changed = change(body)
                    self.assertNotEqual(body, changed)
                    body = changed
                target.writestr(path, body)
        with self.assertRaises((PlanError, ValueError)):
            publication.verify_saved_report(self.master, altered, self.writes, self.notes)

    def test_native_styles_and_conditional_format_survive_and_edits_are_detected(self):
        saved = load_workbook(self.out)
        self.addCleanup(saved.close)
        page = saved.active
        title = page["A1"]
        self.assertEqual((title.font.name, title.font.bold, title.font.italic, title.font.sz),
                         ("Georgia", True, True, 17))
        self.assertEqual("FF234D71", title.font.color.rgb)
        self.assertEqual(("center", True), (title.alignment.horizontal, title.alignment.wrap_text))
        self.assertEqual(("FFF8BA03", "double"), (title.fill.fgColor.rgb, title.border.top.style))
        self.assertEqual('#,##0.000;[Red](#,##0.000)', page["B3"].number_format)
        self.assertEqual("0.00", page["B6"].number_format)
        rule, = page.conditional_formatting["B3:B4"]
        self.assertEqual(("lessThan", ["0"], "FFCC3200"), (rule.operator, rule.formula, rule.dxf.font.color.rgb))
        self.reject("xl/styles.xml", lambda data: data.replace(b"Georgia", b"Arial"))
        self.reject(self.sheet, lambda data: data.replace(b"lessThan", b"greaterThan"))

    def test_output_growth_preserves_dimensions_merges_print_geometry_and_page_breaks(self):
        saved = load_workbook(self.out, data_only=True)
        self.addCleanup(saved.close)
        page = saved.active
        self.assertEqual([float(f"{n}.25") for n in range(-20, 20)],
                         [page.cell(row, 2).value for row in range(6, 46)])
        self.assertEqual(["A1:D1"], [str(r) for r in page.merged_cells.ranges])
        self.assertEqual((36, 28), (page.row_dimensions[3].height, page.column_dimensions["B"].width))
        self.assertEqual([14], [b.id for b in page.row_breaks.brk])
        self.assertEqual([4], [b.id for b in page.col_breaks.brk])
        self.assertEqual(("landscape", 1, .6), (page.page_setup.orientation, page.page_setup.fitToWidth, page.page_margins.left))
        self.assertIn("$A$1:$H$55", page.print_area)
        self.assertEqual("$1:$3", page.print_title_rows)
        self.assertEqual("Review page &P", page.oddHeader.center.text)
        for before, after in ((b'width="28"', b'width="29"'), (b'ht="36"', b'ht="35"'),
                              (b'landscape', b'portrait'), (b'A1:D1', b'A1:C1'), (b'id="14"', b'id="16"')):
            with self.subTest(before=before):
                self.reject(self.sheet, lambda data: data.replace(before, after))

    def test_chart_image_notes_validations_names_and_relationships_are_preserved(self):
        saved = load_workbook(self.out)
        self.addCleanup(saved.close)
        page = saved.active
        self.assertEqual("Compare with prior period", page["A3"].comment.text)
        self.assertEqual("https://example.invalid/summary", page["A3"].hyperlink.target)
        self.assertEqual("First result\nEvidence: review.html#r1", page["B6"].comment.text)
        self.assertEqual("review.html#r1", page["B6"].hyperlink.target)
        validation, = page.data_validations.dataValidation
        self.assertEqual(("E3", '"Open,Closed"'), (str(validation.sqref), validation.formula1))
        self.assertEqual([("Totals", "$B$3:$B$4")], list(saved.defined_names["initial"].destinations))
        with ZipFile(self.out) as report, ZipFile(self.master) as original:
            for part in ("xl/charts/chart1.xml", "xl/media/image1.png", "xl/drawings/drawing1.xml",
                         "xl/drawings/_rels/drawing1.xml.rels", "xl/workbook.xml"):
                self.assertEqual(original.read(part), report.read(part))
            self.assertEqual(Swatch()._data(), report.read("xl/media/image1.png"))
            drawing = ET.fromstring(report.read("xl/drawings/drawing1.xml"))
            self.assertEqual(1, len(drawing.findall(".//{*}pic")))
            self.assertEqual(1, len(drawing.findall(".//{*}chart")))
            chart = ET.fromstring(report.read("xl/charts/chart1.xml"))
            self.assertEqual("'Totals'!$B$3:$B$4", chart.findtext(".//{*}f"))
        self.reject("xl/charts/chart1.xml", lambda data: data.replace(b"$B$4", b"$B$5"))
        self.reject("xl/media/image1.png", lambda data: data[:-1] + b"0")
        self.reject("xl/drawings/_rels/drawing1.xml.rels", lambda data: data.replace(b"image1.png", b"other.png"))
        self.reject("xl/workbook.xml", lambda data: data.replace(b"initial", b"other"))
        self.reject(self.sheet, lambda data: data.replace(b"Closed", b"Altered"))
