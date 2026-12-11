"""App-wide preference learning and durable, resource-aware training contracts."""
from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence.behavioral import NAVIGATION
from getittaxed.intelligence.contracts import Algorithm, AlgorithmSpec
from getittaxed.intelligence.runtime import LearningInterrupted, LocalExecutor
from getittaxed.intelligence.store import DEFAULTS, canonical, digest


AVAILABLE = {"cpu_percent": 2., "available_bytes": 8 * 1024**3, "on_ac": True,
             "battery_percent": None, "battery_present": False}


class SlowFit(Algorithm):
    spec = AlgorithmSpec("slow_fit", "personalization", ("personalization",), supervised=True)

    def fit(self, samples, *, config=None, previous=None):
        time.sleep(20)
        return {"finished": True}


class BehavioralBackground(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.service = IntelligenceService(self.root)
        self.addCleanup(self.service.close)

    def event(self, *, session=None, **changes):
        return {"version": 1, "event_id": uuid.uuid4().hex,
                "session_id": session or uuid.uuid4().hex, "kind": "navigation",
                "page": "history", "previous_page": "audit", **changes}

    def enable(self, **changes):
        self.service.configure({"behavior_enabled": True, "min_training_samples": 8,
                                "max_algorithms": 1, "background_retry_seconds": 1, **changes})

    def populate(self, count=4):
        self.enable()
        for _ in range(count):
            self.service.dispatch("intelligence.behavior.record", {"company": "client", "event": self.event()})
        self.service.notify_activity(idle_ms=31000)
        return self.service.store.scope("client")["key"]

    def test_collection_requires_independent_permission_and_accepts_no_sensitive_payload(self):
        before = self.service.status("client")["counts"]
        result = self.service.record_behavior({"company": "client", "event": self.event()})
        self.assertEqual(result["status"], "disabled")
        self.assertEqual(before, self.service.status("client")["counts"])
        self.enable()
        for payload in ({"text": "private"}, {"api_key": "private"}, {"path": "private"},
                        {"action_id": "some_private_account"}, {"page": "private-client"},
                        {"setting": "password", "setting_value": "private"}, {"duration_ms": True}):
            with self.assertRaises(ValueError):
                self.service.record_behavior({"event": self.event(**payload)})
        self.assertEqual(self.service.store.events(self.service.store.scope()["key"]), [])

    def test_navigation_teaches_without_opening_learning_and_preserves_signal_authority(self):
        self.enable()
        session = uuid.uuid4().hex
        record = self.service.record_behavior({"company": "client", "event": self.event(session=session)})
        scope = self.service.store.scope("client")["key"]
        samples = self.service.store.samples(scope, "personalization")
        self.assertEqual(record["feedback_count"], len(NAVIGATION) - 1)
        self.assertEqual({row["source"] for row in samples}, {"implicit_preference"})
        self.assertEqual({row["group"] for row in samples}, {"behavior-session:" + session})
        self.assertEqual(sum(row["y"] for row in samples), 1)
        self.assertTrue(all(not row["metadata"]["financial_correctness_claim"] for row in samples))
        with self.assertRaises(ValueError):
            self.service.store.add_feedback(scope, "retrieval_ranking", {"x": 1}, 1,
                group="interaction", source="implicit_preference", evidence_ids=["event"])

    def test_batch_is_atomic_idempotent_and_rejects_relabeling(self):
        self.enable()
        event = self.event()
        first = self.service.dispatch("intelligence.behavior.record_batch", {"events": [event]})
        again = self.service.dispatch("intelligence.behavior.record_batch", {"events": [event]})
        self.assertEqual(first["recorded"], 1)
        self.assertEqual(again["recorded"], 0)
        with self.assertRaises(ValueError):
            self.service.dispatch("intelligence.behavior.record_batch", {"events": [self.event(), {**event, "page": "providers"}]})
        scope = self.service.store.scope()["key"]
        self.assertEqual(len(self.service.store.events(scope, kind="behavior")), 1)

    def test_observed_suggestion_updates_only_preference_strategy_with_replay_protection(self):
        self.enable()
        advice = self.service.dispatch("intelligence.behavior.recommendations", {"page": "audit", "actions": [
            {"id": "navigate_history"}, {"id": "navigate_providers"}]})
        self.assertIsNotNone(advice["decision_id"], advice)
        event = self.event(kind="suggestion", page="audit", action_id=advice["ranking"][0],
                           decision_id=advice["decision_id"], outcome="selected")
        first = self.service.record_behavior({"event": event})
        repeat = self.service.record_behavior({"event": event})
        self.assertEqual(first["strategy_feedback_count"], 1)
        self.assertEqual(repeat["strategy_feedback_count"], 0)
        scope = self.service.store.scope()["key"]
        with self.service.store.db() as db:
            rows = db.execute("SELECT capability,payload FROM strategy_observations WHERE scope=?", (scope,)).fetchall()
        self.assertEqual({row["capability"] for row in rows}, {"personalization"})
        self.assertTrue(all(not json.loads(row["payload"])["financial_correctness_claim"] for row in rows))
        self.service.dispatch("intelligence.behavior.forget", {})
        with self.service.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM strategy_observations WHERE scope=?", (scope,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM strategy_receipts WHERE scope=?", (scope,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM strategy_evidence WHERE scope=?", (scope,)).fetchone()[0], 0)
        self.assertEqual(self.service.store.events(scope, kind="decision"), [])

    def strategy_observation(self, scope, algorithm_id, evidence_id, *, receipt="verified-task", reward=1.):
        plan = {"version": 1, "mode": "single", "steps": [{"algorithm_id": algorithm_id,
                "parameters": {}, "implementation_version": 1, "model_version": None}]}
        plan["id"] = digest(plan)
        decision = {"id": digest([scope, algorithm_id]), "kind": "decision", "capability": "retrieval_ranking",
                    "strategy": plan, "algorithm_ids": [algorithm_id], "feature_summary": {}, "duration_ms": 1.}
        return self.service.orchestrator.strategies.observe(scope, "retrieval_ranking", decision, reward,
            algorithm_rewards={algorithm_id: reward}, receipt=receipt, source="verified_candidate_use",
            evidence_ids=[evidence_id])

    def test_revoked_evidence_stops_strategy_preference_and_preserves_operational_measurements(self):
        self.service.store.configure({"max_algorithms": 1, "exploration": 0., "latency_weight": 0.})
        store, strategies = self.service.store, self.service.orchestrator.strategies
        scope, other = store.scope("client")["key"], store.scope("other-company")["key"]
        candidates = [(0., "default", {}), (0., "favored", {})]
        def selected():
            return strategies.select(scope, "retrieval_ranking", candidates, store.config(), {},
                                     sequence_allowed=False)["steps"][0]["algorithm_id"]
        self.assertEqual(selected(), "default")
        self.strategy_observation(scope, "favored", "revoked-memory")
        self.strategy_observation(other, "favored", "revoked-memory")
        store.observe_performance(scope, "retrieval_ranking", "favored", duration_ms=12.)
        store.observe_performance(scope, "retrieval_ranking", "favored", duration_ms=3., failed=True)
        store.observe_performance(scope, "retrieval_ranking", "unrelated", reward=.75, context={"x": 1})
        store.observe_performance(scope, "reliability", "favored", reward=.5, duration_ms=8.)
        self.assertEqual(selected(), "favored")
        result = self.service.invalidate_evidence(["revoked-memory"], "client")
        self.assertEqual(result["strategy_observations"], 1)
        self.assertEqual(result["performance_rewards_cleared"], 1)
        self.assertEqual(selected(), "default")
        stats = store.performance(scope, "retrieval_ranking")
        self.assertEqual((stats["favored"]["rewards"], stats["favored"]["observations"]), ([], []))
        self.assertEqual((stats["favored"]["executions"], stats["favored"]["failures"], stats["favored"]["duration_ms"]), (2, 1, 15.))
        self.assertEqual(stats["unrelated"]["rewards"], [.75])
        self.assertEqual(store.performance(scope, "reliability")["favored"]["rewards"], [.5])
        self.assertEqual(store.performance(other, "retrieval_ranking")["favored"]["rewards"], [1.])
        self.assertEqual(self.strategy_observation(scope, "favored", "revoked-memory")["status"], "already_recorded")
        self.assertEqual(selected(), "default")
        self.assertEqual(store.performance(scope, "retrieval_ranking")["favored"]["rewards"], [])
        store.forget(scope)
        with store.db() as db:
            for table in ("strategy_observations", "strategy_receipts", "strategy_evidence"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table + " WHERE scope=?", (scope,)).fetchone()[0], 0)
                self.assertGreater(db.execute("SELECT count(*) FROM " + table + " WHERE scope=?", (other,)).fetchone()[0], 0)

    def test_revocation_clears_strategy_rewards_even_after_observation_retention(self):
        store = self.service.store
        store.configure({"max_events": 100})
        scope = store.scope("client")["key"]
        self.strategy_observation(scope, "old", "revoked-memory")
        for index in range(101):
            self.strategy_observation(scope, "new", "valid-memory", receipt=str(index))
        with store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM strategy_observations WHERE scope=? "
                "AND json_extract(payload,'$.evidence_ids[0]')='revoked-memory'", (scope,)).fetchone()[0], 0)
        self.assertEqual(store.performance(scope, "retrieval_ranking")["old"]["rewards"], [1.])
        result = self.service.invalidate_evidence(["revoked-memory"], "client")
        self.assertEqual(result["strategy_observations"], 1)
        self.assertEqual(store.performance(scope, "retrieval_ranking")["old"]["rewards"], [])
        self.assertEqual(len(store.performance(scope, "retrieval_ranking")["new"]["rewards"]), 101)
        self.assertEqual(self.strategy_observation(scope, "old", "revoked-memory")["status"], "already_recorded")
        # A retry cannot erase fresh valid performance collected afterward.
        store.observe_performance(scope, "retrieval_ranking", "old", reward=.8)
        self.assertEqual(self.service.invalidate_evidence(["revoked-memory"], "client")["strategy_observations"], 0)
        self.assertEqual(store.performance(scope, "retrieval_ranking")["old"]["rewards"], [.8])

    def test_stale_workspace_cannot_record_into_another_user(self):
        self.enable()
        previous = self.service.store.scope()["key"]
        self.service.configure({"user_id": "another-user"})
        with self.assertRaisesRegex(ValueError, "workspace changed"):
            self.service.record_behavior({"event": self.event(), "expected_scope": previous})
        self.assertEqual(self.service.status()["counts"]["feedback"], 0)

    def test_activity_has_no_persisted_interaction_record(self):
        self.service.dispatch("intelligence.behavior.activity", {"idle_ms": 60000})
        self.assertGreaterEqual(self.service.background.status()["idle_seconds"], 60)
        self.assertEqual(self.service.store.events(self.service.store.scope()["key"]), [])

    def test_duration_and_error_do_not_create_financial_or_negative_labels(self):
        self.enable()
        for event in (self.event(kind="duration", duration_ms=2300), self.event(kind="error", outcome="failure")):
            self.assertEqual(self.service.record_behavior({"event": event})["feedback_count"], 0)
        self.assertEqual(self.service.status()["counts"]["feedback"], 0)

    def test_outcome_and_duration_context_inform_next_action_training(self):
        self.enable()
        session = uuid.uuid4().hex
        events = [self.event(session=session, kind="error", page="providers", action_id="models_test", outcome="failure"),
                  self.event(session=session, kind="duration", page="providers", duration_ms=45000),
                  self.event(session=session, page="diagnostics", previous_page="providers")]
        self.service.dispatch("intelligence.behavior.record_batch", {"events": events})
        samples = self.service.store.samples(self.service.store.scope()["key"], "personalization")
        self.assertTrue(all(sample["x"]["context_previous_action"] == "models_test" for sample in samples))
        self.assertTrue(all(sample["x"]["context_previous_outcome"] == "failure" for sample in samples))
        self.assertTrue(all(sample["x"]["context_previous_duration_ms"] == 45000 for sample in samples))
        self.assertTrue(all(sample["source"] == "implicit_preference" for sample in samples))

    def test_configuration_preferences_are_evaluated_and_returned_without_changing_settings(self):
        self.enable()
        disabled = [row["id"] for row in self.service.algorithms()["algorithms"] if row["id"] != "content_recommendation"]
        self.service.configure({"disabled_algorithms": disabled, "selection_mode": "single", "latency_weight": 0., "exploration": 0.})
        for _ in range(5):
            self.service.record_behavior({"event": self.event(kind="setting", page="runtime", setting="worker_selection", setting_value="automatic")})
        self.service.notify_activity(idle_ms=31000)
        self.assertEqual(self.service.background.tick(resources=AVAILABLE)["state"], "completed")
        result = self.service.dispatch("intelligence.behavior.preferences", {"page": "runtime", "setting": "worker_selection"})
        self.assertTrue(result["learned"], result)
        self.assertEqual(result["value"], "automatic")
        self.assertFalse(result["settings_changed"])
        # A model trained on worker choices cannot invent a network preference.
        unobserved = self.service.dispatch("intelligence.behavior.preferences", {"page": "providers", "setting": "network_mode"})
        self.assertFalse(unobserved["learned"])

    def test_local_model_preferences_use_offered_hashes_and_never_switch_models(self):
        self.enable()
        disabled = [row["id"] for row in self.service.algorithms()["algorithms"] if row["id"] != "content_recommendation"]
        self.service.configure({"disabled_algorithms": disabled, "selection_mode": "single", "latency_weight": 0., "exploration": 0.})
        for _ in range(5):
            self.service.record_behavior({"event": self.event(kind="action", page="local_models", action_id="models_local_use",
                outcome="success", target_token="b" * 64, candidate_tokens=["a" * 64, "b" * 64])})
        self.service.notify_activity(idle_ms=31000)
        self.assertEqual(self.service.background.tick(resources=AVAILABLE)["state"], "completed")
        result = self.service.dispatch("intelligence.behavior.preferences", {"page": "local_models", "candidate_tokens": ["a" * 64, "b" * 64]})
        self.assertTrue(result["learned"], result)
        self.assertEqual(result["target_token"], "b" * 64)
        self.assertFalse(result["settings_changed"])

    def test_idle_job_uses_existing_algorithm_and_changes_real_page_suggestions(self):
        self.populate()
        disabled = [row["id"] for row in self.service.algorithms()["algorithms"] if row["id"] != "content_recommendation"]
        self.service.configure({"disabled_algorithms": disabled, "selection_mode": "single", "latency_weight": 0., "exploration": 0.})
        result = self.service.background.tick(resources=AVAILABLE)
        self.assertEqual(result["state"], "completed", result)
        self.assertTrue(any(model["status"] == "active" for model in result["result"]["models"]), result)
        request = {"company": "client", "page": "audit", "actions": [
            {"id": "navigate_providers", "label": "Providers"}, {"id": "navigate_history", "label": "History"}]}
        advice = self.service.dispatch("intelligence.behavior.recommendations", request)
        self.assertTrue(advice["learned"], advice)
        self.assertEqual(advice["ranking"][0], "navigate_history", advice)
        self.assertEqual(advice["actions_performed"], 0)
        self.service.configure({"behavior_enabled": False})
        off = self.service.dispatch("intelligence.behavior.recommendations", request)
        self.assertEqual(off["status"], "disabled")
        self.assertFalse(off["learned"])
        self.assertEqual(off["ranking"], ["navigate_providers", "navigate_history"])

    def test_resource_and_active_work_gates_do_not_claim_training(self):
        scope = self.populate()
        for changed, reason in (({"cpu_percent": 99}, "cpu_busy"), ({"cpu_percent": None}, "cpu_measurement_unavailable"),
                                ({"available_bytes": 1}, "memory_busy"), ({"available_bytes": None}, "memory_measurement_unavailable"),
                                ({"on_ac": False, "battery_percent": 4, "battery_present": True}, "battery_low"),
                                ({"on_ac": None, "battery_percent": None, "battery_present": None}, "power_measurement_unavailable")):
            result = self.service.background.tick(resources={**AVAILABLE, **changed})
            self.assertEqual(result["reason"], reason)
        self.service.background.active_audit = lambda: True
        self.assertEqual(self.service.background.tick(resources=AVAILABLE)["reason"], "audit_or_maintenance_active")
        self.assertTrue(all(job["attempts"] == 0 for job in self.service.store.training_jobs(scope)))
        self.service.background.active_audit = lambda: False
        self.service.notify_activity()
        self.assertEqual(self.service.background.tick(resources=AVAILABLE)["reason"], "user_active")

    def test_failure_does_not_advance_cursor_and_retry_budget_is_durable(self):
        scope = self.populate()
        self.service.configure({"background_max_attempts": 1})
        with patch.object(self.service.background.learner, "train", return_value={"status": "failed", "models": []}):
            result = self.service.background.tick(resources=AVAILABLE)
        self.assertEqual(result["state"], "failed")
        with self.service.store.db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM training_progress WHERE scope=?", (scope,)).fetchone())
        again = self.service.store.enqueue_training("client", "personalization")
        self.assertEqual(again["status"], "failed")
        self.assertFalse(again["queued"])
        self.assertEqual(self.service.background.tick(resources=AVAILABLE)["state"], "idle")

    def test_interrupted_job_recovers_without_claiming_completed_training(self):
        scope = self.populate()
        claimed = self.service.store.claim_training_job([scope])
        self.assertEqual(claimed["state"], "running")
        self.assertEqual(self.service.store.recover_training_jobs(), 1)
        recovered = self.service.store.training_jobs(scope)[0]
        self.assertEqual(recovered["state"], "queued")
        with self.service.store.db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM training_progress WHERE scope=?", (scope,)).fetchone())

    def test_desktop_background_thread_trains_persisted_pending_work(self):
        scope = self.populate()
        self.service.background.resource_probe = lambda config: AVAILABLE
        trained = threading.Event()
        def finish(*args, **kwargs):
            trained.set()
            return {"status": "completed", "models": []}
        with patch.object(self.service.background.learner, "train", side_effect=finish):
            self.service.start_background(active_audit=lambda: False)
            self.assertTrue(trained.wait(3))
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                jobs = self.service.store.training_jobs(scope)
                if jobs and jobs[0]["state"] == "completed":
                    break
                time.sleep(.01)
            self.assertEqual(self.service.store.training_jobs(scope)[0]["state"], "completed")
            self.service.background.close()
        self.assertFalse(self.service.background.running)

    def test_user_activity_during_fit_defers_without_advancing_cursor(self):
        scope = self.populate()
        def interrupted(*args, **kwargs):
            self.service.notify_activity()
            self.assertTrue(kwargs["cancelled"]())
            return {"status": "cancelled", "models": []}
        with patch.object(self.service.background.learner, "train", side_effect=interrupted):
            result = self.service.background.tick(resources=AVAILABLE)
        self.assertEqual(result["state"], "deferred")
        self.assertEqual(result["result"]["pause_reason"], "user_active")
        with self.service.store.db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM training_progress WHERE scope=?", (scope,)).fetchone())

    def test_cancelled_job_is_scoped_and_not_resurrected_without_new_feedback(self):
        scope = self.populate()
        job = self.service.store.training_jobs(scope)[0]
        with self.assertRaises(ValueError):
            self.service.dispatch("intelligence.background.cancel", {"company": "other", "job_id": job["id"]})
        result = self.service.dispatch("intelligence.background.cancel", {"company": "client", "job_id": job["id"]})
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(self.service.store.enqueue_training("client", "personalization")["status"], "cancelled")

    def test_one_session_is_not_three_independent_evaluation_groups(self):
        self.enable()
        session = uuid.uuid4().hex
        for _ in range(5):
            self.service.record_behavior({"event": self.event(session=session)})
        self.service.notify_activity(idle_ms=31000)
        result = self.service.background.tick(resources=AVAILABLE)
        self.assertEqual(result["state"], "deferred")
        self.assertEqual(result["result"]["status"], "insufficient_data")
        self.assertEqual(self.service.status()["counts"]["active_models"], 0)

    def test_forget_behavior_keeps_independent_audit_learning(self):
        self.populate()
        self.service.record_feedback("memory_ranking", {"verified": 1}, 1, company="client",
            run_id="independent", evidence_ids=["verified:audit"], auto_train=False)
        result = self.service.dispatch("intelligence.behavior.forget", {"company": "client"})
        self.assertGreater(result["feedback_removed"], 0)
        scope = self.service.store.scope("client")["key"]
        self.assertEqual(self.service.store.samples(scope, "personalization"), [])
        self.assertEqual(len(self.service.store.samples(scope, "memory_ranking")), 1)
        self.assertEqual(self.service.store.training_jobs(scope), [])

    def test_old_settings_gain_safe_defaults_without_losing_custom_options(self):
        old = {key: value for key, value in DEFAULTS.items() if not key.startswith("behavior_") and not key.startswith("background_")}
        old["organization_id"] = "retained"
        with self.service.store.db() as db:
            db.execute("UPDATE meta SET value=? WHERE key='config'", (canonical(old),))
        current = self.service.store.config()
        self.assertEqual(current["organization_id"], "retained")
        self.assertFalse(current["behavior_enabled"])
        self.service.store.configure({"auto_promote": False})
        self.assertFalse(self.service.store.config()["auto_promote"])

    def test_pinned_run_cannot_reenable_current_learning_optout(self):
        captured = self.service.config()
        run_id = "a" * 32
        path = self.root / "runs" / run_id / "run.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"intelligence_contract": 1, "intelligence_config": captured}))
        self.service.configure({"enabled": False})
        result = self.service.record_feedback("memory_ranking", {"x": 1}, 1,
            run_id=run_id, evidence_ids=["verified:one"], auto_train=False)
        self.assertEqual(result["status"], "disabled")

    def test_real_audit_subprocess_queues_training_without_a_running_host(self):
        self.service.configure({"min_training_samples": 4})
        run_id = "a" * 32
        path = self.root / "runs" / run_id / "run.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"intelligence_contract": 1, "intelligence_config": self.service.config()}))
        with patch.object(self.service.learner, "train") as train:
            for index in range(8):
                result = self.service.record_feedback("memory_ranking", {"x": index % 2}, index % 2,
                    run_id=run_id, evidence_ids=["verified:" + str(index)], feedback_id="task:" + str(index))
            train.assert_not_called()
        self.assertEqual(result["training"]["status"], "queued")
        self.assertFalse(self.service.background.running)
        self.assertEqual(len(self.service.store.training_jobs(self.service.store.scope()["key"])), 1)

    def test_compaction_retains_evaluated_lineage_and_feedback_replay_protection(self):
        scope = self.populate()
        disabled = [row["id"] for row in self.service.algorithms()["algorithms"] if row["id"] != "content_recommendation"]
        self.service.configure({"disabled_algorithms": disabled})
        self.assertEqual(self.service.background.tick(resources=AVAILABLE)["state"], "completed")
        before = self.service.store.models(scope, include_state=True)
        with self.service.store.db() as db:
            receipts = db.execute("SELECT count(*) FROM feedback_receipts WHERE scope=?", (scope,)).fetchone()[0]
        result = self.service.dispatch("intelligence.compact", {"company": "client"})
        self.assertEqual(result["status"], "compacted")
        self.assertTrue(result["anti_replay_receipts_retained"])
        self.assertEqual(self.service.store.models(scope, include_state=True), before)
        for model in before:
            self.assertTrue(self.service.store.lineage_valid(scope, model))
        with self.service.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM feedback_receipts WHERE scope=?", (scope,)).fetchone()[0], receipts)

    def test_feature_mismatch_is_quarantined_without_breaking_status_or_reusing_model(self):
        scope = self.populate()
        disabled = [row["id"] for row in self.service.algorithms()["algorithms"] if row["id"] != "content_recommendation"]
        self.service.configure({"disabled_algorithms": disabled})
        self.assertEqual(self.service.background.tick(resources=AVAILABLE)["state"], "completed")
        with self.service.store.db() as db:
            row = db.execute("SELECT * FROM models WHERE scope=?", (scope,)).fetchone()
            value = json.loads(row["payload"])
            value["feature_version"] = 999
            old_identity = digest([scope, row["capability"], row["algorithm_id"], value])
            db.execute("UPDATE models SET id=?,payload=? WHERE id=?", (old_identity, canonical(value), row["id"]))
            db.execute("UPDATE champions SET model_id=? WHERE model_id=?", (old_identity, row["id"]))
        self.service.close()
        restarted = IntelligenceService(self.root)
        self.addCleanup(restarted.close)
        status = restarted.status("client")
        self.assertEqual(status["compatibility"]["incompatible_models"], 1)
        self.assertEqual(status["counts"]["active_models"], 0)
        self.assertEqual(restarted.store.model(scope, old_identity)["status"], "incompatible")
        self.assertEqual(restarted.store.champions(scope), [])
        with self.assertRaises(ValueError):
            restarted.learner.evaluate("client", old_identity)

    def test_maintenance_cancels_running_training_and_prevents_file_mutation_race(self):
        self.populate()
        self.service.background.resource_probe = lambda config: AVAILABLE
        entered, stopped = threading.Event(), threading.Event()
        def working(*args, **kwargs):
            entered.set()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not kwargs["cancelled"]():
                time.sleep(.01)
            stopped.set()
            return {"status": "cancelled", "models": []}
        with patch.object(self.service.background.learner, "train", side_effect=working):
            self.service.start_background(active_audit=lambda: False)
            self.assertTrue(entered.wait(3))
            with self.service.background.maintenance():
                self.assertTrue(stopped.is_set())
                self.assertFalse(self.service.background._tick_lock.acquire(blocking=False))
            self.service.background.close()

    def test_failed_database_initialization_always_closes_connection(self):
        connection = Mock()
        connection.execute.side_effect = sqlite3.DatabaseError("corrupt")
        with patch("getittaxed.intelligence.store.sqlite3.connect", return_value=connection):
            with self.assertRaises(sqlite3.DatabaseError):
                with self.service.store.db():
                    self.fail("Corrupt database was admitted")
        connection.close.assert_called_once()

    def test_memory_evidence_read_closes_connection_on_success_and_failure(self):
        memory = self.root / "memory" / "memory.sqlite3"
        memory.parent.mkdir()
        identity = "a" * 32
        with closing(sqlite3.connect(memory)) as db:
            db.execute("CREATE TABLE memory_entries(id TEXT,state TEXT,trust TEXT,scope TEXT,company TEXT,provenance TEXT)")
            db.execute("INSERT INTO memory_entries VALUES(?,?,?,?,?,?)", (identity, "active", "engine_verified", "company", "client", "{}"))
            db.commit()
        original = sqlite3.connect
        observed = []
        def tracked(*args, **kwargs):
            result = Mock(wraps=original(*args, **kwargs))
            observed.append(result)
            return result
        with patch("getittaxed.intelligence.service.sqlite3.connect", side_effect=tracked):
            self.assertTrue(self.service._memory_evidence_valid([identity], {"organization_id": "local", "user_id": "local", "company": "client"}))
            self.assertFalse(self.service._memory_evidence_valid(["b" * 32], {"organization_id": "local", "user_id": "local", "company": "client"}))
        self.assertEqual(len(observed), 2)
        for connection in observed:
            connection.close.assert_called_once()

    def test_separate_worker_can_be_cancelled_mid_training(self):
        executor = LocalExecutor()
        self.addCleanup(executor.close)
        started = time.monotonic()
        with self.assertRaises(LearningInterrupted):
            executor.execute(SlowFit(), "fit", [], timeout_ms=10000,
                cancelled=lambda: time.monotonic() - started > .5)
        self.assertLess(time.monotonic() - started, 3)
        self.assertIsNone(executor.process)

    def test_worker_startup_failure_distinguishes_closed_channel_with_safe_diagnostics(self):
        executor = LocalExecutor()
        self.addCleanup(executor.close)
        received, sent, process, context = Mock(), Mock(), Mock(), Mock()
        received.poll.return_value = True
        received.recv.side_effect = EOFError
        process.is_alive.return_value = False
        process.exitcode = 17
        context.Pipe.return_value = received, sent
        context.Process.return_value = process
        with patch("getittaxed.intelligence.runtime.mp.get_context", return_value=context):
            with self.assertRaisesRegex(RuntimeError, "closed its readiness channel.*17"):
                executor._start(timeout_ms=100)
        self.assertEqual(executor.last_startup["status"], "readiness_channel_closed")
        self.assertEqual(executor.last_startup["exit_code"], 17)
        self.assertEqual(executor.last_startup["budget_ms"], 100)
        self.assertGreaterEqual(executor.last_startup["elapsed_ms"], 0)
        self.assertIsNone(executor.process)
        process.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
