"""Hybrid review can add work without erasing independently compiled outputs."""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed import execution, sources, workbooks
from getittaxed.contracts import PlanError
from getittaxed.modes.hybrid import HybridPlanner
from getittaxed.planning import ScopeDeclarationsAmbiguous, TemplatePlanner
from getittaxed.providers import ProviderUnavailable
from getittaxed.requirements import make_manifest
from getittaxed.service import final_accountability


class HybridPreservation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        source = self.root / "source"
        source.mkdir()
        (source / "rows.json").write_text('[{"Amount":"2.00"},{"Amount":"3.00"}]')
        self.inventory = sources.index_sources(source, self.root / "evidence")
        self.book = Workbook()
        self.book.active.title = "Totals"
        self.book.active["A1"] = "Sum of Amount"
        self.book.active["B1"].number_format = "0.00"
        self.other = self.book.create_sheet("Other")
        self.other["A1"] = "Assess the complete Amount total."
        self.path = self.root / "template.xlsx"
        settings = {"execution_mode": "hybrid", "execution_mode_contract": 1,
                    "profiles": [{"id": "test"}], "roles": {"planner": "test", "verifier": "test"}}
        self.planner = HybridPlanner(self.root / "run", gateway=SimpleNamespace(settings=settings))

    def snapshot(self):
        self.book.save(self.path)
        self.template = workbooks.inspect_template(self.path)

    def check_saved_total(self, plan):
        task, = plan["tasks"]
        self.assertEqual(task["id"], "Totals!B1")
        self.assertTrue(any(i.get("sheet") == "Other" for i in plan["issues"]))
        self.assertEqual(plan["requirement_manifest"], json.loads(
            (self.root / "run" / "requirement-manifest.json").read_bytes()))
        context = {"inventory": self.inventory, "scope": plan["scope"], "template_path": str(self.path),
                   "upstream": {}, "cell_input_policy": execution.build_cell_input_policy(plan, self.template)}
        result = execution.execute_task(task, context)
        self.assertTrue(execution.verify_task(task, result, context)["passed"])
        _, writes, _, summary = final_accountability(plan, self.template, {
            "results": {task["id"]: result}, "issues": []})
        self.assertEqual(summary["verified_cells"], 1)
        output = self.root / "filled.xlsx"
        workbooks.write_report(self.path, output, writes)
        actual = load_workbook(output, data_only=True)
        try:
            self.assertEqual(actual["Totals"]["B1"].value, 5)
            self.assertEqual(actual["Other"]["A1"].value, self.other["A1"].value)
        finally:
            actual.close()

    def test_silent_agent_cannot_drop_local_sum_or_clear_an_uncited_instruction(self):
        self.snapshot()
        review = make_manifest(self.template, [])
        self.assertFalse(review["requirements"])
        with patch.object(TemplatePlanner, "inventory_requirements", return_value=(review, {}, [])):
            self.check_saved_total(self.planner.build(self.template, self.inventory))

    def test_incomplete_supplement_contributes_no_tasks_or_publication_authority(self):
        self.snapshot()
        issue = {"category": "inventory_page_unresolved", "reason": "Incomplete supplemental inventory."}
        review = make_manifest(self.template, [{"sheet": "Other", "target": "C7", "metric": "sum",
            "description": "Unconfirmed destination", "refs": [
                {"sheet": "Other", "cell": "A1", "text": self.other["A1"].value}]}], issues=[issue])
        with patch.object(TemplatePlanner, "inventory_requirements", return_value=(review, {}, [issue])):
            plan = self.planner.build(self.template, self.inventory)
        self.assertEqual(self.planner.decisions[0]["status"], "deferred")
        self.check_saved_total(plan)

    def test_complete_review_adds_discovery_without_displacing_local_task(self):
        self.snapshot()
        review = make_manifest(self.template, [{"sheet": "Other", "target": "C7", "metric": "sum",
            "description": "Sum of Amount", "refs": [
                {"sheet": "Other", "cell": "A1", "text": self.other["A1"].value}]}])
        with patch.object(TemplatePlanner, "inventory_requirements", return_value=(review, {}, [])), \
                patch.object(TemplatePlanner, "_checked_request", side_effect=PlanError("Unresolved")):
            plan = self.planner.build(self.template, self.inventory)
        tasks = {task["id"]: task["kind"] for task in plan["tasks"]}
        self.assertEqual(tasks["Totals!B1"], "aggregate")
        self.assertIn("Other!C7", tasks)
        self.assertEqual(len(plan["requirement_manifest"]["requirements"]), 2)

    def test_contradictory_company_declarations_still_stop_execution(self):
        self.book.active["A3"] = "Company: Amber"
        self.snapshot()
        response = make_manifest(self.template, []), {"company": "Blue"}, []
        with patch.object(TemplatePlanner, "inventory_requirements", return_value=response):
            with self.assertRaises(ScopeDeclarationsAmbiguous):
                self.planner.build(self.template, self.inventory)

    def test_unavailable_service_is_not_retried_for_every_destination(self):
        self.other["A1"] = "Write sum of Missing in B5"
        self.other["A2"] = "Write sum of Unknown in B6"
        self.snapshot()
        with patch.object(TemplatePlanner, "_checked_request", side_effect=ProviderUnavailable("Offline")) as ask:
            plan = self.planner.build(self.template, self.inventory)
        self.assertEqual(ask.call_count, 1)
        self.assertCountEqual([t["kind"] for t in plan["tasks"]], ["aggregate", "unresolved", "unresolved"])
        self.assertEqual(sum(len(d["requirement_ids"]) for d in self.planner.decisions), 2)

    def test_semantic_failure_still_checks_other_targets_using_one_document_index(self):
        self.other["A1"] = "Write sum of Missing in B5"
        self.other["A2"] = "Write sum of Unknown in B6"
        self.snapshot()
        prepared = TemplatePlanner._prepare
        with patch.object(TemplatePlanner, "_checked_request", side_effect=PlanError("Unresolved")) as ask, \
                patch.object(TemplatePlanner, "_prepare", autospec=True, side_effect=prepared) as prepare:
            self.planner.build(self.template, self.inventory)
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(prepare.call_count, 1)
