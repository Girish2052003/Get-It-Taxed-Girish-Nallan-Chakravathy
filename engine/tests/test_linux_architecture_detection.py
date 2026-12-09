"""Detection does not imply a built, executable, or accepted release payload."""
import io
import struct
import sys
import unittest
from unittest.mock import patch

from getittaxed.architecture import (
    ArchitectureError, SUPPORTED_PLATFORMS, architecture_info,
    binary_identity, linux_kernel_architecture, linux_process_architecture, matching_environment,
)


def header(machine, width=2, order=1, kind=2):
    size = 52 if width == 1 else 64
    value = bytearray(size)
    value[:7] = b"\x7fELF" + bytes((width, order, 1))
    endian = "<" if order == 1 else ">"
    struct.pack_into(endian + "HHI", value, 16, kind, machine, 1)
    struct.pack_into(endian + "H", value, 40 if width == 1 else 52, size)
    return bytes(value)


class LinuxArchitectureTests(unittest.TestCase):
    def test_kernel_names(self):
        for machine, expected in {
            "i586": "x86", "x86_64": "x64", "armv7l": "arm32",
            "armv7b": "arm32be", "ARMHF": "arm32",
            "aarch64": "arm64", "aarch64_be": "arm64be", "riscv64": "riscv64",
            "riscv32": "riscv32", "ppc64le": "ppc64le", "ppc64": "ppc64",
            "s390x": "s390x", "loongarch64": "loongarch64", "mips64el": "mips64el",
            "future-machine": "unknown",
        }.items():
            with self.subTest(machine=machine):
                self.assertEqual(linux_kernel_architecture(machine), expected)

    def test_observation_is_separate_from_release_admission(self):
        for machine, width, order, expected in (
            (62, 2, 1, "x64"), (183, 2, 1, "arm64"), (3, 1, 1, "x86"),
            (62, 1, 1, "x32"), (183, 2, 2, "arm64be"), (40, 1, 1, "arm32"),
            (183, 1, 1, "arm64-ilp32"), (40, 1, 2, "arm32be"),
            (243, 2, 1, "riscv64"), (243, 1, 1, "riscv32"),
            (21, 2, 1, "ppc64le"), (21, 2, 2, "ppc64"), (22, 2, 2, "s390x"),
            (258, 2, 1, "loongarch64"), (8, 1, 1, "mipsel"), (8, 2, 2, "mips64"),
        ):
            with self.subTest(architecture=expected):
                data = header(machine, width, order)
                self.assertEqual(linux_process_architecture(io.BytesIO(data)), expected)
                if expected in {"x64", "arm64", "x86"}:
                    self.assertEqual(binary_identity(io.BytesIO(data)), ("ELF", {expected}))
                else:
                    with self.assertRaises(ArchitectureError):
                        binary_identity(io.BytesIO(data))
                    self.assertNotIn("linux-" + expected, SUPPORTED_PLATFORMS)

    def test_bad_elf_metadata_fails_closed(self):
        for data in (header(62, 2, 2), header(62)[:52], header(183, 1, 2),
                     header(62, kind=1), header(65535), b"bad"):
            with self.subTest(data=data[:24]):
                with self.assertRaises(ArchitectureError):
                    linux_process_architecture(io.BytesIO(data))
                with self.assertRaises(ArchitectureError):
                    binary_identity(io.BytesIO(data))

    def test_unsupported_kernel_and_process_are_reported_but_not_admitted(self):
        with patch("getittaxed.architecture.os.name", "posix"), \
                patch("getittaxed.architecture.platform.system", return_value="Linux"), \
                patch("getittaxed.architecture.platform.machine", return_value="riscv64"), \
                patch("getittaxed.architecture.linux_process_architecture", return_value="riscv64") as observe:
            info = architecture_info()
        observe.assert_called_once_with("/proc/self/exe")
        self.assertEqual(info["native_arch"], "riscv64")
        self.assertEqual(info["process_arch"], "riscv64")
        self.assertIsNone(info["native_platform"])
        self.assertIsNone(info["process_platform"])
        self.assertIsNone(info["emulated"])

    def test_kernel_and_process_are_independent(self):
        with patch("getittaxed.architecture.os.name", "posix"), \
                patch("getittaxed.architecture.platform.system", return_value="Linux"), \
                patch("getittaxed.architecture.platform.machine", return_value="x86_64"), \
                patch("getittaxed.architecture.linux_process_architecture", return_value="x86"):
            info = architecture_info()
        self.assertEqual(info["native_platform"], "linux-x64")
        self.assertEqual(info["process_arch"], "x86")
        self.assertIsNone(info["process_platform"])
        self.assertIsNone(info["emulated"])

    def test_interpreter_fallback_is_observable_but_cannot_pass_the_execution_gate(self):
        with patch("getittaxed.architecture.os.name", "posix"), \
                patch("getittaxed.architecture.platform.system", return_value="Linux"), \
                patch("getittaxed.architecture.platform.machine", return_value="x86_64"), \
                patch("getittaxed.architecture.linux_process_architecture",
                      side_effect=[FileNotFoundError(), "x64"]) as observe:
            info = architecture_info()
        self.assertEqual([call.args for call in observe.call_args_list], [("/proc/self/exe",), (sys.executable,)])
        self.assertEqual(info["process_platform"], "linux-x64")
        self.assertIsNone(info["emulated"])
        self.assertFalse(matching_environment(info, "linux-x64"))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Requires actual Linux process executable metadata")
    def test_observes_the_actual_running_interpreter(self):
        info = architecture_info()
        self.assertEqual(info["process_arch"], linux_process_architecture("/proc/self/exe"))
        self.assertTrue(info["source"].endswith("; running process ELF"))
        self.assertIsNone(info["emulated"])
