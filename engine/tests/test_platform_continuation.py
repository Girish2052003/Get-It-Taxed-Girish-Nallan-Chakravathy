"""Regressions for bounded storage, Linux observations and retained audit paths."""
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

from getittaxed import architecture, hardware, hardware_devices, service


def elf_header(machine, word_class, encoding=1):
    header = bytearray(52 if word_class == 1 else 64)
    header[:7] = b"\x7fELF" + bytes((word_class, encoding, 1))
    endian = "<" if encoding == 1 else ">"
    struct.pack_into(endian + "HHI", header, 16, 3, machine, 1)
    struct.pack_into(endian + "H", header, 40 if word_class == 1 else 52, len(header))
    return header


class LinuxArchitectureObservationTests(unittest.TestCase):
    def observe(self, machine_label, elf_machine, word_class, encoding=1):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "python"
            executable.write_bytes(elf_header(elf_machine, word_class, encoding))
            with patch.object(architecture.os, "name", "posix"), \
                 patch.object(architecture.platform, "system", return_value="Linux"), \
                 patch.object(architecture.platform, "machine", return_value=machine_label), \
                 patch.object(architecture, "_LINUX_PROCESS_EXECUTABLE", str(executable)), \
                 patch.object(architecture.sys, "executable", str(executable)):
                return architecture.architecture_info()

    def test_recognized_unsupported_linux_observations_do_not_admit_a_payload(self):
        for label, machine, size, observed in (
            ("riscv64", 243, 2, "riscv64"),
            ("armv7l", 40, 1, "arm32"),
            ("i686", 3, 1, "x86"),
        ):
            with self.subTest(label=label):
                info = self.observe(label, machine, size)
                self.assertEqual((info["native_arch"], info["process_arch"]), (observed, observed))
                self.assertIsNone(info["native_platform"])
                self.assertIsNone(info["process_platform"])

    def test_equal_linux_observations_do_not_rule_out_translation(self):
        info = self.observe("x86_64", 62, 2)
        self.assertIsNone(info["emulated"])
        self.assertTrue(architecture.matching_environment(info, "linux-x64"))
        self.assertFalse(architecture.matching_environment({**info, "source": "interpreter file ELF"}, "linux-x64"))

    def test_big_endian_aarch64_is_observable_but_is_not_an_admitted_payload(self):
        info = self.observe("aarch64_be", 183, 2, encoding=2)
        self.assertEqual((info["native_arch"], info["process_arch"]), ("arm64be", "arm64be"))
        self.assertIsNone(info["process_platform"])
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "python"
            executable.write_bytes(elf_header(183, 2, encoding=2))
            with self.assertRaises(architecture.ArchitectureError):
                architecture.binary_identity(executable)

    def test_compat_process_does_not_establish_emulation(self):
        info = self.observe("x86_64", 3, 1)
        self.assertEqual((info["native_arch"], info["process_arch"]), ("x64", "x86"))
        self.assertIsNone(info["emulated"])
        self.assertEqual(info["native_platform"], "linux-x64")
        self.assertIsNone(info["process_platform"])

    def test_alternate_elf_abi_remains_separate_from_x64_payload(self):
        info = self.observe("x86_64", 62, 1)
        self.assertEqual((info["native_arch"], info["process_arch"]), ("x64", "x32"))
        self.assertIsNone(info["process_platform"])
        self.assertIsNone(info["emulated"])
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "python"
            executable.write_bytes(elf_header(62, 1))
            with self.assertRaises(architecture.ArchitectureError):
                architecture.binary_identity(executable)


