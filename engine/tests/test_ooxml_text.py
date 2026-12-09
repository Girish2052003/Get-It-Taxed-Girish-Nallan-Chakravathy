"""Physical OOXML fixtures for escaped text, citations, and saved readback."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from lxml import etree as ET
from openpyxl import Workbook
from openpyxl.comments import Comment

from getittaxed import publication, sources
from getittaxed import workbooks as wb
from getittaxed.contracts import PlanError
from getittaxed.requirements import evidence_index, grounded_refs


class OoxmlTextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def source_fixture(self):
        source = self.folder / "incoming"
        source.mkdir()
        initial, target = self.folder / "initial.xlsx", source / "source.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Report"
        for row in (["Preamble", None], ["Key", "Value"], ["Shared", 1],
                    ["Inline", 2], ["Calculated", '="literal _x0041_"']):
            sheet.append(row)
        sheet.merge_cells("A1:B1")
        book.save(initial)
        book.close()
        with zipfile.ZipFile(initial) as package:
            parts = {item.filename: package.read(item) for item in package.infolist()}
        tree = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
        tree.find(f".//{wb.tag('c')}[@r='A1']/{wb.tag('is')}/{wb.tag('t')}").text = "Preamble_x000D_Second line"
        tree.find(f".//{wb.tag('c')}[@r='A4']/{wb.tag('is')}/{wb.tag('t')}").text = "Inline_x000D_Second line"
        shared = tree.find(f".//{wb.tag('c')}[@r='A3']")
        shared.remove(shared.find(wb.tag("is")))
        shared.set("t", "s")
        ET.SubElement(shared, wb.tag("v")).text = "0"
        cached = tree.find(f".//{wb.tag('c')}[@r='B5']")
        cached.set("t", "str")
        cached.find(wb.tag("v")).text = "literal _x005F_x0041_"
        parts["xl/worksheets/sheet1.xml"] = ET.tostring(tree)
        relationships = ET.fromstring(parts["xl/_rels/workbook.xml.rels"])
        ET.SubElement(relationships, relationships[0].tag, Id="sharedText", Type=wb.REL + "/sharedStrings", Target="sharedStrings.xml")
        parts["xl/_rels/workbook.xml.rels"] = ET.tostring(relationships)
        types = ET.fromstring(parts["[Content_Types].xml"])
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Override",
                      PartName="/xl/sharedStrings.xml", ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml")
        parts["[Content_Types].xml"] = ET.tostring(types)
        parts["xl/sharedStrings.xml"] = f'<sst xmlns="{wb.NS}"><si><t>Shared _x005F_x0041_ _xD83D__xDE00_</t></si></sst>'.encode()
        with zipfile.ZipFile(target, "w") as package:
            for name, data in parts.items():
                package.writestr(name, data)
        return source, target

    def test_rich_text_decodes_controls_literal_escapes_and_surrogate_pairs_once(self):
        node = ET.fromstring(f'<si xmlns="{wb.NS}"><t>Line_x000D_Keep _x005F_x0041_ _xD83D__xDE00_</t></si>')
        self.assertEqual("Line\rKeep _x0041_ 😀", wb.rich_text(node))

    def test_rich_text_run_boundaries_do_not_create_escape_sequences(self):
        node = ET.fromstring(f'<si xmlns="{wb.NS}"><r><t>_x00</t></r><r><t>41_</t></r></si>')
        self.assertEqual("_x0041_", wb.rich_text(node))

    def test_overlapping_literal_escape_prefixes_are_all_protected(self):
        from getittaxed.ooxml_text import decode_xstring, encode_xstring
        self.assertEqual("_x005F_x0041_x005F_x0042_", encode_xstring("_x0041_x0042_"))
        for value in ("_x0041_x0042_", "_x005F_x0041_", "_x000D_", "_x005F_"):
            with self.subTest(value=value):
                self.assertEqual(value, decode_xstring(encode_xstring(value)))

    def test_unpaired_surrogate_is_explicitly_rejected(self):
        for raw in ("_xD800_", "_xDC00_", "_xD800_middle_xDC00_"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                wb.rich_text(ET.fromstring(f'<si xmlns="{wb.NS}"><t>{raw}</t></si>'))

    def test_inline_shared_cached_strings_and_exact_citations_preserve_original_bytes(self):
        _, path = self.source_fixture()
        original = wb.digest_file(path)
        template = wb.inspect_template(path)
        cells = {cell["address"]: cell for cell in template["sheets"][0]["cells"]}
        self.assertEqual("Preamble\rSecond line", cells["A1"]["value"])
        self.assertEqual("Shared _x0041_ 😀", cells["A3"]["value"])
        self.assertEqual("Inline\rSecond line", cells["A4"]["value"])
        self.assertEqual("literal _x0041_", cells["B5"]["value"])
        reference = {"sheet": "Report", "cell": "A1", "text": "Preamble\rSecond line"}
        self.assertEqual([reference], grounded_refs([reference], evidence_index(template)))
        with self.assertRaises(PlanError):
            grounded_refs([{**reference, "text": "Preamble_x000D_Second line"}], evidence_index(template))
        self.assertEqual(original, template["sha256"])
        self.assertEqual(original, wb.digest_file(path))

    def test_fresh_source_index_does_not_reuse_prior_escaped_text_cache(self):
        root, path = self.source_fixture()
        original = wb.digest_file(path)
        cache = self.folder / "cache"
        def old_rich_text(node):
            return "" if node is None else "".join(t.text or "" for t in node.xpath("./m:t|./m:r/m:t", namespaces={"m": wb.NS}))
        with patch.object(sources, "INDEX_VERSION", "v12"), patch.object(wb, "rich_text", side_effect=old_rich_text):
            old = sources.index_sources(root, cache)
        current = sources.index_sources(root, cache)
        self.assertNotEqual("v12", current["index_version"])
        self.assertEqual([], old["errors"])
        self.assertEqual([], current["errors"])
        self.assertEqual("Preamble_x000D_Second line", old["tables"][0]["metadata"]["preamble"][0]["values"][0])
        self.assertEqual("Preamble\rSecond line", current["tables"][0]["metadata"]["preamble"][0]["values"][0])
        old_rows = list(sources.iter_records(old, old["tables"][0]["id"]))
        new_rows = list(sources.iter_records(current, current["tables"][0]["id"]))
        self.assertEqual([1, 2, 3, 4, 5], [r["row"] for r in old_rows])
        self.assertEqual([1, 2, 3, 4, 5], [r["row"] for r in new_rows])
        self.assertEqual("Shared _x005F_x0041_ _xD83D__xDE00_", old_rows[2]["values"]["Key"])
        self.assertEqual("Shared _x0041_ 😀", new_rows[2]["values"]["Key"])
        for inventory in (old, current):
            sources.verify_inventory_integrity(inventory)
            self.assertEqual(original, inventory["files"][0]["sha256"])
        self.assertEqual(original, wb.digest_file(path))

    def test_saved_cells_formula_cache_and_appended_comments_keep_literal_text(self):
        template, report = self.folder / "template.xlsx", self.folder / "report.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Report"
        sheet["A1"] = "Destination"
        sheet["A2"] = "Second destination"
        sheet["A2"].comment = Comment("Original_x000D_note", "Reviewer")
        sheet["B1"] = '="literal _x0041_"'
        book.save(template)
        book.close()
        original = wb.digest_file(template)
        value = "Line\rLiteral _x0041_\tNext\n😀"
        writes = [{"sheet": "Report", "cell": "A1", "kind": "value", "value": value, "value_type": "text"},
                  {"sheet": "Report", "cell": "B1", "kind": "formula", "value": '="literal _x0041_"',
                   "cached_value": "literal _x0041_", "value_type": "text"}]
        notes = [{"sheet": "Report", "cell": cell, "text": "Evidence\rKeep _x0041_"} for cell in ("A1", "A2")]
        wb.write_report(template, report, writes, notes)
        with zipfile.ZipFile(report) as package:
            tree = wb.xml(package, "xl/worksheets/sheet1.xml")
            self.assertEqual("Line_x000D_Literal _x005F_x0041_\tNext\n😀", tree.find(f".//{wb.tag('c')}[@r='A1']/{wb.tag('is')}/{wb.tag('t')}").text)
            self.assertEqual("literal _x005F_x0041_", tree.find(f".//{wb.tag('c')}[@r='B1']/{wb.tag('v')}").text)
            self.assertEqual('"literal _x0041_"', tree.find(f".//{wb.tag('c')}[@r='B1']/{wb.tag('f')}").text)
            comments_part = next(part for kind, part in wb.relationships(package, "xl/worksheets/sheet1.xml").values() if kind == "comments")
            comments = wb.xml(package, comments_part)
            additions = [node.text for node in comments.iter(wb.tag("t"))]
            self.assertIn("Evidence_x000D_Keep _x005F_x0041_", additions)
            self.assertIn("\n\nGet It Taxed\nEvidence_x000D_Keep _x005F_x0041_", additions)
            self.assertIn("Original_x000D_note", additions)
        proof = publication.verify_saved_report(template, report, writes, notes)
        self.assertTrue(proof["original_parts_preserved"])
        actual = wb.inspect_template(report)
        self.assertEqual(value, next(c["value"] for c in actual["sheets"][0]["cells"] if c["address"] == "A1"))
        self.assertEqual(original, wb.digest_file(template))

    def test_control_escape_boundaries_preserve_saved_values_caches_and_comments(self):
        template, report = self.folder / "boundaries.xlsx", self.folder / "boundary-report.xlsx"
        values = ["_x0041\r", "_x0041\x00", "_x005F\r", "\r_x0041", "\r_x0041_",
                  "_x0041_x0042\r", "_x0041\n", "_x0041\t", "_x0041\uffff"]
        book = Workbook()
        sheet = book.active
        sheet.title = "Report"
        writes, notes = [], []
        for row, value in enumerate(values, 1):
            sheet.cell(row, 1, "Destination")
            sheet.cell(row, 2, f"=A{row}")
            writes.extend([{"sheet": "Report", "cell": f"A{row}", "kind": "value", "value": value, "value_type": "text"},
                           {"sheet": "Report", "cell": f"B{row}", "kind": "formula", "value": f"=A{row}",
                            "cached_value": value, "value_type": "text"}])
            notes.append({"sheet": "Report", "cell": f"A{row}", "text": value})
        book.save(template)
        book.close()
        wb.write_report(template, report, writes, notes)
        with zipfile.ZipFile(report) as package:
            tree = wb.xml(package, "xl/worksheets/sheet1.xml")
            self.assertEqual("_x005F_x0041_x000D_", tree.find(f".//{wb.tag('c')}[@r='A1']/{wb.tag('is')}/{wb.tag('t')}").text)
            self.assertEqual("_x005F_x0041_x0000_", tree.find(f".//{wb.tag('c')}[@r='B2']/{wb.tag('v')}").text)
            comments_part = next(part for kind, part in wb.relationships(package, "xl/worksheets/sheet1.xml").values() if kind == "comments")
            comments = wb.xml(package, comments_part)
            self.assertEqual("_x005F_x0041_x000D_", comments.find(f".//{wb.tag('comment')}[@ref='A1']/{wb.tag('text')}/{wb.tag('r')}/{wb.tag('t')}").text)
        self.assertTrue(publication.verify_saved_report(template, report, writes, notes)["original_parts_preserved"])
        actual = {cell["address"]: cell["value"] for cell in wb.inspect_template(report)["sheets"][0]["cells"]}
        for row, value in enumerate(values, 1):
            self.assertEqual(value, actual[f"A{row}"])
            self.assertEqual(value, actual[f"B{row}"])


if __name__ == "__main__":
    unittest.main()
