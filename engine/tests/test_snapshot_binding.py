"""User-selected XLSX snapshots and formula readback without live relationships."""
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.workbook.external_link.external import ExternalLink, ExternalBook
from openpyxl.packaging.relationship import Relationship

from getittaxed import workbooks as wb
from getittaxed.service import Application


class SnapshotBinding(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = Application(self.root / "private", recover=False)
        self.addCleanup(self.app.shutdown)
        self.master, self.source, self.new = (self.root / p for p in ("Master.xlsx", "Other.xlsx", "Bound.xlsx"))
        self.workbook()
        self.inputs()

    def workbook(self, label="Other.xlsx", *, external=False):
        book = Workbook()
        tab = book.active
        tab["A1"] = "Regular"
        tab["B3"] = f"=SUM('[{label}]Data tab'!$A$1:A2)*2"
        tab["B4"] = f"='[{label}]Data tab'!A$2+B3"
        tab["C1"] = '="[text]"'
        if external:
            link = ExternalLink(externalBook=ExternalBook(id="rId1"))
            link.file_link = Relationship(type="externalLinkPath", TargetMode="External", Target="file:///not-authorized.xlsx", Id="rId1")
            book._external_links.append(link)
        book.save(self.master)

    def inputs(self, second=-7):
        book = Workbook()
        book.active.title = "Data tab"
        book.active["A1"] = 25.75
        book.active["A2"] = second
        book.save(self.source)

    def bind(self, **kw):
        return self.app.dispatch("workspace.bind_snapshot", {"template_path": str(self.master),
                                 "source": str(self.source), "export_path": str(self.new), **kw})

    def test_numeric_range_multiple_absolute_references_and_formula_strings(self):
        before = wb.digest_file(self.master)
        preview = self.bind()
        self.assertFalse(self.new.exists())
        self.assertEqual(preview["inputs"][0]["cells"], {"A1": "25.75", "A2": "-7"})
        self.bind(confirmed=True, review_sha256=preview["review_sha256"])
        opened = load_workbook(self.new)
        alias = opened.sheetnames[1]
        self.assertEqual(opened[alias]["A1"].value, 25.75)
        self.assertEqual(opened[alias]["A2"].value, -7)
        self.assertEqual(opened.active["B3"].value, f"=SUM('{alias}'!$A$1:A2)*2")
        self.assertEqual(opened.active["B4"].value, f"='{alias}'!A$2+B3")
        self.assertEqual(opened.active["C1"].value, '="[text]"')
        self.assertEqual(before, wb.digest_file(self.master))
        with self.assertRaises(ValueError):
            self.bind(confirmed=True, review_sha256=preview["review_sha256"])

    def test_only_explicitly_supplied_bytes_for_indexed_office_link(self):
        self.workbook("1", external=True)
        preview = self.bind()
        self.bind(confirmed=True, review_sha256=preview["review_sha256"])
        with ZipFile(self.new) as package:
            self.assertFalse(any("externallinks" in s.lower() for s in package.namelist()))
        opened = load_workbook(self.new)
        self.assertFalse(opened._external_links)
        self.assertEqual(opened.worksheets[1]["A2"].value, -7)

    def test_unselected_target_cached_formula_blank_or_changed_snapshot_refused(self):
        preview = self.bind()
        self.inputs(8)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.bind(confirmed=True, review_sha256=preview["review_sha256"])
        for bad in ("=1+2", None, True, "4"):
            self.inputs(bad)
            with self.assertRaisesRegex(ValueError, "literal numeric"):
                self.bind()
        self.inputs()
        self.workbook("Different.xlsx")
        with self.assertRaisesRegex(ValueError, "selected snapshot"):
            self.bind()
        self.assertFalse(self.new.exists())
