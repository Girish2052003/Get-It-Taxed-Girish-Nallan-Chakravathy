"""Measured OS/ABI identity is separate from availability of an application build."""
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed import architecture, hardware


def elf_image(machine=62, bits=64, endian="little", flags=0, interpreter=None):
    order = "<" if endian == "little" else ">"
    size, stride = (64, 56) if bits == 64 else (52, 32)
    image = bytearray(size + (stride if interpreter is not None else 0))
    image[:7] = b"\x7fELF" + bytes((2 if bits == 64 else 1, 1 if endian == "little" else 2, 1))
    struct.pack_into(order + "HHI", image, 16, 2, machine, 1)
    struct.pack_into(order + "I", image, 48 if bits == 64 else 36, flags)
    struct.pack_into(order + "H", image, 52 if bits == 64 else 40, size)
    if interpreter is not None:
        value = interpreter.encode("ascii") + b"\0"
        struct.pack_into(order + ("Q" if bits == 64 else "I"), image, 32 if bits == 64 else 28, size)
        struct.pack_into(order + "HH", image, 54 if bits == 64 else 42, stride, 1)
        if bits == 64:
            struct.pack_into(order + "IIQQQQQQ", image, size, 3, 0, len(image), 0, 0, len(value), len(value), 1)
        else:
            struct.pack_into(order + "IIIIIIII", image, size, 3, len(image), 0, 0, len(value), len(value), 0, 1)
        image.extend(value)
    return bytes(image)


