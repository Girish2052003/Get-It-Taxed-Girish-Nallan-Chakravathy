"""Large XML, nested field identity, exact saved reports, and bounded cache batches."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from getittaxed import execution, sources, source_snapshots, source_store
from getittaxed.catalog_proof import verify_catalog
from engine.tests.verified_output_case import VerifiedOutputCase


class XMLRecordEvidence(VerifiedOutputCase):
    def test_nested_attributes_namespaces_and_exact_saved_report(self):
        path = self.source / "ledger.xml"
        path.write_text('<rows xmlns:q="https://example.invalid/a~b">'
                        '<entry code="001"><order><q:amount kind="actual">1.003</q:amount></order><Status>open</Status></entry>\n'
                        '<entry code="002"><Status>open</Status><order><q:amount kind="actual">0.997</q:amount></order></entry>'
                        '</rows>', encoding="utf-8")
        inv = sources.index_sources(self.source, self.root / "cache")
        self.assertEqual([], inv["errors"])
        verify_catalog(inv)
        table, = inv["tables"]
        key = "xml-path:/order/{https:~1~1example.invalid~1a~0b}amount"
        self.assertEqual({key: "/order/{https:~1~1example.invalid~1a~0b}amount",
                          key + "/@kind": "/order/{https:~1~1example.invalid~1a~0b}amount/@kind",
                          "xml-path:/@code": "/@code", "Status": "/Status"}, table["metadata"]["xml_paths"])
        records = list(sources.iter_records(inv, table["id"]))
        self.assertEqual(["001", "002"], [r["values"]["xml-path:/@code"] for r in records])
        self.assertEqual(["1.003", "0.997"], [r["values"][key] for r in records])
        self.assertEqual(2, records[1]["evidence"]["field_lines"][key])
        self.assertEqual("actual", records[0]["values"][key + "/@kind"])
        self.book.active["A1"] = f"Sum of [{key}] in C5"
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual(2, saved.active["C5"].value)
        finally:
            saved.close()

    def test_attribute_only_records_and_schema_order(self):
        (self.source / "rows.xmlrecords").write_text(
            '<rows><entry Code="001" Amount="4"/><entry Amount="6" Code="002"/></rows>')
        inv = sources.index_sources(self.source, self.root / "cache")
        verify_catalog(inv)
        self.assertEqual([], inv["errors"])
        rows = list(sources.iter_records(inv, inv["tables"][0]["id"]))
        self.assertEqual(["001", "002"], [r["values"]["xml-path:/@Code"] for r in rows])
        self.book.active["A1"] = "Sum of [xml-path:/@Amount] in C5"
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual(10, saved.active["C5"].value)
        finally:
            saved.close()

    def test_late_schema_mixed_text_repeated_children_and_doctype_rollback(self):
        path = self.source / "rows.xmlrecords"
        valid = '<r id="1"><n><Amount>2</Amount></n></r>'
        for suffix in (
            '<r id="2"><n><Other>3</Other></n></r></rows>',
            '<r id="2"><n><Amount>3</Amount><Amount>4</Amount></n></r></rows>',
            '<r id="2"><n>mixed<Amount>3</Amount></n></r></rows>',
            'outside<r id="2"><n><Amount>3</Amount></n></r></rows>',
            '<r id="2"><n><Amount>3</Amount></n></r>outside</rows>',
            '<r id="2"><n><Amount>3</Amount></n></r></rows><another/>',
            '<r id="2"><n><Amount>3</Amount></n></r>',
        ):
            with self.subTest(suffix=suffix):
                path.write_text("<rows>" + valid * 2200 + suffix)
                inv = sources.index_sources(self.source, self.root / "cache")
                self.assertEqual([], inv["tables"])
                self.assertTrue(inv["errors"])
        path.write_text('<!DOCTYPE rows [<!ENTITY x SYSTEM "file:///nonexistent">]><rows><r><Amount>&x;</Amount></r></rows>')
        inv = sources.index_sources(self.source, self.root / "cache")
        self.assertEqual([], inv["tables"])
        self.assertTrue(inv["errors"])

    def test_prior_refused_nested_xml_requires_new_capture(self):
        path = self.source / "old.xmlrecords"
        path.write_text('<rows><r><n><Amount>2</Amount></n></r></rows>')
        def old_reader(path):
            raise source_snapshots.UnsupportedSnapshot("Old reader admits only flat XML")
            yield
        with patch.object(sources, "INDEX_VERSION", "v22"), patch.object(source_snapshots, "_xml", old_reader):
            old = sources.index_sources(self.source, self.root / "cache")
        self.assertEqual("unsupported", old["files"][0]["status"])
        sources.verify_inventory_integrity(old)
        with self.assertRaisesRegex(sources.SourceCompatibilityError, "xml_record_dispatch"):
            sources.verify_inventory_integrity(old, require_current_reader=True)
        current = sources.index_sources(self.source, self.root / "cache")
        self.assertEqual([], current["errors"])
        self.assertEqual("2", next(sources.iter_records(current, current["tables"][0]["id"]))["values"]["xml-path:/n/Amount"])


class XMLStreamingAndBatchBudgets(unittest.TestCase):
    def test_large_document_exceeds_old_total_cap_without_losing_records(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "large.xmlrecords"
            count = 2200
            payload = "x" * 16000
            with path.open("w", encoding="utf-8") as file:
                file.write("<rows>\n")
                for i in range(count):
                    file.write(f"<entry><ID>{i:06}</ID><Amount>0.25</Amount><Memo>{payload}</Memo></entry>\n")
                file.write("</rows>")
            self.assertGreater(path.stat().st_size, source_snapshots.DOCUMENT_BYTES)
            with patch.object(source_snapshots, "_document", side_effect=AssertionError("Whole-document materialization is forbidden")):
                for name, cols, meta, records in source_snapshots.read(path, ".xmlrecords"):
                    self.assertEqual(("entry", ["ID", "Amount", "Memo"]), (name, cols))
                    observed = 0
                    for observed, (number, row, evidence) in enumerate(records, 1):
                        self.assertEqual(number, observed)
                        self.assertEqual(f"{number-1:06}", row["ID"])
                        self.assertEqual("0.25", row["Amount"])
                        self.assertEqual(number+1, evidence["line"])
                        self.assertEqual(payload, row["Memo"])
                    self.assertEqual(count, observed)

    def test_batches_bound_payload_and_count_and_keep_ambiguous_rows(self):
        def rows():
            for i, size in enumerate((20, 20, 400, 20, 20, 20), 1):
                yield i, {"Memo": "字" * size}, {"row_role": "ambiguous_header" if i == 2 else "preamble" if i == 4 else "detail"}
        with patch.object(source_store, "ROW_BATCH_BYTES", 1024), patch.object(source_store, "ROW_BATCH_ROWS", 2):
            batches = list(source_store._encoded_batches(rows(), "member", 0))
        self.assertEqual(6, sum(n for _, _, n in batches))
        self.assertEqual([1, 2, 3, 5, 6], [row[2] for body, _, _ in batches for row in body])
        self.assertEqual([2, 4], [row[2] for _, structural, _ in batches for row in structural])
        self.assertTrue(any(n == 1 and body and body[0][2] == 3 for body, _, n in batches))
        for body, structural, n in batches:
            self.assertLessEqual(n, 2)
            physical = {r[2]: r for r in body + structural}
            budget = sum(4*(len(r[3])+len(r[4]))+256 for r in physical.values())
            self.assertTrue(n == 1 or budget <= 1024)
