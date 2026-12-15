"""Application-facing learning lifecycle, privacy and observability."""
from __future__ import annotations

import copy
import json
import math
import re
import sqlite3
import threading
import uuid
from contextlib import closing
from pathlib import Path

from ..paths import within_protected_path
from ..config import atomic_json
from .contracts import CAPABILITIES
from .learning import LearningManager
from .orchestrator import Orchestrator, request_features
from .registry import AlgorithmRegistry
from .runtime import LocalExecutor
from .library_packs import LibraryPacks
from .store import LearningStore, FEATURE_VERSION, clean, digest, now, normalized, validate_config


class IntelligenceService:
    def __init__(self, data_dir, event=None, *, registry=None, executor=None):
        self.store = LearningStore(data_dir)
        self.library_packs = LibraryPacks(data_dir)
        self.registry = registry or AlgorithmRegistry(dependency_paths=self.library_packs.paths,
                                                      dependency_candidates=self.library_packs.candidate_paths)
        self.executor = executor or LocalExecutor(dependency_paths=self.library_packs.paths)
        self.event = event or (lambda value: None)
        self.lock = threading.RLock()
        self.orchestrator = Orchestrator(self.store, self.registry, self.executor, model_allowed=self._model_allowed)
        self.learner = LearningManager(self.store, self.registry, self.executor, model_allowed=self._model_allowed)
        from .behavioral import BehavioralLearning
        from .background import BackgroundLearning
        self.background = BackgroundLearning(self)
        self.behavior = BehavioralLearning(self)
        self._cognitive = None

    @property
    def cognitive(self):
        with self.lock:
            if self._cognitive is None:
                from .alia.cognitive import CognitiveIntelligence
                self._cognitive = CognitiveIntelligence(self)
            return self._cognitive

    def config(self):
        return self.store.config()

    def _memory_evidence_valid(self, evidence_ids, scope=None):
        identifiers = [value for value in evidence_ids if re.fullmatch(r"[a-f0-9]{32}", str(value))]
        if not identifiers:
            return True
        if isinstance(scope, str):
            with self.store.db() as db:
                row = db.execute("SELECT payload FROM scopes WHERE id=?", (scope,)).fetchone()
            if not row:
                return False
            scope = json.loads(row[0])
        scope = scope or self.store.scope()
        path = self.store.data_dir / "memory" / "memory.sqlite3"
        if not path.is_file() or path.is_symlink():
            return False
        try:
            with closing(sqlite3.connect("file:" + str(path) + "?mode=ro", uri=True, timeout=.5)) as db:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "memory_entries" not in tables:
                    return False
                for identity in identifiers:
                    owner = None
                    if "memory_entry_owners" in tables:
                        owner = db.execute("SELECT organization_id,user_id FROM memory_entry_owners WHERE entry_id=?", (identity,)).fetchone()
                    if tuple(owner or ("local", "local")) != (scope["organization_id"], scope["user_id"]):
                        return False
                    if "memory_intelligence_revocations" in tables and db.execute("SELECT 1 FROM memory_intelligence_revocations WHERE evidence_id=?", (identity,)).fetchone():
                        return False
                    row = db.execute("SELECT state,trust,scope,company,provenance FROM memory_entries WHERE id=?", (identity,)).fetchone()
                    if not row or row[0] != "active" or row[1] not in {"user_approved", "engine_verified"}:
                        return False
                    if row[2] == "company" and normalized(row[3]) != scope["company"]:
                        return False
                    provenance = json.loads(row[4])
                    if not isinstance(provenance, dict):
                        return False
                    if provenance.get("branch") and normalized(provenance["branch"]) != scope.get("branch", ""):
                        return False
        except (sqlite3.Error, ValueError, TypeError):
            return False
        return True

    def _model_allowed(self, model):
        config = self.config()
        if model.get("feature_version") != FEATURE_VERSION:
            return False
        if any(str(value).startswith("behavior:") for value in model.get("evidence_ids", [])) and (
                not config["behavior_enabled"] or not config["behavior_personalization"]):
            return False
        if model.get("metrics", {}).get("evaluation", {}).get("version") != 2:
            return False
        try:
            if model.get("implementation_version") != self.registry.get(model["algorithm_id"]).spec.implementation_version:
                return False
        except ValueError:
            return False
        return self._memory_evidence_valid(model.get("evidence_ids", []), model.get("scope"))

    def configure(self, updates):
        with self.lock:
            previous_assets = self.store.config()["local_assets"] if "local_assets" in updates else {}
            self.store.configure(updates)
            if previous_assets:
                from .algorithms.optional import discard_replaced_asset_caches
                discard_replaced_asset_caches(previous_assets, self.store.config()["local_assets"])
        self.background.wake()
        return self.status()

    def configure_reviewed_tuning(self, updates, *, expected):
        """Apply a reviewed scalar tuning change, preserving privacy and assets."""
        from .store import TUNING_CHOICES
        if not isinstance(updates, dict) or set(updates) - TUNING_CHOICES:
            raise ValueError("Use the dedicated editor for permissions, identities, or assets.")
        with self.lock:
            if "disabled_algorithms" in updates:
                from .algorithm_policy import validate_exclusions
                validate_exclusions(self.registry, updates["disabled_algorithms"], expected["disabled_algorithms"])
            configured = self.store.configure(updates, expected=expected)
        # Notification is advisory; the durable configuration is authoritative.
        try:
            self.background.wake()
        except (OSError, RuntimeError):
            pass
        return configured

    def start_background(self, *, active_audit=None):
        self.background.start(active_audit=active_audit)

    def notify_activity(self, idle_ms=None):
        self.background.notify_activity(idle_ms)

    def record_behavior(self, params):
        result = self.behavior.record(params)
        self._observe_workflow(params)
        return result

    def _observe_workflow(self, params):
        try:
            self.cognitive.observe_behavior(params)
        except Exception:
            # Recording an admitted interaction must survive a temporarily
            # unavailable optional model. The supervisor can catch up later.
            pass

    def pin(self, run_id, company="", *, branch=""):
        config = self.config()
        if run_id and re.fullmatch(r"[a-f0-9]{32}", str(run_id)):
            path = self.store.data_dir / "runs" / run_id / "run.json"
            if path.is_file():
                record = json.loads(path.read_text(encoding="utf-8"))
                if record.get("intelligence_contract") == 1:
                    config = record.get("intelligence_config", config)
                else:
                    config = {**config, "enabled": False}
                if record.get("execution_mode") == "deterministic":
                    # Preserve a stable inference backend for replay. Optional
                    # GPU admission can vary with present hardware headroom.
                    config = {**config, "neural_acceleration": False}
        if branch:
            config = {**config, "_scope_branch": branch}
        scope = self.store.scope(company, config)
        ids = {}
        for model in self.store.champions(scope["key"]):
            if self._model_allowed(model):
                ids.setdefault(model["capability"], []).append(model["id"])
        snapshot = {"version": 1, "feature_version": FEATURE_VERSION, "scope": scope,
                    "config": config, "model_ids": ids, "captured_at": now()}
        return self.store.pin(scope["key"], run_id, snapshot)

    def request(self, capability, payload, *, company="", run_id="", evidence_ids=(), request_id=None, snapshot=None, branch=""):
        try:
            if not self.config()["enabled"]:
                return {"status": "disabled", "decision_id": None, "algorithms": [], "results": [],
                        "scores": [], "ranking": [], "model_versions": {}, "duration_ms": 0.,
                        "summary": "Learning is paused by the current privacy setting."}
            if branch:
                if snapshot is None:
                    snapshot = self.pin(run_id, company, branch=branch)
                elif self.store.scope(company, snapshot["config"], branch=branch)["key"] != snapshot.get("scope", {}).get("key"):
                    raise ValueError("The learning snapshot belongs to another branch.")
            result = self.orchestrator.request(capability, payload, company=company, run_id=run_id,
                evidence_ids=evidence_ids, request_id=request_id, snapshot=snapshot)
            if result.get("status") == "executed":
                self.event({"event": "intelligence.decision", "run_id": run_id,
                            "data": {"capability": capability, **{k: result[k] for k in ("decision_id", "status", "algorithms", "summary", "duration_ms")}}})
            return result
        except Exception as exc:
            return {"status": "fallback", "decision_id": None, "algorithms": [], "results": [],
                    "scores": [], "ranking": [], "model_versions": {}, "duration_ms": 0.,
                    "summary": "The learning component is unavailable; existing audit checks remain in force.",
                    "reason": str(exc)[:1000]}

    def record_feedback(self, capability, features, label, *, company="", run_id="", evidence_ids=(),
                        source="verified_outcome", decision_id="", feedback_id=None, metadata=None, auto_train=True,
                        defer_training=False, branch=""):
        if capability not in CAPABILITIES:
            raise ValueError("Unknown learning feedback capability.")
        config = self.config()
        current_privacy = config
        if run_id and re.fullmatch(r"[a-f0-9]{32}", str(run_id)):
            path = self.store.data_dir / "runs" / run_id / "run.json"
            if path.exists():
                record = json.loads(path.read_text(encoding="utf-8"))
                if record.get("demonstration") or record.get("model_acceptance"):
                    return {"status": "excluded", "learned": False, "reason": "Demonstrations and model samples are not client training."}
                if record.get("intelligence_contract") == 1:
                    config = record.get("intelligence_config", config)
                else:
                    config = {**config, "organization_id": "local", "user_id": "local"}
        # A retained audit identity cannot revoke a present opt-out.
        if (not current_privacy["enabled"] or not config["enabled"]
                or (source != "approved_preference" and (not current_privacy["auto_learn"] or not config["auto_learn"]))):
            return {"status": "disabled", "learned": False}
        if source not in {"verified_outcome", "approved_preference", "implicit_preference", "observed_operation"}:
            raise ValueError("Only verified outcomes, approved preferences and observed operations can teach a model.")
        if source == "implicit_preference" and (capability not in {"personalization", "workflow_prediction"} or not current_privacy["behavior_enabled"]):
            raise ValueError("App interaction learning requires permission and can teach preferences only.")
        if branch:
            config = {**config, "_scope_branch": branch}
            metadata = {**(metadata or {}), "branch": branch}
        scope_value = self.store.scope(company, config)
        if not self._memory_evidence_valid(evidence_ids, scope_value):
            return {"status": "rejected", "learned": False, "reason": "The underlying memory evidence is no longer active and approved."}
        if isinstance(label, (dict, list)) or label is None:
            raise ValueError("A learning outcome must be a scalar label, not a financial answer object.")
        group = run_id or str((metadata or {}).get("group") or feedback_id or digest(evidence_ids))
        scope = scope_value["key"]
        identity = digest([scope, "feedback", feedback_id]) if feedback_id else digest([scope, capability, features, label, group, source, sorted(evidence_ids)])
        with self.lock:
            with self.store.db() as db:
                existing = db.execute("SELECT 1 FROM feedback_receipts WHERE id=?", (identity,)).fetchone()
            observations = [] if existing else self.learner.observe_before_learning(company, capability, features, label, evidence_ids, group, config=config, metadata=metadata)
            receipt = self.store.add_feedback(scope, capability, features, label, group=group, source=source,
                evidence_ids=evidence_ids, identity=identity, metadata=metadata)
            if receipt["inserted"]:
                self.store.add_event(scope, "feedback", capability,
                    {"summary": "Recorded " + source.replace("_", " ") + "; current financial evidence remains authoritative.",
                     "feedback_id": receipt["id"], "source": source, "group": group,
                     "evidence_ids": list(evidence_ids), "prequential": observations,
                     "algorithm_ids": [], "financial_answer_stored": False})
            if decision_id and receipt["inserted"]:
                self._reward_decision(scope, decision_id, float(label) if type(label) in {int, float, bool} and 0 <= float(label) <= 1 else 1.)
            trained = None
            if receipt["inserted"] and auto_train and config["auto_learn"] and current_privacy["auto_learn"]:
                if defer_training or self.background.running or re.fullmatch(r"[a-f0-9]{32}", str(run_id)):
                    trained = self.store.enqueue_training(company, capability, config=config)
                    self.background.wake()
                else:
                    # Preserve explicit/headless event-triggered use, but advance
                    # its cursor only after the fit completed, never on a claim.
                    target = self.store.claim_training(scope, capability,
                        minimum=config["min_training_samples"], step=max(4, config["min_training_samples"] // 2))
                    if target:
                        trained = self.learner.train(company, capability, config=config)
                        if trained.get("status") == "completed":
                            self.store.acknowledge_training(scope, capability, target)
            self.store.prune(scope, capability)
        return {"status": "recorded" if receipt["inserted"] else "already_recorded", "learned": receipt["valid"],
                "feedback_id": receipt["id"], "training": trained}

    def _reward_decision(self, scope, decision_id, score):
        decision = self.store.event(scope, decision_id)
        if decision["kind"] != "decision":
            raise ValueError("Choose an actual algorithm decision to score.")
        for algorithm_id in decision.get("algorithm_ids", []):
            self.store.observe_performance(scope, decision["capability"], algorithm_id,
                reward=score, context=decision.get("feature_summary", {}))
        self.orchestrator.strategies.observe(scope, decision["capability"], decision, score,
            algorithm_rewards={}, receipt=["explicit-usefulness", decision_id, score],
            source="explicit_user_usefulness", evidence_ids=[decision_id])

    def user_feedback(self, company, decision_id, score, reason=""):
        if type(score) not in {int, float} or not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("Usefulness must be a number from zero to one.")
        scope = self.store.scope(company)["key"]
        decision = self.store.event(scope, decision_id)
        identity = "user-decision:" + digest([scope, decision_id, score, reason])
        result = self.record_feedback("personalization", decision.get("feature_summary") or {"decision": 1}, score,
            company=company, run_id="preference:" + decision_id, evidence_ids=["decision:" + decision_id],
            source="approved_preference", feedback_id=identity,
            metadata={"reason": str(reason)[:2000], "label_meaning": "explicit_user_usefulness", "financial_correctness_claim": False})
        if result["status"] == "recorded":
            self._reward_decision(scope, decision_id, score)
        return {**result, "summary": "Your usefulness feedback now informs future algorithm choices in this scope."}

    def invalidate_evidence(self, evidence_ids, company=""):
        current = self.store.scope(company)
        scopes = [scope for scope in self.store.namespace_scopes(current)
                  if not company or scope.get("company") == current["company"]]
        results = [self.store.invalidate(scope["key"], evidence_ids) for scope in scopes]
        for scope in scopes:
            self.cognitive.invalidate(scope["key"], evidence_ids)
        return {"status": "invalidated", "feedback": sum(item["feedback"] for item in results),
                "models": [identity for item in results for identity in item["models"]],
                "strategy_observations": sum(item["strategy_observations"] for item in results),
                "performance_rewards_cleared": sum(item["performance_rewards_cleared"] for item in results)}

    def recommendations(self, company, actions, context=None):
        with self.lock:
            return self._recommendations(company, actions, context)

    def _recommendations(self, company, actions, context=None, *, behavioral=False, branch="", expected_scope=None):
        if not isinstance(actions, list) or not 1 <= len(actions) <= 32:
            raise ValueError("Provide between one and 32 available desktop actions.")
        context = clean(context or {}, limit=8192)
        if not isinstance(context, dict):
            raise ValueError("The recommendation context must be an object.")
        items = []
        for action in actions:
            if (not isinstance(action, dict) or not isinstance(action.get("id"), str)
                    or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", action["id"])):
                raise ValueError("Each desktop action needs a stable identifier.")
            features = {"arm": action["id"], "ui_action_" + action["id"]: 1,
                        "preference_kind": "desktop_action", **{"context_" + key: value for key, value in context.items()}}
            items.append({"id": action["id"], "text": str(action.get("label", action["id"]))[:256], "features": features})
        snapshot = self.pin("", company, branch=branch) if behavioral else None
        if behavioral and expected_scope is not None and snapshot["scope"]["key"] != expected_scope:
            return {"status": "cancelled", "decision_id": None, "ranking": [item["id"] for item in items],
                    "learned": False, "actions_performed": 0, "presentation": "original_order",
                    "summary": "The learning workspace changed before the request."}
        # Two presentations can have identical inputs, outputs and elapsed
        # clock ticks. Give each its own receipt so later choices are distinct.
        # Replaying feedback for one presentation still uses its decision ID.
        result = self.request("personalization", {"items": items}, company=company, branch=branch,
                              snapshot=snapshot, request_id="desktop:" + uuid.uuid4().hex)
        if behavioral and not self.behavior._permitted_now(snapshot["scope"]):
            return {"status": "cancelled", "decision_id": None, "ranking": [item["id"] for item in items],
                    "learned": False, "actions_performed": 0, "presentation": "original_order",
                    "summary": "The learning workspace or permission changed during the request."}
        if result.get("status") != "executed":
            result["ranking"] = [item["id"] for item in items]
            result["presentation"] = "original_order"
            result["summary"] = "Available actions in their original order; preferences have not established a learned suggestion."
        else:
            result["presentation"] = "algorithm_ranking"
        if result.get("decision_id"):
            scope = snapshot["scope"]["key"] if behavioral else self.store.scope(company, branch=branch)["key"]
            if behavioral:
                self.mark_behavioral_decision(scope, result["decision_id"])
            self.store.add_event(scope, "recommendation", "personalization",
                {"decision_id": result["decision_id"], "actions": [{"id": item["id"], "features": item["features"]} for item in items],
                 "behavioral": behavioral,
                 "ranking": result["ranking"], "summary": "Suggested available desktop actions; no action was performed."},
                identity=result["decision_id"] + ":actions")
        return {**result, "learned": bool(result.get("model_versions")), "actions_performed": 0}

    def mark_behavioral_decision(self, scope, decision_id):
        with self.store.db() as db:
            db.execute("UPDATE events SET payload=json_set(payload,'$.behavioral',json('true')) "
                       "WHERE scope=? AND id=? AND kind='decision'", (scope, decision_id))

    def label_candidates(self, company):
        with self.lock:
            scope = self.store.scope(company)["key"]
            decisions = self.store.events(scope, 50, "decision")
            candidates = [{"id": event["id"], "features": event.get("feature_summary") or {"decision": 1}}
                          for event in decisions if event["capability"] != "personalization"]
            if not candidates:
                return {"status": "insufficient_data", "ranking": [], "algorithms": [], "model_versions": {},
                        "summary": "There are no recorded audit choices to review in this workspace."}
            result = self.request("personalization", {"items": candidates, "goal": "request_authorized_labels"}, company=company)
            return {**result, "summary": "Review this choice and provide your own usefulness judgement. No label is supplied automatically."
                    if result.get("status") == "executed" else "No evaluated label-priority model is ready; review the existing choice history."}

    def preference(self, company, decision_id, action_id, reason=""):
        scope = self.store.scope(company)["key"]
        presentation = self.store.event(scope, decision_id + ":actions")
        if presentation["kind"] != "recommendation" or action_id not in {row["id"] for row in presentation["actions"]}:
            raise ValueError("Choose an action that was actually presented in this workspace.")
        if not self.config()["auto_learn"]:
            return {"status": "disabled", "summary": "Automatic preference learning is off; the chosen desktop action remains available."}
        results = []
        for index, action in enumerate(presentation["actions"]):
            results.append(self.record_feedback("personalization", action["features"], int(action["id"] == action_id),
                company=company, run_id="ui:" + decision_id, source="approved_preference",
                evidence_ids=["ui-choice:" + decision_id], feedback_id="ui:" + digest([decision_id, action_id, action["id"]]),
                metadata={"label_meaning": "chosen_among_presented_actions", "reason": str(reason)[:500],
                          "financial_correctness_claim": False}, auto_train=index == len(presentation["actions"]) - 1))
        if any(result["status"] == "recorded" for result in results):
            self._reward_decision(scope, decision_id, float(bool(presentation["ranking"] and presentation["ranking"][0] == action_id)))
        return {"status": "recorded", "summary": "Your chosen action now informs future suggestions in this workspace."}

    def status(self, company=""):
        config = self.config()
        scope = self.store.scope(company, config)
        counts = self.store.counts(scope["key"])
        catalogue = self.registry.catalogue(config)
        counts["available_algorithms"] = sum(item["available"] for item in catalogue)
        namespaces = self.store.namespace_scopes(scope)
        aggregate = {key: sum(self.store.counts(s["key"])[key] for s in namespaces)
                     for key in ("decisions", "feedback", "models", "active_models")}
        events = self.store.events(scope["key"], 1, "decision")
        return {"version": 1, "enabled": config["enabled"], "config": config, "scope": scope,
                "counts": counts, "namespace_counts": aggregate,
                "companies": sorted(s["company"] for s in namespaces if s["company"]),
                "last_decision": events[0] if events else None,
                "background": self.background.status(company),
                "worker_startup": getattr(self.executor, "last_startup", {"status": "not_measured"}),
                "compatibility": self.store.compatibility(scope["key"]),
                "behavior": {"enabled": config["behavior_enabled"], "personalization": config["behavior_personalization"],
                             "privacy": "App categories only; no input text, credentials, paths or financial values."},
                "message": "Learning runs locally on current evidence. Models learn from verified outcomes and your approved feedback; every financial check remains required." if config["enabled"] else "Learning is off. Existing audit features remain available."}

    def algorithms(self, company="", capability=None):
        scope, config = self.store.scope(company)["key"], self.config()
        values = self.registry.catalogue(config, capability)
        models = self.store.models(scope)
        with self.store.db() as db:
            performance = [json.loads(row[0]) | {"algorithm_id": row[1]} for row in db.execute("SELECT payload,algorithm_id FROM performance WHERE scope=?", (scope,))]
        for value in values:
            value["executions"] = sum(p.get("executions", 0) for p in performance if p["algorithm_id"] == value["id"])
            value["trained_models"] = sum(m["algorithm_id"] == value["id"] and m["status"] in {"active", "evaluated", "retired"} for m in models)
            value["active_models"] = sum(m["algorithm_id"] == value["id"] and m["status"] == "active" and self._model_allowed(m) for m in models)
            value["learning_state"] = ("unavailable" if not value["available"] else "active" if value["active_models"]
                                       else "awaiting_evaluated_model" if value["supervised"] else "ready")
        return {"algorithms": values, "domains": sorted({v["domain"] for v in values})}

    def export(self, company, path):
        scope = self.store.scope(company)
        destination = Path(path).expanduser().absolute()
        if within_protected_path(destination, self.store.root) or destination.is_symlink() or destination.exists():
            raise ValueError("Choose an export file outside the active learning store.")
        feedback = []
        for capability in self.store.capabilities_with_feedback(scope["key"]):
            feedback.extend({**row, "capability": capability} for row in self.store.samples(scope["key"], capability))
        payload = {"format": "getittaxed-learning", "version": 1,
                   "scope": {k: scope[k] for k in ("organization_id", "user_id", "company")},
                   "feature_version": FEATURE_VERSION, "feedback": feedback,
                   "models": self.store.models(scope["key"], include_state=True),
                   "import_policy": "Imported examples are pending; imported models cannot be activated. Retrain and evaluate locally after explicit preference review."}
        envelope = {"payload": payload, "sha256": digest(payload)}
        clean(envelope, limit=128 * 1024 * 1024)
        atomic_json(destination, envelope)
        return {"status": "exported", "path": str(destination), "sha256": envelope["sha256"],
                "summary": "Exported this scope's feature and model history. No credentials or runtime executables are included."}

    def import_data(self, company, path, *, approve_preferences=False):
        source = Path(path).expanduser().absolute()
        if source.is_symlink() or source.stat().st_size > 128 * 1024 * 1024:
            raise ValueError("Choose a regular learning export within the configured import resource limit.")
        envelope = json.loads(source.read_text(encoding="utf-8"))
        payload = envelope.get("payload")
        if not isinstance(payload, dict) or envelope.get("sha256") != digest(payload):
            raise ValueError("The learning export failed its content fingerprint.")
        if payload.get("format") != "getittaxed-learning" or payload.get("version") != 1 or payload.get("feature_version") != FEATURE_VERSION:
            raise ValueError("Unsupported learning export contract.")
        scope = self.store.scope(company)
        if payload.get("scope") != {key: scope[key] for key in ("organization_id", "user_id", "company")}:
            raise ValueError("The export belongs to a different user, organization or company namespace.")
        rows = payload.get("feedback")
        if not isinstance(rows, list) or len(rows) > 100000:
            raise ValueError("The export has an invalid feedback population.")
        prepared = []
        for row in rows:
            if (not isinstance(row, dict) or row.get("capability") not in CAPABILITIES
                    or not isinstance(row.get("x"), dict) or not row["x"]
                    or not isinstance(row.get("id"), str) or not row["id"]
                    or not isinstance(row.get("group"), str) or not row["group"]):
                raise ValueError("Invalid imported feedback.")
            if isinstance(row.get("y"), (dict, list)) or row.get("y") is None:
                raise ValueError("Imported labels must be scalar preferences.")
            prepared.append(clean(row, limit=128 * 1024))
        # Imported model bytes are never deserialized into executable objects or
        # activated. The export can retain them as history, while local fitting
        # must rebuild an evaluated model from reviewed, scoped examples.
        entries = []
        for row in prepared:
            identity = "import:" + digest([envelope["sha256"], row["id"], scope["key"], bool(approve_preferences)])
            entries.append({"scope": scope["key"], "capability": row["capability"], "features": row["x"], "label": row["y"],
                "group": "import:" + envelope["sha256"] + ":" + row["group"],
                "source": "approved_preference" if approve_preferences else "imported_pending",
                "evidence_ids": ["import:" + envelope["sha256"] + ":" + row["id"]], "identity": identity,
                "metadata": {"origin": "portable_learning", "original_authority_not_inherited": True}, "valid": approve_preferences})
        inserted = sum(int(receipt["inserted"]) for receipt in self.store.add_feedback_batch(entries))
        return {"status": "imported", "imported": inserted, "models_activated": 0,
                "summary": "Imported examples " + ("as your explicitly reviewed preferences. Train and evaluate new models locally." if approve_preferences else "with pending trust. They cannot train an active model without explicit review.")}

    def dispatch(self, method, params):
        company = params.get("company", "")
        if not isinstance(company, str):
            raise ValueError("Choose a company name for this learning scope.")
        if method.startswith("intelligence.alia."):
            return self.cognitive.dispatch(method, params)
        if method in {"intelligence.behavior", "intelligence.behavior.record"}:
            return self.record_behavior(params)
        if method == "intelligence.behavior.record_batch":
            result = self.behavior.record_batch(params)
            self._observe_workflow(params)
            return result
        if method == "intelligence.behavior.recommendations":
            return self.behavior.recommendations(params)
        if method == "intelligence.behavior.preferences":
            return self.behavior.preferences(params)
        if method == "intelligence.behavior.activity":
            self.notify_activity(params.get("idle_ms"))
            return {"status": "observed", "stored": False}
        if method == "intelligence.behavior.forget":
            with self.lock:
                scope = self.behavior.scope(company, params.get("expected_scope"), branch=params.get("branch", ""))
                # Revoke while receipts still identify derived graph and
                # experiment evidence; then remove the requested branch's data.
                self.cognitive.revoke_behavior(scope["key"])
                return self.behavior.forget(company, params.get("expected_scope"), branch=params.get("branch", ""))
        if method == "intelligence.background.status":
            return self.background.status(company)
        if method == "intelligence.background.cancel":
            return self.store.cancel_training_job(self.store.scope(company)["key"], params["job_id"])
        if method == "intelligence.status":
            return self.status(company)
        if method == "intelligence.runtime.status":
            return self.library_packs.status()
        if method == "intelligence.runtime.import":
            with self.background.maintenance(), self.lock:
                self.executor.close()
                receipt = self.library_packs.import_pack(params["path"], params.get("sha256") or None)
            return {"status": "imported", "pack": receipt,
                    "summary": "Imported and verified the local library pack. Available algorithms can now use it in the separate learning worker."}
        if method == "intelligence.compact":
            with self.background.maintenance(), self.lock:
                return self.store.compact(self.store.scope(company)["key"])
        if method == "intelligence.validate":
            # Use the same schema and current values as a partial save. A
            # preview never wakes workers, changes permissions or echoes input.
            if set(params) != {"config"}:
                raise ValueError("Provide the learning settings to check.")
            validate_config(params["config"], self.config())
            return {"valid": True}
        if method == "intelligence.configure":
            return self.configure(params["config"])
        if method == "intelligence.algorithms":
            return self.algorithms(company, params.get("capability"))
        if method == "intelligence.events":
            return {"events": self.store.events(self.store.scope(company)["key"], params.get("limit", 50))}
        if method == "intelligence.models":
            return {"models": self.store.models(self.store.scope(company)["key"])}
        if method == "intelligence.train":
            with self.lock:
                return self.learner.train(company, params.get("capability"), params.get("algorithm_id"))
        if method == "intelligence.evaluate":
            return self.learner.evaluate(company, params["model_id"])
        if method == "intelligence.promote":
            self.learner.evaluate(company, params["model_id"])
            scope = self.store.scope(company)["key"]
            return {**self.store.activate(scope, params["model_id"]), "summary": "Activated the locally evaluated model for future requests."}
        if method == "intelligence.rollback":
            scope = self.store.scope(company)["key"]
            model = self.store.model(scope, params["model_id"]) if params.get("model_id") else self.store.previous_model(scope, params["capability"])
            if model["capability"] != params["capability"]:
                raise ValueError("The selected model belongs to another capability.")
            self.learner.evaluate(company, model["id"])
            return {**self.store.activate(scope, model["id"], rollback=True), "summary": "Restored an earlier evaluated model. Existing audit evidence is retained."}
        if method == "intelligence.feedback":
            return self.user_feedback(company, params["decision_id"], params["score"], params.get("reason", ""))
        if method == "intelligence.recommendations":
            return self.recommendations(company, params["actions"], params.get("context"))
        if method == "intelligence.label_candidates":
            return self.label_candidates(company)
        if method == "intelligence.preference":
            return self.preference(company, params["decision_id"], params["action_id"], params.get("reason", ""))
        if method == "intelligence.forget":
            if params.get("evidence_id"):
                return self.invalidate_evidence([params["evidence_id"]], company)
            scope = self.store.scope(company)
            scopes = [item for item in self.store.namespace_scopes(scope) if item["company"] == scope["company"]]
            results = []
            for item in scopes:
                self.cognitive.forget(item["key"])
                from .alia.operational_runtime import OperationalRuntime
                OperationalRuntime(self).forget(item["key"])
                results.append(self.store.forget(item["key"]))
            return {"status": "forgotten", "scopes": len(scopes), "results": results,
                    "summary": "The selected company's learned features, models and decisions were removed across its branches. Audit evidence is retained."}
        if method == "intelligence.export":
            return self.export(company, params["path"])
        if method == "intelligence.import":
            return self.import_data(company, params["path"], approve_preferences=params.get("approve_preferences", False) is True)
        if method == "intelligence.demo":
            from .demo import run_learning_demo
            return run_learning_demo()
        raise ValueError("Unknown learning action.")

    def close(self):
        from .algorithms.optional import discard_local_asset_cache
        try:
            self.background.close()
        finally:
            try:
                self.executor.close()
            finally:
                try:
                    self.library_packs.close()
                finally:
                    # Previously observed roots are sufficient to release our
                    # handles, even if the data store is no longer available.
                    # Cleanup errors still propagate after the other resources
                    # have been released; persistence errors are never hidden.
                    discard_local_asset_cache(self.store.observed_asset_paths(),
                        under=self.store.data_dir / "intelligence" / "model-assets")
