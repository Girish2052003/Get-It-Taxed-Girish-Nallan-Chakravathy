"""Authorization regressions use an isolated desktop, no real accounts or network."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from getittaxed.control_service import Control
from getittaxed.mcp_workspace import ToolError
from getittaxed.service import Application


class ControlAuthorization(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        (root / "source").mkdir()
        self.app = Application(root / "state")
        self.addCleanup(self.app.shutdown)
        self.paths = {"template_path": str(root / "example.xlsx"), "source_path": str(root / "source"),
                      "output_dir": str(root / "output")}
        self.grant = {**self.paths, "confirmed": True, "full_control": True, "share_results": True}
        self.active = True
        self.prompts = []
        self.control = self.client()

    def client(self):
        return Control(self.app, self.grant, lambda: self.active,
                       lambda op, args: self.prompts.append(op.name) or False)

    def call(self, operation, *, write=False, **params):
        result = self.control.call("execute" if write else "query", {"operation": operation, "parameters": params})
        if "json_text" not in result:
            return result
        parts = [result["json_text"]]
        while result["next_offset"] is not None:
            result = self.control.call("fragment", {"receipt": result["receipt"], "offset": result["next_offset"]})
            parts.append(result["json_text"])
        return json.loads("".join(parts))

    def start(self):
        # A real checkpoint, but no audit worker is launched.
        with patch.object(self.app, "_launch"):
            return self.call("audit.start", write=True, execution_mode="deterministic", **self.paths)["run_id"]

    def test_explicit_blank_paths_never_select_the_process_directory(self):
        with patch.object(self.app, "dispatch") as dispatch:
            for params in ({"source_path": ""}, {"output_dir": ""}, {"template_path": ""},
                           {"extra_source_paths": [""]}, {"plan_path": ""}):
                with self.subTest(field=next(iter(params))), self.assertRaises(ToolError):
                    self.call("audit.start", write=True, **{**self.paths, **params})
            with self.assertRaises(ToolError):
                self.call("workspace.discover", directory="")
            dispatch.assert_not_called()
        self.assertEqual(self.call("files.list", root="source", relative_path="")["items"], [])
        self.assertEqual(self.app.record(self.start())["source_path"], self.paths["source_path"])
        self.assertEqual(self.prompts, [])

    def test_new_account_cannot_read_or_act_on_another_accounts_checkpoint(self):
        previous = self.start()
        self.app.dispatch("intelligence.configure", {"config": {"user_id": "second"}})
        self.control = self.client()  # A fresh connection approved for this account.
        current = self.start()
        self.assertEqual([r["run_id"] for r in self.call("history.list")["runs"]], [current])
        self.assertEqual(self.call("audit.status", run_id=current)["run_id"], current)
        with patch.object(self.app, "dispatch") as dispatch:
            for name in ("audit.status", "run.details", "control.explain", "audit.workbooks", "audit.configuration"):
                with self.subTest(name=name), self.assertRaises(ToolError):
                    self.call(name, run_id=previous)
            for name, params in (
                    ("audit.resume", {"run_id": previous}),
                    ("history.delete", {"run_id": previous, "confirmed": True}),
                    ("history.clear", {"run_ids": [current, previous], "confirmed": True}),
                    ("corrections.approve", {"id": "test", "verified_run_id": previous, "confirmed": True}),
                    ("workspace.run", {"run_id": previous, "prompt": "Review unresolved items"})):
                with self.subTest(name=name), self.assertRaises(ToolError):
                    self.call(name, write=True, **params)
            dispatch.assert_not_called()
        self.assertEqual(self.prompts, [])

    def test_unknown_ownership_is_not_inferred_from_the_current_identity(self):
        run = self.start()
        self.app._update(run, intelligence_namespace_available=False)
        self.assertEqual(self.call("history.list")["runs"], [])
        with self.assertRaises(ToolError):
            self.call("audit.status", run_id=run)

    def test_revocation_while_waiting_for_the_desktop_lock_blocks_the_change(self):
        old = self.call("appearance")["effective"]["font_size"]
        queued = threading.Event()
        lock = self.app.lock

        class ObservedLock:
            def __enter__(self):
                queued.set()
                return lock.__enter__()

            def __exit__(self, *exc):
                return lock.__exit__(*exc)

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(self.app, "lock", ObservedLock()):
            with lock:
                work = pool.submit(self.call, "appearance", write=True, values={"font_size": 21})
                self.assertTrue(queued.wait(5))
                self.active = False
            with self.assertRaisesRegex(ToolError, "withdrew"):
                work.result(timeout=5)
        self.assertEqual(self.app.dispatch("workspace.settings", {})["effective"]["font_size"], old)
        self.assertEqual(self.control._history()[-1]["event"], "failed_or_denied")

    def test_admission_does_not_hold_the_desktop_lock_during_a_slow_operation(self):
        started, done = threading.Event(), threading.Event()

        def fake_dispatch(method, params):
            started.set()
            self.assertTrue(done.wait(5))
            return {"available": False}

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(self.app, "dispatch", fake_dispatch):
            work = pool.submit(self.call, "updates.check")
            try:
                self.assertTrue(started.wait(5))
                self.assertTrue(self.app.lock.acquire(timeout=2))
                self.app.lock.release()
            finally:
                done.set()
            self.assertFalse(work.result(timeout=5)["available"])

    def test_routing_change_releases_supervisor_and_keeps_captured_limits(self):
        run = self.start()
        captured = self.app.record(run)["settings"]
        self.app.dispatch("settings.save", {"settings": {**self.app.store.get(), "task_timeout_seconds": 55}})
        self.control.confirm = lambda op, args: True
        cancelled, finished = threading.Event(), threading.Event()

        def finish_supervisor():
            if cancelled.wait(5) and self.app.lock.acquire(timeout=2):
                try:
                    self.app.active.pop(run)
                    finished.set()
                finally:
                    self.app.lock.release()

        worker = threading.Thread(target=finish_supervisor)
        with patch.dict(self.app.active, {run: (cancelled, worker)}), patch.object(self.app, "_launch") as launch:
            worker.start()
            try:
                result = self.call("audit.reconfigure", write=True, run_id=run, settings={"roles": {}})
            finally:
                cancelled.set()
                worker.join(timeout=5)
            self.assertTrue(finished.is_set())
            self.assertTrue(result["resumed"])
            launch.assert_called_once_with(run)
        updated = self.app.record(run)["settings"]
        self.assertEqual(updated["task_timeout_seconds"], captured["task_timeout_seconds"])
        self.assertEqual(updated["updates"], captured["updates"])
        self.assertEqual(self.app.store.get()["task_timeout_seconds"], 55)

    def test_routing_revalidates_approval_inside_the_service_lock(self):
        run = self.start()
        self.app._update(run, status="interrupted")
        self.control.confirm = lambda op, args: True
        original = self.app.dispatch

        def revoke_before_admission(method, params):
            self.active = False
            return original(method, params)

        with patch.object(self.app, "dispatch", revoke_before_admission), patch.object(self.app, "_launch") as launch:
            with self.assertRaisesRegex(ToolError, "withdrew"):
                self.call("audit.reconfigure", write=True, run_id=run, settings={"roles": {}})
            launch.assert_not_called()
        self.assertEqual(self.app.record(run)["configuration_revisions"], [])

    def test_learning_retention_and_nested_consent_need_a_local_decision(self):
        values = {"remember_history": True}
        self.assertIn("preview", self.call("workspace.save", write=True, preview=True, values=values))
        self.assertEqual(self.prompts, [])
        for operation, params in (("workspace.save", {"values": values}),
                                  ("memory.configure", {"auto_learn": True}),
                                  ("intelligence.compact", {})):
            with self.subTest(operation=operation), self.assertRaisesRegex(ToolError, "confirmation"):
                self.call(operation, write=True, **params)
        self.assertEqual(self.prompts, ["workspace.save", "memory.configure", "intelligence.compact"])
        with self.assertRaises(ToolError):
            self.call("workspace.save", write=True, preview=True, shared_settings={
                "subsystem": "aicl", "values": {"api_key": "synthetic"}})
        self.assertNotIn("synthetic", str(self.control._history()))
