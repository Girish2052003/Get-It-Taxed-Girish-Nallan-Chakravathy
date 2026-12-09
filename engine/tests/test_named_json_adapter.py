"""Adapter-level checks for named JSON table streaming."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed import sources


class NamedJsonAdapterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "export.json"

    def collect(self, text):
        self.path.write_text(text, encoding="utf-8-sig")
        tables = []
        for name, columns, meta, records in sources._json_tables(self.path, ".json"):
            rows = list(records)
            tables.append((name, list(columns), meta["position"], rows))
        return tables

    def test_named_tables_never_use_whole_file_decoder(self):
        with patch.object(sources, "_load_json", side_effect=AssertionError("Whole-file JSON decode")):
            tables = self.collect(' {"A":[{"id":"001","amount":0.10},{"id":"002","late":7}],"B":[{"amount":2.50}],"Empty":[]} ')
        self.assertEqual([
            ("A", ["id", "amount", "late"], "one_based_item", [(1, {"id":"001", "amount":"0.10"}, {}), (2, {"id":"002", "late":"7"}, {})]),
            ("B", ["amount"], "one_based_item", [(1, {"amount":"2.50"}, {})]),
            ("Empty", [], "one_based_item", []),
        ], tables)

    def test_mixed_object_preserves_original_record_semantics(self):
        tables = self.collect('{"tags":["a"],"id":"001","amount":0.10}')
        self.assertEqual([(None, ["tags", "id", "amount"], "one_based_item", [(1, {"tags":["a"], "id":"001", "amount":"0.10"}, {})])], tables)

    def test_malformed_later_table_fails_before_first_yield(self):
        for text in ('{"A":[{}],"B":[{},]}', '{"A":[{}],"A":[]}', '{"A":[{}],"B":[{"n":NaN}]}'):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    next(sources._json_tables(self.path, ".json"))


if __name__ == "__main__":
    unittest.main()
