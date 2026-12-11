"""Bounded parameter experiments on the existing AICL training lifecycle.

Search uses inner audit groups. A fresh, durable outer group population is
reserved before the one final evaluation. Only that untouched evaluation can
admit a model through LearningStore; retries cannot repeatedly mine its labels.
"""
from __future__ import annotations

import copy
import json
import math
import time

from ..algorithms.optimization import BayesianOptimization
from ..contracts import Algorithm
from ..evaluation import (baseline_predictions, compatible, evaluation_contract, extra_metrics, measured_loss)
from ..learning import grouped_split
from ..runtime import LearningInterrupted
from ..store import canonical, digest, normalized, now


def successive_halving(candidates, evaluate, *, max_resource, min_resource=2, eta=3, trial_limit=24, cancelled=None):
    """Evaluate bounded candidates; increase training groups for survivors."""
    if type(eta) is not int or not 2 <= eta <= 8 or not 1 <= min_resource <= max_resource:
        raise ValueError("Invalid successive-halving resource schedule.")
    active, trials = list(candidates), []
    resource = min_resource
    while active:
        round_ = []
        for candidate in active:
            if cancelled is not None and cancelled():
                raise LearningInterrupted("Parameter search was preempted.")
            if len(trials) >= trial_limit:
                return {"status": "budget_reached", "trials": trials, "winner": None}
            value = evaluate(candidate, resource)
            trials.append(value)
            if value.get("status") == "evaluated":
                round_.append((value["loss"], candidate["id"], candidate))
        round_.sort(key=lambda row: (row[0], row[1]))
        if not round_:
            return {"status": "failed", "trials": trials, "winner": None}
        if resource == max_resource:
            return {"status": "completed", "trials": trials, "winner": round_[0][2]}
        active = [row[2] for row in round_[:max(1, math.ceil(len(round_) / eta))]]
        resource = min(max_resource, resource * eta)
    return {"status": "insufficient_data", "trials": trials, "winner": None}


