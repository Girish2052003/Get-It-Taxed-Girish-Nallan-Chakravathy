"""Deterministic public completion boundaries using actual OS operation locks."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from getittaxed.intelligence.alia.lifecycle import Coordination, FileLock, OwnershipBusy
from getittaxed.local_models import LocalModelError, LocalModelManager, ProvisioningCancelled, _OperationLock


class LocalModelCompletionOwnership(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manager = LocalModelManager(self.root, lambda: {"network_mode": "offline", "profiles": []})
        self.addCleanup(self.manager.close)

    @contextmanager
    def closing_operation(self, outcome):
        entered, release = threading.Event(), threading.Event()
        locks = []

        def acquire():
            lock = FileLock(self.manager.job_lock_path).acquire()
            close = lock.close

            def paused_close():
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("The controlled close barrier was not released.")
                close()

            lock.close = paused_close
            locks.append(lock)
            return lock

        operation = (lambda _params: {"fixture": True}) if outcome == "completed" else (
            lambda _params: self.raise_outcome(outcome))
        with patch.object(self.manager, "_operation_lock", side_effect=acquire), \
                patch.object(self.manager, "_pull", side_effect=operation):
            self.manager.dispatch("models.local.pull", {"model": "synthetic"})
            worker = self.manager.thread
            try:
                self.assertTrue(entered.wait(5), "The actual operation lock must reach close.")
                yield worker, locks[0]
            finally:
                release.set()
                worker.join(5)
                self.assertFalse(worker.is_alive(), "The controlled worker must finish.")

    @staticmethod
    def raise_outcome(outcome):
        if outcome == "cancelled":
            raise ProvisioningCancelled("Synthetic cancellation.")
        raise LocalModelError("Synthetic operation failure.")

    def check_terminal_boundary(self, outcome):
        with self.closing_operation(outcome):
            with self.assertRaises(OwnershipBusy):
                FileLock(self.manager.job_lock_path).acquire()
            self.assertTrue(self.manager.is_busy)
            observed = self.manager.status(probe=False)["job"]
            self.assertEqual("running", observed["state"],
                             "Public terminal status must wait for actual ownership release.")
            attached = LocalModelManager(self.root, self.manager.settings_getter)
            self.addCleanup(attached.close)
            self.assertEqual("running", attached.status(probe=False)["job"]["state"],
                             "An attached manager must observe the same unfinished ownership.")
        self.assertFalse(self.manager.is_busy)
        self.assertEqual(outcome, self.manager.status(probe=False)["job"]["state"])

    def test_completed_status_waits_for_actual_operation_close(self):
        self.check_terminal_boundary("completed")

    def test_failed_status_waits_for_actual_operation_close(self):
        self.check_terminal_boundary("failed")

    def test_cancelled_status_waits_for_actual_operation_close(self):
        self.check_terminal_boundary("cancelled")

    def test_terminal_operation_does_not_wait_for_retired_thread_unwind(self):
        finished, unwind = threading.Event(), threading.Event()
        next_entered, next_release = threading.Event(), threading.Event()
        original = self.manager._run_job

        def retired_tail(*args):
            original(*args)
            if not finished.is_set():
                finished.set()
                if not unwind.wait(5):
                    raise RuntimeError("The controlled thread tail was not released.")

        def next_operation(_params):
            next_entered.set()
            if not next_release.wait(5):
                raise RuntimeError("The next controlled operation was not released.")
            return {"next": True}

        with patch.object(self.manager, "_run_job", side_effect=retired_tail), \
                patch.object(self.manager, "_pull", return_value={"fixture": True}):
            self.manager.dispatch("models.local.pull", {"model": "synthetic"})
            worker = self.manager.thread
            try:
                self.assertTrue(finished.wait(5))
                self.assertTrue(worker.is_alive(), "The controlled thread tail must still exist.")
                self.assertEqual("completed", self.manager.status(probe=False)["job"]["state"])
                self.assertFalse(self.manager.is_busy,
                                 "Retired thread bookkeeping cannot reject the next operation.")
                with FileLock(self.manager.job_lock_path):
                    pass
                profile = {"id": "local", "managed_local": True, "protocol": "ollama", "model": "synthetic",
                           "base_url": self.manager.state["endpoint"]}
                with patch.object(self.manager, "_start"), \
                        patch.object(self.manager, "_http", return_value={"models": [{"name": "synthetic"}]}):
                    self.assertTrue(self.manager.ensure_for_settings({"profiles": [profile], "roles": {"planner": "local"}})["ready"])
                with patch.object(self.manager, "_pull", side_effect=next_operation):
                    following = self.manager.dispatch("models.local.pull", {"model": "next"})
                    next_worker = self.manager.thread
                    try:
                        self.assertTrue(next_entered.wait(5))
                        unwind.set()
                        worker.join(5)
                        self.assertFalse(worker.is_alive())
                        self.assertTrue(self.manager.is_busy)
                        observed = self.manager.status(probe=False)["job"]
                        self.assertEqual((following["job_id"], "running"), (observed["id"], observed["state"]))
                        with self.assertRaises(OwnershipBusy):
                            FileLock(self.manager.job_lock_path).acquire()
                    finally:
                        next_release.set()
                        next_worker.join(5)
                        self.assertFalse(next_worker.is_alive())
            finally:
                unwind.set()
                worker.join(5)
                self.assertFalse(worker.is_alive())

    def test_status_observer_drains_without_rejecting_real_writer(self):
        self.manager.state["job"] = {"id": "previous", "state": "completed"}
        self.manager._save()
        attached = LocalModelManager(self.root, self.manager.settings_getter)
        self.addCleanup(attached.close)
        observed, release, waiting = threading.Event(), threading.Event(), threading.Event()
        observer = FileLock(self.manager.job_lock_path)
        acquire = observer.acquire

        def paused_observer():
            acquire()
            observed.set()
            if not release.wait(5):
                raise RuntimeError("The status observer was not released.")
            return observer

        observer.acquire = paused_observer
        writer = _OperationLock(self.manager.job_lock_path)
        acquire_operation = writer.operation.acquire

        def waiting_writer():
            waiting.set()
            return acquire_operation()

        writer.operation.acquire = waiting_writer
        outcomes = {}

        def read_status():
            try:
                outcomes["status"] = self.manager.status(probe=False)
            except BaseException as exc:
                outcomes["reader_error"] = exc

        def start_writer():
            try:
                outcomes["writer"] = attached.dispatch("models.local.pull", {"model": "synthetic"})
            except BaseException as exc:
                outcomes["writer_error"] = exc

        with patch.object(self.manager, "_operation_observer", return_value=observer), \
                patch.object(attached, "_operation_lock", side_effect=writer.acquire), \
                patch.object(attached, "_pull", side_effect=lambda _p: {"observer_released": observer.released}):
            reader = threading.Thread(target=read_status)
            starter = threading.Thread(target=start_writer)
            reader.start()
            try:
                self.assertTrue(observed.wait(5))
                starter.start()
                self.assertTrue(waiting.wait(5))
                self.assertNotIn("writer", outcomes)
                self.assertNotIn("writer_error", outcomes)
            finally:
                release.set()
                reader.join(5)
                if starter.ident is not None:
                    starter.join(5)
                if attached.thread is not None:
                    attached.thread.join(5)
            self.assertFalse(reader.is_alive())
            self.assertFalse(starter.is_alive())
            self.assertNotIn("reader_error", outcomes)
            self.assertNotIn("writer_error", outcomes)
            self.assertEqual("completed", attached.status(probe=False)["job"]["state"])
            self.assertTrue(attached.state["job"]["result"]["observer_released"])

    def test_competing_writer_never_enters_the_observer_wait(self):
        with _OperationLock(self.manager.job_lock_path):
            competing = _OperationLock(self.manager.job_lock_path)
            with patch.object(competing.operation, "acquire") as operation:
                with self.assertRaises(OwnershipBusy):
                    competing.acquire()
                operation.assert_not_called()

    def test_foreground_release_failure_keeps_operation_guard_and_public_running(self):
        coordination = Coordination(self.root)
        lease = coordination.foreground("maintenance")
        release_foreground = lease.close
        self.manager.ownership_factory = lambda: lease
        try:
            with patch.object(lease, "close", side_effect=OSError("secret cleanup details")), \
                    patch.object(self.manager, "_pull", return_value={"fixture": True}):
                self.manager.dispatch("models.local.pull", {"model": "synthetic"})
                self.manager.thread.join(5)
            self.assertFalse(self.manager.thread.is_alive())
            self.assertTrue(self.manager.is_busy)
            self.assertFalse(lease.released)
            self.assertFalse(self.manager._job_lock.released)
            self.assertEqual("running", self.manager.status(probe=False)["job"]["state"])
            self.assertNotIn("secret cleanup details", json.dumps(self.manager.status(probe=False)))
            attached = LocalModelManager(self.root, self.manager.settings_getter)
            self.addCleanup(attached.close)
            foreign_job = attached.status(probe=False)["job"]
            self.assertEqual("running", foreign_job["state"])
            self.assertEqual("OSError", foreign_job["cleanup_error_type"])
            self.assertIn("Restart", foreign_job["progress"]["message"])
            with self.assertRaisesRegex(LocalModelError, "Finish local model provisioning"):
                self.manager.ensure_for_settings({"profiles": [{"id": "local", "managed_local": True,
                    "protocol": "ollama", "model": "synthetic", "base_url": self.manager.state["endpoint"]}],
                    "roles": {"planner": "local"}})
            with self.assertRaises(OwnershipBusy):
                coordination.foreground("audit")
        finally:
            release_foreground()
            if self.manager._job_lock is not None:
                self.manager._job_lock.close()

    def test_released_foreground_notification_error_preserves_operation_outcome(self):
        for outcome in ("completed", "failed"):
            with self.subTest(outcome=outcome):
                lease = Coordination(self.root).foreground("maintenance")
                close = lease.close
                self.manager.ownership_factory = lambda: lease

                def released_error():
                    close()
                    raise RuntimeError("secret notification details")

                operation = (lambda _p: {"fixture": True}) if outcome == "completed" else (
                    lambda _p: self.raise_outcome(outcome))
                with patch.object(lease, "close", side_effect=released_error), \
                        patch.object(self.manager, "_pull", side_effect=operation):
                    self.manager.dispatch("models.local.pull", {"model": "synthetic"})
                    self.manager.thread.join(5)
                self.assertFalse(self.manager.thread.is_alive())
                self.assertTrue(lease.released)
                self.assertFalse(self.manager.is_busy)
                result = self.manager.status(probe=False)
                self.assertEqual(outcome, result["job"]["state"])
                self.assertEqual("RuntimeError", result["job"]["cleanup_error_type"])
                self.assertEqual("RuntimeError", json.loads(self.manager.path.read_text())["job"]["cleanup_error_type"])
                if outcome == "failed":
                    self.assertEqual("LocalModelError", result["job"]["error_type"])
                self.assertNotIn("secret notification details", json.dumps(result))
                with _OperationLock(self.manager.job_lock_path):
                    pass

    def test_late_released_cleanup_error_cannot_overwrite_a_newer_managers_job(self):
        guard = _OperationLock(self.manager.job_lock_path)
        close = guard.close
        replacement = LocalModelManager(self.root, self.manager.settings_getter)
        self.addCleanup(replacement.close)
        expected = {}

        def close_then_replace():
            close()
            with replacement._operation_lock():
                replacement._reload()
                replacement.state["job"] = {"id": "newer-owner", "state": "completed", "result": {"new": True}}
                replacement._save()
                expected["registry"] = replacement.path.read_bytes()
            raise RuntimeError("secret late notification details")

        with patch.object(self.manager, "_operation_lock", side_effect=guard.acquire), \
                patch.object(guard, "close", side_effect=close_then_replace), \
                patch.object(self.manager, "_pull", return_value={"fixture": True}):
            self.manager.dispatch("models.local.pull", {"model": "synthetic"})
            self.manager.thread.join(5)
        self.assertFalse(self.manager.thread.is_alive())
        self.assertFalse(self.manager.is_busy)
        self.assertEqual(expected["registry"], self.manager.path.read_bytes())
        current = self.manager.status(probe=False)["job"]
        self.assertEqual("newer-owner", current["id"])
        self.assertNotIn("cleanup_error_type", current)
        self.assertNotIn("secret late notification details", json.dumps(current))

    def test_uncertain_writer_release_retains_observed_operation_guard(self):
        guard = _OperationLock(self.manager.job_lock_path)
        close_owner = guard.owner.close
        try:
            with patch.object(self.manager, "_operation_lock", side_effect=guard.acquire), \
                    patch.object(guard.owner, "close", side_effect=OSError("secret owner details")), \
                    patch.object(self.manager, "_pull", return_value={"fixture": True}):
                self.manager.dispatch("models.local.pull", {"model": "synthetic"})
                self.manager.thread.join(5)
            self.assertFalse(self.manager.thread.is_alive())
            self.assertFalse(guard.owner.released)
            self.assertFalse(guard.operation.released)
            self.assertTrue(self.manager.is_busy)
            self.assertEqual("running", self.manager.status(probe=False)["job"]["state"])
            with self.assertRaises(OwnershipBusy):
                FileLock(self.manager.job_lock_path).acquire()
        finally:
            close_owner()
            guard.operation.close()

    def test_uncertain_descriptor_close_does_not_retire_or_retry_raw_handle(self):
        guard = _OperationLock(self.manager.job_lock_path)
        original_close = os.close
        affected = []

        def uncertain_close(descriptor):
            if descriptor == guard.operation.descriptor or affected and descriptor == affected[0]:
                affected.append(descriptor)
                raise OSError("secret uncertain descriptor details")
            return original_close(descriptor)

        def operation(_params):
            # FileLock clears its descriptor before calling os.close. Capture
            # the real owned descriptor while the operation still has it.
            affected.append(guard.operation.descriptor)
            return {"fixture": True}

        try:
            with patch.object(self.manager, "_operation_lock", side_effect=guard.acquire), \
                    patch.object(self.manager, "_pull", side_effect=operation), \
                    patch("getittaxed.intelligence.alia.lifecycle.os.close", side_effect=uncertain_close):
                self.manager.dispatch("models.local.pull", {"model": "synthetic"})
                self.manager.thread.join(5)
                self.assertFalse(self.manager.thread.is_alive())
                self.assertIsNone(guard.operation.descriptor)
                self.assertFalse(guard.operation.released)
                self.assertTrue(self.manager.is_busy)
                self.assertEqual("running", self.manager.status(probe=False)["job"]["state"])
                guard.close()
                self.assertEqual(2, len(affected), "The uncertain descriptor must not be closed again.")
        finally:
            if affected:
                original_close(affected[0])

    def test_owned_reload_keeps_a_previous_managers_new_runtime_state(self):
        attached = LocalModelManager(self.root, self.manager.settings_getter)
        self.addCleanup(attached.close)
        self.manager.state["imports"] = [{"model": "retained-current-model", "files": []}]
        with patch.object(self.manager, "_pull", return_value={"first": True}):
            self.manager.dispatch("models.local.pull", {"model": "synthetic"})
            self.manager.thread.join(5)
        with patch.object(attached, "_pull", side_effect=lambda _p: {"observed": list(attached.state["imports"])}):
            attached.dispatch("models.local.pull", {"model": "next"})
            attached.thread.join(5)
        self.assertEqual(self.manager.state["imports"], attached.state["job"]["result"]["observed"])
        self.assertEqual(self.manager.state["imports"], attached.status(probe=False)["imports"])


if __name__ == "__main__":
    unittest.main()
