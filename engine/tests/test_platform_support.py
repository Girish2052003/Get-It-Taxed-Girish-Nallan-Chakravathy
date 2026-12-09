"""Automatic detection is separate from delivered/native execution acceptance."""
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from getittaxed import architecture


def elf_image(machine, *, bits=64, byte_order="little"):
    """Independent ELF metadata fixture, not an executable or a native test."""
    value = bytearray(64 if bits == 64 else 52)
    value[:7] = b"\x7fELF" + bytes((2 if bits == 64 else 1, 1 if byte_order == "little" else 2, 1))
    endian = "<" if byte_order == "little" else ">"
    struct.pack_into(endian + "HHI", value, 16, 2, machine, 1)
    struct.pack_into(endian + "H", value, 52 if bits == 64 else 40, len(value))
    return bytes(value)


class BroaderArchitectureDetectionTests(unittest.TestCase):
    def test_big_endian_x86_is_not_admitted_as_supported_payload(self):
        for machine, bits in ((3, 32), (62, 64)):
            with self.subTest(machine=machine), self.assertRaises(architecture.ArchitectureError):
                architecture.binary_identity(io.BytesIO(elf_image(machine, bits=bits, byte_order="big")))

    def test_big_endian_arm_is_distinct_from_little_endian_release(self):
        self.assertEqual(architecture.linux_process_architecture(io.BytesIO(elf_image(183, byte_order="big"))),
                         "arm64be")
        with self.assertRaises(architecture.ArchitectureError):
            architecture.validate_payload_platform("linux-arm64", lambda _: io.BytesIO(elf_image(183, byte_order="big")))

    def test_known_arm32_and_riscv_binaries_do_not_become_supported_packages(self):
        for machine, bits, expected in ((40, 32, "arm32"), (243, 32, "riscv32"), (243, 64, "riscv64")):
            with self.subTest(architecture=expected):
                self.assertEqual(architecture.linux_process_architecture(io.BytesIO(elf_image(machine, bits=bits))), expected)
                with self.assertRaises(architecture.ArchitectureError):
                    architecture.validate_platform("linux-" + expected)

    def test_riscv_64_bit_instruction_set_with_32_bit_abi_is_explicitly_unsupported(self):
        value = bytearray(elf_image(243, bits=32))
        struct.pack_into("<I", value, 36, 0x20)  # EF_RISCV_RV64ILP32, not RV32.
        with self.assertRaises(architecture.ArchitectureError):
            architecture.linux_process_architecture(io.BytesIO(value))

    def test_truncated_64_bit_header_raises_identity_error(self):
        for size in (52, 53, 60):
            with self.subTest(size=size), self.assertRaises(architecture.ArchitectureError):
                architecture.binary_identity(io.BytesIO(elf_image(62)[:size]))

    def test_known_unimplemented_linux_processors_remain_visible_to_hardware_discovery(self):
        for machine, architecture_name in (("armv7l", "arm32"), ("armv8l", "arm32"), ("riscv32", "riscv32"), ("riscv64", "riscv64")):
            with self.subTest(machine=machine), patch.object(architecture.os, "name", "posix"), \
                    patch.object(architecture.platform, "system", return_value="Linux"), \
                    patch.object(architecture.platform, "machine", return_value=machine), \
                    patch.object(architecture, "linux_process_architecture", return_value=architecture_name):
                observed = architecture.architecture_info()
            self.assertEqual(observed["native_arch"], architecture_name)
            self.assertEqual(observed["process_arch"], architecture_name)
            self.assertIsNone(observed["emulated"])
            self.assertIsNone(observed["native_platform"])
            self.assertIsNone(observed["process_platform"])


