"""Malformed provider plans must consume bounded repairs, never publish guessed values."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import TemplatePlanner, canonicalize_tasks


def proposal():
    return {
        "tasks": [{"id": name, "sheet": "Ledger", "target": target, "kind": "aggregate",
                   "depends_on": [], "operation": {"type": "aggregate", "table_id": "rows",
                                                   "aggregate": "count"}}
                  for name, target in (("first", "D4"), ("peer", "F8"))],
        "cells": [{"sheet": "Ledger", "cell": target, "kind": "output", "reason": "Record count",
                   "task_id": name} for name, target in (("first", "D4"), ("peer", "F8"))],
        "issues": [],
    }


class Provider:
    def __init__(self, failures):
        self.failures = failures
        self.attempts = []
        self.reviews = []

    def request_json(self, role, system, body, schema):
        if "proposal" in body:
            if "tasks" in body["proposal"]:
                self.reviews.append((role, [t["target"] for t in body["proposal"]["tasks"]]))
            return {"accepted": True, "issues": []}
        if body["input"]["phase"] == "inventory":
            return {"scope": {}, "issues": [], "requirements": [
                {"sheet": "Ledger", "target": cell, "metric": "count", "description": "Count records",
                 "refs": [{"sheet": "Ledger", "cell": ref}]} for cell, ref in (("D4", "A1"), ("F8", "A2"))]}
        self.attempts.append(body["attempt"])
        answer = proposal()
        ids = {r["target"]: r["id"] for r in body["input"]["requirements"]}
        for task in answer["tasks"]:
            task["requirement_ids"] = [ids[task["target"]]]
        if body["attempt"] <= len(self.failures):
            answer["tasks"][0].update(self.failures[body["attempt"] - 1])
        return answer


class MalformedPlanRecovery(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        sheets = [{"name": "Ledger", "cells": [{"address": cell, "value": "Count records"}
                                              for cell in ("A1", "A2")]}]
        self.template = {"sheets": sheets, "sha256": fingerprint(sheets)}
        self.inventory = {"tables": [{"id": "rows", "path": "example.csv", "columns": ["Code"]}]}

    def test_bad_bindings_are_rejected_before_aliases_change(self):
        for change, message in [
            ({"id": "first"}, "id"),
            ({"depends_on": "first"}, "depends_on"),
            ({"depends_on": [None]}, "depends_on"),
            ({"operation": "MODEL_TEXT"}, "operation"),
            ({"operation": {"variables": []}}, "variables"),
            ({"operation": {"variables": {"x": {"task": []}}}}, "variables"),
            ({"operation": {"variables": {"x": None}}}, "variables"),
        ]:
            with self.subTest(change=change):
                answer = proposal()
                answer["tasks"][1].update(change)
                before = copy.deepcopy(answer)
                with self.assertRaisesRegex(PlanError, message) as caught:
                    canonicalize_tasks(answer)
                self.assertNotIn("MODEL_TEXT", str(caught.exception))
                self.assertEqual(answer, before)

    def test_valid_aliases_bind_string_and_cell_selectors_and_keep_external_edges(self):
        answer = proposal()
        second = answer["tasks"][1]
        second.update(kind="expression", depends_on=["first", "Other!B8"],
                      operation={"type": "expression", "expression": "x+y+z", "variables": {
                          "x": "first", "y": {"task": "first", "sheet": "Ledger", "cell": "D4"},
                          "z": "Other!B8"}})
        canonicalize_tasks(answer)
        self.assertEqual(["Ledger!D4", "Other!B8"], second["depends_on"])
        self.assertEqual({"x": "Ledger!D4", "y": {"task": "Ledger!D4", "sheet": "Ledger", "cell": "D4"},
                          "z": "Other!B8"}, second["operation"]["variables"])
        self.assertEqual(["Ledger!D4", "Ledger!F8"], [cell["task_id"] for cell in answer["cells"]])

    def test_valid_repair_is_reviewed_once_and_stops(self):
        gateway = Provider([{"operation": None}, {"requirement_refs": {}},
                            {"kind": "table", "operation": {"type": "table", "table_id": "rows",
                                                            "columns": ["Code"]}}])
        plan = TemplatePlanner(gateway, self.root).build(self.template, self.inventory)
        self.assertEqual([1, 2, 3, 4], gateway.attempts)
        self.assertEqual([("verifier", ["D4", "F8"])], gateway.reviews)
        self.assertEqual(["aggregate", "aggregate"], [t["kind"] for t in plan["tasks"]])
        self.assertFalse(plan["issues"])

    def test_exhaustion_preserves_reviewed_peer_and_cannot_restart_attempts(self):
        gateway = Provider([{"operation": {"variables": None}}] * 4)
        for _ in range(2):
            planner = TemplatePlanner(gateway, self.root)
            plan = planner.build(self.template, self.inventory)
            checkpoint = json.loads(planner.state_path.read_text(encoding="utf-8"))["plan:page:1"]
            self.assertEqual(4, checkpoint["attempts"])
            self.assertFalse(checkpoint["in_flight"])
            self.assertFalse(checkpoint.get("accepted"))
            self.assertIn("variables", checkpoint["failure"])
            self.assertEqual({"D4": "unresolved", "F8": "aggregate"},
                             {t["target"]: t["kind"] for t in plan["tasks"]})
            self.assertEqual(["interpretation_unresolved"], [issue["category"] for issue in plan["issues"]])
        self.assertEqual([1, 2, 3, 4], gateway.attempts)
        self.assertEqual([("verifier", ["F8"])], gateway.reviews)
