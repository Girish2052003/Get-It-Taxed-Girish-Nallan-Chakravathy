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
            run = self.app.start({**paths, "execution_mode": "agentic"})["run_id"]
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
            run = self.app.start({**paths, "execution_mode": "agentic"})["run_id"]
            self.assertTrue(server["entered"].wait(15))
            updated = copy.deepcopy(settings)
            updated["profiles"][0]["model"] = ""
            with self.assertRaises(ValueError):
                self.app.dispatch("audit.reconfigure", {"run_id": run, "settings": updated})
            self.assertFalse(self.app.active[run][0].is_set())
            server["blocked"] = False
            server["release"].set()
            self.assertEqual(fixtures.wait_for(self.app, run)["status"], "verified")

    def test_routing_draft_retains_captured_modes_without_saving_them_globally(self):
        from getittaxed.modes.controller import validate_run_mode
        paths = create_demo(self.root / "mode-routing")
        with patch.object(self.app, "_launch"):
            for mode in ("deterministic", "hybrid", "agentic", "legacy"):
                with self.subTest(mode=mode):
                    self.app.store.save(fixtures.model_settings(12345))
                    run = self.app.start({**paths, "execution_mode": "agentic" if mode == "legacy" else mode})["run_id"]
                    if mode == "legacy":
                        legacy = self.app.record(run)
                        for item in (legacy, legacy["settings"], legacy["initial_execution_settings"]):
                            item.pop("execution_mode", None)
                            item.pop("execution_mode_contract", None)
                        service.atomic_json(self.app._run_path(run) / "run.json", legacy)
                    before = self.app._update(run, status="waiting")
                    updated = self.app.store.get()
                    self.assertNotIn("execution_mode", updated)
                    self.assertNotIn("execution_mode_contract", updated)
                    updated["profiles"][0]["model"] = "replacement-model"
                    self.assertTrue(self.app.reconfigure(run, updated)["resumed"])
                    after = self.app.record(run)
                    self.assertEqual("agentic" if mode == "legacy" else mode, validate_run_mode(after))
                    self.assertEqual(before["initial_execution_settings"], validate_history(after))
                    for field in ("execution_mode", "execution_mode_contract"):
                        self.assertEqual(before.get(field), after.get(field))
                        self.assertEqual(before["settings"].get(field), after["settings"].get(field))
                        self.assertNotIn(field, self.app.store.get())
                    self.assertEqual("replacement-model", after["settings"]["profiles"][0]["model"])
                    self.assertEqual(1, len(after["configuration_revisions"]))

    def test_explicit_mode_changes_reject_before_pausing_or_saving(self):
        paths = create_demo(self.root / "mode-rejection")
        self.app.store.save(fixtures.model_settings(12345))
        with patch.object(self.app, "_launch") as launch:
            run = self.app.start({**paths, "execution_mode": "deterministic"})["run_id"]
            original = self.app._update(run, status="waiting")
            settings_bytes = self.app.store.path.read_bytes()
            cancellation = threading.Event()
            self.app.active[run] = (cancellation, None)
            try:
                for field, value in (("execution_mode", "agentic"), ("execution_mode", "hybrid"),
                                     ("execution_mode", None), ("execution_mode_contract", 2),
                                     ("execution_mode_contract", None), ("execution_mode_contract", True),
                                     ("execution_mode_contract", 1.0)):
                    updated = self.app.store.get()
                    updated["profiles"][0]["model"] = "replacement-model"
                    updated[field] = value
                    with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "original execution mode"):
                        self.app.reconfigure(run, updated)
                    self.assertFalse(cancellation.is_set())
                    self.assertEqual(original, self.app.record(run))
                    self.assertEqual(settings_bytes, self.app.store.path.read_bytes())
                self.assertEqual(1, launch.call_count)
            finally:
                self.app.active.clear()

    def test_waiting_model_failure_can_switch_and_resume_the_same_retained_run(self):
        from getittaxed.shared_budget import SharedBudget
        paths = create_demo(self.root / "waiting-switch")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with fixtures.planner_server(plan) as (port, server):
            settings = fixtures.model_settings(port)
            self.app.store.save(settings)
            server["fail_next"] = True
            run = self.app.start({**paths, "execution_mode": "agentic"})["run_id"]
            waiting = fixtures.wait_for(self.app, run)
            self.assertEqual("waiting", waiting["status"], waiting["issues"])
            self.assertNotIn(run, self.app.active)
            directory = self.app._run_path(run)
            budget_before = SharedBudget(directory / "model-budget.sqlite").snapshot()
            commitment_before = json.loads((directory / "input-commitment.json").read_text())
            checkpoint_before = json.loads((directory / "planning-checkpoints.json").read_text())
            self.assertEqual(1, budget_before["calls"])
            updated = copy.deepcopy(settings)
            updated["profiles"][0]["model"] = "replacement-after-timeout"
            applied = self.app.reconfigure(run, updated)
            complete = fixtures.wait_for(self.app, run)
        self.assertTrue(applied["resumed"])
        self.assertEqual(run, applied["run_id"])
        self.assertEqual("verified", complete["status"], complete["issues"])
        self.assertEqual(settings["profiles"][0]["model"], complete["initial_execution_settings"]["profiles"][0]["model"])
        self.assertEqual("replacement-after-timeout", complete["settings"]["profiles"][0]["model"])
        self.assertEqual(1, len(complete["configuration_revisions"]))
        self.assertGreaterEqual(complete["elapsed_seconds"], waiting["elapsed_seconds"])
        self.assertGreater(SharedBudget(directory / "model-budget.sqlite").snapshot()["calls"], budget_before["calls"])
        after = json.loads((directory / "input-commitment.json").read_text())
        for key, value in commitment_before.items():
            self.assertEqual(value, after[key], key)
        checkpoints = json.loads((directory / "planning-checkpoints.json").read_text())
        self.assertEqual(checkpoint_before["inventory:page:1"]["attempts"], checkpoints["inventory:page:1"]["attempts"])

    def test_paused_partial_switch_keeps_exhausted_repairs_and_verified_receipts(self):
        from getittaxed.shared_budget import SharedBudget
        paths = create_demo(self.root / "partial-switch")
        plan_file = Path(paths["plan_path"])
        plan = json.loads(plan_file.read_text())
        failed = next(task for task in plan["tasks"] if task["id"] == "Summary!B2")
        failed.update(kind="unresolved", operation={"type": "unresolved", "category": "missing_evidence",
            "reason": "The synthetic provider cannot bind the required current amount."})
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        with _unchanged_operation_server() as (port, calls):
            settings = fixtures.model_settings(port)
            self.app.store.save(settings)
            run = self.app.start(paths, authored_requirements=plan["requirement_manifest"])["run_id"]
            partial = fixtures.wait_for(self.app, run)
            self.assertEqual("partial", partial["status"], partial["issues"])
            branch = json.dumps([plan["scope"]["company"], "East"], ensure_ascii=False)
            before = self.app.ledger.states(run, branch)
            self.assertEqual(4, before["Summary!B2"]["attempts"])
            self.assertEqual("verified", before["Summary!B1"]["state"])
            directory = self.app._run_path(run)
            commitment = (directory / "input-commitment.json").read_bytes()
            budget = SharedBudget(directory / "model-budget.sqlite").snapshot()
            call_count = len(calls)
            updated = copy.deepcopy(settings)
            updated["profiles"][0]["model"] = "different-model-after-exhaustion"
            self.assertTrue(self.app.reconfigure(run, updated)["resumed"])
            resumed = fixtures.wait_for(self.app, run)
        self.assertEqual("partial", resumed["status"], resumed["issues"])
        after = self.app.ledger.states(run, branch)
        self.assertEqual(before["Summary!B1"]["receipt"], after["Summary!B1"]["receipt"])
        self.assertEqual(before["Summary!B1"]["attempts"], after["Summary!B1"]["attempts"])
        self.assertEqual(4, after["Summary!B2"]["attempts"])
        self.assertEqual(call_count, len(calls), "A model switch cannot buy extra exhausted repair attempts")
        self.assertEqual(budget, SharedBudget(directory / "model-budget.sqlite").snapshot())
        self.assertEqual(commitment, (directory / "input-commitment.json").read_bytes())

    def test_resumable_statuses_allow_routing_only_and_never_steal_another_run(self):
        paths = create_demo(self.root / "status-switch")
        settings = fixtures.model_settings(12345)
        self.app.store.save(settings)
        with patch.object(self.app, "_launch") as launch:
            run = self.app.start(paths)["run_id"]
            updated = copy.deepcopy(settings)
            updated["profiles"][0]["model"] = "replacement-model"
            for status in ("waiting", "cancelled", "interrupted", "failed", "partial"):
                self.app._update(run, status=status)
                self.assertTrue(self.app.reconfigure(run, updated)["resumed"])
            self.assertEqual(6, launch.call_count)
            before = self.app.record(run)
            changed_budget = copy.deepcopy(updated)
            changed_budget["max_tool_calls"] += 1
            with self.assertRaisesRegex(ValueError, "budget|limits"):
                self.app.reconfigure(run, changed_budget)
            self.assertEqual(before, self.app.record(run))
            self.app.active["other-run"] = (threading.Event(), None)
            try:
                with self.assertRaisesRegex(ValueError, "other active audit"):
                    self.app.reconfigure(run, updated)
                self.assertEqual(before, self.app.record(run))
            finally:
                self.app.active.clear()
            self.app.supervisor_failures[run] = "Failed durable final checkpoint requires restart."
            with self.assertRaisesRegex(ValueError, "final checkpoint"):
                self.app.reconfigure(run, updated)
            self.app.supervisor_failures.clear()
            self.app._update(run, status="verified")
            with self.assertRaisesRegex(ValueError, "running or resumable"):
                self.app.reconfigure(run, updated)

    def test_retained_configuration_read_uses_captured_limits_without_credentials_or_mutation(self):
        paths = create_demo(self.root / "read-retained")
        settings = fixtures.model_settings(12345, max_workers=3, run_timeout_seconds=991, planning_page_bytes=4096)
        self.app.store.save(settings)
        with patch.object(self.app, "_launch"):
            run = self.app.start(paths)["run_id"]
        self.app._update(run, status="waiting")
        # A legacy/malformed on-disk input-only key must never be returned by
        # this endpoint. Production SettingsStore already omits it on save.
        captured = copy.deepcopy(self.app.record(run)["settings"])
        captured["profiles"][0]["api_key"] = "synthetic-private-key"
        self.app._update(run, settings=captured)
        before = (self.app._run_path(run) / "run.json").read_bytes()
        with patch.object(self.app.store, "get", side_effect=AssertionError("Current defaults read")), \
             patch.object(self.app.store.credentials, "get", side_effect=AssertionError("Secret store accessed")), \
             patch("getittaxed.hardware.select_execution_workers", side_effect=AssertionError("Hardware remeasured")):
            response = self.app.dispatch("audit.configuration", {"run_id": run})
        self.assertEqual(run, response["run_id"])
        self.assertEqual("waiting", response["status"])
        self.assertFalse(response["invocation_active"])
        safe = copy.deepcopy(captured)
        safe["profiles"][0].pop("api_key")
        self.assertEqual(safe, response["settings"])
        self.assertNotIn("synthetic-private-key", json.dumps(response))
        self.assertEqual(before, (self.app._run_path(run) / "run.json").read_bytes())
        self.app.supervisor_failures[run] = "A durable checkpoint requires recovery."
        failed = self.app.dispatch("audit.configuration", {"run_id": run})
        self.assertEqual("interrupted", failed["status"])
        self.assertEqual("A durable checkpoint requires recovery.", failed["checkpoint_error"])

    def test_retained_routing_preserves_future_resource_preferences_through_interrupted_commit(self):
        from getittaxed.shared_budget import SharedBudget

        class SimulatedProcessCrash(BaseException):
            pass

        paths = create_demo(self.root / "future-settings")
        original = fixtures.model_settings(12345, max_workers=2, run_timeout_seconds=701,
                                          planning_page_bytes=4096, max_tool_calls=37)
        self.app.store.save(original)
        with patch.object(self.app, "_launch"):
            run = self.app.start(paths)["run_id"]
        self.app._update(run, status="waiting", elapsed_seconds=123)
        captured = self.app.record(run)["settings"]
        directory = self.app._run_path(run)
        budget = SharedBudget(directory / "model-budget.sqlite", captured["max_tool_calls"], captured["max_tokens_per_run"])
        budget.reserve("already spent request", 40)
        spent = budget.snapshot()
        future = copy.deepcopy(captured)
        future.update(max_workers=5, run_timeout_seconds=913, planning_page_bytes=6144,
                      max_tool_calls=71, max_tokens_per_run=captured["max_tokens_per_run"] + 100)
        future["updates"]["auto_check"] = True
        future = self.app.store.save(future)
        requested = copy.deepcopy(captured)
        requested["profiles"][0]["model"] = "explicit-retained-model"
        with patch.object(self.app, "_launch"):
            result = self.app.reconfigure(run, requested)
        resource_fields = ("max_workers", "run_timeout_seconds", "planning_page_bytes", "max_tool_calls", "max_tokens_per_run", "updates")
        for field in resource_fields:
            self.assertEqual(future[field], result["settings"][field], field)
            self.assertEqual(future[field], self.app.store.get()[field], field)
            self.assertEqual(captured[field], self.app.record(run)["settings"][field], field)
        self.assertEqual("explicit-retained-model", self.app.store.get()["profiles"][0]["model"])
        self.assertEqual(captured, validate_history(self.app.record(run)))
        self.assertEqual(spent, budget.snapshot())
        self.assertEqual(123, self.app.record(run)["elapsed_seconds"])

        requested = copy.deepcopy(self.app.record(run)["settings"])
        requested["profiles"][0]["model"] = "model-after-interrupted-switch"
        original_save = self.app.store.save

        def crash_after_settings_write(value, *, validate_only=False):
            saved = original_save(value, validate_only=validate_only)
            if not validate_only:
                raise SimulatedProcessCrash("Power loss after global routing write")
            return saved

        with patch.object(self.app.store, "save", side_effect=crash_after_settings_write):
            with self.assertRaises(SimulatedProcessCrash):
                self.app.reconfigure(run, requested)
        self.assertEqual("prepared", json.loads((directory / "configuration-switch.json").read_text())["state"])
        self.assertEqual("explicit-retained-model", self.app.record(run)["settings"]["profiles"][0]["model"])
        for field in resource_fields:
            self.assertEqual(future[field], self.app.store.get()[field], field)
        self.app.shutdown()
        recovered = Application(self.root / "application")
        self.addCleanup(recovered.shutdown)
        self.assertTrue(recovered.record(run)["configuration_update_pending"])
        with self.assertRaisesRegex(ValueError, "interrupted model switch"):
            recovered.resume(run)
        with patch.object(recovered, "_launch"):
            self.assertTrue(recovered.reconfigure(run, requested)["resumed"])
        self.assertEqual(2, len(recovered.record(run)["configuration_revisions"]))
        self.assertEqual(captured, validate_history(recovered.record(run)))
        self.assertEqual(spent, budget.snapshot())
        self.assertEqual(123, recovered.record(run)["elapsed_seconds"])
        for field in resource_fields:
            self.assertEqual(future[field], recovered.store.get()[field], field)
            self.assertEqual(captured[field], recovered.record(run)["settings"][field], field)
        self.assertEqual("committed", json.loads((directory / "configuration-switch.json").read_text())["state"])

    def test_switch_cannot_reset_resource_or_repair_budget(self):
        paths = create_demo(self.root / "limits")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with fixtures.planner_server(plan) as (port, server):
            settings = fixtures.model_settings(port)
            self.app.store.save(settings)
            server["blocked"] = True
            run = self.app.start({**paths, "execution_mode": "agentic"})["run_id"]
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
            run = self.app.start({**paths, "execution_mode": "agentic"}, authored_requirements=plan["requirement_manifest"])["run_id"]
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
            run = self.app.start({**paths, "execution_mode": "agentic"})["run_id"]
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
