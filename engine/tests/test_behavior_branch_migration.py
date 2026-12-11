"""Branch-scoped interaction learning and v0.5 privacy/identity compatibility."""
from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from getittaxed.audit_memory import MemoryStore
from getittaxed.intelligence.alia.policy import PolicyStore
from getittaxed.intelligence.runtime import LearningInterrupted
from getittaxed.intelligence.service import IntelligenceService
from getittaxed.intelligence.store import canonical, digest


class InlineExecutor:
    """Runs the real adapters; process isolation has separate integration tests."""
    def __init__(self):
        self.hook = None

    def execute(self, adapter, action, payload, *, state=None, config=None, timeout_ms=1000, cancelled=None, deadline=None):
        if cancelled is not None and cancelled():
            raise LearningInterrupted("Cancelled synthetic branch probe.")
        if self.hook is not None:
            hook, self.hook = self.hook, None
            hook()
        return adapter.fit(payload, previous=state, config=config) if action == "fit" else adapter.run(payload, state=state, config=config)

    def close(self):
        pass


class BranchBehaviorMigration(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.executor = InlineExecutor()
        self.service = IntelligenceService(self.root, executor=self.executor)
        self.addCleanup(lambda: self.service.close())
        self.service.configure({"behavior_enabled": True, "behavior_personalization": True, "background_learning": False,
            "max_algorithms": 1, "min_training_samples": 8, "training_timeout_ms": 10000, "max_training_samples": 256})

    @staticmethod
    def event(*, session=None, previous="audit", page="history", **extra):
        return {"version": 1, "event_id": uuid.uuid4().hex, "session_id": session or uuid.uuid4().hex,
                "kind": "navigation", "page": page, "previous_page": previous, **extra}

    def scope(self, branch="", company="Example"):
        return self.service.store.scope(company, branch=branch)

    def teach_navigation(self, branch, *, reverse=False, groups=6):
        for _ in range(groups):
            session = uuid.uuid4().hex
            pairs = (("audit", "providers"), ("providers", "history")) if reverse else (("audit", "history"), ("providers", "runtime"))
            self.service.dispatch("intelligence.behavior.record_batch", {"company": "Example", "branch": branch,
                "expected_scope": self.scope(branch)["key"],
                "events": [self.event(session=session, previous=previous, page=page) for previous, page in pairs]})

    def train(self, branch, capability="workflow_prediction", algorithm="markov_workflow"):
        result = self.service.learner.train("Example", capability, algorithm,
            config={**self.service.config(), "_scope_branch": branch})
        self.assertTrue(any(row.get("status") == "active" for row in result["models"]), result)
        return self.service.store.champions(self.scope(branch)["key"], capability)[0]

    def workflow(self, branch):
        return self.service.dispatch("intelligence.alia.recommendations", {"company": "Example", "branch": branch,
            "expected_scope": self.scope(branch)["key"], "page": "audit", "actions": ["navigate_providers", "navigate_history"]})

    def test_empty_branch_preserves_legacy_identity_receipt_and_replay_after_restart(self):
        scope = self.scope()
        legacy = {key: scope[key] for key in ("installation", "organization_id", "user_id", "company")}
        self.assertEqual(scope["key"], digest(legacy))
        self.assertNotIn("branch", scope)
        event = self.event()
        request = {"company": "Example", "event": event, "expected_scope": scope["key"]}
        recorded = self.service.dispatch("intelligence.behavior.record", request)
        receipt = "behavior:" + digest([digest(legacy), event["event_id"]])
        self.assertEqual(recorded["event_id"], receipt)
        before = self.service.store.samples(scope["key"], "personalization")
        self.service.close()
        self.service = IntelligenceService(self.root, executor=self.executor)
        replay = self.service.dispatch("intelligence.behavior.record", {**request, "branch": ""})
        self.assertEqual(replay["status"], "already_recorded")
        self.assertEqual(self.scope()["key"], scope["key"])
        self.assertEqual(before, self.service.store.samples(scope["key"], "personalization"))
        other = self.service.dispatch("intelligence.behavior.record", {"company": "Example", "branch": "North", "event": event})
        self.assertNotEqual(other["event_id"], receipt)

    def test_branch_events_transitions_and_training_jobs_use_same_scope(self):
        self.teach_navigation(" NORTH ")
        self.teach_navigation("South", reverse=True)
        for branch in ("north", "south"):
            scope = self.scope(branch)
            self.assertEqual(len(self.service.store.events(scope["key"], kind="behavior")), 12)
            samples = self.service.store.samples(scope["key"], "workflow_prediction")
            self.assertEqual(len(samples), 12)
            self.assertTrue(all(row["metadata"]["branch"] == branch for row in samples))
            jobs = self.service.store.training_jobs(scope["key"])
            self.assertEqual({job["capability"] for job in jobs}, {"personalization", "workflow_prediction"})
            self.assertTrue(all(job["scope"] == scope["key"] and job["config"]["_scope_branch"] == branch for job in jobs))
        self.assertEqual(self.service.store.events(self.scope()["key"]), [])
        self.assertEqual(self.service.store.training_jobs(self.scope()["key"]), [])

    def test_branch_recommendations_and_presented_choice_cannot_cross_scope(self):
        params = {"company": "Example", "branch": "North", "expected_scope": self.scope("North")["key"], "page": "audit",
                  "actions": [{"id": "navigate_history"}, {"id": "navigate_providers"}]}
        advice = self.service.dispatch("intelligence.behavior.recommendations", params)
        self.assertTrue(advice["decision_id"], advice)
        self.service.store.event(self.scope("North")["key"], advice["decision_id"] + ":actions")
        with self.assertRaises(ValueError):
            self.service.store.event(self.scope("South")["key"], advice["decision_id"])
        choice = self.event(kind="suggestion", page="audit", action_id=advice["ranking"][0],
                            outcome="selected", decision_id=advice["decision_id"])
        result = self.service.record_behavior({"company": "Example", "branch": "North", "event": choice})
        self.assertEqual(result["strategy_feedback_count"], 1)
        with self.assertRaises(ValueError):
            self.service.record_behavior({"company": "Example", "branch": "South", "event": {**choice, "event_id": uuid.uuid4().hex}})
        self.assertEqual(self.service.store.samples(self.scope("South")["key"], "personalization"), [])
        for method, extra in (("record", {"event": self.event()}), ("recommendations", {"page": "audit", "actions": params["actions"]}),
                              ("preferences", {"page": "runtime", "setting": "worker_selection"}), ("forget", {})):
            with self.subTest(method=method), self.assertRaisesRegex(ValueError, "workspace changed"):
                self.service.dispatch("intelligence.behavior." + method, {"company": "Example", "branch": "South",
                    "expected_scope": self.scope("North")["key"], **extra})

    def test_branch_preference_inference_uses_evaluated_branch_model_only(self):
        self.service.configure({"disabled_algorithms": [row["id"] for row in self.service.registry.catalogue(self.service.config())
            if row["id"] != "content_recommendation"], "selection_mode": "single", "latency_weight": 0., "exploration": 0.})
        for _ in range(6):
            self.service.record_behavior({"company": "Example", "branch": "North", "event": self.event(kind="setting", page="runtime",
                setting="worker_selection", setting_value="automatic")})
        self.train("North", "personalization", "content_recommendation")
        result = self.service.dispatch("intelligence.behavior.preferences", {"company": "Example", "branch": "North",
            "page": "runtime", "setting": "worker_selection"})
        self.assertTrue(result["learned"], result)
        self.assertEqual(result["value"], "automatic")
        self.assertFalse(result["settings_changed"])
        for branch in ("", "South"):
            result = self.service.dispatch("intelligence.behavior.preferences", {"company": "Example", "branch": branch,
                "page": "runtime", "setting": "worker_selection"})
            self.assertFalse(result["learned"])

    def test_forget_branch_removes_markov_models_jobs_graph_and_keeps_other_branch(self):
        self.teach_navigation("North"); self.teach_navigation("South", reverse=True)
        north, south = self.train("North"), self.train("South")
        self.assertEqual(self.workflow("North")["ranking"][0], "navigate_history")
        self.assertEqual(self.workflow("South")["ranking"][0], "navigate_providers")
        self.service.cognitive.capture(company="Example", branch="North")
        before = self.service.cognitive.snapshot({"company": "Example", "branch": "North"})
        graph = self.service.cognitive.knowledge({"company": "Example", "branch": "North"})
        self.assertTrue(graph["nodes"])
        self.service.record_feedback("memory_ranking", {"checked": 1}, 1, company="Example", branch="North",
            run_id="independent-audit", evidence_ids=["verified:independent"], auto_train=False)
        result = self.service.dispatch("intelligence.behavior.forget", {"company": "Example", "branch": "North", "expected_scope": self.scope("North")["key"]})
        self.assertGreater(result["models_removed"], 0)
        self.assertFalse(self.workflow("North")["learned"])
        self.assertEqual(self.workflow("South")["model_id"], south["id"])
        self.assertEqual(self.service.store.training_jobs(self.scope("North")["key"]), [])
        self.assertEqual(self.service.store.samples(self.scope("North")["key"], "workflow_prediction"), [])
        self.assertEqual(len(self.service.store.samples(self.scope("North")["key"], "memory_ranking")), 1)
        self.assertGreater(self.service.cognitive.snapshot({"company": "Example", "branch": "North"})["epoch"], before["epoch"])
        self.assertEqual(self.service.cognitive.knowledge({"company": "Example", "branch": "North"})["nodes"], [])
        with self.assertRaises(ValueError):
            self.service.store.model(self.scope("North")["key"], north["id"])

    def test_namespace_and_permission_changes_during_inference_abstain(self):
        self.teach_navigation("North")
        scope = self.scope("North")
        params = {"company": "Example", "branch": "North", "expected_scope": scope["key"], "page": "audit",
                  "actions": [{"id": "navigate_history"}, {"id": "navigate_providers"}]}
        self.executor.hook = lambda: self.service.store.configure({"user_id": "new-user"})
        result = self.service.dispatch("intelligence.behavior.recommendations", params)
        self.assertEqual(result["status"], "cancelled", result)
        self.assertIsNone(result["decision_id"])
        self.assertEqual(self.service.store.events(self.scope("North")["key"], kind="recommendation"), [])
        self.service.configure({"user_id": "local"})
        self.executor.hook = lambda: self.service.store.configure({"behavior_personalization": False})
        result = self.service.dispatch("intelligence.behavior.recommendations", params)
        self.assertEqual(result["status"], "cancelled", result)
        self.assertFalse(result["learned"])
        self.assertNotIn("model_versions", result)
        self.assertFalse(self.workflow("North")["learned"])

    def test_forget_rechecks_namespace_inside_deletion_transaction(self):
        self.teach_navigation("North", groups=1)
        previous = self.scope("North")
        original = self.service.behavior.scope
        def changed(*args, **kwargs):
            value = original(*args, **kwargs)
            self.service.store.configure({"organization_id": "other-organization"})
            return value
        with patch.object(self.service.behavior, "scope", side_effect=changed), self.assertRaisesRegex(ValueError, "workspace changed"):
            self.service.behavior.forget("Example", previous["key"], branch="North")
        self.assertEqual(len(self.service.store.events(previous["key"], kind="behavior")), 2)

    def test_namespace_change_before_pinning_never_records_old_context_in_new_scope(self):
        self.teach_navigation("North", groups=1)
        original = self.service.pin
        def changed(*args, **kwargs):
            self.service.store.configure({"user_id": "new-user"})
            return original(*args, **kwargs)
        with patch.object(self.service, "pin", side_effect=changed):
            result = self.service.dispatch("intelligence.behavior.recommendations", {"company": "Example", "branch": "North", "page": "audit",
                "actions": [{"id": "navigate_history"}, {"id": "navigate_providers"}]})
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(self.service.store.events(self.scope("North")["key"]), [])

    def test_upgrade_privacy_optouts_are_unchanged_until_explicit_consent(self):
        refusals = {key: False for key in ("enabled", "auto_learn", "auto_promote", "behavior_enabled", "behavior_personalization", "background_learning")}
        self.service.configure(refusals)
        original_scope = self.scope()["key"]
        with self.service.store.db() as db:
            saved = json.loads(db.execute("SELECT value FROM meta WHERE key='config'").fetchone()[0])
            saved.pop("strategy_learning", None)
            db.execute("UPDATE meta SET value=? WHERE key='config'", (canonical(saved),))
        self.service.close(); self.service = IntelligenceService(self.root, executor=self.executor)
        policy = PolicyStore(self.root, fresh_install=False)
        status = policy.status(self.service)
        self.assertTrue(status["onboarding_required"])
        self.assertEqual(status["current_privacy_choices"], refusals)
        self.assertEqual(self.scope()["key"], original_scope)
        self.assertFalse(status["policy"]["persistent_runtime"])
        self.assertFalse(status["policy"]["prepare_selected_sources"])
        with self.assertRaises(ValueError):
            policy.configure({"behavior_enabled": True}, service=self.service, consent=False)
        policy.configure({"enabled": True}, service=self.service, consent=True)
        for key in refusals.keys() - {"enabled"}:
            self.assertFalse(self.service.config()[key])

    def test_memory_evidence_admission_is_namespace_company_and_branch_scoped(self):
        memory = MemoryStore(self.root, intelligence=self.service)
        mapping = memory.add_mapping(company="Example", mapping_kind="field", logical="Value", physical="Amount")["id"]
        payload = memory.get(mapping)["payload"]
        with memory._db(write=True) as db:
            branch_id = memory._insert(db, "semantic", "Example", payload, {"branch": "North"}, trust="user_approved", origin="synthetic-test")
        north, south = self.scope("North"), self.scope("South")
        self.assertTrue(self.service._memory_evidence_valid([branch_id], north["key"]))
        self.assertFalse(self.service._memory_evidence_valid([branch_id], south["key"]))
        self.assertFalse(self.service._memory_evidence_valid([branch_id], self.scope()["key"]))
        self.assertFalse(self.service._memory_evidence_valid([mapping], self.scope("North", company="Other")["key"]))
        self.assertTrue(self.service._memory_evidence_valid([mapping], north["key"]))
        self.assertTrue(self.service._memory_evidence_valid([mapping], south["key"]))
        for group in range(6):
            for label in (0, 1):
                result = self.service.record_feedback("document_classification", {"signal": label}, label, company="Example", branch="North",
                    source="approved_preference", run_id="synthetic-approval-" + str(group), evidence_ids=[branch_id], auto_train=False)
                self.assertEqual(result["status"], "recorded")
        rejected = self.service.record_feedback("document_classification", {"signal": 0}, 0, company="Example", branch="South",
            source="approved_preference", run_id="other-branch", evidence_ids=[branch_id], auto_train=False)
        self.assertEqual(rejected["status"], "rejected")
        model = self.train("North", "document_classification", "few_shot_prototypes")
        self.assertTrue(self.service._model_allowed(model))
        pinned = self.service.pin("", "Example", branch="North")
        memory.invalidate(branch_id, "Synthetic revocation")
        self.assertFalse(self.service._model_allowed(model))
        decision = self.service.request("document_classification", {"items": [{"id": "current", "features": {"signal": 1}}]},
            company="Example", branch="North", snapshot=pinned)
        self.assertNotIn(model["id"], decision.get("model_versions", {}).values())
        with memory._db(write=True) as db:
            db.execute("DELETE FROM memory_entry_owners WHERE entry_id=?", (mapping,))
        self.assertTrue(self.service._memory_evidence_valid([mapping], north["key"]))
        self.service.configure({"user_id": "another-user"})
        self.assertFalse(self.service._memory_evidence_valid([mapping], self.scope("North")["key"]))

    def test_company_forget_removes_all_current_branches_without_other_namespace_or_audit_memory(self):
        self.teach_navigation("North", groups=1); self.teach_navigation("South", groups=1)
        north, south = self.scope("North"), self.scope("South")
        memory = MemoryStore(self.root, intelligence=self.service)
        retained = memory.add_mapping(company="Example", mapping_kind="field", logical="Value", physical="Amount")["id"]
        self.service.configure({"user_id": "other-user"}); self.teach_navigation("North", groups=1)
        other = self.scope("North")
        self.service.configure({"user_id": "local"})
        result = self.service.dispatch("intelligence.forget", {"company": "Example"})
        self.assertEqual(result["status"], "forgotten")
        for scope in (north, south):
            self.assertEqual(self.service.store.events(scope["key"]), [])
            self.assertEqual(self.service.store.samples(scope["key"], "workflow_prediction"), [])
        self.assertEqual(len(self.service.store.events(other["key"], kind="behavior")), 2)
        self.assertEqual(memory.get(retained)["state"], "active")


if __name__ == "__main__":
    unittest.main()
