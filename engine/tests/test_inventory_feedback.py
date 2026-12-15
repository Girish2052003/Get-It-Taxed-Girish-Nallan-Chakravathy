"""One rejected inventory should explain independent defects in one repair."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import RequirementInventoryIncomplete, TemplatePlanner
from getittaxed.planning_context import PlanningDocuments
from getittaxed.providers import ProviderGateway


class InventoryFeedback(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        cells = [{"address": "A1", "value": "Company: Current Organisation"},
                 {"address": "A2", "value": "Count qualifying current records"}]
        sheets = [{"name": "Present instructions", "cells": cells}]
        self.template = {"sha256": fingerprint(sheets), "sheets": sheets}
        documents = PlanningDocuments(self.template, {})
        ids = {record["cell"]["address"]: record["ref_id"]
               for record in documents.read("sheet:Present instructions", 1)["entries"] if "cell" in record}
        self.good = {"requirements": [{"sheet": "Present instructions", "target": "D8", "metric": "count",
                     "description": "The current count", "refs": [{"ref_id": ids["A2"]}]}],
                     "scope": {"company": "Current Organisation", "metadata": {
                         "requirement_refs": [{"ref_id": ids["A1"]}]}}, "issues": []}
        self.bad = copy.deepcopy(self.good)
        # Generated handles cannot override the original text. Two invented
        # predicates and the wrong scope evidence still need independent,
        # aggregated semantic feedback after syntactically valid generation.
        self.bad["requirements"][0]["predicates"] = [{"op": "ge", "value": "41"}]
        second = copy.deepcopy(self.good["requirements"][0])
        second.update(target="F12", predicates=[{"op": "gt", "value": "73"}])
        self.bad["requirements"].append(second)
        self.bad["scope"]["metadata"]["requirement_refs"] = [{"ref_id": ids["A2"]}]

    def gateway(self, *, always_bad=False, proposal=None):
        calls = []

        def responder(request):
            data = json.loads(json.loads(request.content)["messages"][-1]["content"])
            calls.append(data)
            if "proposal" in data:
                result = {"accepted": True, "issues": []}
            elif data["input"].get("inventory_origin") == "blind_verifier":
                result = self.good
            elif always_bad or data["attempt"] == 1:
                result = proposal or self.bad
            else:
                result = self.good
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

        profile = {"id": "current", "protocol": "openai_chat", "base_url": "http://127.0.0.1:11111/v1",
                   "model": "user-choice", "max_output_tokens": 701, "capabilities": {"structured_output": True}}
        settings = {**copy.deepcopy(DEFAULTS), "profiles": [profile], "roles": {"planner": "current", "verifier": "current"}}
        return ProviderGateway(settings, transport=httpx.MockTransport(responder)), calls

    def test_one_repair_receives_requirement_and_scope_errors_without_extra_model_calls(self):
        gateway, calls = self.gateway()
        manifest, scope, issues = TemplatePlanner(gateway, self.root).inventory_requirements(self.template)
        self.assertEqual(len(manifest["requirements"]), 1)
        self.assertEqual(scope["company"], "Current Organisation")
        self.assertEqual(issues, [])
        feedback = calls[1]["previous_failure"]
        for expected in ("requirements[0]", "requirements[1]", "scope.company", "numeric predicate"):
            self.assertIn(expected, feedback)
        self.assertIn("Omit predicates", feedback)
        self.assertIn("Preserve every documented scope", feedback)
        self.assertEqual(gateway.budget.snapshot()["calls"], 4)
        checkpoint = json.loads((self.root / "planning-checkpoints.json").read_text())
        self.assertEqual(checkpoint["inventory:page:1"]["attempts"], 2)
        self.assertTrue(checkpoint["inventory:page:1"]["accepted"])

    def test_empty_companies_in_model_output_gets_guidance_without_dropping_the_company(self):
        bad = copy.deepcopy(self.good)
        bad["scope"] = {"companies": []}
        gateway, calls = self.gateway(proposal=bad)
        manifest, scope, issues = TemplatePlanner(gateway, self.root).inventory_requirements(self.template)
        self.assertIn("Omit empty companies", calls[1]["previous_failure"])
        self.assertEqual(scope["company"], "Current Organisation")
        self.assertEqual(len(manifest["requirements"]), 1)
        self.assertEqual([], issues)
        self.assertEqual(gateway.budget.snapshot()["calls"], 4)

    def test_persistent_rejection_still_stops_after_four_attempts_and_resume_never_refunds(self):
        gateway, calls = self.gateway(always_bad=True)
        with self.assertRaises(RequirementInventoryIncomplete):
            TemplatePlanner(gateway, self.root).inventory_requirements(self.template)
        checkpoint = json.loads((self.root / "planning-checkpoints.json").read_text())
        self.assertEqual(checkpoint["inventory:page:1"]["attempts"], 4)
        details = checkpoint["inventory:page:1"].get("failure_details", {})
        self.assertEqual(details.get("kind"), "inventory_validation")
        self.assertEqual(len(details["issues"]), 3)
        self.assertTrue(checkpoint["inventory:blind:page:1"]["accepted"])
        # Four rejected primary attempts plus the separately budgeted blind
        # discovery. Neither logical phase gets an extra attempt on resume.
        self.assertEqual(len(calls), 5)
        budget = gateway.budget.snapshot()
        with self.assertRaises(RequirementInventoryIncomplete):
            TemplatePlanner(gateway, self.root).inventory_requirements(self.template)
        self.assertEqual(len(calls), 5)
        self.assertEqual(gateway.budget.snapshot(), budget)

    def test_large_diagnostic_set_is_retained_locally_with_explicit_bounded_feedback(self):
        many = copy.deepcopy(self.bad)
        many["requirements"] = [{**copy.deepcopy(self.bad["requirements"][0]), "target": f"D{number}"}
                                for number in range(1, 61)]
        gateway, calls = self.gateway(always_bad=True, proposal=many)
        with self.assertRaises(RequirementInventoryIncomplete):
            TemplatePlanner(gateway, self.root).inventory_requirements(self.template)
        state = json.loads((self.root / "planning-checkpoints.json").read_text())["inventory:page:1"]
        self.assertLessEqual(len(state["failure"]), 2000)
        self.assertEqual(len(state.get("failure_details", {}).get("issues", [])), 61)
        self.assertIn("remaining", calls[1]["previous_failure"])
        self.assertFalse(state.get("accepted", False))


if __name__ == "__main__":
    unittest.main()
