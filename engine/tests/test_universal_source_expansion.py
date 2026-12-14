"""Generic evidence improvements, with exact independent known-answer checks."""
import hashlib
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed import execution, sources
from getittaxed.catalog_proof import verify_catalog
from getittaxed.source_tree import walk_topdown


class UniversalSourceExpansion(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()
        self.cache = self.root / "cache"

    def index(self):
        inv = sources.index_sources(self.incoming, self.cache)
        verify_catalog(inv)
        return inv

    def sum(self, inv, table, field, expected):
        task = {"id": "total", "kind": "aggregate", "sheet": "Answer", "target": "B7",
                "depends_on": [], "requirement_refs": [],
                "operation": {"type": "aggregate", "table_id": table["id"], "aggregate": "sum", "field": field}}
        ctx = {"scope": {}, "upstream": {}, "inventory": inv}
        result = execution.execute_task(task, ctx)
        self.assertEqual("computed", result["status"], result)
        self.assertEqual(expected, result["value"])
        self.assertTrue(execution.verify_task(task, result, ctx)["passed"])
        return result

    def test_nested_objects_expose_exact_scalars_without_expanding_arrays(self):
        p = self.incoming / "arbitrary.json"
        p.write_text('[{"id":"0001","order":{"a/b":{"~price":1.003},"items":[{"value":100}]}},'
                     '{"id":"0002","order":{"a/b":{"~price":0.997},"items":[{"value":900}]}}]', encoding="utf-8")
        inv = self.index()
        self.assertEqual([], inv["errors"])
        table, = inv["tables"]
        key = "json-pointer:/order/a~1b/~0price"
        self.assertEqual({key: "/order/a~1b/~0price"}, table["metadata"]["json_pointer_columns"])
        rows = list(sources.iter_records(inv, table["id"]))
        self.assertEqual(2, len(rows))
        self.assertEqual(["0001", "0002"], [r["values"]["id"] for r in rows])
        self.assertEqual([{"value": "100"}], rows[0]["values"]["order"]["items"])
        self.assertEqual("1.003", rows[0]["values"][key])
        self.assertEqual({key: "/order/a~1b/~0price"}, rows[0]["evidence"]["json_pointers"])
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), table["sha256"])
        self.sum(inv, table, key, "2")
        self.assertEqual(inv["sha256"], self.index()["sha256"])

    def test_named_json_and_json_lines_preserve_late_and_missing_fields(self):
        (self.incoming / "named.json").write_text('{"A":[{"nested":{"rate":2}},{"nested":{}}],"B":[{"nested":{"rate":9}}]}')
        (self.incoming / "lines.jsonl").write_text('{"nested":{"rate":3}}\n\n{"nested":{"rate":7}}\n')
        inv = self.index()
        self.assertEqual([], inv["errors"])
        key = "json-pointer:/nested/rate"
        a = next(t for t in inv["tables"] if t["sheet"] == "A")
        rows = list(sources.iter_records(inv, a["id"]))
        self.assertEqual(["2", None], [r["values"][key] for r in rows])
        b = next(t for t in inv["tables"] if t["sheet"] == "B")
        self.assertEqual(["9"], [r["values"][key] for r in sources.iter_records(inv, b["id"])])
        # These compatible populations must not be silently omitted, even
        # when only one named table is requested by an aggregate task.
        task = {"id": "total", "kind": "aggregate", "sheet": "Answer", "target": "B7",
                "depends_on": [], "requirement_refs": [],
                "operation": {"type": "aggregate", "table_id": b["id"], "aggregate": "sum", "field": key}}
        result = execution.execute_task(task, {"scope": {}, "upstream": {}, "inventory": inv})
        self.assertEqual("unresolved", result["status"], result)
        self.assertIn("Unaccounted compatible source partitions", str(result))
        lines = next(t for t in inv["tables"] if t["path"] == "lines.jsonl")
        self.assertEqual([1, 3], [r["row"] for r in sources.iter_records(inv, lines["id"])])
        # Select a genuinely separate synthetic source population, rather
        # than disabling the completeness guard or changing its expected value.
        (self.incoming / "named.json").unlink()
        isolated = self.index()
        table, = isolated["tables"]
        self.sum(isolated, table, key, "10")

    def test_json_pointer_collision_in_either_order_rolls_back_whole_source(self):
        p = self.incoming / "conflict.json"
        for text in ('[{"data":{"v":1}},{"json-pointer:/data/v":2}]',
                     '[{"json-pointer:/data/v":2},{"data":{"v":1}}]'):
            p.write_text(text)
            inv = self.index()
            self.assertEqual([], inv["tables"])
            self.assertEqual("processing_failure", inv["files"][0]["status"])
            self.assertIn("collides", inv["errors"][0]["message"])

    def test_older_nested_catalog_is_readable_but_not_current_financial_evidence(self):
        (self.incoming / "prior.json").write_text('[{"nested":{"amount":1}}]')
        with patch.object(sources, "INDEX_VERSION", "v19"), \
                patch("getittaxed.source_json.nested_scalar_fields", return_value=iter(())):
            old = self.index()
        sources.verify_inventory_integrity(old)
        with self.assertRaisesRegex(sources.SourceCompatibilityError, "nested_json_scalar_columns"):
            sources.verify_inventory_integrity(old, require_current_reader=True)
        fresh = self.index()
        self.sum(fresh, fresh["tables"][0], "json-pointer:/nested/amount", "1")

    def test_ordinary_xml_extension_routes_flat_records_and_rejects_late_failure(self):
        p = self.incoming / "export.xml"
        xml = '<rows xmlns:p="urn:unit"><row><p:ID>001</p:ID><Amount>1.003</Amount></row>\n' \
              '<row><Amount>0.997</Amount><p:ID>002</p:ID></row></rows>'
        p.write_text(xml)
        inv = self.index()
        self.assertEqual([], inv["errors"])
        table, = inv["tables"]
        self.assertEqual("xmlrecords", table["metadata"]["format"])
        self.sum(inv, table, "Amount", "2")
        rows = list(sources.iter_records(inv, table["id"]))
        self.assertEqual("002", rows[1]["values"]["{urn:unit}ID"])
        self.assertEqual(2, rows[1]["evidence"]["field_lines"]["Amount"])
        for bad in (xml.replace("<Amount>0.997</Amount>", "<Other>0.997</Other>"),
                    '<!DOCTYPE rows [<!ENTITY x "3">]>' + xml.replace("0.997", "&x;")):
            p.write_text(bad)
            result = self.index()
            self.assertEqual([], result["tables"])
            self.assertTrue(result["errors"])

    def test_renamed_excel_template_uses_exact_content_type(self):
        p = self.root / "original.xltx"
        book = Workbook()
        book.template = True
        book.active.append(["Key", "Amount"])
        book.active.append(["a", 9])
        book.save(p)
        book.close()
        (self.incoming / "renamed.bin").write_bytes(p.read_bytes())
        inv = self.index()
        self.assertEqual([], inv["errors"])
        table, = inv["tables"]
        self.assertEqual(".xltx", table["detected_format"])
        self.assertEqual("xltx", table["metadata"]["format"])
        self.assertEqual("9", list(sources.iter_records(inv, table["id"]))[-1]["values"]["Amount"])

    def test_real_nested_folders_and_hidden_pruning_keep_source_identities(self):
        current = self.incoming
        for _ in range(25):
            current = current / "d"
            current.mkdir()
        (current / "records.json").write_text('[{"Amount":1},{"Amount":2}]')
        (self.incoming / ".excluded").mkdir()
        (self.incoming / ".excluded" / "records.json").write_text('[{"Amount":500}]')
        inv = sources.index_sources(self.incoming, self.cache, include_hidden=False)
        verify_catalog(inv)
        self.assertEqual([], inv["errors"])
        table, = inv["tables"]
        self.assertEqual("d/" * 25 + "records.json", table["path"])
        self.sum(inv, table, "Amount", "3")
        self.assertEqual([".excluded/"], inv["excluded_hidden"])

    def test_iterative_walker_handles_very_deep_tree_and_pruned_siblings(self):
        # Exercise 1,500 levels without assuming a host filesystem path limit.
        # The real-tree test above independently checks actual source extraction.
        errors = []
        class Entry:
            def __init__(self, name, directory):
                self.name, self.directory = name, directory
            def is_dir(self):
                return self.directory

        class Listing:
            def __init__(self, entries):
                self.entries = entries
            def __enter__(self):
                return iter(self.entries)
            def __exit__(self, *exc):
                return False

        def listing(path):
            depth = str(path).count(os.sep)
            return Listing([Entry("next", True), Entry("pruned", True)] if depth < 1500
                           else [Entry("end.json", False)])

        with patch("getittaxed.source_tree.os.lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR)), \
                patch("getittaxed.source_tree.os.scandir", side_effect=listing):
            count = 0
            for _, dirs, names in walk_topdown("root", onerror=errors.append):
                count += 1
                if dirs:
                    dirs.remove("pruned")
            self.assertEqual(["end.json"], names)
        self.assertEqual(1501, count)
        self.assertEqual([], errors)


if __name__ == "__main__":
    unittest.main()
