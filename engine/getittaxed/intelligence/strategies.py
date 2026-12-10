"""Contextual, measured selection of bounded algorithm combinations.

Rewards describe independently observed use or explicit user usefulness. They
are not causal claims that an algorithm saved money, requests or audit time.
"""
from __future__ import annotations

import copy
import json
import math
import time

from .store import canonical, digest


def _variant_parameters(descriptor, configured):
    base = {key: value for key, value in configured.items() if key != "parameter_candidates"}
    variants = [base]
    if descriptor.get("supervised"):
        return [{}]  # Evaluated model identity binds its original parameters.
    declared = descriptor.get("parameter_space", {})
    for key, values in declared.items():
        if key in base:
            continue  # An explicit saved setting takes precedence.
        for value in values:
            variants.append({**base, key: value})
    for candidate in configured.get("parameter_candidates", []):
        if not isinstance(candidate, dict) or set(candidate) - set(declared):
            raise ValueError("Parameter candidates must use tunable names declared by the installed adapter.")
        if any(value not in declared[key] for key, value in candidate.items()):
            raise ValueError("A parameter candidate is outside the installed adapter's declared range.")
        variants.append({**base, **candidate})
    unique = {digest(item): item for item in variants}
    return list(unique.values())


class StrategyLearning:
    def __init__(self, store):
        self.store = store
        with store.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS strategy_observations(
                id TEXT PRIMARY KEY,scope TEXT NOT NULL,capability TEXT NOT NULL,
                strategy_id TEXT NOT NULL,created REAL NOT NULL,payload TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS strategy_scope ON strategy_observations(scope,capability,created)")
            db.execute("""CREATE TABLE IF NOT EXISTS strategy_receipts(
                id TEXT PRIMARY KEY,scope TEXT NOT NULL,capability TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL,source TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS strategy_evidence(
                receipt_id TEXT NOT NULL,scope TEXT NOT NULL,evidence_id TEXT NOT NULL,
                capability TEXT NOT NULL,algorithm_id TEXT NOT NULL,
                PRIMARY KEY(receipt_id,scope,evidence_id,algorithm_id))""")
            db.execute("CREATE INDEX IF NOT EXISTS strategy_evidence_scope ON strategy_evidence(scope,evidence_id)")
            # Bounded observation history may be compacted; a replay must never
            # acquire a second reward after its detailed history was removed.
            for identity, scope, capability, payload in db.execute(
                    "SELECT o.id,o.scope,o.capability,o.payload FROM strategy_observations o "
                    "LEFT JOIN strategy_receipts r ON r.id=o.id WHERE r.id IS NULL"):
                value = json.loads(payload)
                db.execute("INSERT OR IGNORE INTO strategy_receipts VALUES(?,?,?,?,?)",
                           (identity, scope, capability, digest(value), value["source"]))
            for identity, scope, capability, payload in db.execute(
                    "SELECT o.id,o.scope,o.capability,o.payload FROM strategy_observations o "
                    "WHERE NOT EXISTS(SELECT 1 FROM strategy_evidence e WHERE e.receipt_id=o.id)"):
                value = json.loads(payload)
                recorded = db.execute("SELECT payload FROM events WHERE scope=? AND id=?", (scope, value["decision_id"])).fetchone()
                algorithms = json.loads(recorded[0]).get("algorithm_ids", []) if recorded else list(value.get("algorithm_rewards", {}))
                db.executemany("INSERT OR IGNORE INTO strategy_evidence VALUES(?,?,?,?,?)",
                    [(identity, scope, evidence, capability, algorithm) for evidence in value.get("evidence_ids", [])
                     for algorithm in algorithms or [""]])

    def select(self, scope, capability, candidates, config, context, *, sequence_allowed):
        """Generate bounded alternatives from currently eligible adapters only."""
        maximum = config.get("strategy_max_candidates", 24)
        width = min(config["max_algorithms"], len(candidates))
        plans = []
        eligible = candidates[:maximum]
        descriptors = {identity: descriptor for _, identity, descriptor in eligible}
        variants = {identity: _variant_parameters(descriptor, config.get("algorithm_parameters", {}).get(identity, {}))
                    for _, identity, descriptor in eligible}
        def append(mode, identities, parameters=None):
            steps = [{"algorithm_id": identity, "parameters": copy.deepcopy((parameters or {}).get(identity, variants[identity][0])),
                      "implementation_version": descriptors[identity].get("implementation_version", 1),
                      "model_version": descriptors[identity].get("active_model_id")}
                     for identity in identities]
            plan = {"version": 1, "mode": mode, "steps": steps}
            plan["id"] = digest(plan)
            if not any(item["id"] == plan["id"] for item in plans):
                plans.append(plan)
        if eligible:
            append("ensemble" if width > 1 else "single", [item[1] for item in eligible[:min(2, width)]])
        for _, identity, _ in eligible:
            append("single", [identity])
        if width > 1:
            for index in range(len(eligible)):
                ids = [row[1] for row in (eligible[index:] + eligible[:index])[:width]]
                append("ensemble", ids)
                if sequence_allowed:
                    append("sequence", ids)
                    append("sequence", list(reversed(ids)))
                if len(plans) >= maximum:
                    break
        # Rotate parameter proposals after each bounded candidate round. This
        # prevents the first registered adapter monopolizing every tuning slot.
        with self.store.db() as db:
            history = [json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM strategy_observations WHERE scope=? AND capability=? ORDER BY created DESC LIMIT ?",
                (scope, capability, config.get("max_events", 2000)))]
        if eligible and config.get("strategy_learning", True):
            offset = len(history) % len(eligible)
            ordered = eligible[offset:] + eligible[:offset]
            tuning = []
            for _, identity, _ in ordered:
                for params in variants[identity][1:]:
                    plan = {"version": 1, "mode": "single", "steps": [{"algorithm_id": identity, "parameters": params,
                        "implementation_version": descriptors[identity].get("implementation_version", 1),
                        "model_version": descriptors[identity].get("active_model_id")}]}
                    tuning.append({**plan, "id": digest(plan)})
            # Reserve slots for both strategy composition and parameter search.
            if tuning:
                plans = plans[:max(1, maximum // 2)] + tuning[:max(1, maximum - max(1, maximum // 2))]
        plans = plans[:maximum]
        if not plans:
            return None
        if not history or not config.get("strategy_learning", True):
            return {**plans[0], "selection": "initial_available_strategy", "measured_observations": 0}
        total = len(history)
        def utility(plan):
            rows = [row for row in history if row["strategy_id"] == plan["id"]]
            weighted = denominator = 0.
            for row in rows:
                old = row.get("context", {})
                distance = sum((float(old.get(key, 0)) - value) ** 2 for key, value in context.items())
                weight = 1 / (1 + distance)
                weighted += weight * row["reward"]
                denominator += weight
            mean = weighted / denominator if denominator else .5
            exploration = config["exploration"] * math.sqrt(math.log(total + 1) / (len(rows) + 1))
            duration = sum(row.get("duration_ms", 0) for row in rows) / max(1, len(rows))
            return mean + exploration - config["latency_weight"] * duration / config["max_runtime_ms"]
        chosen = max(enumerate(plans), key=lambda item: (utility(item[1]), -item[0]))[1]
        return {**chosen, "selection": "contextual_measured_strategy", "measured_observations": total,
                "candidate_count": len(plans)}

    def observe(self, scope, capability, decision, reward, *, algorithm_rewards, receipt, source, evidence_ids):
        """Atomic idempotent contribution receipt and per-algorithm statistics."""
        if decision.get("kind") != "decision" or decision.get("capability") != capability:
            raise ValueError("A strategy observation must match its recorded decision capability.")
        allowed = {"verified_candidate_use", "verified_pairwise_order", "explicit_user_usefulness"}
        if capability == "personalization":
            allowed.add("observed_action_choice")
        if source not in allowed:
            raise ValueError("A strategy outcome needs observed attribution or explicit usefulness.")
        if type(reward) not in {float, int} or not math.isfinite(reward) or not 0 <= reward <= 1:
            raise ValueError("A strategy reward must be finite and between zero and one.")
        plan = decision.get("strategy", {})
        if not plan.get("id"):
            return {"status": "unavailable", "reason": "legacy_decision_has_no_strategy_receipt"}
        if set(algorithm_rewards) - set(decision.get("algorithm_ids", [])):
            raise ValueError("Cannot reward an algorithm that did not produce the decision.")
        payload = {"strategy_id": plan["id"], "decision_id": decision["id"], "reward": reward,
                   "algorithm_rewards": algorithm_rewards, "context": decision.get("feature_summary", {}),
                   "duration_ms": decision.get("duration_ms", 0), "source": source,
                   "evidence_ids": list(evidence_ids), "causal_improvement_claim": False,
                   "financial_correctness_claim": False, "unmeasured_savings": ["llm_requests", "cost", "total_audit_duration"]}
        identity = digest([scope, decision["id"], receipt])
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT payload_sha256 FROM strategy_receipts WHERE id=? AND scope=?", (identity, scope)).fetchone()
            if prior:
                if prior[0] != digest(payload):
                    raise ValueError("An attributed outcome cannot change its evidence or reward.")
                return {"status": "already_recorded", **payload}
            db.execute("INSERT INTO strategy_receipts VALUES(?,?,?,?,?)", (identity, scope, capability, digest(payload), source))
            db.executemany("INSERT INTO strategy_evidence VALUES(?,?,?,?,?)",
                [(identity, scope, evidence, capability, algorithm) for evidence in sorted(set(payload["evidence_ids"]))
                 for algorithm in sorted(set(decision.get("algorithm_ids", []))) or [""]])
            db.execute("INSERT INTO strategy_observations VALUES(?,?,?,?,?,?)",
                       (identity, scope, capability, plan["id"], time.time(), canonical(payload)))
            for algorithm_id, value in algorithm_rewards.items():
                if type(value) not in {float, int} or not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError("Algorithm contribution must be finite and between zero and one.")
                old = db.execute("SELECT payload FROM performance WHERE scope=? AND capability=? AND algorithm_id=?",
                                 (scope, capability, algorithm_id)).fetchone()
                stats = json.loads(old[0]) if old else {"executions": 0, "failures": 0, "duration_ms": 0., "rewards": [], "observations": []}
                stats["rewards"] = (stats["rewards"] + [value])[-200:]
                stats["observations"] = (stats["observations"] + [{"context": payload["context"], "reward": value}])[-200:]
                db.execute("INSERT OR REPLACE INTO performance VALUES(?,?,?,?)", (scope, capability, algorithm_id, canonical(stats)))
            db.execute("DELETE FROM strategy_observations WHERE scope=? AND id NOT IN "
                       "(SELECT id FROM strategy_observations WHERE scope=? ORDER BY created DESC LIMIT ?)",
                       (scope, scope, self.store.config()["max_events"]))
        return {"status": "recorded", **payload}
