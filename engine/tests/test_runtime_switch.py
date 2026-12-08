"""Changing a model must preserve successful work, repair limits and spent budgets."""

import copy
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import getittaxed.service as service
from getittaxed.demo import create_demo
from getittaxed.service import Application
from getittaxed.contracts import PlanError
from getittaxed.runtime_configuration import make_revision, validate_history

if __package__:
    from . import test_service_release as fixtures
else:
    import test_service_release as fixtures


def _blocking_real_task(task, context):
    """Delay one real computation; all calculations/verifications remain native."""
    from getittaxed.workers import execute_task
    directory = Path(context["run_dir"])
    if context["scope"].get("branch") == "East":
        # A physical append records actual executor entry separately from the
        # scheduler ledger so a rerun cannot hide behind unchanged receipts.
        descriptor = os.open(directory / "execution-entries.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(descriptor, (json.dumps({"task": task["id"], "attempt": context["attempt_number"]}) + "\n").encode())
        finally:
            os.close(descriptor)
        if (task["id"] == "Summary!B2"
                and context["settings"]["profiles"][0]["model"] == "fixture-model"):
            (directory / "old-model-task-blocked").write_text("entered", encoding="ascii")
            # The normal supervisor must terminate this real spawned attempt.
            # The resumed invocation uses the replacement profile and proceeds.
            time.sleep(20)
    return execute_task(task, context)


def _block_task_worker(data_dir, run_id, cancel, events):
    with patch.object(service, "execute_task", _blocking_real_task):
        service._run_process(data_dir, run_id, cancel, events)


@contextmanager
def _unchanged_operation_server():
    calls = []

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            posted = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            request = json.loads(posted["messages"][-1]["content"])
            calls.append(posted["model"])
            answer = ({"accepted": True, "issues": []} if "proposed_operation" in request
                      else {"operation": request["original_operation"]})
            body = json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


class RuntimeSwitch(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = Application(self.root / "application")
        self.addCleanup(self.app.shutdown)

    def test_active_model_switch_retains_run_and_spent_model_budget(self):
        paths = create_demo(self.root / "example")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with fixtures.planner_server(plan) as (port, server):
            settings = fixtures.model_settings(port)
            self.app.store.save(settings)
            server["blocked"] = True
            run = self.app.start(paths)["run_id"]
            self.assertTrue(server["entered"].wait(15))
            updated = copy.deepcopy(settings)
            updated["profiles"][0]["model"] = "replacement-model"
            result = self.app.dispatch("audit.reconfigure", {"run_id": run, "settings": updated})
            server["blocked"] = False
            server["release"].set()
            record = fixtures.wait_for(self.app, run)
        self.assertEqual(result["run_id"], run)
        self.assertTrue(result["resumed"])
        self.assertEqual(record["status"], "verified", record["issues"])
        self.assertEqual(record["settings"]["profiles"][0]["model"], "replacement-model")
        self.assertEqual(record["initial_execution_settings"]["profiles"][0]["model"], "fixture-model")
        self.assertEqual(len(record["configuration_revisions"]), 1)
        self.assertGreater(record["elapsed_seconds"], 0)
        from getittaxed.shared_budget import SharedBudget
        budget = SharedBudget(self.app._run_path(run) / "model-budget.sqlite").snapshot()
        self.assertGreaterEqual(budget["calls"], 6, "A cancelled old-model request remains charged.")
        checkpoints = json.loads((self.app._run_path(run) / "planning-checkpoints.json").read_text())
        self.assertEqual(checkpoints["inventory:page:1"]["attempts"], 1)

    def test_invalid_configuration_does_not_cancel_running_work(self):
        paths = create_demo(self.root / "invalid")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with fixtures.planner_server(plan) as (port, server):
            settings = fixtures.model_settings(port)
            self.app.store.save(settings)
            server["blocked"] = True
            run = self.app.start(paths)["run_id"]
            self.assertTrue(server["entered"].wait(15))
            updated = copy.deepcopy(settings)
            updated["profiles"][0]["model"] = ""
            with self.assertRaises(ValueError):
                self.app.dispatch("audit.reconfigure", {"run_id": run, "settings": updated})
            self.assertFalse(self.app.active[run][0].is_set())
            server["blocked"] = False
            server["release"].set()
            self.assertEqual(fixtures.wait_for(self.app, run)["status"], "verified")

    def test_switch_cannot_reset_resource_or_repair_budget(self):
        paths = create_demo(self.root / "limits")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with fixtures.planner_server(plan) as (port, server):
            settings = fixtures.model_settings(port)
            self.app.store.save(settings)
            server["blocked"] = True
            run = self.app.start(paths)["run_id"]
            self.assertTrue(server["entered"].wait(15))
            updated = copy.deepcopy(settings)
            updated["max_tool_calls"] += 100
            with self.assertRaisesRegex(ValueError, "budget|limits"):
                self.app.dispatch("audit.reconfigure", {"run_id": run, "settings": updated})
            self.assertFalse(self.app.active[run][0].is_set())
            server["blocked"] = False
            server["release"].set()
            self.assertEqual(fixtures.wait_for(self.app, run)["status"], "verified")

    def test_switch_after_verified_task_reuses_receipt_and_keeps_interrupted_attempt(self):
        paths = create_demo(self.root / "task-switch")
        plan = json.loads(Path(paths["plan_path"]).read_text())
        self.app._process_target = _block_task_worker
        with _unchanged_operation_server() as (port, model_calls):
            settings = fixtures.model_settings(port, max_workers=2)
            self.app.store.save(settings)
            run = self.app.start(paths, authored_requirements=plan["requirement_manifest"])["run_id"]
            directory = self.app._run_path(run)
            branch = json.dumps([plan["scope"]["company"], "East"], ensure_ascii=False)
            until = time.monotonic() + 15
            while time.monotonic() < until:
                before = self.app.ledger.states(run, branch)
                if ((directory / "old-model-task-blocked").exists()
                        and before.get("Summary!B1", {}).get("state") == "verified"):
                    break
                time.sleep(.025)
            else:
                self.fail("The real count task did not verify before the second task blocked.")
            receipt = before["Summary!B1"]["receipt"]
            self.assertEqual("2", json.loads(receipt)["result"]["value"])
            self.assertEqual(1, before["Summary!B1"]["attempts"])
            self.assertEqual(1, before["Summary!B2"]["attempts"])
            self.assertEqual("running", before["Summary!B2"]["state"])
            updated = copy.deepcopy(settings)
            updated["profiles"][0]["model"] = "replacement-model"
            result = self.app.dispatch("audit.reconfigure", {"run_id": run, "settings": updated})
            record = fixtures.wait_for(self.app, run)
        self.assertEqual(run, result["run_id"])
        self.assertTrue(result["resumed"])
        self.assertEqual("verified", record["status"], record["issues"])
        self.assertGreaterEqual(len(model_calls), 2)
        self.assertEqual({"replacement-model"}, set(model_calls))
        after = self.app.ledger.states(run, branch)
        self.assertEqual(receipt, after["Summary!B1"]["receipt"])
        self.assertEqual(1, after["Summary!B1"]["attempts"])
        self.assertEqual(2, after["Summary!B2"]["attempts"], "The cancelled original attempt must remain charged.")
        self.assertTrue(all(1 <= row["attempts"] <= 4 for row in after.values()))
        entries = [json.loads(line) for line in (directory / "execution-entries.jsonl").read_text().splitlines()]
        self.assertEqual([1], [row["attempt"] for row in entries if row["task"] == "Summary!B1"])
        self.assertEqual([1, 2], [row["attempt"] for row in entries if row["task"] == "Summary!B2"])
        # Already successful work remains untouched even on a later resume call.
        self.app.resume(run)
        self.assertEqual(after, self.app.ledger.states(run, branch))

    def test_interrupted_switch_recovers_waiting_and_requires_explicit_reapply(self):
        class SimulatedProcessCrash(BaseException):
            pass

        paths = create_demo(self.root / "crash-switch")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with fixtures.planner_server(plan) as (port, server):
            settings = fixtures.model_settings(port)
            self.app.store.save(settings)
            server["blocked"] = True
            run = self.app.start(paths)["run_id"]
            self.assertTrue(server["entered"].wait(15))
            updated = copy.deepcopy(settings)
            updated["profiles"][0]["model"] = "replacement-model"
            original_save = self.app.store.save

            def crash_after_settings_write(value, *, validate_only=False):
                result = original_save(value, validate_only=validate_only)
                if not validate_only:
                    raise SimulatedProcessCrash("Power loss after settings write, before run revision commit")
                return result

            with patch.object(self.app.store, "save", side_effect=crash_after_settings_write):
                with self.assertRaises(SimulatedProcessCrash):
                    self.app.reconfigure(run, updated)
            directory = self.app._run_path(run)
            journal = json.loads((directory / "configuration-switch.json").read_text())
            self.assertEqual("prepared", journal["state"])
            self.assertEqual("replacement-model", self.app.store.get()["profiles"][0]["model"])
            self.assertEqual("fixture-model", self.app.record(run)["settings"]["profiles"][0]["model"])
            self.app.shutdown()
            recovered = Application(self.root / "application")
            self.addCleanup(recovered.shutdown)
            record = recovered.record(run)
            self.assertEqual("waiting", record["status"])
            self.assertTrue(record["configuration_update_pending"])
            with self.assertRaisesRegex(ValueError, "interrupted model switch"):
                recovered.resume(run)
            self.assertNotIn(run, recovered.active)
            server["blocked"] = False
            server["release"].set()
            applied = recovered.reconfigure(run, updated)
            record = fixtures.wait_for(recovered, run)
        self.assertTrue(applied["resumed"])
        self.assertEqual("verified", record["status"], record["issues"])
        self.assertFalse(record["configuration_update_pending"])
        self.assertEqual(1, len(record["configuration_revisions"]))
        self.assertEqual("replacement-model", record["settings"]["profiles"][0]["model"])
        self.assertEqual("committed", json.loads((directory / "configuration-switch.json").read_text())["state"])
        from getittaxed.shared_budget import SharedBudget
        self.assertGreaterEqual(SharedBudget(directory / "model-budget.sqlite").snapshot()["calls"], 6)

    def test_modified_revision_cannot_certify_changed_routing(self):
        original = fixtures.model_settings(12345)
        updated = copy.deepcopy(original)
        updated["profiles"][0]["model"] = "replacement-model"
        record = {"settings": original, "initial_execution_settings": copy.deepcopy(original), "configuration_revisions": []}
        revision = make_revision(record, updated, "2026-12-09T00:00:00+00:00")
        record.update(settings=copy.deepcopy(updated), configuration_revisions=[revision])
        self.assertEqual(original, validate_history(record))
        record["configuration_revisions"][0]["settings"]["profiles"][0]["model"] = "unrecorded-model"
        with self.assertRaises(PlanError):
            validate_history(record)


if __name__ == "__main__":
    unittest.main()
