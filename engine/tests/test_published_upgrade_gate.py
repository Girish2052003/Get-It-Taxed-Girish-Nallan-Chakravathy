"""Receipt rejection tests; actual published binary execution belongs to native CI."""
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
gate = importlib.import_module("verify_published_upgrade")
collector = importlib.import_module("collect_upgrade_evidence")
history = importlib.import_module("published_release_history")


def receipt(platform="linux-arm64", previous="0.3.0", current="0.4.0", *, wow64=False, historical_linux=False):
    runtime = {"native_platform": platform, "process_platform": platform, "emulated": False}
    mode = "native"
    execution = True
    process_proof = {}
    if wow64:
        runtime = {"native_platform": "win-x64", "process_platform": "win-x86", "emulated": True}
        mode = "wow64_compatibility"
        execution = False
    if platform.startswith("linux-") and not historical_linux:
        mode = "matching_linux_abi"
        execution = None
        runtime.update(emulated=None, source="Linux uname (environment-visible kernel); running process ELF")
        process_proof = {"running_executable_verified": True, "private_runtime_sha256": "a" * 64}
    stages = [{"stage": name, "version": version, "platform": platform,
               "runtime_architecture": dict(runtime), "private_engine_origin_verified": True,
               "execution_mode": mode, "native_execution": execution, **process_proof}
              for name, version in (("original", previous), ("staged", previous), ("activated", current),
                                    ("rolled_back", previous), ("reactivated", current))]
    value = {"passed": True, "upgrade_performed": True, "platform": platform,
            "from_version": previous, "to_version": current, "stages": stages,
            "execution_mode": mode, "native_execution": execution,
            "verified": {name: True for name in ("protected_credential", "provider_configuration",
                          "verified_tasks_and_attempts", "approved_audit_memory", "legacy_source_rows",
                          "independent_desktop_workbook_oracle", "original_recovery_component", "production_publisher_signature",
                          "approved_historical_examples", "historical_artifact_integrity", "historical_method_retrieval",
                          "new_memory_bytes_retained_through_rollback", "new_memory_retrieved_after_reupgrade")}}
    if history.version_components(current) >= (0, 5, 0):
        value["verified"].update({name: True for name in ("legacy_memory_schema_retained", *gate.LEARNING_CHECKS)})
    if gate.checks_pairing(platform, previous, current):
        value.update(plugin_pairing_retained=True, paired_before_update=True, paired_during_rollback=True, operations=13)
    return value


