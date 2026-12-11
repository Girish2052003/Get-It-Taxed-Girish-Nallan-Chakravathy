"""Fail closed unless all 145 v0.6 requirements have source-bound acceptance.

Engine acceptance is explicitly provisional until the native installer,
publisher-trust migration, rollback and final release gates also pass.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from source_identity import ROOT, capture, sha256

EXPECTED_IDS = [f"ALIA-{n:02d}" for n in range(1, 26)] + [f"MODE-{n:03d}" for n in range(1, 121)]
REQUIREMENT_IDENTITY = "c076a820ce051d4329c902ac76cc1ba4f89ccfc26c46f38f27ff3efb8ba7abfc"
DOCUMENTS = {"docs/specs/v06-alia-architecture.md": "f3abd0261b22c6bdca6a4dbc6f71b947121f8c1befc7df79049139b3bdc8aec4",
             "docs/specs/v06-three-modes-architecture.md": "87899aacc238f3783c7abf0d9ff66b8918414de7eaaf7530350660e37420b9a1"}
PLATFORMS = {"win-x86", "win-x64", "win-arm64", "linux-x64", "linux-arm64"}
DESKTOP_CHECKS = ("actual_button_clicks", "real_private_engine", "mode_catalog_matches_controls",
    "fresh_recommendations_require_acceptance", "upgrade_opt_outs_preserved", "onboarding_click_round_trip",
    "unsaved_choices_preserved", "bootstrap_provenance_rendered", "inline_advice_without_learning_page",
    "branch_scope_and_stale_view_isolation", "reviewed_source_authorize_revoke_round_trip", "agentic_provider_requirement",
    "retained_mode_on_resume_and_model_routing", "mode_in_history_and_status", "configuration_based_mode_advice_without_switching",
    "real_ml_progress_rendered", "quick_pause_round_trip", "suggestions_never_switch_modes")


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


def verify_benchmark(receipt, source_commit, *, identity_key="identity"):
    demand(receipt.get("status") == "passed" and receipt.get("synthetic") is True,
           "A passing, explicitly synthetic benchmark is required")
    checks = receipt.get("acceptance", {})
    demand(checks and all(value is True for value in checks.values()), "A benchmark acceptance criterion failed or is absent")
    identity = receipt.get(identity_key, {})
    demand(identity.get("git_head") == source_commit and identity.get("files_sha256"), "Benchmark lacks this source identity")
    for path, digest in identity["files_sha256"].items():
        demand(sha256(ROOT / path) == digest, "Benchmark observed different source bytes: " + path)


def engine_acceptance(register, suite, desktop, longitudinal, three_modes, *, source_commit, current=None):
    rows = verify_register(register)
    current = current or capture()
    tests = verify_suite(suite, source_commit, current)
    verify_benchmark(longitudinal, source_commit)
    verify_benchmark(three_modes, source_commit)
    demand(desktop.get("passed") is True and desktop.get("real_engine") is True and desktop.get("headless_controls") is True
           and desktop.get("hello", {}).get("version") == "0.6.0", "The actual current desktop/engine bindings did not pass")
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
    return {"schema_version": 1, "version": "0.6.0", "status": "engine_validated_release_pending", "passed": True,
            "publication_allowed": False, "source": current | {"git_head": source_commit}, "requirement_count": len(output),
            "requirements": output, "tests_run": suite["tests_run"], "skipped_tests": suite["skipped"],
            "limits": register.get("evidence_limits", []),
            "required_release_gates": ["five_native_targets", "actual_installer_publisher_handoff", "signed_update_rollback",
                                       "1000_and_10000_financial_workbooks", "100000_and_1000000_source_files"]}


def release_acceptance(engine, upgrades, financial, sources, *, source_commit):
    demand(engine.get("status") == "engine_validated_release_pending" and engine.get("passed") is True
           and engine.get("requirement_count") == 145 and [item["id"] for item in engine["requirements"]] == EXPECTED_IDS,
           "Release lacks complete prior engine acceptance")
    current = capture()
    demand(engine["source"]["git_head"] == source_commit and engine["source"]["files_sha256"] == current["files_sha256"],
           "Release and accepted engine source differ")
    demand(upgrades.get("schema") == 2 and upgrades.get("passed") is True and upgrades.get("to_version") == "0.6.0"
           and upgrades.get("legacy_trust_chain_preserved") is True, "Actual preserved historical trust and migration evidence is required")
    migrations = upgrades.get("publisher_migrations", [])
    demand(len(migrations) == 5 and {row.get("platform") for row in migrations} == PLATFORMS,
           "All five actual installer/update/rollback targets are mandatory")
    from verify_publisher_migration import validate_migration_result
    from release_trust import upgrade_matrix
    for row in migrations:
        validate_migration_result(row, row["platform"], "0.6.0", allow_wow64=row["platform"] == "win-x86")
    expected = upgrade_matrix("0.6.0")["include"]
    demand(upgrades.get("expected_client_count") == len(expected)
           and {row.get("case") for row in upgrades.get("upgrades", [])} == {row["case"] for row in expected},
           "Historical upgrade evidence population is incomplete")
    demand(set(financial) == {1000, 10000} and set(sources) == {100000, 1000000}, "Mandatory scale workloads are missing")
    for count, receipt in financial.items():
        demand(receipt.get("passed") is True and receipt.get("code_identity", {}).get("git_head") == source_commit
               and receipt.get("workload", {}).get("physical_xlsx_files") == count
               and receipt.get("verified_tasks") == 3 and receipt.get("published_reports") == 1,
               "Financial scale receipt is absent, stale or not a complete saved report")
    for count, receipt in sources.items():
        demand(receipt.get("passed") is True and receipt.get("code_identity", {}).get("git_head") == source_commit
               and receipt.get("physical_files") == count and receipt.get("extraction_errors") == 0
               and receipt.get("raw_detail_records") == receipt.get("indexed_detail_records")
               and receipt.get("raw_decimal_sum") == receipt.get("indexed_decimal_sum"),
               "Source population scale receipt is absent, stale or unreconciled")
    return {**engine, "status": "release_validated", "publication_allowed": True,
            "requirements": [{**row, "status": "validated", "release_gates_pending": []} for row in engine["requirements"]],
            "native_platforms": sorted(PLATFORMS), "historical_upgrade_cases": len(expected),
            "financial_workloads": sorted(financial), "source_workloads": sorted(sources),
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
            {n: load(directory / f"source-scale-{n}.json") for n in (100000, 1000000)}, source_commit=args.source_commit)
    result["input_evidence"] = {path.name: sha256(path) for path in directory.glob("*.json") if path != args.output}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("status", "requirement_count", "publication_allowed")}))


if __name__ == "__main__":
    main()
