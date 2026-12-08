"""Loopback protocol-double acceptance tooling, with no live-provider dependency."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.demo import create_demo
from getittaxed.model_acceptance import check_sample_scopes, start_sample
from getittaxed.service import Application

if __package__:
    from . import test_service_release as fixtures
else:
    import test_service_release as fixtures


class ModelAcceptance(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = Application(self.root / "app")
        paths = create_demo(self.root / "oracle-for-protocol-double")
        self.proposal = json.loads(Path(paths["plan_path"]).read_text())

    def run_sample(self):
        with fixtures.planner_server(self.proposal) as (port, state):
            self.app.store.save(fixtures.model_settings(port))
            started = self.app.dispatch("models.acceptance.start", {})
            record = fixtures.wait_for(self.app, started["run_id"])
        self.assertEqual(len(state["requests"]), 5)
        self.assertEqual(
            [msg["input"]["phase"] for msg in state["requests"] if "input" in msg], ["inventory", "inventory", "plan"]
        )
        self.assertNotIn("expected-results.json", json.dumps(state["requests"]))
        self.assertIsNone(record["imported_plan_path"])
        self.assertTrue(record["model_acceptance"])
        self.assertTrue(all("MODEL-SAMPLE" in p for p in record["reports"]))
        history = self.app.dispatch("history.list", {})["runs"]
        self.assertTrue(next(r for r in history if r["run_id"] == started["run_id"])["model_acceptance"])
        return record

    def test_selected_model_protocol_double_passes_saved_two_branch_known_answer(self):
        result = self.run_sample()
        self.assertEqual(result["status"], "verified", result["issues"])
        self.assertEqual(result["summary"]["branches"], 2)
        self.assertEqual(result["summary"]["unresolved_cells"], 0)

    def test_model_agreement_on_wrong_source_field_fails_independent_sample(self):
        task = next(t for t in self.proposal["tasks"] if t["id"] == "Summary!B2")
        task["operation"]["field"] = "Quantity"
        result = self.run_sample()
        self.assertEqual(result["status"], "partial")
        issues = [i for i in result["issues"] if i["category"] == "model_sample_mismatch"]
        self.assertEqual(
            {(i["branch"], i["cell"]) for i in issues}, {(b, c) for b in ("East", "West") for c in ("B2", "B3")}
        )

    def test_missing_or_duplicate_branch_fails_known_answer(self):
        east = {"scope": {"company": "Example Trading", "branch": "East"}}
        self.assertTrue(check_sample_scopes([east]))
        self.assertTrue(check_sample_scopes([east, east]))

    def test_synthetic_fixture_inputs_never_include_known_answers(self):
        with patch.object(self.app, "start", return_value={"run_id": "dummy"}) as start:
            start_sample(self.app)
        (params,), kwargs = start.call_args
        self.assertEqual(kwargs, {"model_acceptance": True})
        self.assertNotIn("plan_path", params)
        self.assertEqual(
            [p.name for p in Path(params["source_path"]).rglob("*") if p.is_file()], ["transactions.csv"]
        )
