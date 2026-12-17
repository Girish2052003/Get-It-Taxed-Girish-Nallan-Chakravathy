"""Native process gate checks, not simulated claims of actual model inference."""
from __future__ import annotations

import ctypes
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from engine.tests.update_fixtures import pe_header
from getittaxed.architecture import architecture_info
from scripts.verify_managed_runtime import controller_execution, verify
from scripts.windows_process_probe import (FileTime, ObservedProcess, ProcessEntry, _console_signature,
                                          descendant_processes, observe_descendant_processes,
                                          system_directory, verify_console_host)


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
        self.system_path = str(Path(path).parent)
        self.system_length = None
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

    def GetSystemDirectoryW(self, buffer, length):
        buffer.value = self.system_path
        return len(self.system_path) if self.system_length is None else self.system_length

    def GetProcessTimes(self, handle, created, *_):
        stamp = ctypes.cast(created, ctypes.POINTER(FileTime)).contents
        stamp.low, stamp.high = 100, 1
        return 1

    def GetSystemTimePreciseAsFileTime(self, output):
        stamp = ctypes.cast(output, ctypes.POINTER(FileTime)).contents
        stamp.low, stamp.high = 200, 1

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
    def test_wow64_controller_does_not_establish_a_native_32bit_inference_server(self):
        observed = {"system": "Windows", "native_arch": "x64", "process_arch": "x86", "emulated": True}
        with self.assertRaises(RuntimeError):
            controller_execution(observed)
        self.assertEqual(controller_execution(observed, True), "wow64_compatibility")
        for altered in ({**observed, "native_arch": "x86", "emulated": False},
                        {**observed, "system": "Linux"}, {**observed, "emulated": False}):
            with self.subTest(altered=altered), self.assertRaises(RuntimeError):
                controller_execution(altered, True)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name).resolve() / "fixture.exe"
        self.path.write_bytes(pe_header("arm64"))
        self.api = WindowsApiFixture(self.path)
        self.host = {"system": "Windows", "native_arch": "arm64"}
        kernel = patch("scripts.windows_process_probe._kernel32", return_value=self.api)
        error = patch("scripts.windows_process_probe._last_error", side_effect=lambda: self.api.last_error)
        native_error = patch("ctypes.get_last_error", side_effect=lambda: self.api.last_error, create=True)
        # These fixtures declare an ARM64 boundary regardless of the machine
        # running the test suite. WOW64 routing has its own explicit case below.
        redirector = patch("scripts.windows_process_probe._uses_wow64_redirector", return_value=False)
        kernel.start()
        error.start()
        native_error.start()
        redirector.start()
        self.addCleanup(kernel.stop)
        self.addCleanup(error.stop)
        self.addCleanup(native_error.stop)
        self.addCleanup(redirector.stop)

    def test_wow64_file_checks_read_native_alias_without_relabelling_the_process_path(self):
        directory = Path(self.directory.name).resolve()
        canonical = directory / "System32"
        native_access = directory / "Sysnative"
        canonical.mkdir()
        native_access.mkdir()
        image = canonical / "conhost.exe"
        image.write_bytes(pe_header("x86", b"redirected 32-bit file"))
        actual = native_access / "conhost.exe"
        actual.write_bytes(pe_header("x64", b"native OS image"))
        self.api.path, self.api.system_path = str(image), str(canonical)
        self.api.native = self.api.actual_machine = 0x8664
        self.api.machine = 0
        host = {"system": "Windows", "native_arch": "x64", "process_arch": "x86", "emulated": True}
        powershell = native_access / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        powershell.parent.mkdir(parents=True)
        powershell.write_bytes(b"not executed: native-system command fixture")
        with patch("scripts.windows_process_probe._uses_wow64_redirector", return_value=True):
            self.assertEqual(system_directory(), canonical)
            with ObservedProcess(11) as process:
                self.assertEqual(process.image_path(), image)
                measured = process.measure(image, host)
                self.assertEqual(measured["process_arch"], "x64")
                self.assertFalse(measured["emulated"])
                self.assertEqual(measured["executable_sha256"], hashlib.sha256(actual.read_bytes()).hexdigest())
            returned = subprocess.CompletedProcess([], 0, "{}", "")
            with patch("scripts.windows_process_probe.subprocess.run", return_value=returned) as run:
                _console_signature(image, canonical, 30)
            arguments, options = run.call_args
            self.assertEqual(arguments[0][0], str(powershell))
            self.assertEqual(arguments[0][-2:], ["-LiteralPath", str(image)])
            self.assertEqual(options["env"]["PSModulePath"], str(canonical / "WindowsPowerShell/v1.0/Modules"))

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

    @patch("getittaxed.architecture.windows_build_number", return_value=22000)
    def test_zero_wow64_machine_with_missing_or_unknown_actual_query_cannot_pass(self, _build):
        with ObservedProcess(11) as process:
            self.api.actual_machine_query_ok = False
            with self.assertRaisesRegex(RuntimeError, "architecture|unknown|native"):
                process.measure(self.path, self.host)
            self.api.actual_machine_query_ok = True
            self.api.actual_machine = 0
            with self.assertRaisesRegex(RuntimeError, "architecture|unknown|native"):
                process.measure(self.path, self.host)

    @patch("getittaxed.architecture.windows_build_number", return_value=19045)
    def test_windows_10_arm64_binds_process_image_to_retained_handle(self, _build):
        self.api.actual_machine_query_ok = False
        with ObservedProcess(11) as process:
            result = process.measure(self.path, self.host)
            self.assertEqual(result["process_arch"], "arm64")
            self.assertIn("process_PE", result["source"])
            self.path.write_bytes(pe_header("x64"))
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
    child_code = """
import os, sys
from pathlib import Path
ready = Path(sys.argv[1])
partial = ready.with_suffix('.tmp')
partial.write_text(str(os.getpid()), encoding='ascii')
partial.replace(ready)
sys.stdin.buffer.read(1)
"""
    parent_code = """
import json, os, subprocess, sys
from pathlib import Path
child = subprocess.Popen([sys.executable, '-c', sys.argv[2], sys.argv[3]],
                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, 'DETACHED_PROCESS', 0))
try:
    ready = Path(sys.argv[1])
    partial = ready.with_suffix('.tmp')
    partial.write_text(json.dumps({'parent_pid': os.getpid(), 'child_pid': child.pid}), encoding='ascii')
    partial.replace(ready)
    sys.stdin.buffer.read(1)
finally:
    try:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)
    finally:
        child.stdin.close()
"""

    @staticmethod
    def close_fixture(process):
        try:
            process.stdin.close()
        finally:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                raise

    def start_fixture(self, code, *arguments):
        process = subprocess.Popen([sys.executable, "-c", code, *map(str, arguments)],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        self.addCleanup(self.close_fixture, process)
        return process

    @unittest.skipUnless(os.name == "nt", "Actual native Windows process APIs")
    def test_actual_child_process_identity_parent_inventory_and_exit_handle(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        parent_ready, child_ready, sibling_ready = (folder / name for name in
                                                    ("parent.json", "child.pid", "sibling.pid"))
        deadline = time.monotonic() + 20
        # The suite host may have unrelated descendants. Observe the complete
        # tree of this owned parent, with a real sibling outside that tree.
        sibling = self.start_fixture(self.child_code, sibling_ready)
        owner = self.start_fixture(self.parent_code, parent_ready, self.child_code, child_ready)
        while not all(path.is_file() for path in (parent_ready, child_ready, sibling_ready)):
            self.assertIsNone(owner.poll(), "The owned fixture parent exited before readiness.")
            self.assertIsNone(sibling.poll(), "The unrelated fixture sibling exited before readiness.")
            self.assertLess(time.monotonic(), deadline, "The native fixture exceeded its 20-second bound.")
            time.sleep(.01)
        ready = json.loads(parent_ready.read_text(encoding="ascii"))
        child_pid = int(child_ready.read_text(encoding="ascii"))
        self.assertEqual(ready, {"parent_pid": owner.pid, "child_pid": child_pid})
        self.assertEqual(int(sibling_ready.read_text(encoding="ascii")), sibling.pid)
        host = architecture_info()
        self.assertIn(host["native_arch"], {"x64", "arm64"})
        self.assertIn(host["process_arch"], {"x86", "x64", "arm64"})
        self.assertEqual(host["emulated"], host["native_arch"] != host["process_arch"])
        with ObservedProcess(child_pid) as observed:
            result = observed.measure(sys.executable, host)
            self.assertEqual(result["process_arch"], host["process_arch"])
            self.assertIs(result["emulated"], host["emulated"])
            self.assertEqual(len(result["executable_sha256"]), 64)
            self.assertIn(child_pid, {row["pid"] for row in descendant_processes(owner.pid)})
            with ObservedProcess(owner.pid) as parent:
                children = observe_descendant_processes(parent)
                try:
                    actual_pids = {row["pid"] for row in children}
                    inventory_failure = None
                    if actual_pids != {child_pid}:
                        identities = []
                        for row in children[:16]:
                            identity = {"pid": row["pid"], "parent_pid": row["parent_pid"]}
                            try:
                                identity["image_basename"] = row["process"].image_path().name[:96]
                            except Exception as error:
                                identity["image_error"] = type(error).__name__
                            identities.append(identity)
                        inventory_failure = json.dumps({"observed_count": len(children),
                                                        "retained_processes": identities}, sort_keys=True)
                    self.assertEqual(actual_pids, {child_pid}, inventory_failure)
                    self.assertNotIn(sibling.pid, {row["pid"] for row in children})
                    self.assertIsNone(sibling.poll())
                    child = next(row for row in children if row["pid"] == child_pid)
                    self.assertEqual(child["parent_pid"], owner.pid)
                    self.assertLess(child["process"].created, child["snapshot_before_filetime"])
                    self.assertGreaterEqual(child["process"].created, child["parent_created_filetime"])
                finally:
                    for child in children:
                        child["process"].close()
                self.assertLess(time.monotonic(), deadline, "The native observation exceeded its 20-second bound.")
                owner.stdin.write(b"R")
                owner.stdin.flush()
                owner.wait(timeout=5)
                self.assertEqual(owner.returncode, 0)
                self.assertFalse(observed.alive())
                self.assertFalse(parent.alive())
        self.assertEqual(ctypes.sizeof(ProcessEntry), 568 if ctypes.sizeof(ctypes.c_void_p) == 8 else 556)


class ConsoleHostTrustTests(unittest.TestCase):
    """Explicit signature-response fixtures, not a Windows trust/inference claim."""

    def setUp(self):
        ManagedWindowsGateTests.setUp(self)
        self.console = self.path.with_name("conhost.exe")
        self.path.rename(self.console)
        self.path = self.console
        self.api.path = str(self.console)
        self.signature = {
            "path": str(self.console), "status": "Valid", "status_message": "Synthetic trusted-response boundary",
            "signature_type": "Catalog", "is_os_binary": True,
            "file_sha256": hashlib.sha256(self.console.read_bytes()).hexdigest(), "file_version": "test fixture",
            "signer_certificate_der": self.certificate(),
        }

    @staticmethod
    def certificate(organization="Microsoft Corporation", duplicate=False, multi_value=False):
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
        from cryptography.x509.oid import NameOID

        fields = [x509.NameAttribute(NameOID.COMMON_NAME, "Microsoft Windows"),
                  x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization)]
        if duplicate:
            fields.append(x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization))
        name = x509.Name([x509.RelativeDistinguishedName(fields)]) if multi_value else x509.Name(fields)
        key = ed25519.Ed25519PrivateKey.generate()
        now = datetime.now(timezone.utc)
        certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                       .serial_number(1).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
                       .sign(key, None))
        return base64.b64encode(certificate.public_bytes(serialization.Encoding.DER)).decode("ascii")

    def test_exact_system_console_requires_native_identity_and_windows_os_trust(self):
        with ObservedProcess(11, allow_cleanup_termination=True) as process:
            measurement = process.measure(self.console, self.host)
            observation = {}
            with patch("scripts.windows_process_probe._console_signature", return_value=self.signature), \
                    patch.dict(os.environ, {"SystemRoot": "/caller/supplied/not/trusted", "WINDIR": "/also/not/trusted"}):
                result = verify_console_host(process, self.host, measurement, observation=observation)
            self.assertIs(result, observation)
            self.assertIs(result["admitted"], True)
            self.assertEqual(result["publisher_organizations"], ["Microsoft Corporation"])
            self.assertEqual(result["path_source"], "GetSystemDirectoryW")
            self.assertNotIn("signer_certificate_der", result)
            self.assertIn("not an inference runner", result["role"])
            self.assertTrue(process.alive())

    def test_native_access_alias_keeps_exact_signature_path_and_file_identity(self):
        # Model only the documented Sysnative access alias: a native process and
        # verifier identify System32, but the WOW64 caller must open its alias.
        # Both names belong to this test's owned temporary directory. The
        # canonical fixture already sits at that root, not in a System32 child.
        alias = Path(self.directory.name).resolve() / "Sysnative" / "conhost.exe"
        self.assertTrue(alias.is_relative_to(Path(self.directory.name).resolve()))
        alias.parent.mkdir()
        os.link(self.console, alias)
        self.assertNotEqual(alias.resolve(), self.console)
        self.assertTrue(alias.samefile(self.console))
        def access(path, directory=None):
            return alias if Path(path) == self.console else Path(path)
        with patch("scripts.windows_process_probe._native_file_access", side_effect=access), \
                patch("scripts.windows_process_probe._console_signature", return_value=self.signature), \
                ObservedProcess(11, allow_cleanup_termination=True) as process:
            measurement = process.measure(self.console, self.host)
            receipt = verify_console_host(process, self.host, measurement)
            self.assertTrue(receipt["admitted"])
            self.assertEqual(["Microsoft Corporation"], receipt["publisher_organizations"])
            with patch("scripts.windows_process_probe._console_signature",
                       return_value={**self.signature, "path": str(alias)}), self.assertRaisesRegex(RuntimeError, "publisher"):
                verify_console_host(process, self.host, measurement)

    def test_identical_console_copy_or_other_system_executable_is_not_admitted(self):
        other = self.console.with_name("not-conhost.exe")
        other.write_bytes(self.console.read_bytes())
        elsewhere = self.console.parent / "elsewhere"
        elsewhere.mkdir()
        hardlink = elsewhere / "conhost.exe"
        os.link(self.console, hardlink)
        self.assertTrue(hardlink.samefile(self.console))
        for candidate in (other, hardlink):
            self.api.path = str(candidate)
            with self.subTest(path=candidate.name), ObservedProcess(11) as process, \
                    patch("scripts.windows_process_probe._console_signature") as signature:
                measurement = process.measure(candidate, self.host)
                with self.assertRaisesRegex(RuntimeError, "exact Windows system console"):
                    verify_console_host(process, self.host, measurement)
                signature.assert_not_called()

    def test_invalid_missing_or_non_os_signature_cannot_authenticate_console(self):
        with ObservedProcess(11) as process:
            measurement = process.measure(self.console, self.host)
            for change in ({"status": "HashMismatch"}, {"status": "NotSigned"}, {"is_os_binary": False},
                           {"is_os_binary": "True"}, {"signature_type": "None"}):
                with self.subTest(change=change), patch("scripts.windows_process_probe._console_signature",
                                                       return_value={**self.signature, **change}):
                    observation = {}
                    with self.assertRaisesRegex(RuntimeError, "valid Windows operating-system signature"):
                        verify_console_host(process, self.host, measurement, observation=observation)
                    self.assertIs(observation["admitted"], False)

    def test_certificate_identity_is_der_parsed_exact_unique_and_not_a_display_string(self):
        with ObservedProcess(11) as process:
            measurement = process.measure(self.console, self.host)
            for certificate in (self.certificate("Unrelated Publisher"), self.certificate(duplicate=True),
                                self.certificate(multi_value=True), "not-valid-DER"):
                with self.subTest(certificate_kind=len(certificate)), patch("scripts.windows_process_probe._console_signature",
                        return_value={**self.signature, "signer_certificate_der": certificate,
                                      "signer_subject": "CN=Microsoft Windows, O=Microsoft Corporation"}):
                    with self.assertRaisesRegex(RuntimeError, "publisher"):
                        verify_console_host(process, self.host, measurement)

    def test_signature_path_hash_and_native_measurement_must_bind_same_process_image(self):
        other = self.console.with_name("different.exe")
        other.write_bytes(self.console.read_bytes())
        with ObservedProcess(11) as process:
            measurement = process.measure(self.console, self.host)
            for change in ({"path": str(other)}, {"file_sha256": "0" * 64}):
                with self.subTest(change=change), patch("scripts.windows_process_probe._console_signature",
                                                       return_value={**self.signature, **change}):
                    with self.assertRaisesRegex(RuntimeError, "publisher|image changed"):
                        verify_console_host(process, self.host, measurement)
            with patch("scripts.windows_process_probe._console_signature") as signature:
                with self.assertRaisesRegex(RuntimeError, "not measured native"):
                    verify_console_host(process, self.host, {**measurement, "emulated": True})
                signature.assert_not_called()
            def replace_after_signature(*_, **__):
                self.console.write_bytes(self.console.read_bytes() + b"changed after signature")
                return self.signature
            with patch("scripts.windows_process_probe._console_signature", side_effect=replace_after_signature):
                with self.assertRaisesRegex(RuntimeError, "image changed"):
                    verify_console_host(process, self.host, measurement)

    def test_exited_process_cannot_pass_after_signature_response(self):
        def verify_then_exit(*_, **__):
            self.api.wait_result = 0
            return self.signature
        with ObservedProcess(11) as process:
            measurement = process.measure(self.console, self.host)
            with patch("scripts.windows_process_probe._console_signature", side_effect=verify_then_exit):
                with self.assertRaisesRegex(RuntimeError, "exited before"):
                    verify_console_host(process, self.host, measurement)

    def test_system_directory_error_or_truncation_cannot_fall_back_to_environment(self):
        self.assertEqual(system_directory(), self.console.parent)
        for size in (0, 32768, len(self.api.system_path) - 1):
            self.api.system_length = size
            with self.subTest(size=size), patch.dict(os.environ, {"SystemRoot": str(self.console.parent)}):
                with self.assertRaises((OSError, RuntimeError)):
                    system_directory()

    def test_signature_command_uses_exact_system_host_literal_argument_and_bounded_timeout(self):
        host = self.console.parent / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        host.parent.mkdir(parents=True)
        host.write_bytes(b"not executed: command boundary fixture")
        returned = subprocess.CompletedProcess([], 0, json.dumps(self.signature), "")
        with patch("scripts.windows_process_probe.subprocess.run", return_value=returned) as run, \
                patch.dict(os.environ, {"PSModulePath": "/untrusted/modules"}):
            self.assertEqual(_console_signature(self.console, self.console.parent, 120), self.signature)
        args, keywords = run.call_args
        self.assertEqual(args[0][0], str(host))
        self.assertEqual(args[0][-2:], ["-LiteralPath", str(self.console)])
        self.assertEqual(keywords["timeout"], 120)
        self.assertEqual(keywords["env"]["PSModulePath"], str(host.parent / "Modules"))
        self.assertNotIn("-ExecutionPolicy", args[0])
        with patch("scripts.windows_process_probe.subprocess.run",
                   return_value=subprocess.CompletedProcess([], 0, "not JSON", "")):
            with self.assertRaisesRegex(RuntimeError, "invalid OS-file signature"):
                _console_signature(self.console, self.console.parent, 30)

    def test_signature_timeout_retains_only_safe_phases_lengths_and_remaining_budget(self):
        host = self.console.parent / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        host.parent.mkdir(parents=True)
        host.write_bytes(b"not executed: command boundary fixture")
        stderr = (b'{"phase":"script_started","elapsed_ms":0}\n'
                  b'{"phase":"authenticode_started","elapsed_ms":120}\n'
                  b'{"unrelated":"not retained"}\n')
        error = subprocess.TimeoutExpired("system verifier", 12, output=b"public DER not copied to the receipt", stderr=stderr)
        observation = {}
        with patch("scripts.windows_process_probe.subprocess.run", side_effect=error) as run:
            with self.assertRaisesRegex(RuntimeError, "12.0 second bound.*authenticode_started"):
                _console_signature(self.console, self.console.parent, 12.0, observation=observation)
        self.assertEqual(run.call_args.kwargs["timeout"], 12)
        self.assertTrue(observation["timed_out"])
        self.assertEqual(observation["phases"][-1], {"phase": "authenticode_started", "elapsed_ms": 120})
        self.assertGreater(observation["stdout_bytes"], 0)
        self.assertNotIn("public DER", json.dumps(observation))
        self.assertNotIn("unrelated", json.dumps(observation))


