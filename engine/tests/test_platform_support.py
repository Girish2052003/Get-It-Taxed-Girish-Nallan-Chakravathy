"""Automatic detection is separate from delivered/native execution acceptance."""
import io
import json
import os
from pathlib import Path
import struct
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
        self.assertEqual(architecture.binary_identity(io.BytesIO(elf_image(183, byte_order="big"))),
                         ("ELF", {"arm64be"}))
        with self.assertRaises(architecture.ArchitectureError):
            architecture.validate_payload_platform("linux-arm64", lambda _: io.BytesIO(elf_image(183, byte_order="big")))

    def test_known_arm32_candidate_and_unshipped_riscv_have_distinct_status(self):
        for machine, bits, expected in ((40, 32, "arm32"), (243, 32, "riscv32"), (243, 64, "riscv64")):
            with self.subTest(architecture=expected):
                self.assertEqual(architecture.binary_identity(io.BytesIO(elf_image(machine, bits=bits))), ("ELF", {expected}))
                if expected == "arm32":
                    self.assertIn(architecture.validate_platform("linux-arm32"), architecture.CANDIDATE_PLATFORMS)
                    self.assertNotIn("linux-arm32", architecture.ESTABLISHED_PACKAGE_TARGETS)
                else:
                    with self.assertRaises(architecture.ArchitectureError):
                        architecture.validate_platform("linux-" + expected)

    def test_known_unimplemented_linux_processors_remain_visible_to_hardware_discovery(self):
        for machine, architecture_name in (("armv7l", "arm32"), ("armv8l", "arm32"), ("riscv32", "riscv32"), ("riscv64", "riscv64")):
            with self.subTest(machine=machine), patch.object(architecture.os, "name", "posix"), \
                    patch.object(architecture.platform, "system", return_value="Linux"), \
                    patch.object(architecture.platform, "machine", return_value=machine), \
                    patch.object(architecture, "binary_architectures", return_value={architecture_name}):
                observed = architecture.architecture_info()
            self.assertEqual(observed["native_arch"], architecture_name)
            self.assertEqual(observed["process_arch"], architecture_name)
            self.assertFalse(observed["emulated"])
            expected = "linux-arm32" if architecture_name == "arm32" else None
            self.assertEqual(observed["native_platform"], expected)
            self.assertEqual(observed["process_platform"], expected)


if __name__ == "__main__":
    unittest.main()