class BoundedStorageTests(unittest.TestCase):
    @patch.object(hardware_devices, "discover_devices", return_value={"warnings": [], "devices": []})
    def test_failed_or_malformed_probe_keeps_storage_unknown(self, _devices):
        bad_samples = (
            (None, "exceeded the time budget"),
            ("invalid JSON", None),
            (json.dumps({"path": "/volume", "total_bytes": 100, "used_bytes": True, "available_bytes": 50}), None),
            (json.dumps({"path": "/volume", "total_bytes": 100, "used_bytes": 80, "available_bytes": 50}), None),
        )
        directory = Path.cwd() / "data"
        for sample in bad_samples:
            with self.subTest(sample=sample), patch.object(hardware_devices, "bounded_command", return_value=sample) as command:
                result = hardware.discover_hardware(directory)
                self.assertTrue(command.called)
                self.assertIn(str(directory), command.call_args.args[0])
                self.assertGreater(command.call_args.kwargs["timeout"], 0)
                self.assertEqual(result["storage"]["status"], "unknown")
                self.assertIsNone(result["storage"]["available_bytes"])
                self.assertTrue(any("storage" in warning.lower() for warning in result["warnings"]))

    def test_actual_probe_resolves_nearest_existing_ancestor(self):
        with tempfile.TemporaryDirectory() as directory:
            result = hardware.discover_hardware(Path(directory) / "absent" / "data")
            self.assertEqual(result["storage"]["path"], str(Path(directory).resolve()))
            self.assertGreater(result["storage"]["total_bytes"], 0)


class ResumedOutputContainmentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.app = service.Application(self.root / "app")
        self.addCleanup(self.app.shutdown)
        self.run_id = "a" * 32
        self.directory = self.app._run_path(self.run_id)
        self.directory.mkdir(parents=True)
        self.snapshot = self.directory / "template.xlsx"
        self.snapshot.write_bytes(b"retained template")
        (self.directory / "source-inventory.json").write_text("{}", encoding="utf-8")
        self.source = self.root / "source"
        self.template = self.root / "original.xlsx"

    def commit_inventory(self, root=None):
        inventory_file = self.directory / "source-inventory.json"
        service.atomic_json(inventory_file, {"root": str(root)} if root else {})
        service.atomic_json(self.directory / "input-commitment.json", {
            "inventory_file_sha256": service.sha256_file(inventory_file),
            "template_sha256": service.sha256_file(self.snapshot),
        })

    def run_with_output(self, output, **overrides):
        record = {"settings": self.app.store.get(), "output_dir": str(output), "source_path": str(self.source),
                  "template_path": str(self.template), "snapshot_path": str(self.snapshot),
                  "snapshot_sha256": service.sha256_file(self.snapshot), **overrides}
        service.atomic_json(self.directory / "run.json", record)
        with patch.object(service, "inspect_template", side_effect=ValueError("Reached retained template")) as inspect:
            self.app._run(self.run_id, threading.Event())
        return self.app.record(self.run_id)["issues"][0]["reason"], inspect.called

    def test_retained_run_rejects_output_link_into_source(self):
        self.source.mkdir()
        link = self.root / "redirect"
        try:
            link.symlink_to(self.source, target_is_directory=True)
        except OSError:
            self.skipTest("Directory symlinks are unavailable on this host")
        destination = link / "reports"
        reason, inspected = self.run_with_output(destination)
        self.assertIn("outside SOURCE", reason)
        self.assertFalse(inspected)
        self.assertFalse((self.source / "reports").exists())

    def test_retained_run_proceeds_with_deleted_original_inputs(self):
        self.commit_inventory(self.source)
        reason, inspected = self.run_with_output(self.root / "reports")
        self.assertTrue(inspected)
        self.assertEqual(reason, "Reached retained template")

    def test_retained_inventory_root_survives_removal_of_the_original_alias(self):
        indexed_source = self.root / "indexed-source"
        indexed_source.mkdir()
        self.commit_inventory(indexed_source)
        reason, inspected = self.run_with_output(indexed_source / "reports")
        self.assertIn("outside SOURCE", reason)
        self.assertFalse(inspected)
        self.assertFalse((indexed_source / "reports").exists())

    def test_inventory_commitment_is_checked_before_creating_output(self):
        inventory_file = self.directory / "source-inventory.json"
        self.commit_inventory()
        service.atomic_json(inventory_file, {"root": str(self.root / "different-source")})
        destination = self.root / "reports"
        reason, inspected = self.run_with_output(destination)
        self.assertIn("input integrity commitment", reason)
        self.assertFalse(inspected)
        self.assertFalse(destination.exists())

    def test_equal_or_descendant_output_of_deleted_or_replaced_master_is_rejected(self):
        original_target = self.root / "previous-master.xlsx"
        for boundary in (self.template, original_target):
            with self.subTest(boundary=boundary):
                destination = boundary / "reports"
                reason, inspected = self.run_with_output(destination, snapshot_source_path=str(original_target))
                self.assertIn("outside SOURCE", reason)
                self.assertFalse(inspected)
                self.assertFalse(boundary.exists())

    def test_retargeted_source_alias_is_still_a_protected_root(self):
        old = self.root / "original-source"
        current = self.root / "current-source"
        current.mkdir()
        try:
            self.source.symlink_to(current, target_is_directory=True)
        except OSError:
            self.skipTest("Directory symlinks are unavailable on this host")
        self.commit_inventory(old)
        destination = current / "reports"
        reason, inspected = self.run_with_output(destination)
        self.assertIn("outside SOURCE", reason)
        self.assertFalse(inspected)
        self.assertFalse(destination.exists())

    def test_empty_commitment_fails_closed_before_writes(self):
        service.atomic_json(self.directory / "input-commitment.json", {})
        destination = self.root / "reports"
        reason, inspected = self.run_with_output(destination)
        self.assertIn("invalid input integrity commitment", reason)
        self.assertFalse(inspected)
        self.assertFalse(destination.exists())

    def test_uncommitted_inventory_root_cannot_drive_path_validation(self):
        fake_root = self.root / "uncommitted"
        service.atomic_json(self.directory / "source-inventory.json", {"root": str(fake_root)})
        destination = fake_root / "reports"
        reason, inspected = self.run_with_output(destination)
        self.assertEqual("Reached retained template", reason)
        self.assertTrue(inspected)
        self.assertFalse(destination.exists())

    def test_atomically_recorded_capture_resumes_before_combined_commitment(self):
        inventory_file = self.directory / "source-inventory.json"
        service.atomic_json(inventory_file, {"root": str(self.source)})
        capture = {"path": str(self.source), "inventory_file_sha256": service.sha256_file(inventory_file)}
        destination = self.root / "reports"
        reason, inspected = self.run_with_output(destination, source_capture=capture)
        self.assertEqual("Reached retained template", reason)
        self.assertTrue(inspected)
        self.assertFalse(self.source.exists())
        self.assertFalse(destination.exists())

    def test_replaced_retained_template_path_cannot_redirect_output(self):
        retained = self.root / "previous-master.xlsx"
        redirect_target = self.root / "replacement"
        redirect_target.mkdir()
        try:
            retained.symlink_to(redirect_target, target_is_directory=True)
        except OSError:
            self.skipTest("Directory symlinks are unavailable on this host")
        destination = redirect_target / "reports"
        reason, inspected = self.run_with_output(destination, snapshot_source_path=str(retained))
        self.assertIn("outside SOURCE", reason)
        self.assertFalse(inspected)
        self.assertFalse(destination.exists())

    def test_output_identity_rejects_replaced_directory_link(self):
        destination = self.root / "reports"
        destination.mkdir()
        service._output_identity(destination)
        destination.rmdir()
        self.source.mkdir()
        try:
            destination.symlink_to(self.source, target_is_directory=True)
        except OSError:
            self.skipTest("Directory symlinks are unavailable on this host")
        with self.assertRaisesRegex(service.PlanError, "redirected"):
            service._output_identity(destination)
