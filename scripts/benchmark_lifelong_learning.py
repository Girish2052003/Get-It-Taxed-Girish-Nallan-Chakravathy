"""Chronological learning-on/off trials with actual app code and saved reports.

The synthetic workload measures preference generalization and financial
non-regression. It cannot establish accuracy on an unseen customer's template,
human time savings, or lower live-model consumption. Unmeasured fields stay null.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from openpyxl import load_workbook
from getittaxed import __version__
from getittaxed.config import atomic_json
from getittaxed.demo import create_demo
from getittaxed.intelligence.resources import process_rss
from getittaxed.service import Application


def implementation_identity():
    value = hashlib.sha256()
    for path in sorted((ROOT / "engine/getittaxed").rglob("*.py")):
        value.update(str(path.relative_to(ROOT)).encode() + b"\0" + path.read_bytes() + b"\0")
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10)
    return {"engine_version": __version__, "git_head": commit.stdout.strip() if commit.returncode == 0 else None,
            "engine_sources_sha256": value.hexdigest(),
            "benchmark_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def wait_for(app, run_id, timeout=120):
    deadline = time.monotonic() + timeout
    while run_id in app.active and time.monotonic() < deadline:
        time.sleep(.025)
    if run_id in app.active:
        app.cancel(run_id)
        raise TimeoutError("The synthetic financial audit exceeded its benchmark deadline.")
    return app.record(run_id)


def financial_trial(app, paths, expected):
    plan = json.loads(Path(paths["plan_path"]).read_text(encoding="utf-8"))
    before_cpu, before_wall = time.process_time(), time.monotonic()
    record = wait_for(app, app.start({**paths, "demonstration": True}, authored_requirements=plan["requirement_manifest"])["run_id"])
    elapsed, cpu = time.monotonic() - before_wall, time.process_time() - before_cpu
    checks, covered, repairs = [], set(), 0
    for branch in record.get("completed_branches", []):
        name = branch["scope"]["branch"]
        covered.add(name)
        workbook = load_workbook(branch["report"], data_only=True, read_only=True)
        try:
            for address, key in (("B1", "count"), ("B2", "amount"), ("B3", "mean")):
                actual = workbook["Summary"][address].value
                checks.append({"branch": name, "cell": address, "expected": expected[name][key], "actual": str(actual),
                               "passed": actual is not None and Decimal(str(actual)) == Decimal(expected[name][key])})
        finally:
            workbook.close()
        attempts = branch.get("attempts", {})
        repairs += sum(max(0, int(v) - 1) for v in attempts.values()) if isinstance(attempts, dict) else 0
    budget_path = app._run_path(record["run_id"]) / "model-budget.json"
    budget = json.loads(budget_path.read_text(encoding="utf-8")) if budget_path.exists() else {}
    passed = record["status"] == "verified" and covered == set(expected) and bool(checks) and all(c["passed"] for c in checks)
    return {"status": record["status"], "correct": passed, "checked_output_cells": len(checks), "checks": checks,
            "missing_expected_branches": sorted(set(expected) - covered),
            "unresolved_cells": record.get("summary", {}).get("unresolved_cells"),
            "missing_evidence_issues": sum(issue.get("category") in {"missing_evidence", "dependency_blocked"} for issue in record.get("issues", [])),
            "elapsed_seconds": elapsed, "host_cpu_seconds": cpu, "host_resident_bytes_after": process_rss(os.getpid()),
            "repair_attempts": repairs, "llm_requests": budget.get("calls", 0), "llm_tokens": budget.get("tokens", 0),
            "llm_measurement": "No provider calls are made by this independently authored synthetic plan.",
            "run_id": record["run_id"]}


def run_benchmark(workspace, rounds=4, sessions_per_round=4):
    if type(rounds) is not int or not 2 <= rounds <= 30 or type(sessions_per_round) is not int or not 4 <= sessions_per_round <= 50:
        raise ValueError("Use 2–30 chronological rounds and 4–50 independent sessions per round.")
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    fixture = create_demo(workspace / "synthetic-inputs")
    expected = json.loads((workspace / "synthetic-inputs/expected-results.json").read_text(encoding="utf-8"))
    apps = {name: Application(workspace / name) for name in ("learning_off", "learning_on")}
    records, checks = [], []
    measured_resource_gate = {"cpu_percent": 2., "available_bytes": 8 * 1024**3, "on_ac": True,
                              "battery_percent": None, "battery_present": False}
    request = {"page": "audit", "actions": [{"id": "navigate_providers", "label": "Providers"},
                                              {"id": "navigate_history", "label": "History"}]}
    try:
        for name, app in apps.items():
            app.store.save({**app.store.get(), "max_workers": 2})
            app.intelligence.configure({"enabled": name == "learning_on", "behavior_enabled": name == "learning_on",
                "max_algorithms": 1, "selection_mode": "single", "latency_weight": 0., "exploration": 0.,
                "disabled_algorithms": [row["id"] for row in app.intelligence.algorithms()["algorithms"] if row["id"] != "content_recommendation"]})
        for round_number in range(rounds):
            # Each later session is evaluated BEFORE its navigation label enters
            # training. On/off arms see the same synthetic intentions and inputs.
            outcomes = {name: {"round": round_number + 1, "recommendation_trials": 0, "useful_recommendations": 0,
                               "ordinary_interaction_events": 0, "recommendation_seconds": 0., "model_versions": []}
                        for name in apps}
            for _ in range(sessions_per_round):
                event = {"version": 1, "event_id": uuid.uuid4().hex, "session_id": uuid.uuid4().hex,
                         "kind": "navigation", "page": "history", "previous_page": "audit"}
                for name, app in apps.items():
                    started = time.monotonic()
                    advice = app.dispatch("intelligence.behavior.recommendations", request)
                    outcomes[name]["recommendation_seconds"] += time.monotonic() - started
                    outcomes[name]["recommendation_trials"] += 1
                    outcomes[name]["useful_recommendations"] += int(advice["ranking"][0] == "navigate_history")
                    outcomes[name]["model_versions"].append(advice.get("model_versions", {}))
                    feedback = app.dispatch("intelligence.behavior.record", {"event": event})
                    outcomes[name]["ordinary_interaction_events"] += feedback.get("recorded", 0)
            for name, app in apps.items():
                paths = {**fixture, "output_dir": str(workspace / name / "reports")}
                financial = financial_trial(app, paths, expected)
                checks.append(financial["correct"])
                app.intelligence.notify_activity(idle_ms=60000)
                training_start = time.monotonic()
                training = app.intelligence.background.tick(resources=measured_resource_gate)
                outcomes[name].update(arm=name, financial=financial,
                    training_seconds=time.monotonic() - training_start,
                    training_state=training.get("state"), training_outcomes=training.get("result", {}).get("models", []),
                    recommendation_usefulness=outcomes[name]["useful_recommendations"] / outcomes[name]["recommendation_trials"],
                    human_interventions=None, human_elapsed_seconds=None,
                    human_measurement="Not measured; the input sessions are synthetic and no auditor participated.")
                records.append(outcomes[name])
        on = [r for r in records if r["arm"] == "learning_on"]
        off = [r for r in records if r["arm"] == "learning_off"]
        warm_on = sum(r["useful_recommendations"] for r in on[1:]) / sum(r["recommendation_trials"] for r in on[1:])
        warm_off = sum(r["useful_recommendations"] for r in off[1:]) / sum(r["recommendation_trials"] for r in off[1:])
        criteria = {"all_saved_financial_outputs_match_independent_fixture_expectations": all(checks),
                    "held_out_future_session_usefulness_improves": warm_on > warm_off,
                    "cold_start_did_not_claim_learning": not any(on[0]["model_versions"]),
                    "disabled_arm_kept_interaction_storage_off": all(r["ordinary_interaction_events"] == 0 for r in off)}
        return {"version": 1, "status": "passed" if all(criteria.values()) else "failed", "synthetic": True,
                "identity": implementation_identity(), "host": {"python": platform.python_version(), "platform": platform.platform()},
                "rounds": records, "acceptance": criteria,
                "summary": {"warm_recommendation_usefulness_on": warm_on, "warm_recommendation_usefulness_off": warm_off,
                            "financial_trials": len(checks), "financial_trials_correct": sum(checks),
                            "mean_audit_seconds_on": statistics.mean(r["financial"]["elapsed_seconds"] for r in on),
                            "mean_audit_seconds_off": statistics.mean(r["financial"]["elapsed_seconds"] for r in off)},
                "limits": ["One repeatable preference pattern and the independent synthetic financial fixture; no real client acceptance is established.",
                           "The resource admission signal is controlled to compare learning; native idle/resource behavior has separate tests.",
                           "Host CPU and resident bytes exclude unobserved child-process peaks; timing differences are measurements, not guaranteed speedups.",
                           "Zero provider calls in an authored-plan fixture do not demonstrate LLM cost savings.",
                           "No human effort or elapsed-time improvement is claimed; those fields stay null.",
                           "The measured adapter is content_recommendation. Other strategy and algorithm behavior has separate executable tests."]}
    finally:
        for app in apps.values():
            app.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--sessions-per-round", type=int, default=4)
    args = parser.parse_args()
    if args.workspace:
        if args.workspace.exists() and any(args.workspace.iterdir()):
            parser.error("Choose an empty benchmark workspace so the two learning arms start equally.")
        result = run_benchmark(args.workspace, args.rounds, args.sessions_per_round)
    else:
        with tempfile.TemporaryDirectory(prefix="GetItTaxed-lifelong-") as temporary:
            result = run_benchmark(temporary, args.rounds, args.sessions_per_round)
    atomic_json(args.output, result)
    print(json.dumps({"status": result["status"], "summary": result["summary"], "acceptance": result["acceptance"]}, indent=2))
    raise SystemExit(0 if result["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
