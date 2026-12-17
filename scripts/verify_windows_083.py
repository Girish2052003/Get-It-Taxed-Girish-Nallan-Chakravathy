"""Reconcile the Windows maintenance requests with the installed and engine receipts.

Run only after verify_v07_matrix has independently checked this build's artifacts.
This additional gate cannot grant an exception to any signing or upgrade check.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re


NATIVE = {
    "local_excel": "live_activity.local_preview_while_planning live_activity.budget_pause_advice live_activity.review_only_delivery",
    "local_assistant": "live_activity.assistant_selection_boundaries",
    "connection_feedback": "provider_workflow.inline_pending_pass_failure stale_failed_model_test_discarded",
    "remove_and_reconnect": "provider_workflow.same_service_reselected provider_workflow.removed_saved_connection",
    "model_discovery": "provider_setup_before_model_selection catalogue_with_unsaved_key_and_blank_model provider_workflow.model_specific_reasoning_picker",
    "key_handling": "provider_workflow.isolated_dpapi_round_trip provider_workflow.masked_key_indicator",
    "save_choices": "provider_workflow.network_and_runtime_drafts_preserved provider_workflow.active_audit_preserved live_activity.limit_persisted_in_isolation",
    "model_capacity": "provider_workflow.model_effort_and_65536_saved provider_workflow.known_output_bound_checked",
    "live_card": "live_activity.sample_proposal_usage_and_eta live_activity.sample_capacity_guidance live_activity.separate_local_copy alia.real_ml_progress_rendered",
    "refresh_only_current_audit": "live_activity.refresh_preserves_drafts",
    "audit_modes": "alia.mode_catalog_matches_controls alia.mode_in_history_and_status alia.retained_mode_on_resume_and_model_routing",
    "learning_controls": "learning_controls.form_to_json_and_scoped_save learning_controls.json_validation_discard_and_apply learning_controls.live_scope_overview",
    "memory": "learning_controls.audit_guard_explained_memory_read_and_save",
    "chat_and_step_navigation": "guide_navigation",
    "source_layout": "live_activity.heading_choice_reset",
    "history": "history_controls.explicit_columns history_controls.search_and_navigation history_controls.cancelled_single_and_all history_controls.idle_guard",
    "pace": "workspace.windows_personalization.medium_default workspace.windows_personalization.pace_round_trip workspace.windows_personalization.closed_selector_wheel",
    "customize": "workspace.windows_personalization.installed_font_and_restore workspace.windows_personalization.appearance_only_autosave workspace.windows_personalization.search_grouping",
}
ENGINE = {"app_guide": 6, "audit_activity": 5, "source_cell_decoding": 3, "audit_history": 6, "guided_results": 4, "model_catalog": 13,
          "three_mode_application": 7, "extracted_copies": 4, "source_archives": 10, "planning_capacity_recovery": 21, "inventory_feedback": 4, "provider_output_capacity": 7,
          "observed_precision": 5, "explicit_price_variation": 11, "sales_return_reports": 16,
          "universal_audit_publication": 1, "universal_audit_scheme": 1, "universal_audit_reports": 5,
          "evidence_release": 13, "early_excel": 3, "fast_planning": 7, "hybrid_preservation": 6,
          "inferred_heading_tables": 17, "delivery_evidence": 8, "mcp": 10, "assistant_connection": 5,
          "unchanged_rule": 2, "prior_formulas": 3}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def review(directory, matrix, commit, run):
    return review_installed(directory, matrix, commit, run, version="0.8.3",
                            platforms={"win-x64", "win-x86", "win-arm64"},
                            installer_cases={"x64-native", "arm64-native", "arm64-compatible-x64", "x64-compatible-x86"},
                            engine=ENGINE)


def review_installed(directory, matrix, commit, run, *, version, platforms, installer_cases, engine, native_checks=NATIVE):
    require(re.fullmatch(r"[a-f0-9]{40}", commit) and run.isdecimal() and int(run) > 0, "Invalid source")
    require((matrix["commit"], matrix["run"], matrix["version"]) == (commit, int(run), version), "Stale installation checks")
    require(set(matrix["native"]) == platforms and set(matrix["installers"]) == installer_cases,
            "Incomplete Windows coverage")

    def read(name):
        path = directory / name
        require(not path.is_symlink() and path.resolve().is_relative_to(directory.resolve()), "Redirected evidence")
        payload = path.read_bytes()
        require(hashlib.sha256(payload).hexdigest() == matrix["input_sha256"][name], "Changed evidence " + name)
        return json.loads(payload)

    suite = read("V06-requirements-validation/engine-tests.json")
    require(suite["status"] == "passed" and suite["source_unchanged"] is True and suite["records_complete"] is True
            and suite["source"]["git_head"] == commit, "Engine receipt does not match the candidate")
    tests = {}
    for module, minimum in engine.items():
        selected = [row for row in suite["tests"] if row["id"].startswith("test_" + module + ".")]
        require(len({row["id"] for row in selected}) >= minimum and all(row["status"] == "passed" for row in selected),
                "Missing, skipped or failed tests for " + module)
        tests[module] = [row["id"] for row in selected]

    for target in matrix["native"]:
        app = read("Windows-validation-evidence-" + target[4:] + "/installed-demo/desktop-integration.json")
        require(app["desktop_architecture"]["payload_platform"] == target and app["desktop_version"] == version
                and app["audit"]["status"] == "verified", "Incorrect installed program " + target)
        form = app["windows_form_bindings"]
        for flag in ("synthetic_only", "displayed_native_wpf_window", "real_private_engine"):
            require(form[flag] is True, "Missing installed check " + flag)
        for group, flags in native_checks.items():
            for flag in flags.split():
                value = form
                for field in flag.split("."):
                    value = value[field]
                require(value is True, f"Failed {target} {group} {flag}")
        require(form["workspace"]["windows_personalization"]["themes_selected"] >= 5, "Missing theme selection")
    return {"version": version, "commit": commit, "run": int(run), "status": "passed",
            "installed": sorted(matrix["native"]), "checks_on_every_target": native_checks, "engine_tests": tests,
            "limits": ["Synthetic workbooks and controlled model replies. No live client acceptance.",
                       "The installed AI-led negative path checks pausing. The engine suite tests completion with a substitute provider.",
                       "Time estimates, proposal counts and usage depend on available measurements."]}


def main(reviewer=review):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("directory", "matrix", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    report = reviewer(args.directory, json.loads(args.matrix.read_bytes()), args.commit, args.run)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("All requested Windows regression groups passed on", *report["installed"])


if __name__ == "__main__":
    main()
