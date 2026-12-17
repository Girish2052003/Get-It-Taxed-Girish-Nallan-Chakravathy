"""Negative controls for supplementary installed-evidence reconciliation."""
from pathlib import Path
import copy
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import verify_v07_matrix as matrix


class InstalledMatrix(unittest.TestCase):
    def test_windows_compatibility_requires_migration_of_the_selected_application_state(self):
        state = dict(source_platform="win-arm64", target_platform="win-x64", credential_backend="Windows DPAPI",
                     preserved_file_count=44, audit_task_count=10, source_record_count=16,
                     before_process=dict(native_arch="arm64", process_arch="arm64", emulated=False),
                     after_process=dict(native_arch="arm64", process_arch="x64", emulated=True))
        for key in ("private_data_outside_program_tree", "private_files_unchanged", "settings_equal",
                    "credential_decrypted_by_both_installed_engines", "audit_tasks_and_attempt_counts_equal",
                    "approved_memory_entry_equal", "source_populations_equal", "approved_memory_hint_retrieved",
                    "company_isolation_retained"):
            state[key] = True
        active = dict(actual_installed_gui_opened=True, visible_owned_window=True, migration_rejected=True,
                      cross_process_default_directory_identity=True, active_gui_preserved=True,
                      application_files_unchanged=True, retained_fixture_data_unchanged=True,
                      normal_shutdown_released_coordination=True)
        data = dict(architecture_migration_tested=True, architecture_migration_user_data=state,
                    legacy_source_migration_guard=None, active_desktop_migration_guard=active)
        matrix.check_migration(data, "arm64", "x64")
        with self.assertRaises(ValueError):
            matrix.check_migration(dict(data, active_desktop_migration_guard=None), "arm64", "x64")
        for key in state:
            bad = dict(data, architecture_migration_user_data=dict(state, **{key: 0}))
            with self.subTest(key=key), self.assertRaises(ValueError):
                matrix.check_migration(bad, "arm64", "x64")
        with self.assertRaises(ValueError):
            matrix.check_migration(data, "x64", "x64")
        state.update(source_platform="win-x64", target_platform="win-x86",
                     before_process=dict(native_arch="x64", process_arch="x64", emulated=False),
                     after_process=dict(native_arch="x64", process_arch="x86", emulated=True))
        with self.assertRaises(ValueError):
            matrix.check_migration(data, "x64", "x86")
        legacy = dict(legacy_index_sha256="b"*64, legacy_records_checked=1, migration_rejected=True,
                      application_files_unchanged=True, private_files_unchanged=True, legacy_source_commitments_rewritten=False)
        data.update(legacy_source_migration_guard=legacy, active_desktop_migration_guard=active)
        matrix.check_migration(data, "x64", "x86")
        for group in (legacy, active):
            for key, value in group.items():
                group[key] = 0
                with self.subTest(key=key), self.assertRaises(ValueError):
                    matrix.check_migration(data, "x64", "x86")
                group[key] = value

    def test_universal_assembly_matches_every_native_archive_and_component(self):
        self.assertEqual(matrix.PLATFORMS, {"win-x64", "win-arm64"})
        self.check_assembly("win")
        with self.assertRaises(ValueError):
            matrix.check_payloads("linux", {}, {})
        # Keep coverage of archived Linux installer receipts.
        with patch.object(matrix, "PLATFORMS", matrix.PLATFORMS | {"win-x86", "linux-x64", "linux-arm64"}):
            self.check_assembly("linux")
            self.check_assembly("win")

    def check_assembly(self, system):
        native = {}
        for i, platform in enumerate(sorted(matrix.PLATFORMS)):
            if not platform.startswith(system + "-"):
                continue
            item = dict(platform=platform, version=matrix.CANDIDATE, archive_sha256=str(i)*64,
                        application_files=i+1, manifest_sha256=str(i+1)*64)
            if system == "win":
                item.update(launcher_sha256=str(i+2)*64)
            else:
                item.update(install_manifest_sha256=str(i+2)*64, installation_files=i+5)
            native[platform] = item
        matrix.check_payloads(system, native, native)
        for platform, item in native.items():
            for field in item:
                bad = copy.deepcopy(native)
                bad[platform][field] = "e"*64 if isinstance(item[field], str) else True
                with self.subTest(platform=platform, field=field), self.assertRaises(ValueError):
                    matrix.check_payloads(system, bad, native)
            bad = dict(native)
            del bad[platform]
            with self.assertRaises(ValueError):
                matrix.check_payloads(system, bad, native)

    def test_selected_clock_and_preserved_spend_controls_require_independent_evidence(self):
        cost = dict(paired_save_reload=True, invalid_pair_blocked=True, exact_decimal=True,
                    explicit_removal=True, draft_restored=True)
        reset = dict(run_cost=cost, cost_guard_survived_reset=True)
        dates = dict(ambiguity_blocked=True, review_opened=True, draft_isolated=True,
                     cleared_on_source_change=True, invoice_dates=["2026-05-16", "2026-06-21"],
                     posting_dates=["2026-03-03", "2026-03-04"])
        data = dict(event_date=dates, runtime_reset=reset)
        matrix.check_cost_and_event(data)
        for group in (cost, reset, dates):
            for field in group:
                if field == "run_cost":
                    continue
                old = group[field]
                group[field] = 1 if type(old) is bool else list(reversed(old))
                with self.subTest(field=field), self.assertRaises(ValueError):
                    matrix.check_cost_and_event(data)
                group[field] = old


    def test_external_observation_does_not_replace_an_absent_failed_or_partial_test(self):
        for state in ("skipped", "failed", "error", "unexecuted", "expected_failure"):
            with self.subTest(state=state):
                item = dict(id="GIT-281", status=matrix.WAIT, actual={"a":"passed", "b":state})
                _, counts, admitted = list(matrix.admit({"requirements":[item], "amendments":[]}))[0]
                self.assertEqual(counts, {matrix.WAIT:1})
                self.assertFalse(admitted)
        records = [dict(id="GIT-534", status=matrix.WAIT, actual={"a":"passed"}),
                   dict(id="GIT-281", status="PARTIAL", actual={"b":"passed"})]
        self.assertEqual(list(matrix.admit({"requirements":records, "amendments":[]}))[0][2], {})

    def test_synthetic_visual_evidence_requires_executed_checks_and_explicit_backdrop_result(self):
        data = dict(system_theme_switch=True, live_accent_change=True, new_control_accessibility=True,
                    opaque_fallback=True, live_workspace_controls=True, schedule_across_midnight=True,
                    simulated_pressure=True, high_contrast=True, motion_suppression=True,
                    navigation_click_and_key=True, preserved_results_and_drafts=True,
                    synthetic_platform_events=True, native_backdrop_reported=False,
                    palette_trials=512, text_scale_pct=200)
        matrix.visuals(data)
        for key in data:
            with self.subTest(field=key), self.assertRaises(ValueError):
                matrix.visuals(dict(data, **{key:1}))

    def test_repeated_timing_cannot_substitute_a_duplicate_run_or_altered_source(self):
        cold = dict(phase="cold",application_status="verified",verified_tasks=3,dependent_formula_tasks=1,
                    model_requests=0,published_reports=1,passed=True,application_seconds=1.2,
                    independent_verification_seconds=0.3,financial_values={"B2":2},populations={"B3":2},
                    independent_source_accounting={"distinct_source_hashes":1,"raw_detail_records":2,
                    "indexed_detail_records":2,"retained_inferred_heading_rows":1},
                    raw_run_record="application/runs/"+"a"*32+"/run.json")
        for key in ("physical_corpus_sha256","report_sha256","source_inventory_sha256","accountability_sha256"):
            cold[key] = "0"*64
        cold["warm_run"] = dict(copy.deepcopy(cold),phase="warm",raw_run_record="application/runs/"+"b"*32+"/run.json")
        self.assertEqual(matrix.check_repeat(cold,1),{"cold":1.2,"warm":1.2})
        for change in (dict(phase="cold"),dict(raw_run_record=cold["raw_run_record"]),dict(financial_values={}),
                       dict(physical_corpus_sha256="b"*64),dict(application_seconds=float("nan")),dict(verified_tasks=2),
                       dict(populations={}),dict(passed=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                matrix.check_repeat(dict(cold, warm_run=dict(cold["warm_run"],**change)),1)

    def test_native_scope_requires_a_linked_success_and_cannot_override_a_failure(self):
        item = dict(id="AIUX-003", status=matrix.PARTIAL, actual={"probe": "passed"})
        for row, expected in ((item, True), (dict(item, status="FAIL"), False),
                             (dict(item, actual={}), False), (dict(item, actual={"probe":"skipped"}), False),
                             (dict(item, id="MAX-10"), False)):
            report = {"requirements": [], "amendments": [row]}
            original = copy.deepcopy(report)
            self.assertEqual(bool(list(matrix.admit(report))[1][2]), expected)
            self.assertEqual(report, original)

    def test_master_and_addition_statements_still_match_the_original_ordered_specification(self):
        import verify_v07_requirements as verifier
        for path, digest in (
            (verifier.REGISTER, "b21c357316015ffa9be30fd527b0fbeb6f3dbd6a8c3552264c4b86a1ef566c14"),
            (verifier.ADDITIONS, "fa69bad55458217fae3b71ba988c9889313f4f38f8dd87b87d5cbcc652f6c059"),
        ):
            rows = verifier.load(path)["requirements"]
            self.assertEqual(verifier.identity([[r["id"], r["requirement"]] for r in rows]), digest)

    def test_trial_comparison_requires_two_controlled_arms_and_independent_financial_runs(self):
        def sample(active, number):
            checked = [dict(passed=True, branch=branch, cell=cell, expected="1.0", actual="1")
                       for branch in ("One", "Two") for cell in ("B1", "B2", "B3")]
            hits = int(active and number > 1)
            return dict(arm="learning_on" if active else "learning_off", round=number, recommendation_trials=4,
                        useful_recommendations=hits * 4, recommendation_usefulness=hits, recommendation_seconds=.04,
                        ordinary_interaction_events=int(active)*4, training_seconds=.2,
                        financial=dict(checked_output_cells=6, status="verified", correct=True,
                                       missing_expected_branches=[], checks=checked, unresolved_cells=0,
                                       llm_requests=0, llm_tokens=0, run_id=f"{4*int(active)+number:032x}",
                                       host_resident_bytes_after=101, elapsed_seconds=3.0, host_cpu_seconds=.5))
        identity = {"commit":"example"}
        receipt = dict(version=1, status="passed", synthetic=True, identity=identity,
                       acceptance=dict(all_saved_financial_outputs_match_independent_fixture_expectations=True,
                                       held_out_future_session_usefulness_improves=True,
                                       cold_start_did_not_claim_learning=True, disabled_arm_kept_interaction_storage_off=True),
                       rounds=[sample(active,n) for n in range(1,5) for active in (False,True)],
                       summary=dict(financial_trials=8, financial_trials_correct=8, mean_audit_seconds_on=3.,
                                    mean_audit_seconds_off=3., warm_recommendation_usefulness_on=1.,
                                    warm_recommendation_usefulness_off=0.))
        results = matrix.compare_learning(receipt,identity)
        self.assertEqual(results["on"]["mean_host_cpu_seconds"], .5)
        for modify in (lambda d:d["rounds"].pop(), lambda d:d.update(identity={}),
                       lambda d:d["rounds"][0].update(ordinary_interaction_events=1),
                       lambda d:d["rounds"][1]["financial"].update(host_cpu_seconds=float("nan")),
                       lambda d:d["rounds"][2]["financial"].update(run_id=d["rounds"][0]["financial"]["run_id"]),
                       lambda d:d["rounds"][0]["financial"]["checks"][0].update(actual="0.99"),
                       lambda d:d["summary"].update(mean_audit_seconds_on=.8)):
            bad = copy.deepcopy(receipt)
            modify(bad)
            with self.assertRaises(ValueError):
                matrix.compare_learning(bad,identity)
