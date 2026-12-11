"""Source-bound day-one and longitudinal ALIA acceptance on synthetic work.

Extends benchmark_lifelong_learning.py with workflow prediction, changed
preferences and a held-out task portfolio. Ordinary behavior RPCs enqueue the
real AICL jobs, which use the isolated local worker and measured promotion.
Financial/all-three-mode acceptance is a separate, explicitly named companion
test; this benchmark neither repeats it nor silently counts it as passed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
import statistics
import string
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from getittaxed import __version__
from getittaxed.config import atomic_json
from getittaxed.demo import create_demo
from getittaxed.intelligence.service import IntelligenceService
from getittaxed.intelligence.store import digest
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template


COMPANY, BRANCH = "Synthetic longitudinal acceptance", "North"
RETRIEVERS = ("tfidf", "minhash")
CONTROLLED_IDLE_RESOURCES = {"cpu_percent": 2., "available_bytes": 8 * 1024**3,
                            "on_ac": True, "battery_percent": None, "battery_present": False}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def implementation_identity():
    paths = sorted((ROOT / "engine/getittaxed").rglob("*.py"))
    paths += [ROOT / "engine/requirements.txt", Path(__file__).resolve(),
              ROOT / "scripts/benchmark_lifelong_learning.py",
              ROOT / "engine/tests/test_three_mode_application.py"]
    files = {str(path.relative_to(ROOT)): sha256(path) for path in paths}
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10)
    return {"engine_version": __version__, "git_head": commit.stdout.strip() if commit.returncode == 0 else None,
            "files_sha256": files, "bundle_sha256": digest(files),
            "scope": "Engine Python, declared dependencies, benchmark implementations and companion mode test; includes dirty work."}


def configure(service, enabled, algorithms, *, width=1):
    service.configure({"enabled": enabled, "behavior_enabled": enabled,
        "behavior_personalization": True, "auto_learn": True, "auto_promote": True,
        "background_learning": True, "selection_mode": "ensemble" if width > 1 else "single",
        "max_algorithms": width, "max_runtime_ms": 5000, "training_timeout_ms": 10000,
        "max_training_samples": 512, "min_training_samples": 12, "replay_groups": 16,
        "latency_weight": 0., "exploration": 0.,
        "algorithm_parameters": {"minhash": {"permutations": 64}},
        "disabled_algorithms": [row["id"] for row in service.algorithms()["algorithms"] if row["id"] not in algorithms]})


def scope_key(service):
    return service.store.scope(COMPANY, branch=BRANCH)["key"]


def close(service):
    service.background.close()
    service.executor.close()


def model_receipts(service, external_groups=()):
    """Keep the retained group split, including lineage outside the replay window."""
    scope = scope_key(service)
    output = []
    for model in service.store.models(scope):
        examples = service.store.samples_by_ids(scope, model["training_ids"] + model["holdout_ids"])
        by_id = {row["id"]: row for row in examples}
        training = sorted({by_id[identity]["group"] for identity in model["training_ids"]})
        holdout = sorted({by_id[identity]["group"] for identity in model["holdout_ids"]})
        output.append({key: model[key] for key in ("id", "algorithm_id", "capability", "status", "state_sha256",
            "training_count", "holdout_count", "data_digest", "metrics")} | {
                "training_groups": training, "promotion_holdout_groups": holdout,
                "training_holdout_disjoint": not set(training) & set(holdout),
                "external_test_groups_disjoint": not (set(training) | set(holdout)) & set(external_groups)})
    return output


def train_queued(service):
    """Drive only the real idle scheduler; this is a controlled admission signal."""
    service.notify_activity(idle_ms=60000)
    jobs = []
    for _ in range(8):
        outcome = service.background.tick(resources=CONTROLLED_IDLE_RESOURCES)
        jobs.append({"job_id": outcome.get("id"), "state": outcome.get("state"),
                     "reason": outcome.get("reason"), "result": outcome.get("result")})
        if outcome.get("state") in {"idle", "deferred", "failed"}:
            break
    return jobs


def day_one(workspace):
    service = IntelligenceService(workspace / "day-one")
    try:
        params = {"company": COMPANY, "branch": BRANCH}
        initial = service.dispatch("intelligence.alia.bootstrap", params)
        scope = scope_key(service)
        with service.store.db() as db:
            counts = {table: db.execute("SELECT count(*) FROM " + table + " WHERE scope=?", (scope,)).fetchone()[0]
                      for table in ("feedback", "models")}
        paths = create_demo(workspace / "synthetic-inputs")
        inventory = index_sources(paths["source_path"], workspace / "inventory")
        template = inspect_template(paths["template_path"])
        captured = service.cognitive.capture(company=COMPANY, branch=BRANCH, inventory=inventory, template=template)
        discovered = service.dispatch("intelligence.alia.bootstrap", params)
        candidates = discovered["discovery"]
        return {"status": initial["status"], "prior_feedback": counts["feedback"], "prior_models": counts["models"],
                "general_priors": initial["general_priors"], "optional_semantic_assets": initial["optional_semantic_assets"],
                "source_sha256": inventory["sha256"], "template_sha256": template["sha256"],
                "capture_status": captured["status"], "graph": captured["graph"],
                "source_candidates": len(candidates["source_candidates"]),
                "template_candidates": len(candidates["template_candidates"]),
                "source_commitments_match": all(row["source_sha256"] == inventory["sha256"] for row in candidates["source_candidates"]),
                "template_commitments_match": all(row["template_sha256"] == template["sha256"] for row in candidates["template_candidates"]),
                "structure_evidence_status": discovered.get("structure", {}).get("evidence_status"),
                "semantic_mapping_verified": candidates["semantic_mapping_verified"],
                "financial_authority": candidates["financial_authority"], "provider_calls": initial["provider_calls"]}
    finally:
        close(service)


def navigation_sessions(rng, count, phase, *, changed=False):
    """Author intentions before asking for predictions; categories only."""
    events = []
    for index in range(count):
        page = "providers" if index % 4 == 3 else "audit"
        target = ("history" if page == "providers" else "audit_memory") if changed else ("audit_memory" if page == "providers" else "history")
        event = {"version": 1, "event_id": f"{rng.getrandbits(128):032x}", "session_id": f"{rng.getrandbits(128):032x}",
                 "kind": "navigation", "page": target, "previous_page": page}
        events.append({"phase": phase, "event": event, "gold_action": "navigate_" + target,
                       "group": "behavior-session:" + event["session_id"]})
    return events


def evaluate_sessions(service, trials, arm):
    records = []
    for index, trial in enumerate(trials):
        # Both candidate orders occur equally within each context. First-item
        # fallback is therefore a measured 50% baseline, not a crafted zero.
        offered = ["navigate_history", "navigate_audit_memory"]
        if (index // 4) % 2:
            offered.reverse()
        params = {"company": COMPANY, "branch": BRANCH, "page": trial["event"]["previous_page"],
                  "actions": [{"id": action, "label": action} for action in offered]}
        preference = service.dispatch("intelligence.behavior.recommendations", params)
        workflow = service.dispatch("intelligence.alia.recommendations", params)
        records.append({"group": trial["group"], "input_sha256": digest(params), "page": params["page"],
            "offered": offered, "gold_action": trial["gold_action"],
            "preference": {"ranking": preference.get("ranking", []), "status": preference["status"],
                           "model_versions": preference.get("model_versions", {}), "decision_id": preference.get("decision_id")},
            "workflow": {key: workflow.get(key) for key in ("ranking", "status", "basis", "learned", "model_id", "decision_id", "probabilities")}})
    return {"arm": arm, "phase": trials[0]["phase"], "trials": len(records), "records": records,
            "preference_top1": statistics.mean((row["preference"]["ranking"] or [None])[0] == row["gold_action"] for row in records),
            "workflow_top1": statistics.mean((row["workflow"]["ranking"] or [None])[0] == row["gold_action"] for row in records),
            "labels_admitted": 0, "labels_used_for_model_or_parameter_selection": False}


def behavior_trial(workspace, rng, sessions):
    arms = {name: IntelligenceService(workspace / name) for name in ("learning_on", "learning_off")}
    training = {"initial": navigation_sessions(rng, sessions, "initial_training"),
                "changed": navigation_sessions(rng, sessions, "changed_training", changed=True)}
    probes = {phase: navigation_sessions(rng, 8, phase, changed=phase.startswith("changed"))
              for phase in ("cold", "warm", "changed_before_learning", "changed_after_learning")}
    external_groups = [row["group"] for rows in probes.values() for row in rows]
    results, jobs, admission = [], {}, {}
    try:
        for name, service in arms.items():
            configure(service, name == "learning_on", {"content_recommendation", "markov_workflow"})
        for phase in ("cold", "warm", "changed_before_learning", "changed_after_learning"):
            if phase in {"warm", "changed_after_learning"}:
                fitting = "initial" if phase == "warm" else "changed"
                for name, service in arms.items():
                    result = service.dispatch("intelligence.behavior.record_batch", {
                        "company": COMPANY, "branch": BRANCH, "events": [row["event"] for row in training[fitting]]})
                    admission[name + ":" + fitting] = {key: result.get(key) for key in ("status", "recorded", "feedback_count", "training")}
                    jobs[name + ":" + fitting] = train_queued(service)
            for name, service in arms.items():
                results.append(evaluate_sessions(service, probes[phase], name))
        retained = {name: model_receipts(service, external_groups) for name, service in arms.items()}
        disabled = arms["learning_off"]
        with disabled.store.db() as db:
            off_storage = {table: db.execute("SELECT count(*) FROM " + table).fetchone()[0]
                           for table in ("feedback", "behavior_receipts", "models")}
        return {"checkpoints": results, "ordinary_event_admission": admission, "idle_jobs": jobs,
                "models": retained, "disabled_storage_counts": off_storage,
                "training_sessions_per_phase": sessions, "external_test_groups": external_groups,
                "workload_sha256": digest({"training": training, "probes": probes}),
                "changes": "The dominant audit-page preference changes from History to Audit Memory; the less frequent Providers-page transition reverses too.",
                "replay_policy": {"groups": 16, "sample_budget": 512},
                "learning_page_opened": any(row["event"][key] == "learning" for rows in [*training.values(), *probes.values()]
                    for row in rows for key in ("page", "previous_page")), "controls_changed_by_advice": False}
    finally:
        for service in arms.values():
            close(service)


def retrieval_tasks(rng, count, split):
    """Gold means full two-keyword coverage, independently of any ranker.

    Repeated irrelevant text and diverse irrelevant text stress different
    lexical assumptions. No labels are chosen from algorithm outputs.
    """
    tasks = []
    for index in range(count):
        vocabulary = list(dict.fromkeys("".join(rng.choices(string.ascii_lowercase, k=8)) for _ in range(24)))
        left, right = vocabulary[:2]
        repeated = index % 2 == 0
        words = [left, right] + [vocabulary[2]] * 64 if repeated else [left, right] * 64 + vocabulary[2:18]
        items = [{"id": "complete", "text": " ".join(words)}, {"id": "left_only", "text": left}, {"id": "right_only", "text": right}]
        rng.shuffle(items)
        query = left + " " + right
        gold = [row["id"] for row in items if set(query.split()) <= set(row["text"].split())]
        if gold != ["complete"]:
            raise AssertionError("The independent keyword-coverage fixture has no unique reference candidate.")
        tasks.append({"id": "synthetic-retrieval-" + split + "-" + str(index),
                      "family": "repeated_noise" if repeated else "diverse_noise",
                      "payload": {"query": query, "items": items}, "gold": gold,
                      "excluded": [row["id"] for row in items if row["id"] not in gold]})
    return tasks


def measured_retrieval(service, task, *, admit):
    decision = service.request("retrieval_ranking", task["payload"], company=COMPANY, branch=BRANCH,
        run_id=task["id"], evidence_ids=["synthetic-relevance:" + digest(task)])
    if set(decision["algorithms"]) != set(RETRIEVERS):
        raise RuntimeError("Both declared lexical methods must execute; fallback is not strategy evidence: " + str(decision.get("errors")))
    retained = service.store.event(scope_key(service), decision["decision_id"])
    utilities = {}
    for identity, value in retained["algorithm_rankings"].items():
        ranking = value["ranking"]
        utilities[identity] = statistics.mean(ranking.index(gold) < ranking.index(other)
            for gold in task["gold"] for other in task["excluded"])
    if admit:
        receipt = service.orchestrator.attribute_outcome(decision["decision_id"], company=COMPANY, run_id=task["id"],
            task_id="authored-keyword-coverage", used_candidate_ids=task["gold"], excluded_candidate_ids=task["excluded"],
            evidence_ids=["synthetic-relevance:" + digest(task)], config={**service.config(), "_scope_branch": BRANCH})
        if receipt["algorithm_rewards"] != utilities:
            raise AssertionError("The attributed utilities differ from the independently measured rankings.")
    return {"group": task["id"], "family": task["family"], "input_sha256": digest(task["payload"]),
            "gold_reference_sha256": digest({"gold": task["gold"], "excluded": task["excluded"]}),
            "decision_id": decision["decision_id"], "context": retained["feature_summary"],
            "algorithm_utilities": utilities, "algorithm_rankings": retained["algorithm_rankings"],
            "admitted_for_training": admit, "financial_authority": False}


def evaluate_portfolio(service, measurements, phase):
    rows = []
    for index, measured in enumerate(measurements):
        offered = list(RETRIEVERS if (index // 2) % 2 == 0 else reversed(RETRIEVERS))
        decision = service.request("strategy_selection", {"items": [
            {"id": identity, "features": {"algorithm_id": identity, **measured["context"]}} for identity in offered]},
            company=COMPANY, branch=BRANCH, run_id=measured["group"] + ":" + phase)
        selected = (decision.get("ranking") or offered)[0]
        utility = measured["algorithm_utilities"][selected]
        rows.append({"group": measured["group"], "selected_algorithm": selected, "measured_utility": utility,
                     "available_maximum_utility": max(measured["algorithm_utilities"].values()),
                     "status": decision["status"], "decision_id": decision.get("decision_id"),
                     "model_versions": decision.get("model_versions", {}), "scores": decision.get("scores", []),
                     "fallback_policy": "balanced_candidate_order" if not decision.get("model_versions") else None})
    return {"phase": phase, "trials": len(rows), "rows": rows,
            "mean_utility": statistics.mean(row["measured_utility"] for row in rows),
            "mean_regret": statistics.mean(row["available_maximum_utility"] - row["measured_utility"] for row in rows),
            "optimal_choice_fraction": statistics.mean(row["measured_utility"] == row["available_maximum_utility"] for row in rows),
            "labels_admitted": 0}


def strategy_trial(workspace, rng):
    service = IntelligenceService(workspace / "strategy-portfolio")
    tasks = {"training": retrieval_tasks(rng, 16, "training"), "external": retrieval_tasks(rng, 8, "external")}
    try:
        configure(service, True, {*RETRIEVERS, "task_similarity_portfolio"}, width=2)
        external = [measured_retrieval(service, task, admit=False) for task in tasks["external"]]
        cold = evaluate_portfolio(service, external, "before_learning")
        training = [measured_retrieval(service, task, admit=True) for task in tasks["training"]]
        synced = service.cognitive.observe_strategies({"company": COMPANY, "branch": BRANCH})
        jobs = train_queued(service)
        warm = evaluate_portfolio(service, external, "after_learning")
        training_mean = {identity: statistics.mean(row["algorithm_utilities"][identity] for row in training) for identity in RETRIEVERS}
        static = max(RETRIEVERS, key=lambda identity: training_mean[identity])
        external_static = statistics.mean(row["algorithm_utilities"][static] for row in external)
        return {"training_tasks": training, "external_tasks": external, "before": cold, "after": warm,
                "attributed_feedback": synced, "idle_jobs": jobs,
                "models": model_receipts(service, [task["id"] for task in tasks["external"]]),
                "training_selected_static_algorithm": static, "training_mean_utility": training_mean,
                "external_static_mean_utility": external_static,
                "measured_gain_over_training_selected_static": warm["mean_utility"] - external_static,
                "workload_sha256": digest(tasks),
                "utility_definition": "Fraction of independently authored complete-keyword candidates ranked above incomplete candidates.",
                "external_labels_used_for_model_or_parameter_selection": False,
                "causal_cost_or_speedup_claim": False, "financial_correctness_claim": False}
    finally:
        close(service)


def run_benchmark(workspace, *, seed=606, sessions=16):
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("Seed must be an unsigned 32-bit integer.")
    if type(sessions) is not int or not 16 <= sessions <= 64 or sessions % 4:
        raise ValueError("Use 16–64 training sessions per phase, in multiples of four.")
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    if any(workspace.iterdir()):
        raise ValueError("Choose an empty benchmark workspace so every arm starts without history.")
    identity = implementation_identity()
    started = time.monotonic()
    rng = random.Random(seed)
    bootstrap = day_one(workspace)
    behavior = behavior_trial(workspace, rng, sessions)
    portfolio = strategy_trial(workspace, rng)
    final_identity = implementation_identity()
    checkpoint = {(row["arm"], row["phase"]): row for row in behavior["checkpoints"]}
    on_warm, off_warm = checkpoint["learning_on", "warm"], checkpoint["learning_off", "warm"]
    changed_before, changed_after = checkpoint["learning_on", "changed_before_learning"], checkpoint["learning_on", "changed_after_learning"]
    all_models = [*behavior["models"]["learning_on"], *portfolio["models"]]
    criteria = {
        "source_bundle_unchanged_during_measurement": identity["bundle_sha256"] == final_identity["bundle_sha256"],
        "day_one_prior_evaluated_without_company_history": bootstrap["status"] == "ready" and bootstrap["prior_feedback"] == bootstrap["prior_models"] == 0
            and all(row["accepted"] and not row["real_world_semantic_pretraining"] for row in bootstrap["general_priors"]),
        "day_one_discovery_bound_to_current_inputs": bootstrap["capture_status"] == "captured" and bootstrap["source_candidates"] > 0
            and bootstrap["template_candidates"] > 0 and bootstrap["source_commitments_match"] and bootstrap["template_commitments_match"]
            and not bootstrap["semantic_mapping_verified"] and not bootstrap["financial_authority"],
        "cold_sessions_have_no_learned_models": all(not row["preference"]["model_versions"] and not row["workflow"]["learned"]
            for row in checkpoint["learning_on", "cold"]["records"]),
        "ordinary_activity_trained_preference_and_workflow": {"content_recommendation", "markov_workflow"} <=
            {model["algorithm_id"] for model in behavior["models"]["learning_on"] if model["metrics"].get("accepted")}
            and not behavior["learning_page_opened"],
        "held_out_preference_benefit_measured": on_warm["preference_top1"] > off_warm["preference_top1"],
        "held_out_workflow_benefit_measured": on_warm["workflow_top1"] > off_warm["workflow_top1"],
        "changed_preferences_adapt": changed_after["preference_top1"] > changed_before["preference_top1"],
        "changed_workflow_adapts": changed_after["workflow_top1"] > changed_before["workflow_top1"],
        "disabled_arm_kept_behavior_and_training_storage_off": not any(behavior["disabled_storage_counts"].values()),
        "fitting_promotion_and_external_groups_separate": bool(all_models) and all(model["training_holdout_disjoint"]
            and model["external_test_groups_disjoint"] for model in all_models),
        "portfolio_uses_real_attributed_execution_receipts": portfolio["attributed_feedback"]["feedback_count"] == 2 * len(portfolio["training_tasks"]),
        "portfolio_evaluated_on_external_tasks": all(row["model_versions"] for row in portfolio["after"]["rows"])
            and all(not row["admitted_for_training"] for row in portfolio["external_tasks"]),
        "portfolio_no_worse_than_training_selected_static_method": portfolio["after"]["mean_utility"] >= portfolio["external_static_mean_utility"],
    }
    return {"version": 1, "status": "passed" if all(criteria.values()) else "failed", "synthetic": True,
        "scope": "Day-one structure, authorized navigation preferences, workflow transitions and lexical task portfolio only.",
        "identity": identity, "identity_after": final_identity, "seed": seed,
        "host": {"python": platform.python_version(), "platform": platform.platform()},
        "elapsed_seconds": time.monotonic() - started, "acceptance": criteria,
        "summary": {"warm_preference_on": on_warm["preference_top1"], "warm_preference_off": off_warm["preference_top1"],
            "warm_workflow_on": on_warm["workflow_top1"], "warm_workflow_off": off_warm["workflow_top1"],
            "changed_preference_before": changed_before["preference_top1"], "changed_preference_after": changed_after["preference_top1"],
            "changed_workflow_before": changed_before["workflow_top1"], "changed_workflow_after": changed_after["workflow_top1"],
            "portfolio_external_mean_utility": portfolio["after"]["mean_utility"],
            "portfolio_external_static_mean_utility": portfolio["external_static_mean_utility"],
            "portfolio_external_mean_regret": portfolio["after"]["mean_regret"]},
        "day_one": bootstrap, "behavior": behavior, "strategy_portfolio": portfolio,
        "companion_financial_and_mode_acceptance": {"executed_in_this_run": False,
            "test": "engine/tests/test_three_mode_application.py", "sha256": sha256(ROOT / "engine/tests/test_three_mode_application.py"),
            "reason": "Separate Application tests exercise saved reports, planless three-mode parity, deterministic provider isolation and hybrid escalation."},
        "resource_admission": {"kind": "controlled_test_observations", "values": CONTROLLED_IDLE_RESOURCES,
            "native_idle_restart_or_power_acceptance": False},
        "limits": ["Generated app intentions and lexical relevance fixtures are not real client or human acceptance.",
            "The small retrieval workload deliberately contrasts token repetition and vocabulary diversity; its gains are not a population estimate.",
            "The structural prior is trained and evaluated on project-authored synthetic layouts; it is not semantic pretraining.",
            "Only the named adapters and this fixed workload are measured. No universal semantic or financial accuracy is established.",
            "The changed-preference result uses the declared 16-group replay policy; it does not establish a universal adaptation time.",
            "External tests do not enter fitting, promotion or parameter selection. Promotion has its own later-group holdout.",
            "The worker, store, feedback admission and idle jobs are real; idle resource admission is controlled, not physical telemetry.",
            "No human effort, provider-cost saving or causal speedup is measured. All-three-mode financial acceptance is reported separately."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--seed", type=int, default=606)
    parser.add_argument("--sessions-per-phase", type=int, default=16)
    args = parser.parse_args()
    if args.workspace:
        result = run_benchmark(args.workspace, seed=args.seed, sessions=args.sessions_per_phase)
    else:
        with tempfile.TemporaryDirectory(prefix="GetItTaxed-alia-longitudinal-") as temporary:
            result = run_benchmark(temporary, seed=args.seed, sessions=args.sessions_per_phase)
    atomic_json(args.output, result)
    print(json.dumps({"status": result["status"], "summary": result["summary"], "acceptance": result["acceptance"]}, indent=2))
    raise SystemExit(0 if result["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