class PublishedUpgradeGateTests(unittest.TestCase):
    def test_signed_progress_receipt_must_match_each_client_and_package(self):
        for case in collector.upgrade_matrix("0.9.2")["include"]:
            channel = dict(platform=case["platform"], engine_version=case["from_version"], staged_version="0.9.2",
                           package_sha256="b" * 64, signed_release_verified=True, package_verified=True,
                           transport="httpx.MockTransport")
            report = dict(passed=True, trial_only=True, desktop_ready=True, committed=True, normal_desktop_close=True,
                          stable_launcher_unchanged=True, live_delivery_tested=False, published_upgrade=False,
                          from_version=case["from_version"], to_version="0.9.2", platform=case["platform"],
                          portable=dict(archive_sha256=case["sha256"]), publisher_channel=channel,
                          visible_progress=[92, 100])
            self.assertTrue(collector.visible_update(report, case, "b" * 64)["committed"])
            for change in (dict(visible_progress=[100]), dict(visible_progress=[92]), dict(committed=False),
                           dict(live_delivery_tested=True), dict(portable=dict(archive_sha256="f" * 64)),
                           dict(from_version="0.8.3"), dict(publisher_channel={**channel, "package_sha256": "a" * 64})):
                with self.subTest(case=case["case"], change=change), self.assertRaises(ValueError):
                    collector.visible_update({**report, **change}, case, "b" * 64)

    def test_patch_requires_an_existing_pairing_across_every_activation(self):
        for previous in ("0.9.0", "0.9.1"):
            for platform in ("win-x64", "win-arm64"):
                value = receipt(platform, previous, "0.9.2")
                gate.validate_upgrade_result(value, platform, previous, "0.9.2")
                for key in ("paired_before_update", "paired_during_rollback", "plugin_pairing_retained", "operations"):
                    with self.subTest(previous=previous, platform=platform, missing=key), self.assertRaisesRegex(ValueError, "pairing"):
                        gate.validate_upgrade_result({**value, key: False}, platform, previous, "0.9.2")

    @unittest.skipUnless(sys.platform.startswith("linux"), "The private Linux upgrade bus is platform-specific")
    def test_linux_upgrade_session_cannot_autostart_an_unowned_credential_service(self):
        observations = []

        def inspect_session(command, **options):
            configs = [item.split("=", 1)[1] for item in command if item.startswith("--config-file=")]
            self.assertEqual(len(configs), 1,
                             "The upgrade caller must use the same non-activating bus as the native credential gate.")
            config = ET.parse(configs[0]).getroot()
            for tag in ("servicedir", "standard_session_servicedirs", "include", "includedir"):
                self.assertEqual(list(config.iter(tag)), [])
            runtime = Path(options["env"]["XDG_RUNTIME_DIR"])
            self.assertTrue(runtime.is_dir())
            self.assertEqual(config.findtext("listen"), "unix:tmpdir=" + str(runtime))
            self.assertEqual(Path(command[command.index("--inside-session") + 1]), runtime.parent)
            observations.append(True)
            return subprocess.CompletedProcess(command, 0)

        arguments = ["verify_published_upgrade.py", "synthetic-old.zip", "synthetic-new.gitu",
                     "synthetic-installation", "synthetic-evidence.json", "--platform", "linux-x64",
                     "--from-version", "0.3.0", "--to-version", "0.4.0"]
        with patch.object(sys, "argv", arguments), \
                patch.object(gate.subprocess, "run", side_effect=inspect_session):
            gate.main()
        self.assertEqual(observations, [True])

    def test_x86_upgrade_requires_explicit_wow64_permission_and_measured_stage_labels(self):
        value = receipt("win-x86", "0.4.0", "0.5.0", wow64=True)
        with self.assertRaises(RuntimeError):
            gate.validate_upgrade_result(value, "win-x86", "0.4.0", "0.5.0")
        try:
            gate.validate_upgrade_result(value, "win-x86", "0.4.0", "0.5.0", allow_wow64=True)
        except TypeError as exc:
            self.fail("The upgrade validator has no explicit WOW64 evidence path: " + str(exc))
        for field, altered in (("execution_mode", "native"), ("native_execution", True)):
            for scope in ("receipt", "activated"):
                with self.subTest(field=field, scope=scope):
                    invalid = receipt("win-x86", "0.4.0", "0.5.0", wow64=True)
                    target = invalid if scope == "receipt" else invalid["stages"][2]
                    target[field] = altered
                    with self.assertRaisesRegex(ValueError, "mislabels"):
                        gate.validate_upgrade_result(invalid, "win-x86", "0.4.0", "0.5.0", allow_wow64=True)
        value["stages"][2]["runtime_architecture"]["native_platform"] = "win-arm64"
        with self.assertRaises(RuntimeError):
            gate.validate_upgrade_result(value, "win-x86", "0.4.0", "0.5.0", allow_wow64=True)

    def test_receipt_requires_actual_ordered_version_transitions(self):
        value = receipt()
        gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")
        value["stages"][3]["version"] = "0.4.0"
        with self.assertRaisesRegex(ValueError, "ordered version transition"):
            gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")
        with self.assertRaisesRegex(ValueError, "must be newer"):
            gate.validate_upgrade_result(value, "linux-arm64", "0.4.0", "0.4.0")

    def test_linux_abi_evidence_preserves_old_readback_without_accepting_new_overclaim(self):
        gate.validate_upgrade_result(receipt(historical_linux=True), "linux-arm64", "0.3.0", "0.4.0")
        value = receipt()
        self.assertIsNone(value["native_execution"])
        gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")
        value["stages"][2]["native_execution"] = True
        with self.assertRaisesRegex(ValueError, "mislabels"):
            gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")

    def test_only_historical_stages_can_retain_old_format_process_observations(self):
        value = receipt()
        for index in (0, 1, 3):
            value["stages"][index]["runtime_architecture"].update(emulated=False, source="kernel machine and executable header")
        gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")
        for index in (2, 4):
            with self.subTest(stage=index):
                original = value["stages"][index]["runtime_architecture"].copy()
                value["stages"][index]["runtime_architecture"].update(emulated=False, source="interpreter file ELF")
                with self.assertRaisesRegex(RuntimeError, "mislabels"):
                    gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")
                value["stages"][index]["runtime_architecture"] = original

    def test_receipt_rejects_emulation_or_foreign_process_relabelled_as_native(self):
        value = receipt()
        value["stages"][2]["runtime_architecture"]["process_platform"] = "linux-x64"
        value["stages"][2]["runtime_architecture"]["emulated"] = True
        with self.assertRaisesRegex(RuntimeError, "process ABI"):
            gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")

    def test_receipt_requires_private_runtime_and_every_financial_state_preservation_check(self):
        for kind in ("origin", *receipt()["verified"]):
            with self.subTest(kind=kind):
                value = receipt()
                if kind == "origin":
                    value["stages"][0]["private_engine_origin_verified"] = False
                else:
                    value["verified"][kind] = False
                with self.assertRaises(ValueError):
                    gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")

    def evidence_fixture(self, directory, target="0.4.0"):
        for item in history.previous_client_matrix(target)["include"]:
            package = directory / collector.update_asset(target, item["platform"])
            package.write_bytes(b"synthetic receipt-validation fixture: " + item["platform"].encode())
            value = receipt(item["platform"], item["from_version"], target,
                            wow64=item["execution_mode"] == "wow64_compatibility") if item["from_version"] not in {"0.1.0", "0.2.0"} else {
                "passed": True, "from_version": item["from_version"], "to_version": target,
                "checks": ["synthetic retained legacy check"] * 6,
                "verified": {name: True for name in gate.LEARNING_CHECKS}}
            value.update(old_portable_sha256=item["sha256"], update_sha256=hashlib.sha256(package.read_bytes()).hexdigest())
            (directory / ("upgrade-from-" + item["case"] + ".json")).write_text(json.dumps(value))

    def test_current_release_requires_eleven_clients_and_every_041_platform(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.evidence_fixture(root, "0.5.0")
            combined = collector.collect(root, "0.5.0")
            self.assertEqual(combined["expected_client_count"], 11)
            self.assertEqual(len(combined["upgrades"]), 11)
            for platform in history.PUBLISHED_CLIENTS["0.4.1"]:
                with self.subTest(platform=platform):
                    path = root / ("upgrade-from-0.4.1-" + platform + ".json")
                    data = path.read_bytes(); path.unlink()
                    with self.assertRaisesRegex(ValueError, "exact historical client population"):
                        collector.collect(root, "0.5.0")
                    path.write_bytes(data)
            path = root / "upgrade-from-0.4.1-win-x86.json"
            value = json.loads(path.read_text()); value["native_execution"] = True
            path.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "mislabels"):
                collector.collect(root, "0.5.0")

    def test_current_receipts_require_ml_preservation_and_legacy_schema_validation(self):
        for name in ("legacy_memory_schema_retained", *gate.LEARNING_CHECKS):
            with self.subTest(name=name):
                value = receipt("win-x64", "0.4.1", "0.5.0")
                del value["verified"][name]
                with self.assertRaisesRegex(ValueError, "missing a required"):
                    gate.validate_upgrade_result(value, "win-x64", "0.4.1", "0.5.0")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); self.evidence_fixture(root, "0.5.0")
            path = root / "upgrade-from-0.1.0-win-x64.json"
            value = json.loads(path.read_text()); value.pop("verified")
            path.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "learning state"):
                collector.collect(root, "0.5.0")

    def test_release_collection_requires_exact_six_receiving_historical_clients_and_package_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.evidence_fixture(root)
            combined = collector.collect(root, "0.4.0")
            self.assertEqual(combined["expected_client_count"], 6)
            self.assertEqual(len(combined["upgrades"]), 6)
            path = root / "upgrade-from-0.3.0-linux-arm64.json"
            original = path.read_bytes(); path.unlink()
            with self.assertRaisesRegex(ValueError, "exact historical client population"):
                collector.collect(root, "0.4.0")
            path.write_bytes(original)
            (root / collector.update_asset("0.4.0", "linux-arm64")).write_bytes(b"different package")
            with self.assertRaisesRegex(ValueError, "different update bytes"):
                collector.collect(root, "0.4.0")

    def test_release_collection_rejects_receipt_bound_to_different_old_public_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); self.evidence_fixture(root)
            path = root / "upgrade-from-0.3.0-win-arm64.json"
            value = json.loads(path.read_text()); value["old_portable_sha256"] = "0" * 64
            path.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "historical client identity"):
                collector.collect(root, "0.4.0")

    def test_next_release_collects_x86_wow64_without_accepting_a_native_execution_claim(self):
        recorded = {"asset": "GetItTaxed-0.4.0-Windows-x86.zip", "sha256": "1" * 64}
        with tempfile.TemporaryDirectory() as temporary, \
                patch.dict(history.PUBLISHED_CLIENTS, {"0.4.0": {"win-x86": recorded}}, clear=True):
            root = Path(temporary)
            package = root / "GetItTaxed-0.5.0-Windows-x86.gitu"
            package.write_bytes(b"synthetic x86 evidence-collection fixture")
            value = receipt("win-x86", "0.4.0", "0.5.0", wow64=True)
            value.update(old_portable_sha256="1" * 64,
                         update_sha256=hashlib.sha256(package.read_bytes()).hexdigest())
            path = root / "upgrade-from-0.4.0-win-x86.json"
            path.write_text(json.dumps(value))
            try:
                combined = collector.collect(root, "0.5.0")
            except ValueError as exc:
                self.fail("The next release cannot collect its recorded x86 upgrade: " + str(exc))
            self.assertEqual(combined["expected_client_count"], 1)
            self.assertEqual(combined["upgrades"][0]["execution_mode"], "wow64_compatibility")
            self.assertIs(combined["upgrades"][0]["native_execution"], False)
            value["native_execution"] = True
            path.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "mislabels"):
                collector.collect(root, "0.5.0")


if __name__ == "__main__":
    unittest.main()
