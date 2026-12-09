"""One exhausted workbook page cannot hide independent later requirements."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import PlanningPaused, TemplatePlanner
from getittaxed.planning_context import PlanningDocuments
from getittaxed.planning_recovery import recover_interpretation
from getittaxed.providers import ProviderError, ProviderUnavailable


def separate_pages(documents):
    # All actual original page contents remain present. Force independent
    # batches to test the scheduling boundary without a fixed file size.
    for sheet in documents.workbook:
        for i in range(1, sheet["pages"] + 1):
            yield [{"name": sheet["name"], **documents.read("sheet:" + sheet["name"], i)}]


class InventoryGateway:
    def __init__(self, *, reject_blind=False, unavailable=False):
        self.calls = []
        self.reject_blind = reject_blind
        self.unavailable = unavailable

    def request_json(self, role, system, user, schema):
        self.calls.append((role, copy.deepcopy(user)))
        if "proposal" in user:
            return {"accepted": True, "issues": []}
        data = user["input"]
        name = data["workbook"][0]["name"]
        if name == "Earlier" and (role == "planner" or self.reject_blind):
            if self.unavailable:
                raise ProviderUnavailable("Fixture endpoint unavailable")
            raise ProviderError("Fixture repeatedly rejected this page")
        return {"requirements": [{"sheet": name, "target": "B2", "metric": "count",
                                  "description": "Count the current records.",
                                  "refs": [{"sheet": name, "cell": "A1"}]}],
                "scope": {}, "issues": []}


class InventoryPageIsolationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        sheets = [{"name": name, "cells": [{"address": "A1", "value": "Count the current records."},
                                            {"address": "B2", "value": 999}],
                   "instructions": []}
                  for name in ("Earlier", "Later")]
        self.template = {"sha256": fingerprint(sheets), "sheets": sheets}

    @patch.object(PlanningDocuments, "workbook_pages", separate_pages)
    def test_exhausted_primary_does_not_skip_blind_or_later_pages_or_refund_attempts(self):
        gateway = InventoryGateway()
        planner = TemplatePlanner(gateway, self.root)
        manifest, _, issues = planner.inventory_requirements(self.template, allow_partial=True)
        self.assertEqual({"Earlier", "Later"}, {r["sheet"] for r in manifest["requirements"]})
        self.assertEqual(1, len(issues))
        self.assertEqual("inventory_page_unresolved", issues[0]["category"])
        self.assertEqual("inventory:page:1", issues[0]["checkpoint"])
        self.assertEqual(4, issues[0]["attempts"])
        self.assertEqual([{"document": "sheet:Earlier", "page": 1}], issues[0]["template_pages"])
        self.assertTrue(planner.state["inventory:blind:page:1"]["accepted"])
        self.assertTrue(planner.state["inventory:page:2"]["accepted"])
        self.assertTrue(planner.state["inventory:blind:page:2"]["accepted"])
        self.assertEqual(4, planner.state["inventory:page:1"]["attempts"])
        before = len(gateway.calls)
        again, _, _ = TemplatePlanner(gateway, self.root).inventory_requirements(self.template, allow_partial=True)
        self.assertEqual(manifest, again)
        self.assertEqual(before, len(gateway.calls))
        self.assertEqual(manifest, json.loads((self.root / "requirement-manifest.json").read_text()))

    @patch.object(PlanningDocuments, "workbook_pages", separate_pages)
    def test_two_rejections_preserve_later_inventory_but_scope_is_unresolved(self):
        planner = TemplatePlanner(InventoryGateway(reject_blind=True), self.root)
        manifest, _, issues = planner.inventory_requirements(self.template, allow_partial=True)
        self.assertEqual({"Later"}, {r["sheet"] for r in manifest["requirements"]})
        self.assertEqual(2, sum(i["category"] == "inventory_page_unresolved" for i in issues))
        self.assertTrue(any(i["category"] == "scope_ambiguous" for i in issues))
        recovered = recover_interpretation(planner, self.template, {"tables": []}, self.root, "Later compiler failure")
        earlier = next(c for c in recovered["cells"] if c["sheet"] == "Earlier" and c["cell"] == "B2")
        self.assertTrue(earlier["classification_unknown"])
        self.assertEqual("unresolved", earlier["kind"])

    def test_unexpected_error_without_a_terminal_checkpoint_propagates(self):
        planner = TemplatePlanner(InventoryGateway(), self.root)
        for state in ({}, {"attempts": 3}, {"attempts": 4, "in_flight": True},
                      {"attempts": 4, "accepted": True}):
            with self.subTest(state=state):
                planner.state["inventory:page:1"] = state
                with patch.object(planner, "_checked_request", side_effect=PlanError("unexpected local failure")):
                    with self.assertRaisesRegex(PlanError, "unexpected local failure"):
                        planner.inventory_requirements(self.template, allow_partial=True)

    @patch.object(PlanningDocuments, "workbook_pages", separate_pages)
    def test_model_cannot_issue_engine_conflict_receipts_or_execute_with_uncertain_scope(self):
        class Gateway(InventoryGateway):
            def request_json(self, role, system, user, schema):
                if "proposal" in user:
                    return {"accepted": True, "issues": []}
                if user["input"].get("phase") != "inventory":
                    raise AssertionError("Unresolved scope must block financial task selection")
                return {"scope": {}, "requirements": [{"sheet": "Later", "target": "B2", "metric": "count",
                         "description": "Count", "refs": [{"sheet": "Later", "cell": "A1"}]}],
                        "issues": [{"category": category, "reason": "Model interpretation"}
                                   for category in ("scope_ambiguous", "inventory_page_unresolved", "inventory_conflict")]}
        plan = TemplatePlanner(Gateway(), self.root).build(self.template, {"tables": []})
        issues = plan["requirement_manifest"]["issues"]
        self.assertEqual({"reported_inventory_issue"}, {i["category"] for i in issues})
        self.assertEqual({"scope_ambiguous", "inventory_page_unresolved", "inventory_conflict"},
                         {i["reported_category"] for i in issues})
        self.assertEqual(["unresolved"], [t["kind"] for t in plan["tasks"]])

    @patch.object(PlanningDocuments, "workbook_pages", separate_pages)
    def test_transport_failure_still_pauses_without_consuming_new_attempts(self):
        gateway = InventoryGateway(unavailable=True)
        planner = TemplatePlanner(gateway, self.root)
        with self.assertRaises(PlanningPaused):
            planner.inventory_requirements(self.template, allow_partial=True)
        self.assertEqual(1, planner.state["inventory:page:1"]["attempts"])
        self.assertTrue(planner.state["inventory:page:1"]["in_flight"])
        self.assertNotIn("inventory:page:2", planner.state)


if __name__ == "__main__":
    unittest.main()
