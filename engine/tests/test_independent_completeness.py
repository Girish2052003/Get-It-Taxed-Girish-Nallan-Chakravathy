"""Known omissions must be detected without borrowing the first model's answer."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import TemplatePlanner
from getittaxed.requirements import make_manifest


def template(cells, instructions=None):
    sheets = [{"name": "Review", "cells": [
        {"address": address, "value": value, "formula": None}
        for address, value in cells], "instructions": instructions or []}]
    return {"sha256": fingerprint(sheets), "sheets": sheets}


class IndependentCompleteness(unittest.TestCase):
    def test_explicit_sum_destination_cannot_disappear(self):
        source = template([("A1", "Write the total of all retained charges into cell B7.")])
        manifest = make_manifest(source, [])
        self.assertIn(("Review", "B7", "sum"), {
            (r["sheet"], r["target"], r["metric"]) for r in manifest["requirements"]})

    def test_comment_destination_cannot_disappear(self):
        source = template([("A1", "Charges")], [
            {"kind": "comment", "cell": "A1", "text": "Report the average of retained charges in B8."}])
        manifest = make_manifest(source, [])
        self.assertIn(("Review", "B8", "average"), {
            (r["sheet"], r["target"], r["metric"]) for r in manifest["requirements"]})

    def test_blind_verifier_recovers_initial_omission_without_seeing_it(self):
        source = template([("A1", "The audit needs the retained charge total."), ("B1", None)])
        calls = []
        requirement = {"sheet": "Review", "target": "B1", "metric": "sum",
                       "description": "Retained charge total.", "refs": [{"sheet": "Review", "cell": "A1"}]}

        class Gateway:
            def request_json(self, role, system, user, schema):
                calls.append((role, copy.deepcopy(user)))
                if "proposal" in user:
                    return {"accepted": True, "issues": []}
                return {"requirements": [requirement] if role == "verifier" else [],
                        "scope": {}, "issues": []}

        with tempfile.TemporaryDirectory() as directory:
            planner = TemplatePlanner(Gateway(), directory)
            result, _, _ = planner.inventory_requirements(source)
            self.assertEqual([(r["target"], r["metric"]) for r in result["requirements"]], [("B1", "sum")])
            blind = [body for role, body in calls if role == "verifier" and "input" in body]
            self.assertEqual(len(blind), 1)
            self.assertNotIn("proposal", json.dumps(blind))
            self.assertNotIn("Retained charge total.", json.dumps(blind))
            count = len(calls)
            again, _, _ = TemplatePlanner(Gateway(), directory).inventory_requirements(source)
            self.assertEqual(result, again)
            self.assertEqual(len(calls), count, "Resume must reuse successful blind-inventory checkpoints.")
            checkpoints = json.loads((Path(directory) / "planning-checkpoints.json").read_text())
            self.assertTrue(all(c["attempts"] == 1 for c in checkpoints.values()))

    def test_descriptive_text_without_destination_does_not_invent_cell(self):
        source = template([("A1", "The total of retained charges matters.")])
        self.assertEqual(make_manifest(source, [])["requirements"], [])

    def test_every_paged_source_family_is_delivered_before_plan_acceptance(self):
        source = template([("A1", "Review the source populations.")])
        catalog = {"tables": [{"id": str(n), "path": f"input-{n}.csv", "columns": [f"Different field {n}"]}
                              for n in range(1200)]}
        seen = []

        class Gateway:
            def request_json(self, role, system, user, schema):
                if user.get("retrieved", {}).get("document") == "source-families":
                    page = user["retrieved"]
                    seen.append(page["page"])
                    notes = user.get("working_notes") or "Retain the first page's potentially relevant source family."
                    if page["page"] < page["pages"]:
                        return {"read": {"document": "source-families", "page": page["page"] + 1}, "notes": notes}
                    if "first page" not in notes:
                        raise AssertionError("Cross-page relevance notes were lost.")
                return {"cells": [], "tasks": [], "issues": []}

        schema = {"type": "object", "properties": {k: {"type": "array"} for k in ("cells", "tasks", "issues")},
                  "required": ["cells", "tasks", "issues"], "additionalProperties": False}
        with tempfile.TemporaryDirectory() as directory:
            planner = TemplatePlanner(Gateway(), directory)
            planner._prepare(source, catalog)
            pages = planner.documents.directory("source-families")["pages"]
            self.assertGreater(pages, 2)
            planner._ask("planner", "Produce a plan.",
                         {"input": {"phase": "plan", "requirements": [], "sources": planner.documents.sources()}}, schema, {})
            self.assertEqual(sorted(set(seen)), list(range(1, pages + 1)))

    def test_premature_final_cannot_silently_discard_earlier_source_evidence(self):
        source = template([("A1", "Review source populations.")])
        catalog = {"tables": [{"id": str(n), "path": f"input-{n}.csv", "columns": [f"Field {n}"]}
                              for n in range(500)]}
        class Gateway:
            def request_json(self, *args):
                return {"cells": [], "tasks": [], "issues": []}
        schema = {"type": "object", "properties": {k: {"type": "array"} for k in ("cells", "tasks", "issues")},
                  "required": ["cells", "tasks", "issues"], "additionalProperties": False}
        with tempfile.TemporaryDirectory() as directory:
            planner = TemplatePlanner(Gateway(), directory)
            planner._prepare(source, catalog)
            with self.assertRaisesRegex(PlanError, "page"):
                planner._ask("planner", "Produce a plan.",
                             {"input": {"phase": "plan", "requirements": [], "sources": planner.documents.sources()}}, schema, {})


if __name__ == "__main__":
    unittest.main()
