"""Recheck physical source fields without supplying an answer or changing retries."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.planning import PlanningPaused, TemplatePlanner
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template
if __package__:
    from .test_guided_planning import LimitedModel, MAPPING, inspections
else:
    from test_guided_planning import LimitedModel, MAPPING, inspections


class Recheck(LimitedModel):
    answer = "header"
    def request_json(self, role, prompt, body, schema):
        if ("decision_context" not in body or "proposal" in body
                or body["input"]["phase"] != "plan"):
            return super().request_json(role, prompt, body, schema)
        self.calls.append((role, copy.deepcopy(body), schema))
        if body["attempt"] < 3:
            wrong = dict(MAPPING, date="Branch name", branch="Posting date", source_row="record")
            return {key: wrong[key.split(" | ")[0]] for key in schema["required"]}
        answers = {}
        for question, spec in schema["properties"].items():
            key = question.split(" | ")[0]
            if key == "source_row":
                answers[question] = next(v for v in spec["enum"] if v.split(" | ")[0] == self.answer)
            else:
                answers[question] = next((v for v in spec["enum"] if v.endswith(" | " + MAPPING[key])), "uncertain")
        return answers


class ScopeFieldRepair(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        params = inspections(self.root)
        self.template = inspect_template(params["template_path"])
        self.inventory = index_sources(params["source_path"], self.root / "cache")
        self.gateway = Recheck()

    def build(self):
        return TemplatePlanner(self.gateway, self.root).build(self.template, self.inventory)

    def test_reselect_every_field_with_physical_coordinates_and_review(self):
        plan = self.build()
        state_file = self.root / "planning-checkpoints.json"
        state = json.loads(state_file.read_text())
        record = state["plan:page:1"]
        self.assertEqual(record["attempts"], 3)
        self.assertEqual(record["decisions"], MAPPING)
        self.assertTrue(record["accepted"])
        role, body, schema = self.gateway.calls[-2]
        self.assertEqual(role, "planner")
        self.assertNotIn("previous_failure", body)
        self.assertEqual(body["attempt"], 3)
        self.assertEqual(set(MAPPING), {key.split(" | ")[0] for key in schema["required"]})
        headings = body["decision_context"]["physical_heading_candidate"]["cells"]
        labels = [str(c["column"]) + " | " + c["value"] for c in headings]
        for question, rule in schema["properties"].items():
            self.assertIn("uncertain", rule["enum"])
            if question.split(" | ")[0] in ("company", "branch", "date"):
                self.assertEqual(rule["enum"], labels + ["uncertain"])
        reviewer, review, _ = self.gateway.calls[-1]
        self.assertEqual(reviewer, "verifier")
        self.assertEqual(len(review["proposal"]["tasks"]), 4)
        self.assertEqual(body["decision_context"], review["decision_context"])
        self.assertEqual(self.build(), plan)
        n = len(self.gateway.calls)
        record["interpretation"] = "uncertain"
        state_file.write_text(json.dumps(state))
        with self.assertRaises(PlanningPaused):
            self.build()
        self.assertEqual(len(self.gateway.calls), n)

    def test_uncertainty_and_incorrect_role_never_reach_review(self):
        for response in ("uncertain", "record"):
            with self.subTest(response=response):
                self.gateway = Recheck()
                self.gateway.answer = response
                with tempfile.TemporaryDirectory() as root:
                    result = TemplatePlanner(self.gateway, Path(root)).build(self.template, self.inventory)
                    state = json.loads((Path(root) / "planning-checkpoints.json").read_text())["plan:page:1"]
                    self.assertEqual(state["attempts"], 4)
                    self.assertFalse(state.get("accepted"))
                    self.assertEqual(state["rejections"][2]["fields"], ["source_row"])
                    self.assertFalse(any(b.get("proposal", {}).get("tasks") for _, b, _ in self.gateway.calls))
                    self.assertTrue(all(t["kind"] == "unresolved" for t in result["tasks"] if t["target"] != "F17"))
