"""Run polling/resume must not overlap a supervisor's record replacement."""
import errno
import json
import multiprocessing as mp
import os
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from getittaxed import run_records, service


@contextmanager
def deny_other_read_handles_on_windows(path):
    """Use actual Windows sharing rules, without synthesizing PermissionError."""
    if os.name != "nt":
        yield
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # A record replacement permits write/delete sharing while its old handle
    # can still deny reads. The application must serialize its own operations.
    handle = kernel.CreateFileW(str(path), 0x80000000, 0x2 | 0x4, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        if not kernel.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())


def independent_worker_update(data_dir, run, ready, release):
    app = service.Application(data_dir, recover=False)
    atomic_json = service.atomic_json

    def paused_commit(destination, value):
        with deny_other_read_handles_on_windows(destination):
            ready.set()
            if not release.wait(15):
                raise TimeoutError("The parent did not observe the Windows read-sharing conflict")
        atomic_json(destination, value)

    try:
        with patch.object(service, "atomic_json", paused_commit):
            app._update(run, experience_learning={"recorded": True, "candidate_ids": []})
    finally:
        app.shutdown()


class RunRecordConcurrencyTests(unittest.TestCase):
    def test_record_update_and_history_retry_transient_windows_read_denial(self):
        for operation in ("record", "update", "history"):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as temporary:
                app = service.Application(temporary)
                try:
                    run = "b" * 32
                    path = app._run_path(run) / "run.json"
                    original = {"run_id": run, "status": "failed", "created_at": "2026-01-01", "attempts": 4}
                    service.atomic_json(path, original)
                    read_text = Path.read_text
                    attempts = []

                    def briefly_denied(target, *args, **kwargs):
                        if target == path:
                            attempts.append(target)
                            if len(attempts) < 3:
                                # Windows CRT open can lose winerror and expose
                                # only EACCES, as in the actual native failure.
                                raise PermissionError(errno.EACCES, "Transient Windows read sharing", str(target))
                        return read_text(target, *args, **kwargs)

                    with patch.object(run_records, "os", SimpleNamespace(name="nt")), \
                            patch.object(Path, "read_text", briefly_denied):
                        if operation == "record":
                            result = app.record(run)
                        elif operation == "update":
                            result = app._update(run, observed=True)
                        else:
                            result = app.dispatch("history.list", {})["runs"][0]
                    self.assertEqual(len(attempts), 3)
                    self.assertEqual({key: result[key] for key in original}, original)
                    if operation == "update":
                        self.assertTrue(app.record(run)["observed"])
                finally:
                    app.shutdown()

    def test_branch_guidance_memory_and_model_scope_survive_checkpoint_replacement(self):
        from getittaxed.contracts import fingerprint
        from getittaxed.intelligence.integration import agent_contract_enabled, retained_audit_intelligence
        from getittaxed.learning_context import retained_guidance

        with tempfile.TemporaryDirectory() as temporary:
            app = service.Application(temporary)
            try:
                run = "d" * 32
                directory = app._run_path(run)
                path = directory / "run.json"
                scope = {"company": "Lantern", "branch": "West"}
                template, inventory = {"sha256": "a" * 64}, {"sha256": "b" * 64}
                review = {"review_id": "c" * 32, "scope": scope, "template_sha256": template["sha256"],
                          "source_sha256": inventory["sha256"], "guidance": "Recheck the contributing rows",
                          "policy": "Pending review"}
                config = dict(app.intelligence.config(), organization_id="branch-team", user_id="reviewer")
                record = {"run_id": run, "status": "running", "intelligence_config": config,
                          "intelligence_contract": 1, "agent_intelligence_contract": 1,
                          "execution_mode": "deterministic", "review_context": review}
                service.atomic_json(path, record)
                service.atomic_json(directory / "input-commitment.json", {"review_context_sha256": fingerprint(review)})
                original_open = Path.open

                def during_publication(operation):
                    # An earlier branch's completion can overlap the next one's
                    # first read even with a single executor thread. Deny only
                    # the checkpoint open, leaving every other read untouched.
                    attempts = []

                    def briefly_denied(target, *args, **kwargs):
                        if target == path:
                            attempts.append(target)
                            if len(attempts) == 1:
                                if os.name == "nt":
                                    with deny_other_read_handles_on_windows(target):
                                        return original_open(target, *args, **kwargs)
                                raise PermissionError(errno.EACCES, "Sharing conflict", str(target))
                        return original_open(target, *args, **kwargs)

                    with patch.object(run_records, "os", SimpleNamespace(name="nt")), \
                            patch.object(Path, "open", briefly_denied):
                        result = operation()
                    self.assertGreaterEqual(len(attempts), 2)
                    return result

                def guidance():
                    return retained_guidance(None, directory, template, inventory, scope, phase="repair")

                first = during_publication(guidance)
                self.assertEqual(first["hints"][0]["proposed_method"], review["guidance"])
                self.assertEqual(during_publication(guidance), first)
                result = during_publication(lambda: app.memory.record_working(run, scope, phase="running"))
                saved = app.memory.get(result["id"], namespace=("branch-team", "reviewer"))
                self.assertEqual(saved["layer"], "working")
                self.assertTrue(during_publication(lambda: agent_contract_enabled(directory)))
                pinned = during_publication(lambda: app.intelligence.pin(run, **scope))
                self.assertEqual(pinned["scope"]["user_id"], "reviewer")
                self.assertEqual(pinned["scope"]["branch"], "west")
                self.assertEqual(app.record(run), record)
                # A legacy run cannot gain new learning rights on a retry.
                service.atomic_json(path, {**record, "intelligence_contract": 0})
                self.assertIsNone(during_publication(lambda: retained_audit_intelligence(
                    app.intelligence, directory, template, inventory, scope, {}, phase="execution")))
            finally:
                app.shutdown()

    def test_memory_checkpoint_reader_retains_strict_validation_and_rejects_access_denial(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = service.Application(temporary)
            try:
                run = "e" * 32
                path = app._run_path(run) / "run.json"
                service.atomic_json(path, {"run_id": run})
                denied = PermissionError(errno.EACCES, "Explicit Windows access denial", str(path))
                denied.winerror = 5
                with patch.object(run_records, "os", SimpleNamespace(name="nt")), \
                        patch.object(Path, "open", side_effect=denied) as opened, \
                        self.assertRaises(PermissionError) as caught:
                    app.memory._namespace_for_run(run)
                self.assertIs(caught.exception, denied)
                self.assertEqual(opened.call_count, 1)
                path.write_text('{"intelligence_contract":0,"intelligence_contract":1}', encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Duplicate JSON object keys"):
                    app.memory._namespace_for_run(run)
            finally:
                app.shutdown()

    def test_persistent_windows_read_denial_is_bounded_and_preserves_original_error(self):
        error = PermissionError(errno.EACCES, "Persistent Windows read denial")
        path = Path("unused-run-record.json")
        with patch.object(run_records, "os", SimpleNamespace(name="nt")), \
                patch.object(Path, "read_text", side_effect=error) as read:
            started = time.monotonic()
            with self.assertRaises(PermissionError) as caught:
                service._read_run_record(path, seconds=.025)
            elapsed = time.monotonic() - started
        self.assertIs(caught.exception, error)
        self.assertGreaterEqual(elapsed, .025)
        self.assertLess(elapsed, 2)
        self.assertGreater(read.call_count, 1)

    def test_unrelated_permission_and_corruption_errors_are_not_retried(self):
        access_denied = PermissionError(errno.EACCES, "Explicit Windows access denial")
        access_denied.winerror = 5
        failures = (("posix", PermissionError(errno.EACCES, "POSIX permission denial")),
                    ("nt", access_denied), ("nt", PermissionError("Unclassified permission denial")))
        path = Path("unused-run-record.json")
        for platform, error in failures:
            with self.subTest(platform=platform, error=str(error)), \
                    patch.object(run_records, "os", SimpleNamespace(name=platform)), \
                    patch.object(Path, "read_text", side_effect=error) as read:
                with self.assertRaises(PermissionError) as caught:
                    service._read_run_record(path)
                self.assertIs(caught.exception, error)
                self.assertEqual(read.call_count, 1)
        with patch.object(run_records, "os", SimpleNamespace(name="nt")), \
                patch.object(Path, "read_text", return_value='{"attempts":') as read:
            with self.assertRaises(json.JSONDecodeError):
                service._read_run_record(path)
            self.assertEqual(read.call_count, 1)

    @unittest.skipUnless(os.name == "nt", "Actual Windows cross-process read-sharing gate")
    def test_spawned_worker_read_conflict_retains_complete_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = service.Application(temporary)
            run = "c" * 32
            path = app._run_path(run) / "run.json"
            original = {"run_id": run, "status": "failed", "experience_learning": None, "attempts": 4}
            service.atomic_json(path, original)
            context = mp.get_context("spawn")
            ready, release = context.Event(), context.Event()
            worker = context.Process(target=independent_worker_update, args=(temporary, run, ready, release))
            read_text = Path.read_text
            denials = []

            def observe_actual_denial(target, *args, **kwargs):
                try:
                    return read_text(target, *args, **kwargs)
                except PermissionError as error:
                    if target == path:
                        denials.append(error)
                        release.set()
                    raise

            worker.start()
            try:
                self.assertTrue(ready.wait(30), "The spawned writer did not reach its publication boundary")
                with patch.object(Path, "read_text", observe_actual_denial):
                    observed = app.record(run)
                self.assertTrue(denials, "The test did not exercise an actual Windows denied read")
                self.assertEqual(observed["run_id"], run)
                self.assertEqual(observed["status"], "failed")
                self.assertEqual(observed["attempts"], 4)
                self.assertIn(observed["experience_learning"], (None, {"recorded": True, "candidate_ids": []}))
                worker.join(15)
                self.assertEqual(worker.exitcode, 0)
                self.assertEqual(app.record(run)["experience_learning"], {"recorded": True, "candidate_ids": []})
            finally:
                release.set()
                worker.join(15)
                if worker.is_alive():
                    worker.kill()
                    worker.join(5)
                worker.close()
                app.shutdown()

    def test_record_waits_for_supervisor_replacement_then_returns_committed_learning(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = service.Application(Path(temporary) / "app")
            self.addCleanup(app.shutdown)
            run = "a" * 32
            path = app._run_path(run) / "run.json"
            service.atomic_json(path, {"run_id": run, "status": "failed", "experience_learning": None})
            writer_entered, release_writer = threading.Event(), threading.Event()
            reader_started, reader_done = threading.Event(), threading.Event()
            errors, results = [], []
            atomic_json = service.atomic_json

            def paused_commit(destination, value):
                # Pause the real supervisor update at its file publication
                # boundary, after it has acquired the application state lock.
                with deny_other_read_handles_on_windows(destination):
                    writer_entered.set()
                    if not release_writer.wait(5):
                        raise TimeoutError("Test did not release the pending record commit")
                atomic_json(destination, value)

            def update():
                try:
                    app._update(run, experience_learning={"recorded": True, "candidate_ids": []})
                except BaseException as exc:
                    errors.append(exc)

            def read():
                reader_started.set()
                try:
                    results.append(app.record(run))
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    reader_done.set()

            with patch.object(service, "atomic_json", paused_commit):
                writer = threading.Thread(target=update)
                reader = threading.Thread(target=read)
                writer.start()
                try:
                    self.assertTrue(writer_entered.wait(5))
                    reader.start()
                    self.assertTrue(reader_started.wait(5))
                    self.assertFalse(reader_done.wait(.2),
                        "Polling/resume read the run record while its final learning update was committing")
                finally:
                    release_writer.set()
                    writer.join(5)
                    if reader.ident is not None:
                        reader.join(5)
            self.assertFalse(writer.is_alive())
            self.assertFalse(reader.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(results[0]["experience_learning"], {"recorded": True, "candidate_ids": []})
            self.assertEqual(results[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