class TreeWindowsApiFixture(WindowsApiFixture):
    def __init__(self, path):
        super().__init__(path)
        self.created = {10: 100, 11: 120, 12: 140}

    def OpenProcess(self, rights, inherit, pid):
        assert inherit is False
        return 1000 + pid

    def GetProcessTimes(self, handle, created, *_):
        stamp = ctypes.cast(created, ctypes.POINTER(FileTime)).contents
        stamp.low, stamp.high = self.created[handle - 1000], 1
        return 1


class SnapshotLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.api = TreeWindowsApiFixture(Path(__file__))
        kernel = patch("scripts.windows_process_probe._kernel32", return_value=self.api)
        error = patch("scripts.windows_process_probe._last_error", side_effect=lambda: self.api.last_error)
        kernel.start()
        error.start()
        self.addCleanup(kernel.stop)
        self.addCleanup(error.stop)

    def test_complete_tree_is_bound_to_retained_parent_lifetimes_and_pre_snapshot_time(self):
        with ObservedProcess(10) as parent:
            children = observe_descendant_processes(parent)
            try:
                self.assertEqual([row["pid"] for row in children], [11, 12])
                self.assertEqual(children[1]["parent_created_filetime"], (1 << 32) + 120)
                self.assertEqual(children[1]["snapshot_before_filetime"], (1 << 32) + 200)
                self.assertTrue(all(row["process"].alive() for row in children))
                self.assertFalse(self.api.terminated)
            finally:
                for child in children:
                    child["process"].close()
        self.assertEqual(self.api.closed, [88, 1011, 1012, 1010])

    def test_access_denied_preserves_error_context_and_closes_prior_child_handles(self):
        denied = OSError(5, "OpenProcess failed (Windows error 5).")

        def open_child(pid, **options):
            if pid == 12:
                raise denied
            return ObservedProcess(pid, **options)

        with ObservedProcess(10) as parent:
            with patch("scripts.windows_process_probe.ObservedProcess", side_effect=open_child) as opened:
                with self.assertRaises(OSError) as caught:
                    observe_descendant_processes(parent)
            self.assertIs(caught.exception, denied)
            self.assertEqual(denied.errno, 5)
            self.assertEqual(denied.args, (5, "OpenProcess failed (Windows error 5)."))
            self.assertEqual(denied.__notes__, [
                "Windows descendant observation context: owned_parent_pid=10; "
                "owned_parent_created_filetime=4294967396; candidate_pid=12; "
                "candidate_parent_pid=11; requested_access_mask=0x101001; "
                "snapshot_before_filetime=4294967496"])
            self.assertEqual([call.args[0] for call in opened.call_args_list], [11, 12])
            self.assertTrue(all(call.kwargs == {"allow_cleanup_termination": True}
                                for call in opened.call_args_list))
            self.assertEqual(self.api.closed, [88, 1011])
            self.assertEqual(self.api.terminated, [])
        self.assertEqual(self.api.closed, [88, 1011, 1010])

    def test_pid_recycled_after_snapshot_closes_all_children_without_cleanup_authority(self):
        for birth in (200, 250):
            self.api.closed.clear()
            self.api.created[12] = birth
            with self.subTest(created=birth), ObservedProcess(10) as parent:
                with self.assertRaisesRegex(RuntimeError, "not present before the snapshot"):
                    observe_descendant_processes(parent)
                self.assertEqual(self.api.closed, [88, 1011, 1012])
                self.assertTrue(parent.alive())
                self.assertFalse(self.api.terminated)

    def test_orphan_with_reused_parent_pid_cannot_join_current_owned_tree(self):
        self.api.created.update({11: 160, 12: 140})
        with ObservedProcess(10) as parent:
            with self.assertRaisesRegex(RuntimeError, "predates its current parent"):
                observe_descendant_processes(parent)
            self.assertEqual(self.api.closed, [88, 1011, 1012])
            self.assertFalse(self.api.terminated)


if __name__ == "__main__":
    unittest.main()
