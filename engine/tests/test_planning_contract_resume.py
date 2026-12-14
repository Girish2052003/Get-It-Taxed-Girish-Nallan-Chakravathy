"""A different planning contract cannot become a failed financial task."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import getittaxed.planning as planning
import getittaxed.service as service
from getittaxed.config import atomic_json
from getittaxed.contracts import fingerprint
from getittaxed.demo import create_demo
from getittaxed.providers import ProviderUnavailable
from getittaxed.service import Application
from getittaxed.shared_budget import SharedBudget

if __package__:
    from . import test_service_release as fixtures
else:
    import test_service_release as fixtures


def _changed_contract_worker(data_dir, run_id, cancel, events):
    changed = copy.deepcopy(planning.INVENTORY_SCHEMA)
    changed["description"] = "A later application build changed this inventory contract."

    def reject_financial_dispatch(*args, **kwargs):
        (Path(data_dir) / "runs" / run_id / "unexpected-financial-dispatch").write_text("called", encoding="ascii")
        raise AssertionError("An incompatible planning checkpoint must not dispatch financial work")

    with patch.object(planning, "INVENTORY_SCHEMA", changed), patch.object(service, "run_tasks", reject_financial_dispatch):
        service._run_process(data_dir, run_id, cancel, events)


class NoRequestGateway:
    settings = {}

    def request_json(self, *args, **kwargs):
        raise AssertionError("An incompatible checkpoint must pause before making a model request")


class PlanningContractResume(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_contract_or_input_change_preserves_pending_and_accepted_checkpoints(self):
        identity = "inventory:page:1"
        original_inputs = ["template-hash", "source-hash"]
        original_system = "Read the current workbook and declare every requested output."
        original_data = {"phase": "inventory", "workbook": [{"name": "Current", "entries": [{"cell": {"address": "A1", "value": "Count transactions"}}]}]}
        original_schema = {"type": "object", "properties": {"requirements": {"type": "array"}}, "required": ["requirements"]}
        for accepted in (False, True):
            for changed_part in ("system", "data", "schema", "inputs"):
                with self.subTest(accepted=accepted, changed_part=changed_part):
                    directory = self.root / f"{accepted}-{changed_part}"
                    saved = {"attempts": 3, "fingerprint": fingerprint([original_inputs, original_system, original_data, original_schema]),
                             "in_flight": not accepted, "accepted": accepted,
                             "failure": "An earlier model response was rejected.",
                             "planner_retrieval": {"delivered": [["sheet:Current", 1]], "notes": "Retained original evidence notes."}}
                    saved["value" if accepted else "proposal"] = {"requirements": []}
                    atomic_json(directory / "planning-checkpoints.json", {identity: saved})
                    before = (directory / "planning-checkpoints.json").read_bytes()
                    compiler = planning.TemplatePlanner(NoRequestGateway(), directory)
                    compiler.input_identity = copy.deepcopy(original_inputs)
                    system, data, schema = original_system, copy.deepcopy(original_data), copy.deepcopy(original_schema)
                    if changed_part == "system":
                        system += " Require explicit current source provenance."
                    elif changed_part == "data":
                        data["workbook"][0]["entries"].append({"number_format": "0.00%"})
                    elif changed_part == "schema":
                        schema["properties"]["description"] = {"type": "string"}
                    else:
                        compiler.input_identity[1] = "different-source-hash"
                    with self.assertRaises(planning.PlanningPaused) as caught:
                        compiler._checked_request(identity, system, data, schema)
                    self.assertIsInstance(caught.exception, ProviderUnavailable)
                    self.assertEqual("planning_contract_incompatible", caught.exception.category)
                    self.assertEqual(identity, caught.exception.details["checkpoint"])
                    self.assertEqual(saved["fingerprint"], caught.exception.details["retained_fingerprint"])
                    self.assertEqual(fingerprint([compiler.input_identity, system, data, schema]), caught.exception.details["current_fingerprint"])
                    self.assertEqual(before, (directory / "planning-checkpoints.json").read_bytes())
                    self.assertEqual({identity: saved}, compiler.state)

    def test_service_process_resume_does_not_commit_fallback_plan_or_dispatch_repairs(self):
        app = Application(self.root / "application")
        self.addCleanup(app.shutdown)
        paths = create_demo(self.root / "example")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with fixtures.planner_server(plan) as (port, server):
            settings = fixtures.model_settings(port)
            app.store.save(settings)
            server["fail_next"] = True
            run = app.start({**paths, "execution_mode": "agentic"})["run_id"]
            waiting = fixtures.wait_for(app, run)
            self.assertEqual("waiting", waiting["status"], waiting["issues"])
            directory = app._run_path(run)
            checkpoint = (directory / "planning-checkpoints.json").read_bytes()
            commitment = (directory / "input-commitment.json").read_bytes()
            budget = SharedBudget(directory / "model-budget.sqlite", settings["max_tool_calls"], settings["max_tokens_per_run"])
            spent = budget.snapshot()
            request_count = len(server["requests"])
            app._process_target = _changed_contract_worker
            app.resume(run)
            resumed = fixtures.wait_for(app, run)
        self.assertEqual("waiting", resumed["status"], resumed["issues"])
        self.assertEqual("planning_contract_incompatible", resumed["issues"][0]["category"])
        self.assertEqual("inventory:page:1", resumed["issues"][0]["checkpoint"])
        self.assertEqual(checkpoint, (directory / "planning-checkpoints.json").read_bytes())
        self.assertEqual(commitment, (directory / "input-commitment.json").read_bytes())
        self.assertEqual(spent, budget.snapshot())
        self.assertEqual(request_count, len(server["requests"]))
        self.assertFalse((directory / "plan.json").exists())
        self.assertFalse((directory / "unexpected-financial-dispatch").exists())
        self.assertFalse((directory / "publication-policy.json").exists())
        self.assertEqual([], resumed["reports"])


if __name__ == "__main__":
    unittest.main()
