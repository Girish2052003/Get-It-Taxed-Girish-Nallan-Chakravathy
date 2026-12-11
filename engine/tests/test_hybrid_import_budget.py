"""Imported-plan assistance shares the audit's durable provider budget."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed.service import Application
from getittaxed.shared_budget import SharedBudget
from getittaxed.workbooks import inspect_template
from engine.tests.test_service_release import model_settings, wait_for
from engine.tests.test_three_mode_application import fixture_provider


class HybridImportedPlanBudgetTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = Application(self.root / "app")
        self.addCleanup(self.app.shutdown)
        source = self.root / "inputs"
        source.mkdir()
        (source / "records.json").write_text(json.dumps([
            {"Amount": "4.50", "Status": "approved"},
            {"Amount": "2.25", "Status": "pending"}]))
        template = self.root / "template.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Summary"
        # A missing destination relationship requires independent inventory
        # assistance, even though the imported plan proposes concrete outputs.
        sheet["A1"] = "Assess the complete Amount total."
        sheet["A2"] = "Write count of rows in B6"
        book.save(template)
        snapshot = inspect_template(template)
        tasks, cells = [], []
        for target, metric, reference in (("B5", "sum", "A1"), ("B6", "count", "A2")):
            identity = "Summary!" + target
            operation = {"type": "aggregate", "table_id": "@synthetic-transactions",
                         "expected_columns": ["Amount", "Status"], "aggregate": metric}
            if metric == "sum":
                operation["field"] = "Amount"
            tasks.append({"id": identity, "sheet": "Summary", "target": target,
                          "kind": "aggregate", "depends_on": [], "operation": operation,
                          "requirement_refs": [{"sheet": "Summary", "cell": reference,
                                                "text": sheet[reference].value}]})
            cells.append({"sheet": "Summary", "cell": target, "kind": "output",
                          "task_id": identity, "reason": "Imported proposal requiring independent inventory."})
            cells.append({"sheet": "Summary", "cell": reference, "kind": "static",
                          "reason": "Preserve the current instruction."})
        plan = {"version": 1, "template_sha256": snapshot["sha256"], "scope": {},
                "cells": cells, "tasks": tasks, "issues": []}
        plan_path = self.root / "plan.json"
        plan_path.write_text(json.dumps(plan))
        self.paths = {"template_path": str(template), "source_path": str(source),
                      "output_dir": str(self.root / "reports"), "plan_path": str(plan_path),
                      "execution_mode": "hybrid"}

    def test_inventory_requests_are_charged_and_survive_resume(self):
        with fixture_provider() as (port, observed):
            settings = model_settings(port)
            self.app.store.save(settings)
            run_id = self.app.start(self.paths)["run_id"]
            record = wait_for(self.app, run_id)
            self.assertEqual("verified", record["status"], record.get("issues"))
            self.assertTrue(observed["requests"], "The fixture must exercise AI-assisted inventory.")
            budget = SharedBudget(self.app._run_path(run_id) / "model-budget.sqlite",
                                  settings["max_tool_calls"], settings["max_tokens_per_run"])
            spent = budget.snapshot()
            self.assertEqual(len(observed["requests"]), spent["calls"])
            self.assertGreater(spent["reserved_tokens"], 0)
            self.app.resume(run_id)
            self.assertEqual("verified", wait_for(self.app, run_id)["status"])
            self.assertEqual(spent, budget.snapshot())
            self.assertEqual(spent["calls"], len(observed["requests"]))

    def test_previously_spent_budget_cannot_be_replaced_by_a_fresh_gateway(self):
        with fixture_provider() as (port, observed):
            settings = model_settings(port, max_tool_calls=10)
            self.app.store.save(settings)
            # Hold dispatch only while installing the prior durable usage. All
            # input capture, planning, provider transport and report checks run.
            with patch.object(self.app, "_launch"):
                run_id = self.app.start(self.paths)["run_id"]
            budget = SharedBudget(self.app._run_path(run_id) / "model-budget.sqlite",
                                  settings["max_tool_calls"], settings["max_tokens_per_run"])
            for _ in range(settings["max_tool_calls"]):
                budget.reserve("retained earlier request", 0)
            spent = budget.snapshot()
            self.app._launch(run_id)
            record = wait_for(self.app, run_id)
            self.assertEqual([], observed["requests"])
            self.assertEqual(spent, budget.snapshot())
            self.assertNotEqual("verified", record["status"])


if __name__ == "__main__":
    unittest.main()
