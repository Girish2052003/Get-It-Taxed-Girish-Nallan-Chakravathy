"""Charged, explicitly truncated replies pause the real worker and application path."""

import copy
import json
import sqlite3
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from getittaxed import workers
from getittaxed.config import DEFAULTS
from getittaxed.contracts import fingerprint
from getittaxed.ledger import Ledger
from getittaxed.scheduler import run_tasks
from getittaxed.service import Application
from getittaxed.shared_budget import SharedBudget

if __package__:
    from . import test_repairs as fixtures
    from .test_service_release import wait_for
else:
    import test_repairs as fixtures
    from test_service_release import wait_for


@contextmanager
def capacity_endpoint(case, *, limited_role="repairer", rejected_repairs=0, capacity_enabled=None,
                      limited_reason="length"):
    calls = []
    remaining_rejections = rejected_repairs

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            nonlocal remaining_rejections
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(body)
            operation = copy.deepcopy(case.proposal)
            reason = "stop"
            if body["model"] == "repairer" and remaining_rejections:
                operation["field"] = "Invented"
                remaining_rejections -= 1
            elif (body["model"] == limited_role and body["max_completion_tokens"] < 400
                  and (capacity_enabled is None or capacity_enabled["enabled"])):
                reason = limited_reason
            result = {"operation": operation} if body["model"] == "repairer" else {"accepted": True, "issues": []}
            # A complete JSON prefix may still be a prematurely stopped reply.
            wire = json.dumps({"choices": [{"message": {"content": json.dumps(result)},
                                             "finish_reason": reason}],
                               "usage": {"prompt_tokens": 30, "completion_tokens": 200}}).encode()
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


