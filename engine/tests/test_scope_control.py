"""Stop one unit during real spawned execution and exercise persistent resume."""
import tempfile
import threading
import unittest
from pathlib import Path

from getittaxed import audit_scopes
from getittaxed.config import atomic_json
from getittaxed.ledger import Ledger
from getittaxed.scheduler import run_tasks
from getittaxed.service import Application
from test_core import plan, task, do_work, check_work


class ScopeControl(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Application(temp.name, recover=False)
        self.addCleanup(self.app.shutdown)
        self.run_id = "d" * 32
        self.directory = self.app._run_path(self.run_id)
        self.scopes = [{"company": "C", "branch": b} for b in ["A", "B"]]
        self.plan = plan(task("accepted", 1), task("slow", 2, ["accepted"], sleep=.6),
                         task("child", 3, ["slow"]), task("independent", 4))
        self.view = {"run_id": self.run_id}
        atomic_json(self.directory / "run.json", {"status": "running"})
        self.app.active[self.run_id] = (threading.Event(), None)
        self.addCleanup(self.app.active.clear)
        self.publish()

    def publish(self):
        self.token = audit_scopes.publish(self.directory, self.scopes, self.plan)
        self.request = {**self.view, "invocation": self.token, "index": 0}

    def execute(self, index, stop_after_start=False):
        def read():
            if stop_after_start and any(e["kind"] == "attempt.started" and e["task_id"] == "slow"
                                        for e in self.app.ledger.events(self.run_id)):
                self.app.dispatch("audit.cancel_scope", dict(self.request, task_id="slow"))
            return audit_scopes.read(self.directory, self.token, index)
        return run_tasks(Ledger(self.app.ledger.path), self.run_id, self.plan,
                         {"scope": self.scopes[index], "inventory": {"sha256": "b" * 64},
                          "settings": {"max_workers": 2}, "run_dir": str(self.directory)},
                         branch_key=str(index), execute_task=do_work, verify_task=check_work,
                         scope_requests=read)

    def test_running_task_stops_dependents_and_resume_preserves_verified_receipts(self):
        initial = self.execute(0, True)
        self.assertEqual({"slow": "cancelled", "child": "dependency_blocked"},
                         {x["task_id"]: x["category"] for x in initial["issues"]})
        self.assertEqual(set(initial["results"]), {"accepted", "independent"})
        self.assertEqual(initial["attempts"]["child"], 0)
        self.publish()
        resumed = self.execute(0)
        self.assertEqual(resumed["status"], "verified")
        self.assertEqual(resumed["attempts"], {"accepted": 1, "slow": 2, "child": 1, "independent": 1})
        self.assertEqual(resumed["results"]["accepted"], initial["results"]["accepted"])

    def test_whole_branch_without_claim_leaves_sibling_intact(self):
        self.assertTrue(self.app.dispatch("audit.cancel_scope", self.request)["cancellation_requested"])
        cancelled = self.execute(0)
        self.assertEqual({i["category"] for i in cancelled["issues"]}, {"cancelled"})
        self.assertEqual(set(cancelled["attempts"].values()), {0})
        self.assertEqual(self.execute(1)["status"], "verified")

    def test_stale_selection_invalid_identity_or_unknown_task_cannot_cancel_other_work(self):
        self.assertEqual(len(self.app.dispatch("audit.scopes", self.view)["branches"]), 2)
        old = self.request
        self.publish()
        for request in [old, dict(self.request, index=True), dict(self.request, index=-1),
                        dict(self.request, task_id=None), dict(self.request, task_id="bogus"),
                        dict(self.request, invocation="../../target")]:
            with self.assertRaises(ValueError):
                self.app.dispatch("audit.cancel_scope", request)
        self.assertEqual(audit_scopes.read(self.directory, self.token, 0), (False, set()))
        self.app.active.clear()
        self.assertIsNone(self.app.dispatch("audit.scopes", self.view)["invocation"])
        with self.assertRaises(ValueError):
            self.app.dispatch("audit.cancel_scope", self.request)
