"""An exhausted inventory page cannot hide independent later workbook pages."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import PlanningPaused, RequirementInventoryIncomplete, TemplatePlanner, inventory_inputs
from getittaxed.planning_recovery import recover_interpretation
from getittaxed.providers import ProviderUnavailable


class PageGateway:
    settings = {"planning_page_bytes": 2048}

    def __init__(self, *, failure_role="planner", unavailable=False):
        self.failure_role = failure_role
        self.unavailable = unavailable
        self.calls = []
        self.first = None

    def request_json(self, role, system, body, schema):
        self.calls.append((role, copy.deepcopy(body)))
        if "proposal" in body:
            return {"accepted": True, "issues": []}
        pages = body["input"]["workbook"]
        key = tuple((page["document"], page["page"]) for page in pages)
        self.first = self.first or key
        if self.unavailable:
            raise ProviderUnavailable("The selected endpoint is unavailable.")
        if key == self.first and role == self.failure_role:
            raise PlanError("The proposed original citation remains invalid.")
        return {"scope": {}, "issues": [], "requirements": [
            {"sheet": page["name"], "target": "D7", "metric": "count",
             "description": "Count the requested current records.",
             "refs": [{"sheet": page["name"], "cell": "A1"}]}
            for page in pages
        ]}


class InventoryIsolation(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        sheets = [{"name": f"Current section {number}", "cells": [
            {"address": "A1", "value": "Count current records in the prepared output."},
            {"address": "A2", "value": "Additional original context. " * 35},
            {"address": "D7", "value": None, "style": 1},
        ]} for number in range(6)]
        self.template = {"sha256": fingerprint(sheets), "sheets": sheets}

    def run_incomplete(self, gateway, directory):
        planner = TemplatePlanner(gateway, directory)
        planner._prepare(self.template, {})
        pages = list(inventory_inputs(planner.documents))
        self.assertGreater(len(pages), 1)
        with self.assertRaises(RequirementInventoryIncomplete) as caught:
            planner.inventory_requirements(self.template)
        return planner, pages, str(caught.exception)

    def test_primary_failure_retains_blind_discovery_and_later_pages_without_accepting_completeness(self):
        gateway = PageGateway()
        planner, pages, reason = self.run_incomplete(gateway, self.root)
        observed = {r["sheet"] for r in planner.reviewed_inventory["requirements"]}
        self.assertEqual(observed, {s["name"] for s in self.template["sheets"]})
        self.assertFalse((self.root / "requirement-manifest.json").exists())
        state = json.loads((self.root / "planning-checkpoints.json").read_text())
        self.assertEqual(state["inventory:page:1"]["attempts"], 4)
        self.assertTrue(state["inventory:blind:page:1"]["accepted"])
        self.assertTrue(state[f"inventory:page:{len(pages)}"]["accepted"])
        progress = json.loads((self.root / "inventory-progress.json").read_text())
        self.assertFalse(progress["complete"])
        self.assertEqual(len(progress["outcomes"]), 2 * len(pages))
        self.assertEqual([o["checkpoint"] for o in progress["outcomes"] if o["status"] == "exhausted"],
                         ["inventory:page:1"])
        recovered = recover_interpretation(planner, self.template, {"tables": []}, self.root, reason)
        self.assertTrue(all(t["kind"] == "unresolved" for t in recovered["tasks"]))
        self.assertEqual({t["sheet"] for t in recovered["tasks"]}, observed)
        self.assertTrue(any(c.get("classification_unknown") for c in recovered["cells"]))
        self.assertTrue(any(i["category"] == "requirement_inventory_incomplete" for i in recovered["issues"]))

    def test_blind_failure_does_not_hide_following_sheets_or_refund_attempts_on_resume(self):
        gateway = PageGateway(failure_role="verifier")
        first, pages, _ = self.run_incomplete(gateway, self.root)
        self.assertEqual({r["sheet"] for r in first.reviewed_inventory["requirements"]},
                         {s["name"] for s in self.template["sheets"]})
        calls = len(gateway.calls)
        checkpoint = (self.root / "planning-checkpoints.json").read_bytes()
        second, _, _ = self.run_incomplete(gateway, self.root)
        self.assertEqual(len(gateway.calls), calls)
        self.assertEqual((self.root / "planning-checkpoints.json").read_bytes(), checkpoint)
        self.assertEqual(first.reviewed_inventory, second.reviewed_inventory)
        state = json.loads(checkpoint)
        self.assertEqual(state["inventory:blind:page:1"]["attempts"], 4)
        self.assertTrue(state[f"inventory:blind:page:{len(pages)}"]["accepted"])

    def test_endpoint_unavailability_still_pauses_without_dispatching_unrelated_pages(self):
        gateway = PageGateway(unavailable=True)
        planner = TemplatePlanner(gateway, self.root)
        with self.assertRaises(PlanningPaused):
            planner.inventory_requirements(self.template)
        self.assertEqual(len(gateway.calls), 1)
        self.assertFalse((self.root / "requirement-manifest.json").exists())
        state = json.loads((self.root / "planning-checkpoints.json").read_text())
        self.assertEqual(set(state), {"inventory:page:1"})
        self.assertEqual(state["inventory:page:1"]["attempts"], 1)
        self.assertTrue(state["inventory:page:1"]["in_flight"])


if __name__ == "__main__":
    unittest.main()