class ExecutionOutputCapacity(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.RepairTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.settings.update(max_tool_calls=20, max_tokens_per_run=2000000)
        self.case.context["max_tool_calls"] = 20
        self.case.context["execution_identity_settings"] = copy.deepcopy(self.case.settings)
        self.ledger = Ledger(self.case.root / "ledger.sqlite")
        self.budget = SharedBudget(self.case.root / "model-budget.sqlite", 20, 2000000)

    def run_tasks(self):
        return run_tasks(self.ledger, "output-capacity", self.case.plan, self.case.context,
                         execute_task=workers.execute_task, verify_task=workers.verify_task)

    def enlarge_profile(self, role):
        next(profile for profile in self.case.settings["profiles"] if profile["id"] == role)["max_output_tokens"] = 400

    def test_truncated_first_repair_waits_and_resumes_same_attempt_with_all_charges_retained(self):
        sibling = copy.deepcopy(self.case.task)
        sibling.update(id="Summary!B3", target="B3", operation=copy.deepcopy(self.case.proposal))
        self.case.plan["tasks"].append(sibling)
        self.case.settings["max_workers"] = 2
        with capacity_endpoint(self.case) as calls:
            first = self.run_tasks()
            self.assertEqual(first["status"], "waiting", first)
            self.assertEqual(first["attempts"][self.case.task["id"]], 2)
            self.assertEqual(first["results"][sibling["id"]]["value"], "17.50")
            self.assertEqual(len(calls), 1)
            spent = self.budget.snapshot()
            self.assertEqual(spent["calls"], 1)
            state = self.ledger.states("output-capacity", "")[self.case.task["id"]]
            self.assertEqual(state["state"], "waiting")
            self.assertEqual(state["category"], "ambiguous")
            self.enlarge_profile("repairer")
            self.ledger = Ledger(self.case.root / "ledger.sqlite")
            resumed = self.run_tasks()
            self.assertEqual(resumed["status"], "verified", resumed)
            self.assertEqual(resumed["attempts"], first["attempts"])
            self.assertEqual(resumed["results"][sibling["id"]], first["results"][sibling["id"]])
            self.assertEqual([body["model"] for body in calls], ["repairer", "repairer", "auditor"])
            self.assertEqual(self.budget.snapshot()["calls"], 3)
            self.assertGreater(self.budget.snapshot()["reserved_tokens"], spent["reserved_tokens"])
            with sqlite3.connect(self.budget.path) as database:
                events = [json.loads(row[0]) for row in database.execute(
                    "SELECT metadata FROM model_response_events ORDER BY id")]
            self.assertEqual([event["stop_reason"] for event in events], ["length", "stop", "stop"])
            failed = [event for event in self.ledger.events("output-capacity") if event["kind"] == "attempt.failed"]
            self.assertEqual([event["data"]["attempt"] for event in failed], [1])

    def test_truncated_review_keeps_the_accepted_proposal_and_durable_tool_charges(self):
        with capacity_endpoint(self.case, limited_role="auditor") as calls:
            first = self.run_tasks()
            self.assertEqual(first["status"], "waiting", first)
            self.assertEqual(first["attempts"][self.case.task["id"]], 2)
            self.assertEqual([body["model"] for body in calls], ["repairer", "auditor"])
            checkpoint = next((self.case.root / "repair-checkpoints").glob("*.json"))
            saved = json.loads(checkpoint.read_text())
            self.assertEqual(saved["proposal"], {"operation": self.case.proposal})
            self.assertEqual(saved["stage"], "review")
            self.enlarge_profile("auditor")
            resumed = self.run_tasks()
            self.assertEqual(resumed["status"], "verified", resumed)
            self.assertEqual(resumed["attempts"], first["attempts"])
            self.assertEqual([body["model"] for body in calls], ["repairer", "auditor", "auditor"])
            self.assertEqual(self.budget.snapshot()["calls"], 3)
            with sqlite3.connect(self.budget.path) as database:
                charges = database.execute("SELECT calls FROM model_attempt_calls").fetchall()
            self.assertEqual(charges, [(3,)])

    def test_explicit_filtered_review_waits_and_retains_accepted_proposal(self):
        mode = {"enabled": True}
        with capacity_endpoint(self.case, limited_role="auditor", capacity_enabled=mode,
                               limited_reason="content_filter") as calls:
            first = self.run_tasks()
            self.assertEqual("waiting", first["status"], first)
            self.assertEqual(2, first["attempts"][self.case.task["id"]])
            self.assertEqual(["repairer", "auditor"], [body["model"] for body in calls])
            self.assertEqual(2, self.budget.snapshot()["calls"])
            events = self.ledger.events("output-capacity")
            paused = [event for event in events if event["kind"] == "attempt.waiting"]
            self.assertEqual("model_response_incomplete", paused[-1]["data"]["category"])
            mode["enabled"] = False
            resumed = self.run_tasks()
            self.assertEqual("verified", resumed["status"], resumed)
            self.assertEqual(first["attempts"], resumed["attempts"])
            self.assertEqual(["repairer", "auditor", "auditor"], [body["model"] for body in calls])
            self.assertEqual(3, self.budget.snapshot()["calls"])

    def test_application_reports_explicit_incomplete_status_without_publishing(self):
        self.case.settings["roles"]["planner"] = "repairer"
        app = Application(self.case.root / "application")
        self.addCleanup(app.shutdown)
        with capacity_endpoint(self.case, limited_reason="content_filter") as calls:
            app.store.save({**copy.deepcopy(DEFAULTS), **self.case.settings})
            run = app.start({"execution_mode": "agentic", "template_path": str(self.case.template_path),
                             "source_path": str(self.case.root / "sources"),
                             "output_dir": str(self.case.root / "reports")})["run_id"]
            record = wait_for(app, run)
            self.assertEqual("waiting", record["status"], record["issues"])
            self.assertEqual("model_response_incomplete", record["issues"][0]["category"])
            self.assertEqual("content_filter", record["issues"][0]["stop_reason"])
            self.assertEqual([], record["reports"])
            self.assertEqual(1, len(calls))

    def test_capacity_on_last_repair_resumes_four_without_erasing_two_real_rejections(self):
        with capacity_endpoint(self.case, rejected_repairs=2) as calls:
            first = self.run_tasks()
            self.assertEqual(first["status"], "waiting", first)
            self.assertEqual(first["attempts"][self.case.task["id"]], 4)
            self.assertEqual(len(calls), 3)
            self.enlarge_profile("repairer")
            resumed = self.run_tasks()
            self.assertEqual(resumed["status"], "verified", resumed)
            self.assertEqual(resumed["attempts"][self.case.task["id"]], 4)
            self.assertEqual(len(calls), 5)
            failed = [event for event in self.ledger.events("output-capacity") if event["kind"] == "attempt.failed"]
            self.assertEqual([event["data"]["attempt"] for event in failed], [1, 2, 3])
            self.assertEqual(self.budget.snapshot()["calls"], 5)

    def test_unchanged_legacy_profile_checkpoint_is_read_without_repeating_accepted_proposal(self):
        mode = {"enabled": True}
        with capacity_endpoint(self.case, limited_role="auditor", capacity_enabled=mode) as calls:
            first = self.run_tasks()
            self.assertEqual(first["status"], "waiting", first)
            checkpoint = next((self.case.root / "repair-checkpoints").glob("*.json"))
            legacy = fingerprint([self.case.task, self.case.context["scope"], self.case.template["sha256"],
                                  self.case.inventory["sha256"], self.case.settings["roles"],
                                  self.case.settings["profiles"], None, None])
            checkpoint.rename(checkpoint.with_name(legacy + ".json"))
            mode["enabled"] = False
            resumed = self.run_tasks()
            self.assertEqual(resumed["status"], "verified", resumed)
            self.assertEqual(resumed["attempts"], first["attempts"])
            self.assertEqual([body["model"] for body in calls], ["repairer", "auditor", "auditor"])
            self.assertEqual(self.budget.snapshot()["calls"], 3)

    def test_a_real_model_change_still_revalidates_the_proposal_without_resetting_attempt(self):
        with capacity_endpoint(self.case, limited_role="auditor") as calls:
            first = self.run_tasks()
            self.assertEqual(first["status"], "waiting", first)
            profile = next(profile for profile in self.case.settings["profiles"] if profile["id"] == "auditor")
            profile.update(model="replacement-auditor", max_output_tokens=400)
            resumed = self.run_tasks()
            self.assertEqual(resumed["status"], "verified", resumed)
            self.assertEqual(resumed["attempts"], first["attempts"])
            self.assertEqual([body["model"] for body in calls], ["repairer", "auditor", "repairer", "replacement-auditor"])
            self.assertEqual(self.budget.snapshot()["calls"], 4)

    def test_application_reports_typed_planning_pause_before_any_financial_dispatch(self):
        self.case.settings["roles"]["planner"] = "repairer"
        app = Application(self.case.root / "application")
        self.addCleanup(app.shutdown)
        with capacity_endpoint(self.case) as calls:
            app.store.save({**copy.deepcopy(DEFAULTS), **self.case.settings})
            run = app.start({"execution_mode": "agentic", "template_path": str(self.case.template_path),
                             "source_path": str(self.case.root / "sources"),
                             "output_dir": str(self.case.root / "reports")})["run_id"]
            record = wait_for(app, run)
            self.assertEqual(record["status"], "waiting", record["issues"])
            self.assertEqual(record["issues"][0]["category"], "model_output_capacity")
            self.assertEqual(record["issues"][0]["stop_reason"], "length")
            self.assertEqual(record["reports"], [])
            self.assertEqual(len(calls), 1)
            directory = app._run_path(run)
            checkpoint = json.loads((directory / "planning-checkpoints.json").read_text())
            self.assertEqual(set(checkpoint), {"inventory:page:1"})
            self.assertEqual(checkpoint["inventory:page:1"]["attempts"], 1)
            self.assertTrue(checkpoint["inventory:page:1"]["in_flight"])
            self.assertFalse((directory / "plan.json").exists())
            self.assertFalse(any(event["kind"] in {"attempt.started", "publication.started"}
                                 for event in app.ledger.events(run)))


if __name__ == "__main__":
    unittest.main()
