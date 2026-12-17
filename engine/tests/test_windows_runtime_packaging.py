"""Synthetic PE boundary tests; actual native acceptance runs only in Windows CI."""
import copy
import hashlib
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from engine.tests.update_fixtures import write_payload
from engine.tests.test_architecture import _Function


REPOSITORY = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("windows_runtime_build", REPOSITORY / "scripts/windows_runtime.py")
RUNTIME = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RUNTIME)


def pe_fixture(machine, imports=(), delayed=()):
    """Minimal inert PE-like bytes for parser tests; never executed as a binary."""
    data = bytearray(2560)
    data[:2] = b"MZ"
    pe, optional = 128, 152
    directory = optional + (96 if machine == 0x14C else 112)
    struct.pack_into("<I", data, 0x3C, pe)
    data[pe:pe + 4] = b"PE\0\0"
    struct.pack_into("<HH", data, pe + 4, machine, 1)
    struct.pack_into("<H", data, pe + 20, 240)
    struct.pack_into("<H", data, optional, 0x10B if machine == 0x14C else 0x20B)
    struct.pack_into("<I", data, directory - 4, 16)
    struct.pack_into("<IIII", data, optional + 240 + 8, 2048, 0x1000, 2048, 512)
    if imports:
        struct.pack_into("<II", data, directory + 8, 0x1000, (len(imports) + 1) * 20)
        name_offset = 768
        for index, name in enumerate(imports):
            value = name.encode("ascii") + b"\0"
            data[name_offset:name_offset + len(value)] = value
            struct.pack_into("<IIIII", data, 512 + index * 20, 0, 0, 0, 0x1000 + name_offset - 512, 0)
            name_offset += len(value)
    if delayed:
        struct.pack_into("<II", data, directory + 13 * 8, 0x1180, (len(delayed) + 1) * 32)
        name_offset = 1280
        for index, name in enumerate(delayed):
            value = name.encode("ascii") + b"\0"
            data[name_offset:name_offset + len(value)] = value
            struct.pack_into("<IIIIIIII", data, 896 + index * 32, 1, 0x1000 + name_offset - 512, 0, 0, 0, 0, 0, 0)
            name_offset += len(value)
    return bytes(data)


class WindowsRuntimePackagingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_windows_10_build_floor_matches_installer_launcher_desktop_and_updater(self):
        from getittaxed.architecture import WINDOWS_10_FIRST_BUILD
        setup = (REPOSITORY / "packaging/installer.iss").read_text(encoding="utf-8-sig")
        launcher = (REPOSITORY / "packaging/Launcher.cs").read_text(encoding="utf-8-sig")
        desktop = (REPOSITORY / "desktop/GetItTaxed.Desktop/App.xaml.cs").read_text(encoding="utf-8-sig")
        self.assertEqual(WINDOWS_10_FIRST_BUILD, 10240)
        self.assertIn(f"MinVersion=10.0.{WINDOWS_10_FIRST_BUILD}", setup.splitlines())
        self.assertIn(f"os.Build < {WINDOWS_10_FIRST_BUILD}", launcher)
        self.assertIn(f"IsWindowsVersionAtLeast(10, 0, {WINDOWS_10_FIRST_BUILD})", desktop)
        self.assertNotIn("IsDotNetInstalled(net481", setup)
        self.assertNotIn("22621", setup + launcher + desktop)
        # The ARM64 bootstrap must still work when app/ is unavailable.
        arm_project = (REPOSITORY / "packaging/Launcher.Arm64.csproj").read_text(encoding="utf-8-sig")
        self.assertIn("<SelfContained>true</SelfContained>", arm_project)
        self.assertIn("<PublishSingleFile>true</PublishSingleFile>", arm_project)
        self.assertIn("<IncludeNativeLibrariesForSelfExtract>true</IncludeNativeLibrariesForSelfExtract>", arm_project)

    def engine_metadata(self, foreign):
        value = copy.deepcopy(RUNTIME.runtime_metadata("arm64"))
        value["unused_foreign_files"]["vcruntime140_1.dll"]["sha256"] = hashlib.sha256(foreign).hexdigest()
        return value

    def population(self, architecture="arm64"):
        native = pe_fixture(RUNTIME.MACHINES[architecture])
        files = ["GetItTaxed.Launcher.exe", "app/GetItTaxed.Desktop.exe", "app/coreclr.dll",
                 "app/clrjit.dll", "app/hostfxr.dll", "app/engine/python.exe", "app/engine/python312.dll",
                 "app/engine/python3.dll", "app/engine/msvcp140.dll", "app/engine/vcruntime140.dll",
                 "app/engine/Lib/site-packages/_duckdb.cp312.pyd",
                 "app/engine/Lib/site-packages/_cffi_backend.cp312.pyd",
                 "app/engine/Lib/site-packages/lxml/etree.cp312.pyd",
                 "app/engine/Lib/site-packages/cryptography/hazmat/bindings/_rust.pyd"]
        for name in files:
            self.write(name, native)
        self.write("app/engine/getittaxed/release-platform.txt", ("win-" + architecture + "\n").encode())
        return files

    def test_native_architecture_comes_from_pe_not_filename(self):
        path = self.write("claims-arm64.exe", pe_fixture(0x8664))
        with self.assertRaisesRegex(ValueError, "not native arm64"):
            RUNTIME.require_pe_architecture(path, "arm64")
        self.assertEqual(RUNTIME.require_pe_architecture(path, "x64")["machine"], 0x8664)

    def test_x86_requirements_preserve_every_dependency_except_unavailable_legacy_reader(self):
        path = self.write("requirements.txt", b"duckdb==1.4.3\nxlrd==2.0.2\nlxml==6.0.2\ncryptography==46.0.3\n")
        selected, excluded = RUNTIME.select_requirements(path, "x86")
        self.assertEqual(selected, "xlrd==2.0.2\nlxml==6.0.2\ncryptography==46.0.3\n")
        self.assertEqual(excluded, ["duckdb==1.4.3"])
        self.assertEqual(RUNTIME.select_requirements(path, "x64"), (path.read_text(), []))
        path.write_text("duckdb>=1.4.3\nlxml==6.0.2\n")
        with self.assertRaisesRegex(ValueError, "pinned"):
            RUNTIME.select_requirements(path, "x86")

    def test_x86_execution_on_x64_is_separate_from_native_32bit_windows(self):
        observed = {"native_arch": "x64", "process_arch": "x86", "emulated": True}
        with self.assertRaises(ValueError):
            RUNTIME.require_execution(observed, "x86")
        self.assertEqual(RUNTIME.require_execution(observed, "x86", True), "wow64_compatibility")
        self.assertEqual(RUNTIME.require_execution({"native_arch": "x86", "process_arch": "x86", "emulated": False}, "x86"), "native")
        for altered in ({**observed, "emulated": False}, {**observed, "native_arch": "arm64"},
                        {**observed, "process_arch": "x64"}):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                RUNTIME.require_execution(altered, "x86", True)

    def test_x86_population_uses_real_native_dependencies_without_legacy_duckdb(self):
        self.population("x86")
        legacy = self.root / "app/engine/Lib/site-packages/_duckdb.cp312.pyd"
        legacy.unlink()
        self.assertTrue(RUNTIME.verify_binary_population(self.root, "x86"))
        self.write("app/engine/Lib/site-packages/lxml/etree.cp312.pyd", pe_fixture(0x8664))
        with self.assertRaisesRegex(ValueError, "not native x86"):
            RUNTIME.verify_binary_population(self.root, "x86")

    def test_diagnostic_pe_mode_reports_mismatch_without_changing_acceptance(self):
        path = self.write("foreign-crt.dll", pe_fixture(0x8664, ["VCRUNTIME140.dll"]))
        command = [sys.executable, str(REPOSITORY / "scripts/windows_runtime.py")]
        diagnostic = subprocess.run(command + ["inspect-pe", "--architecture", "arm64", "--file", str(path)],
                                    capture_output=True, text=True, timeout=30, check=True)
        metadata = json.loads(diagnostic.stdout)
        self.assertFalse(metadata["target_machine_matches"])
        self.assertEqual(metadata["imports"], ["vcruntime140.dll"])
        rejected = subprocess.run(command + ["pe", "--architecture", "arm64", "--file", str(path)],
                                  capture_output=True, text=True, timeout=30)
        self.assertNotEqual(rejected.returncode, 0)

    def test_direct_and_delayed_runtime_imports_are_read(self):
        image = RUNTIME.pe_image(pe_fixture(0xAA64, ["MSVCP140.dll"], ["VCRUNTIME140_1.dll"]))
        self.assertEqual(image["imports"], ["msvcp140.dll", "vcruntime140_1.dll"])
        with self.assertRaisesRegex(ValueError, "header|Truncated"):
            RUNTIME.pe_image(b"MZ" + b"\0" * 20)

    def test_only_exact_unreferenced_foreign_extra_may_be_removed(self):
        foreign = pe_fixture(0x8664)
        self.write("vcruntime140_1.dll", foreign)
        self.write("python.exe", pe_fixture(0xAA64, ["vcruntime140.dll"]))
        with patch.object(RUNTIME, "runtime_metadata", return_value=self.engine_metadata(foreign)):
            result = RUNTIME.prepare_engine(self.root, "arm64")
        self.assertFalse((self.root / "vcruntime140_1.dll").exists())
        self.assertEqual(result["removed_unused_foreign_files"][0]["file"], "vcruntime140_1.dll")
        self.write("vcruntime140_1.dll", foreign + b"changed")
        with patch.object(RUNTIME, "runtime_metadata", return_value=self.engine_metadata(foreign)):
            with self.assertRaisesRegex(ValueError, "differs from"):
                RUNTIME.prepare_engine(self.root, "arm64")

    def test_referenced_foreign_runtime_is_not_deleted_or_ignored(self):
        foreign = pe_fixture(0x8664)
        self.write("vcruntime140_1.dll", foreign)
        for delayed in (False, True):
            with self.subTest(delayed=delayed):
                arguments = {"delayed" if delayed else "imports": ["VCRUNTIME140_1.dll"]}
                self.write("dependent.pyd", pe_fixture(0xAA64, **arguments))
                with patch.object(RUNTIME, "runtime_metadata", return_value=self.engine_metadata(foreign)):
                    with self.assertRaisesRegex(ValueError, "still imported"):
                        RUNTIME.prepare_engine(self.root, "arm64")
                self.assertTrue((self.root / "vcruntime140_1.dll").exists())

    def crt_metadata(self, foreign):
        metadata = copy.deepcopy(RUNTIME.runtime_metadata("arm64"))
        metadata["crt_unused_foreign_files"]["vcruntime140_1.dll"]["sha256"] = hashlib.sha256(foreign).hexdigest()
        return metadata

    def test_reviewed_foreign_crt_requires_exact_bytes_and_records_payload_proof(self):
        foreign = pe_fixture(0x8664)
        self.write("crt/vcruntime140_1.dll", foreign)
        self.write("crt/msvcp140.dll", pe_fixture(0xAA64, ["vcruntime140.dll"]))
        self.write("payload/engine/python.exe", pe_fixture(0xAA64, ["vcruntime140.dll"]))
        with patch.object(RUNTIME, "runtime_metadata", return_value=self.crt_metadata(foreign)):
            preflight = RUNTIME.reviewed_crt_exclusions(self.root / "crt", "arm64")
            self.assertFalse(preflight["payload_checked"])
            accepted = RUNTIME.reviewed_crt_exclusions(self.root / "crt", "arm64", self.root / "payload")
            self.assertTrue(accepted["payload_checked"])
            self.assertEqual(accepted["exclusions"][0]["payload_files_checked"], 1)
            self.assertEqual(accepted["exclusions"][0]["sha256"], hashlib.sha256(foreign).hexdigest())
            self.write("crt/vcruntime140_1.dll", foreign + b"changed")
            with self.assertRaisesRegex(ValueError, "not the exact reviewed"):
                RUNTIME.reviewed_crt_exclusions(self.root / "crt", "arm64", self.root / "payload")

    def test_crt_and_payload_direct_or_delayed_imports_prevent_exclusion(self):
        foreign = pe_fixture(0x8664)
        self.write("crt/vcruntime140_1.dll", foreign)
        for population in ("crt", "payload"):
            for delayed in (False, True):
                with self.subTest(population=population, delayed=delayed):
                    self.write("crt/dependent.dll", pe_fixture(0xAA64))
                    self.write("payload/dependent.dll", pe_fixture(0xAA64))
                    options = {"delayed" if delayed else "imports": ["VCRUNTIME140_1.dll"]}
                    self.write(population + "/dependent.dll", pe_fixture(0xAA64, **options))
                    with patch.object(RUNTIME, "runtime_metadata", return_value=self.crt_metadata(foreign)):
                        with self.assertRaisesRegex(ValueError, "still imported"):
                            RUNTIME.reviewed_crt_exclusions(self.root / "crt", "arm64", self.root / "payload")

    def test_native_x64_crt_is_retained_and_unknown_foreign_file_is_rejected(self):
        self.write("crt/vcruntime140_1.dll", pe_fixture(0x8664))
        self.assertEqual(RUNTIME.reviewed_crt_exclusions(self.root / "crt", "x64")["exclusions"], [])
        self.write("crt/unreviewed.dll", pe_fixture(0xAA64))
        with self.assertRaisesRegex(ValueError, "not the exact reviewed"):
            RUNTIME.reviewed_crt_exclusions(self.root / "crt", "x64")

    def test_full_population_rejects_mixed_machine_and_missing_cpp_runtime(self):
        self.population()
        values = RUNTIME.verify_binary_population(self.root, "arm64")
        self.assertEqual(len(values), 14)
        self.write("app/engine/wrong-architecture.dll", pe_fixture(0x8664))
        with self.assertRaisesRegex(ValueError, "not native arm64"):
            RUNTIME.verify_binary_population(self.root, "arm64")
        (self.root / "app/engine/wrong-architecture.dll").unlink()
        self.write("app/engine/Lib/site-packages/_duckdb.cp312.pyd", pe_fixture(0xAA64, ["msvcp140_2.dll"]))
        with self.assertRaisesRegex(ValueError, "not bundled locally"):
            RUNTIME.verify_binary_population(self.root, "arm64")

    def test_emulation_is_explicit_and_never_reported_as_native(self):
        emulated = {"native_arch": "arm64", "process_arch": "x64", "emulated": True}
        with self.assertRaisesRegex(ValueError, "without emulation"):
            RUNTIME.require_execution(emulated, "x64")
        self.assertEqual(RUNTIME.require_execution(emulated, "x64", True), "emulated_compatibility")
        with self.assertRaisesRegex(ValueError, "without emulation"):
            RUNTIME.require_execution(emulated, "arm64", True)
        native = {"native_arch": "arm64", "process_arch": "arm64", "emulated": False}
        self.assertEqual(RUNTIME.require_execution(native, "arm64", True), "native")

    def test_arm_clr_execution_of_x64_managed_launcher_is_separate_from_payload(self):
        image = bytearray(pe_fixture(0x8664))
        struct.pack_into("<II", image, 264 + 14 * 8, 0x1500, 72)
        struct.pack_into("<I", image, 1792, 72)
        struct.pack_into("<I", image, 1792 + 16, 1)
        parsed = RUNTIME.pe_image(image)
        self.assertTrue(parsed["managed_il"])
        self.assertFalse(parsed["portable_il"])
        observed = {"native_arch": "arm64", "process_arch": "arm64", "emulated": False,
                    "source": "IsWow64Process2+GetProcessInformation(ProcessMachineTypeInfo)", "runtime_major": 4, "launcher_pe_arch": "x64",
                    "launcher_managed_il": True, "launcher_execution_mode": "native_arm64_managed_bootstrap"}
        self.assertEqual(RUNTIME.require_launcher_execution(observed, "x64", parsed, True), "native_arm64_managed_bootstrap")
        # An ARM64 bootstrap does not establish x64 native application execution.
        with self.assertRaisesRegex(ValueError, "without emulation"):
            RUNTIME.require_launcher_execution(observed, "x64", parsed, False)
        with self.assertRaisesRegex(ValueError, "without emulation"):
            RUNTIME.require_execution(observed, "x64", True)
        self.assertEqual(RUNTIME.require_execution({"native_arch": "arm64", "process_arch": "x64", "emulated": True}, "x64", True), "emulated_compatibility")
        for field, value in (("source", "filename"), ("source", "IsWow64Process2"),
                             ("runtime_major", 10), ("emulated", True), ("process_arch", "x86")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                RUNTIME.require_launcher_execution({**observed, field: value}, "x64", parsed, True)
        with self.assertRaisesRegex(ValueError, "managed-IL"):
            RUNTIME.require_launcher_execution(observed, "x64", {**parsed, "managed_il": False}, True)
        with self.assertRaisesRegex(ValueError, "deployed launcher PE"):
            RUNTIME.require_launcher_execution(observed, "arm64", parsed, True)
        with self.assertRaisesRegex(ValueError, "execution-mode"):
            RUNTIME.require_launcher_execution({**observed, "launcher_execution_mode": "native"}, "x64", parsed, True)

    def test_launcher_mode_still_requires_matching_native_and_deployed_identity(self):
        for architecture in ("x64", "arm64"):
            with self.subTest(architecture=architecture):
                image = RUNTIME.pe_image(pe_fixture(RUNTIME.MACHINES[architecture]))
                observed = {"native_arch": architecture, "process_arch": architecture, "emulated": False,
                    "launcher_pe_arch": architecture, "launcher_managed_il": False, "launcher_execution_mode": "native"}
                self.assertEqual(RUNTIME.require_launcher_execution(observed, architecture, image), "native")
                with self.assertRaisesRegex(ValueError, "deployed launcher PE"):
                    RUNTIME.require_launcher_execution({**observed, "launcher_pe_arch": "x86"}, architecture, image)

    def test_portable_dotnet_libraries_do_not_disguise_anycpu_launcher(self):
        self.population()
        portable = bytearray(pe_fixture(0x14C))
        struct.pack_into("<II", portable, 248 + 14 * 8, 0x1500, 72)
        struct.pack_into("<I", portable, 1792, 72)
        struct.pack_into("<I", portable, 1792 + 16, 1)  # ILONLY, no 32-bit/preferred/native code flags.
        self.write("app/PortableFacade.dll", portable)
        result = RUNTIME.verify_binary_population(self.root, "arm64")
        self.assertEqual(result["app/PortableFacade.dll"]["kind"], "portable_managed_il")
        self.write("GetItTaxed.Launcher.exe", portable)
        with self.assertRaisesRegex(ValueError, "not native arm64"):
            RUNTIME.verify_binary_population(self.root, "arm64")

    def test_manifest_binds_architecture_marker_and_legacy_default(self):
        write_payload(self.root, "win-arm64")
        marker = self.write("app/engine/getittaxed/release-platform.txt", b"win-arm64\n")
        command = [sys.executable, str(REPOSITORY / "scripts/package_manifest.py"), str(self.root), "--version", "0.3.0"]
        mismatch = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertFalse((self.root / "manifest.json").exists())
        subprocess.run(command + ["--platform", "win-arm64"], capture_output=True, check=True, timeout=30)
        manifest = json.loads((self.root / "manifest.json").read_text())
        self.assertEqual(manifest["platform"], "win-arm64")
        self.assertEqual(manifest["min_engine_version"], "0.3.0")
        self.assertEqual(manifest["files"]["app/engine/getittaxed/release-platform.txt"], hashlib.sha256(marker.read_bytes()).hexdigest())
        marker.write_bytes(b"win-x64\n")
        relabeled = subprocess.run(command, capture_output=True, timeout=30)
        self.assertNotEqual(relabeled.returncode, 0, "A changed marker cannot relabel native ARM64 application bytes")
        self.assertEqual(json.loads((self.root / "manifest.json").read_text())["platform"], "win-arm64")
        write_payload(self.root, "win-x64")
        subprocess.run(command, capture_output=True, check=True, timeout=30)
        manifest = json.loads((self.root / "manifest.json").read_text())
        self.assertEqual((manifest["platform"], manifest["min_engine_version"]), ("win-x64", "0.1.0"))


class WindowsMachineProbeTests(unittest.TestCase):
    def functions(self):
        # Execute the exact standard-library definition sent to the packaged
        # interpreter as well as the host implementation; no native claim.
        namespace = {}
        exec(RUNTIME.ENGINE_PROBE.split("\nimport json,os,sys\n", 1)[0], namespace)
        return (RUNTIME.measure_windows_process, namespace["measure_windows_process"])

    def kernel(self, native, wow, actual=None, *, succeeds=True):
        def wow_query(handle, process, host):
            self.assertEqual(handle, 42)
            process._obj.value, host._obj.value = wow, native
            return 1
        kernel = SimpleNamespace(GetCurrentProcess=_Function(lambda: 42), IsWow64Process2=_Function(wow_query))
        if actual is not None:
            def query(handle, kind, information, size):
                self.assertEqual((handle, kind, size), (42, 9, 8))
                information._obj.ProcessMachine = actual
                information._obj.MachineAttributes = 1
                return int(succeeds)
            kernel.GetProcessInformation = _Function(query)
        return kernel

    def test_actual_process_machine_resolves_zero_wow64_without_weakening_native_gate(self):
        for function in self.functions():
            with self.subTest(implementation=function.__module__):
                observed = function(self.kernel(0xaa64, 0, 0x8664))
                self.assertEqual((observed["native_arch"], observed["process_arch"], observed["emulated"]), ("arm64", "x64", True))
                self.assertEqual((observed["wow64_process_machine"], observed["explicit_process_machine"]), (0, 0x8664))
                with self.assertRaisesRegex(ValueError, "without emulation"):
                    RUNTIME.require_execution(observed, "x64")
                self.assertEqual(RUNTIME.require_execution(observed, "x64", True), "emulated_compatibility")
                with self.assertRaises(ValueError):
                    RUNTIME.require_execution(observed, "arm64", True)

    def test_older_windows_10_native_probe_pairs_api_and_process_pe(self):
        def native_query(info):
            info._obj[0] = 9
        kernel = SimpleNamespace(GetCurrentProcess=_Function(lambda: 42),
                                 GetNativeSystemInfo=_Function(native_query))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "python.exe"
            for function in self.functions():
                with patch.object(sys, "executable", str(path)), patch.object(
                        sys, "getwindowsversion", create=True) as version:
                    path.write_bytes(pe_fixture(0x8664))
                    version.return_value = SimpleNamespace(platform_version=(10, 0, 10240))
                    self.assertEqual(RUNTIME.require_execution(function(kernel), "x64"), "native")
                    version.return_value = SimpleNamespace(platform_version=(10, 0, 19045))
                    with self.assertRaises(OSError):
                        function(kernel)
                    self.assertIsNone(function(self.kernel(0xaa64, 0))["emulated"])
                    path.write_bytes(pe_fixture(0xaa64))
                    self.assertEqual(RUNTIME.require_execution(function(self.kernel(0xaa64, 0)), "arm64"), "native")
                    version.return_value = SimpleNamespace(platform_version=(10, 0, 22000))
                    self.assertIsNone(function(self.kernel(0xaa64, 0))["emulated"])

    @patch.object(sys, "getwindowsversion", return_value=SimpleNamespace(platform_version=(10, 0, 22000)), create=True)
    def test_ambiguous_arm_and_unknown_explicit_machine_fail_but_older_x64_remains_valid(self, _version):
        for function in self.functions():
            for actual, succeeds in ((None, False), (0, True), (0xffff, True), (0xaa64, False)):
                with self.subTest(implementation=function.__module__, actual=actual, succeeds=succeeds):
                    observed = function(self.kernel(0xaa64, 0, actual, succeeds=succeeds))
                    self.assertEqual(observed["process_arch"], "unknown")
                    self.assertIsNone(observed["emulated"])
                    for target in ("x64", "arm64"):
                        with self.assertRaises(ValueError):
                            RUNTIME.require_execution(observed, target, True)
            for kernel in (self.kernel(0x8664, 0), self.kernel(0x8664, 0, 0, succeeds=False)):
                observed = function(kernel)
                self.assertEqual(RUNTIME.require_execution(observed, "x64"), "native")
            self.assertEqual(RUNTIME.require_execution(function(self.kernel(0xaa64, 0, 0xaa64)), "arm64"), "native")


if __name__ == "__main__":
    unittest.main()