class PlatformIdentityTests(unittest.TestCase):
    def test_linux_machine_families_are_recognized_without_publishing_a_payload(self):
        for machine, bits, endian, expected in (
            (3, 32, "little", "x86"), (40, 32, "little", "arm32"),
            (243, 64, "little", "riscv64"), (243, 32, "little", "riscv32"),
            (21, 64, "little", "ppc64le"), (21, 64, "big", "ppc64"),
            (22, 64, "big", "s390x"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(architecture.linux_process_architecture(io.BytesIO(elf_image(machine, bits, endian))), expected)
        self.assertNotIn("linux-riscv64", architecture.SUPPORTED_PLATFORMS)

    def test_elf_machine_class_and_byte_order_must_agree(self):
        for machine, bits, endian in ((62, 32, "little"), (62, 64, "big"),
                                     (3, 32, "big"), (40, 64, "little"), (22, 64, "little")):
            with self.subTest(machine=machine, bits=bits, endian=endian), self.assertRaises(architecture.ArchitectureError):
                architecture.binary_identity(io.BytesIO(elf_image(machine, bits, endian)))

    def test_arm_float_abi_and_dynamic_loader_are_observed(self):
        value = architecture.elf_metadata(io.BytesIO(elf_image(40, 32, flags=0x05000400, interpreter="/lib/ld-linux-armhf.so.3")))
        self.assertEqual((value["architecture"], value["bits"], value["byte_order"]), ("arm32", 32, "little"))
        self.assertEqual(value["float_abi"], "hard")
        self.assertEqual(value["interpreter"], "/lib/ld-linux-armhf.so.3")
        contradictory = elf_image(40, 32, flags=0x05000600)
        with self.assertRaises(architecture.ArchitectureError):
            architecture.elf_metadata(io.BytesIO(contradictory))

    def test_elf_loader_rejects_truncation_duplicate_or_unbounded_tables(self):
        original = elf_image(interpreter="/lib64/ld-linux-x86-64.so.2")
        for value in (original[:-1], original[:70]):
            with self.assertRaises(architecture.ArchitectureError):
                architecture.elf_metadata(io.BytesIO(value))
        malicious = bytearray(original)
        struct.pack_into("<Q", malicious, 32, 2**63)
        with self.assertRaises(architecture.ArchitectureError):
            architecture.elf_metadata(io.BytesIO(malicious))

    @unittest.skipIf(os.name == "nt", "Synthetic kernel/ELF observations require the POSIX detection path")
    def test_arm32_and_riscv_hosts_do_not_become_unknown_or_x64(self):
        for kernel, process, expected in (("armv7l", "arm32", "linux-arm32"),
                                          ("riscv64", "riscv64", "linux-riscv64"),
                                          ("aarch64", "arm32", "linux-arm64")):
            with patch.object(architecture.platform, "system", return_value="Linux"), \
                 patch.object(architecture.platform, "machine", return_value=kernel), \
                 patch.object(architecture, "linux_process_architecture", return_value=process):
                result = architecture.architecture_info()
            self.assertEqual(result["detected_native_platform"], expected)
            self.assertEqual(result["detected_process_platform"], "linux-" + process)
            self.assertEqual(result["process_arch"], process)
            if expected not in architecture.SUPPORTED_PLATFORMS:
                self.assertIsNone(result["native_platform"])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Actual ELF ABI observation requires Linux")
    def test_actual_process_header_has_the_current_bitness_and_byte_order(self):
        result = architecture.elf_metadata(sys.executable)
        self.assertEqual(result["bits"], struct.calcsize("P") * 8)
        self.assertEqual(result["byte_order"], sys.byteorder)


class HostCompatibilityTests(unittest.TestCase):
    def test_release_metadata_is_parsed_without_running_shell_substitutions(self):
        from getittaxed.platform_support import parse_os_release
        values = parse_os_release('ID=sample\nID_LIKE="debian linux"\nVERSION_ID="14"\nPRETTY_NAME="sample $(touch /should-not-exist)"\n')
        self.assertEqual(values["id"], "sample")
        self.assertEqual(values["id_like"], ["debian", "linux"])
        self.assertIn("$(touch", values["name"])
        with self.assertRaises(ValueError):
            parse_os_release('ID=one\nID=two\n')

    def test_glibc_and_musl_are_different_payload_constraints(self):
        from getittaxed.platform_support import select_compatible_payload
        info = {"system": "Linux", "native_arch": "x64", "process_arch": "x64"}
        candidates = [{"platform": "linux-x64", "libc": "glibc", "minimum_libc": "2.27"},
                      {"platform": "linux-musl-x64", "architecture": "x64", "system": "Linux", "libc": "musl", "minimum_libc": "1.2.3"}]
        glibc = select_compatible_payload(candidates, info, {"libc": {"name": "glibc", "version": "2.36"}})
        self.assertEqual(glibc["selected"]["platform"], "linux-x64")
        musl = select_compatible_payload(candidates, info, {"libc": {"name": "musl", "version": "1.2.5"}})
        self.assertEqual(musl["selected"]["platform"], "linux-musl-x64")
        unknown = select_compatible_payload(candidates, info, {"libc": {"name": "unknown", "version": None}})
        self.assertIsNone(unknown["selected"])
        old = select_compatible_payload(candidates, info, {"libc": {"name": "glibc", "version": "2.17"}})
        self.assertIsNone(old["selected"])

    def test_foreign_cpu_ambiguous_candidates_and_unknown_host_do_not_get_a_fallback(self):
        from getittaxed.platform_support import select_compatible_payload
        info = {"system": "Linux", "native_arch": "arm64", "process_arch": "x64"}
        self.assertIsNone(select_compatible_payload([{"platform": "linux-x64"}], info, {})["selected"])
        duplicate = select_compatible_payload([{"platform": "linux-arm64"}, {"platform": "linux-arm64"}], info, {})
        self.assertIsNone(duplicate["selected"])
        self.assertEqual(duplicate["status"], "ambiguous")
        self.assertIsNone(select_compatible_payload([{"platform": "linux-arm64"}], {**info, "native_arch": "unknown"}, {})["selected"])

    def test_cpu_feature_requirements_use_all_observed_processors(self):
        text = 'processor : 0\nmodel name : mixed\nflags : sse2 avx avx2\n\nprocessor : 1\nmodel name : mixed\nflags : sse2 avx\n'
        with patch.object(hardware.sys, "platform", "linux"), patch.object(hardware, "_read", return_value=text):
            result = hardware._cpu_identity()
        self.assertEqual(result["instruction_features"], ["avx", "sse2"])
        self.assertEqual(result["feature_observation_count"], 2)
        self.assertTrue(result["feature_observations_complete"])
        missing = text.replace("flags : sse2 avx\n", "")
        with patch.object(hardware.sys, "platform", "linux"), patch.object(hardware, "_read", return_value=missing):
            result = hardware._cpu_identity()
        self.assertEqual(result["instruction_features"], [])
        self.assertFalse(result["feature_observations_complete"])


if __name__ == "__main__":
    unittest.main()
