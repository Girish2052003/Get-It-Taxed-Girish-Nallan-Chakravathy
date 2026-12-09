import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution
from getittaxed.ledger import Ledger
from getittaxed.scheduler import run_tasks
from getittaxed.service import final_accountability
from getittaxed.sources import index_sources


def fail_repair_before_query(task, context):
    if context["attempt_number"] == 1:
        return execution.execute_task(task, context)
    return {"status": "unresolved", "category": "repair_failed", "reason": "Model unavailable", "evidence": {}}


class FailureEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        sources = self.root / "source"
        sources.mkdir()
        (sources / "memos.txt").write_text("Synthetic notes without a structured table.")
        (sources / "unreadable.xyz").write_bytes(b"Unsupported format.")
        self.absent_ids = {0, 4, 9, 20, 40, 62, 85}
        # A native declaration preserves the original physical row/column
        # missing-value assertions without inferring away an ordinary header.
        book = Workbook()
        book.active.append(["Branch", "ID", "Net", "Tax", "Optional", "Memo"])
        for i in range(89):
            book.active.append(["A" if i < 86 else "B", f"item-{i}", "" if i in self.absent_ids else "17",
                                "" if i in (0, 4) else "3", "", ""])
        book.active.add_table(Table(displayName="DeclaredSales", ref="A1:F90"))
        book.save(sources / "sales.xlsx")
        book.close()
        self.inventory = index_sources(str(sources), str(self.root / "cache"))
        self.table = next(t for t in self.inventory["tables"] if t["path"] == "sales.xlsx")
        self.ctx = {"scope": {"branch": "A"}, "inventory": self.inventory, "run_dir": str(self.root),
                    "settings": {"repair_limit": 3, "max_workers": 1}}
        self.task = {"id": "total", "kind": "aggregate", "sheet": "Summary", "target": "B1", "depends_on": [],
                     "operation": {"type": "aggregate", "aggregate": "sum", "field": "Net", "table_id": self.table["id"],
                                   "scope_fields": {"branch": "Branch"}},
                     "requirement_refs": [{"sheet": "Summary", "cell": "A1", "text": "Total net for the current branch"}]}
        self.plan = {"version": 1, "template_sha256": "a" * 64, "tasks": [self.task], "scope": {}, "cells": [], "issues": []}

    def run_audit(self, ledger, fn=execution.execute_task):
        return run_tasks(ledger, "audit", self.plan, self.ctx, execute_task=fn, verify_task=execution.verify_task)

    def test_seven_of_eighty_six_missing_record_locations_survive_all_repairs_and_resume(self):
        db = self.root / "ledger.sqlite"
        ledger = Ledger(db)
        out = self.run_audit(ledger)
        self.assertEqual((out["status"], out["results"], out["attempts"]), ("partial", {}, {"total": 4}))
        issue, = out["issues"]
        e = issue["evidence"]
        self.assertEqual(issue["evidence_attempt"], 4)
        self.assertEqual(issue["category"], "missing")
        self.assertIn("7 of 86 matching records", issue["reason"])
        self.assertTrue(e["selection_complete"])
        self.assertEqual((e["source_count"], e["matching_records"], e["missing_records"]), (89, 86, 7))
        self.assertEqual(e["missing_values_by_field"], {"Net": 7})
        self.assertEqual([(v["row"], v["column"]) for v in e["missing_locations"]],
                         [(i + 2, 3) for i in sorted(self.absent_ids)])
        self.assertFalse(e["missing_locations_truncated"])
        self.assertEqual(e["excluded_counts"], {"branch": 3})
        self.assertEqual(e["excluded_rows"]["branch"], [88, 89, 90])
        self.assertEqual((e["table_id"], e["path"], e["sha256"]), (self.table["id"], "sales.xlsx", self.table["sha256"]))
        self.assertEqual(e["scope"], {"branch": "A"})
        self.assertEqual((e["inventory"]["inventoried_files"], e["inventory"]["readable_files"],
                          e["inventory"]["unsupported_files"], e["other_catalog_tables_not_examined"]), (3, 2, 1, 1))
        events = [r for r in ledger.events("audit") if r["kind"] == "attempt.failed"]
        self.assertEqual([(r["data"]["attempt"], r["data"]["evidence"]["missing_records"]) for r in events],
                         [(1, 7), (2, 7), (3, 7), (4, 7)])
        self.assertEqual(self.run_audit(Ledger(db)), out)
        classifications = [{"sheet": "Summary", "cell": "B1", "kind": "output", "task_id": "total", "reason": "Total net"}]
        template = {"path": "unused-no-verified-formula", "sha256": self.plan["template_sha256"], "sheets": [{"name": "Summary", "cells": []}]}
        cells, writes, _, _ = final_accountability({**self.plan, "cells": classifications}, template, out)
        self.assertEqual(writes, [{"sheet": "Summary", "cell": "B1", "kind": "value", "value": None}])
        self.assertEqual(cells[0]["status"], "unresolved")
        self.assertEqual(cells[0]["evidence_ref"], "tasks.issues[0].evidence")
        self.assertEqual(cells[0]["evidence_attempt"], 4)

    def test_unsupported_selection_and_unreadable_inputs_have_unknown_counts(self):
        text = next(t for t in self.inventory["tables"] if t["path"] == "memos.txt")
        self.task["operation"]["table_id"] = text["id"]
        result = execution.execute_task(self.task, self.ctx)
        self.assertEqual(result["category"], "unsupported")
        self.assertFalse(result["evidence"]["selection_complete"])
        self.assertIsNone(result["evidence"]["matching_records"])
        self.assertIsNone(result["evidence"]["missing_records"])
        self.assertEqual(result["evidence"]["path"], "memos.txt")
        self.task["operation"]["table_id"] = self.table["id"]
        self.task["operation"]["filters"] = [{"field": "Net", "op": "eq", "value": "17"}]
        result = execution.execute_task(self.task, self.ctx)
        self.assertEqual(result["category"], "missing")
        self.assertEqual(result["evidence"]["selection_error_location"], {"row": 2, "field": "Net", "predicate": "filter_0"})
        self.assertFalse(result["evidence"]["selection_complete"])
        self.assertIsNone(result["evidence"]["matching_records"])

    def test_last_observed_query_evidence_retains_correct_attempt(self):
        db = self.root / "history.sqlite"
        out = self.run_audit(Ledger(db), fail_repair_before_query)
        issue = out["issues"][0]
        self.assertEqual((issue["category"], issue["evidence_attempt"], issue["evidence"]["missing_records"]),
                         ("repair_failed", 1, 7))
        self.assertEqual(self.run_audit(Ledger(db), fail_repair_before_query), out)
        failed = [r for r in Ledger(db).events("audit") if r["kind"] == "attempt.failed"]
        self.assertEqual(["evidence" in r["data"] for r in failed], [True, False, False, False])

    def test_projection_values_count_each_missing_record_once_and_bound_location_examples(self):
        self.task["kind"] = "table"
        self.task["operation"] = {"type": "table", "table_id": self.table["id"], "scope_fields": {"branch": "Branch"},
                                  "columns": [{"heading": "Payable", "expression": "[Net]+[Tax]"},
                                              {"heading": "Only for B", "expression": 'IF([Branch]="B",[Optional],[Net])'}]}
        e = execution.execute_task(self.task, self.ctx)["evidence"]
        self.assertEqual((e["missing_records"], e["missing_values_by_field"]), (7, {"Net": 7, "Tax": 2}))
        self.assertEqual(len(e["missing_locations"]), 9)
        self.task["operation"]["columns"].append({"heading": "Value", "field": "Optional"})
        self.task["operation"]["columns"].append({"heading": "Additional", "expression": "[Memo]"})
        e = execution.execute_task(self.task, self.ctx)["evidence"]
        self.assertEqual(e["missing_records"], 86)
        self.assertTrue(e["missing_locations_truncated"])
        self.assertEqual(len(e["missing_locations"]), 100)
        self.task["operation"]["columns"].append({"heading": "Unmapped", "expression": "[NotInSchema]"})
        e = execution.execute_task(self.task, self.ctx)["evidence"]
        self.assertIsNone(e["missing_records"])
        self.assertEqual(e["missing_mapped_records"], 86)
        self.assertEqual(e["unmapped_value_fields"], ["NotInSchema"])


if __name__ == "__main__":
    unittest.main()
