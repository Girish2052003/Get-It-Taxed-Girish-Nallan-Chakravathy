"""Native process gate checks, not simulated claims of actual model inference."""
from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engine.tests.update_fixtures import pe_header
from getittaxed.architecture import architecture_info
from scripts.verify_managed_runtime import verify
from scripts.windows_process_probe import FileTime, ObservedProcess, ProcessEntry, descendant_processes


class WindowsApiFixture:
    """Explicit Win32 boundary fixture; never a model/runtime acceptance result."""

    def __init__(self, path):
        self.path = str(path)
        self.native, self.machine, self.wait_result = 0xAA64, 0, 258
        self.actual_machine, self.actual_machine_query_ok = 0xAA64, True
        self.closed, self.terminated = [], []
        self.rows, self.row_index = [(10, 0), (11, 10), (12, 11), (20, 0)], -1
        self.last_error, self.finish_error = 0, 18
        self.snapshot = 88
        # Native declarations may set argtypes/restype on these two functions.
        # Plain Python function objects support the same declaration boundary.
        def declaration_target(method):
            def function(*arguments):
                return method(*arguments)
            return function
        self.IsWow64Process2 = declaration_target(self.IsWow64Process2)
        self.GetProcessInformation = declaration_target(self.GetProcessInformation)

    def OpenProcess(self, rights, inherit, pid):
        self.open_rights = rights
        assert inherit is False
        return 77

    def GetProcessTimes(self, handle, created, *_):
        stamp = ctypes.cast(created, ctypes.POINTER(FileTime)).contents
        stamp.low, stamp.high = 100, 1
        return 1

    def WaitForSingleObject(self, handle, timeout):
        assert timeout == 0
        return self.wait_result

    def QueryFullProcessImageNameW(self, handle, flags, buffer, length):
        assert flags == 0
        buffer.value = self.path
        ctypes.cast(length, ctypes.POINTER(ctypes.c_uint32))[0] = len(self.path)
        return 1

    def IsWow64Process2(self, handle, process, native):
        ctypes.cast(process, ctypes.POINTER(ctypes.c_ushort))[0] = self.machine
        ctypes.cast(native, ctypes.POINTER(ctypes.c_ushort))[0] = self.native
        return 1

    def GetProcessInformation(self, handle, information_class, output, size):
        assert information_class == 9 and size == 8
        if not self.actual_machine_query_ok:
            self.last_error = 87
            return 0
        fields = ctypes.cast(output, ctypes.POINTER(ctypes.c_ushort))
        fields[0], fields[1], fields[2], fields[3] = self.actual_machine, 0, 0, 0
        return 1

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1

    def TerminateProcess(self, handle, exit_code):
        self.terminated.append((handle, exit_code))
        self.wait_result = 0
        return 1

    def CreateToolhelp32Snapshot(self, flags, pid):
        assert (flags, pid) == (2, 0)
        return self.snapshot

    def entry(self, pointer):
        if self.row_index >= len(self.rows):
            self.last_error = self.finish_error
            return 0
        entry = ctypes.cast(pointer, ctypes.POINTER(ProcessEntry)).contents
        assert entry.dwSize == ctypes.sizeof(ProcessEntry)
        entry.th32ProcessID, entry.th32ParentProcessID = self.rows[self.row_index]
        return 1

    def Process32FirstW(self, snapshot, pointer):
        self.row_index = 0
        return self.entry(pointer)

    def Process32NextW(self, snapshot, pointer):
        self.row_index += 1
        return self.entry(pointer)


class ManagedWindowsGateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "fixture.exe"
        self.path.write_bytes(pe_header("arm64"))
        self.api = WindowsApiFixture(self.path)
        self.host = {"system": "Windows", "native_arch": "arm64"}
        kernel = patch("scripts.windows_process_probe._kernel32", return_value=self.api)
        error = patch("scripts.windows_process_probe._last_error", side_effect=lambda: self.api.last_error)
        native_error = patch("ctypes.get_last_error", side_effect=lambda: self.api.last_error, create=True)
        kernel.start()
        error.start()
        native_error.start()
        self.addCleanup(kernel.stop)
        self.addCleanup(error.stop)
        self.addCleanup(native_error.stop)

    def test_retained_handle_binds_actual_image_architecture_hash_and_exit(self):
        with ObservedProcess(11) as process:
            self.assertEqual(self.api.open_rights, 0x101000)
            self.assertEqual(process.created, (1 << 32) + 100)
            result = process.measure(self.path, self.host)
            self.assertEqual(result["process_arch"], "arm64")
            self.assertFalse(result["emulated"])
            self.assertEqual(result["executable_sha256"], hashlib.sha256(self.path.read_bytes()).hexdigest())
            self.api.wait_result = 0
            self.assertFalse(process.alive())
        self.assertEqual(self.api.closed, [77])
        with self.assertRaisesRegex(RuntimeError, "already been closed"):
            process.alive()

    def test_foreign_image_or_unknown_architecture_cannot_pass(self):
        other = self.path.with_name("other.exe")
        other.write_bytes(self.path.read_bytes())
        with ObservedProcess(11) as process:
            with self.assertRaisesRegex(RuntimeError, "differs from the admitted"):
                process.measure(other, self.host)
            self.api.native = 0
            with self.assertRaisesRegex(RuntimeError, "unknown or contradicts"):
                process.measure(self.path, self.host)
            self.api.native = 0x8664
            with self.assertRaisesRegex(RuntimeError, "unknown or contradicts"):
                process.measure(self.path, self.host)

    def test_emulation_is_reported_and_cannot_be_inferred_native_from_filename(self):
        self.path.write_bytes(pe_header("x64"))
        self.api.machine = self.api.actual_machine = 0x8664
        with ObservedProcess(11) as process:
            result = process.measure(self.path, self.host)
            self.assertTrue(result["emulated"])
            self.assertEqual((result["native_arch"], result["process_arch"]), ("arm64", "x64"))
            self.api.machine, self.api.actual_machine = 0, 0xAA64
            with self.assertRaisesRegex(RuntimeError, "differs from its admitted native PE"):
                process.measure(self.path, self.host)

    def test_zero_wow64_machine_does_not_hide_actual_x64_emulation_on_arm64(self):
        self.path.write_bytes(pe_header("x64"))
        self.api.machine, self.api.actual_machine = 0, 0x8664
        with ObservedProcess(11) as process:
            result = process.measure(self.path, self.host)
            self.assertEqual((result["native_arch"], result["process_arch"]), ("arm64", "x64"))
            self.assertIs(result["emulated"], True)

    def test_zero_wow64_machine_with_missing_or_unknown_actual_query_cannot_pass(self):
        with ObservedProcess(11) as process:
            self.api.actual_machine_query_ok = False
            with self.assertRaisesRegex(RuntimeError, "architecture|unknown|native"):
                process.measure(self.path, self.host)
            self.api.actual_machine_query_ok = True
            self.api.actual_machine = 0
            with self.assertRaisesRegex(RuntimeError, "architecture|unknown|native"):
                process.measure(self.path, self.host)

    def test_failed_wait_is_not_successful_exit_and_cleanup_rights_are_explicit(self):
        with ObservedProcess(11) as process:
            with self.assertRaisesRegex(RuntimeError, "does not authorize"):
                process.emergency_terminate()
            self.api.wait_result, self.api.last_error = 0xFFFFFFFF, 6
            with self.assertRaisesRegex(OSError, "WaitForSingleObject"):
                process.alive()
        self.api.wait_result = 258
        with ObservedProcess(11, allow_cleanup_termination=True) as process:
            self.assertEqual(self.api.open_rights, 0x101001)
            process.emergency_terminate()
            self.assertFalse(process.alive())
        self.assertEqual(self.api.terminated, [(77, 1)])

    def test_snapshot_enumerates_descendants_and_fails_on_incomplete_inventory(self):
        self.assertEqual(descendant_processes(10), [{"pid": 11, "parent_pid": 10}, {"pid": 12, "parent_pid": 11}])
        self.assertEqual(self.api.closed, [88])
        self.api.finish_error = 5
        with self.assertRaisesRegex(OSError, "snapshot enumeration"):
            descendant_processes(10)
        self.assertEqual(self.api.closed, [88, 88])
        self.api.finish_error = 18
        with self.assertRaisesRegex(RuntimeError, "expected live parent"):
            descendant_processes(999)
        with patch("scripts.windows_process_probe.MAX_PROCESSES", 2):
            with self.assertRaisesRegex(RuntimeError, "observation bound"):
                descendant_processes(10)

    def test_invalid_snapshot_and_duplicate_process_identity_fail_closed(self):
        self.api.snapshot, self.api.last_error = ctypes.c_void_p(-1).value, 5
        with self.assertRaisesRegex(OSError, "CreateToolhelp32Snapshot"):
            descendant_processes(10)
        self.assertEqual(self.api.closed, [])
        self.api.snapshot = 88
        self.api.rows.append((11, 99))
        with self.assertRaisesRegex(RuntimeError, "duplicate identity"):
            descendant_processes(10)
        self.assertEqual(self.api.closed, [88])

    def test_unknown_host_cannot_download_or_claim_native_inference(self):
        folder = Path(self.directory.name)
        with patch("scripts.verify_managed_runtime.architecture_info", return_value={
            "system": "Windows", "native_arch": "unknown", "process_arch": "x64", "emulated": None,
            "native_platform": None}), patch("scripts.verify_managed_runtime.LocalModelManager") as manager:
            result = verify(folder / "data", folder / "receipt.json", 120)
        manager.assert_not_called()
        self.assertFalse(result["passed"])
        self.assertFalse(result["inference_tested"])
        self.assertEqual(result["inference_requests"], 0)
        self.assertTrue((folder / "receipt.json").is_file())
        self.assertFalse((folder / "data").exists())


class NativeWindowsProcessTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Actual native Windows process APIs")
    def test_actual_child_process_identity_parent_inventory_and_exit_handle(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        try:
            host = architecture_info()
            self.assertIn(host["native_arch"], {"x64", "arm64"})
            self.assertIs(host["emulated"], False)
            with ObservedProcess(process.pid) as observed:
                result = observed.measure(sys.executable, host)
                self.assertEqual(result["process_arch"], host["native_arch"])
                self.assertIs(result["emulated"], False)
                self.assertEqual(len(result["executable_sha256"]), 64)
                self.assertIn(process.pid, {row["pid"] for row in descendant_processes(os.getpid())})
                process.terminate()
                process.wait(timeout=5)
                self.assertFalse(observed.alive())
            self.assertEqual(ctypes.sizeof(ProcessEntry), 568)
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