class PlatformPrerequisiteTests(unittest.TestCase):
    def linux(self, native="x64"):
        return {"system": "Linux", "native_arch": native, "process_arch": native,
                "native_platform": "linux-x64" if native == "x64" else None,
                "process_platform": "linux-x64" if native == "x64" else None,
                "emulated": False, "source": "synthetic host observations"}

    def test_distribution_fields_are_parsed_as_data_and_duplicates_rejected(self):
        from getittaxed.platform_support import parse_os_release
        result = parse_os_release('ID=sample\nID_LIKE="debian linux"\nVERSION_ID="14"\nPRETTY_NAME="sample $(echo no)"\n')
        self.assertEqual(result["id"], "sample")
        self.assertEqual(result["id_like"], ["debian", "linux"])
        self.assertEqual(result["version_id"], "14")
        self.assertEqual(result["name"], "sample $(echo no)")
        with self.assertRaises(ValueError):
            parse_os_release('ID=one\nID=two\n')
        self.assertEqual(parse_os_release('ID=sample\nID_LIKE=\n')["id_like"], [])

    def test_libc_facts_distinguish_glibc_musl_and_unobservable(self):
        from getittaxed.platform_support import observe_linux_libc
        with tempfile.TemporaryDirectory() as temporary:
            maps = Path(temporary) / "maps"
            maps.write_text('7f00-7f10 r-xp 0 00:01 1 /lib/ld-musl-x86_64.so.1\n')
            with patch("getittaxed.platform_support.os.confstr", return_value="glibc 2.41", create=True):
                self.assertEqual(observe_linux_libc(maps)["name"], "glibc")
                self.assertEqual(observe_linux_libc(maps)["version"], "2.41")
            with patch("getittaxed.platform_support.os.confstr", side_effect=ValueError, create=True):
                result = observe_linux_libc(maps)
                self.assertEqual(result["name"], "musl")
                self.assertIsNone(result["version"])
                maps.write_text('no loader metadata\n')
                self.assertEqual(observe_linux_libc(maps)["name"], "unknown")

    def test_missing_linux_desktop_libraries_do_not_become_compatible(self):
        from getittaxed.platform_support import discover_platform_support
        observations = {"status": "observed", "libraries": [{"name": "X11", "soname": "libX11.so.6", "status": "unavailable"}], "warnings": []}
        with tempfile.TemporaryDirectory() as temporary:
            release = Path(temporary) / "os-release"
            release.write_text('ID=sample\nVERSION_ID=1\nPRETTY_NAME="Sample Linux"\n')
            with patch("getittaxed.platform_support.observe_linux_libc", return_value={"name": "glibc", "version": "2.41", "source": "fixture"}), \
                    patch("getittaxed.platform_support.observe_linux_desktop_libraries", return_value=observations):
                result = discover_platform_support(self.linux(), os_release_path=release)
        self.assertEqual(result["status"], "prerequisites_missing")
        self.assertEqual(result["linux"]["distribution"]["name"], "Sample Linux")
        self.assertFalse(result["execution_verified"])
        self.assertTrue(any("libX11.so.6" in warning for warning in result["warnings"]))

    def test_musl_or_unknown_libc_never_claims_glibc_package_compatibility(self):
        from getittaxed.platform_support import discover_platform_support
        for family, expected in (("musl", "incompatible"), ("unknown", "incomplete")):
            with self.subTest(family=family), patch("getittaxed.platform_support.observe_linux_libc", return_value={"name": family, "version": None, "source": "fixture"}), \
                    patch("getittaxed.platform_support.observe_linux_desktop_libraries", return_value={"status": "observed", "libraries": [], "warnings": []}):
                result = discover_platform_support(self.linux())
            self.assertEqual(result["status"], expected)
            self.assertFalse(result["execution_verified"])

    def test_headless_observations_do_not_claim_native_launch_or_package_minimums(self):
        from getittaxed.platform_support import discover_platform_support
        libraries = {"status": "observed", "libraries": [
            {"name": name, "soname": soname, "status": "loadable"}
            for name, soname in (("X11", "libX11.so.6"), ("ICE", "libICE.so.6"),
                                 ("SM", "libSM.so.6"), ("fontconfig", "libfontconfig.so.1"))], "warnings": []}
        with patch.dict(os.environ, {}, clear=True), \
                patch("getittaxed.platform_support.observe_linux_libc", return_value={"name": "glibc", "version": "2.17", "source": "fixture"}), \
                patch("getittaxed.platform_support.observe_linux_desktop_libraries", return_value=libraries):
            result = discover_platform_support(self.linux())
        self.assertEqual(result["status"], "prerequisites_observed")
        self.assertFalse(result["linux"]["display"]["x11_configured"])
        self.assertFalse(result["linux"]["display"]["connection_verified"])
        self.assertEqual(result["linux"]["package_minimum_versions"], "not_established_by_this_probe")
        self.assertFalse(result["execution_verified"])
        self.assertIn("still need verification", result["summary"])

    def test_unimplemented_processor_is_recognized_without_selecting_foreign_payload(self):
        from getittaxed.platform_support import discover_platform_support
        result = discover_platform_support({"system": "Linux", "native_arch": "riscv64", "process_arch": "riscv64", "native_platform": None, "process_platform": None})
        self.assertEqual(result["status"], "not_implemented")
        self.assertIsNone(result["native_payload"])
        self.assertIn("riscv64", result["summary"])
        self.assertFalse(result["execution_verified"])

    def test_timed_out_and_malformed_library_probe_remain_unknown(self):
        from getittaxed.platform_support import observe_linux_desktop_libraries
        for output, error in ((None, "time budget exceeded"), ('{"libraries": []}', None), ('not json', None)):
            with self.subTest(output=output), patch("getittaxed.platform_support.bounded_command", return_value=(output, error)):
                result = observe_linux_desktop_libraries()
            self.assertEqual(result["status"], "unknown")
            self.assertTrue(result["warnings"])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Actual Linux shared libraries require Linux")
    def test_actual_library_probe_completes_with_explicit_results_for_every_requirement(self):
        from getittaxed.platform_support import observe_linux_desktop_libraries
        result = observe_linux_desktop_libraries()
        self.assertEqual(result["status"], "observed", result["warnings"])
        self.assertEqual({row["soname"] for row in result["libraries"]},
                         {"libX11.so.6", "libICE.so.6", "libSM.so.6", "libfontconfig.so.1"})
        self.assertTrue(all(row["status"] in {"loadable", "unavailable"} for row in result["libraries"]))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Actual Linux shared libraries require Linux")
    def test_imported_engine_can_probe_from_an_unrelated_directory_without_pythonpath(self):
        # Source tools and embedding hosts can import the engine by sys.path
        # without exporting that path to subprocesses. The actual probe must
        # still load its own package, never a package in the caller's directory.
        engine = str(Path(architecture.__file__).resolve().parents[1])
        program = (
            "import sys,json; sys.path.insert(0,sys.argv[1]); "
            "from getittaxed.platform_support import observe_linux_desktop_libraries; "
            "print(json.dumps(observe_linux_desktop_libraries()))"
        )
        environment = dict(os.environ)
        environment.pop("PYTHONPATH", None)
        with tempfile.TemporaryDirectory() as temporary:
            shadow = Path(temporary) / "getittaxed"
            shadow.mkdir()
            (shadow / "__init__.py").write_text("raise RuntimeError('Caller directory must not supply the probe package')\n")
            process = subprocess.run([sys.executable, "-B", "-c", program, engine],
                                     cwd=temporary, env=environment, capture_output=True,
                                     text=True, timeout=15, check=True)
        result = json.loads(process.stdout)
        self.assertEqual(result["status"], "observed", result["warnings"])
        self.assertEqual({row["soname"] for row in result["libraries"]},
                         {"libX11.so.6", "libICE.so.6", "libSM.so.6", "libfontconfig.so.1"})
        self.assertTrue(all(row["status"] in {"loadable", "unavailable"} for row in result["libraries"]))

    def test_hardware_discovery_carries_platform_prerequisites_without_changing_settings(self):
        from getittaxed import hardware
        with tempfile.TemporaryDirectory() as temporary:
            result = hardware.discover_hardware(temporary)
        self.assertIn("platform_support", result)
        self.assertFalse(result["platform_support"]["execution_verified"])
        self.assertIn("platform", result)
        self.assertEqual(result["operating_system"]["application_payload"], result["compatibility"])


if __name__ == "__main__":
    unittest.main()
