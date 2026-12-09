"""Atomic state survives bounded Windows sharing conflicts without lost ownership."""
import ctypes
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from getittaxed.config import _replace_with_retry, atomic_json
from getittaxed.service import Application


def sharing_failure():
    error = PermissionError("Synthetic Windows sharing conflict")
    error.winerror = 32
    return error


class AtomicStateTests(unittest.TestCase):
    def test_transient_sharing_retains_old_complete_json_until_atomic_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            atomic_json(path, {"generation": "old", "attempts": 4})
            replace = os.replace
            observations = []
            def briefly_locked(source, destination):
                observations.append(json.loads(path.read_text()))
                if len(observations) < 3:
                    raise sharing_failure()
                replace(source, destination)
            with patch("getittaxed.config.os.replace", side_effect=briefly_locked):
                atomic_json(path, {"generation": "new", "attempts": 4})
            self.assertEqual(observations, [{"generation": "old", "attempts": 4}] * 3)
            self.assertEqual(json.loads(path.read_text()), {"generation": "new", "attempts": 4})
            self.assertFalse(list(path.parent.glob(".writing-*")))

    def test_persistent_sharing_failure_is_bounded_and_unrelated_permission_is_not_retried(self):
        for failure, expected_calls in ((sharing_failure(), None), (PermissionError("Permission denied"), 1)):
            with self.subTest(failure=str(failure)), patch("getittaxed.config.os.replace", side_effect=failure) as replace:
                started = time.monotonic()
                with self.assertRaises(PermissionError):
                    _replace_with_retry("unchanged", "unchanged", seconds=.025)
                self.assertLess(time.monotonic() - started, .5)
                if expected_calls is not None:
                    self.assertEqual(replace.call_count, expected_calls)
                else:
                    self.assertGreater(replace.call_count, 1)

    @unittest.skipUnless(os.name == "nt", "Actual native Windows file-sharing gate")
    def test_real_windows_reader_temporarily_denies_rename_without_losing_state(self):
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            atomic_json(path, {"attempts": 4})
            # READ|WRITE sharing intentionally excludes FILE_SHARE_DELETE.
            handle = kernel.CreateFileW(str(path), 0x80000000, 3, None, 3, 0, None)
            self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            released = threading.Event()
            def release():
                time.sleep(.12)
                kernel.CloseHandle(handle)
                released.set()
            worker = threading.Thread(target=release)
            worker.start()
            try:
                atomic_json(path, {"attempts": 4, "closed": True})
                self.assertTrue(released.is_set())
                self.assertEqual(json.loads(path.read_text()), {"attempts": 4, "closed": True})
            finally:
                worker.join(2)

    def test_unwritable_final_checkpoint_releases_owner_and_blocks_unaccounted_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = Application(temporary, lambda event: None)
            try:
                with patch.object(app, "_launch", lambda run_id: None):
                    run_id = app.dispatch("demo.start", {})["run_id"]
                record = app.record(run_id)
                app._update(run_id, elapsed_seconds=record["settings"]["run_timeout_seconds"])
                update = app._update
                def failed_final_checkpoint(identity, **changes):
                    if "invocation_started_at" in changes and changes["invocation_started_at"] is None:
                        raise sharing_failure()
                    return update(identity, **changes)
                with patch.object(app, "_update", side_effect=failed_final_checkpoint):
                    app._launch(run_id)
                    deadline = time.monotonic() + 3
                    while run_id in app.active and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertNotIn(run_id, app.active)
                    result = app.dispatch("audit.status", {"run_id": run_id})
                    self.assertFalse(result["invocation_active"])
                    self.assertEqual(result["status"], "interrupted")
                    self.assertIn("restart", result["checkpoint_error"])
                    with self.assertRaisesRegex(ValueError, "restart"):
                        app.resume(run_id)
                    self.assertEqual(app.record(run_id)["elapsed_seconds"], record["settings"]["run_timeout_seconds"])
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
