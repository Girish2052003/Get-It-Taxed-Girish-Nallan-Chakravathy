"""Worker memory lifetime changes must preserve independent financial inputs."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from getittaxed.requirements import make_manifest
from getittaxed.scheduler import _attempt, _readmit
from getittaxed.updates import sha256_file
from getittaxed.workbooks import inspect_template


class WorkerInputIsolation(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def fixture(self, target="B2"):
        path = self.root / "template.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Audit"
        sheet["A1"] = "Count every source record."
        sheet[target] = 777
        sheet["B3"] = 777
        sheet.merge_cells("D2:E2")
        book.save(path)
        book.close()
        template = inspect_template(path)
        refs = [{"sheet": "Audit", "cell": "A1", "text": "Count every source record."}]
        task = {"id": "count", "sheet": "Audit", "target": target, "kind": "aggregate",
                "depends_on": [], "requirement_refs": refs,
                "operation": {"type": "aggregate", "aggregate": "count", "table_id": "rows"}}
        plan = {"version": 1, "template_sha256": template["sha256"], "scope": {}, "issues": [],
                "tasks": [task], "cells": [{"sheet": "Audit", "cell": target, "kind": "output",
                    "task_id": "count", "reason": "Current count"}],
                "requirement_manifest": make_manifest(template, [{"sheet": "Audit", "target": target,
                    "metric": "count", "description": "Count every source record.", "refs": refs}])}
        plan["tasks"].append({**copy.deepcopy(task), "id": "prior", "target": "B3"})
        plan["cells"].append({"sheet": "Audit", "cell": "B3", "kind": "output",
                              "task_id": "prior", "reason": "Previously checked count"})
        policy = self.root / "publication.json"
        policy.write_text(json.dumps({"plan": plan, "template": template}), encoding="utf-8")
        upstream = {"status": "computed", "value": "3",
                    "evidence": {"selected_rows": [["rows", 1], ["rows", 2], ["rows", 3]]},
                    "writes": [{"sheet": "Audit", "cell": "B3", "kind": "value", "value": "3",
                                "value_type": "decimal"}]}
        context = {"publication_policy": {"path": str(policy), "sha256": sha256_file(policy)},
                   "upstream": {"prior": upstream}, "available_upstream": {"prior": upstream},
                   "max_tool_calls": 2, "attempt_number": 1, "settings": {"roles": {}}}
        # The extra upstream object deliberately aliases in the caller, as it
        # does in dispatch. JSON reconstruction must isolate both occurrences.
        result = {"status": "computed", "value": "3", "evidence": {"selected_rows": [1, 2, 3]},
                  "writes": [{"sheet": "Audit", "cell": target, "kind": "value", "value": "3",
                              "value_type": "decimal"}]}
        return task, context, result

    def test_attempt_keeps_each_callback_private_and_retains_returned_aliases(self):
        task, context, proposed = self.fixture()
        original_task, original_context = copy.deepcopy(task), copy.deepcopy(context)

        def execute(local_task, local_context):
            self.assertEqual(local_task, task)
            self.assertEqual(local_context, context)
            local_context["upstream"]["prior"]["evidence"]["selected_rows"].append(["rows", 99])
            self.assertEqual(len(local_context["available_upstream"]["prior"]["evidence"]["selected_rows"]), 3)
            local_task["operation"]["aggregate"] = "sum"
            result = copy.deepcopy(proposed)
            result["tool_calls"] = 1
            result["evidence"]["adapter_snapshot"] = local_context["upstream"]
            local_context["publication_policy"]["sha256"] = "0" * 64
            return result

        def verify(local_task, local_result, local_context):
            self.assertEqual(local_task, task)
            self.assertEqual(local_context, {**context, "max_tool_calls": 1})
            local_result["value"] = "900"
            local_result["evidence"]["selected_rows"].clear()
            local_result["evidence"]["adapter_snapshot"].clear()
            local_task["target"] = "E2"
            local_context["upstream"]["prior"]["evidence"]["selected_rows"].append(["rows", 101])
            local_context["publication_policy"]["sha256"] = "0" * 64
            # Releasing the scheduler's local must not discard a callback's
            # intentional returned alias to its own independently decoded data.
            return {"passed": True, "tool_calls": 1, "checks": [{"name": "fixture", "passed": True}],
                    "evidence": {"private_snapshot": local_context["upstream"]}}

        payload = _attempt(task, context, execute, verify)
        self.assertIn("result", payload, payload)
        self.assertEqual(payload["result"]["value"], "3")
        self.assertEqual(payload["result"]["evidence"]["selected_rows"], [1, 2, 3])
        self.assertEqual(payload["result"]["evidence"]["adapter_snapshot"]["prior"]["evidence"]["selected_rows"][-1], ["rows", 99])
        self.assertEqual(payload["verification"]["evidence"]["private_snapshot"]["prior"]["evidence"]["selected_rows"][-1], ["rows", 101])
        self.assertIn({"name": "committed_output_publication", "passed": True}, payload["verification"]["checks"])
        self.assertEqual((task, context), (original_task, original_context))

    def test_verifier_cannot_remove_the_actual_publication_geometry_check(self):
        for retained in (False, True):
            with self.subTest(retained=retained):
                task, context, result = self.fixture("E2")
                context["max_tool_calls"] = 0
                before = copy.deepcopy((task, context, result))

                def verify(local_task, local_result, local_context):
                    local_context.pop("publication_policy")
                    local_task["target"] = "B2"
                    local_result["writes"][0]["cell"] = "B2"
                    return {"passed": True, "checks": [{"name": "fixture", "passed": True}]}

                payload = (_readmit(task, result, context, verify) if retained else
                           _attempt(task, context, lambda *_: copy.deepcopy(result), verify))
                self.assertEqual(payload["category"], "output_geometry", payload)
                self.assertTrue(any(issue["category"] == "output_geometry"
                                    for issue in payload["evidence"]["publication_checks"]))
                if retained:
                    self.assertTrue(payload["readmission_rejected"])
                self.assertEqual((task, context, result), before)

    def test_readmission_preserves_receipt_ownership_and_original_repair_provenance(self):
        task, context, retained = self.fixture()
        context.update(max_tool_calls=0, attempt_number=4,
                       settings={"roles": {"repair": "current-repair", "verifier": "current-verifier"}})
        retained["repair_receipt"] = {"mode": "model_reviewed", "attempt": 4,
                                     "repair_profile": "approved-repair", "verifier_profile": "approved-verifier"}
        before = copy.deepcopy((task, context, retained))

        def verify(local_task, local_result, local_context):
            self.assertTrue(local_context["retained_verification"])
            self.assertEqual(local_context["max_tool_calls"], 0)
            self.assertEqual(local_context["attempt_number"], 4)
            self.assertEqual(local_context["settings"]["roles"],
                             {"repair": "approved-repair", "verifier": "approved-verifier"})
            local_task["operation"]["aggregate"] = "sum"
            local_result["value"] = "900"
            local_result["evidence"]["selected_rows"].clear()
            local_context["publication_policy"]["sha256"] = "0" * 64
            local_context["upstream"]["prior"]["evidence"]["selected_rows"].append(["rows", 102])
            return {"passed": True, "checks": [{"name": "fixture", "passed": True}],
                    "evidence": {"private_snapshot": local_context["upstream"]}}

        payload = _readmit(task, retained, context, verify)
        self.assertEqual(payload["result"], retained)
        self.assertEqual(payload["verification"]["evidence"]["private_snapshot"]["prior"]["evidence"]["selected_rows"][-1], ["rows", 102])
        payload["result"]["evidence"]["selected_rows"].clear()
        payload["result"]["repair_receipt"]["attempt"] = 1
        self.assertEqual((task, context, retained), before)


if __name__ == "__main__":
    unittest.main()
