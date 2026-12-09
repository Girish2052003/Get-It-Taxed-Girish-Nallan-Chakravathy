"""Retained raw OOXML escape spellings cannot become current decoded identities."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lxml import etree as ET
from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution, sources, workbooks as wb
from getittaxed.catalog_proof import verify_catalog
from engine.tests.test_workbook_computation_features import rewrite


class SourceTextCompatibilityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()
        self.cache = self.root / "cache"
        self.template = self.root / "template.xlsx"
        book = Workbook()
        book.active.title = "Audit"
        book.active["A1"] = "Count every source transaction."
        book.save(self.template)

    def capture(self, kind, value):
        path = self.incoming / "export.xlsx"
        book = Workbook()
        book.active.title = "Entries"
        book.active.append(["ID", "Branch", "Amount"])
        book.active.append(["row-1", "plain", 5])
        # Isolate the historical text decoder from ordinary-header ambiguity:
        # this fixture declares its physical header in the native workbook.
        book.active.add_table(Table(displayName="DeclaredEntries", ref="A1:C2"))
        book.save(path)
        def cells(raw):
            tree = ET.fromstring(raw)
            cell = tree.find(f".//{wb.tag('c')}[@r='B2']")
            cell.clear()
            cell.set("r", "B2")
            if kind in {"inline", "split"}:
                cell.set("t", "inlineStr")
                inline = ET.SubElement(cell, wb.tag("is"))
                if kind == "split":
                    for part in ("_x00", "41_"):
                        ET.SubElement(ET.SubElement(inline, wb.tag("r")), wb.tag("t")).text = part
                else:
                    ET.SubElement(inline, wb.tag("t")).text = value
            else:
                cell.set("t", "s" if kind in {"shared", "unused_shared"} else "str")
                if kind == "formula":
                    ET.SubElement(cell, wb.tag("f")).text = "UNKNOWN()"
                ET.SubElement(cell, wb.tag("v")).text = "0" if kind in {"shared", "unused_shared"} else value
            return ET.tostring(tree)
        changes = {"xl/worksheets/sheet1.xml": cells}
        if kind in {"shared", "unused_shared"}:
            def relationship(raw):
                tree = ET.fromstring(raw)
                ET.SubElement(tree, tree[0].tag, Id="sharedText", Type=wb.REL + "/sharedStrings", Target="sharedStrings.xml")
                return ET.tostring(tree)
            shared = ET.Element(wb.tag("sst"), nsmap={None: wb.NS})
            for entry in (["plain", value] if kind == "unused_shared" else [value]):
                ET.SubElement(ET.SubElement(shared, wb.tag("si")), wb.tag("t")).text = entry
            changes.update({"xl/_rels/workbook.xml.rels": relationship, "xl/sharedStrings.xml": ET.tostring(shared)})
        rewrite(path, changes)
        # This is the actual prior decoding contract, in its genuine v16 shard.
        with patch.object(sources, "INDEX_VERSION", "v16"), patch.object(wb, "decode_xstring", lambda text: text):
            inventory = sources.index_sources(self.incoming, self.cache)
        self.assertEqual([], inventory["errors"])
        verify_catalog(inventory)
        return inventory, inventory["tables"][0]

    def calculate(self, inventory, table):
        task = {"id": "count", "sheet": "Audit", "target": "B1", "kind": "aggregate", "depends_on": [],
                "requirement_refs": [{"sheet": "Audit", "cell": "A1", "text": "Count every source transaction."}],
                "operation": {"table_id": table["id"], "aggregate": "count"}}
        context = {"inventory": inventory, "scope": {}, "template_path": str(self.template)}
        result = execution.execute_task(task, context)
        return result, execution.verify_task(task, result, context)

    def test_changed_inline_shared_and_text_result_keys_require_a_new_capture(self):
        for kind in ("inline", "shared", "str"):
            for raw, decoded in (("_x0041_", "A"), ("_x005F_x0041_", "_x0041_")):
                with self.subTest(kind=kind, raw=raw):
                    old, table = self.capture(kind, raw)
                    original = sources.encoded(old)
                    hashes = {name: wb.digest_file(name) for name in (table["data_path"], old["files"][0]["snapshot_path"])}
                    self.assertEqual(raw, next(sources.iter_records(old, table["id"]))["values"]["Branch"])
                    with self.assertRaises(sources.SourceCompatibilityError) as caught:
                        sources.verify_inventory_integrity(old, require_current_reader=True)
                    self.assertEqual("ooxml_escaped_text", caught.exception.details["dependency"]["feature"])
                    result, proof = self.calculate(old, table)
                    self.assertEqual("source_contract_incompatible", result["category"])
                    self.assertEqual([], result["writes"])
                    self.assertFalse(proof["passed"])
                    verify_catalog(old)
                    self.assertEqual(original, sources.encoded(old))
                    self.assertEqual(hashes, {name: wb.digest_file(name) for name in hashes})
                    current = sources.index_sources(self.incoming, self.cache)
                    fresh = current["tables"][0]
                    self.assertEqual("v18", current["index_version"])
                    self.assertNotEqual(table["data_path"], fresh["data_path"])
                    self.assertEqual(decoded, next(sources.iter_records(current, fresh["id"]))["values"]["Branch"])
                    self.assertTrue(self.calculate(current, fresh)[1]["passed"])

    def test_clean_run_boundaries_unused_shared_entries_and_formula_caches_stay_usable(self):
        for kind, raw in (("inline", "plain _xZZZZ_"), ("split", "unused"),
                          ("unused_shared", "_x0041_"), ("formula", "_x0041_")):
            with self.subTest(kind=kind):
                old, table = self.capture(kind, raw)
                sources.verify_inventory_integrity(old, require_current_reader=True)
                result, proof = self.calculate(old, table)
                self.assertEqual("1", result["value"], result)
                self.assertTrue(proof["passed"], proof)

    def test_retained_text_scan_does_not_load_whole_worksheet_or_shared_string_xml(self):
        old, _ = self.capture("shared", "_x0041_")
        original = wb.xml
        def bounded_xml(package, part):
            if part == "xl/sharedStrings.xml" or (part.startswith("xl/worksheets/") and "/_rels/" not in part):
                raise AssertionError("Retained text compatibility must stream source text parts")
            return original(package, part)
        with patch.object(wb, "xml", bounded_xml), self.assertRaises(sources.SourceCompatibilityError):
            sources.verify_inventory_integrity(old, require_current_reader=True)


if __name__ == "__main__":
    unittest.main()
