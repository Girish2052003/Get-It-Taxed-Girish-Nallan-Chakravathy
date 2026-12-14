"""Known-answer contracts for additional named records through the ordinary audit reader."""
import contextlib
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from getittaxed import execution, sources
from getittaxed.catalog_proof import verify_catalog


class SnapshotReaders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "incoming"
        self.input.mkdir()
        self.cache = self.root / "cache"

    def read(self):
        inv = sources.index_sources(self.input, self.cache)
        self.assertEqual([], inv["errors"])
        verify_catalog(inv)
        for t in inv["tables"]:
            self.assertEqual(1, t["metadata"]["reader_contract"])
            path = self.input / t["path"]
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), t["sha256"])
        return inv

    def check_sum(self, inv, expected):
        table, = inv["tables"]
        task = {"id": "total", "kind": "aggregate", "sheet": "Result", "target": "B7", "depends_on": [],
                "requirement_refs": [{"sheet": "Result", "cell": "A1", "text": "Sum Amount."}],
                "operation": {"type": "aggregate", "table_id": table["id"], "aggregate": "sum", "field": "Amount"}}
        ctx = {"scope": {}, "upstream": {}, "inventory": inv}
        result = execution.execute_task(task, ctx)
        self.assertEqual(result["status"], "computed", result)
        self.assertEqual(expected, result["value"])
        self.assertTrue(execution.verify_task(task, result, ctx)["passed"])
        self.assertEqual(inv["sha256"], self.read()["sha256"])
        return list(sources.iter_records(inv, table["id"]))

    def invalid(self):
        inv = sources.index_sources(self.input, self.cache)
        self.assertEqual([], inv["tables"])
        self.assertTrue(inv["errors"])
        self.assertIn(inv["files"][0]["status"], ("processing_failure", "unsupported"))

    def test_explicit_fixed_width_preserves_unicode_leading_zero_and_late_errors(self):
        p = self.input / "export.fwf"
        p.write_text("#widths=4,7\nCodeAmount \n001α  11.02\n002γ  -1.02\n", encoding="utf-8")
        records = self.check_sum(self.read(), "10")
        self.assertEqual([3, 4], [r["row"] for r in records])
        self.assertEqual("001α", records[0]["values"]["Code"])
        p.write_bytes(p.read_bytes() + b"bad\n")
        self.invalid()
        p.write_bytes(b"CodeAmount\n001 2\n")
        self.invalid()

    def test_sqlite_read_only_snapshot_quoted_name_nulls_and_record_identity(self):
        p = self.input / "moved.sqlite"
        with contextlib.closing(sqlite3.connect(p)) as db:
            db.execute('CREATE TABLE "Store "" South" (Code TEXT, Amount TEXT, Extra INTEGER)')
            db.executemany('INSERT INTO "Store "" South" (rowid, Code, Amount, Extra) VALUES (?,?,?,?)',
                           [(89, "0002", "0.07", 0), (12, "0001", "0.13", None)])
            db.commit()
        original = p.read_bytes()
        inv = self.read()
        records = self.check_sum(inv, "0.2")
        self.assertEqual('Store " South', inv["tables"][0]["sheet"])
        self.assertEqual(["12", "89"], [r["evidence"]["sqlite_rowid"] for r in records])
        self.assertEqual(["Extra"], records[0]["evidence"]["null_fields"])
        self.assertEqual("0", records[1]["values"]["Extra"])
        self.assertEqual("0001", records[0]["values"]["Code"])
        self.assertEqual(original, p.read_bytes())
        self.assertEqual([p], list(self.input.iterdir()))
        (self.input / "moved.sqlite-wal").write_bytes(b"uncommitted")
        self.invalid()

    def test_sqlite_without_rowid_and_hidden_or_unsupported_columns(self):
        p = self.input / "export.sqlite3"
        with contextlib.closing(sqlite3.connect(p)) as db:
            db.execute("CREATE TABLE moves (code TEXT PRIMARY KEY, Amount INTEGER) WITHOUT ROWID")
            db.executemany("INSERT INTO moves VALUES (?,?)", [("z", 8), ("a", 9)])
            db.commit()
        rows = self.check_sum(self.read(), "17")
        self.assertEqual(["a", "z"], [r["values"]["code"] for r in rows])
        with contextlib.closing(sqlite3.connect(p)) as db:
            db.execute("CREATE TABLE extra (x BLOB)")
            db.execute("INSERT INTO extra VALUES (x'AB')")
            db.commit()
        self.invalid()
        with contextlib.closing(sqlite3.connect(p)) as db:
            db.execute("DROP TABLE extra")
            db.execute("CREATE VIEW attempts AS SELECT * FROM moves")
        self.invalid()

    def test_html_tables_are_inert_rectangular_and_coordinates_are_stable(self):
        p = self.input / "report.htm"
        html = ('<html><body><script>throw 1</script><table><thead><tr><th>Title</th><th>Amount</th></tr></thead>'
                '<tbody>\n<tr onclick="invalid"><td><a href="https://invalid.invalid/">Café &amp; Co</a></td><td>12.01</td></tr>'
                '<tr><td>Next</td><td>0.04</td></tr></tbody></table></body></html>')
        p.write_text(html, encoding="utf-8")
        records = self.check_sum(self.read(), "12.05")
        self.assertEqual("Café & Co", records[0]["values"]["Title"])
        self.assertEqual(2, records[0]["evidence"]["line"])
        self.assertEqual(3, records[1]["row"])
        p.write_text(html.replace("<td>Next", '<td colspan="3">Next'), encoding="utf-8")
        self.invalid()
        p.write_text(html.replace("<td>Next", "<td><script>0</script>Next"), encoding="utf-8")
        self.invalid()

    def test_flat_xml_record_namespaces_order_and_doctype_boundary(self):
        p = self.input / "payments.xmlrecords"
        xml = ('<rows xmlns:q="urn:unit"><row><q:id>009</q:id><Amount>1.003</Amount></row>\n'
               '<row><Amount>0.997</Amount><q:id>010</q:id></row></rows>')
        p.write_text(xml, encoding="utf-8")
        records = self.check_sum(self.read(), "2")
        self.assertEqual("010", records[1]["values"]["{urn:unit}id"])
        self.assertEqual(2, records[1]["evidence"]["field_lines"]["Amount"])
        p.write_text('<!DOCTYPE rows [<!ENTITY x "2">]>' + xml.replace("0.997", "&x;"), encoding="utf-8")
        self.invalid()

    def test_parquet_exact_decimal_null_and_physical_order(self):
        try:
            import duckdb
        except ImportError:
            self.skipTest("Parquet reader is unavailable in this runtime")
        p = self.input / "data.parquet"
        with duckdb.connect(":memory:", config={"threads": 1}) as db:
            db.execute("COPY (SELECT * FROM (VALUES ('01', 0.13, NULL), ('02', 0.07, 0)) t(Code,Amount,Extra)) "
                       "TO ? (FORMAT PARQUET)", [str(p)])
        records = self.check_sum(self.read(), "0.2")
        self.assertEqual("01", records[0]["values"]["Code"])
        self.assertEqual("0.13", records[0]["values"]["Amount"])
        self.assertEqual(["Extra"], records[0]["evidence"]["null_fields"])
        self.assertEqual([0, 1], [r["evidence"]["file_row_number"] for r in records])
        p.unlink()
        with duckdb.connect(":memory:", config={"threads": 1}) as db:
            db.execute("COPY (SELECT [1,2] AS nested) TO ? (FORMAT PARQUET)", [str(p)])
        self.invalid()

    def test_paginated_export_binds_snapshot_pages_and_full_counts(self):
        p = self.input / "orders.erpjson"
        data = ('{"version":1,"table":"orders","columns":["Amount","Code"],"pages":2,"records":2,"snapshot":"batch-1"}\n'
                '{"snapshot":"batch-1","page":1,"next":2,"rows":[{"Amount":1.230,"Code":"030"}]}\n'
                '{"snapshot":"batch-1","page":2,"next":null,"rows":[{"Code":"042","Amount":2.77}]}\n')
        p.write_text(data, encoding="utf-8")
        rows = self.check_sum(self.read(), "4")
        self.assertEqual(["1.230", "2.77"], [row["values"]["Amount"] for row in rows])
        self.assertEqual([(1, 1), (2, 1)], [(r["evidence"]["page"], r["evidence"]["page_record"]) for r in rows])
        for bad in (data.replace('"next":2', '"next":3'), data.replace('"records":2', '"records":1'),
                    data.replace('"page":2', '"page":1'), data.replace('batch-1', 'other', 1),
                    data.replace("2.77", '2.77,"Amount":1'), data.replace("2.77", "NaN"),
                    data.rsplit("\n", 2)[0], data + "{}\n"):
            p.write_text(bad, encoding="utf-8")
            self.invalid()
