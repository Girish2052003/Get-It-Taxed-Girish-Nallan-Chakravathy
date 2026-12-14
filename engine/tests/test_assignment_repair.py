"""Contract exercises with deliberately fallible protocol doubles. No live model claims."""
import copy
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from getittaxed.guided_planning import _column_assignments, _ordered_options, complete_layout
from getittaxed.planning import PlanningPaused, RequirementInventoryIncomplete, TemplatePlanner, inventory_inputs
from getittaxed.planning_context import PlanningDocuments
from getittaxed.providers import ProviderUnavailable
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template

if __package__:
    from .test_guided_planning import INVENTORY, MAPPING, LimitedModel, inspections, local_service, wait_for
    from .test_contextual_decisions import INSPECTIONS
else:
    from test_guided_planning import INVENTORY, MAPPING, LimitedModel, inspections, local_service, wait_for
    from test_contextual_decisions import INSPECTIONS


class AssignmentReader(LimitedModel):
    """Fail the individual questions. Select from the presented choices by an independent test oracle."""
    settings_answers = INSPECTIONS
    forced = None

    def request_json(self, role, prompt, body, schema):
        if "decision_context" not in body or "proposal" in body:
            return super().request_json(role, prompt, body, schema)
        self.calls.append((role, copy.deepcopy(body), schema))
        inventory = body["input"]["phase"] == "inventory"
        if "interpretation" not in schema["required"]:
            if body["attempt"] == 2 and inventory:
                return {**self.inventory, "output_5": "uncertain"}
            if body["attempt"] == 1:
                return {**self.mapping, "source_row": "record"}
            wrong = ({**self.settings_answers, "output_1": "minimum", "output_2": "maximum"}
                     if inventory else {**self.mapping, "column_2": self.mapping["column_1"]})
            return {key: wrong[key.split(" | ")[0]] for key in schema["required"]}
        expected = self.inventory if inventory else self.mapping
        policy = self.settings_answers if inventory else self.mapping
        options = body["decision_context"]["alternatives"]
        chosen, = [name for name, row in options.items()
                   if all(expected[question.split(" | ")[0]] == value for question, value in row.items())]
        if self.forced == "wrong":
            chosen = next(candidate for candidate in options if candidate != chosen)
        elif self.forced:
            chosen = self.forced
        return {"interpretation": chosen, **{key: policy[key.split(" | ")[0]]
                                              for key in schema["required"] if key != "interpretation"}}


