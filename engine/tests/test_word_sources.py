"""Disposable Word packages: physical table identity, exact values and fail-closed layouts."""
import zipfile
from unittest.mock import patch
from xml.sax.saxutils import escape

from openpyxl import load_workbook
from getittaxed import execution, sources
from getittaxed.catalog_proof import verify_catalog
from engine.tests.verified_output_case import VerifiedOutputCase

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def cell(value):
    return "<w:tc><w:p><w:r><w:t xml:space='preserve'>" + escape(value) + "</w:t></w:r></w:p></w:tc>"


def grid(rows, *, marked=True, caption=None):
    properties = ("<w:tblPr><w:tblCaption w:val='" + caption + "'/></w:tblPr>") if caption else ""
    return "<w:tbl>" + properties + "".join(
        "<w:tr>" + ("<w:trPr><w:tblHeader/></w:trPr>" if marked and n == 0 else "") +
        "".join(cell(value) for value in row) + "</w:tr>" for n, row in enumerate(rows)) + "</w:tbl>"


def package(path, body):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>')
        archive.writestr("_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>')
        archive.writestr("word/document.xml", '<w:document xmlns:w="' + W + '"><w:body>' + body + '</w:body></w:document>')


class WordFinancialSources(VerifiedOutputCase):
    def index(self):
        inv = sources.index_sources(self.source, self.root / "cache")
        verify_catalog(inv)
        return inv

    def test_explicit_headers_multiple_tables_exact_decimal_and_saved_output(self):
        p = self.source / "unfamiliar.docx"
        package(p, "<w:p><w:r><w:t>Current settlement notes</w:t></w:r></w:p>" +
                grid([["Reference", "Amount"], ["001", "0.13"], ["001", "0.13"], ["002", "-0.06"]], caption="Movements") +
                grid([["Asset", "Metres"], ["X", "5"]], caption="Measurements"))
        inv = self.index()
        self.assertEqual([], inv["errors"])
        self.assertEqual("indexed", inv["files"][0]["status"])
        text, first, second = inv["tables"]
        self.assertEqual("text", text["metadata"]["record_type"])
        self.assertEqual(("Movements", "Measurements"), (first["sheet"], second["sheet"]))
        self.assertEqual([2, 3, 4], [r["row"] for r in sources.iter_records(inv, first["id"])])
        records = list(sources.iter_records(inv, first["id"]))
        self.assertEqual(["001", "001", "002"], [r["values"]["Reference"] for r in records])
        self.assertEqual([{"column": 1, "paragraphs": [4]}, {"column": 2, "paragraphs": [5]}],
                         records[0]["evidence"]["word_cells"])
        self.assertEqual(["Reference", "Amount"], first["metadata"]["declared_word_header"]["values"])
        self.book.active["A1"] = "Write sum of Amount from Movements in C5"
        self.book.active["A2"] = "Write sum of Metres from Measurements in C6"
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual((0.2, 5), (saved.active["C5"].value, saved.active["C6"].value))
        finally:
            saved.close()

    def test_unmarked_header_remains_a_physical_record_until_cited(self):
        package(self.source / "plain.docx", grid([["Ref", "Amount"], ["A", "3"], ["B", "7"]], marked=False))
        inv = self.index()
        self.assertEqual([], inv["errors"])
        table = inv["tables"][1]
        rows = list(sources.iter_records(inv, table["id"]))
        self.assertEqual([1, 2, 3], [r["row"] for r in rows])
        self.assertEqual("ambiguous_header", rows[0]["evidence"]["row_role"])
        self.book.active["A1"] = "Write sum of Amount; source header row is 1 in C5"
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual(10, saved.active["C5"].value)
        finally:
            saved.close()

    def test_dynamic_merged_or_malformed_later_table_rolls_back_whole_document(self):
        p = self.source / "bad.docx"
        first = grid([["Key", "Amount"], ["a", "10"]])
        for bad in (
            grid([["Another", "Value"], ["x"]]),
            grid([["Another", "Value"], ["x", "4"]]).replace("<w:tc>", "<w:tc><w:tcPr><w:gridSpan w:val='2'/></w:tcPr>", 1),
            grid([["Another", "Value"], ["x", "4"]]).replace("<w:t xml:space='preserve'>4</w:t>", "<w:fldChar w:fldCharType='begin'/><w:t>4</w:t>"),
            grid([["Another", "Another"], ["x", "4"]]),
        ):
            with self.subTest(bad=bad):
                package(p, first + bad)
                inv = self.index()
                self.assertEqual([], inv["tables"])
                self.assertEqual("unsupported", inv["files"][0]["status"])
                self.assertTrue(inv["errors"])

    def test_historical_text_only_table_capture_requires_fresh_audit(self):
        package(self.source / "old.docx", grid([["ID", "Amount"], ["A", "10"]]))
        original = sources._tables
        def historical(path, fmt):
            return sources._text_tables(path, fmt) if fmt == ".docx" else original(path, fmt)
        with patch.object(sources, "INDEX_VERSION", "v20"), patch.object(sources, "_tables", historical):
            old = self.index()
        self.assertEqual("text_only", old["files"][0]["status"])
        sources.verify_inventory_integrity(old)
        with self.assertRaisesRegex(sources.SourceCompatibilityError, "word_table_population"):
            sources.verify_inventory_integrity(old, require_current_reader=True)
        fresh = self.index()
        self.assertEqual("indexed", fresh["files"][0]["status"])
        self.assertNotEqual(old["tables"][0]["index_member"], fresh["tables"][0]["index_member"])

    def test_prose_only_documents_retain_ordinary_text_only_semantics(self):
        package(self.source / "memo.docx", "<w:p><w:r><w:t>Only a note</w:t></w:r></w:p>")
        inv = self.index()
        self.assertEqual([], inv["errors"])
        self.assertEqual("text_only", inv["files"][0]["status"])
        table, = inv["tables"]
        self.assertEqual(["Only a note"], [r["values"]["text"] for r in sources.iter_records(inv, table["id"])])
