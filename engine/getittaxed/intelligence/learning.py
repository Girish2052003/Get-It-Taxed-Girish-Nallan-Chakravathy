"""Group-separated fitting, measured promotion, prequential checks and rollback."""
from __future__ import annotations

import math
import statistics
import time
from .algorithms.common import sequence_groups
from .contracts import Algorithm
from .evaluation import (EVALUATION_VERSION, IncompatiblePrediction, InsufficientComparisons,
                         baseline_predictions, canonical_label, comparable_groups, compatible,
                         evaluation_contract, extra_metrics, measured_loss, numeric, prediction_values)
from .store import digest
from .runtime import LearningInterrupted


def grouped_split(samples, fraction):
    groups = list(dict.fromkeys(sample["group"] for sample in samples))
    if len(groups) < 3:
        return [], []
    held_count = max(1, min(len(groups) - 2, math.ceil(len(groups) * fraction)))
    held = set(groups[-held_count:])
    return ([sample for sample in samples if sample["group"] not in held],
            [sample for sample in samples if sample["group"] in held])


class LearningManager:
    def __init__(self, store, registry, executor, *, model_allowed=None):
        self.store, self.registry, self.executor = store, registry, executor
        self.model_allowed = model_allowed or (lambda model: True)

    def _outputs(self, adapter, state, examples, config, parameters=None, *, cancelled=None):
        parameters = self.registry.execution_parameters(adapter.spec.id, config, parameters)
        maximum = parameters["max_items"]
        if adapter.spec.input_kind == "sequence":
            batches = sequence_groups(examples)
            if any(len(batch) > maximum for batch in batches):
                raise IncompatiblePrediction("A complete evaluation sequence exceeds the current item budget; it cannot be truncated or joined to another audit.")
        else:
            batches = [list(range(start, min(len(examples), start + maximum))) for start in range(0, len(examples), maximum)]
        deadline = time.monotonic() + config["training_timeout_ms"] / 1000
        outputs = []
        for positions in batches:
            remaining = math.ceil((deadline - time.monotonic()) * 1000)
            if remaining <= 0:
                raise TimeoutError("Evaluation reached the configured local time budget.")
            items = [{"id": examples[index]["id"], "features": examples[index]["x"],
                      "text": str(examples[index]["x"].get("text", ""))} for index in positions]
            output = self.executor.execute(adapter, "run", {"items": items}, state=state,
                config=parameters, timeout_ms=remaining, **({"cancelled": cancelled} if cancelled is not None else {}))
            outputs.append((positions, output))
        return outputs

    @staticmethod
    def _values(adapter, examples, outputs, metric):
        values = [None] * len(examples)
        for positions, output in outputs:
            predicted = prediction_values(output, [examples[index]["y"] for index in positions],
                                          target_kind=adapter.spec.target_kind, metric=metric)
            for index, prediction in zip(positions, predicted):
                values[index] = prediction
        return values

    def _predict(self, adapter, state, examples, config, parameters=None, *, metric, cancelled=None):
        return self._values(adapter, examples, self._outputs(adapter, state, examples, config, parameters, cancelled=cancelled), metric)

    def train(self, company="", capability=None, algorithm_id=None, *, config=None, cancelled=None):
        config = config or self.store.config()
        if not config["enabled"]:
            return {"status": "disabled", "models": [], "summary": "Enable learning to train a model."}
        scope = self.store.scope(company, config)["key"]
        capabilities = [capability] if capability else self.store.capabilities_with_feedback(scope)
        outcomes = []
        started = time.monotonic()
        total_budget = config["training_timeout_ms"] * config["max_algorithms"] / 1000
        for current in capabilities:
            if cancelled is not None and cancelled():
                return {"status": "cancelled", "models": outcomes, "summary": "Optional training yielded before completion."}
            samples = self.store.samples(scope, current)
            if not config.get("behavior_enabled", False):
                samples = [sample for sample in samples if sample.get("source") != "implicit_preference"]
            training, holdout = grouped_split(samples, config["holdout_fraction"])
            if len(samples) < config["min_training_samples"] or not training or not holdout:
                outcomes.append({"capability": current, "status": "insufficient_data", "samples": len(samples),
                                 "summary": "More reliable examples from at least three separate audit/feedback groups are needed."})
                continue
            if len({canonical_label(s["y"]) for s in training}) < 2:
                outcomes.append({"capability": current, "status": "insufficient_label_variation",
                                 "summary": "The training examples all have the same outcome; no useful discrimination is established."})
                continue
            available = [a for a in self.registry.candidates(config, current)
                          if type(a).fit is not Algorithm.fit and (a.spec.supervised or a.spec.online)
                          and (current not in {"workload_prediction", "task_ordering"} or a.spec.target_kind == "regression")
                          and (not algorithm_id or a.spec.id == algorithm_id)]
            candidates = []
            for adapter in available:
                if adapter.spec.target_kind not in {"classification", "regression", "reward", "ranking", "interval"}:
                    if algorithm_id:
                        outcomes.append({"capability": current, "algorithm_id": adapter.spec.id, "status": "unsupported_evaluation",
                                         "summary": "This diagnostic algorithm does not predict a supervised target."})
                    continue
                if adapter.spec.target_kind == "ranking":
                    try:
                        comparable_groups(training)
                        comparable_groups(holdout)
                    except (InsufficientComparisons, IncompatiblePrediction) as exc:
                        outcomes.append({"capability": current, "algorithm_id": adapter.spec.id, "status": "insufficient_comparisons",
                                         "summary": str(exc)})
                        continue
                # In these capabilities classifier scores mean binary utility.
                # Graded ordinal relevance uses an actual ranking adapter;
                # confidence in an arbitrary class is not a relevance score.
                if (adapter.spec.target_kind == "classification"
                        and current in {"memory_ranking", "retrieval_ranking", "repair_ranking", "personalization", "provider_ranking"}
                        and not {canonical_label(s["y"]) for s in samples} <= {"0", "1"}):
                    outcomes.append({"capability": current, "algorithm_id": adapter.spec.id, "status": "incompatible_targets",
                                     "summary": "This classifier's ranking contract requires binary usefulness labels; graded rewards need a reward or ranking model."})
                    continue
                candidates.append(adapter)
            prior_models = self.store.models(scope, current)
            latest = {m["algorithm_id"]: m for m in reversed(prior_models)}
            # Recently trained algorithms yield their slot to a challenger.
            candidates.sort(key=lambda a: (latest.get(a.spec.id, {}).get("created_at", ""), a.spec.complexity, a.spec.id))
            if algorithm_id and not available:
                outcomes.append({"capability": current, "algorithm_id": algorithm_id, "status": "unavailable",
                                 "summary": "The selected trainable algorithm is not available for this capability."})
            for adapter in candidates[:config["max_algorithms"]]:
                if time.monotonic() - started >= total_budget:
                    outcomes.append({"status": "budget_reached", "summary": "The configured training time budget was reached; existing active models are retained."})
                    break
                if len(training) < adapter.spec.min_samples:
                    outcomes.append({"algorithm_id": adapter.spec.id, "status": "insufficient_data"})
                    continue
                try:
                    previous = next((m for m in self.store.champions(scope, current) if m["algorithm_id"] == adapter.spec.id and self.model_allowed(m)), None)
                    # Incremental updates are safe only if all old training rows
                    # remain in today's fitting population, never today's holdout.
                    fit_samples, prior_state = training, None
                    if adapter.spec.online and previous:
                        old_ids = set(previous["training_ids"])
                        current_ids = {s["id"] for s in training}
                        if old_ids < current_ids:
                            fit_samples = [s for s in training if s["id"] not in old_ids]
                            prior_state = previous["state"]
                    state = self.executor.execute(adapter, "fit", fit_samples, state=prior_state,
                        config=self.registry.parameters(adapter.spec.id, config), timeout_ms=config["training_timeout_ms"],
                        **({"cancelled": cancelled} if cancelled is not None else {}))
                    outputs = self._outputs(adapter, state, holdout, config, cancelled=cancelled)
                    metric = evaluation_contract(adapter.spec.target_kind, training, holdout, outputs)
                    predicted = self._values(adapter, holdout, outputs, metric)
                    loss = measured_loss(holdout, predicted, metric)
                    baseline = measured_loss(holdout, baseline_predictions(metric, len(holdout)), metric)
                    champion_loss = None
                    comparisons, excluded_comparisons = [], []
                    for champion in self.store.champions(scope, current):
                        if not self.model_allowed(champion):
                            continue
                        champion_adapter = self.registry.get(champion["algorithm_id"])
                        if not compatible(champion_adapter.spec.target_kind, metric):
                            excluded_comparisons.append({"model_id": champion["id"], "reason": "incompatible_prediction_target"})
                            continue
                        # Its training data must not overlap today's holdout.
                        if set(champion["training_ids"]).intersection(s["id"] for s in holdout):
                            raise ValueError("The active model has already seen the proposed holdout; collect a later audit group.")
                        try:
                            champion_predictions = self._predict(champion_adapter, champion["state"], holdout, config,
                                                                 champion.get("parameters"), metric=metric, cancelled=cancelled)
                        except IncompatiblePrediction as exc:
                            excluded_comparisons.append({"model_id": champion["id"], "reason": str(exc)})
                            continue
                        value = measured_loss(holdout, champion_predictions, metric)
                        comparisons.append({"model_id": champion["id"], "loss": value, "loss_kind": metric["loss_kind"],
                                            "evaluation_contract": digest(metric)})
                    if comparisons:
                        champion_loss = min(item["loss"] for item in comparisons)
                    reference_loss = min(baseline, champion_loss) if champion_loss is not None else baseline
                    improvement = reference_loss - loss
                    accepted = bool(math.isfinite(loss) and improvement >= config["min_improvement"] and loss < baseline)
                    metrics = {"loss": loss, "baseline_loss": baseline, "champion_loss": champion_loss,
                               "improvement": improvement, "accepted": accepted,
                               "champion_comparisons": comparisons,
                               "excluded_champion_comparisons": excluded_comparisons,
                               "training_groups": len({s["group"] for s in training}),
                               "holdout_groups": len({s["group"] for s in holdout}),
                               "split": "later_observed_audit_groups", "fit_mode": "incremental" if prior_state else "full_fit",
                               "loss_kind": metric["loss_kind"], "evaluation": metric,
                               "target_scale": metric.get("target_scale"),
                               **extra_metrics(holdout, predicted, metric)}
                    if cancelled is not None and cancelled():
                        raise LearningInterrupted("Optional training was paused before accepting the evaluated model.")
                    model = self.store.add_model(scope, current, adapter.spec.id, state,
                        training=training, holdout=holdout, metrics=metrics, status="evaluated" if accepted else "rejected",
                        parameters=self.registry.parameters(adapter.spec.id, config),
                        implementation_version=adapter.spec.implementation_version)
                    if cancelled is not None and cancelled():
                        raise LearningInterrupted("Optional training was paused before model promotion.")
                    promoted = self.store.activate(scope, model["id"]) if accepted and config["auto_promote"] else None
                    public = {key: value for key, value in model.items() if key != "state"}
                    if promoted:
                        public["status"] = "active"
                    outcomes.append(public)
                    self.store.add_event(scope, "model_evaluated", current,
                        {"summary": ("Promoted " if promoted else "Evaluated ") + adapter.spec.id + " on separate audit groups.",
                         "algorithm_ids": [adapter.spec.id], "model_id": model["id"], "metrics": metrics})
                except LearningInterrupted:
                    return {"status": "cancelled", "models": outcomes,
                            "summary": "Optional training yielded to current work; its pending examples are retained."}
                except Exception as exc:
                    outcomes.append({"algorithm_id": adapter.spec.id, "capability": current, "status": "failed", "summary": str(exc)[:1000]})
            self.store.prune(scope, current)
        active = sum(item.get("status") == "active" for item in outcomes)
        evaluated = sum(item.get("status") in {"active", "evaluated", "rejected"} for item in outcomes)
        failed = any(item.get("status") == "failed" for item in outcomes)
        unfinished = any(item.get("status") == "budget_reached" for item in outcomes)
        status = ("partial" if evaluated else "failed") if failed else (("partial" if evaluated else "deferred") if unfinished
                 else "completed" if evaluated else "insufficient_data")
        return {"status": status, "models": outcomes,
                "summary": f"Reviewed {len(outcomes)} training outcomes; activated {active} measured improvements. Existing audit checks remain unchanged."}

    def evaluate(self, company, identity):
        config = self.store.config()
        scope = self.store.scope(company, config)["key"]
        model = self.store.model(scope, identity)
        if model.get("imported") or not self.store.lineage_valid(scope, model) or not self.model_allowed(model):
            raise ValueError("This model has no valid local training lineage. Train from locally verified feedback first.")
        samples = self.store.samples_by_ids(scope, model["training_ids"] + model["holdout_ids"])
        mapping = {s["id"]: s for s in samples}
        if any(identity not in mapping for identity in model["holdout_ids"]):
            raise ValueError("The retained holdout examples are unavailable.")
        holdout = [mapping[identity] for identity in model["holdout_ids"]]
        training = [mapping[identity] for identity in model["training_ids"]]
        adapter = self.registry.get(model["algorithm_id"])
        outputs = self._outputs(adapter, model["state"], holdout, config, model.get("parameters"))
        metric = evaluation_contract(adapter.spec.target_kind, training, holdout, outputs)
        if model["metrics"].get("evaluation") != metric:
            raise ValueError("The model has no reproducible typed evaluation contract; retrain it from retained observations.")
        predictions = self._values(adapter, holdout, outputs, metric)
        loss = measured_loss(holdout, predictions, metric)
        if not math.isclose(loss, model["metrics"]["loss"], rel_tol=1e-8, abs_tol=1e-8):
            raise ValueError("The model no longer reproduces its retained evaluation receipt.")
        return {"status": "evaluated", "model_id": identity, "metrics": model["metrics"],
                "summary": "The model reproduced its retained, separate-group evaluation."}

    def _ranking_observation(self, scope, capability, model, sample, prediction, previous, previous_prediction):
        """Compare labels only inside a query, using predictions made before it learned them."""
        label = numeric([sample["y"]])[0]
        query = str(sample.get("metadata", {}).get("query_id", ""))
        history = [event for event in self.store.events(scope, 1000, "prequential_ranking_item")
                   if event.get("model_id") == model["id"] and event.get("group") == sample["group"]
                   and event.get("query_id", "") == query
                   and event.get("sample_id") != sample["id"] and event.get("label") != label]
        item = {"model_id": model["id"], "sample_id": sample["id"], "group": sample["group"],
                "query_id": query,
                "prediction": prediction, "label": label, "previous_model_id": (previous or {}).get("id"),
                "previous_prediction": previous_prediction}
        self.store.add_event(scope, "prequential_ranking_item", capability, item,
                             identity=digest([scope, "rank-observation", model["id"], sample["id"], label]))
        if not history:
            return None, None, 0
        def cost(left_label, right_label, left_score, right_score):
            if left_score == right_score:
                return .5
            return float((left_label > right_label) != (left_score > right_score))
        error = statistics.mean(cost(label, row["label"], prediction, row["prediction"]) for row in history)
        prior = [row for row in history if previous is not None and row.get("previous_model_id") == previous["id"]
                 and row.get("previous_prediction") is not None]
        previous_error = (statistics.mean(cost(label, row["label"], previous_prediction, row["previous_prediction"]) for row in prior)
                          if previous_prediction is not None and len(prior) == len(history) else None)
        return error, previous_error, len(history)

    def observe_before_learning(self, company, capability, features, label, evidence_ids, group, *, config=None, metadata=None):
        config = config or self.store.config()
        scope = self.store.scope(company, config)["key"]
        observations = []
        for model in self.store.champions(scope, capability):
            if not self.model_allowed(model):
                continue
            try:
                adapter = self.registry.get(model["algorithm_id"])
                metric = model["metrics"].get("evaluation")
                if not isinstance(metric, dict) or metric.get("version") != EVALUATION_VERSION:
                    raise ValueError("The model needs a current typed evaluation receipt before monitoring or reuse.")
                if adapter.spec.input_kind == "sequence":
                    observations.append({"model_id": model["id"], "status": "complete_sequence_required", "group": group,
                                         "summary": "A single row does not reproduce the sequence's prediction context; full grouped evaluation remains required before promotion."})
                    continue
                sample = {"id": digest([group, (metadata or {}).get("query_id"), features]),
                          "x": features, "y": label, "group": group, "metadata": metadata or {}}
                prediction = self._predict(adapter, model["state"], [sample], config, model.get("parameters"), metric=metric)[0]
                ranked = metric["loss_kind"] == "grouped_pairwise_error"
                error = None if ranked else measured_loss([sample], [prediction], metric)
                previous = None
                previous_error = previous_prediction = None
                try:
                    previous = self.store.previous_model(scope, capability, model["algorithm_id"])
                    if not self.model_allowed(previous):
                        previous = None
                        raise ValueError("The earlier model no longer has approved source evidence.")
                    previous_prediction = self._predict(adapter, previous["state"], [sample], config,
                                                        previous.get("parameters"), metric=metric)[0]
                    # Both models use the active model's retained training
                    # scale/metric, never the magnitude of this new residual.
                    previous_error = None if ranked else measured_loss([sample], [previous_prediction], metric)
                except ValueError:
                    pass
                comparable_pairs = None
                if ranked:
                    error, previous_error, comparable_pairs = self._ranking_observation(
                        scope, capability, model, sample, prediction, previous, previous_prediction)
                    if error is None:
                        observations.append({"model_id": model["id"], "status": "insufficient_comparisons", "group": group,
                                             "summary": "Retained a pre-feedback rank prediction; another differently labelled candidate in this query is required."})
                        continue
                observation = {"model_id": model["id"], "algorithm_ids": [model["algorithm_id"]],
                               "prediction": prediction, "label": label, "error": error,
                               "previous_model_id": previous["id"] if previous else None, "previous_error": previous_error,
                               "group": group, "evidence_ids": list(evidence_ids),
                               "loss_kind": metric["loss_kind"], "target_scale": metric.get("target_scale"),
                               "evaluation_contract": digest(metric), "comparable_pairs": comparable_pairs,
                               "summary": "Measured a prediction before adding this outcome to training."}
                window = config["drift_window"]
                history = [observation, *self.store.monitor_history(scope, model["id"], digest(metric), window * 2 - 1)]
                observation["drift_monitor"] = {"status": "ready" if len(history) >= window * 2 else "insufficient_retained_history",
                    "retained_observations": len(history), "required_observations": window * 2,
                    "event_budget": config["max_events"],
                    "summary": "Both model-specific windows are retained." if len(history) >= window * 2 else
                               "The bounded event log does not yet contain both model-specific windows; interleaved activity may require a larger history budget."}
                self.store.add_event(scope, "prequential", capability, observation)
                if len(history) >= window * 2:
                    recent = sum(e["error"] for e in history[:window]) / window
                    earlier = sum(e["error"] for e in history[window:window * 2]) / window
                    if recent > earlier + config["drift_tolerance"]:
                        rollback = None
                        paired = [e for e in history[:window] if e.get("previous_model_id") == (previous or {}).get("id") and e.get("previous_error") is not None]
                        if previous and len(paired) == window and sum(e["previous_error"] for e in paired) / window + config["min_improvement"] < recent and config["auto_promote"]:
                            rollback = self.store.activate(scope, previous["id"], rollback=True)
                        self.store.add_event(scope, "drift", capability,
                            {"summary": "Recent observed prediction error increased; " + ("restored the better measured previous model." if rollback else "the change is recorded for review and retraining."),
                             "algorithm_ids": [model["algorithm_id"]], "model_id": model["id"],
                             "recent_error": recent, "earlier_error": earlier, "rollback": rollback})
                observations.append(observation)
            except Exception as exc:
                observations.append({"model_id": model["id"], "status": "unavailable", "reason": str(exc)[:500]})
        return observations
