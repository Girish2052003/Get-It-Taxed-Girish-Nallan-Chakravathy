"""Fail closed unless all 145 v0.6 requirements have source-bound acceptance.

Engine acceptance is explicitly provisional until the native installer,
publisher-trust migration, rollback and final release gates also pass.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from source_identity import ROOT, capture, sha256

CANDIDATE = json.loads((ROOT / "engine/getittaxed/__init__.py").read_text().split("=", 1)[1].strip())

EXPECTED_IDS = [f"ALIA-{n:02d}" for n in range(1, 26)] + [f"MODE-{n:03d}" for n in range(1, 121)]
REQUIREMENT_IDENTITY = "c076a820ce051d4329c902ac76cc1ba4f89ccfc26c46f38f27ff3efb8ba7abfc"
DOCUMENTS = {"docs/specs/v06-alia-architecture.md": "f3abd0261b22c6bdca6a4dbc6f71b947121f8c1befc7df79049139b3bdc8aec4",
             "docs/specs/v06-three-modes-architecture.md": "87899aacc238f3783c7abf0d9ff66b8918414de7eaaf7530350660e37420b9a1"}
from published_release_history import release_platform_directories
PLATFORMS = set(release_platform_directories(CANDIDATE))
DESKTOP_CHECKS = ("actual_button_clicks", "real_private_engine", "mode_catalog_matches_controls",
    "fresh_recommendations_require_acceptance", "upgrade_opt_outs_preserved", "onboarding_click_round_trip",
    "unsaved_choices_preserved", "bootstrap_provenance_rendered", "inline_advice_without_learning_page",
    "branch_scope_and_stale_view_isolation", "reviewed_source_authorize_revoke_round_trip", "agentic_provider_requirement",
    "retained_mode_on_resume_and_model_routing", "mode_in_history_and_status", "configuration_based_mode_advice_without_switching",
    "real_ml_progress_rendered", "quick_pause_round_trip", "suggestions_never_switch_modes")
MODE_CHECKS = {"all_three_actual_saved_reports_verified", "identical_retained_input_bytes", "all_modes_use_actual_shared_ml",
    "zero_deterministic_agent_and_provider_invocations", "fully_local_hybrid_needs_no_provider",
    "agentic_protocol_and_controlled_tool_executed", "actual_time_and_resource_observations", "inputs_and_source_unchanged"}
LONGITUDINAL_CHECKS = {"source_bundle_unchanged_during_measurement", "day_one_prior_evaluated_without_company_history",
    "day_one_discovery_bound_to_current_inputs", "cold_sessions_have_no_learned_models",
    "ordinary_activity_trained_preference_and_workflow", "held_out_preference_benefit_measured",
    "held_out_workflow_benefit_measured", "changed_preferences_adapt", "changed_workflow_adapts",
    "disabled_arm_kept_behavior_and_training_storage_off", "fitting_promotion_and_external_groups_separate",
    "portfolio_uses_real_attributed_execution_receipts", "portfolio_evaluated_on_external_tasks",
    "portfolio_no_worse_than_training_selected_static_method"}


def demand(value, reason):
    if not value:
        raise ValueError(reason)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def verify_register(register, root=ROOT):
    root = Path(root)
    demand(register.get("release") == "0.6.0", "The requirement register belongs to another release")
    rows = register.get("requirements", [])
    demand([row.get("id") for row in rows] == EXPECTED_IDS, "The exact 25 ALIA and 120 mode requirements are mandatory")
    identity = [(row["id"], row.get("requirement"), row.get("source")) for row in rows]
    digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    demand(digest == REQUIREMENT_IDENTITY, "A supplied requirement was changed or omitted")
    demand({item.get("path"): item.get("sha256") for item in register.get("source_documents", [])} == DOCUMENTS,
           "The source design commitments changed")
    for path, digest in DOCUMENTS.items():
        demand(sha256(root / path) == digest, "The supplied design text changed: " + path)
    for row in rows:
        demand(row.get("status") in {"implemented_pending_acceptance", "implemented_pending_release_validation", "validated"},
               row["id"] + " still has a required implementation gap")
        demand(row.get("implementation") and row.get("acceptance") and row.get("behavior"),
               row["id"] + " lacks implementation, behavior or executable acceptance")
        for path in row["implementation"]:
            location = root / path
            demand(not location.is_symlink() and location.is_file() and location.resolve().is_relative_to(root.resolve()),
                   row["id"] + " names missing or external implementation")
        demand(any(check.get("kind") in {"engine", "complete_engine_suite"} for check in row["acceptance"]),
               row["id"] + " lacks executable engine acceptance")
        for check in row["acceptance"]:
            demand(check.get("scenario"), row["id"] + " has an unexplained acceptance check")
            if check.get("kind") == "engine":
                path = check.get("path", "")
                demand(path.startswith("engine/tests/test_") and (root / path).is_file(), row["id"] + " has a missing test")
            else:
                demand(check.get("kind") in {"complete_engine_suite", "desktop", "longitudinal", "three_modes", "financial_scale", "source_scale", "native_release"},
                       row["id"] + " has an unknown acceptance contract")
    return rows


def verify_suite(receipt, source_commit, current):
    demand(receipt.get("status") == "passed" and receipt.get("source_unchanged") is True
           and receipt.get("records_complete") is True and receipt.get("suite") == "complete_engine_discovery",
           "A complete, stable-source engine run is required")
    source = receipt.get("source", {})
    demand(source.get("git_head") == source_commit and source.get("bundle_sha256") == current["bundle_sha256"]
           and source.get("files_sha256") == current["files_sha256"], "Engine acceptance belongs to different source bytes")
    tests = receipt.get("tests", [])
    demand(tests and len(tests) == receipt.get("tests_run") and len({test["id"] for test in tests}) == len(tests),
           "The engine receipt is incomplete or repeats test identities")
    demand(all(test.get("status") in {"passed", "skipped", "expected_failure"} for test in tests), "A recorded engine test did not pass")
    grouped = {}
    for test in tests:
        name = "engine/tests/" + test["id"].split(".")[0] + ".py"
        grouped.setdefault(name, []).append(test)
    return grouped


def bound_identity(identity, expected, source_commit, label):
    demand(identity.get("git_head") == source_commit
           and identity.get("files_sha256") == expected["files_sha256"]
           and identity.get("bundle_sha256") == expected["bundle_sha256"],
           label + " lacks the complete current source identity")


def positive_integer(value):
    return type(value) is int and value > 0


def finite_measurement(value, *, positive=False):
    return type(value) in (int, float) and math.isfinite(value) and (value > 0 if positive else value >= 0)


def decimal_value(value):
    demand(isinstance(value, str) and re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value),
           "Evidence needs an explicit finite decimal string")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("Invalid decimal evidence") from error
    demand(result.is_finite(), "Nonfinite financial evidence")
    return result


def verify_mode_records(receipt):
    demand(receipt.get("schema_version") == 1, "Unsupported three-mode benchmark schema")
    modes = receipt.get("modes", [])
    demand(len(modes) == 3 and [row.get("mode") for row in modes] == ["deterministic", "hybrid", "agentic"],
           "Three actual distinct mode records are required")
    inputs = set()
    for row in modes:
        demand(row.get("status") == "verified" and row.get("financial_correct") is True
               and row.get("real_shared_ml_execution") is True and row.get("source_rows") == 3
               and row.get("unresolved_cells") == 0 and positive_integer(row.get("attempts_started"))
               and type(row.get("repairs")) is int and row["repairs"] >= 0,
               "A mode lacks actual complete financial and ML observations")
        demand([decimal_value(value) for value in row.get("actual_values", [])] == [Decimal("11.25"), Decimal("3")]
               and [decimal_value(value) for value in row.get("independent_expected_values", [])] == [Decimal("11.25"), Decimal("3")],
               "A mode's saved report differs from the authored independent financial fixture")
        for field in ("report_sha256", "input_template_sha256", "input_source_sha256"):
            demand(re.fullmatch(r"[0-9a-f]{64}", str(row.get(field, ""))), "A mode lacks retained input/report bytes")
        inputs.add((row["input_template_sha256"], row["input_source_sha256"]))
        demand(positive_integer(row.get("report_bytes")) and finite_measurement(row.get("wall_seconds"), positive=True)
               and finite_measurement(row.get("cpu_seconds_self_and_reaped_children"))
               and positive_integer(row.get("memory", {}).get("observer_peak_rss_bytes"))
               and type(row.get("provider_requests")) is int and row["provider_requests"] >= 0,
               "A mode's actual resource/provider observations are incomplete")
    demand(len(inputs) == 1, "Modes did not use identical retained input bytes")
    deterministic, hybrid, agentic = modes
    demand(deterministic.get("deterministic_isolation") == {"agent_construction": 0, "provider_request": 0}
           and deterministic["provider_requests"] == hybrid["provider_requests"] == 0
           and agentic["provider_requests"] > 0 and agentic.get("agent_requested_controlled_deterministic_tool") is True,
           "The actual mode isolation, local hybrid or controlled agentic path did not pass")


def verify_longitudinal_records(receipt):
    demand(receipt.get("version") == 1 and receipt.get("identity_after") == receipt.get("identity"),
           "Longitudinal source changed or uses an unknown schema")
    bootstrap, behavior, portfolio = (receipt.get(key, {}) for key in ("day_one", "behavior", "strategy_portfolio"))
    priors = bootstrap.get("general_priors", [])
    demand(bootstrap.get("status") == "ready" and bootstrap.get("prior_feedback") == bootstrap.get("prior_models") == 0
           and priors and all(row.get("accepted") is True and positive_integer(row.get("evaluated_items"))
                             and row.get("correct") == row["evaluated_items"]
                             and row.get("real_world_semantic_pretraining") is False for row in priors)
           and bootstrap.get("capture_status") == "captured" and positive_integer(bootstrap.get("source_candidates"))
           and positive_integer(bootstrap.get("template_candidates")) and bootstrap.get("source_commitments_match") is True
           and bootstrap.get("template_commitments_match") is True and bootstrap.get("financial_authority") is False,
           "Day-one evidence is incomplete or overclaims semantic/financial authority")
    checkpoints = behavior.get("checkpoints", [])
    expected = {(arm, phase) for arm in ("learning_on", "learning_off")
                for phase in ("cold", "warm", "changed_before_learning", "changed_after_learning")}
    indexed = {(row.get("arm"), row.get("phase")): row for row in checkpoints}
    demand(len(checkpoints) == len(expected) and set(indexed) == expected, "Longitudinal checkpoint population is incomplete")
    for row in checkpoints:
        records = row.get("records", [])
        demand(positive_integer(row.get("trials")) and len(records) == row["trials"]
               and row.get("labels_admitted") == 0 and row.get("labels_used_for_model_or_parameter_selection") is False,
               "Held-out longitudinal trials were omitted or admitted for fitting")
        for task in ("preference", "workflow"):
            hit_count = sum(bool(record.get(task, {}).get("ranking")) and record[task]["ranking"][0] == record.get("gold_action")
                            for record in records)
            demand(row.get(task + "_top1") == hit_count / len(records), "Longitudinal summary differs from actual trial rankings")
        if row["phase"] == "cold" and row["arm"] == "learning_on":
            demand(all(not record.get("preference", {}).get("model_versions")
                       and record.get("workflow", {}).get("learned") is False for record in records),
                   "Cold-start trials already contained trained personal models")
    for metric in ("preference_top1", "workflow_top1"):
        demand(indexed["learning_on", "warm"][metric] > indexed["learning_off", "warm"][metric]
               and indexed["learning_on", "changed_after_learning"][metric] > indexed["learning_on", "changed_before_learning"][metric],
               "Actual held-out observations do not show the claimed benefit and adaptation")
    storage = behavior.get("disabled_storage_counts", {})
    demand(storage and all(type(value) is int and value == 0 for value in storage.values())
           and behavior.get("learning_page_opened") is False, "Disabled learning accumulated data or required the Learning page")
    models = [*behavior.get("models", {}).get("learning_on", []), *portfolio.get("models", [])]
    demand({"content_recommendation", "markov_workflow"} <= {m.get("algorithm_id") for m in models if m.get("metrics", {}).get("accepted") is True},
           "Ordinary activity did not establish the required evaluated models")
    demand(models and all(m.get("training_holdout_disjoint") is True and m.get("external_test_groups_disjoint") is True
                          and set(m.get("training_groups", [])).isdisjoint(m.get("promotion_holdout_groups", [])) for m in models),
           "Fitting and independent evaluation groups overlap")
    training, external = portfolio.get("training_tasks", []), portfolio.get("external_tasks", [])
    after = portfolio.get("after", {})
    rows = after.get("rows", [])
    demand(training and external and len(rows) == len(external) == after.get("trials")
           and portfolio.get("attributed_feedback", {}).get("feedback_count") == 2 * len(training)
           and all(row.get("admitted_for_training") is False for row in external)
           and all(row.get("model_versions") for row in rows), "Portfolio lacks actual attributed and held-out task observations")
    tasks = {row["group"]: row for row in external}
    demand(len(tasks) == len(external) and {row.get("group") for row in rows} == set(tasks), "Portfolio external task population differs")
    for row in rows:
        utilities = tasks[row["group"]].get("algorithm_utilities", {})
        demand(row.get("selected_algorithm") in utilities and row.get("measured_utility") == utilities[row["selected_algorithm"]],
               "Portfolio selected utility differs from its actual algorithm execution receipt")
    utility = sum(row["measured_utility"] for row in rows) / len(rows)
    static = portfolio.get("training_selected_static_algorithm")
    demand(all(static in row.get("algorithm_utilities", {}) for row in external), "The static comparison algorithm is absent")
    static_utility = sum(row["algorithm_utilities"][static] for row in external) / len(external)
    demand(after.get("mean_utility") == utility and portfolio.get("external_static_mean_utility") == static_utility
           and utility >= static_utility, "Portfolio summary differs from actual held-out utility")


def verify_benchmark(receipt, source_commit, *, kind, current=None):
    demand(receipt.get("status") == "passed" and receipt.get("synthetic") is True,
           "A passing, explicitly synthetic benchmark is required")
    checks = receipt.get("acceptance", {})
    expected = {"three_modes": MODE_CHECKS, "longitudinal": LONGITUDINAL_CHECKS}.get(kind)
    demand(expected is not None and set(checks) == expected and all(value is True for value in checks.values()),
           "A required benchmark acceptance criterion failed or is absent")
    if kind == "three_modes":
        bound_identity(receipt.get("identity", {}), current or capture(), source_commit, "Three-mode benchmark")
        verify_mode_records(receipt)
    else:
        from benchmark_alia_longitudinal import implementation_identity
        bound_identity(receipt.get("identity", {}), implementation_identity(), source_commit, "Longitudinal benchmark")
        verify_longitudinal_records(receipt)


def engine_acceptance(register, suite, desktop, longitudinal, three_modes, *, source_commit, current=None):
    rows = verify_register(register)
    current = current or capture()
    tests = verify_suite(suite, source_commit, current)
    verify_benchmark(longitudinal, source_commit, kind="longitudinal")
    verify_benchmark(three_modes, source_commit, kind="three_modes", current=current)
    demand(desktop.get("passed") is True and desktop.get("real_engine") is True and desktop.get("headless_controls") is True
           and desktop.get("hello", {}).get("version") == CANDIDATE, "The actual current desktop/engine bindings did not pass")
    # Full control acceptance, not the focused --alia-only development shortcut.
    alia = desktop.get("bindings", {}).get("alia", {})
    demand(all(alia.get(check) is True for check in DESKTOP_CHECKS), "The full desktop run omitted a required ALIA/mode control")
    output = []
    for row in rows:
        modules, observed, pending = [], [], []
        for check in row["acceptance"]:
            kind = check["kind"]
            if kind == "engine":
                actual = tests.get(check["path"], [])
                demand(actual and any(test["status"] == "passed" for test in actual),
                       row["id"] + " has no passing executed test in " + check["path"])
                modules.append({"path": check["path"], "sha256": sha256(ROOT / check["path"]),
                                "passed": [test["id"] for test in actual if test["status"] == "passed"],
                                "skipped": [test for test in actual if test["status"] != "passed"]})
            elif kind in {"native_release", "financial_scale", "source_scale"}:
                pending.append(kind)
            else:
                observed.append(kind)
        output.append({"id": row["id"], "implementation": {path: sha256(ROOT / path) for path in row["implementation"]},
                       "engine_tests": modules, "other_engine_acceptance": sorted(set(observed)),
                       "release_gates_pending": sorted(set(pending)), "status": "engine_validated_release_pending"})
    return {"schema_version": 1, "version": CANDIDATE, "status": "engine_validated_release_pending", "passed": True,
            "publication_allowed": False, "source": current | {"git_head": source_commit}, "requirement_count": len(output),
            "requirements": output, "tests_run": suite["tests_run"], "skipped_tests": suite["skipped"],
            "limits": register.get("evidence_limits", []),
            "required_release_gates": ["five_native_targets", "actual_installer_publisher_handoff", "signed_update_rollback",
                                       "1000_and_10000_financial_workbooks", "100000_and_1000000_source_files",
                                       "qualified_optional_model_and_native_provisioning",
                                       "installed_alia_startup_persistence_and_recovery"]}


def verify_scale_receipts(financial, sources, *, source_commit, current=None):
    current = current or capture()
    demand(set(financial) == {1000, 10000} and set(sources) == {100000, 1000000}, "Mandatory scale workloads are missing")
    from benchmark_financial_execution import engine_identity
    expected_financial_identity = engine_identity()
    for count, receipt in financial.items():
        identity = receipt.get("code_identity", {})
        bound_identity(identity, current, source_commit, "Financial scale receipt")
        demand(all(identity.get(key) == expected_financial_identity[key]
                   for key in ("engine_version", "engine_python_sources_sha256", "benchmark_sha256")),
               "Financial scale engine or benchmark bytes changed")
        workload = receipt.get("workload", {})
        demand(receipt.get("passed") is True and receipt.get("schema") == 1
               and workload.get("physical_xlsx_files") == workload.get("distinct_semantic_contents") == count
               and workload.get("rows_per_file") == 2 and workload.get("detail_records") == count * 2
               and receipt.get("verified_tasks") == 3 and receipt.get("dependent_formula_tasks") == 1
               and receipt.get("published_reports") == 1 and receipt.get("application_status") == "verified"
               and receipt.get("model_requests") == 0,
               "Financial scale receipt is absent or not a complete saved report")
        rows = count * 2
        expected = {"B2": Decimal(rows), "B3": Decimal(rows * (rows + 1)) / 200, "B4": Decimal(rows + 1) / 200}
        values = receipt.get("financial_values", {})
        demand(set(values) == set(expected), "Saved financial cells are incomplete")
        for cell, value in expected.items():
            demand(decimal_value(values[cell].get("saved")) == decimal_value(values[cell].get("expected")) == value,
                   "Saved financial values differ from the independently authored workload")
        population = receipt.get("populations", {})
        demand(set(population) == {"B2", "B3"} and all(
            item.get("source_workbooks") == count and item.get("selected_records") == rows
            and item.get("every_physical_detail_row_selected_once") is True and item.get("excluded_records") == 0
            and item.get("explicitly_excluded_heading_rows") == count for item in population.values()),
            "The saved financial report lacks complete physical row accounting")
        for field in ("report_sha256", "accountability_sha256", "source_inventory_sha256"):
            demand(re.fullmatch(r"[0-9a-f]{64}", str(receipt.get(field, ""))), "Financial scale lacks retained output/input hashes")
    for count, receipt in sources.items():
        bound_identity(receipt.get("code_identity", {}), current, source_commit, "Source scale receipt")
        groups = {100000: 1000, 1000000: 16}[count]
        demand(receipt.get("passed") is True and type(receipt.get("physical_files")) is int
               and receipt["physical_files"] == count and receipt.get("content_groups") == groups
               and receipt.get("rows_per_file") == 2 and receipt.get("extraction_errors") == 0
               and positive_integer(receipt.get("raw_detail_records")) and positive_integer(receipt.get("indexed_detail_records"))
               and receipt["raw_detail_records"] == receipt["indexed_detail_records"] == count * 2
               and receipt.get("retained_inferred_heading_rows") == count,
               "Source population scale receipt is absent or has incomplete physical row counts")
        cycles, tail = divmod(count, groups)
        expected_sum = Decimal(2 * (cycles * groups * (groups + 1) + tail * (tail + 1))) / 200
        demand(decimal_value(receipt.get("raw_decimal_sum")) == decimal_value(receipt.get("indexed_decimal_sum")) == expected_sum,
               "Source population totals differ from the independently authored corpus")
        demand(re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("source_inventory_sha256", ""))),
               "Source population lacks its immutable catalogue commitment")


def verify_optional_model_release(directory, source_commit):
    from build_optional_ml_catalogue import source_identity
    from verify_pretrained_release import validate
    catalogue = load(Path(directory) / "ML-Catalogue.json")
    expected = source_identity()
    demand(catalogue.get("source_commit") == source_commit and catalogue.get("source_dirty") is False
           and all(catalogue.get(key) == expected[key] for key in ("application_version", "source_hash_format", "source_sha256"))
           and len(catalogue.get("runtimes", [])) == len(PLATFORMS)
           and {row.get("platform") for row in catalogue["runtimes"]} == PLATFORMS,
           "Optional model delivery lacks all exact native source identities")
    paths = validate(catalogue, directory)
    return {"catalogue_sha256": sha256(Path(directory) / "ML-Catalogue.json"),
            "native_provisioning": {load(path)["runtime"]: {"status": "qualified" if load(path).get("passed") is True else "unavailable",
                                                          "receipt_sha256": sha256(path)} for path in paths}}


def validate_installed_alia_summary(summary):
    """Keep public receipt refreshes within the measured lifecycle claim."""
    reason = "Formal release evidence has incomplete installed ALIA lifecycle acceptance"
    demand(isinstance(summary, dict) and summary.get("scope") == "installed_command_and_process_loss"
           and all(summary.get(field) is False for field in
                   ("os_login_event_observed", "os_reboot_observed", "gui_close_observed")), reason)
    platforms = summary.get("platforms", {})
    demand(isinstance(platforms, dict) and set(platforms) == PLATFORMS, reason)
    for platform, item in platforms.items():
        demand(isinstance(item, dict) and all(isinstance(item.get(field), str) and re.fullmatch(r"[0-9a-f]{64}", item[field])
               for field in ("receipt_sha256", "private_runtime_sha256", "startup_command_sha256")), reason)
        if platform.startswith("linux-"):
            demand(item.get("registration_backend") == "linux_user_systemd"
                   and item.get("execution_mode") == "matching_linux_abi"
                   and "native_execution" in item and item["native_execution"] is None, reason)
        else:
            modes = {"native", "wow64_compatibility"} if platform == "win-x86" else {"native"}
            demand(item.get("registration_backend") in {"windows_current_user_run", "windows_current_user_startup_folder"}
                   and item.get("execution_mode") in modes
                   and item.get("native_execution") is (item["execution_mode"] == "native"), reason)
    return summary


def verify_installed_alia_release(directory, source_commit):
    """Require observed installed lifecycle transitions for every release target."""
    from verify_alia_installation import source_identity, validate_result
    directory = Path(directory)
    expected_names = {f"alia-installed-{platform}.json" for platform in PLATFORMS}
    demand({path.name for path in directory.glob("alia-installed-*.json")} == expected_names,
           "Installed ALIA evidence must cover exactly all declared release platforms")
    demand(re.fullmatch(r"[0-9a-f]{40}", str(source_commit)), "Installed ALIA evidence needs its exact candidate commit")
    # Publisher metadata may have a later Git HEAD. The existing engine gate
    # binds all current release inputs to the accepted candidate; compare the
    # native receipt's canonical engine/probe bytes with those same current
    # inputs and retain the actual built candidate identity here.
    expected_source = {**source_identity(), "source_commit": source_commit}
    verified = {}
    for platform in sorted(PLATFORMS):
        path = directory / f"alia-installed-{platform}.json"
        demand(path.is_file() and not path.is_symlink(), "Installed ALIA evidence must be a regular generated receipt")
        receipt = load(path)
        demand(isinstance(receipt, dict) and receipt.get("source_identity") == expected_source,
               "Installed ALIA evidence belongs to different candidate source or acceptance code")
        # This validates measured registration, native identity and ordered
        # process/job observations. A passed flag or forms receipt is not enough.
        validate_result(receipt, platform, CANDIDATE, expected_source=expected_source)
        verified[platform] = {"receipt_sha256": sha256(path), "execution_mode": receipt["execution_mode"],
                              "native_execution": receipt["native_execution"],
                              "private_runtime_sha256": receipt["private_runtime_sha256"],
                              "registration_backend": receipt["registration"]["backend"],
                              "startup_command_sha256": receipt["registration"]["command_sha256"]}
    return validate_installed_alia_summary({"scope": "installed_command_and_process_loss", "platforms": verified,
            "os_login_event_observed": False, "os_reboot_observed": False, "gui_close_observed": False})


def release_acceptance(engine, upgrades, financial, sources, *, source_commit, directory=None):
    demand(engine.get("status") == "engine_validated_release_pending" and engine.get("passed") is True
           and engine.get("requirement_count") == 145 and [item["id"] for item in engine["requirements"]] == EXPECTED_IDS,
           "Release lacks complete prior engine acceptance")
    current = capture()
    demand(engine["source"]["git_head"] == source_commit and engine["source"]["files_sha256"] == current["files_sha256"],
           "Release and accepted engine source differ")
    demand(upgrades.get("schema") == 2 and upgrades.get("passed") is True and upgrades.get("to_version") == CANDIDATE
           and upgrades.get("legacy_trust_chain_preserved") is True, "Actual preserved historical trust and migration evidence is required")
    migrations = upgrades.get("publisher_migrations", [])
    demand(len(migrations) == len(PLATFORMS) and {row.get("platform") for row in migrations} == PLATFORMS,
           "All declared actual installer/update/rollback targets are mandatory")
    from verify_publisher_migration import validate_migration_result
    from release_trust import upgrade_matrix
    for row in migrations:
        validate_migration_result(row, row["platform"], CANDIDATE, allow_wow64=row["platform"] == "win-x86")
    expected = upgrade_matrix(CANDIDATE)["include"]
    demand(upgrades.get("expected_client_count") == len(expected)
           and {row.get("case") for row in upgrades.get("upgrades", [])} == {row["case"] for row in expected},
           "Historical upgrade evidence population is incomplete")
    verify_scale_receipts(financial, sources, source_commit=source_commit, current=current)
    demand(directory is not None, "Optional model delivery evidence is mandatory")
    optional_models = verify_optional_model_release(directory, source_commit)
    installed_alia = verify_installed_alia_release(directory, source_commit)
    return {**engine, "status": "release_validated", "publication_allowed": True,
            "requirements": [{**row, "status": "validated", "release_gates_pending": []} for row in engine["requirements"]],
            "native_platforms": sorted(PLATFORMS), "historical_upgrade_cases": len(expected),
            "financial_workloads": sorted(financial), "source_workloads": sorted(sources),
            "optional_models": optional_models,
            "installed_alia": installed_alia,
            "online_delivery": "The activated public feed is checked after publication by the separate live delivery workflow."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("engine", "release", "register"), required=True)
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--source-commit")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    register = load(ROOT / "docs/specs/v06-traceability.json")
    if args.stage == "register":
        print(json.dumps({"requirements": len(verify_register(register)), "structure_valid": True, "acceptance_executed": False}))
        return
    demand(args.directory and args.output and args.source_commit, "Evidence directory, output and exact source commit are mandatory")
    directory = args.directory
    if args.stage == "engine":
        result = engine_acceptance(register, load(directory / "engine-tests.json"), load(directory / "headless-bindings.json"),
                                   load(directory / "alia-longitudinal.json"), load(directory / "three-mode-benchmark.json"),
                                   source_commit=args.source_commit)
    else:
        retained = load(directory / "v06-requirements-engine.json")
        reconstructed = engine_acceptance(register, load(directory / "engine-tests.json"), load(directory / "headless-bindings.json"),
                                         load(directory / "alia-longitudinal.json"), load(directory / "three-mode-benchmark.json"),
                                         source_commit=args.source_commit)
        demand(all(retained.get(key) == value for key, value in reconstructed.items()),
               "The retained requirement receipt differs from its actual test and benchmark evidence")
        result = release_acceptance(retained, load(directory / "previous-upgrade-validation.json"),
            {n: load(directory / f"financial-execution-{n}.json") for n in (1000, 10000)},
            {n: load(directory / f"source-scale-{n}.json") for n in (100000, 1000000)},
            source_commit=args.source_commit, directory=directory)
    result["input_evidence"] = {path.name: sha256(path) for path in directory.glob("*.json") if path != args.output}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("status", "requirement_count", "publication_allowed")}))


if __name__ == "__main__":
    main()
