"""Day-one structural priors and checked optional local semantic assets.

Bundled priors come from an authored synthetic structural corpus. They provide
useful candidate discovery without claiming real-world pretraining or semantic
authority. Synthetic examples never enter a company's verified feedback store.
"""
from __future__ import annotations

import copy
import math
import random
import time
from functools import lru_cache

from ..algorithms.advanced import FewShotPrototype
from ..algorithms.retrieval import Retrieval
from ..behavioral import ACTIONS
from ..runtime import LearningInterrupted
from ..store import digest


BOOTSTRAP_VERSION = 1


def structural_examples(seed, groups=12):
    """Independent generated layouts, with no business names or thresholds."""
    rng = random.Random(seed)
    anchors = {"text_heading_candidate": (.02, .94, .01, .85, .12),
               "numeric_record_candidate": (.78, .18, .01, .90, .10),
               "formula_region_candidate": (.08, .10, .78, .85, .09),
               "instruction_text_candidate": (.01, .93, .01, .24, .90)}
    fields = ("numeric_fraction", "text_fraction", "formula_fraction", "occupied_fraction", "relative_text_length")
    return [{"id": digest([seed, group, label]), "x": {field: max(0., min(1., value + rng.uniform(-.06, .06)))
                                                        for field, value in zip(fields, anchor)},
             "y": label, "group": "authored-layout-" + str(seed) + "-" + str(group)}
            for group in range(groups) for label, anchor in anchors.items()]


@lru_cache(maxsize=1)
def _bundled_prior():
    training = structural_examples(601, 12)
    holdout = structural_examples(947, 8)
    adapter = FewShotPrototype()
    parameters = {"temperature": .25, "shrinkage": .25}
    model = adapter.fit(training, config=parameters)
    output = adapter.run({"items": [{"features": row["x"]} for row in holdout]}, state=model, config=parameters)
    correct = sum(label == row["y"] for label, row in zip(output["labels"], holdout))
    receipt = {"version": BOOTSTRAP_VERSION, "id": "bundled-structural-prior-v1", "kind": "synthetic_general_prior",
               "algorithm_id": adapter.spec.id, "model_sha256": digest(model), "parameters": parameters,
               "training_sha256": digest(training), "evaluation_sha256": digest(holdout),
               "training_groups": 12, "holdout_groups": 8, "evaluated_items": len(holdout),
               "correct": correct, "accuracy": correct / len(holdout), "accepted": correct == len(holdout),
               "provenance": {"origin": "Project-authored structural_examples generator", "version": 1,
                              "client_data": False, "third_party_weights": False,
                              "licence": "Bundled project-authored data; no external model licence is implied."},
               "real_world_semantic_pretraining": False, "financial_validation": False,
               "limitations": ["Measured on independent synthetic structural layouts only.",
                               "Headings, ownership and instruction meaning remain unresolved until checked.",
                               "No user preferences are known before authorized observations."]}
    return model, receipt


WORKFLOW_PRIORS = {
    "audit": ("audit_resume", "audit_start", "navigate_audit_memory"),
    "reports": ("report_open", "correction_review", "acceptance_compare"),
    "history": ("history_review", "audit_resume"),
    "providers": ("models_test", "models_capabilities", "models_catalog"),
    "local_models": ("models_local_start", "models_local_use"),
    "runtime": ("settings_save",), "audit_memory": ("memory_import_history", "memory_approve"),
    "updates": ("updates_check",), "diagnostics": ("diagnostics_export",),
}


def workflow_prior(page, actions):
    """Authored ordering of already offered actions; never executes a choice."""
    identifiers = [row["id"] if isinstance(row, dict) else row for row in actions]
    if not 1 <= len(identifiers) <= 32 or len(set(identifiers)) != len(identifiers) or any(value not in ACTIONS for value in identifiers):
        raise ValueError("Workflow suggestions require unique, currently offered app actions.")
    priority = WORKFLOW_PRIORS.get(page, ())
    ranking = [identity for identity in priority if identity in identifiers]
    ranking.extend(identity for identity in identifiers if identity not in ranking)
    return {"ranking": ranking, "basis": "authored_general_workflow_prior", "learned": False,
            "actions_performed": 0, "settings_changed": False,
            "limitations": "This general starting order is not a prediction of this user's preference."}


