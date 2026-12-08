"""Mutation tests for the independently reopened, final workbook."""
from pathlib import Path
import tempfile
import unittest
import zipfile

from lxml import etree as ET
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.worksheet.datavalidation import DataValidation

from getittaxed import publication as pub
from getittaxed import workbooks as wb
from getittaxed.contracts import PlanError
from getittaxed.workbook_notes import EXCEL, RID, VML, relpath


def patch_zip(source, target, part, change):
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == part:
                tree = ET.fromstring(data)
                change(tree)
                data = ET.tostring(tree, encoding="utf-8", xml_declaration=True)
            dst.writestr(info, data)


class SavedReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.template = self.folder / "template.xlsx"
        self.report = self.folder / "report.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Report"
        sheet["A1"] = "Source amount"
        sheet["B2"] = 777
        sheet["C2"] = 25
        sheet["D2"] = "Template-owned link"
        sheet["D2"].hyperlink = "https://example.com/retained"
        sheet["D2"].comment = Comment("Authored instruction", "Reviewer")
        sheet["E2"] = "=C2*2"
        sheet["F2"] = "Static"
        sheet["F2"].comment = Comment("Authored second note", "Second author")
        sheet.row_dimensions[2].height = 23
        sheet.merge_cells("J3:L3")
        rule = DataValidation(type="list", formula1='"Yes,No"')
        rule.add("G3")
        sheet.add_data_validation(rule)
        book.create_sheet("Keep")
        saved = self.folder / "initial.xlsx"
        book.save(saved)
        self.part = "xl/worksheets/sheet1.xml"
        patch_zip(saved, self.template, self.part, lambda t:t.find(f".//{wb.tag('row')}[@r='2']").set("spans","1:10"))
        self.link = "evidence.html#record-4"
        self.notes = [dict(sheet=sheet.title, cell=cell, text="Evidence & details", hyperlink=self.link)
                      for cell in ("B2","C2","D2","E2")]
        self.writes = [dict(sheet=sheet.title,cell="B2",kind="value",value=None),
                       dict(sheet=sheet.title,cell="C2",kind="value",value="38",value_type="decimal"),
                       dict(sheet=sheet.title,cell="E2",kind="formula",value="=C2*2")]
        wb.write_report(self.template,self.report,self.writes,self.notes)
        with zipfile.ZipFile(self.report) as z:
            related = wb.relationships(z,self.part)
            self.comments = next(path for kind,path in related.values() if kind == "comments")
            self.vml = next(path for kind,path in related.values() if kind == "vmlDrawing")

    def verify(self, path):
        return pub.verify_saved_report(self.template, path, self.writes, self.notes)

    def rejected(self, part, mutate):
        other = self.folder / "mutated.xlsx"
        patch_zip(self.report, other, part, mutate)
        with self.assertRaises((PlanError, ValueError)):
            self.verify(other)

    def test_correct_native_values_links_notes_and_discardable_excel_row_spans(self):
        self.assertEqual({"writes":3,"annotations":4,"original_parts_preserved":True}, self.verify(self.report))
        cells = load_workbook(self.report)["Report"]
        self.assertEqual(self.link, cells["C2"].hyperlink.target)
        self.assertIsNone(cells["B2"].value)
        self.assertEqual(23, cells.row_dimensions[2].height)

    def test_accepted_numeric_cache_still_requires_verified_saved_type(self):
        def replace(t):
            t.find(f".//{wb.tag('c')}[@r='C2']/{wb.tag('v')}").text = "777"
        self.rejected(self.part, replace)

    def test_notes_with_plain_uri_cannot_substitute_for_clickable_primary_hyperlink(self):
        def remove_link(t):
            link = t.find(f".//{wb.tag('hyperlink')}[@ref='C2']")
            link.getparent().remove(link)
        self.rejected(self.part, remove_link)
        def change_external(t):
            next(n for n in t if n.get("Target") == self.link).set("Target","evidence.html#wrong")
        self.rejected(relpath(self.part), change_external)
        def drop_secondary(t):
            for shape in t.iter(f"{{{VML}}}shape"):
                data = shape.find(f"{{{EXCEL}}}ClientData")
                if data.findtext(f"{{{EXCEL}}}Column") == "1":
                    shape.attrib.pop("href")
        self.rejected(self.vml, drop_secondary)

    def test_existing_link_original_authors_comments_and_shapes_are_preserved(self):
        def reroute(t):
            next(n for n in t if n.get("Target") == "https://example.com/retained").set("Target","https://example.com/changed")
        self.rejected(relpath(self.part), reroute)
        def remove_note(t):
            n = t.find(f".//{wb.tag('comment')}[@ref='F2']")
            n.getparent().remove(n)
        self.rejected(self.comments, remove_note)
        def author(t):
            t.find(f".//{wb.tag('author')}").text = "Altered"
        self.rejected(self.comments, author)
        def erase_old_text(t):
            n = t.find(f".//{wb.tag('comment')}[@ref='D2']")
            next(n.iter(wb.tag("t"))).text = "Replacement"
        self.rejected(self.comments, erase_old_text)
        def move_old_note(t):
            next(t.iter(f"{{{VML}}}shape")).set("style", "visibility:visible")
        self.rejected(self.vml, move_old_note)

    def test_structural_insertions_and_deletions_are_both_detected(self):
        def insert(t):
            ET.SubElement(t, wb.tag("sheetProtection"), sheet="1")
        self.rejected(self.part, insert)
        def delete(t):
            node = t.find(wb.tag("dataValidations"))
            t.remove(node)
        self.rejected(self.part, delete)
        def row_style(t):
            t.find(f".//{wb.tag('row')}[@r='2']").set("ht","70")
        self.rejected(self.part, row_style)
        self.rejected("[Content_Types].xml", lambda t: next(n for n in t if n.get("PartName") == "/xl/styles.xml").set("ContentType","bad/type"))
        def extra_rel(t):
            ET.SubElement(t, t[0].tag, Id="rBad", Type=wb.REL+"/hyperlink", Target="https://example.com", TargetMode="External")
        self.rejected(relpath(self.part), extra_rel)

    def test_geometry_indexes_template_cells_once_for_a_batch_of_writes(self):
        class Counted(list):
            calls = 0
            def __iter__(self):
                self.calls += 1
                return super().__iter__()
        cells = Counted([{"address":"K2","formula_attributes":{"ref":"K2:K8"}}])
        template = {"sheets":[{"name":"Report","merged_ranges":["B3:D3"],"cells":cells}]}
        writes = [{"sheet":"Report","cell":f"A{i}"} for i in range(1,201)]
        writes.extend([{"sheet":"Report","cell":"B3"}, {"sheet":"Report","cell":"C3"}, {"sheet":"Report","cell":"K6"}])
        res = pub._geometry_issues(template, writes, "logical-task")
        self.assertEqual(1, cells.calls)
        self.assertEqual(2, len(res))
        self.assertTrue(any("C3" in i["reason"] for i in res))
        self.assertTrue(any("K2:K8" in i["reason"] for i in res))
