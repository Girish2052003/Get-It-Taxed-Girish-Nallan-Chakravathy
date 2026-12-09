"""Evidence boundaries only; actual delivery runs the released client on Windows."""
import copy
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/verify_native_distribution.py"
SPEC = importlib.util.spec_from_file_location("native_distribution_validation", SCRIPT)
DISTRIBUTION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DISTRIBUTION)


class NativeDistributionBoundaryTests(unittest.TestCase):
    @staticmethod
    def structural_receipt():
        # Deliberately only a validator fixture. It is never written as a real
        # native/delivery receipt or passed to the production release process.
        return {"passed": True, "verification_only": True, "upgrade_performed": False,
                "client_version": "0.3.0", "release_version": "0.3.0", "version_after": "0.3.0",
                "platform": "win-arm64", "runtime_architecture": {"native_platform": "win-arm64",
                "process_platform": "win-arm64", "emulated": False}, "mode": "online_current_release_inspection",
                "newer_update_available": False, "sha256": "a" * 64, "package_bytes": 123}

    def test_same_version_delivery_receipt_cannot_be_relabelled_as_an_upgrade_or_native_emulation(self):
        original = self.structural_receipt()
        DISTRIBUTION.verify_result(original, "win-arm64", "0.3.0", True)
        for key, value in (("client_version", "0.2.0"), ("version_after", "0.4.0"), ("upgrade_performed", True),
                           ("newer_update_available", True), ("platform", "win-x64"), ("sha256", "no digest"), ("package_bytes", 0)):
            with self.subTest(field=key), self.assertRaises(RuntimeError):
                DISTRIBUTION.verify_result({**original, key: value}, "win-arm64", "0.3.0", True)
        emulated = copy.deepcopy(original)
        emulated["runtime_architecture"].update(process_platform="win-x64", emulated=True)
        with self.assertRaisesRegex(RuntimeError, "process ABI"):
            DISTRIBUTION.verify_result(emulated, "win-arm64", "0.3.0", True)
        offline = {**original, "mode": "offline_current_release_inspection"}
        DISTRIBUTION.verify_result(offline, "win-arm64", "0.3.0", False)
        with self.assertRaisesRegex(RuntimeError, "verification mode"):
            DISTRIBUTION.verify_result(offline, "win-arm64", "0.3.0", True)

    def test_harness_has_no_dependency_on_current_engine_or_site_packages(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run([sys.executable, "-S", str(SCRIPT), "--help"], cwd=temporary,
                                    env=dict(os.environ, PYTHONPATH=""), capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--offline-package", result.stdout)
        self.assertIn("--feed", result.stdout)

    def test_x86_wow64_receipt_requires_explicit_compatibility_and_cannot_claim_native_os(self):
        receipt = self.structural_receipt()
        receipt.update(platform="win-x86", execution_mode="wow64_compatibility", native_execution=False,
                       runtime_architecture={"native_platform": "win-x64", "process_platform": "win-x86", "emulated": True})
        with self.assertRaises(RuntimeError):
            DISTRIBUTION.verify_result(receipt, "win-x86", "0.3.0", True)
        DISTRIBUTION.verify_result(receipt, "win-x86", "0.3.0", True, True)
        for change in ({"native_execution": True}, {"execution_mode": "native"}):
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, "mislabels"):
                DISTRIBUTION.verify_result({**receipt, **change}, "win-x86", "0.3.0", True, True)

    def test_distribution_urls_cannot_use_plain_http_or_embedded_credentials(self):
        for value in ("http://publisher.example/feed", "https://token@publisher.example/feed", "https:///feed", "https://publisher.example/feed#different"):
            with self.subTest(url=value), self.assertRaises(ValueError):
                DISTRIBUTION.public_https(value)
        self.assertEqual(DISTRIBUTION.public_https("https://publisher.example/feed"), "https://publisher.example/feed")

    def test_linux_receipt_requires_actual_process_abi_without_claiming_no_emulation(self):
        actual = {"native_platform": "linux-x64", "process_platform": "linux-x64", "emulated": None,
                  "source": "Linux uname (environment-visible kernel); running process ELF"}
        self.assertEqual("matching_linux_abi", DISTRIBUTION.execution_mode(actual, "linux-x64"))
        for change in ({"source": "interpreter file ELF"}, {"source": None},
                       {"process_platform": None}, {"emulated": True}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                DISTRIBUTION.execution_mode({**actual, **change}, "linux-x64")

    def test_linux_receipt_cannot_turn_abi_execution_into_host_attestation(self):
        baseline = {**self.structural_receipt(), "platform": "linux-x64"}
        old_observation = {"native_platform": "linux-x64", "process_platform": "linux-x64", "emulated": False}
        historical = {**baseline, "runtime_architecture": old_observation}
        DISTRIBUTION.verify_result(historical, "linux-x64", "0.3.0", True)

        measured = {**old_observation, "emulated": None,
                    "source": "Linux uname (environment-visible kernel); running process ELF"}
        current = {**baseline, "runtime_architecture": measured, "execution_mode": "matching_linux_abi",
                   "native_execution": None, "running_executable_verified": True,
                   "private_runtime_sha256": "a" * 64, "client_module_sha256": "b" * 64}
        DISTRIBUTION.verify_result(current, "linux-x64", "0.3.0", True)
        for change in ({"native_execution": True}, {"native_execution": False}, {"running_executable_verified": False},
                       {"private_runtime_sha256": "missing"}, {"client_module_sha256": None},
                       {"execution_mode": "native", "native_execution": True}):
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, "mislabels"):
                DISTRIBUTION.verify_result({**current, **change}, "linux-x64", "0.3.0", True)
        with self.assertRaisesRegex(RuntimeError, "mislabels"):
            DISTRIBUTION.verify_result({**historical, "runtime_architecture": measured}, "linux-x64", "0.3.0", True)
        with self.assertRaisesRegex(RuntimeError, "mislabels"):
            DISTRIBUTION.verify_result({**current, "runtime_architecture": {
                **old_observation, "source": "interpreter file ELF",
            }}, "linux-x64", "0.3.0", True)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux kernel process executable identity")
    def test_running_executable_digest_rejects_a_byte_identical_file_copy(self):
        executable = Path(sys.executable)
        self.assertEqual(DISTRIBUTION.sha256_file(executable),
                         DISTRIBUTION.linux_running_executable_digest(executable))
        with tempfile.TemporaryDirectory() as temporary:
            copy_path = Path(temporary) / "portable-python"
            copy_path.write_bytes(executable.read_bytes())
            self.assertEqual(DISTRIBUTION.sha256_file(executable), DISTRIBUTION.sha256_file(copy_path))
            with self.assertRaisesRegex(RuntimeError, "running executable"):
                DISTRIBUTION.linux_running_executable_digest(copy_path)

    @unittest.skipIf(os.name == "nt", "Cross-host rejection is applicable on non-Windows hosts")
    def test_linux_cannot_produce_a_native_distribution_acceptance_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(RuntimeError, "actual Windows"):
                DISTRIBUTION.verify_distribution(root / "input.zip", root / "uncreated", root / "receipt.json",
                                                 platform="win-arm64", version="0.3.0", feed="https://publisher.example/feed")
            self.assertFalse((root / "receipt.json").exists())
            self.assertFalse((root / "uncreated").exists())


if __name__ == "__main__":
    unittest.main()
