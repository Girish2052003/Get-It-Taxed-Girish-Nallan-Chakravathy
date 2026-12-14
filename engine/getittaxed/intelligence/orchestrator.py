"""Measured capability selection and real local execution over current evidence."""
from __future__ import annotations

import copy
import json
import math
import time
from .contracts import CAPABILITIES
from .store import clean, digest
from .resources import resources
from .runtime import ColdAssetUnavailable
from .strategies import StrategyLearning


def _recorded_duration_ms(started):
    """Report elapsed time separately from the absolute request deadline."""
    return (time.monotonic() - started) * 1000


def request_features(payload):
    items = payload.get("items", [])
    values = payload.get("values", [])
    matrix = payload.get("matrix", [])
    return {"item_count": math.log1p(len(items)), "value_count": math.log1p(len(values)),
            "matrix_rows": math.log1p(len(matrix)),
            "query_length": math.log1p(len(str(payload.get("query", "")))),
            "mean_text_length": math.log1p(sum(len(str(i.get("text", ""))) for i in items) / max(1, len(items))),
            "feature_count": math.log1p(sum(len(i.get("features", {})) for i in items) / max(1, len(items)))}


def _contextual_mean(observations, context, fallback):
    if not observations:
        return fallback
    weighted, total = 0., 0.
    for observation in observations:
        old = observation.get("context", {})
        distance = sum((float(old.get(k, 0.)) - v) ** 2 for k, v in context.items())
        weight = 1. / (1. + distance)
        weighted += weight * observation["reward"]
        total += weight
    return weighted / total if total else fallback


def _sequence_population(payload, indices):
    """Keep every declared row-aligned view bound to its retained item ID."""
    narrowed = copy.deepcopy(payload)
    original = payload.get("items", [])
    narrowed["items"] = [original[index] for index in indices]
    for key in ("pairs", "matrix", "values", "transactions", "sequences", "probabilities"):
        if key in payload:
            if not isinstance(payload[key], list) or len(payload[key]) != len(original):
                raise ValueError("Sequence reranking needs " + key + " aligned with the current candidate items.")
            narrowed[key] = [payload[key][index] for index in indices]
    if "rankings" in payload:
        new_ids = {str(original[index]["id"]) for index in indices}
        old_positions = {position: str(item["id"]) for position, item in enumerate(original)}
        narrowed["rankings"] = [[old_positions[item] if isinstance(item, int) else str(item)
                                for item in ranking
                                if (old_positions.get(item) if isinstance(item, int) else str(item)) in new_ids]
                               for ranking in payload["rankings"]]
    return narrowed


