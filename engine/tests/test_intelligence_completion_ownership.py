"""An audit stays occupied until its real foreground lease has been released."""
import copy
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.intelligence.alia.lifecycle import Coordination
from getittaxed.service import Application


class IntelligenceCompletionOwnershipTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = Application(self.root, lambda _event: None)
        self.addCleanup(self.app.shutdown)
        self.coordination = Coordination(self.root)
        self.run_id = "d" * 32
        directory = self.root / "runs" / self.run_id
        directory.mkdir(parents=True)
        # This is a settled-record boundary fixture, not financial acceptance.
        atomic_json(directory / "run.json", {"run_id": self.run_id,
            "status": "verified", "settings": copy.deepcopy(DEFAULTS),
            "summary": {}, "reports": [], "issues": []})

    def launch_at_release(self, *, checkpoint_failure=False, close_failure=None):
        entered, release = threading.Event(), threading.Event()
        captured = {}

        def reserve(kind="maintenance"):
            lease = self.coordination.foreground(kind)
            if kind != "audit":
                return lease
            captured["lease"] = lease
            original_close = lease.close

            def cleanup():
                self.coordination._wake = lambda: None
                original_close()
            self.addCleanup(cleanup)

            def paused_close():
                captured["thread"] = threading.current_thread()
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("The test did not release its lease boundary")
                if close_failure == "before_release":
                    raise OSError("Synthetic private cleanup detail")
                if close_failure == "after_release":
                    def failed_wake():
                        raise OSError("Synthetic private cleanup detail")
                    self.coordination._wake = failed_wake
                return original_close()

            lease.close = paused_close
            return lease

        def settled(*_args):
            if checkpoint_failure:
                raise OSError("Synthetic private checkpoint detail")

        foreground = patch.object(self.app, "_foreground", side_effect=reserve)
        invocation = patch.object(self.app, "_supervise_invocation", side_effect=settled)
        foreground.start(); self.addCleanup(foreground.stop)
        invocation.start(); self.addCleanup(invocation.stop)
        self.app._launch(self.run_id)

        def finish():
            release.set()
            thread = captured.get("thread")
            if thread is not None:
                thread.join(5)
            # A deliberately failed release remains occupied until shutdown;
            # the fixture releases the real lease before retiring its context.
            if close_failure == "before_release":
                with self.app.lock:
                    self.app.active.pop(self.run_id, None)
                    self.app.foreground_leases.pop(self.run_id, None)
        self.addCleanup(finish)
        self.assertTrue(entered.wait(5), "The supervisor did not reach lease release")
        return captured, release

    def observe_occupied(self, captured, *, interrupted=False):
        observed, done = {}, threading.Event()

        def inspect():
            try:
                observed["status"] = self.app.dispatch("audit.status", {"run_id": self.run_id})
                observed["configuration"] = self.app.dispatch("audit.configuration", {"run_id": self.run_id})
                try:
                    self.app.dispatch("intelligence.configure", {"config": {"max_algorithms": 2}})
                except Exception as error:
                    observed["mutation_error"] = error
            except Exception as error:
                observed["read_error"] = error
            finally:
                done.set()

        reader = threading.Thread(target=inspect, name="completion-status-observer")
        reader.start()
        self.addCleanup(reader.join, 5)
        self.assertTrue(done.wait(2), "Resource release held the application lock and blocked status")
        self.assertNotIn("read_error", observed)
        self.assertTrue(observed["status"]["invocation_active"])
        self.assertTrue(observed["configuration"]["invocation_active"])
        self.assertEqual("interrupted" if interrupted else "verified", observed["status"]["status"])
        error = observed.get("mutation_error")
        self.assertIsInstance(error, ValueError)
        self.assertIn("current audit", str(error))
        self.assertTrue(self.coordination.foreground_pending())
        self.assertIs(captured["lease"], self.app.foreground_leases[self.run_id])
        self.assertIn(captured["thread"], self.app.supervisors)

    def finish_and_assert_idle(self, captured, release, *, interrupted=False):
        release.set()
        captured["thread"].join(5)
        self.assertFalse(captured["thread"].is_alive())
        status = self.app.dispatch("audit.status", {"run_id": self.run_id})
        self.assertFalse(status["invocation_active"])
        self.assertEqual("interrupted" if interrupted else "verified", status["status"])
        self.assertFalse(self.coordination.foreground_pending())
        self.assertNotIn(self.run_id, self.app.foreground_leases)
        self.assertNotIn(captured["thread"], self.app.supervisors)
        self.app.dispatch("intelligence.configure", {"config": {"max_algorithms": 2}})
        self.assertEqual(2, self.app.intelligence.config()["max_algorithms"])

    def test_terminal_audit_stays_occupied_until_actual_foreground_release(self):
        captured, release = self.launch_at_release()
        self.observe_occupied(captured)
        self.finish_and_assert_idle(captured, release)

    def test_checkpoint_failure_keeps_recovery_error_and_releases_owned_resources(self):
        captured, release = self.launch_at_release(checkpoint_failure=True)
        self.observe_occupied(captured, interrupted=True)
        self.finish_and_assert_idle(captured, release, interrupted=True)
        status = self.app.dispatch("audit.status", {"run_id": self.run_id})
        self.assertIn("final audit checkpoint", status["checkpoint_error"])
        self.assertNotIn("Synthetic private", status["checkpoint_error"])
        with self.assertRaisesRegex(ValueError, "restart"):
            self.app.resume(self.run_id)

    def test_failed_notification_after_release_retires_owner_with_safe_recovery_error(self):
        captured, release = self.launch_at_release(close_failure="after_release")
        self.observe_occupied(captured)
        release.set()
        captured["thread"].join(5)
        self.assertFalse(captured["thread"].is_alive())
        self.coordination._wake = lambda: None
        self.finish_and_assert_idle(captured, release, interrupted=True)
        error = self.app.dispatch("audit.status", {"run_id": self.run_id})["checkpoint_error"]
        self.assertIn("restart", error.lower())
        self.assertNotIn("Synthetic private", error)

    def test_failed_release_retains_ownership_and_blocks_new_mutation(self):
        captured, release = self.launch_at_release(close_failure="before_release")
        release.set()
        captured["thread"].join(5)
        self.assertFalse(captured["thread"].is_alive())
        status = self.app.dispatch("audit.status", {"run_id": self.run_id})
        self.assertTrue(status["invocation_active"])
        self.assertEqual("interrupted", status["status"])
        self.assertIn("restart", status["checkpoint_error"].lower())
        self.assertNotIn("Synthetic private", status["checkpoint_error"])
        self.assertTrue(self.coordination.foreground_pending())
        with self.assertRaisesRegex(ValueError, "current audit"):
            self.app.dispatch("intelligence.configure", {"config": {"max_algorithms": 2}})

    def test_retiring_supervisor_cannot_remove_another_registered_owner(self):
        captured, release = self.launch_at_release()
        replacement = (threading.Event(), threading.Thread(target=lambda: None))
        replacement_lease = object()
        with self.app.lock:
            self.app.active[self.run_id] = replacement
            self.app.foreground_leases[self.run_id] = replacement_lease
        try:
            release.set()
            captured["thread"].join(5)
            self.assertFalse(captured["thread"].is_alive())
            self.assertIs(replacement, self.app.active[self.run_id])
            self.assertIs(replacement_lease, self.app.foreground_leases[self.run_id])
            self.assertNotIn(captured["thread"], self.app.supervisors)
        finally:
            with self.app.lock:
                self.app.active.pop(self.run_id, None)
                self.app.foreground_leases.pop(self.run_id, None)

    def test_unregistered_supervisor_cannot_close_another_owners_real_lease(self):
        replacement = (threading.Event(), threading.Thread(target=lambda: None))
        lease = self.coordination.foreground("audit")
        self.app.active[self.run_id] = replacement
        self.app.foreground_leases[self.run_id] = lease
        try:
            with patch.object(self.app, "_supervise_invocation", return_value=None):
                self.app._supervise(self.run_id, threading.Event())
            self.assertIs(replacement, self.app.active[self.run_id])
            self.assertIs(lease, self.app.foreground_leases[self.run_id])
            self.assertFalse(lease.released)
            self.assertTrue(self.coordination.foreground_pending())
            self.assertTrue(self.app.dispatch("audit.status", {"run_id": self.run_id})["invocation_active"])
        finally:
            lease.close()
            with self.app.lock:
                self.app.active.pop(self.run_id, None)
                self.app.foreground_leases.pop(self.run_id, None)


if __name__ == "__main__":
    unittest.main()
