"""One mode-independent ALIA cognitive facade over AICL's admitted evidence.

Public requests return guidance or run bounded model experiments. Trusted engine
hooks capture actual input structures; clients cannot upload claims of verified
knowledge, financial answers, source authority or experiment safety.
"""
from __future__ import annotations

import copy
import json
import math
import re

from ..algorithms.optimization import ActiveLearning
from ..behavioral import ACTIONS, PAGES
from ..contracts import CAPABILITIES
from ..resources import resources
from ..runtime import LearningInterrupted
from ..store import canonical, clean, digest, normalized, now
from .automl import AutoML
from .bootstrap import BootstrapManager, row_features, workflow_prior
from .knowledge_graph import KnowledgeGraph, fingerprint
from .optimization import OperationalOptimization, resource_proposal, schedule_proposal


COGNITIVE_VERSION = 1
MODES = {"deterministic", "hybrid", "agentic"}


class CognitiveIntelligence:
    def __init__(self, service):
        self.service, self.store = service, service.store
        self.graph = KnowledgeGraph(self.store, evidence_allowed=self._evidence_allowed)
        self.bootstrap_manager = BootstrapManager(service)
        self.automl = AutoML(service)
        self.operations = OperationalOptimization(service)
        with self.store.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS alia_cognitive_epochs(scope TEXT PRIMARY KEY,epoch INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS alia_contexts(scope TEXT PRIMARY KEY,version INTEGER NOT NULL,
                    created_at TEXT NOT NULL,payload TEXT NOT NULL);
            """)

    def _evidence_allowed(self, evidence, scope):
        config = self.service.config()
        if any(value.startswith("behavior:") for value in evidence) and not (config["behavior_enabled"] and config["behavior_personalization"]):
            return False
        return self.service._memory_evidence_valid(evidence, scope)

    def _context(self, params):
        if not isinstance(params, dict):
            raise ValueError("ALIA requests must be JSON objects.")
        clean(params, limit=256 * 1024)
        if any(key in params for key in ("inventory", "template", "feedback", "verified", "evidence", "safety_passed", "model_state")):
            raise ValueError("ALIA public requests cannot assert trusted snapshots, model state or verified evidence.")
        mode = params.get("execution_mode", "deterministic")
        if mode not in MODES:
            raise ValueError("Choose deterministic, hybrid or agentic execution.")
        branch = normalized(params.get("branch", ""))
        scope = self.store.scope(params.get("company", ""), branch=branch)
        if params.get("expected_scope") is not None and params["expected_scope"] != scope["key"]:
            raise ValueError("The intelligence workspace changed. Reload the current scope before continuing.")
        with self.store.db() as db:
            row = db.execute("SELECT epoch FROM alia_cognitive_epochs WHERE scope=?", (scope["key"],)).fetchone()
        epoch = row[0] if row else 0
        if params.get("expected_epoch") is not None and params["expected_epoch"] != epoch:
            raise ValueError("The intelligence evidence generation changed. Reload before continuing.")
        return scope, branch, mode, epoch

    def _current(self, scope, epoch):
        with self.store.db() as db:
            present = {row[0]: row[1] for row in db.execute("SELECT key,value FROM meta WHERE key IN ('config','installation')")}
            row = db.execute("SELECT epoch FROM alia_cognitive_epochs WHERE scope=?", (scope["key"],)).fetchone()
        config = json.loads(present["config"])
        return (present["installation"] == scope["installation"] and
                all(normalized(config[key]) == scope[key] for key in ("organization_id", "user_id")) and
                (row[0] if row else 0) == epoch)

    def _read_context(self, scope):
        with self.store.db() as db:
            row = db.execute("SELECT version,payload FROM alia_contexts WHERE scope=?", (scope,)).fetchone()
        return json.loads(row["payload"]) if row and row["version"] == COGNITIVE_VERSION else {}

    def _samples(self, scope):
        config = self.service.config()
        samples = []
        for capability in self.store.capabilities_with_feedback(scope["key"]):
            for sample in self.store.samples(scope["key"], capability):
                if sample.get("source") == "implicit_preference" and not (config["behavior_enabled"] and config["behavior_personalization"]):
                    continue
                if self.service._memory_evidence_valid(sample.get("evidence_ids", []), scope):
                    samples.append({**sample, "capability": capability})
        return samples[-min(16384, config["max_training_samples"] * config["max_algorithms"]):]

    def capture(self, *, company="", branch="", inventory=None, template=None, execution_mode="deterministic", expected_scope=None):
        """Trusted hook after the audit engine has captured and hashed its inputs."""
        scope, branch, mode, epoch = self._context({"company": company, "branch": branch,
            "execution_mode": execution_mode, "expected_scope": expected_scope})
        config = self.service.config()
        if not config["enabled"]:
            return {"status": "disabled"}
        maximum = min(4096, config["source_index_max_items"])
        source = None
        if inventory is not None:
            fingerprint(inventory.get("sha256"), "Source inventory")
            # Retain structure, never row-store handles or transaction values.
            source = {"root": str(inventory.get("root", "")), "sha256": inventory["sha256"],
                      "index_version": inventory.get("index_version"),
                      "files": [{key: row.get(key) for key in ("path", "sha256", "status")} for row in inventory.get("files", [])[:maximum]],
                      "tables": [{key: row.get(key) for key in ("id", "path", "sheet", "sha256", "columns", "row_count", "index_version", "metadata")}
                                 for row in inventory.get("tables", [])[:maximum]],
                      "errors": [{"status": "unresolved_source"}] if inventory.get("errors") else [],
                      "bounded": len(inventory.get("tables", [])) > maximum or len(inventory.get("files", [])) > maximum}
        target, observations = None, []
        if template is not None:
            fingerprint(template.get("sha256"), "Template")
            target = {"path": str(template.get("path", "")), "sha256": template["sha256"], "sheets": []}
            for sheet in template.get("sheets", [])[:maximum]:
                cells = sheet.get("cells", [])
                rows = {}
                for cell in cells[:maximum]:
                    match = re.fullmatch(r"[A-Z]+([1-9][0-9]*)", str(cell.get("address", "")))
                    if match:
                        rows.setdefault(int(match[1]), []).append(cell)
                width = max((len(row) for row in rows.values()), default=1)
                for position, row in sorted(rows.items()):
                    if len(observations) >= config["max_items"]:
                        break
                    observations.append({"id": digest([sheet.get("name"), position]), "features": row_features(row, width=width),
                                         "sheet": sheet.get("name"), "row": position})
                target["sheets"].append({"name": sheet.get("name"), "cells": [
                    {"address": cell.get("address"), "value": cell["value"][:4096], "formula": bool(cell.get("formula"))}
                    for cell in cells[:maximum] if isinstance(cell.get("value"), str) and cell["value"].strip()]})
        value = clean({"source": source, "template": target, "structural_observations": observations,
                       "execution_mode": mode, "branch": branch,
                       "source_hash": source.get("sha256") if source else None,
                       "template_hash": target.get("sha256") if target else None}, limit=2 * 1024 * 1024)
        with self.service.lock:
            if not self._current(scope, epoch) or not self.service.config()["enabled"]:
                return {"status": "cancelled", "reason": "scope_or_permission_changed"}
            graph = self.graph.refresh(scope, branch=branch, inventory=source, template=target,
                                       feedback=self._samples(scope), maximum=min(16384, config["max_items"] * 16))
            with self.store.db() as db:
                db.execute("INSERT OR REPLACE INTO alia_contexts VALUES(?,?,?,?)", (scope["key"], COGNITIVE_VERSION, now(), canonical(value)))
        return {"status": "captured", "scope": scope["key"], "branch": branch, "execution_mode": mode, "graph": graph,
                "discovery": self.bootstrap_manager.discover(inventory=source, template=target),
                "incremental": self.operations.incremental_plan(scope["key"], source) if source else None,
                "financial_authority": False}

    def bootstrap(self, params):
        scope, branch, mode, epoch = self._context(params)
        if not self.service.config()["enabled"]:
            return {"status": "disabled", "scope": scope["key"]}
        context = self._read_context(scope["key"])
        result = self.bootstrap_manager.status()
        result.update(scope=scope["key"], branch=branch, execution_mode=mode, epoch=epoch,
                      discovery=self.bootstrap_manager.discover(inventory=context.get("source"), template=context.get("template"), query=params.get("query", "")))
        if context.get("structural_observations"):
            result["structure"] = self.bootstrap_manager.classify_structure(context["structural_observations"])
        if not self._current(scope, epoch) or not self.service.config()["enabled"]:
            return {"status": "cancelled", "reason": "scope_or_permission_changed"}
        return result

    def knowledge(self, params):
        scope, branch, mode, epoch = self._context(params)
        if not self.service.config()["enabled"]:
            return {"status": "disabled", "nodes": [], "edges": []}
        context = self._read_context(scope["key"])
        result = {**self.graph.query(scope, branch=branch, query=params.get("query", ""), node_ids=params.get("node_ids", []),
                source_hash=params.get("source_hash", context.get("source_hash")),
                template_hash=params.get("template_hash", context.get("template_hash")),
                limit=params.get("limit", 32), depth=params.get("depth", 2)), "execution_mode": mode}
        if not self._current(scope, epoch) or not self.service.config()["enabled"]:
            return {"status": "cancelled", "nodes": [], "edges": []}
        return result

    def optimize(self, params, *, cancelled=None):
        scope, branch, mode, epoch = self._context(params)
        capability = params.get("capability")
        if capability not in CAPABILITIES:
            raise ValueError("Choose an installed intelligence capability to optimize.")
        if capability == "strategy_selection":
            self.observe_strategies(params, cancelled=cancelled)
        return self.automl.optimize(scope, capability, company=params.get("company", ""), branch=branch,
            method=params.get("method", "successive_halving"), algorithm_ids=params.get("algorithm_ids"),
            target_kind=params.get("target_kind"), trial_limit=params.get("trial_limit"), cancelled=cancelled,
            current=lambda: self._current(scope, epoch), execution_mode=mode, basis_model_id=params.get("basis_model_id"))

    def observe_strategies(self, params, *, cancelled=None):
        """Transfer actual per-algorithm attribution into a scoped task portfolio."""
        scope, branch, _, epoch = self._context(params)
        config = self.service.config()
        if not config["enabled"] or not config["auto_learn"] or not config["strategy_learning"]:
            return {"status": "disabled", "feedback_count": 0}
        with self.store.db() as db:
            rows = db.execute("SELECT o.id,o.payload,r.payload_sha256 FROM strategy_observations o "
                              "JOIN strategy_receipts r ON o.id=r.id AND o.scope=r.scope "
                              "WHERE o.scope=? ORDER BY o.created DESC LIMIT ?", (scope["key"], config["max_training_samples"])).fetchall()
        count = 0
        for row in reversed(rows):
            if cancelled is not None and cancelled():
                return {"status": "cancelled", "feedback_count": count}
            value = json.loads(row["payload"])
            if digest(value) != row["payload_sha256"] or value.get("source") not in {
                    "verified_candidate_use", "verified_pairwise_order", "explicit_user_usefulness"}:
                continue
            if not self._evidence_allowed(value.get("evidence_ids", []), scope):
                continue
            try:
                decision = self.store.event(scope["key"], value["decision_id"])
            except ValueError:
                continue
            group = decision.get("run_id") or "explicit-choice:" + decision["id"]
            for algorithm_id, utility in value.get("algorithm_rewards", {}).items():
                if algorithm_id not in decision.get("algorithm_ids", []):
                    continue
                if not self._current(scope, epoch) or cancelled is not None and cancelled():
                    return {"status": "cancelled", "feedback_count": count}
                result = self.service.record_feedback("strategy_selection", {"algorithm_id": algorithm_id, **value.get("context", {})}, utility,
                    company=params.get("company", ""), branch=branch, run_id=group,
                    evidence_ids=value["evidence_ids"], source="observed_operation", feedback_id="alia-portfolio:" + row["id"] + ":" + algorithm_id,
                    metadata={"branch": branch, "algorithm_ids": [algorithm_id], "label_meaning": "measured_attributed_algorithm_utility",
                              "financial_correctness_claim": False}, auto_train=False)
                count += result.get("status") == "recorded"
        if count and self._current(scope, epoch) and not (cancelled is not None and cancelled()):
            self.store.enqueue_training(params.get("company", ""), "strategy_selection", config={**config, "_scope_branch": branch})
            self.service.background.wake()
        return {"status": "recorded" if count else "unchanged", "feedback_count": count}

    def observe_behavior(self, params, *, cancelled=None):
        scope, branch, _, epoch = self._context(params)
        config = self.service.config()
        if not all(config[key] for key in ("enabled", "auto_learn", "behavior_enabled", "behavior_personalization")):
            return {"status": "disabled", "feedback_count": 0}
        records = list(reversed(self.store.events(scope["key"], 128, "behavior")))
        count = 0
        for event in records:
            if cancelled is not None and cancelled():
                return {"status": "cancelled", "feedback_count": count}
            if event.get("kind") != "navigation" or event.get("previous_page") not in PAGES or event.get("page") not in PAGES:
                continue
            previous, following = "navigate_" + event["previous_page"], "navigate_" + event["page"]
            if following not in ACTIONS or previous not in ACTIONS or following == previous:
                continue
            if not self._current(scope, epoch) or cancelled is not None and cancelled():
                return {"status": "cancelled", "feedback_count": count}
            result = self.service.record_feedback("workflow_prediction", {"previous_action": previous, "page": event["previous_page"]},
                following, company=params.get("company", ""), branch=branch,
                run_id="behavior-session:" + event["session_id"], evidence_ids=[event["id"]],
                source="implicit_preference", feedback_id="alia-workflow:" + event["id"],
                metadata={"branch": branch, "label_meaning": "observed_navigation_transition", "financial_correctness_claim": False},
                auto_train=False)
            count += result.get("status") == "recorded"
        if count and self._current(scope, epoch) and not (cancelled is not None and cancelled()):
            queued = self.store.enqueue_training(params.get("company", ""), "workflow_prediction", config={**config, "_scope_branch": branch})
            self.service.background.wake()
        else:
            queued = None
        return {"status": "recorded" if count else "unchanged", "feedback_count": count, "training": queued}

    def recommend(self, params):
        scope, branch, mode, epoch = self._context(params)
        page = params.get("page")
        if page not in PAGES:
            raise ValueError("Choose a known app page for workflow guidance.")
        actions = params.get("actions", [])
        prior = workflow_prior(page, actions)
        result = {"status": "available", "scope": scope["key"], "branch": branch, "execution_mode": mode, **prior}
        config = self.service.config()
        if not config["enabled"]:
            return {**result, "status": "disabled", "ranking": [row["id"] if isinstance(row, dict) else row for row in actions]}
        if not config["behavior_enabled"] or not config["behavior_personalization"]:
            return result
        self.observe_behavior(params)
        previous = params.get("previous_action", "navigate_" + page)
        if previous not in ACTIONS:
            raise ValueError("The previous workflow action must be a known app action.")
        if not self._current(scope, epoch):
            return {"status": "cancelled", "ranking": [], "actions_performed": 0}
        decision = self.service.request("workflow_prediction", {"items": [{"id": "next_action", "features": {"previous_action": previous, "page": page}}]},
                                        company=params.get("company", ""), branch=branch)
        for measured in decision.get("results", []):
            if measured.get("algorithm_id") != "markov_workflow" or not measured.get("model_id"):
                continue
            details = measured["output"].get("details", {})
            probabilities = details.get("class_scores", [])
            if not probabilities:
                continue
            scores = dict(zip(details["classes"], probabilities[0]))
            ordered = sorted(prior["ranking"], key=lambda action: (-scores.get(action, 0.), prior["ranking"].index(action)))
            result.update(ranking=ordered, basis="evaluated_markov_workflow", learned=True,
                          model_id=measured["model_id"], decision_id=decision.get("decision_id"),
                          transition_support=(details.get("transition_support") or [0])[0],
                          probabilities={action: scores.get(action, 0.) for action in ordered})
            break
        present = self.service.config()
        if not self._current(scope, epoch) or not present["enabled"]:
            return {"status": "cancelled", "ranking": [], "actions_performed": 0}
        if not present["behavior_enabled"] or not present["behavior_personalization"]:
            return {"status": "available", "scope": scope["key"], "branch": branch, "execution_mode": mode, **prior}
        return result

    def active_learning(self, params):
        scope, branch, mode, _ = self._context(params)
        if not self.service.config()["enabled"]:
            return {"status": "disabled", "questions": []}
        context = self._read_context(scope["key"])
        observations = context.get("structural_observations", [])
        if not observations:
            return {"status": "insufficient_data", "questions": [], "labels_created": 0}
        predictions = self.bootstrap_manager.classify_structure(observations)
        probabilities = predictions.get("details", {}).get("class_scores")
        if not probabilities:
            return {"status": "insufficient_data", "questions": [], "labels_created": 0}
        entropy = ActiveLearning().run({"probabilities": probabilities})["scores"]
        maximum = params.get("limit", 5)
        if type(maximum) is not int or not 1 <= maximum <= 32:
            raise ValueError("Active learning needs a bounded question limit.")
        order = sorted(range(len(observations)), key=lambda index: (-entropy[index], observations[index]["id"]))[:maximum]
        return {"status": "available", "scope": scope["key"], "branch": branch, "execution_mode": mode,
                "questions": [{"id": observations[index]["id"], "sheet": observations[index].get("sheet"),
                               "row": observations[index].get("row"), "uncertainty": entropy[index],
                               "question": "Confirm this row's structural role before using it as a heading or instruction."} for index in order],
                "labels_created": 0, "uncertainty_kind": "uncalibrated_structural_predictive_entropy",
                "financial_authority": False}

    def snapshot(self, params):
        scope, branch, mode, epoch = self._context(params)
        context = self._read_context(scope["key"])
        models = [model for model in self.store.champions(scope["key"]) if self.service._model_allowed(model)]
        return {"version": COGNITIVE_VERSION, "scope": scope["key"], "branch": branch, "epoch": epoch,
                "execution_mode": mode, "source_hash": context.get("source_hash"), "template_hash": context.get("template_hash"),
                "model_ids": [model["id"] for model in models], "financial_authority": False}

    def invalidate(self, scope, evidence_ids):
        with self.store.db() as db:
            db.execute("INSERT INTO alia_cognitive_epochs VALUES(?,1) ON CONFLICT(scope) DO UPDATE SET epoch=epoch+1", (scope,))
            # A captured view can contain revoked structure. Discard its derived
            # convenience copy while retaining independent audit files.
            db.execute("DELETE FROM alia_contexts WHERE scope=?", (scope,))
        return {**self.graph.invalidate(scope, evidence_ids), **self.automl.invalidate(scope, evidence_ids)}

    def revoke_behavior(self, scope):
        with self.store.db() as db:
            evidence = {row[0] for row in db.execute("SELECT id FROM behavior_receipts WHERE scope=?", (scope,))}
            evidence.update(row[0] for row in db.execute("SELECT evidence_id FROM alia_graph_lineage WHERE scope=? AND evidence_id LIKE 'behavior:%'", (scope,)))
            for row in db.execute("SELECT payload FROM alia_experiments WHERE scope=?", (scope,)):
                evidence.update(value for value in json.loads(row[0]).get("evidence_ids", []) if value.startswith("behavior:"))
            db.execute("INSERT INTO alia_cognitive_epochs VALUES(?,1) ON CONFLICT(scope) DO UPDATE SET epoch=epoch+1", (scope,))
        return {**self.graph.invalidate(scope, evidence), **self.automl.invalidate(scope, evidence)}

    def forget(self, scope):
        with self.store.db() as db:
            db.execute("INSERT INTO alia_cognitive_epochs VALUES(?,1) ON CONFLICT(scope) DO UPDATE SET epoch=epoch+1", (scope,))
            db.execute("DELETE FROM alia_contexts WHERE scope=?", (scope,))
        self.graph.forget(scope)
        self.automl.forget(scope)
        return {"status": "forgotten"}

    def dispatch(self, method, params):
        suffix = method.removeprefix("intelligence.alia.")
        direct = {"bootstrap": self.bootstrap, "knowledge": self.knowledge, "optimize": self.optimize,
                  "recommendations": self.recommend, "active_learning": self.active_learning, "snapshot": self.snapshot}
        if suffix in direct:
            return direct[suffix](params)
        scope, branch, mode, epoch = self._context(params)
        if suffix == "status":
            history = self.automl.history(scope["key"], 10)
            return {"status": "available" if self.service.config()["enabled"] else "disabled", "snapshot": self.snapshot(params),
                    "experiments": [{key: value.get(key) for key in ("experiment_id", "status", "capability", "method", "duration_ms")} for value in history],
                    "bootstrap": self.bootstrap_manager.status(), "provider_calls": 0}
        if suffix == "experiments":
            return {"status": "available", "experiments": self.automl.history(scope["key"], params.get("limit", 20))}
        if suffix == "transfer":
            return self.optimize({**params, "algorithm_ids": ["few_shot_prototypes"]})
        if suffix == "cache":
            return self.operations.cache_plan(scope["key"], pinned_ids=params.get("pinned_ids", []))
        if suffix == "source_plan":
            context = self._read_context(scope["key"])
            return self.operations.incremental_plan(scope["key"], context["source"]) if context.get("source") else {"status": "insufficient_data", "refresh": []}
        if suffix == "resources":
            config = self.service.config()
            return resource_proposal(config, resources(config), operations=self.operations.measured_operations(scope["key"]))
        if suffix == "asset.evaluate":
            result = self.bootstrap_manager.evaluate_local_asset(scope, params.get("algorithm_id"),
                cancelled=lambda: not self._current(scope, epoch) or not self.service.config()["enabled"])
            # Application routes this explicit mutation through its existing
            # maintenance lease. Re-evaluation can qualify previously admitted
            # data without fetching the same archive again.
            if result.get("status") == "evaluated":
                with self.service.lock:
                    config = self.service.config()
                    if not self._current(scope, epoch) or not config["enabled"]:
                        raise LearningInterrupted("The asset evaluation scope or permission changed before admission.")
                    assets = copy.deepcopy(config["local_assets"])
                    asset = assets.get(params.get("algorithm_id"), {})
                    if asset.get("archive_sha256") and asset.get("sha256") == result["asset_sha256"]:
                        asset["functional_evaluation"] = copy.deepcopy(result)
                        self.store.configure({"local_assets": assets})
            return result
        raise ValueError("Unknown ALIA cognitive request.")
