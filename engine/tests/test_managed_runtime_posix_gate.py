"""Process-identity gate tests; full vendor runtime/model checks run separately."""
from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine.tests.update_fixtures import macho_header
from getittaxed.architecture import architecture_info
from scripts.verify_managed_runtime_posix import child_processes, measured_process, runtime_failure_diagnostic, verify


class ManagedPosixGateTests(unittest.TestCase):
    def test_isolated_runtime_failure_log_is_bounded_and_path_redacted_before_cleanup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            directory = root / "local-models"
            directory.mkdir()
            self.assertEqual(runtime_failure_diagnostic(directory), {"present": False})
            payload = b"synthetic runtime log\n" * 2000 + str(root).encode() + b"/local-models/runtime\n"
            (directory / "runtime.log").write_bytes(payload)
            observed = runtime_failure_diagnostic(directory)
            self.assertTrue(observed["truncated"])
            self.assertEqual(observed["tail_bytes"], 16384)
            self.assertEqual(observed["tail_sha256"], hashlib.sha256(payload[-16384:]).hexdigest())
            self.assertNotIn(str(root), observed["tail"])
            self.assertIn("<isolated-test-data>", observed["tail"])

    def test_apple_child_inventory_uses_pid_count_not_byte_count(self):
        def list_children(pid, buffer, length):
            self.assertEqual((pid, length), (17, 1024 * ctypes.sizeof(ctypes.c_int)))
            buffer[0], buffer[1], buffer[2] = 201, 202, 203
            return 3
        library = SimpleNamespace(proc_listchildpids=list_children)
        with patch("scripts.verify_managed_runtime_posix._libproc", return_value=library):
            self.assertEqual(child_processes(17, "Darwin"), [201, 202, 203])
            library.proc_listchildpids = lambda *_: 0
            self.assertEqual(child_processes(17, "Darwin"), [])
            for result in (-1, 1024, 1025):
                with self.subTest(result=result):
                    library.proc_listchildpids = lambda *_, value=result: value
                    with self.assertRaisesRegex(RuntimeError, "complete bounded"):
                        child_processes(17, "Darwin")

    @unittest.skipUnless(sys.platform.startswith("linux") or sys.platform == "darwin", "Native POSIX process API test")
    def test_actual_child_process_identity_and_parent_inventory(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        try:
            host = architecture_info()
            result = measured_process(process.pid, sys.executable, host)
            self.assertEqual(result["process_arch"], host["process_arch"])
            self.assertEqual(result["emulated"], host["emulated"])
            self.assertEqual(len(result["executable_sha256"]), 64)
            self.assertIn(process.pid, child_processes(os.getpid(), host["system"]))
            with tempfile.NamedTemporaryFile() as wrong:
                with self.assertRaises((RuntimeError, ValueError)):
                    measured_process(process.pid, wrong.name, host)
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_apple_process_flavor_requires_exact_buffer_and_known_measured_architecture(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture"
            path.write_bytes(macho_header("arm64"))
            host = {"system": "Darwin", "native_arch": "arm64"}
            def identify(pid, flavor, argument, pointer, length):
                self.assertEqual((flavor, argument, length), (19, 0, 8))
                value = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_int32))
                value[0], value[1] = 0x0100000C, 0
                return 8
            def executable(pid, buffer, length):
                buffer.value = os.fsencode(path)
                return len(buffer.value)
            library = SimpleNamespace(proc_pidinfo=identify, proc_pidpath=executable)
            with patch("scripts.verify_managed_runtime_posix._libproc", return_value=library):
                result = measured_process(123, path, host)
                self.assertEqual(result["process_arch"], "arm64")
                self.assertFalse(result["emulated"])
                library.proc_pidinfo = lambda *_: 4
                with self.assertRaisesRegex(RuntimeError, "architecture"):
                    measured_process(123, path, host)

    def test_unknown_platform_fails_gate_and_writes_honest_receipt_without_download(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with patch("scripts.verify_managed_runtime_posix.architecture_info", return_value={
                "system": "Linux", "native_arch": "unknown", "process_arch": "x64", "emulated": None,
                "native_platform": None}), patch("scripts.verify_managed_runtime_posix.LocalModelManager") as manager:
                result = verify(directory / "data", directory / "receipt.json", 120)
            manager.assert_not_called()
            self.assertFalse(result["passed"])
            self.assertFalse(result["inference_tested"])
            self.assertEqual(result["inference_requests"], 0)
            self.assertTrue((directory / "receipt.json").is_file())
            self.assertFalse((directory / "data").exists())


if __name__ == "__main__":
    unittest.main()
