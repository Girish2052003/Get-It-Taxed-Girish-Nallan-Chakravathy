"""The formal release gate must reject incomplete, stale or nonexecuted evidence."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from verify_v06_requirements import EXPECTED_IDS, verify_register, verify_suite, verify_benchmark, release_acceptance
from source_identity import capture, sha256


class FormalReleaseGateTests(unittest.TestCase):
    def test_exact_supplied_requirements_cannot_be_removed_renamed_or_declared_complete_without_implementation(self):
        original = json.loads((ROOT / "docs/specs/v06-traceability.json").read_text())
        for mutation, expected in (("removed", "exact 25"), ("renamed", "changed or omitted"), ("planned", "implementation gap")):
            value = copy.deepcopy(original)
            if mutation == "removed":
                value["requirements"].pop()
            elif mutation == "renamed":
                value["requirements"][0]["requirement"] = "A weaker replacement"
            else:
                value["requirements"][0]["status"] = "planned"
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, expected):
                verify_register(value)

    def test_source_bound_executed_suite_distinguishes_skips_and_rejects_repeated_or_failed_results(self):
        identity = {"git_head": "a" * 40, "bundle_sha256": "b" * 64, "files_sha256": {"synthetic.py": "c" * 64}}
        receipt = {"status": "passed", "source_unchanged": True, "records_complete": True,
                   "suite": "complete_engine_discovery", "source": identity, "tests_run": 2,
                   "tests": [{"id": "test_example.Actual.test_one", "status": "passed"},
                             {"id": "test_example.Actual.test_native", "status": "skipped", "detail": "Different native host"}]}
        actual = verify_suite(receipt, identity["git_head"], identity)
        self.assertEqual("skipped", actual["engine/tests/test_example.py"][1]["status"])
        for mutate in (lambda r: r["source"].update(bundle_sha256="d" * 64),
                       lambda r: r["tests"][1].update(status="failed"),
                       lambda r: r["tests"][1].update(id=r["tests"][0]["id"]),
                       lambda r: r.update(source_unchanged=False),
                       lambda r: r.update(records_complete=False), lambda r: r.update(tests_run=3)):
            value = copy.deepcopy(receipt)
            mutate(value)
            with self.assertRaises(ValueError):
                verify_suite(value, identity["git_head"], identity)

    def test_measured_benchmark_needs_all_true_criteria_and_current_bytes(self):
        path = "engine/getittaxed/__init__.py"
        identity = {"git_head": "a" * 40, "files_sha256": {path: sha256(ROOT / path)}}
        receipt = {"status": "passed", "synthetic": True, "acceptance": {"actually_measured": True}, "identity": identity}
        verify_benchmark(receipt, "a" * 40)
        for mutate in (lambda r: r.update(synthetic=False), lambda r: r.update(acceptance={}),
                       lambda r: r["acceptance"].update(actually_measured=False),
                       lambda r: r["identity"]["files_sha256"].update({path: "0" * 64})):
            value = copy.deepcopy(receipt)
            mutate(value)
            with self.assertRaises(ValueError):
                verify_benchmark(value, "a" * 40)

    def test_engine_pass_cannot_stand_in_for_five_actual_native_migrations(self):
        identity = capture()
        engine = {"status": "engine_validated_release_pending", "passed": True, "requirement_count": 145,
                  "requirements": [{"id": identity} for identity in EXPECTED_IDS], "source": identity}
        with self.assertRaisesRegex(ValueError, "migration evidence"):
            release_acceptance(engine, {"passed": True}, {}, {}, source_commit=identity["git_head"])
        claimed = {"schema": 2, "passed": True, "to_version": "0.6.0", "legacy_trust_chain_preserved": True,
                   "publisher_migrations": [{"platform": platform} for platform in ("win-x64", "win-arm64", "linux-x64", "linux-arm64")]}
        with self.assertRaisesRegex(ValueError, "five actual"):
            release_acceptance(engine, claimed, {}, {}, source_commit=identity["git_head"])


if __name__ == "__main__":
    unittest.main()
