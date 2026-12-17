import io
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from getittaxed.architecture import (ArchitectureError, PLATFORM_MARKER, _windows_architecture,
                                    architecture_info, installed_platform, pe_architecture, windows_build_number)
from engine.tests.update_fixtures import pe_header, write_payload


class _Function:
    def __init__(self, callback):
        self.callback = callback

    def __call__(self, *args):
        return self.callback(*args)


class ArchitectureTests(unittest.TestCase):
    def test_windows_build_uses_native_version_without_edition_checks(self):
        for value, expected in (
                (SimpleNamespace(major=6, minor=2, build=9200, platform_version=(10, 0, 10240)), 10240),
                (SimpleNamespace(major=10, minor=0, build=19045), 19045),
                (SimpleNamespace(platform_version=(10, 0, 22000)), 22000),
                (SimpleNamespace(platform_version=(6, 3, 9600)), 0),
                (SimpleNamespace(platform_version=(10, 0, None)), 0),
                (None, 0)):
            with self.subTest(value=value), patch.object(sys, "getwindowsversion", return_value=value, create=True):
                self.assertEqual(windows_build_number(), expected)

    def test_early_windows_10_x64_needs_matching_process_image_and_legacy_api(self):
        def native_query(info):
            info._obj.architecture = 9
        kernel = SimpleNamespace(GetCurrentProcess=_Function(lambda: 42), GetNativeSystemInfo=_Function(native_query))
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / "python.exe"
            for build, machine, host in ((10240, "x64", "x64"), (15063, "x64", "x64"),
                                         (10240, "arm64", "unknown"), (16299, "x64", "unknown"),
                                         (26100, "x64", "unknown"), (0, "x64", "unknown")):
                executable.write_bytes(pe_header(machine))
                with self.subTest(build=build, machine=machine), patch(
                        "getittaxed.architecture.windows_build_number", return_value=build):
                    self.assertEqual(_windows_architecture(kernel, executable)[:2], (host, machine))
            kernel.IsWow64Process2 = _Function(lambda *args: 0)
            with patch("getittaxed.architecture.windows_build_number", return_value=10240):
                self.assertEqual(_windows_architecture(kernel, executable)[:2], ("unknown", "x64"))

    def test_windows_10_arm64_requires_native_pe_when_newer_query_is_missing(self):
        def query(handle, process, native):
            process._obj.value, native._obj.value = 0, 0xaa64
            return 1
        kernel = SimpleNamespace(GetCurrentProcess=_Function(lambda: 42), IsWow64Process2=_Function(query))
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / "python.exe"
            for build, machine, process in ((17763, "arm64", "arm64"), (19045, "arm64", "arm64"),
                                            (19045, "x64", "unknown"), (22000, "arm64", "unknown"),
                                            (0, "arm64", "unknown")):
                executable.write_bytes(pe_header(machine))
                with self.subTest(build=build, machine=machine), patch(
                        "getittaxed.architecture.windows_build_number", return_value=build):
                    self.assertEqual(_windows_architecture(kernel, executable)[:2], ("arm64", process))

    @patch("getittaxed.architecture.windows_build_number", return_value=22000)
    def test_zero_wow64_machine_on_arm_requires_actual_process_machine(self, _build):
        # Observed in Windows ARM64 CI after installing the real x64 payload:
        # IsWow64Process2 returns (UNKNOWN, ARM64) for x64 without a WOW64 layer.
        # ProcessMachineTypeInfo supplies the associated process architecture.
        def query(handle, process, native):
            process._obj.value, native._obj.value = 0, 0xaa64
            return 1
        def actual(handle, kind, value, size):
            self.assertEqual((handle, kind, size), (42, 9, 8))
            value._obj.ProcessMachine = 0x8664
            value._obj.MachineAttributes = 1
            return 1
        kernel = SimpleNamespace(GetCurrentProcess=_Function(lambda: 42),
            IsWow64Process2=_Function(query), GetProcessInformation=_Function(actual))
        native, process, source = _windows_architecture(kernel)
        self.assertEqual((native, process), ("arm64", "x64"))
        self.assertIn("GetProcessInformation", source)
        for explicit in (None, _Function(lambda *args: 0)):
            if explicit is None:
                del kernel.GetProcessInformation
            else:
                kernel.GetProcessInformation = explicit
            self.assertEqual(_windows_architecture(kernel)[:2], ("arm64", "unknown"))

    def test_windows_native_architecture_and_emulated_process_are_distinct(self):
        for native_code, process_code, expected in (
            (0xaa64, 0, ("arm64", "arm64")), (0xaa64, 0x8664, ("arm64", "x64")),
            (0x8664, 0x014c, ("x64", "x86")), (0x8664, 0, ("x64", "x64")),
            (0xffff, 0xffff, ("unknown", "unknown")),
        ):
            with self.subTest(native=native_code, process=process_code):
                def query(handle, process, native):
                    self.assertEqual(handle, 42)
                    process._obj.value, native._obj.value = process_code, native_code
                    return 1
                kernel = SimpleNamespace(GetCurrentProcess=_Function(lambda: 42), IsWow64Process2=_Function(query))
                if native_code == 0xaa64 and process_code == 0:
                    def actual(handle, kind, information, size):
                        self.assertEqual((kind, size), (9, 8))
                        information._obj.ProcessMachine = 0xaa64
                        return 1
                    kernel.GetProcessInformation = _Function(actual)
                self.assertEqual(_windows_architecture(kernel)[:2], expected)

    def test_explicit_machine_unknown_or_contradictory_cannot_claim_native(self):
        def query(handle, process, native):
            process._obj.value, native._obj.value = 0x8664, 0xaa64
            return 1
        for machine in (0, 0xffff, 0xaa64):
            with self.subTest(machine=machine):
                def actual(handle, kind, information, size):
                    information._obj.ProcessMachine = machine
                    return 1
                kernel = SimpleNamespace(GetCurrentProcess=_Function(lambda: 42),
                    IsWow64Process2=_Function(query), GetProcessInformation=_Function(actual))
                self.assertEqual(_windows_architecture(kernel)[:2], ("arm64", "unknown"))

    def test_older_api_uses_running_pe_instead_of_assuming_all_64_bit_processes_are_native(self):
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / "python.exe"
            executable.write_bytes(pe_header("x64"))
            def native_query(info):
                info._obj.architecture = 12
            kernel = SimpleNamespace(GetCurrentProcess=_Function(lambda: 42), GetNativeSystemInfo=_Function(native_query))
            self.assertEqual(_windows_architecture(kernel, executable), ("arm64", "x64", "GetNativeSystemInfo+process_PE"))
            executable.write_bytes(b"not a PE file")
            self.assertEqual(_windows_architecture(kernel, executable)[:2], ("arm64", "unknown"))

    def test_native_fallback_cannot_mislabel_emulated_x64_as_native(self):
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / "python.exe"
            executable.write_bytes(pe_header("x64"))
            def native_query(info):
                # This is the documented GetNativeSystemInfo result for an
                # x64 process on either native x64 OR an ARM64 emulator.
                info._obj.architecture = 9
            kernel = SimpleNamespace(GetCurrentProcess=_Function(lambda: 42),
                                     IsWow64Process2=_Function(lambda *args: 0),
                                     GetNativeSystemInfo=_Function(native_query))
            self.assertEqual(_windows_architecture(kernel, executable)[:2], ("unknown", "x64"))

    def test_bounded_pe_parser_rejects_malformed_and_unsupported_architectures(self):
        for architecture in ("x64", "arm64", "x86"):
            self.assertEqual(pe_architecture(io.BytesIO(pe_header(architecture))), architecture)
        samples = [b"not an executable", pe_header()[:70]]
        bad_offset = bytearray(pe_header())
        struct.pack_into("<I", bad_offset, 60, 2 ** 31)
        samples.append(bad_offset)
        unknown = bytearray(pe_header())
        struct.pack_into("<H", unknown, 68, 0xffff)
        samples.append(unknown)
        for data in samples:
            with self.assertRaises(ArchitectureError):
                pe_architecture(io.BytesIO(data))

    def test_installed_payload_checks_binaries_marker_receipt_and_legacy_absence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_payload(root, "win-x64", marker=False)
            self.assertEqual(installed_platform(root / "app"), "win-x64")
            write_payload(root, "win-arm64")
            self.assertEqual(installed_platform(root / "app"), "win-arm64")
            marker = root / "app" / PLATFORM_MARKER
            marker.write_text("win-x64\n")
            with self.assertRaisesRegex(ArchitectureError, "marker"):
                installed_platform(root / "app")
            marker.write_text("win-arm64\n")
            receipt = root / "app/installed-release.json"
            receipt.write_text(json.dumps({"platform": "win-x64"}))
            with self.assertRaisesRegex(ArchitectureError, "disagrees"):
                installed_platform(root / "app")
            receipt.unlink()
            (root / "app/engine/python312.dll").write_bytes(pe_header("x64"))
            with self.assertRaisesRegex(ArchitectureError, "component"):
                installed_platform(root / "app")

    @unittest.skipUnless(os.name == "nt", "Native Windows API verification requires Windows")
    def test_actual_windows_api_matches_the_running_native_executable(self):
        info = architecture_info()
        self.assertEqual(info["process_arch"], pe_architecture(sys.executable))
        self.assertIn(info["native_arch"], ("x64", "arm64", "x86"))
        self.assertEqual(info["emulated"], info["native_arch"] != info["process_arch"])
        self.assertIn(info["source"], ("IsWow64Process2", "GetNativeSystemInfo+process_PE", "IsWow64Process2+process_PE",
                                      "IsWow64Process2+GetProcessInformation(ProcessMachineTypeInfo)"))


if __name__ == "__main__":
    unittest.main()
