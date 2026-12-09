"""Exact streaming and loss-accountability regressions for JSON source exports."""
import io
import json
import tempfile
import tracemalloc
import unittest
from decimal import Decimal
from pathlib import Path

from getittaxed.source_json import has_named_arrays, iter_array, iter_named_arrays


def decoder():
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result
    return json.JSONDecoder(parse_int=str, parse_float=str, object_pairs_hook=pairs)


class NamedJsonStreamingTests(unittest.TestCase):
    def test_scalars_and_escaped_values_across_every_small_buffer(self):
        text = '[123456,-12.30e+4,true,false,null,"é\\n\\\"",{"amount":0.01}]'
        expected = decoder().decode(text)
        for size in range(1, 21):
            with self.subTest(size=size):
                self.assertEqual(expected, list(iter_array(io.StringIO(text), decoder(), size)))

    def test_named_tables_preserve_order_empty_arrays_decimal_and_duplicate_records(self):
        text = '{"Empty":[],"A\\u0020B":[{"id":"001","amount":0.10},{"id":"001","amount":0.10}],"Late":[{"new":7}]}'
        expected = decoder().decode(text)
        for size in (1, 2, 7, 64):
            source = io.StringIO(text)
            self.assertTrue(has_named_arrays(source, decoder(), size))
            self.assertEqual(0, source.tell())
            self.assertEqual(list(expected.items()), [(name, list(rows)) for name, rows in iter_named_arrays(source, decoder(), size)])

    def test_mixed_and_empty_objects_are_not_named_tables(self):
        for text in ('{}', '{"id":"001","tags":["a"]}', '{"tags":["a"],"id":"001"}'):
            source = io.StringIO(text)
            self.assertFalse(has_named_arrays(source, decoder(), 2))
            self.assertEqual(0, source.tell())
            self.assertEqual(decoder().decode(text), decoder().decode(source.read()))

    def test_rejects_duplicate_members_and_malformed_named_arrays(self):
        for text in ('{"a":[],"a":[]}', '{"a":[{"x":1,"x":2}]}', '{"a":[1e]}', '{"a":[{},]}', '{"a":[],}', '{"a":[]} trailing', '{"a":[{}],"b":['):
            with self.subTest(text=text):
                source = io.StringIO(text)
                with self.assertRaises(ValueError):
                    has_named_arrays(source, decoder(), 3)
                self.assertEqual(0, source.tell())

    def test_large_named_exports_do_not_materialize_all_records(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "large.json"
            count = 12000
            with path.open("w", encoding="utf-8") as stream:
                stream.write('{"Alpha":[')
                for i in range(count):
                    if i:
                        stream.write(",")
                    stream.write(json.dumps({"id": str(i), "amount": "0.01", "note": "x" * 400}))
                stream.write('],"Beta":[{"id":"b","amount":"0.20"}]}')
            self.assertGreater(path.stat().st_size, 5_000_000)
            tracemalloc.start()
            try:
                with path.open(encoding="utf-8") as stream:
                    self.assertTrue(has_named_arrays(stream, decoder()))
                    tables = iter_named_arrays(stream, decoder())
                    name, rows = next(tables)
                    self.assertEqual("Alpha", name)
                    total, observed = Decimal(0), 0
                    for row in rows:
                        self.assertEqual(str(observed), row["id"])
                        total += Decimal(row["amount"])
                        observed += 1
                    self.assertEqual((count, Decimal("120.00")), (observed, total))
                    name, rows = next(tables)
                    self.assertEqual(("Beta", [{"id": "b", "amount": "0.20"}]), (name, list(rows)))
                    self.assertEqual([], list(tables))
                _, peak = tracemalloc.get_traced_memory()
                self.assertLess(peak, 2_000_000)
            finally:
                tracemalloc.stop()


if __name__ == "__main__":
    unittest.main()