class Orchestrator:
    def __init__(self, store, registry, executor, *, model_allowed=None):
        self.store, self.registry, self.executor = store, registry, executor
        self.model_allowed = model_allowed or (lambda model: True)
        self.strategies = StrategyLearning(store)

    def _models(self, scope, capability, snapshot):
        if snapshot is None:
            values = self.store.champions(scope, capability)
        else:
            values = []
            for identity in snapshot.get("model_ids", {}).get(capability, []):
                try:
                    model = self.store.model(scope, identity)
                    if model["status"] in {"active", "retired", "evaluated"} and self.store.lineage_valid(scope, model):
                        values.append(model)
                except ValueError:
                    continue
        return {m["algorithm_id"]: m for m in values if self.model_allowed(m)}

    def request(self, capability, payload, *, company="", run_id="", evidence_ids=(), request_id=None, snapshot=None):
        if capability not in CAPABILITIES:
            raise ValueError("Unknown intelligence capability: " + str(capability))
        if not isinstance(payload, dict):
            raise ValueError("A capability request must be a JSON object.")
        started = time.monotonic()
        config = copy.deepcopy(snapshot["config"] if snapshot else self.store.config())
        deadline = started + config["max_runtime_ms"] / 1000
        scope = self.store.scope(company, config)
        if snapshot and snapshot.get("scope", {}).get("key") != scope["key"]:
            raise ValueError("The retained learning snapshot belongs to another scope.")
        if not config["enabled"]:
            return {"status": "disabled", "decision_id": None, "algorithms": [], "results": [],
                    "scores": [], "ranking": [], "model_versions": {}, "summary": "Learning is disabled; the audit core is unchanged.", "duration_ms": 0.}
        payload = clean(payload, limit=2 * 1024 * 1024)
        original_count = len(payload.get("items", []))
        for key in ("items", "matrix", "values", "pairs", "transactions", "sequences"):
            if key in payload:
                if not isinstance(payload[key], list):
                    raise ValueError(key + " must be a list.")
                payload[key] = payload[key][:config["max_items"]]
        for index, item in enumerate(payload.get("items", [])):
            if not isinstance(item, dict):
                raise ValueError("Each intelligence item must be an object.")
            item.setdefault("id", str(index))
            item["id"] = str(item["id"])
            item["text"] = str(item.get("text", ""))[:8192]
        items = payload.get("items", [])
        ids = [item["id"] for item in items]
        if len(set(ids)) != len(ids):
            raise ValueError("Intelligence item identifiers must be unique.")
        input_sha256 = digest(payload)
        if request_id:
            with self.store.db() as db:
                previous = db.execute("SELECT capability,payload FROM events WHERE scope=? AND kind='decision' "
                    "AND (id=? OR json_extract(payload,'$.logical_request_id')=?) ORDER BY seq DESC LIMIT 1",
                    (scope["key"], request_id, request_id)).fetchone()
            if previous:
                recorded = json.loads(previous[1])
                if (previous[0] != capability or recorded.get("input_sha256") != input_sha256
                        or recorded.get("run_id") != run_id):
                    raise ValueError("A retained intelligence request cannot change its audit, capability or sampled inputs. Use a new request identity.")
        context = request_features(payload)
        hardware = resources(config)
        if hardware["available_cores"] is not None:
            context["available_cpu"] = math.log1p(hardware["available_cores"])
        if hardware["available_bytes"] is not None:
            context["available_memory_gib"] = math.log1p(hardware["available_bytes"] / (1024 ** 3))
        models = self._models(scope["key"], capability, snapshot)
        # Discovery never imports an optional dependency. Actual execution
        # resolves and fully admits current libraries at the worker boundary;
        # diagnostics continue to use the registry's fully validated catalogue.
        dependency_candidates = self.registry.dependency_candidates()
        catalogue = self.registry.catalogue(config, capability, dependency_paths=dependency_candidates)
        excluded = []
        candidates = []
        performance = self.store.performance(scope["key"], capability)
        requested_mode = config["selection_mode"]
        mode = requested_mode
        sequence_capabilities = {"retrieval_ranking", "memory_ranking", "semantic_similarity", "repair_ranking",
                                 "personalization", "provider_ranking", "document_classification", "entity_resolution"}
        selection_note = None
        if mode == "sequence" and capability not in sequence_capabilities:
            mode = "ensemble"
            selection_note = "This capability preserves its ordered or joint population; compatible methods run as an ensemble."
        if mode == "sequence" and any(key in payload and len(payload[key]) != len(ids)
                                      for key in ("pairs", "matrix", "values", "transactions", "sequences", "probabilities")):
            mode = "ensemble"
            selection_note = "This request has joint views that are not aligned one-to-one with candidates; methods retain the full population."
        total_observations = 1 + sum(len(p.get("rewards", [])) + p.get("executions", 0) for p in performance.values())
        for descriptor in catalogue:
            algorithm_id = descriptor["id"]
            label_goal = payload.get("goal") == "request_authorized_labels"
            if (descriptor.get("purpose") == "label_acquisition") != label_goal:
                excluded.append({"algorithm_id": algorithm_id, "reason": "Label acquisition and ordinary prediction have different output meanings.", "state": "inapplicable"})
                continue
            if not descriptor["available"]:
                excluded.append({"algorithm_id": algorithm_id, "reason": descriptor["reason"], "state": "unavailable"})
                continue
            if descriptor["supervised"] and algorithm_id not in models:
                excluded.append({"algorithm_id": algorithm_id, "reason": "No evaluated model is active in this scope.", "state": "untrained"})
                continue
            if capability == "memory_ranking" and algorithm_id not in models:
                continue
            kind = descriptor.get("input_kind", "items")
            if mode == "sequence" and kind == "matrix":
                excluded.append({"algorithm_id": algorithm_id, "reason": "Joint matrix assignments require the intact population; use ensemble selection.", "state": "inapplicable"})
                continue
            needed = {"matrix": "matrix", "values": "values", "transactions": "transactions", "pairs": "pairs"}.get(kind)
            if needed and not payload.get(needed):
                excluded.append({"algorithm_id": algorithm_id, "reason": "This request has no " + needed + ".", "state": "inapplicable"})
                continue
            measured = performance.get(algorithm_id, {})
            rewards = measured.get("rewards", [])
            mean = sum(rewards) / len(rewards) if rewards else .5
            mean = _contextual_mean(measured.get("observations", []), context, mean)
            executions = measured.get("executions", 0)
            exploration = config["exploration"] * math.sqrt(math.log(total_observations + 1) / (1 + len(rewards) + executions))
            mean_ms = measured.get("duration_ms", 0.) / max(1, executions)
            failures = measured.get("failures", 0) / max(1, executions)
            utility = mean + exploration - failures - config["latency_weight"] * mean_ms / config["max_runtime_ms"]
            utility -= .01 * math.log1p(max(0., descriptor["complexity"]))
            if hardware["automatic"] and hardware["available_cores"] is not None:
                utility -= .02 * descriptor["complexity"] / max(.25, hardware["available_cores"])
            if algorithm_id in models:
                utility += .1 * max(0., models[algorithm_id].get("metrics", {}).get("improvement", 0.))
            descriptor["active_model_id"] = models.get(algorithm_id, {}).get("id")
            candidates.append((utility, algorithm_id, descriptor))
        candidates.sort(key=lambda row: (-row[0], row[1]))
        strategy = None
        overrides = {}
        if mode == "adaptive" and config.get("strategy_learning", True):
            sequence_allowed = capability in sequence_capabilities and not any(row[2].get("input_kind") == "matrix" for row in candidates)
            sequence_allowed = sequence_allowed and not any(key in payload and len(payload[key]) != len(ids)
                for key in ("pairs", "matrix", "values", "transactions", "sequences", "probabilities"))
            strategy = self.strategies.select(scope["key"], capability, candidates, config, context,
                                               sequence_allowed=sequence_allowed)
            if strategy:
                order = [step["algorithm_id"] for step in strategy["steps"]]
                candidates.sort(key=lambda row: (order.index(row[1]) if row[1] in order else len(order), -row[0], row[1]))
                overrides = {step["algorithm_id"]: step["parameters"] for step in strategy["steps"]}
                mode = strategy["mode"]
        count = len(strategy["steps"]) if strategy else (1 if mode == "single" else config["max_algorithms"])
        if mode == "adaptive":
            count = min(count, 2 if len(candidates) > 1 else 1)
        # Try another eligible candidate if an adapter abstains. Failed adapters
        # are measured, and cannot cause an otherwise valid audit to fail.
        results, errors, versions = [], [], {}
        sequence_payload = copy.deepcopy(payload)
        for utility, algorithm_id, descriptor in candidates:
            if len(results) >= count:
                break
            remaining_ms = (deadline - time.monotonic()) * 1000
            if remaining_ms <= 0:
                break
            current = sequence_payload if mode == "sequence" else payload
            adapter = self.registry.get(algorithm_id)
            model = models.get(algorithm_id)
            before = time.monotonic()
            performance_recorded = False
            try:
                runtime_config = copy.deepcopy(config)
                if algorithm_id in overrides and model is None:
                    runtime_config.setdefault("algorithm_parameters", {})[algorithm_id] = overrides[algorithm_id]
                parameters = self.registry.execution_parameters(algorithm_id, runtime_config,
                    model.get("parameters") if model else None, dependency_paths=[])
                # Selection and parameter preparation spend the same request
                # budget as admission and execution. This absolute deadline is
                # trusted call-site state, never an adapter/model JSON option.
                remaining_ms = (deadline - time.monotonic()) * 1000
                if remaining_ms <= 0:
                    raise TimeoutError("The intelligence request reached its configured local time budget.")
                execute = (getattr(self.executor, "execute_current", self.executor.execute)
                           if model is None else self.executor.execute)
                output = execute(adapter, "run", current,
                    state=model["state"] if model else None, config=parameters,
                    timeout_ms=remaining_ms, deadline=deadline)
                output = clean(output, limit=512 * 1024)
                if not isinstance(output, dict):
                    raise ValueError("An algorithm returned a non-object result.")
                if output.get("abstained") or output.get("status") in {"insufficient_data", "untrained", "unavailable", "unsupported", "abstained"}:
                    raise ValueError(output.get("reason", output.get("status", "The algorithm abstained.")))
                current_ids = [str(i["id"]) for i in current.get("items", [])]
                scores = output.get("scores")
                if scores is not None:
                    if not isinstance(scores, list) or not all(isinstance(s, (int, float)) and not isinstance(s, bool) and math.isfinite(s) for s in scores):
                        raise ValueError("Algorithm scores must be finite numeric values.")
                    if current_ids and len(scores) != len(current_ids):
                        raise ValueError("Algorithm scores do not match the evidence items.")
                if time.monotonic() >= deadline:
                    raise TimeoutError("The intelligence request reached its configured local time budget before output acceptance.")
                elapsed = _recorded_duration_ms(before)
                self.store.observe_performance(scope["key"], capability, algorithm_id, duration_ms=max(.001, elapsed))
                performance_recorded = True
                if time.monotonic() >= deadline:
                    raise TimeoutError("The intelligence request reached its configured local time budget before output acceptance.")
                results.append({"algorithm_id": algorithm_id, "model_id": model["id"] if model else None,
                                "output": output, "item_ids": current_ids, "duration_ms": elapsed,
                                "selection_utility": utility, "backend": descriptor["backend"],
                                "strategy_parameters": {} if model else copy.deepcopy(overrides.get(algorithm_id, config.get("algorithm_parameters", {}).get(algorithm_id, {}))),
                                "implementation_version": descriptor.get("implementation_version", 1)})
                if model:
                    versions[algorithm_id] = model["id"]
                if mode == "sequence" and scores and current_ids:
                    order = sorted(range(len(scores)), key=lambda i: (-scores[i] if output.get("higher_is_better", True) else scores[i], i))
                    keep = max(2, min(len(order), int(config.get("algorithm_parameters", {}).get(algorithm_id, {}).get("rerank_items", 32))))
                    sequence_payload = _sequence_population(current, order[:keep])
                    sequence_payload["upstream"] = {"algorithm_id": algorithm_id, "scores": [scores[i] for i in order[:keep]]}
            except ColdAssetUnavailable as exc:
                errors.append({"algorithm_id": algorithm_id, "reason": str(exc)[:500], "state": "cold_budget_unavailable"})
            except Exception as exc:
                elapsed = _recorded_duration_ms(before)
                if not performance_recorded:
                    self.store.observe_performance(scope["key"], capability, algorithm_id, duration_ms=max(.001, elapsed), failed=True)
                errors.append({"algorithm_id": algorithm_id, "reason": str(exc)[:500]})
        if time.monotonic() >= deadline:
            # Earlier ensemble/sequence outputs cannot outlive this request's
            # shared deadline when a later candidate exhausts the remainder.
            results, versions = [], {}
        combined = {identity: 0. for identity in ids}
        rank_results = results[-1:] if mode == "sequence" else results
        for result in rank_results:
            output, result_ids = result["output"], result["item_ids"]
            scores = output.get("scores", [])
            if not result_ids or len(scores) != len(result_ids):
                continue
            order = sorted(range(len(scores)), key=lambda i: (-scores[i] if output.get("higher_is_better", True) else scores[i], i))
            measured = performance.get(result["algorithm_id"], {}).get("rewards", [])
            weight = .1 + (sum(measured) / len(measured) if measured else .5)
            for rank, index in enumerate(order):
                combined[result_ids[index]] += weight / (60. + rank + 1)
        if len(rank_results) == 1 and rank_results[0]["item_ids"] == ids and len(rank_results[0]["output"].get("scores", [])) == len(ids):
            output = rank_results[0]["output"]
            merged = list(output["scores"])
            if not output.get("higher_is_better", True):
                merged = [-v for v in merged]
            combined = dict(zip(ids, merged))
            score_kind = output.get("score_kind", "algorithm_score")
        else:
            score_kind = "measured_weight_reciprocal_rank_fusion"
        ranking = sorted(ids, key=lambda identity: (-combined[identity], ids.index(identity)))
        duration = _recorded_duration_ms(started)
        status = "executed" if results else "fallback"
        summary = ("Used " + ", ".join(result["algorithm_id"] for result in results) + ". Current evidence and verification still decide the audit."
                   if results else "No applicable trained/available algorithm completed; the existing audit workflow remains in use.")
        result = {"status": status, "algorithms": [r["algorithm_id"] for r in results], "results": results,
                  "scores": [combined[identity] for identity in ids] if results else [], "ranking": ranking if results else [],
                  "score_kind": score_kind, "model_versions": versions, "scope": scope,
                  "summary": summary, "duration_ms": duration, "selection_mode": mode,
                  "evidence_ids": list(map(str, evidence_ids)), "errors": errors, "excluded": excluded,
                  "inspected_items": len(ids), "available_items": original_count,
                  "sampled": original_count > len(ids), "financial_authority": False}
        actual_strategy = {"version": 1, "mode": mode, "steps": [
            {"algorithm_id": row["algorithm_id"], "parameters": row["strategy_parameters"],
             "implementation_version": row["implementation_version"], "model_version": row["model_id"]} for row in results]}
        actual_strategy["id"] = digest(actual_strategy)
        result["strategy"] = {**actual_strategy, "selection": (strategy or {}).get("selection", "user_selected_mode"),
                              "candidate_count": (strategy or {}).get("candidate_count", 0),
                              "measured_observations": (strategy or {}).get("measured_observations", 0)}
        result["resources"] = hardware
        result["requested_selection_mode"] = requested_mode
        result["selection_note"] = selection_note
        receipt = {"summary": summary, "algorithm_ids": result["algorithms"], "model_versions": versions,
             "status": status, "duration_ms": duration, "run_id": run_id,
             "evidence_ids": result["evidence_ids"], "feature_summary": context,
             "input_sha256": input_sha256, "selection_mode": mode, "logical_request_id": request_id,
             "output_sha256": digest([{key: row[key] for key in ("algorithm_id", "model_id", "output", "item_ids")} for row in results]),
             "inspected_items": len(ids), "available_items": original_count,
             "strategy": result["strategy"], "ranking": ranking,
             "candidate_evidence": {item["id"]: item.get("evidence", {}) for item in items},
             "candidate_features": {item["id"]: item.get("features", {}) for item in items},
             "algorithm_rankings": {row["algorithm_id"]: self._ranking_receipt(row) for row in results},
             "errors": errors, "excluded": excluded}

        def withdraw_prediction():
            empty_strategy = {"version": 1, "mode": mode, "steps": []}
            empty_strategy["id"] = digest(empty_strategy)
            result.update(status="fallback", decision_id=None, algorithms=[], results=[], scores=[], ranking=[],
                          model_versions={}, score_kind="unavailable",
                          strategy={**result["strategy"], **empty_strategy},
                          duration_ms=_recorded_duration_ms(started),
                          reason="The intelligence request reached its configured local time budget.",
                          summary="The intelligence request exceeded its time budget; existing audit checks remain in force.")

        if time.monotonic() >= deadline:
            withdraw_prediction()
            receipt.update(summary=result["summary"], algorithm_ids=[], model_versions={}, status="fallback",
                           duration_ms=result["duration_ms"], output_sha256=digest([]),
                           strategy=result["strategy"], ranking=[], algorithm_rankings={})
        # A logical request can be retried after a crash. Its actual execution
        # receipt binds all outputs (including stochastic labels/order), so no
        # returned prediction can inherit a prior execution's provenance.
        identity = digest([scope["key"], capability, receipt])
        result["decision_id"] = self.store.add_event(scope["key"], "decision", capability, receipt, identity=identity)
        if time.monotonic() >= deadline:
            # Persistence can finish after timely computation. Keep that actual
            # content-addressed execution history, but expose no prediction or
            # decision ID for delivery/attribution. An execution receipt alone
            # does not establish that its prediction was delivered or used.
            withdraw_prediction()
        return result


    @staticmethod
    def _ranking_receipt(result):
        ids, output = result["item_ids"], result["output"]
        scores = output.get("scores", [])
        if len(scores) != len(ids):
            return {"ranking": [], "labels": {}}
        order = sorted(range(len(scores)), key=lambda index: (-scores[index] if output.get("higher_is_better", True) else scores[index], index))
        labels = output.get("labels", [])
        return {"ranking": [ids[index] for index in order],
                "labels": dict(zip(ids, labels)) if len(labels) == len(ids) else {}}

    def attribute_outcome(self, decision_id, *, company, run_id, task_id, used_candidate_ids,
                          evidence_ids, excluded_candidate_ids=(), config=None):
        """Called only after independent task and publication verification.

        Source use measures where the actually used candidates appeared in each
        algorithm's ranking. An unrelated successful task gives no credit.
        Explicit verified exclusions permit stronger pairwise comparisons;
        merely unused candidates never acquire negative financial labels.
        """
        scope = self.store.scope(company, config or self.store.config())["key"]
        decision = self.store.event(scope, decision_id)
        if decision["kind"] != "decision" or decision.get("run_id") != run_id or not run_id or not task_id:
            raise ValueError("An attributed result must match the decision's audit and an actual verified task.")
        if not evidence_ids:
            raise ValueError("An attributed outcome needs independently verified evidence identities.")
        known = set(decision.get("candidate_evidence", {}))
        used, excluded = set(map(str, used_candidate_ids)), set(map(str, excluded_candidate_ids))
        if (used | excluded) - known or used & excluded:
            raise ValueError("Outcome candidates must belong to this exact decision and cannot be both used and excluded.")
        if not used:
            return {"status": "unattributed", "reason": "no_verified_candidate_contribution"}
        def measure(ranking):
            positions = {identity: index for index, identity in enumerate(ranking)}
            comparable = [(left, right) for left in used for right in excluded if left in positions and right in positions]
            if comparable:
                return sum(positions[left] < positions[right] for left, right in comparable) / len(comparable)
            retained = [identity for identity in used if identity in positions]
            if not retained:
                return None
            return sum(1 / math.log2(positions[identity] + 2) for identity in retained) / len(retained)
        algorithm_rewards = {identity: value for identity, receipt in decision.get("algorithm_rankings", {}).items()
                             if (value := measure(receipt.get("ranking", []))) is not None}
        reward = measure(decision.get("ranking", []))
        if reward is None or not algorithm_rewards:
            return {"status": "unattributed", "reason": "no_candidate_aligned_prediction"}
        source = "verified_pairwise_order" if excluded else "verified_candidate_use"
        return self.strategies.observe(scope, decision["capability"], decision, reward,
            algorithm_rewards=algorithm_rewards, receipt=["verified-task", run_id, task_id, sorted(used), sorted(excluded)],
            source=source, evidence_ids=evidence_ids)
