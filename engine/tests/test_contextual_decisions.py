"""Offline adversarial contracts only. A protocol double cannot attest live inference."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.guided_planning import DecisionConflict, complete_layout
from getittaxed.planning import (PlanningContractIncompatible, PlanningPaused, RequirementInventoryIncomplete,
                                  TemplatePlanner, inventory_inputs)
from getittaxed.planning_context import PlanningDocuments
from getittaxed.providers import ProviderError, ProviderUnavailable
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template

if __package__:
    from .test_guided_planning import INVENTORY, MAPPING, LimitedModel, inspections, local_service, wait_for
else:
    from test_guided_planning import INVENTORY, MAPPING, LimitedModel, inspections, local_service, wait_for


INSPECTIONS = {
    "company_cell": "Organisation | Control!E14", "period_cell": "Audit period | Control!E12",
    "comparison": ">=", "branches": "discover from source", "duplicates": "preserve all records",
    "output_1": "sum or total", "output_2": "count rows", "output_3": "preserve existing formula",
    "output_4": "observation or narrative", "output_5": "table of detail rows",
}


class NeedsLabels(LimitedModel):
    """Deliberately reject the initial language and misread the short field names."""
    answered = INSPECTIONS
    chosen = MAPPING

    def request_json(self, role, prompt, body, schema):
        if "decision_context" not in body or "proposal" in body:
            return super().request_json(role, prompt, body, schema)
        self.calls.append((role, copy.deepcopy(body), schema))
        inventory = body["input"]["phase"] == "inventory"
        if all(" | " in key for key in schema["required"]):
            answer = self.answered if inventory else self.chosen
            return {key: answer[key.split(" | ")[0]] for key in schema["required"]}
        if inventory:
            return {**INVENTORY, "comparison": "<", "output_2": "sum"}
        return {**self.chosen, "source_row": "record"}


class ContextualRepair(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        params = inspections(self.directory)
        self.template = inspect_template(params["template_path"])
        self.inventory = index_sources(params["source_path"], self.directory / "cache")
        self.gateway = NeedsLabels()
        self.root = self.directory / "run"
        self.root.mkdir()
        self.path = self.root / "planning-checkpoints.json"

    def build(self):
        return TemplatePlanner(self.gateway, self.root).build(self.template, self.inventory)

    def test_choice_bijection_original_evidence_and_no_computed_values(self):
        data = next(inventory_inputs(PlanningDocuments(self.template, {})))
        form = complete_layout(self.template, data["workbook"]).inventory()
        self.assertEqual(len(form.labelled), len(form.schema["properties"]))
        for question, (field, choices) in form.labelled.items():
            self.assertTrue(question.startswith(field + " | "))
            self.assertEqual(list(choices.values()), form.schema["properties"][field]["enum"])
            self.assertGreaterEqual(len(choices), 3)
            self.assertIn("uncertain", choices)
        payload = {"attempt": 3, "input": data}
        self.assertEqual(form.request(self.gateway, "planner", "", payload), INVENTORY)
        body, schema = self.gateway.calls[-1][1:]
        self.assertIn("output_3 | Mean hours | existing Excel formula =F10/F14", schema["properties"])
        self.assertEqual(body["input"]["workbook"], data["workbook"])
        self.assertNotIn("proposal", body)
        self.assertNotIn("answers", body)
        self.assertNotIn("K-1", json.dumps(body))
        for bad in ({"output_4": "uncertain"}, {"output_4": "observation"}, {"comparison": "=>"}):
            self.gateway.answered = {**INSPECTIONS, **bad}
            with self.assertRaises((DecisionConflict, ProviderError)):
                form.request(self.gateway, "planner", "", payload)

    def test_repeated_repair_selects_correct_operators_and_role_without_new_attempts(self):
        plan = self.build()
        self.assertEqual(plan["issues"], [])
        saved = json.loads(self.path.read_text())
        self.assertEqual([x["attempts"] for x in saved.values()], [3, 3, 2])
        for key in ("inventory:page:1", "inventory:blind:page:1"):
            self.assertEqual(saved[key]["decisions"], INVENTORY)
            self.assertEqual(saved[key]["rejections"][-1],
                             {"attempt": 2, "stage": "expansion", "fields": ["comparison", "output_2"]})
        self.assertEqual(saved["plan:page:1"]["decisions"], MAPPING)
        self.assertEqual(saved["plan:page:1"]["rejections"][-1]["fields"], ["source_row"])
        trials = [(role, body) for role, body, schema in self.gateway.calls
                  if all(" | " in field for field in schema.get("required", ["none"]))]
        self.assertEqual([t[0] for t in trials], ["planner", "verifier", "planner"])
        primary, blind, mapping = (t[1] for t in trials)
        self.assertEqual(primary["input"]["workbook"], blind["input"]["workbook"])
        self.assertEqual(mapping["decision_context"]["original_workbook"], primary["input"]["workbook"])
        self.assertNotIn("proposal", blind)
        self.assertEqual(blind["input"]["inventory_origin"], "blind_verifier")
        self.assertEqual([role for role, body, _ in self.gateway.calls if "proposal" in body],
                         ["verifier", "verifier"])
        calls = len(self.gateway.calls)
        self.assertEqual(self.build(), plan)
        self.assertEqual(len(self.gateway.calls), calls)

    def test_conflicting_decisions_do_not_survive_forced_repair(self):
        self.gateway.answered = {**INSPECTIONS, "output_3": "calculate arithmetic mean", "comparison": ">"}
        with self.assertRaises(RequirementInventoryIncomplete):
            self.build()
        saved = json.loads(self.path.read_text())
        self.assertTrue(all(x["attempts"] == 4 and not x.get("accepted") for x in saved.values()))
        self.assertTrue(all(x["rejections"][2]["fields"] == ["comparison", "output_3"] for x in saved.values()))
        self.assertFalse(any("proposal" in body for _, body, _ in self.gateway.calls))

    def test_interrupted_review_keeps_the_original_decisions_and_binding(self):
        self.gateway.review = ProviderUnavailable("Review interrupted")
        with self.assertRaises(PlanningPaused):
            self.build()
        before = self.path.read_bytes()
        checkpoint = json.loads(before)["inventory:page:1"]
        self.assertEqual(checkpoint["decisions"], INVENTORY)
        calls = len(self.gateway.calls)
        with patch("getittaxed.guided_planning.LABELLED_PROMPT", "changed question contract"):
            with self.assertRaises(PlanningContractIncompatible):
                self.build()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(self.gateway.calls), calls)
        self.gateway.review = {"accepted": True, "issues": []}
        self.assertFalse(self.build()["issues"])
        self.assertEqual(self.gateway.calls[calls][1]["proposal"], checkpoint["proposal"])
        self.assertEqual(json.loads(self.path.read_bytes())["inventory:page:1"]["attempts"], 3)

    def test_alternate_spelling_still_requires_full_saved_branch_oracle(self):
        self.gateway.answered = {
            "company_cell": "Company | Scope and instructions!B2",
            "period_cell": "Sample period | Scope and instructions!B3",
            "comparison": ">", "branches": "discover from source", "duplicates": "preserve all records",
            "output_1": "table of detail rows", "output_2": "count rows", "output_3": "sum or total",
            "output_4": "preserve existing formula", "output_5": "observation or narrative"}
        self.gateway.chosen = {"company": "Company", "branch": "Branch", "date": "Date",
                               "source_row": "header", "column_1": "Transaction", "column_2": "Quantity",
                               "column_3": "Amount"}
        with local_service(self.directory / "state", self.gateway) as app:
            run_id = app.dispatch("models.acceptance.start", {})["run_id"]
            record = wait_for(app, run_id, timeout=100)
            self.assertEqual(record["status"], "verified", record.get("issues"))
            self.assertEqual(record["summary"]["branches"], 2)
            self.assertEqual(record["summary"]["verified_cells"], 20)
            self.assertEqual(record["summary"]["unresolved_cells"], 0)
            self.assertIsNone(record["imported_plan_path"])
            self.assertNotIn("expected-results.json", json.dumps(self.gateway.calls))
            self.assertLessEqual(len(self.gateway.calls), 24)


if __name__ == "__main__":
    unittest.main()
