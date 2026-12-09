"""Run polling/resume must not overlap a supervisor's record replacement."""
import os
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from getittaxed import service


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


class RunRecordConcurrencyTests(unittest.TestCase):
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
