"""Failure receipts distinguish actual relation inputs from unexamined tables."""

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution, sources
from getittaxed.audit_review import _ledger_page


class RelationFailureLineage(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        for name, value in (("a", None), ("b", "2.50")):
            (self.source / f"{name}.json").write_text(
                json.dumps([{"ID": "Repeated", "Sales": value}]), encoding="utf-8"
            )

    def receipt(self, *, incomplete=False):
        inventory = sources.index_sources(str(self.source), str(self.root / "cache"))
        tables = {t["path"]: t for t in inventory["tables"]}
        members = [{"type": "source", "table_id": tables[f"{name}.json"]["id"]} for name in "ab"]
        relation = members[0] if incomplete else {"type": "union", "inputs": members}
        task = {"id": "total", "kind": "aggregate", "sheet": "Totals", "target": "B2", "depends_on": [],
                "requirement_refs": [{"sheet": "Totals", "cell": "B1", "text": "Sum Sales"}],
                "operation": {"type": "aggregate", "aggregate": "sum", "field": "Sales", "relation": relation}}
        result = execution.execute_task(task, {"scope": {}, "inventory": inventory})
        self.assertEqual("unresolved", result["status"])
        self.assertEqual("ambiguous" if incomplete else "missing", result["category"])
        self.assertIsNone(result["value"])
        self.assertEqual([], result["writes"])
        return result["evidence"]

    def test_consumed_sources_never_appear_as_unexamined(self):
        evidence = self.receipt()
        self.assertEqual((2, 1), (evidence["matching_records"], evidence["missing_records"]))
        self.assertCountEqual(["a.json", "b.json"], [t["path"] for t in evidence["inputs"]])
        self.assertEqual(0, evidence["other_catalog_tables_not_examined"])
        self.assertEqual([], evidence["other_catalog_table_examples"])
        self.assertNotIn("cell", evidence["missing_locations"][0])

    def test_native_source_relation_locates_a_missing_aliased_amount(self):
        separate = self.root / "native"
        separate.mkdir()
        book = Workbook()
        book.active.title = "Transactions"
        for key, value in {"C5": "Parcel", "D5": "Physical", "C6": "X", "D6": 3, "C7": "Y"}.items():
            book.active[key] = value
        book.active.add_table(Table(displayName="Events", ref="C5:D7"))
        book.save(separate / "private-input-name.xlsx")
        book.close()
        inventory = sources.index_sources(str(separate), str(self.root / "cache"))
        table, = inventory["tables"]
        operation = {"type": "aggregate", "aggregate": "sum", "field": "Sales",
                     "relation": {"type": "source", "table_id": table["id"], "fields": {"Sales": "Physical"}}}
        task = {"id": "total", "kind": "aggregate", "sheet": "Totals", "target": "B2", "depends_on": [],
                "requirement_refs": [{"sheet": "Totals", "cell": "B1", "text": "Sum Sales"}],
                "operation": operation}
        result = execution.execute_task(task, {"scope": {}, "inventory": inventory})
        self.assertEqual("missing", result["category"])
        location, = result["evidence"]["missing_locations"]
        self.assertEqual({"field": "Sales", "row": [[table["id"], 7]], "source_row": 7,
                          "column": 4, "cell": "D7", "sheet": "Transactions"}, location)
        self.assertIn("D7", result["reason"])
        self.assertNotIn("private-input-name", result["reason"])

    def test_examples_bound_does_not_limit_total_or_include_read_sources(self):
        for index in range(13):
            (self.source / f"note{index:02}.json").write_text('[{"Description":"Other"}]', encoding="utf-8")
        evidence = self.receipt()
        self.assertEqual(15, evidence["inventory"]["catalog_tables"])
        self.assertEqual(13, evidence["other_catalog_tables_not_examined"])
        examples = evidence["other_catalog_table_examples"]
        self.assertEqual(10, len(examples))
        self.assertTrue(all(entry["path"].startswith("note") for entry in examples))

    def test_rejected_plan_does_not_claim_to_have_read_its_proposed_sources(self):
        evidence = self.receipt(incomplete=True)
        self.assertFalse(evidence["selection_complete"])
        self.assertIsNone(evidence["matching_records"])
        self.assertEqual(2, evidence["other_catalog_tables_not_examined"])
        self.assertCountEqual(["a.json", "b.json"], [item["path"] for item in evidence["other_catalog_table_examples"]])

    @staticmethod
    def review_sources(evidence):
        ledger = {"tasks": {"issues": [{"task_id": "sum", "evidence": evidence}]},
                  "cells": [{"task_id": "sum", "evidence_ref": "tasks.issues[0].evidence", "status": "unresolved"}]}
        return _ledger_page(ledger, 0)["items"][0]["sources"]

    def test_direct_failure_retains_the_total_but_only_ten_examples(self):
        folder = self.root / "direct"
        nested = folder / "private"
        nested.mkdir(parents=True)
        rows = [{"ID": str(i), "Amount": None if i == 11 else "4.00"} for i in range(13)]
        (nested / "direct.json").write_text(json.dumps(rows), encoding="utf-8")
        inventory = sources.index_sources(str(folder), str(self.root / "cache"))
        table, = inventory["tables"]
        operation = {"type": "aggregate", "aggregate": "sum", "field": "Amount", "table_id": table["id"]}
        task = {"id": "sum", "kind": "aggregate", "sheet": "Totals", "target": "B2", "depends_on": [],
                "requirement_refs": [{"sheet": "Totals", "cell": "B1", "text": "Sum Amount"}],
                "operation": operation}
        result = execution.execute_task(task, {"scope": {}, "inventory": inventory})
        self.assertEqual("missing", result["category"])
        evidence = result["evidence"]
        self.assertNotIn("selected_rows", evidence)
        self.assertEqual(list(range(1, 11)), evidence["selected_row_examples"])
        self.assertEqual([{"name": "direct.json", "sheet": table["sheet"], "count": 13,
                           "first_rows": list(range(1, 11))}], self.review_sources(evidence))

    def test_sample_does_not_invent_complete_selection_or_a_row_identity(self):
        evidence = {"selection_complete": True, "table_id": "id", "matching_records": 1, "source_count": 5,
                    "path": "confidential/data.csv", "selected_row_examples": [2]}
        self.assertEqual([{"name": "data.csv", "sheet": None, "count": 1, "first_rows": [2]}],
                         self.review_sources(evidence))
        for value in (True, False, None, "1", 1.0, -1, 2):
            with self.subTest(count=value):
                self.assertEqual([], self.review_sources({**evidence, "matching_records": value}))
        for rows in (None, [], [2, 3], [True], [False], [0], [-4], [2.0], ["2"], [[2]], "2", {"row": 2}):
            with self.subTest(rows=rows):
                self.assertEqual([], self.review_sources({**evidence, "selected_row_examples": rows}))
        for flag in (1, "true", False, None):
            self.assertEqual([], self.review_sources({**evidence, "selection_complete": flag}))
        for total in (False, True, 0, -1, 3.0, "4", None):
            self.assertEqual([], self.review_sources({**evidence, "source_count": total}))
        empty = {**evidence, "matching_records": 0, "selected_row_examples": []}
        self.assertEqual([{"name": "data.csv", "sheet": None, "count": 0, "first_rows": []}],
                         self.review_sources(empty))
