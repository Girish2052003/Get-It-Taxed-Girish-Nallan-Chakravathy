"""Reconcile installed application, installer and scale observations from a single build.

A local replay validates consistency. The trusted origin is the hosted workflow's
own artifact download, never an arbitrary file sent by a user. This does not sign
updates, replace a professional review or authorize a release.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from decimal import Decimal
from statistics import mean
from collections import Counter
from pathlib import Path

from source_identity import capture
from published_release_history import windows64_only
from verify_v06_requirements import (CANDIDATE, DESKTOP_CHECKS, PLATFORMS, demand, finite_measurement,
                                     positive_integer, verify_scale_receipts)
from verify_v07_requirements import PARTIAL, PASS, WAIT, reconcile, load, REGISTER

WINDOWS = {"x64-native": ("x64", "auto", "native"), "arm64-native": ("arm64", "auto", "native"),
           "arm64-compatible-x64": ("x64", "x64", "emulated_compatibility")}
MODES = ("deterministic", "hybrid", "agentic")
OBSERVATIONS = {
    "GIT-281": "All three choices and actual audit-start clicks in the installed Windows front end.",
    "GIT-362": "Verified the 51 bundled and 18 optional adapter identities. Per-host dispositions explicitly distinguish unavailable optional adapters from executed ones.",
    "GIT-419": "Four chronological trials per learning arm with held-out recommendation accuracy, actual saved report correctness, CPU, RSS and elapsed times. Controlled idle signal and generated inputs. No causal speedup inferred.",
    "GIT-421": "Typed provider, model and endpoint editing with a settings round trip on each installed target.",
    "GIT-454": "Two full saved-report runs on each of 1,000 and 10,000 distinct workbooks with identical input bytes.",
    "GIT-455": "Two complete physical inventories with 100,000 and 1,000,000 paths and known repeated content.",
    "GIT-481": "The same Windows setup installed and ran WPF with private Python, native libraries and local CRT on three 64-bit architecture cases. The hosts also have development tools.",
    "GIT-482": "Three Windows and two Linux packages with executed desktop and private engine.",
    "GIT-483": "Four Windows selection cases and four Linux selection cases, including host and payload identity.",
    "GIT-485": "Bundled private Linux application and interpreter on both Linux hosts. See documented OS prerequisites.",
    "GIT-486": "Each target opened the installed window and completed two synthetic branch reports.",
    "GIT-503": "Reviewed captured scope, dates and instructions for saved branch reports and exercised source binding on the installed Windows interface.",
    "GIT-512": "The installed history and inline recommendation actions preserved report selection, unsubmitted corrections and edited settings when refreshed.",
    "GIT-518": "The installed history view enabled opening the verified report, showed branch-specific evidence and exposed the existing correction form.",
    "GIT-502": "Input, output and mode controls drove actual audit jobs on every installed target.",
    "UIRUN-12": "Freshly created input and card received a name, focus geometry, type scale and styling on every mode and target.",
}

NATIVE_OBSERVATIONS = {
    "AIUX-003": "In each installed mode, system appearance followed injected light and dark settings. The live prompt changed foreground and size. Native OS event delivery remains untested.",
    "AIUX-005": "The same window changed themes during each mode's preview. The prompt, source, metric, current result and saved profile survived without restarting.",
    "AIUX-006": "A custom overnight schedule selected light at 20:00 and dark at 06:00 in all three modes. The test advanced an injected clock.",
    "AIUX-009": "For 512 seeded palette combinations per mode, the resolver checked derived text, status, border, accent, focus and button contrast against the selected surfaces. These are computed color checks.",
    "AIUX-011": "A configured tint produced a translucent card brush on Windows in all three modes. This establishes tint support only.",
    "AIUX-017": "A newly generated card used the selected corner radius of 17 and border width of 3. Changing the material to tint changed its brush opacity.",
    "AIUX-022": "Each mode applied a 16-unit base size and scaled real fields to 24 and 32 under simulated 150% and 200% settings. The resolved design also retained the bold choice.",
    "AIUX-023": "The generated card used 12 units of padding. Compact and spacious density changed resolved spacing from 7 to 14 for the tested spacing preference.",
    "AIUX-027": "A configured navigation transition started its timer and changed content opacity. Reduced and disabled settings resolved to different motion levels in the same window.",
    "AIUX-028": "Each mode resolved reduced motion to 15 and disabled motion to zero. A simulated accessibility preference stopped the running transition and restored full opacity.",
    "AIUX-034": "The deterministic workspace bound analysis and forecast chart points to engine coordinates and exact values. Selecting an analytical point exposed evidence and a drill-through operation.",
    "AIUX-035": "The deterministic follow-up reused the selected item group and measure. Its verified filtered total equalled the original point. This covers the tested follow-up operation.",
    "AIUX-042": "Disabling generated components removed the chart, dashboard and suggestions while retaining the exact analysis response. Restoring generation recovered the chart and draft follow-up in the deterministic workspace.",
    "AIUX-048": "The desktop resolved a named workspace override and an inherited company deadline for one audit. Linked engine tests separately established global, mode, company and workspace font-size inheritance.",
    "AIUX-056": "The deterministic analysis and forecast plots zoomed to two points, panned and filtered to one. The analytical point also drove a drill-through with the selected dimension and group.",
    "AIUX-064": "Every installed mode built editor and reader bindings for each registered workspace schema key except dashboard layout, which uses its own panel controls. The probe checked 50 categories.",
    "AIUX-067": "Each mode previewed a supported sentence changing theme, accent, motion, text size and density together. Linked engine tests exercised natural-language search and rejected unsupported edits. The grammar is bounded.",
    "AIUX-074": "The deterministic desktop saved a horizon of eight and restored the individual control to zero for automatic selection. It also reset individual chart options while retaining the engine result.",
    "AIUX-083": "The high-contrast palette activated in each installed mode. The 512 seeded palette trials included high-contrast checks at 7 to 1 and standard text checks at 4.5 to 1. This covers computed contrast.",
    "AIUX-086": "The installed controls applied a minimum prompt height of 48 and a focus border width of 5 on a newly generated field. This covers the tested interaction targets.",
    "AIUX-092": "A saved deterministic horizon left hybrid defaults unchanged. Each mode loaded its own editor schema. Linked tests exercised scope inheritance and distinct saved model assignments in assisted modes.",
    "AIUX-098": "The installed Windows package targets exercised real desktop controls, appearance, settings, generated fields and accessibility properties in three modes. OS signals were simulated and the matrix covers only its runner images.",
    "AIUX-100": "Installed WPF windows drove the private engine through actual audit-start clicks in three modes. Deterministic and hybrid runs verified. Agentic retained its mode through a controlled provider failure and resume.",
    "UIRUN-15": "In every installed mode, simulated high contrast, 200% scaling and reduced motion changed the ordinary workspace and stopped its transition. A generated field inherited the enlarged type and configured focus width. Native assistive software was outside this check."
}


def fields(record, **wanted):
    for k, v in wanted.items():
        demand(type(record.get(k)) is type(v) and record[k] == v, f"Missing or inconsistent {k}")


def flags(record, *keys):
    for key in keys:
        demand(record.get(key) is True, "Missing " + key)


def digest(value):
    demand(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "Missing SHA-256")
    return value


def check_repeat(cold, size):
    warm = cold["warm_run"]
    fields(cold, phase="cold")
    fields(warm, phase="warm")
    for item in (cold, warm):
        fields(item, application_status="verified", verified_tasks=3, dependent_formula_tasks=1,
               model_requests=0, published_reports=1, passed=True)
        for key in ("application_seconds", "independent_verification_seconds"):
            demand(finite_measurement(item[key], positive=True), "Missing execution timing")
        fields(item["independent_source_accounting"], distinct_source_hashes=size, raw_detail_records=2*size,
               indexed_detail_records=2*size, retained_inferred_heading_rows=size)
        for key in ("physical_corpus_sha256", "report_sha256", "source_inventory_sha256", "accountability_sha256"):
            digest(item[key])
        demand(re.fullmatch(r"application/runs/[a-f0-9]{32}/run\.json", item["raw_run_record"].replace("\\", "/")),
               "Invalid run identifier")
    demand(cold["raw_run_record"] != warm["raw_run_record"], "Duplicate measurement of one run")
    for key in ("financial_values", "physical_corpus_sha256", "populations"):
        demand(cold[key] == warm[key], "Cold and repeat disagree on " + key)
    return {phase["phase"]: phase["application_seconds"] for phase in (cold, warm)}


def visuals(data):
    fields(data, palette_trials=512, text_scale_pct=200)
    flags(data, "system_theme_switch", "live_accent_change", "new_control_accessibility", "opaque_fallback",
          "live_workspace_controls", "schedule_across_midnight", "simulated_pressure", "high_contrast",
          "motion_suppression", "navigation_click_and_key", "preserved_results_and_drafts", "synthetic_platform_events")
    demand(type(data.get("native_backdrop_reported")) is bool, "Missing native material observation")


def check_cost_and_event(workspace):
    event = workspace["event_date"]
    flags(event, "ambiguity_blocked", "review_opened", "draft_isolated", "cleared_on_source_change")
    fields(event, invoice_dates=["2026-05-16", "2026-06-21"], posting_dates=["2026-03-03", "2026-03-04"])
    runtime = workspace["runtime_reset"]
    flags(runtime, "cost_guard_survived_reset")
    flags(runtime["run_cost"], "paired_save_reload", "invalid_pair_blocked", "exact_decimal",
          "explicit_removal", "draft_restored")


def installed(platform, desktop, arch, portable, build):
    system, cpu = platform.split("-")
    wow = platform == "win-x86"
    host = "x64" if wow else cpu
    fields(portable, platform=platform, version=CANDIDATE, exact_archive_population_verified=True)
    demand(positive_integer(portable.get("application_files")), "Empty portable package")
    fields(desktop, desktop_version=CANDIDATE, private_engine_handshake=True)
    demand("headless_controls" not in desktop and "bindings" not in desktop, "Headless substitution")
    fields(desktop["engine_hello"], name="Get It Taxed", version=CANDIDATE, protocol=1)
    fields(desktop["desktop_architecture"], payload_platform=platform, native_arch=host,
           process_arch=cpu, emulated=wow if system=="win" else None)
    if system == "win":
        fields(arch, passed=True, platform=platform, native_execution=not wow,
               execution_mode="wow64_compatibility" if wow else "native")
        controls = desktop["windows_form_bindings"]
        flags(controls, "displayed_native_wpf_window", "real_private_engine", "typed_adapter_and_metadata_round_trip",
              "provider_setup_before_model_selection", "catalogue_with_unsaved_key_and_blank_model",
              "warning_label_and_message_separated", "unexpected_operation_errors_remain_generic")
    else:
        fields(arch, payload_platform=platform, native_arch=host, process_arch=cpu)
        from verify_native_distribution import verify_linux_abi_evidence
        fields(build, platform=platform, version=CANDIDATE, private_engine_native_execution=None,
               native_desktop_and_installer_gate=True, release_acceptance_complete=True)
        verify_linux_abi_evidence(build, platform, require_current_observation=True)
        digest(build["private_runtime_sha256"])
        fields(desktop, native_window_opened=True, desktop_framework="Avalonia")
        controls = desktop["ui_bindings"]
        flags(controls, "typed_custom_provider_mapping", "uses_real_engine")
    flags(controls, "provider_settings_file_round_trip", "synthetic_only", "concurrent_settings_write_rejected")
    audit = desktop["audit"]
    fields(audit, status="verified", execution_mode="deterministic", issues=[])
    fields(audit["summary"], branches=2, verified_cells=20, required_cells=20, unresolved_cells=0)
    demand(len(set(audit["reports"])) == len(audit["reports"]) == 2, "Two distinct branch reports required")
    alia = controls["alia"]
    flags(alia, *DESKTOP_CHECKS, "actual_button_clicks", "queued_mode_matches_sample_and_audit")
    fields(alia["audit_preference_scope"], explicit_review=True, stale_name_blocked=True, company_deadline=147.5,
           workspace_workers=1, hidden_sources=False, unscoped_next_run=True)
    modes = alia["mode_runs"]
    demand([m["mode"] for m in modes] == list(MODES) and len({m["run_id"] for m in modes}) == 3, "Missing audit mode")
    for item in modes[:2]:
        fields(item, status="verified", provider_profiles=0)
    fields(modes[2], status="waiting")
    demand(positive_integer(modes[2]["controlled_503_requests"]), "The offline provider failure was not exercised")
    workspace = controls["workspace"]
    check_cost_and_event(workspace)
    flags(workspace, "actual_button_clicks", "mode_profile_isolation", "deterministic_no_provider", "synthetic_only")
    fields(workspace, analytical_total="2676", forecast_periods=1200)
    for check, count in (("adaptive_analysis", 3), ("adaptive_forecast", 1200)):
        result = workspace[check]
        fields(result, result_count=count)
        flags(result, "visible_chart", "accessible_point", "point_evidence", "zoom_pan_filter", "style_round_trip",
              "layout_controls", "unchanged_engine_response")
    fields(workspace["adaptive_analysis"], dynamic_disabled=True, saved_style_restored=True,
           filtered_followup_total="900", exact_value="900")
    fields(workspace["history_review"], scope_and_period=True, plan_instructions=True, report_count=2,
           report_open_enabled=True, correction_form_enabled=True, evidence_clicks=2, branch_evidence_isolated=True,
           selection_and_drafts_preserved=True, unconfirmed_comparison_reopened=True,
           comparison_showed_observation_and_source=True)
    flags(controls["adaptive_workspace"], "recommendation_preserved_drafts",
          "inline_correction_pending_confirmation_and_followup_guards")
    factory = workspace["factory"]
    demand(set(factory) == set(MODES), "Incomplete settings matrix")
    for record in factory.values():
        fields(record, categories=50, maximum=True, editor_coverage=True, preview_preserved_draft=True, reset_preview=True)
        demand(positive_integer(record.get("registered")), "Missing editable settings")
        visuals(record["visual_interactions"])
    return {"package_sha256": digest(portable["archive_sha256"]), "windows_x86_wow64": wow,
            "audit_modes": {m["mode"]: m["status"] for m in modes},
            "native_backdrop": {m: factory[m]["visual_interactions"]["native_backdrop_reported"] for m in MODES},
            "settings": {m: factory[m]["registered"] for m in MODES}}


def check_payloads(system, inputs, portables):
    """Match every assembly input to the independently inspected native archive."""
    expected = {p for p in PLATFORMS if p.startswith(system + "-")}
    demand(isinstance(inputs, dict) and set(inputs) == expected and expected, "Unexpected universal installer inputs")
    for platform in expected:
        original = portables[platform]
        fields(original, platform=platform, version=CANDIDATE)
        hashes = ("archive_sha256", "manifest_sha256",
                  "launcher_sha256" if system == "win" else "install_manifest_sha256")
        counts = ("application_files",) if system == "win" else ("application_files", "installation_files")
        demand(all(positive_integer(original.get(k)) for k in counts), "Invalid native payload population")
        fields(inputs[platform], platform=platform, version=CANDIDATE,
               **{k: digest(original.get(k)) for k in hashes}, **{k: original[k] for k in counts})


def check_migration(data, host, cpu):
    """Recheck the migration evidence, including active desktop and historical x86 refusal cases."""
    fields(data, architecture_migration_tested=host != cpu)
    if host == cpu:
        fields(data, architecture_migration_user_data=None, legacy_source_migration_guard=None,
               active_desktop_migration_guard=None)
        return
    state = data.get("architecture_migration_user_data")
    demand(isinstance(state, dict), "Missing Windows migration evidence")
    fields(state, source_platform="win-"+host, target_platform="win-"+cpu, credential_backend="Windows DPAPI")
    flags(state, "private_data_outside_program_tree", "private_files_unchanged", "settings_equal",
          "credential_decrypted_by_both_installed_engines", "audit_tasks_and_attempt_counts_equal",
          "approved_memory_entry_equal", "source_populations_equal", "approved_memory_hint_retrieved",
          "company_isolation_retained")
    for key in ("preserved_file_count", "audit_task_count", "source_record_count"):
        demand(positive_integer(state.get(key)), "Missing migrated population " + key)
    for key, arch in (("before_process", host), ("after_process", cpu)):
        demand(isinstance(state.get(key), dict), "Missing process identity " + key)
        fields(state[key], native_arch=host, process_arch=arch, emulated=host != arch)
    active = data.get("active_desktop_migration_guard")
    demand(isinstance(active, dict), "Missing active-desktop migration refusal")
    flags(active, "actual_installed_gui_opened", "visible_owned_window", "cross_process_default_directory_identity",
          "migration_rejected", "active_gui_preserved", "application_files_unchanged",
          "retained_fixture_data_unchanged", "normal_shutdown_released_coordination")
    if cpu == "x86":
        legacy = data.get("legacy_source_migration_guard")
        demand(isinstance(legacy, dict), "Missing x86 migration refusal results")
        fields(legacy, migration_rejected=True, application_files_unchanged=True, private_files_unchanged=True,
               legacy_source_commitments_rewritten=False)
        demand(positive_integer(legacy.get("legacy_records_checked")), "Missing legacy records")
        digest(legacy.get("legacy_index_sha256"))


def check_installers(read, portables):
    groups = {}
    observed = {}
    for case,(cpu,choice,execution) in WINDOWS.items():
        data = read("Universal-installer-evidence-" + case, f"universal-{case}.json")
        host = case.split("-")[0]
        fields(data, platform="win-"+cpu, native_os_architecture=host, execution_mode=execution,
               requested_architecture=choice, version=CANDIDATE, passed=True, native_execution=host==cpu,
               independent_xlsx_oracle=True, x86_included=False, desktop_private_engine_handshake=True)
        demand("x86" in data["rejected_architectures"], "32-bit installer refusal was not tested")
        fields(data["desktop_architecture"], native_arch=host, process_arch=cpu, payload_platform="win-"+cpu,
               emulated=host!=cpu)
        engine = data["engine"]
        fields(engine, process_arch=cpu, native_arch=host, payload_platform="win-"+cpu, emulated=host!=cpu)
        demand(engine["python_version"].startswith("3.12.") and engine["loaded_crt"]
               and set(engine["loaded_crt"].values()) == {"bundled_engine"}
               and set(engine["native_imports"]) >= {"sqlite3", "lxml.etree", "cryptography.hazmat.bindings._rust", "_cffi_backend"},
               "Windows installer private runtime not established")
        demand(any(c.startswith("Reinstall removed stale") for c in data["checks"]), "Missing reinstall check")
        check_migration(data, host, cpu)
        check_payloads("win", data.get("input_portable_commitments"), portables)
        fields(data, launcher_sha256=portables["win-"+cpu]["launcher_sha256"])
        groups.setdefault("windows-assembly", set()).add(digest(data.get("assembly_receipt_sha256")))
        observed[case] = digest(data["setup_sha256"])
        groups.setdefault("windows", set()).add(observed[case])
    for cpu in ("x64", "arm64"):
        platform = "linux-" + cpu
        if platform not in PLATFORMS:
            continue
        for form in ("tar","deb"):
            case = platform + "-" + form
            data = read("Universal-POSIX-installer-evidence-" + case, f"universal-{case}.json")
            fields(data, platform=platform, installer_form=form, passed=True, automatic_native_selection=True,
                   user_chose_cpu_architecture=False, private_engine_handshake=True, version=CANDIDATE,
                   actual_native_window_opened=True, independent_xlsx_oracle=True, prior_audit_fixture_preserved=True,
                   ordinary_user_owns_application=True, separate_writable_user_data_preserved=True)
            fields(data["desktop_native_architecture"], native_arch=cpu, process_arch=cpu, payload_platform=platform)
            check_payloads("linux", data.get("input_portable_commitments"), portables)
            groups.setdefault("linux-assembly", set()).add(digest(data.get("assembly_receipt_sha256")))
            observed[case] = digest(data["installer_sha256"])
            groups.setdefault(form, set()).add(observed[case])
    demand(all(len(g)==1 for g in groups.values()), "Different installer bytes across hosts")
    return observed


def admit(report):
    """Preserve the engine report. Add external conclusions only to individually linked, observed rows."""
    rows = {}
    for key in ("requirements", "amendments"):
        result = []
        for record in report[key]:
            status = record["status"]
            observation = None
            if key == "amendments" and status in (PARTIAL, WAIT):
                observation = NATIVE_OBSERVATIONS.get(record["id"])
            if status == WAIT and record["id"] in OBSERVATIONS:
                observation = OBSERVATIONS[record["id"]]
            if "linux-x64" not in PLATFORMS and record["id"] in {"GIT-482", "GIT-483", "GIT-485"}:
                observation = None
            if observation and set(record["actual"].values()) == {"passed"}:
                status = PASS
                rows[record["id"]] = observation
            result.append(status)
        yield key, dict(Counter(result)), dict(rows)


def compare_learning(data, current):
    fields(data, version=1, status="passed", synthetic=True)
    demand(data["identity"] == current, "Mismatched learning benchmark")
    flags(data["acceptance"], "all_saved_financial_outputs_match_independent_fixture_expectations",
          "held_out_future_session_usefulness_improves", "cold_start_did_not_claim_learning",
          "disabled_arm_kept_interaction_storage_off")
    measurements = {}
    seen = set()
    reference = None
    demand(len(data["rounds"]) == 8, "Missing chronological measurements")
    summary = data["summary"]
    fields(summary, financial_trials=8, financial_trials_correct=8)
    for arm in ("off", "on"):
        rounds = [row for row in data["rounds"] if row["arm"] == "learning_" + arm]
        demand([r["round"] for r in rounds] == [1,2,3,4], "Unpaired learning rounds")
        for r in rounds:
            fields(r, recommendation_trials=4)
            count = r["useful_recommendations"]
            demand(type(count) is int and 0 <= count <= 4 and r["recommendation_usefulness"] == count/4,
                   "Missing or inconsistent advice measurement")
            if arm == "off":
                fields(r, ordinary_interaction_events=0)
            else:
                demand(positive_integer(r["ordinary_interaction_events"]), "Enabled event trial missing")
            item = r["financial"]
            fields(item, checked_output_cells=6, status="verified", correct=True, missing_expected_branches=[],
                   unresolved_cells=0, llm_requests=0, llm_tokens=0)
            demand(re.fullmatch(r"[a-f0-9]{32}", item["run_id"]) and item["run_id"] not in seen, "Learning run reused")
            seen.add(item["run_id"])
            demand(positive_integer(item["host_resident_bytes_after"]), "Missing resident sample")
            for value in (item["elapsed_seconds"], item["host_cpu_seconds"], r["recommendation_seconds"], r["training_seconds"]):
                demand(finite_measurement(value, positive=True), "Missing learning measurement")
            coords = {}
            for c in item["checks"]:
                flags(c, "passed")
                demand(Decimal(c["expected"]).is_finite() and Decimal(c["expected"]) == Decimal(c["actual"]),
                       "Learning test financial answers differ")
                coords[c["branch"],c["cell"]] = c["expected"]
            demand(len(item["checks"]) == 6 and len(coords) == 6 and len({b for b,_ in coords}) == 2
                   and {cell for _,cell in coords} == {"B1", "B2", "B3"}, "Incomplete measured financial check")
            if reference is None:
                reference = coords
            demand(coords == reference, "Financial inputs changed between learning arms")
        accuracy = sum(row["useful_recommendations"] for row in rounds[1:]) / 12
        timing = mean(row["financial"]["elapsed_seconds"] for row in rounds)
        demand(summary["warm_recommendation_usefulness_" + arm] == accuracy
               and summary["mean_audit_seconds_" + arm] == timing, "Inconsistent longitudinal summary")
        measurements[arm] = {"warm_top1":accuracy, "mean_elapsed_seconds":timing,
                             "mean_host_cpu_seconds":mean(row["financial"]["host_cpu_seconds"] for row in rounds),
                             "max_observed_host_bytes_after":max(row["financial"]["host_resident_bytes_after"] for row in rounds)}
    demand(measurements["on"]["warm_top1"] > measurements["off"]["warm_top1"], "Unconfirmed improvement")
    return measurements


def check_update(platform, data):
    if platform.startswith("win-"):
        fields(data, status="passed", platform="win32", payload_platform=platform, native_execution=platform!="win-x86")
        stage = data["signed_stage"]
        fields(stage, same_version=True, published_upgrade=False, ephemeral_test_key=True, wrong_key_rejected=True,
               package_verified=True, version=CANDIDATE, platform=platform)
        demand(positive_integer(stage["files"]), "Empty signed stage")
        digest(stage["manifest_sha256"])
        digest(stage["package_sha256"])
        prefix = ("Managed pairing and live settings survived activation, rollback and health recovery",
                  "Idle packaged MCP client released the private runtime",
                  "Complete staged version activated", "Explicit previous-version rollback passed",
                  "Initialization failure restored", "Staged bytes changed")
    else:
        fields(data, passed=True, platform=platform, version=CANDIDATE, same_version_activation_test=True,
               published_version_upgrade_tested=False, ephemeral_signing_key_used_only_in_isolated_test_installation=True)
        prefix = ("Authenticated same-version native payload activated", "Explicit rollback passed",
                  "Changed staged bytes were rejected")
    for start in prefix:
        demand(any(c.startswith(start) for c in data["checks"]), "Missing activation or recovery evidence")
    return {"same_version_test": True, "publisher_upgrade_tested": False, "launcher_sha256":digest(data["launcher_sha256"])}


def native_control_evidence(read, sha, run, platform, ml, suite, source):
    """Add independent native postconditions without double-counting the platform suite."""
    from paired_ollama import REQUIRED, RUNTIME_OPERATIONS, TEST_MODEL
    runtime = read("Native-model-evidence-" + platform, "managed-runtime-validation.json")
    fields(runtime, passed=True, platform=platform, controller_execution_mode="native",
           isolated_runtime_removed=True, owned_servers_exited=True, owned_runners_exited=True)
    paired = runtime["paired_control"]
    fields(paired, platform=platform, passed=True, commit=sha, run=run, stage="complete",
           inference_responses=2, chatgpt_ui_tested=False, financial_acceptance=False)
    observed = paired["verified"]
    demand(set(observed) == REQUIRED and REQUIRED <= set(paired["calls"]) and all(observed.values()),
           "Missing native model control checks")
    fields(observed["models.local.import"], blob_sha256=TEST_MODEL["sha256"])
    fields(observed["models.test"], schema_accepted=True,
           loaded_model_digest=observed["models.local.import"]["model_digest"])
    fields(observed["models.local.stop"], port_closed=True)
    digest(observed["guide.ask"]["response_sha256"])
    installation = runtime["paired_installation"]
    demand(set(installation) == RUNTIME_OPERATIONS, "Runtime repair evidence is incomplete")
    for item in installation.values():
        fields(item, archive_sha256=digest(runtime["runtime"]["archive_sha256"]),
               verified_files=runtime["runtime"]["retained_files"])
    verified = set(observed) | RUNTIME_OPERATIONS
    checks = {"models.local.pull":paired["registry_download"], "models.acceptance.start":paired["sample"]}
    if checks["models.local.pull"]["passed"]:
        fields(checks["models.local.pull"], passed=True, state="completed")
        digest(checks["models.local.pull"]["model_digest"])
        verified.add("models.local.pull")
    if checks["models.acceptance.start"]["passed"]:
        fields(checks["models.acceptance.start"], passed=True, reports=2, verified_cells=20,
               mode="agentic", status="verified")
        sample = checks["models.acceptance.start"]
        fields(sample["independent_check"], passed=True)
        demand({"planner", "verifier"} <= set(sample["completed_roles"]) and sample["profile_match"] is True,
               "The model sample did not prove the configured planner and verifier ran")
        verified.add("models.acceptance.start")
    if platform in ml["encoder_platforms"]:
        asset = read("ML-receipts-" + platform, "paired-asset-evaluation-" + platform + ".json")
        fields(asset, source_commit=sha, run=run, passed=True, offline=True, worker_isolated=True,
               ledger_match=True, runtime=platform, operation="intelligence.alia.asset.evaluate")
        demand(asset["archive_sha256"] in ml["platforms"][platform]["archive_sha256"].values(),
               "Unrecognized native library")
        fields(asset["qualification"], passed=True, probes=3, correct=3, financial_authority=False,
               semantic_quality_established=False, asset_sha256=ml["model_content_sha256"])
        verified.add(asset["operation"])
    from paired_supplements import supplemental
    additional_trials, trial_details = supplemental(read, sha, run, platform, source)
    verified.update(additional_trials)
    eligible = {name for name, row in suite["operations"].items() if row["visibility"]["paired"]}
    checked = {name for name, row in suite["operations"].items() if row["checked"]}
    demand(verified <= eligible and checked <= eligible, "Native trial names an unavailable operation")
    return {"supplemental":trial_details, "supplemental_checked":sorted(additional_trials),
            "external_trials":checks, "native_checks":sorted(verified), "additional":sorted(verified - checked),
            "combined_checked":len(verified | checked), "pending":sorted(eligible - verified - checked)}


def review(directory, sha, run):
    current = capture()
    demand(current["git_head"]==sha and re.fullmatch("[0-9a-f]{40}", sha), "Unexpected candidate")
    demand(run.isdecimal() and int(run)>0, "Invalid hosted run identifier")
    commitments = {}
    def read(folder, name):
        path = directory / folder / name
        demand(path.resolve().is_relative_to(directory.resolve()) and not path.is_symlink() and path.is_file(),
               "Missing or redirected artifact " + name)
        payload = path.read_bytes()
        commitments[f"{folder}/{name}"] = hashlib.sha256(payload).hexdigest()
        return json.loads(payload)
    suite = read("V06-requirements-validation", "engine-tests.json")
    report = reconcile(load(REGISTER), suite)
    demand(report==read("V06-requirements-validation", "master-assessment.json"), "Engine assessment mismatch")
    old = read("V06-requirements-validation", "v06-requirements-engine.json")
    fields(old, passed=True, publication_allowed=False)
    demand(old["source"]==current and len(old["requirements"])==145, "Stale prior receipt")
    financial = {n: read("Financial-scale-validation", f"financial-execution-{n}.json") for n in (1000,10000)}
    sources = {n: read("Source-scale-validation", f"source-scale-{n}.json") for n in (100000,1000000)}
    verify_scale_receipts(financial, sources, source_commit=sha, current=current)
    timings = {str(n):check_repeat(r,n) for n,r in financial.items()}
    from benchmark_lifelong_learning import implementation_identity
    from verify_v06_requirements import verify_benchmark
    verify_benchmark(read("V06-requirements-validation","alia-longitudinal.json"),sha,kind="longitudinal",current=current)
    learning = compare_learning(read("Lifelong-learning-validation","lifelong-learning.json"),implementation_identity())
    from verify_v07_ml import verify_ml
    ml = verify_ml(read, sha)
    from verify_platform_suites import compare_suites
    outcomes = compare_suites(read,suite,current)
    from measure_control_coverage import validate_receipt
    controls, native_control = {}, {}
    for platform in sorted(PLATFORMS):
        folder = "Windows-regression-log-" + platform.removeprefix("win-")
        measured = read(folder, "control-coverage.json")
        controls[platform] = validate_receipt(measured, read(folder, "platform-tests.json"), sha, run, platform)
        native_control[platform] = native_control_evidence(read, sha, run, platform, ml, measured, current)
    native, portables = {}, {}
    for p in sorted(PLATFORMS):
        windows = p.startswith("win-")
        folder = ("Windows-validation-evidence-" + p[4:]) if windows else ("POSIX-validation-evidence-"+p)
        portables[p] = read(folder, "portable-integrity.json")
        native[p] = installed(p, read(folder,"installed-demo/desktop-integration.json"),
                              read(folder,"installed-native-architecture.json"), portables[p],
                              {} if windows else read(folder,"posix-build.json"))
        native[p]["update_recovery"] = check_update(p,read(folder,"update-validation.json"))
        if windows and windows64_only(CANDIDATE):
            from verify_candidate_transition import review_trial
            native[p]["candidate_transition"] = review_trial(
                read("Transition-validation-evidence-" + p[4:], "candidate-transition.json"), p, portables[p]["archive_sha256"], controls[p]["route"])
    installers = check_installers(read, portables)
    demand(capture()==current, "Source changed during verification")
    (_, master, _), (_, additions, observations) = admit(report)
    return {"schema":1,"commit":sha,"source_sha256":current["bundle_sha256"],"run":int(run),
            "version": CANDIDATE, "input_sha256":commitments, "native":native, "installers":installers,
            "platform_test_inventory":outcomes, "control_coverage":controls, "native_control":native_control, "qualified_adapters":ml, "chronological_synthetic_comparison":learning, "cold_and_repeat_seconds":timings, "additional_scoped_passes":observations,
            "master_summary":master,"amendment_summary":additions, "publication_allowed":False,
            "limits":["Only accepted with original same-run hosted artifacts and verified workflow provenance.",
                      "OS input events and pressure in the three-mode visual tests are simulated.",
                      "The installed full agentic negative path uses an unavailable service. Live financial acceptance is separate.",
                      "This comparison cannot clear external approvals or sign a release."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    result = review(args.directory, args.commit, args.run)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(json.dumps({key:result[key] for key in ("master_summary","amendment_summary","publication_allowed")}))


if __name__ == "__main__":
    main()
