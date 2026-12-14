"""Negative controls for supplementary installed-evidence reconciliation."""
from pathlib import Path
import copy
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import verify_v07_matrix as matrix


class InstalledMatrix(unittest.TestCase):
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