def hyperband(candidates, evaluate, *, max_resource, min_resource=2, eta=3, trial_limit=24, cancelled=None):
    """Multiple halving brackets trade candidate breadth against fit resources."""
    if not candidates or not 1 <= min_resource <= max_resource or not 2 <= eta <= 8:
        raise ValueError("Invalid Hyperband candidate/resource population.")
    levels = int(math.floor(math.log(max_resource / min_resource, eta)))
    cached, trials, winners = {}, [], []

    def measured(candidate, resource):
        key = (candidate["id"], resource)
        if key not in cached:
            if len(trials) >= trial_limit:
                raise TimeoutError("Hyperband reached its trial budget.")
            cached[key] = evaluate(candidate, resource)
            trials.append(cached[key])
        return cached[key]

    for level in range(levels, -1, -1):
        breadth = min(len(candidates), math.ceil((levels + 1) / (level + 1) * eta ** level))
        start = (levels - level) % len(candidates)
        population = (candidates[start:] + candidates[:start])[:breadth]
        try:
            result = successive_halving(population, measured, max_resource=max_resource,
                min_resource=max(min_resource, max_resource // eta ** level), eta=eta,
                trial_limit=max(1, trial_limit * (levels + 1)), cancelled=cancelled)
        except TimeoutError:
            break
        if result["winner"]:
            winner = result["winner"]
            winners.append((cached[(winner["id"], max_resource)]["loss"], winner["id"], winner))
    winners.sort(key=lambda row: (row[0], row[1]))
    return {"status": "completed" if winners else "budget_reached", "trials": trials,
            "winner": winners[0][2] if winners else None}


def bayesian_search(candidates, evaluate, *, max_resource, trial_limit=24, cancelled=None):
    """Evaluate a Gaussian-process expected-improvement proposal, not its guess."""
    remaining = list(candidates)
    observations, trials, winners = [], [], []
    surrogate = BayesianOptimization()

    def feature(candidate):
        return {"algorithm": candidate["algorithm_id"], **{"parameter:" + key: value for key, value in candidate["parameters"].items()}}

    while remaining and len(trials) < trial_limit:
        if cancelled is not None and cancelled():
            raise LearningInterrupted("Bayesian parameter search was preempted.")
        chosen = 0
        if len(observations) >= 3:
            state = surrogate.fit(observations, config={"max_gp_samples": 128})
            output = surrogate.run({"items": [{"features": feature(candidate)} for candidate in remaining]}, state=state)
            chosen = max(range(len(remaining)), key=lambda index: (output["scores"][index], -index))
        candidate = remaining.pop(chosen)
        outcome = evaluate(candidate, max_resource)
        trials.append(outcome)
        if outcome.get("status") == "evaluated":
            observations.append({"x": feature(candidate), "y": -outcome["loss"], "group": candidate["id"]})
            winners.append((outcome["loss"], candidate["id"], candidate))
    winners.sort(key=lambda row: (row[0], row[1]))
    return {"status": "completed" if winners else "failed", "trials": trials,
            "winner": winners[0][2] if winners else None}


class AutoML:
    def __init__(self, service):
        self.service, self.store = service, service.store
        with self.store.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS alia_experiments(
                    id TEXT PRIMARY KEY,scope TEXT NOT NULL,capability TEXT NOT NULL,
                    state TEXT NOT NULL,created_at TEXT NOT NULL,payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS alia_experiments_scope ON alia_experiments(scope,capability,created_at);
                CREATE TABLE IF NOT EXISTS alia_validation_groups(
                    scope TEXT NOT NULL,capability TEXT NOT NULL,group_id TEXT NOT NULL,
                    experiment_id TEXT NOT NULL,PRIMARY KEY(scope,capability,group_id));
            """)

    def _candidates(self, capability, config, requested=None, target_kind=None):
        maximum = min(128, config.get("strategy_max_candidates", 24))
        if requested is not None and (not isinstance(requested, list) or not requested or len(requested) > 16 or
                                      any(not isinstance(value, str) for value in requested)):
            raise ValueError("Choose a bounded list of installed algorithm identifiers.")
        available = [adapter for adapter in self.service.registry.candidates(config, capability)
                     if type(adapter).fit is not Algorithm.fit and adapter.spec.supervised
                     and adapter.spec.target_kind in {"classification", "ranking", "reward", "regression", "interval"}
                     and (requested is None or adapter.spec.id in requested)]
        if capability in {"workload_prediction", "task_ordering"}:
            available = [adapter for adapter in available if adapter.spec.target_kind == "regression"]
        if requested:
            available.sort(key=lambda adapter: requested.index(adapter.spec.id))
        if target_kind is None and available:
            target_kind = available[0].spec.target_kind
        available = [adapter for adapter in available if adapter.spec.target_kind == target_kind][:config["max_algorithms"]]
        result = []
        for adapter in available:
            declared = adapter.spec.parameter_space
            saved = config.get("algorithm_parameters", {}).get(adapter.spec.id, {})
            base = {key: value for key, value in saved.items() if key != "parameter_candidates"}
            variants = [base]
            for name, values in declared.items():
                if name not in base:
                    variants.extend({**base, name: value} for value in values)
            for candidate in saved.get("parameter_candidates", []):
                if not isinstance(candidate, dict) or set(candidate) - set(declared) or any(candidate[key] not in declared[key] for key in candidate):
                    raise ValueError("AutoML parameters must use the adapter's explicitly declared search space.")
                variants.append({**base, **candidate})
            for variant in variants:
                identity = digest([adapter.spec.id, adapter.spec.implementation_version, variant])
                if not any(row["id"] == identity for row in result):
                    result.append({"id": identity, "algorithm_id": adapter.spec.id, "parameters": variant,
                                   "implementation_version": adapter.spec.implementation_version})
        # Round-robin avoids consuming the entire population on one adapter.
        families = {adapter.spec.id: [row for row in result if row["algorithm_id"] == adapter.spec.id] for adapter in available}
        ordered = []
        while any(families.values()) and len(ordered) < maximum:
            for family in families.values():
                if family and len(ordered) < maximum:
                    ordered.append(family.pop(0))
        return ordered

    def optimize(self, scope, capability, *, company="", branch="", method="successive_halving", algorithm_ids=None,
                 target_kind=None, trial_limit=None, cancelled=None, current=None, execution_mode="unspecified", basis_model_id=None):
        config = self.service.config()
        if not config["enabled"] or not config["auto_learn"]:
            return {"status": "disabled", "models": [], "trials": []}
        if method not in {"successive_halving", "hyperband", "bayesian"}:
            raise ValueError("Choose successive_halving, hyperband or bayesian parameter search.")
        branch = normalized(branch)
        if branch:
            config = {**config, "_scope_branch": branch}
        ceiling = min(128, config.get("strategy_max_candidates", 24))
        trial_limit = ceiling if trial_limit is None else trial_limit
        if type(trial_limit) is not int or not 1 <= trial_limit <= ceiling:
            raise ValueError("The experiment trial limit exceeds the saved candidate budget.")
        candidates = self._candidates(capability, config, algorithm_ids, target_kind)
        if not candidates:
            return {"status": "unavailable", "models": [], "trials": [], "summary": "No compatible installed trainable candidate is available."}
        samples = [sample for sample in self.store.samples(scope["key"], capability)
                   if normalized(str(sample.get("metadata", {}).get("branch", branch))) == branch
                   and self.service._memory_evidence_valid(sample.get("evidence_ids", []), scope)
                   and (sample.get("source") != "implicit_preference" or config["behavior_enabled"] and config["behavior_personalization"])]
        development, outer = grouped_split(samples, config["holdout_fraction"])
        fit_rows, validation = grouped_split(development, config["holdout_fraction"])
        fit_groups = list(dict.fromkeys(row["group"] for row in fit_rows))
        if len(samples) < config["min_training_samples"] or len(fit_groups) < 2 or not validation or not outer:
            return {"status": "insufficient_data", "models": [], "trials": [], "samples": len(samples),
                    "summary": "AutoML needs reliable examples from at least five independent groups for fitting, search and untouched evaluation."}
        if len({str(sample["y"]) for sample in fit_rows}) < 2:
            return {"status": "insufficient_label_variation", "models": [], "trials": []}
        basis = None
        if basis_model_id:
            inherited = self.store.model(scope["key"], basis_model_id)
            if (inherited["algorithm_id"] != "few_shot_prototypes" or not self.service._model_allowed(inherited)
                    or not self.store.lineage_valid(scope["key"], inherited)
                    or set(inherited["training_ids"]) - {row["id"] for row in fit_rows}
                    or set(inherited["holdout_ids"]).intersection(row["id"] for row in outer)):
                raise ValueError("Feature transfer requires a current same-scope basis with retained fitting lineage and an untouched final holdout.")
            if any(row["algorithm_id"] != "few_shot_prototypes" for row in candidates):
                raise ValueError("A frozen prototype basis applies only to its compatible feature-transfer adapter.")
            basis = {"basis": inherited["state"]["basis"]}
        outer_groups = sorted({row["group"] for row in outer})
        started = time.monotonic()
        deadline = started + config["training_timeout_ms"] * config["max_algorithms"] / 1000
        experiment_id = digest([scope["key"], branch, capability, method, candidates,
                                [row["id"] for row in samples], trial_limit, execution_mode, basis_model_id])
        with self.store.db() as db:
            previous = db.execute("SELECT payload,state FROM alia_experiments WHERE id=? AND scope=?", (experiment_id, scope["key"])).fetchone()
            used = [group for group in outer_groups if db.execute(
                "SELECT 1 FROM alia_validation_groups WHERE scope=? AND capability=? AND group_id=?", (scope["key"], capability, group)).fetchone()]
        if previous and previous["state"] in {"completed", "rejected", "invalidated"}:
            return {**json.loads(previous["payload"]), "reused_receipt": True}
        if used:
            return {"status": "fresh_holdout_required", "models": [], "trials": [],
                    "summary": "The later groups have already been exposed to an experiment. Collect new independent outcomes before another final test."}

        def stop():
            return bool(cancelled is not None and cancelled() or current is not None and not current() or
                        not self.service.config()["enabled"] or not self.service.config()["auto_learn"])

        def remaining():
            if stop():
                raise LearningInterrupted("The experiment's authorization, scope or scheduling eligibility changed.")
            value = math.ceil((deadline - time.monotonic()) * 1000)
            if value <= 0:
                raise TimeoutError("The experiment exhausted its saved training time budget.")
            return value

        def parameters(candidate):
            result = self.service.registry.parameters(candidate["algorithm_id"], config)
            result.update(candidate["parameters"])
            return result

        def predict(adapter, state, rows, parameter):
            local = {**config, "training_timeout_ms": min(config["training_timeout_ms"], remaining())}
            return self.service.learner._outputs(adapter, state, rows, local, parameter, cancelled=stop)

        live_trials = []
        base_record = {"status": "running", "experiment_id": experiment_id, "branch": branch,
                       "evidence_ids": sorted({e for sample in samples for e in sample.get("evidence_ids", [])})}

        def retain(receipt):
            live_trials.append(receipt)
            if current is None or current():
                self._save(experiment_id, scope["key"], capability, "running", {**base_record, "trials": live_trials})
            return receipt

        def evaluate(candidate, resource):
            adapter = self.service.registry.get(candidate["algorithm_id"])
            selected = set(fit_groups[:resource])
            rows = [row for row in fit_rows if row["group"] in selected]
            receipt = {"candidate_id": candidate["id"], "algorithm_id": candidate["algorithm_id"],
                       "parameters": candidate["parameters"], "resource_groups": resource,
                       "training_ids_sha256": digest([row["id"] for row in rows]),
                       "validation_ids_sha256": digest([row["id"] for row in validation])}
            if len(rows) < adapter.spec.min_samples:
                return retain({**receipt, "status": "insufficient_data"})
            try:
                parameter = parameters(candidate)
                begin = time.monotonic()
                state = self.service.executor.execute(adapter, "fit", rows, config=parameter, state=basis,
                    timeout_ms=min(config["training_timeout_ms"], remaining()), cancelled=stop)
                outputs = predict(adapter, state, validation, parameter)
                metric = evaluation_contract(adapter.spec.target_kind, rows, validation, outputs)
                predictions = self.service.learner._values(adapter, validation, outputs, metric)
                return retain({**receipt, "status": "evaluated", "loss": measured_loss(validation, predictions, metric),
                               "loss_kind": metric["loss_kind"], "elapsed_ms": (time.monotonic() - begin) * 1000})
            except LearningInterrupted:
                raise
            except TimeoutError:
                raise
            except Exception as exc:
                return retain({**receipt, "status": "failed", "error": str(exc)[:500]})

        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            claimed = db.execute("SELECT state,payload FROM alia_experiments WHERE id=? AND scope=?", (experiment_id, scope["key"])).fetchone()
            if claimed and claimed["state"] in {"running", "completed", "rejected", "invalidated"}:
                return {**json.loads(claimed["payload"]), "reused_receipt": True}
            db.execute("INSERT INTO alia_experiments VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,payload=excluded.payload",
                       (experiment_id, scope["key"], capability, "running", now(), canonical(base_record)))
        search = {"trials": [], "winner": None}
        try:
            arguments = {"max_resource": len(fit_groups), "trial_limit": trial_limit, "cancelled": stop}
            search = ({"successive_halving": successive_halving, "hyperband": hyperband,
                       "bayesian": bayesian_search}[method])(candidates, evaluate, **arguments)
            if search["winner"] is None:
                result = {"status": search["status"], "models": [], "trials": search["trials"]}
            else:
                candidate = search["winner"]
                adapter = self.service.registry.get(candidate["algorithm_id"])
                parameter = parameters(candidate)
                state = self.service.executor.execute(adapter, "fit", development, config=parameter, state=basis,
                    timeout_ms=min(config["training_timeout_ms"], remaining()), cancelled=stop)
                # Reservation is durable and precedes exposure to final labels.
                # A crash cannot make that same holdout fresh again.
                with self.store.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for group in outer_groups:
                        if db.execute("SELECT 1 FROM alia_validation_groups WHERE scope=? AND capability=? AND group_id=?",
                                      (scope["key"], capability, group)).fetchone():
                            raise ValueError("Another experiment has already reserved these final validation groups.")
                    db.executemany("INSERT INTO alia_validation_groups VALUES(?,?,?,?)",
                                   [(scope["key"], capability, group, experiment_id) for group in outer_groups])
                outputs = predict(adapter, state, outer, parameter)
                metric = evaluation_contract(adapter.spec.target_kind, development, outer, outputs)
                predictions = self.service.learner._values(adapter, outer, outputs, metric)
                loss = measured_loss(outer, predictions, metric)
                baseline = measured_loss(outer, baseline_predictions(metric, len(outer)), metric)
                comparisons = []
                for champion in self.store.champions(scope["key"], capability):
                    if not self.service._model_allowed(champion):
                        continue
                    if set(champion["training_ids"]).intersection(row["id"] for row in outer):
                        raise ValueError("A champion has already seen the final holdout; new independent groups are required.")
                    incumbent = self.service.registry.get(champion["algorithm_id"])
                    if not compatible(incumbent.spec.target_kind, metric):
                        continue
                    measured = predict(incumbent, champion["state"], outer, champion.get("parameters"))
                    prediction = self.service.learner._values(incumbent, outer, measured, metric)
                    comparisons.append({"model_id": champion["id"], "loss": measured_loss(outer, prediction, metric)})
                reference = min([baseline, *[row["loss"] for row in comparisons]])
                improvement = reference - loss
                accepted = math.isfinite(loss) and loss < baseline and improvement >= config["min_improvement"]
                metrics = {"accepted": accepted, "loss": loss, "baseline_loss": baseline,
                           "champion_loss": min((row["loss"] for row in comparisons), default=None),
                           "improvement": improvement, "loss_kind": metric["loss_kind"], "evaluation": metric,
                           "champion_comparisons": comparisons, "experiment_id": experiment_id,
                           "training_groups": len({row["group"] for row in development}), "holdout_groups": len(outer_groups),
                           "split": "nested_later_observed_groups", "branch": branch, "search_method": method,
                           "search_validation_ids": [row["id"] for row in validation],
                           "feature_transfer_model_id": basis_model_id,
                           "financial_correctness_claim": False, **extra_metrics(outer, predictions, metric)}
                remaining()
                with self.service.lock:
                    remaining()
                    model = self.store.add_model(scope["key"], capability, adapter.spec.id, state,
                        training=development, holdout=outer, metrics=metrics, status="evaluated" if accepted else "rejected",
                        parameters=parameter, implementation_version=adapter.spec.implementation_version)
                    promotion = None
                    if accepted and self.service.config()["auto_promote"]:
                        remaining()
                        promotion = self.store.activate(scope["key"], model["id"])
                result = {"status": "completed" if accepted else "rejected", "models": [{"id": model["id"],
                          "algorithm_id": adapter.spec.id, "status": "active" if promotion else model["status"], "metrics": metrics}],
                          "trials": search["trials"], "winner": candidate, "promotion": promotion,
                          "branch_promotion_policy": "Models remain in the exact captured branch scope." if branch else None,
                          "controls": {"separate_search_and_final_groups": True, "final_groups_reserved": True,
                                       "existing_learning_store": True, "configuration_changed": False,
                                       "provider_calls": 0, "application_code_changed": False}}
        except LearningInterrupted as exc:
            result = {"status": "cancelled", "models": [], "trials": live_trials, "summary": str(exc)}
        except TimeoutError as exc:
            result = {"status": "budget_reached", "models": [], "trials": live_trials, "summary": str(exc)}
        except Exception as exc:
            result = {"status": "failed", "models": [], "trials": live_trials, "summary": str(exc)[:1000]}
        result.update(experiment_id=experiment_id, scope=scope["key"], branch=branch, capability=capability,
                      method=method, execution_mode=execution_mode,
                      duration_ms=(time.monotonic() - started) * 1000,
                      evidence_ids=sorted({e for sample in samples for e in sample.get("evidence_ids", [])}),
                      financial_authority=False)
        if current is None or current():
            self._save(experiment_id, scope["key"], capability, result["status"], result)
        return result

    def _save(self, identity, scope, capability, state, payload):
        with self.store.db() as db:
            db.execute("INSERT INTO alia_experiments VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,payload=excluded.payload",
                       (identity, scope, capability, state, now(), canonical(payload)))

    def history(self, scope, limit=20):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Experiment history must have a bounded result limit.")
        with self.store.db() as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM alia_experiments WHERE scope=? ORDER BY created_at DESC LIMIT ?", (scope, limit))]

    def recover(self, scope):
        """Called by the exclusive runtime owner, never by an arbitrary reader."""
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT id,payload FROM alia_experiments WHERE scope=? AND state='running'", (scope,)).fetchall()
            for row in rows:
                payload = json.loads(row["payload"])
                payload.update(status="interrupted", summary="The prior runtime ended before completing this experiment; consumed validation groups remain reserved.")
                db.execute("UPDATE alia_experiments SET state='interrupted',payload=? WHERE id=? AND scope=?", (canonical(payload), row["id"], scope))
        return {"status": "recovered", "interrupted_experiments": len(rows)}

    def invalidate(self, scope, evidence_ids):
        invalid = set(map(str, evidence_ids))
        count = 0
        with self.store.db() as db:
            for row in db.execute("SELECT id,payload FROM alia_experiments WHERE scope=?", (scope,)).fetchall():
                value = json.loads(row["payload"])
                if invalid.intersection(value.get("evidence_ids", [])):
                    value.update(status="invalidated", models=[], promotion=None)
                    db.execute("UPDATE alia_experiments SET state='invalidated',payload=? WHERE scope=? AND id=?",
                               (canonical(value), scope, row["id"]))
                    count += 1
        return {"experiments_invalidated": count}

    def forget(self, scope):
        with self.store.db() as db:
            db.execute("DELETE FROM alia_experiments WHERE scope=?", (scope,))
            db.execute("DELETE FROM alia_validation_groups WHERE scope=?", (scope,))
