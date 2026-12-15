"""The formal release gate must reject incomplete, stale or nonexecuted evidence."""
import copy
import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from verify_v06_requirements import (CANDIDATE, EXPECTED_IDS, MODE_CHECKS, LONGITUDINAL_CHECKS, PLATFORMS, verify_register, verify_suite,
                                    verify_benchmark, verify_scale_receipts, verify_installed_alia_release, release_acceptance)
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
        identity = capture()
        receipt = {"schema_version": 1, "status": "passed", "synthetic": True,
                   "acceptance": dict.fromkeys(MODE_CHECKS, True), "identity": identity, "modes": []}
        for mode in ("deterministic", "hybrid", "agentic"):
            receipt["modes"].append({"mode": mode, "status": "verified", "financial_correct": True, "real_shared_ml_execution": True,
                "source_rows": 3, "unresolved_cells": 0, "attempts_started": 2, "repairs": 0,
                "actual_values": ["11.25", "3"], "independent_expected_values": ["11.25", "3"],
                "report_sha256": "a" * 64, "input_template_sha256": "b" * 64, "input_source_sha256": "c" * 64,
                "report_bytes": 100, "wall_seconds": .5, "cpu_seconds_self_and_reaped_children": .3,
                "memory": {"observer_peak_rss_bytes": 1000}, "provider_requests": 6 if mode == "agentic" else 0,
                "agent_requested_controlled_deterministic_tool": mode == "agentic",
                "deterministic_isolation": {"agent_construction": 0, "provider_request": 0} if mode == "deterministic" else None})
        verify_benchmark(receipt, identity["git_head"], kind="three_modes", current=identity)
        for mutate in (lambda r: r.update(synthetic=False), lambda r: r.update(acceptance={"unrelated_check": True}),
                       lambda r: r["acceptance"].update(inputs_and_source_unchanged=False),
                       lambda r: r["identity"].update(files_sha256={"README.md": identity["files_sha256"]["README.md"]}),
                       lambda r: r["modes"].pop(), lambda r: r["modes"][0].update(provider_requests=1),
                       lambda r: r["modes"][1].update(actual_values=["999", "3"]),
                       lambda r: r["modes"][2].update(input_template_sha256="d" * 64),
                       lambda r: r["modes"][2].update(cpu_seconds_self_and_reaped_children=float("nan"))):
            value = copy.deepcopy(receipt)
            mutate(value)
            with self.assertRaises(ValueError):
                verify_benchmark(value, identity["git_head"], kind="three_modes", current=identity)

    def test_longitudinal_flags_do_not_replace_actual_checkpoint_observations(self):
        from benchmark_alia_longitudinal import implementation_identity
        identity = implementation_identity()
        receipt = {"version": 1, "status": "passed", "synthetic": True, "identity": identity, "identity_after": identity,
                   "acceptance": dict.fromkeys(LONGITUDINAL_CHECKS, True)}
        with self.assertRaisesRegex(ValueError, "Day-one evidence"):
            verify_benchmark(receipt, identity["git_head"], kind="longitudinal")
        receipt["identity"] = {**identity, "files_sha256": {"README.md": sha256(ROOT / "README.md")}}
        with self.assertRaisesRegex(ValueError, "complete current source"):
            verify_benchmark(receipt, identity["git_head"], kind="longitudinal")

    def test_scale_gates_require_current_bytes_nonempty_counts_and_saved_financial_values(self):
        from benchmark_financial_execution import engine_identity
        current = capture()
        financial_identity = engine_identity()
        financial, sources = {}, {}
        for count in (1000, 10000):
            rows = count * 2
            financial[count] = {"schema": 1, "passed": True, "code_identity": financial_identity,
                "workload": {"physical_xlsx_files": count, "distinct_semantic_contents": count, "rows_per_file": 2, "detail_records": rows},
                "verified_tasks": 3, "dependent_formula_tasks": 1, "published_reports": 1, "application_status": "verified", "model_requests": 0,
                "financial_values": {cell: {"saved": str(value), "expected": str(value)} for cell, value in
                    {"B2": Decimal(rows), "B3": Decimal(rows * (rows + 1)) / 200, "B4": Decimal(rows + 1) / 200}.items()},
                "populations": {cell: {"source_workbooks": count, "selected_records": rows, "every_physical_detail_row_selected_once": True,
                    "excluded_records": 0, "explicitly_excluded_heading_rows": count} for cell in ("B2", "B3")},
                "report_sha256": "a" * 64, "accountability_sha256": "b" * 64, "source_inventory_sha256": "c" * 64}
        for count, groups in ((100000, 1000), (1000000, 16)):
            total = str(Decimal(count * (groups + 1)) / 100)
            sources[count] = {"passed": True, "code_identity": current, "physical_files": count, "content_groups": groups,
                "rows_per_file": 2, "extraction_errors": 0, "raw_detail_records": count * 2, "indexed_detail_records": count * 2,
                "retained_inferred_heading_rows": count, "raw_decimal_sum": total, "indexed_decimal_sum": total, "source_inventory_sha256": "d" * 64}
        verify_scale_receipts(financial, sources, source_commit=current["git_head"], current=current)
        for mutate in (lambda f, s: f[1000]["code_identity"].update(benchmark_sha256="0" * 64),
                       lambda f, s: f[1000]["code_identity"].update(engine_python_sources_sha256="0" * 64),
                       lambda f, s: f[1000]["financial_values"]["B3"].update(saved="0"),
                       lambda f, s: s[100000]["code_identity"].update(bundle_sha256="0" * 64),
                       lambda f, s: s[100000].update(raw_detail_records=None, indexed_detail_records=None),
                       lambda f, s: s[100000].update(raw_decimal_sum=None, indexed_decimal_sum=None),
                       lambda f, s: s[100000].update(raw_decimal_sum="NaN", indexed_decimal_sum="NaN")):
            first, second = copy.deepcopy(financial), copy.deepcopy(sources)
            mutate(first, second)
            with self.assertRaises(ValueError):
                verify_scale_receipts(first, second, source_commit=current["git_head"], current=current)

    def test_engine_pass_cannot_stand_in_for_five_actual_native_migrations(self):
        identity = capture()
        engine = {"status": "engine_validated_release_pending", "passed": True, "requirement_count": 145,
                  "requirements": [{"id": identity} for identity in EXPECTED_IDS], "source": identity}
        with self.assertRaisesRegex(ValueError, "migration evidence"):
            release_acceptance(engine, {"passed": True}, {}, {}, source_commit=identity["git_head"])
        claimed = {"schema": 2, "passed": True, "to_version": CANDIDATE, "legacy_trust_chain_preserved": True,
                   "publisher_migrations": [{"platform": platform} for platform in ("win-x64", "win-arm64", "linux-x64", "linux-arm64")]}
        with self.assertRaisesRegex(ValueError, "declared actual"):
            release_acceptance(engine, claimed, {}, {}, source_commit=identity["git_head"])

    def test_installed_alia_needs_exact_native_receipt_population_and_candidate_bytes(self):
        from verify_alia_installation import source_identity
        source = source_identity()
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            # Deliberately incomplete observations: these fixtures test the
            # outer population/source boundary, never native execution.
            for platform in PLATFORMS:
                (directory / f"alia-installed-{platform}.json").write_text(json.dumps({
                    "passed": True, "platform": platform, "source_identity": source}))
            first = directory / f"alia-installed-{sorted(PLATFORMS)[0]}.json"
            original = first.read_bytes()
            first.unlink()
            with self.assertRaisesRegex(ValueError, "exactly all declared"):
                verify_installed_alia_release(directory, source["source_commit"])
            first.write_bytes(original)
            extra = directory / "alia-installed-osx-arm64.json"
            extra.write_text("{}")
            with self.assertRaisesRegex(ValueError, "exactly all declared"):
                verify_installed_alia_release(directory, source["source_commit"])
            extra.unlink()
            for label, mutation in (("commit", lambda value: value.update(source_commit="0" * 40)),
                                    ("engine population", lambda value: value.update(engine_sha256={})),
                                    ("probe", lambda value: value.update(acceptance_script_sha256="0" * 64))):
                receipt = json.loads(original)
                mutation(receipt["source_identity"])
                first.write_text(json.dumps(receipt))
                with self.subTest(source=label), self.assertRaisesRegex(ValueError, "different candidate source"):
                    verify_installed_alia_release(directory, source["source_commit"])

    def test_installed_alia_success_flags_cannot_replace_observed_native_lifecycle(self):
        from verify_alia_installation import source_identity
        source = source_identity()
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for platform in PLATFORMS:
                (directory / f"alia-installed-{platform}.json").write_text(json.dumps({
                    "schema_version": 1, "kind": "installed_alia_lifecycle", "passed": True,
                    "application_version": CANDIDATE, "platform": platform, "source_identity": source,
                    "scope": "installed_command_and_process_loss", "synthetic_workload": True,
                    "os_login_event_observed": False, "os_reboot_observed": False, "gui_close_observed": False,
                    "registered": True, "persistent": True, "recovered": True, "cleaned_up": True}))
            with self.assertRaises(ValueError):
                verify_installed_alia_release(directory, source["source_commit"])

    def test_installed_alia_accepts_complete_bound_observations_and_preserves_their_limits(self):
        from verify_alia_installation import source_identity
        from engine.tests.test_installed_alia_probe import receipt_fixture
        # A publisher metadata commit can follow the built candidate. Native
        # receipts still bind that candidate and the unchanged actual engine
        # and probe bytes, rather than relabelling a new implementation.
        source = {**source_identity(), "source_commit": "e" * 40}
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for platform in PLATFORMS:
                receipt = receipt_fixture(platform, source)
                if platform == "win-x86":
                    receipt["runtime_architecture"].update(native_platform="win-x64", emulated=True)
                    receipt.update(execution_mode="wow64_compatibility", native_execution=False)
                (directory / f"alia-installed-{platform}.json").write_text(json.dumps(receipt))
            result = verify_installed_alia_release(directory, source["source_commit"])
            self.assertEqual("installed_command_and_process_loss", result["scope"])
            self.assertEqual(PLATFORMS, set(result["platforms"]))
            for platform, item in result["platforms"].items():
                self.assertEqual(sha256(directory / f"alia-installed-{platform}.json"), item["receipt_sha256"])
                self.assertIn("registration_backend", item)
            self.assertEqual(set(result["platforms"]), {"win-x64", "win-arm64", "win-x86"})
            self.assertTrue(result["platforms"]["win-arm64"]["native_execution"])
            self.assertFalse(result["platforms"]["win-x86"]["native_execution"])
            for field in ("os_login_event_observed", "os_reboot_observed", "gui_close_observed"):
                self.assertIs(result[field], False)
            wrong = receipt_fixture("win-x64", source)
            (directory / "alia-installed-win-arm64.json").write_text(json.dumps(wrong))
            with self.assertRaisesRegex(ValueError, "platform/version"):
                verify_installed_alia_release(directory, source["source_commit"])

    def test_release_still_blocks_when_other_gates_pass_but_installed_alia_has_not(self):
        from release_trust import upgrade_matrix
        identity = capture()
        engine = {"status": "engine_validated_release_pending", "passed": True, "requirement_count": 145,
                  "requirements": [{"id": name} for name in EXPECTED_IDS], "source": identity}
        historical = upgrade_matrix(CANDIDATE)["include"]
        upgrades = {"schema": 2, "passed": True, "to_version": CANDIDATE, "legacy_trust_chain_preserved": True,
                    "publisher_migrations": [{"platform": platform} for platform in PLATFORMS],
                    "expected_client_count": len(historical), "upgrades": [{"case": row["case"]} for row in historical]}
        # Isolate the final wiring from already independently tested migration,
        # scale and model gates. This is not a successful release fixture.
        with patch("verify_publisher_migration.validate_migration_result"), \
             patch("verify_v06_requirements.verify_scale_receipts"), \
             patch("verify_v06_requirements.verify_optional_model_release"), \
             patch("verify_v06_requirements.verify_installed_alia_release", side_effect=ValueError("Installed ALIA still unverified")) as installed:
            with self.assertRaisesRegex(ValueError, "Installed ALIA still unverified"):
                release_acceptance(engine, upgrades, {}, {}, source_commit=identity["git_head"], directory=ROOT)
            installed.assert_called_once_with(ROOT, identity["git_head"])


if __name__ == "__main__":
    unittest.main()
