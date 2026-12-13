"""A refused global reservation cannot consume the remaining repair phases."""

import copy
import json
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import getittaxed.service as service
from getittaxed import workers
from getittaxed.config import DEFAULTS
from getittaxed.ledger import Ledger
from getittaxed.requirements import make_manifest
from getittaxed.scheduler import run_tasks
from getittaxed.service import Application
from getittaxed.shared_budget import SharedBudget

if __package__:
    from . import test_repairs as fixtures
    from .test_service_release import wait_for
else:
    import test_repairs as fixtures
    from test_service_release import wait_for


def exhausted_budget_worker(data_dir, run_id, cancel, events):
    directory = Path(data_dir) / "runs" / run_id
    settings = json.loads((directory / "run.json").read_text())["settings"]
    budget = SharedBudget(directory / "model-budget.sqlite", settings["max_tool_calls"], settings["max_tokens_per_run"])
    if not budget.snapshot()["calls"]:
        for _ in range(settings["max_tool_calls"]):
            budget.reserve("prior planning request", 1)
    service._run_process(data_dir, run_id, cancel, events)


@contextmanager
def repair_endpoint(case, *, reject=False):
    calls = []

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(body)
            operation = {**case.proposal, **({"field": "Invented"} if reject else {})}
            result = {"operation": operation} if body["model"] == "repairer" else {"accepted": True, "issues": []}
            wire = json.dumps({"choices": [{"message": {"content": json.dumps(result)}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(wire)))
            self.end_headers()
            self.wfile.write(wire)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    case.settings["profiles"] = [
        {"id": role, "protocol": "openai_chat", "base_url": f"http://127.0.0.1:{server.server_port}/v1",
         "model": role, "max_output_tokens": 200} for role in ("repairer", "auditor")]
    try:
        yield calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


class ExecutionBudgetPause(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.RepairTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.context["execution_identity_settings"] = copy.deepcopy(self.case.settings)
        self.ledger = Ledger(self.case.root / "ledger.sqlite")
        self.budget = SharedBudget(self.case.root / "model-budget.sqlite", 5, 100000)

    def run_tasks(self):
        return run_tasks(self.ledger, "budget-pause", self.case.plan, self.case.context,
                         execute_task=workers.execute_task, verify_task=workers.verify_task)

    def test_refused_first_repair_waits_and_resume_keeps_the_same_durable_attempt(self):
        for _ in range(5):
            self.budget.reserve("used", 1)
        spent = self.budget.snapshot()
        sibling = copy.deepcopy(self.case.task)
        sibling.update(id="Summary!B3", target="B3", operation=copy.deepcopy(self.case.proposal))
        self.case.plan["tasks"].append(sibling)
        self.case.settings["max_workers"] = 2
        with repair_endpoint(self.case) as calls:
            first = self.run_tasks()
            self.assertEqual(first["status"], "waiting", first)
            self.assertEqual(first["attempts"][self.case.task["id"]], 2)
            self.assertEqual(first["results"][sibling["id"]]["value"], "17.50")
            states = self.ledger.states("budget-pause", "")
            self.assertEqual(states[self.case.task["id"]]["state"], "waiting")
            self.assertEqual(states[self.case.task["id"]]["category"], "ambiguous")
            self.assertEqual(self.budget.snapshot(), spent)
            events = self.ledger.events("budget-pause")
            self.ledger = Ledger(self.case.root / "ledger.sqlite")
            resumed = self.run_tasks()
            self.assertEqual(resumed["status"], "waiting", resumed)
            self.assertEqual(resumed["attempts"], first["attempts"])
            self.assertEqual(resumed["results"], first["results"])
            self.assertEqual(self.budget.snapshot(), spent)
            self.assertEqual(calls, [])
            after = self.ledger.events("budget-pause")
            self.assertEqual(sum(event["kind"] == "attempt.started" for event in after),
                             sum(event["kind"] == "attempt.started" for event in events))

    def test_smaller_reservation_resumes_the_waiting_repair_without_refunding_spent_requests(self):
        self.budget.reserve("used", 1)
        with repair_endpoint(self.case) as calls:
            self.case.settings["profiles"][0]["max_output_tokens"] = 100000
            refused = self.run_tasks()
            self.assertEqual(refused["status"], "waiting", refused)
            self.assertEqual(refused["attempts"][self.case.task["id"]], 2)
            self.assertEqual(len(calls), 0)
            self.assertEqual(self.budget.snapshot()["calls"], 1)
            self.case.settings["profiles"][0]["max_output_tokens"] = 200
            self.ledger = Ledger(self.case.root / "ledger.sqlite")
            resumed = self.run_tasks()
            self.assertEqual(resumed["status"], "verified", resumed)
            self.assertEqual(resumed["attempts"][self.case.task["id"]], 2)
            self.assertEqual(resumed["results"][self.case.task["id"]]["value"], "17.50")
            self.assertEqual([body["model"] for body in calls], ["repairer", "auditor"])
            self.assertEqual(self.budget.snapshot()["calls"], 3)

    def test_waiting_fourth_attempt_resumes_as_four_without_creating_a_fifth_attempt(self):
        for _ in range(3):
            self.budget.reserve("used", 1)
        with repair_endpoint(self.case, reject=True) as calls:
            first = self.run_tasks()
            self.assertEqual(first["status"], "waiting", first)
            self.assertEqual(first["attempts"][self.case.task["id"]], 4)
            self.assertEqual(len(calls), 2)
            resumed = self.run_tasks()
            self.assertEqual(resumed["status"], "waiting", resumed)
            self.assertEqual(resumed["attempts"][self.case.task["id"]], 4)
            self.assertEqual(len(calls), 2)
            self.assertEqual(self.budget.snapshot()["calls"], 5)
            failures = [event for event in self.ledger.events("budget-pause") if event["kind"] == "attempt.failed"]
            self.assertEqual([event["data"]["attempt"] for event in failures], [1, 2, 3])

    def test_refused_review_retains_the_already_charged_proposal_on_the_same_attempt(self):
        for _ in range(4):
            self.budget.reserve("used", 1)
        with repair_endpoint(self.case) as calls:
            first = self.run_tasks()
            self.assertEqual(first["status"], "waiting", first)
            self.assertEqual(first["attempts"][self.case.task["id"]], 2)
            self.assertEqual([body["model"] for body in calls], ["repairer"])
            path = next((self.case.root / "repair-checkpoints").glob("*.json"))
            saved = json.loads(path.read_text())
            self.assertEqual(saved["proposal"], {"operation": self.case.proposal})
            self.assertEqual(saved["stage"], "review")
            spent = self.budget.snapshot()
            resumed = self.run_tasks()
            self.assertEqual(resumed["status"], "waiting", resumed)
            self.assertEqual(resumed["attempts"], first["attempts"])
            self.assertEqual(json.loads(path.read_text()), saved)
            self.assertEqual([body["model"] for body in calls], ["repairer"])
            self.assertEqual(self.budget.snapshot(), spent)

    def test_application_retains_verified_sibling_but_pauses_before_branch_publication(self):
        sibling = copy.deepcopy(self.case.task)
        sibling.update(id="Summary!B3", target="B3", operation=copy.deepcopy(self.case.proposal))
        self.case.plan["tasks"].append(sibling)
        self.case.plan["scope"] = {"branches": ["East"]}
        self.case.plan["cells"] = [{"sheet": "Summary", "cell": "A1", "kind": "static", "reason": "Current instruction"}]
        for task in self.case.plan["tasks"]:
            self.case.plan["cells"].append({"sheet": "Summary", "cell": task["target"],
                                            "kind": "output", "reason": "Current lookup", "task_id": task["id"]})
        manifest = make_manifest(self.case.template, [
            {"sheet": "Summary", "target": task["target"], "metric": "lookup", "description": "The current lookup",
             "refs": task["requirement_refs"]} for task in self.case.plan["tasks"]])
        plan_path = self.case.root / "plan.json"
        plan_path.write_text(json.dumps(self.case.plan))
        app = Application(self.case.root / "application")
        app._process_target = exhausted_budget_worker
        self.addCleanup(app.shutdown)
        with repair_endpoint(self.case) as calls:
            app.store.save({**copy.deepcopy(DEFAULTS), **self.case.settings, "max_workers": 2})
            run = app.start({"execution_mode": "agentic", "template_path": str(self.case.template_path), "source_path": str(self.case.root / "sources"),
                             "output_dir": str(self.case.root / "reports"), "plan_path": str(plan_path)},
                            authored_requirements=manifest)["run_id"]
            record = wait_for(app, run)
            self.assertEqual(record["status"], "waiting", record["issues"])
            self.assertEqual(record["reports"], [])
            branch = json.dumps([None, "East"])
            states = app.ledger.states(run, branch)
            self.assertEqual(states[self.case.task["id"]]["state"], "waiting")
            self.assertEqual(states[self.case.task["id"]]["attempts"], 2)
            self.assertEqual(states[sibling["id"]]["state"], "verified")
            self.assertFalse(any(event["kind"] == "publication.started" for event in app.ledger.events(run)))
            app.resume(run)
            resumed = wait_for(app, run)
            self.assertEqual(resumed["status"], "waiting", resumed["issues"])
            self.assertEqual(app.ledger.states(run, branch), states)
            self.assertEqual(calls, [])

    def test_three_real_rejected_repairs_still_exhaust_the_logical_task(self):
        with repair_endpoint(self.case, reject=True) as calls:
            failed = self.run_tasks()
            self.assertEqual(failed["status"], "partial", failed)
            self.assertEqual(failed["attempts"][self.case.task["id"]], 4)
            self.assertEqual(len(calls), 3)
            resumed = self.run_tasks()
            self.assertEqual(resumed["attempts"], failed["attempts"])
            self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