def row_features(cells, *, width=None):
    """Feature-only transfer from observed cells; no amounts leave this helper."""
    occupied = [cell for cell in cells if cell.get("value") not in (None, "") or cell.get("formula")]
    count = max(1, len(occupied))
    numeric = text = formulas = length = 0
    for cell in occupied:
        value = cell.get("value")
        if cell.get("formula"):
            formulas += 1
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            numeric += int(math.isfinite(value))
        elif isinstance(value, str):
            text += 1
            length += len(value)
    return {"numeric_fraction": numeric / count, "text_fraction": text / count, "formula_fraction": formulas / count,
            "occupied_fraction": min(1., len(occupied) / max(1, width or len(cells))),
            "relative_text_length": min(1., length / max(1, text) / 160.)}


class BootstrapManager:
    def __init__(self, service):
        self.service = service

    def _readiness(self, adapter, parameters):
        inspect = getattr(self.service.executor, "asset_readiness", None)
        return inspect(adapter, parameters) if callable(inspect) else {
            "state": "not_established", "warm": False, "observed_cold_ms": None}

    def status(self, *, config=None):
        config = config or self.service.config()
        _, receipt = _bundled_prior()
        assets = []
        for descriptor in self.service.registry.catalogue(config):
            if descriptor["id"] not in {"sentence_transformer", "cross_encoder", "sequence_classifier", "named_entity_recognition"}:
                continue
            asset = config.get("local_assets", {}).get(descriptor["id"], {})
            source = asset.get("provenance", {})
            source = source if isinstance(source, dict) else {}
            assets.append({"algorithm_id": descriptor["id"], "available": descriptor["available"],
                           "reason": descriptor["reason"], "asset_sha256": asset.get("sha256"),
                           "declared_source": str(source.get("source", ""))[:1024],
                           "declared_licence": str(source.get("licence", ""))[:256],
                           "provenance_complete": bool(source.get("source") and source.get("licence") and asset.get("sha256")),
                           "functional_evaluation": copy.deepcopy(asset.get("functional_evaluation", {"status": "not_established"})),
                           "runtime_readiness": self._readiness(self.service.registry.get(descriptor["id"]),
                               self.service.registry.parameters(descriptor["id"], config)),
                           "evaluation_status": "not_established_for_current_task",
                           "automatically_downloaded": asset.get("provisioned_by") == "authorized_background"})
        return {"status": "ready" if receipt["accepted"] else "unavailable", "version": BOOTSTRAP_VERSION,
                "general_priors": [copy.deepcopy(receipt)], "optional_semantic_assets": assets,
                "personalization": "requires_authorized_user_observations", "provider_calls": 0,
                "summary": "Bundled local methods and an evaluated structural prior are available immediately; optional semantic assets remain explicitly qualified."}

    def classify_structure(self, observations):
        if not isinstance(observations, list) or len(observations) > self.service.config()["max_items"]:
            raise ValueError("The structural bootstrap item budget was exceeded.")
        model, receipt = _bundled_prior()
        if not receipt["accepted"]:
            return {"status": "unavailable", "scores": [], "reason": "The bundled prior failed its independent structural check."}
        output = FewShotPrototype().run({"items": observations}, state=model, config=receipt["parameters"])
        return {**output, "model_sha256": receipt["model_sha256"], "evidence_status": "candidate_only",
                "interpretation_verified": False, "training_source": "synthetic_general_prior"}

    def discover(self, *, inventory=None, template=None, query=""):
        config = self.service.config()
        maximum = config["max_items"]
        candidates = []
        for table in (inventory or {}).get("tables", [])[:maximum]:
            columns = [str(column.get("name", "")) if isinstance(column, dict) else str(column) for column in table.get("columns", [])]
            candidates.append({"id": str(table.get("id", "")), "text": " ".join([str(table.get("sheet", "")), *columns])[:config["max_text_chars"]],
                               "source_sha256": (inventory or {}).get("sha256"), "kind": "source_schema", "columns": columns[:256]})
        requirements = []
        for sheet in (template or {}).get("sheets", []):
            for cell in sheet.get("cells", []):
                if len(requirements) >= maximum:
                    break
                if isinstance(cell.get("value"), str) and cell["value"].strip() and not cell.get("formula"):
                    requirements.append({"id": digest([sheet.get("name"), cell.get("address")]), "sheet": sheet.get("name"),
                                         "cell": cell.get("address"), "text": cell["value"][:config["max_text_chars"]],
                                         "interpretation": "unresolved", "template_sha256": (template or {}).get("sha256")})
        search = query[:4096] if isinstance(query, str) else ""
        if not search:
            search = " ".join(row["text"] for row in requirements[:8])[:4096]
        if candidates and search:
            ranked = Retrieval("bm25").run({"items": candidates, "query": search}, config=config)
            for row, score in zip(candidates, ranked["scores"]):
                row["lexical_score"] = score
            candidates.sort(key=lambda row: (-row["lexical_score"], row["id"]))
        return {"status": "available" if candidates or requirements else "insufficient_data", "source_candidates": candidates,
                "template_candidates": requirements, "method": "current_schema_bm25", "semantic_mapping_verified": False,
                "population_complete": False, "financial_authority": False,
                "summary": "Current structure supplies discovery candidates; financial execution still requires the complete inventory and checked bindings."}

    def evaluate_local_asset(self, scope, algorithm_id, *, cancelled=None, qualification_budget_ms=None):
        if algorithm_id not in {"sentence_transformer", "cross_encoder"}:
            raise ValueError("The bundled semantic smoke benchmark supports admitted retrieval encoders only.")
        if qualification_budget_ms is not None and (type(qualification_budget_ms) is not int or not 100 <= qualification_budget_ms <= 30000):
            raise ValueError("The trusted provisioning qualification budget must be bounded to thirty seconds.")
        started = time.monotonic()
        config = self.service.config()
        if not config["enabled"]:
            return {"status": "disabled"}
        asset = config.get("local_assets", {}).get(algorithm_id, {})
        provenance = asset.get("provenance", {})
        if not isinstance(provenance, dict) or not provenance.get("source") or not provenance.get("licence") or not asset.get("sha256"):
            return {"status": "missing_provenance", "algorithm_id": algorithm_id,
                    "summary": "Record the local asset's source, licence and fingerprint before calling it a bootstrap asset."}
        adapter = self.service.registry.get(algorithm_id)
        parameters = self.service.registry.parameters(algorithm_id, config)
        readiness_before = self._readiness(adapter, parameters)
        parameters["_asset_qualification"] = asset["sha256"]
        available = adapter.availability(parameters)
        if not available["available"]:
            return {"status": "unavailable", **available}
        # These authored probes establish a narrow local functional result.
        # They do not certify multilingual semantics or financial interpretation.
        probes = [("a summary covering fourteen days", "a fortnightly summary", "a computer graphics driver"),
                  ("the structure of a spreadsheet", "a table with named columns", "a recipe for baking bread"),
                  ("recover after an interrupted process", "resume saved work from a checkpoint", "choose a holiday destination")]
        outcomes, request_budgets, request_elapsed = [], [], []
        def interrupted():
            return bool(cancelled is not None and cancelled() or qualification_budget_ms is not None
                        and (time.monotonic() - started) * 1000 >= qualification_budget_ms)
        for query, matching, unrelated in probes:
            if qualification_budget_ms is None:
                budget = config["training_timeout_ms"]
            else:
                budget = qualification_budget_ms - int((time.monotonic() - started) * 1000)
                if budget <= 0:
                    raise TimeoutError("The model qualification reached its total thirty-second budget.")
            request_budgets.append(budget)
            request_started = time.monotonic()
            output = self.service.executor.execute(adapter, "run", {"query": query, "items": [
                {"id": "matching", "text": matching}, {"id": "unrelated", "text": unrelated}]},
                config=parameters, timeout_ms=budget, cancelled=interrupted)
            request_elapsed.append(round((time.monotonic() - request_started) * 1000, 3))
            scores = output.get("scores", [])
            outcomes.append(output.get("status") == "ok" and len(scores) == 2 and scores[0] > scores[1])
        receipt = {"algorithm_id": algorithm_id, "asset_sha256": asset["sha256"], "probe_sha256": digest(probes),
                   "correct": sum(outcomes), "probes": len(probes), "passed": all(outcomes),
                   "declared_provenance": provenance, "semantic_quality_established": False,
                   "benchmark_kind": "authored_local_retrieval_smoke_check", "financial_authority": False,
                   "qualification_budget_ms": qualification_budget_ms,
                   "request_budgets_ms": request_budgets, "request_elapsed_ms": request_elapsed,
                   "started_warm": readiness_before.get("warm", False),
                   "cold_start_ms": (readiness_before.get("observed_cold_ms") if readiness_before.get("warm")
                                     else request_elapsed[0]),
                   "elapsed_ms": round((time.monotonic() - started) * 1000, 3)}
        with self.service.lock:
            present = self.service.config()
            if (cancelled is not None and cancelled() or not present["enabled"]
                    or present.get("local_assets", {}).get(algorithm_id) != asset):
                raise LearningInterrupted("The local asset, scope or permission changed during evaluation.")
            self.service.store.add_event(scope["key"], "alia_asset_evaluation", "semantic_similarity", receipt)
        return {"status": "evaluated", **receipt}
