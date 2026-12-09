"""Synthetic ABI cases exercise selection logic; they are not native target acceptance."""
import io
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed import architecture, platform_support


def image(machine, *, bits=64, endian="little", flags=0, interpreter=None):
    order, size = ("<" if endian == "little" else ">"), (64 if bits == 64 else 52)
    stride = 56 if bits == 64 else 32
    name = interpreter.encode("ascii") + b"\0" if interpreter is not None else b""
    data = bytearray(size + (stride + len(name) if interpreter else 0))
    data[:7] = b"\x7fELF" + bytes((2 if bits == 64 else 1, 1 if endian == "little" else 2, 1))
    struct.pack_into(order + "HHI", data, 16, 2, machine, 1)
    struct.pack_into(order + "I", data, 48 if bits == 64 else 36, flags)
    struct.pack_into(order + "H", data, 52 if bits == 64 else 40, size)
    if interpreter:
        struct.pack_into(order + ("Q" if bits == 64 else "I"), data, 32 if bits == 64 else 28, size)
        struct.pack_into(order + "HH", data, 54 if bits == 64 else 42, stride, 1)
        if bits == 64:
            struct.pack_into(order + "IIQQQQQQ", data, size, 3, 0, size + stride, 0, 0, len(name), len(name), 1)
        else:
            struct.pack_into(order + "IIIIIIII", data, size, 3, size + stride, 0, 0, len(name), len(name), 0, 1)
        data[size + stride:] = name
    return bytes(data)


class LinuxPlatformDetectionTests(unittest.TestCase):
    def test_cpu_metadata_recognizes_arm_riscv_and_other_elf_ports_without_adding_payloads(self):
        cases = ((40, 32, "little", "arm32"), (40, 32, "big", "arm32be"),
                 (243, 32, "little", "riscv32"), (243, 64, "little", "riscv64"),
                 (21, 64, "little", "ppc64le"), (21, 64, "big", "ppc64"),
                 (22, 64, "big", "s390x"), (258, 64, "little", "loongarch64"))
        for machine, bits, endian, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(architecture.linux_process_architecture(io.BytesIO(image(machine, bits=bits, endian=endian))), expected)
        for target in ("linux-x86", "linux-riscv64", "linux-ppc64le", "linux-s390x"):
            with self.assertRaises(architecture.ArchitectureError):
                architecture.validate_platform(target)

    def test_elf_inspection_retains_arm_calling_convention_and_interpreter(self):
        data = image(40, bits=32, flags=0x5000400, interpreter="/lib/ld-linux-armhf.so.3")
        observed = architecture.elf_metadata(io.BytesIO(data))
        self.assertEqual(observed["architecture"], "arm32")
        self.assertEqual(observed["bits"], 32)
        self.assertEqual(observed["float_abi"], "hard")
        self.assertEqual(observed["interpreter"], "/lib/ld-linux-armhf.so.3")
        self.assertEqual(architecture.elf_metadata(io.BytesIO(image(40, bits=32, flags=0x5000200)))["float_abi"], "soft")

    def test_invalid_elf_abi_or_unbounded_interpreter_table_fails(self):
        samples = [image(62, bits=32, endian="big"), image(40, bits=64), image(243, endian="big"),
                   image(40, bits=32, flags=0x5000600)]
        table = bytearray(image(62, interpreter="/lib64/ld-linux-x86-64.so.2"))
        struct.pack_into("<Q", table, 32, 2**60)
        samples.append(table)
        missing_null = bytearray(image(62, interpreter="/lib64/ld-linux-x86-64.so.2"))
        missing_null[-1] = 65
        samples.append(missing_null)
        for data in samples:
            with self.subTest(data=bytes(data[:20])), self.assertRaises(architecture.ArchitectureError):
                architecture.elf_metadata(io.BytesIO(data))

    @unittest.skipIf(os.name == "nt", "Linux identity fixtures use POSIX paths")
    def test_recognized_unshipped_architectures_have_observations_without_update_targets(self):
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / "python"
            executable.write_bytes(image(243, bits=64))
            with patch.object(architecture.platform, "system", return_value="Linux"), \
                    patch.object(architecture.platform, "machine", return_value="riscv64"), \
                    patch.object(architecture, "_LINUX_PROCESS_EXECUTABLE", str(executable)):
                result = architecture.architecture_info()
            self.assertEqual(result["native_arch"], "riscv64")
            self.assertEqual(result["process_arch"], "riscv64")
            self.assertEqual(result["detected_process_platform"], "linux-riscv64")
            self.assertIsNone(result["process_platform"])
            self.assertFalse(platform_support.discover_platform(result)["application_payload"]["architecture_target_configured"])

    def test_os_release_is_parsed_as_bounded_data_never_shell(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "etc").mkdir()
            (root / "etc/os-release").write_text('NAME="Test Linux"\nID=example\nVERSION_ID="42"\nEVIL="$(touch bad)"\n', encoding="utf-8")
            executable = root / "python"
            executable.write_bytes(image(62, interpreter="/lib/ld-musl-x86_64.so.1"))
            abi = architecture.elf_metadata(executable)
            with patch.object(platform_support.os, "confstr", return_value=None, create=True), \
                    patch.object(platform_support, "elf_metadata", return_value=abi), \
                    patch.object(platform_support, "_read_text", return_value=(root / "etc/os-release").read_text()):
                result = platform_support._linux_environment()
            self.assertEqual(result["distribution"]["name"], "Test Linux")
            self.assertEqual(result["distribution"]["id"], "example")
            self.assertEqual(result["distribution"]["version_id"], "42")
            self.assertEqual(result["libc"]["name"], "musl")
            self.assertIsNone(result["libc"]["version"])
            self.assertFalse((root / "bad").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Actual Linux ELF/libc observation requires Linux")
    def test_actual_process_reports_measured_linux_abi(self):
        result = architecture.architecture_info()
        observed = platform_support.discover_platform(result)
        self.assertEqual(observed["executable_abi"]["architecture"], result["process_arch"])
        self.assertIn(observed["libc"]["name"], ("glibc", "musl", "unknown"))
        self.assertIsInstance(observed["distribution"], dict)
        self.assertIs(observed["execution_verified"], False)


if __name__ == "__main__":
    unittest.main()
