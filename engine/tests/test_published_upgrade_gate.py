"""Receipt rejection tests; actual published binary execution belongs to native CI."""
import hashlib
import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
gate = importlib.import_module("verify_published_upgrade")
collector = importlib.import_module("collect_upgrade_evidence")
history = importlib.import_module("published_release_history")


def receipt(platform="linux-arm64"):
    runtime = {"native_platform": platform, "process_platform": platform, "emulated": False}
    stages = [{"stage": name, "version": version, "platform": platform,
               "runtime_architecture": dict(runtime), "private_engine_origin_verified": True}
              for name, version in (("original", "0.3.0"), ("staged", "0.3.0"), ("activated", "0.4.0"),
                                    ("rolled_back", "0.3.0"), ("reactivated", "0.4.0"))]
    return {"passed": True, "upgrade_performed": True, "platform": platform,
            "from_version": "0.3.0", "to_version": "0.4.0", "stages": stages,
            "verified": {name: True for name in ("protected_credential", "provider_configuration",
                          "verified_tasks_and_attempts", "approved_audit_memory", "legacy_source_rows",
                          "independent_desktop_workbook_oracle", "original_recovery_component", "production_publisher_signature",
                          "approved_historical_examples", "historical_artifact_integrity", "historical_method_retrieval",
                          "new_memory_bytes_retained_through_rollback", "new_memory_retrieved_after_reupgrade")}}


class PublishedUpgradeGateTests(unittest.TestCase):
    def test_receipt_requires_actual_ordered_version_transitions(self):
        value = receipt()
        gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")
        value["stages"][3]["version"] = "0.4.0"
        with self.assertRaisesRegex(ValueError, "ordered version transition"):
            gate.validate_upgrade_result(value, "linux-arm64", "0.3.0", "0.4.0")
        with self.assertRaisesRegex(ValueError, "must be newer"):
            gate.validate_upgrade_result(value, "linux-arm64", "0.4.0", "0.4.0")

    def test_receipt_rejects_emulation_or_foreign_process_relabelled_as_native(self):
        value = receipt()
        value["stages"][2]["runtime_architecture"]["process_platform"] = "linux-x64"
        value["stages"][2]["runtime_architecture"]["emulated"] = True
        with self.assertRaisesRegex(RuntimeError, "actual native process"):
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

    def evidence_fixture(self, directory):
        for item in history.previous_client_matrix("0.4.0")["include"]:
            package = directory / collector.update_asset("0.4.0", item["platform"])
            package.write_bytes(b"synthetic receipt-validation fixture: " + item["platform"].encode())
            value = receipt(item["platform"]) if item["from_version"] == "0.3.0" else {
                "passed": True, "from_version": item["from_version"], "to_version": "0.4.0",
                "checks": ["synthetic retained legacy check"] * 6}
            value.update(old_portable_sha256=item["sha256"], update_sha256=hashlib.sha256(package.read_bytes()).hexdigest())
            (directory / ("upgrade-from-" + item["case"] + ".json")).write_text(json.dumps(value))

    def test_release_collection_requires_exact_eight_historical_clients_and_package_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.evidence_fixture(root)
            combined = collector.collect(root, "0.4.0")
            self.assertEqual(combined["expected_client_count"], 8)
            self.assertEqual(len(combined["upgrades"]), 8)
            path = root / "upgrade-from-0.3.0-osx-arm64.json"
            original = path.read_bytes(); path.unlink()
            with self.assertRaisesRegex(ValueError, "exact historical client population"):
                collector.collect(root, "0.4.0")
            path.write_bytes(original)
            (root / collector.update_asset("0.4.0", "osx-arm64")).write_bytes(b"different package")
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


if __name__ == "__main__":
    unittest.main()
