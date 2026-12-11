"""Optional learning must respect the completed audit and its original deadline."""
import copy
import json
import multiprocessing
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import load_workbook

from getittaxed import service
from getittaxed.audit_memory import MemoryStore
from getittaxed.config import DEFAULTS
from getittaxed.demo import create_demo
from getittaxed.learning_context import retained_guidance
from getittaxed.service import Application

if __package__:
    from . import test_service_release as fixtures
else:
    import test_service_release as fixtures


def _slow_optional_learning_worker(data_dir, run_id, cancel, events):
    def delayed(store, run_dir, record=None, **kwargs):
        # Native calculation, independent verification and saved publication have
        # already finished; only this optional learning operation is delayed.
        service.atomic_json(Path(run_dir, "learning-entered.json"), {
            "status": record["status"], "reports": record["reports"], "worker_pid": os.getpid()})
        time.sleep(30)
        return {"learned": False, "reason": "Test delay completed"}

    with patch.object(MemoryStore, "learn_run", delayed):
        service._run_process(data_dir, run_id, cancel, events)


def _late_financial_commit_worker(data_dir, run_id, cancel, events):
    original = Application._update
    directory = Path(data_dir) / "runs" / run_id
    clock = Path(data_dir) / "late-commit-clock"
    offset = float(clock.read_text(encoding="ascii"))
    entered = directory / "financial-commit-entered"
    release = directory / "financial-commit-release"

    def delayed_commit(app, identity, **changes):
        late = changes.get("status") == "verified" and "summary" in changes
        if late:
            entered.write_text("ready", encoding="ascii")
            until = time.monotonic() + 30
            while not release.exists() and time.monotonic() < until:
                time.sleep(.025)
            if not release.exists():
                raise TimeoutError("The watchdog did not observe the injected financial write.")
        result = original(app, identity, **changes)
        if late:
            (directory / "financial-commit-finished").write_text(result["status"], encoding="ascii")
        return result

    # Advance only the service's clock after the financial write begins. The
    # actual calculation, worker processes and workbook publication use real
    # time; the test does not depend on their speed on a native ARM runner.
    def worker_clock():
        return time.monotonic() + (offset if entered.exists() else 0)

    with patch.object(Application, "_update", delayed_commit), \
            patch.object(service, "time", SimpleNamespace(monotonic=worker_clock)):
        _slow_optional_learning_worker(data_dir, run_id, cancel, events)


class LearningContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.events = []
        self.app = Application(self.root / "application", emit=self.events.append)
        self.addCleanup(self.app.shutdown)

    def begin(self, name, budget, target):
        paths = create_demo(self.root / name)
        plan = json.loads(Path(paths["plan_path"]).read_text())
        settings = copy.deepcopy(DEFAULTS)
        settings.update(run_timeout_seconds=budget, max_workers=2)
        self.app.store.save(settings)
        self.app._process_target = target
        return self.app.start(paths, authored_requirements=plan["requirement_manifest"])["run_id"]

    def completion(self, run_id):
        until = time.monotonic() + 2
        while time.monotonic() < until:
            events = [event for event in self.events
                      if event.get("event") == "run.completed" and event.get("run_id") == run_id]
            if events:
                return events[-1]
            time.sleep(.025)
        self.fail("The supervisor did not publish the final run.completed notification.")

    def assert_actual_reports(self, record):
        self.assertEqual("verified", record["status"], record["issues"])
        self.assertEqual(2, len(record["reports"]))
        values = set()
        for path in record["reports"]:
            book = load_workbook(path, data_only=True)
            try:
                self.assertEqual(2, book["Summary"]["B1"].value)
                values.add(str(book["Summary"]["B2"].value))
            finally:
                book.close()
        self.assertEqual({"300.3", "550.55"}, values)

    def test_optional_learning_deadline_keeps_verified_reports_and_emits_completion(self):
        # This verifies the optional-phase deadline contract, not whether a
        # native CI machine can spawn workers and publish two reports in 6s.
        # Only the parent watchdog clock advances, and only AFTER the actual
        # worker has durably published verified financial reports. The child
        # executes its real calculation/verification/publication on real time.
        budget, expire = 60, threading.Event()

        def supervisor_clock():
            offset = budget + 1 if expire.is_set() and threading.current_thread().name == "audit-supervisor" else 0
            return time.monotonic() + offset

        with patch.object(service, "time", SimpleNamespace(monotonic=supervisor_clock)):
            run = self.begin("learning-deadline", budget, _slow_optional_learning_worker)
            marker = self.app._run_path(run) / "learning-entered.json"
            until = time.monotonic() + 45
            while not marker.exists() and run in self.app.active and time.monotonic() < until:
                time.sleep(.025)
            self.assertTrue(marker.exists(), "Real financial publication did not reach optional learning: " +
                            json.dumps(self.app.record(run).get("issues", [])))
            entered = json.loads(marker.read_text(encoding="utf-8"))
            self.assertEqual("verified", entered["status"])
            self.assert_actual_reports(self.app.record(run))
            expire.set()
            record = fixtures.wait_for(self.app, run, 5)
        self.assert_actual_reports(record)
        self.assertEqual(budget, record["elapsed_seconds"])
        self.assertFalse(record["learning"]["learned"])
        self.assertIn("Optional", record["learning"]["reason"])
        self.assertNotIn("timeout", {issue.get("category") for issue in record["issues"]})
        self.assertEqual("verified", self.completion(run)["data"]["status"])
        self.assertNotIn(run, self.app.active)
        self.assertNotIn(entered["worker_pid"], {child.pid for child in multiprocessing.active_children()})

    def test_cancel_during_optional_learning_keeps_completed_financial_receipts(self):
        # Allow the adjacent deadline test's bounded real financial setup;
        # cancellation must still stop unfinished optional work within 5s.
        budget = 60
        run = self.begin("learning-cancel", budget, _slow_optional_learning_worker)
        marker = self.app._run_path(run) / "learning-entered.json"
        until = time.monotonic() + 45
        while not marker.exists() and run in self.app.active and time.monotonic() < until:
            time.sleep(.025)
        before = self.app.record(run)
        diagnostic = json.dumps({"run_id": run, "active": run in self.app.active,
                                 **{key: before.get(key) for key in ("status", "issues", "progress", "reports", "learning")}})
        self.assertTrue(marker.exists(), "Real financial publication did not reach optional learning: " + diagnostic)
        entered = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual("verified", entered["status"])
        self.assert_actual_reports(before)
        self.assertEqual(before["reports"], entered["reports"])
        self.assertIn(run, self.app.active, diagnostic)
        self.assertFalse(before.get("learning"), "Optional learning must remain unfinished before cancellation: " + diagnostic)
        self.assertIn(entered["worker_pid"], {child.pid for child in multiprocessing.active_children()})
        self.app.cancel(run)
        record = fixtures.wait_for(self.app, run, 5)
        self.assert_actual_reports(record)
        self.assertEqual(before["reports"], record["reports"])
        self.assertFalse(record.get("learning"), "Cancellation must stop optional learning before its delayed result is published.")
        self.assertLess(record["elapsed_seconds"], budget)
        self.assertNotIn("timeout", {issue.get("category") for issue in record["issues"]})
        self.assertEqual("verified", self.completion(run)["data"]["status"])
        self.assertNotIn(run, self.app.active)
        self.assertNotIn(entered["worker_pid"], {child.pid for child in multiprocessing.active_children()})

    def test_original_financial_deadline_still_fails_uncompleted_work(self):
        run = self.begin("financial-deadline", 1.5, fixtures.slow_copy_worker)
        record = fixtures.wait_for(self.app, run, 5)
        self.assertEqual("failed", record["status"])
        self.assertIn("timeout", {issue.get("category") for issue in record["issues"]})
        self.assertFalse(record["reports"])
        self.assertEqual("failed", self.completion(run)["data"]["status"])

    def test_delayed_financial_commit_cannot_borrow_the_optional_learning_exception(self):
        # Both processes use the same simulated clock advance, triggered by a
        # real attempted financial write, not by a fixed wall-clock sleep.
        # The watchdog must observe the actually completed late write. A
        # timestamp captured before the write would incorrectly accept it.
        budget, expire = 120, threading.Event()
        (self.app.data_dir / "late-commit-clock").write_text(str(budget + 1), encoding="ascii")
        original_record = self.app.record

        def supervisor_clock():
            offset = budget + 1 if expire.is_set() and threading.current_thread().name == "audit-supervisor" else 0
            return time.monotonic() + offset

        def delayed_observation(identity):
            directory = self.app._run_path(identity)
            entered = directory / "financial-commit-entered"
            if threading.current_thread().name == "audit-supervisor" and expire.is_set() and entered.exists():
                (directory / "financial-commit-release").write_text("observed", encoding="ascii")
                # The optional-learning marker is emitted only after the actual
                # financial record and its completion timestamp are durable.
                marker = directory / "learning-entered.json"
                until = time.monotonic() + 20
                while not marker.exists() and time.monotonic() < until:
                    time.sleep(.025)
            return original_record(identity)

        with patch.object(service, "time", SimpleNamespace(monotonic=supervisor_clock)), \
                patch.object(self.app, "record", side_effect=delayed_observation):
            run = self.begin("late-financial-commit", budget, _late_financial_commit_worker)
            directory = self.app._run_path(run)
            entered = directory / "financial-commit-entered"
            until = time.monotonic() + 90
            while not entered.exists() and run in self.app.active and time.monotonic() < until:
                time.sleep(.025)
            self.assertTrue(entered.exists(), "Real financial publication did not enter the injected write.")
            expire.set()
            record = fixtures.wait_for(self.app, run, 35)
        finished = directory / "financial-commit-finished"
        self.assertTrue(finished.exists(), "The injected late commit must actually occur.")
        self.assertTrue((directory / "learning-entered.json").exists(), "Financial timestamp was not durably recorded.")
        self.assertEqual("verified", finished.read_text(encoding="ascii"))
        self.assertEqual(2, len(record["reports"]))
        self.assertEqual("failed", record["status"])
        self.assertIn("timeout", {issue.get("category") for issue in record["issues"]})
        self.assertEqual("failed", self.completion(run)["data"]["status"])

    def test_current_run_guidance_is_pinned_and_new_audit_respects_disabled_memory(self):
        # This is the explicit retention policy: edits apply to new audits;
        # already captured context remains reproducible for a paused audit.
        memory = self.app.memory
        memory.add_mapping(company="Synthetic Alpha", mapping_kind="field",
                           logical="Net amount", physical="Net Sales")
        template = {"sha256": "a" * 64, "sheets": []}
        inventory = {"sha256": "b" * 64, "tables": [{"columns": ["Net Sales"]}]}
        scope = {"company": "Synthetic Alpha"}
        current, future = self.root / "current-run", self.root / "future-run"
        current.mkdir()
        future.mkdir()
        first = retained_guidance(memory, current, template, inventory, scope, phase="planning")
        self.assertEqual(1, len(first["hints"]))
        memory.configure(enabled=False)
        self.assertEqual(first, retained_guidance(memory, current, template, inventory, scope, phase="planning"))
        next_audit = retained_guidance(memory, future, template, inventory, scope, phase="planning")
        self.assertFalse(next_audit["enabled"])
        self.assertEqual([], next_audit["hints"])

    def test_final_record_ownership_blocks_mutation_and_shutdown_waits_for_parent_collector(self):
        entered, release = threading.Event(), threading.Event()
        shutting_down, shutdown_done = threading.Event(), threading.Event()
        original = self.app.memory.learn_failures

        def delayed(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise TimeoutError("The test did not release its optional collector")
            return original(*args, **kwargs)

        def stop():
            shutting_down.set()
            try:
                self.app.shutdown()
            finally:
                shutdown_done.set()

        stop_thread = None
        with patch.object(self.app.memory, "learn_failures", side_effect=delayed):
            try:
                run = self.begin("parent-learning-shutdown", 30, service._run_process)
                # The rendezvous must allow the audit's existing deadline,
                # including native Windows process startup, plus bounded
                # supervisor cleanup. This does not extend the audit budget;
                # the verified report assertions below still reject a timeout.
                rendezvous = self.app.record(run)["settings"]["run_timeout_seconds"] + 15
                self.assertTrue(entered.wait(rendezvous), "Native financial execution must finish before optional collection begins")
                self.assertIn(run, self.app.active)
                before = self.app.record(run)
                self.assert_actual_reports(before)
                # Financial completion is visible, but the supervisor still
                # owes its final experience/checkpoint write. Releasing this
                # owner early lets correction approval compare two different
                # run records or lets a new invocation overwrite that record.
                self.assertTrue(self.app.dispatch("audit.status", {"run_id": run})["invocation_active"])
                with self.assertRaisesRegex(ValueError, "current audit"):
                    self.app.dispatch("corrections.approve", {"id": "synthetic", "confirmed": True})
                with self.assertRaisesRegex(ValueError, "active"):
                    self.app.resume(run)
                with self.assertRaisesRegex(ValueError, "current audit"):
                    self.app.dispatch("settings.save", {"settings": self.app.store.get()})
                supervisors = list(self.app.supervisors)
                self.assertTrue(supervisors)
                self.assertTrue(all(thread.is_alive() for thread in supervisors))

                stop_thread = threading.Thread(target=stop, name="test-application-shutdown")
                stop_thread.start()
                self.assertTrue(shutting_down.wait(2))
                self.assertFalse(shutdown_done.wait(.2),
                                 "Shutdown must retain the collector until the final record has settled")
                release.set()
                stop_thread.join(8)
                self.assertTrue(shutdown_done.is_set(), "Shutdown must finish after optional collection settles")
                self.assertFalse(stop_thread.is_alive())
                self.assertTrue(all(not thread.is_alive() for thread in supervisors))
                self.assertEqual(set(), self.app.supervisors)
                self.assertEqual({}, self.app.active)
                after = self.app.record(run)
                self.assertEqual(before["status"], after["status"])
                self.assertEqual(before["reports"], after["reports"])
                self.assertEqual(before["issues"], after["issues"])
                self.assertIn("experience_learning", after)
            finally:
                release.set()
                if stop_thread is not None:
                    stop_thread.join(10)


if __name__ == "__main__":
    unittest.main()