class AssignmentRepair(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        params = inspections(self.directory)
        self.template = inspect_template(params["template_path"])
        self.inventory = index_sources(params["source_path"], self.directory / "cache")
        self.gateway = AssignmentReader()
        self.root = self.directory / "run"
        self.root.mkdir()
        self.path = self.root / "planning-checkpoints.json"

    def build(self):
        return TemplatePlanner(self.gateway, self.root).build(self.template, self.inventory)

    def test_alignment_preserves_each_decision_and_both_independent_passes(self):
        plan = self.build()
        self.assertEqual(plan["issues"], [])
        saved = json.loads(self.path.read_text())
        self.assertEqual([x["attempts"] for x in saved.values()], [4, 4, 3])
        self.assertEqual(saved["inventory:page:1"]["decisions"], INVENTORY)
        self.assertEqual(saved["inventory:blind:page:1"]["decisions"], INVENTORY)
        self.assertEqual(saved["plan:page:1"]["decisions"], MAPPING)
        self.assertTrue(all(x["accepted"] and x["interpretation"] for x in saved.values()))
        trials = [(role, body, schema) for role, body, schema in self.gateway.calls
                  if "interpretation" in schema.get("required", ())]
        self.assertEqual([role for role, _, _ in trials], ["planner", "verifier", "planner"])
        primary, blind, mapping = [b for _, b, _ in trials]
        self.assertEqual(blind["input"]["inventory_origin"], "blind_verifier")
        self.assertEqual(primary["input"]["workbook"], blind["input"]["workbook"])
        self.assertEqual(mapping["decision_context"]["original_workbook"], primary["input"]["workbook"])
        self.assertNotIn("proposal", blind)
        self.assertNotIn("previous_failure", blind)
        self.assertNotIn("K-1", json.dumps(blind))
        self.assertEqual(len(mapping["decision_context"]["alternatives"]), 6)
        for role, body, schema in trials:
            options = body["decision_context"]["alternatives"]
            self.assertEqual(schema["properties"]["interpretation"]["enum"], [*options, "uncertain"])
            self.assertTrue(all("uncertain" in prop["enum"] for prop in schema["properties"].values()))
            self.assertTrue(all("default" not in prop for prop in schema["properties"].values()))
            first = options["A"]
            for row in options.values():
                self.assertEqual(set(row), set(first))
                self.assertEqual(Counter(row.values()), Counter(first.values()))
            self.assertTrue(all(len({r[k] for r in options.values()}) > 1 for k in first))
        reviews = [(role, body) for role, body, _ in self.gateway.calls if "proposal" in body]
        self.assertEqual([role for role, _ in reviews], ["verifier", "verifier"])
        self.assertEqual(len(reviews[0][1]["proposal"]["requirements"]), 5)
        self.assertEqual(len(reviews[1][1]["proposal"]["tasks"]), 4)
        self.assertTrue(all("alternatives" not in body["decision_context"] for _, body in reviews))
        calls = len(self.gateway.calls)
        self.assertEqual(self.build(), plan)
        saved["inventory:page:1"]["interpretation"] = "uncertain"
        self.path.write_text(json.dumps(saved))
        with self.assertRaises(PlanningPaused):
            self.build()
        del saved["inventory:page:1"]["decisions"]
        self.path.write_text(json.dumps(saved))
        with self.assertRaises(PlanningPaused):
            self.build()
        self.assertEqual(len(self.gateway.calls), calls)

    def test_wrong_uncertain_and_invented_selections_never_authorize_execution(self):
        for forced in ("wrong", "uncertain", "invented"):
            with self.subTest(forced=forced):
                self.root = self.directory / forced
                self.root.mkdir()
                self.gateway = AssignmentReader()
                self.gateway.forced = forced
                with self.assertRaises(RequirementInventoryIncomplete):
                    self.build()
                calls = len(self.gateway.calls)
                self.assertFalse(any("proposal" in b for _, b, _ in self.gateway.calls))
                self.assertFalse((self.root / "requirement-manifest.json").exists())
                self.gateway.forced = None
                with self.assertRaises(RequirementInventoryIncomplete):
                    self.build()
                self.assertEqual(len(self.gateway.calls), calls)

    def test_right_alignment_cannot_fix_wrong_comparison_or_scope(self):
        self.gateway.settings_answers = {**INSPECTIONS, "comparison": ">", "branches": "named in workbook"}
        with self.assertRaises(RequirementInventoryIncomplete):
            self.build()
        saved = json.loads(self.path.read_text())
        self.assertTrue(all(s["rejections"][-1]["fields"] == ["comparison", "branches"] for s in saved.values()))

    def test_order_is_content_bound_not_derived_from_original_candidate_rank(self):
        data = next(inventory_inputs(PlanningDocuments(self.template, {})))
        form = complete_layout(self.template, data["workbook"]).inventory()
        roles = form.assignments
        positions = set()
        for i in range(24):
            options = _ordered_options(roles, {"evidence": i}, "planner")
            reversed_options = _ordered_options(tuple(reversed(roles)), {"evidence": i}, "planner")
            self.assertEqual(options, reversed_options)
            positions.add(next(k for k, v in options.items() if v == roles[0]))
        self.assertEqual(positions, {"A", "B", "C"})
        self.assertFalse(_column_assignments({"a": 0, "b": 1}, ["f", "g", "h", "i"]))
        payload = {"attempt": 4, "input": data}
        eligible = [{"stage": "expansion", "attempt": 3, "fields": ["output_1"]}]
        self.assertIsNotNone(form.comparison("", payload, eligible))
        self.assertIsNone(form.comparison("", payload, []))
        self.assertIsNone(form.comparison("", payload, [dict(eligible[0], stage="review")]))
        self.assertIsNone(form.comparison("", payload, [dict(eligible[0], fields=["period_cell"])]))
        with patch("getittaxed.guided_planning.REQUEST_BYTES", 100):
            self.assertIsNone(form.comparison("", payload, eligible))

    def test_last_attempt_review_can_resume_without_repeating_the_proposal(self):
        self.gateway.review = ProviderUnavailable("Review interrupted")
        with self.assertRaises(PlanningPaused):
            self.build()
        state = json.loads(self.path.read_text())["inventory:page:1"]
        self.assertTrue(state["in_flight"])
        self.assertEqual(state["attempts"], 4)
        calls = len(self.gateway.calls)
        self.gateway.review = {"accepted": True, "issues": []}
        self.assertFalse(self.build()["issues"])
        self.assertEqual(self.gateway.calls[calls][1]["proposal"], state["proposal"])

    def test_correct_alignment_does_not_override_a_reviewer_rejection(self):
        self.gateway.review = {"accepted": False, "issues": [{"reason": "Ambiguous scope."}]}
        planner = TemplatePlanner(self.gateway, self.root)
        planner._prepare(self.template, self.inventory)
        _, _, issues = planner.inventory_requirements(self.template, allow_partial=True, for_execution=True)
        primary = planner.state["inventory:page:1"]
        self.assertEqual(primary["rejections"][-1]["stage"], "review")
        self.assertFalse(primary.get("accepted"))
        self.assertNotIn("decisions", primary)
        self.assertTrue(planner.state["inventory:blind:page:1"]["accepted"])
        self.assertIn("inventory_page_unresolved", {i["category"] for i in issues})

    def test_synthetic_sample_recovery_and_saved_financial_gate(self):
        self.gateway.inventory = {
            "company_cell": "Scope and instructions!B2", "period_cell": "Scope and instructions!B3",
            "comparison": ">", "branches": "discover", "duplicates": "preserve", "output_1": "table",
            "output_2": "count", "output_3": "sum", "output_4": "expression", "output_5": "observation"}
        self.gateway.settings_answers = {
            "company_cell": "Company | Scope and instructions!B2",
            "period_cell": "Sample period | Scope and instructions!B3",
            "comparison": ">", "branches": "discover from source", "duplicates": "preserve all records",
            "output_1": "table of detail rows", "output_2": "count rows", "output_3": "sum or total",
            "output_4": "preserve existing formula", "output_5": "observation or narrative"}
        self.gateway.mapping = {"company": "Company", "branch": "Branch", "date": "Date",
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
