"""Behavioral learning gates: isolation, measured selection and long-term use."""
from __future__ import annotations

import copy
import json
import tempfile
import time
import unittest
import sys
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace

from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence.contracts import Algorithm, AlgorithmSpec
from getittaxed.intelligence.demo import synthetic_samples
from getittaxed.intelligence.registry import AlgorithmRegistry
from getittaxed.intelligence.store import canonical, digest


class SlowAlgorithm(Algorithm):
    spec = AlgorithmSpec("slow_test", "retrieval", ("retrieval_ranking",), complexity=0.)

    def run(self, payload, *, state=None, config=None):
        time.sleep(10)
        return {"scores": [1.], "status": "ok"}


class MemoryAlgorithm(Algorithm):
    spec = AlgorithmSpec("memory_test", "retrieval", ("retrieval_ranking",))

    def run(self, payload, *, state=None, config=None):
        block = bytearray(64 * 1024 * 1024)
        time.sleep(.2)
        return {"scores": [float(len(block))], "status": "ok"}


class LearningLifecycle(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.service = IntelligenceService(self.temporary.name)
        self.addCleanup(self.service.close)
        self.service.configure({"auto_learn": False, "max_algorithms": 1,
                                "max_runtime_ms": 3000, "min_training_samples": 8})

    def test_validate_learning_drafts_without_persisting_or_waking_training(self):
        original = self.service.config()
        with patch.object(self.service.background, "wake") as wake:
            for draft in ({"enabled": False}, {**original, "selection_mode": "sequence", "max_runtime_ms": 1800}):
                self.assertEqual(self.service.dispatch("intelligence.validate", {"config": draft}), {"valid": True})
            for draft in ([], {"unknown": True}, {"auto_learn": "false"}, {"max_runtime_ms": 0},
                          {"min_training_samples": original["max_training_samples"] + 1},
                          {"algorithm_parameters": {"test": {"access_token": "fixture"}}}):
                with self.subTest(draft=draft), self.assertRaises(ValueError):
                    self.service.dispatch("intelligence.validate", {"config": draft})
            with self.assertRaises(ValueError):
                self.service.dispatch("intelligence.validate", {"config": {}, "apply": True})
            wake.assert_not_called()
        self.assertEqual(self.service.config(), original)

    def teach(self, company="client", algorithm="online_sgd", count=32):
        for i, row in enumerate(synthetic_samples(count)):
            self.service.record_feedback("memory_ranking", row["x"], row["y"], company=company,
                run_id=row["group"], source="approved_preference", evidence_ids=["fixture:" + str(i)],
                feedback_id="fixture-" + str(i), auto_train=False)
        outcome = self.service.learner.train(company, "memory_ranking", algorithm)
        models = [m for m in outcome["models"] if m.get("status") == "active"]
        self.assertTrue(models, outcome)
        return models[0]

    def test_group_holdout_is_separate_and_current_model_is_used(self):
        model = self.teach()
        scope = self.service.store.scope("client")["key"]
        samples = {s["id"]: s for s in self.service.store.samples(scope, "memory_ranking")}
        self.assertFalse({samples[i]["group"] for i in model["training_ids"]} & {samples[i]["group"] for i in model["holdout_ids"]})
        current = {"items": [{"id": "unhelpful", "features": {"signal": 0, "score": .2, "prediction": .1}},
                              {"id": "helpful", "features": {"signal": 1, "score": .8, "prediction": .9}}]}
        result = self.service.request("memory_ranking", current, company="client")
        self.assertEqual(result["status"], "executed")
        self.assertEqual(result["ranking"][0], "helpful")
        self.assertEqual(result["model_versions"]["online_sgd"], model["id"])
        self.assertFalse(result["financial_authority"])

    def test_same_feedback_id_is_private_to_each_namespace(self):
        for organization in ("organization one", "organization two"):
            for user in ("user one", "user two"):
                self.service.configure({"organization_id": organization, "user_id": user})
                for company in ("same name", "another company"):
                    result = self.service.record_feedback("memory_ranking", {"x": 1}, 1,
                        company=company, run_id="group", source="approved_preference",
                        evidence_ids=["authorized:one"], feedback_id="same-external-id")
                    self.assertEqual(result["status"], "recorded")
                    self.assertEqual(self.service.status(company)["counts"]["feedback"], 1)

    def test_retraining_continues_past_bounded_window_and_restart(self):
        # Ten retained examples is deliberately not a multiple of the four-
        # example trigger. Window-size modulo would permanently stop learning.
        self.service.configure({"auto_learn": True, "max_training_samples": 10, "min_training_samples": 8, "replay_groups": 3})
        with patch.object(self.service.learner, "train", return_value={"status": "completed", "models": []}) as train:
            for i in range(50):
                self.service.record_feedback("memory_ranking", {"signal": i % 2}, i % 2,
                    company="client", run_id="group-" + str(i // 10), source="approved_preference",
                    evidence_ids=["authorized:" + str(i)], feedback_id=str(i), auto_train=(i + 1) % 5 == 0)
            self.assertGreaterEqual(train.call_count, 6)
        scope = self.service.store.scope("client")["key"]
        self.assertLessEqual(len(self.service.store.samples(scope, "memory_ranking")), 10)
        self.service.close()
        restarted = IntelligenceService(self.temporary.name)
        self.addCleanup(restarted.close)
        with patch.object(restarted.learner, "train", return_value={"status": "completed", "models": []}) as train:
            for i in range(50, 60):
                restarted.record_feedback("memory_ranking", {"signal": i % 2}, i % 2,
                    company="client", run_id="group-" + str(i // 10), source="approved_preference",
                    evidence_ids=["authorized:" + str(i)], feedback_id=str(i), auto_train=i == 59)
            self.assertEqual(train.call_count, 1)

    def test_large_latest_audit_retains_independent_replay_groups(self):
        self.service.configure({"max_training_samples": 12, "min_training_samples": 8, "replay_groups": 3})
        for group in range(3):
            for i in range(30):
                self.service.record_feedback("memory_ranking", {"signal": i % 2}, i % 2,
                    company="client", run_id="group-" + str(group), source="approved_preference",
                    evidence_ids=[f"authorized:{group}:{i}"], feedback_id=f"{group}:{i}", auto_train=False)
        rows = self.service.store.samples(self.service.store.scope("client")["key"], "memory_ranking")
        self.assertEqual(len(rows), 12)
        self.assertEqual({r["group"] for r in rows}, {"group-0", "group-1", "group-2"})
        result = self.service.learner.train("client", "memory_ranking", "online_sgd")
        self.assertTrue(any(m.get("status") == "active" for m in result["models"]), result)

    def test_measured_user_feedback_changes_algorithm_selection(self):
        self.service.configure({"selection_mode": "single", "exploration": 0., "latency_weight": 0.})
        payload = {"query": "stock quantity", "items": [{"id": "a", "text": "stock quantity"}, {"id": "b", "text": "unrelated travel"}]}
        first = self.service.request("retrieval_ranking", payload, company="client")
        self.assertEqual(first["status"], "executed")
        self.service.user_feedback("client", first["decision_id"], 0.)
        second = self.service.request("retrieval_ranking", payload, company="client")
        self.assertNotEqual(first["algorithms"], second["algorithms"])
        self.service.user_feedback("client", second["decision_id"], 1.)
        third = self.service.request("retrieval_ranking", payload, company="client")
        self.assertEqual(second["algorithms"], third["algorithms"])

    def test_ensemble_and_dependent_reranking_preserve_input_population(self):
        disabled = [row["id"] for row in self.service.algorithms()["algorithms"] if row["id"] not in {"bm25", "tfidf"}]
        self.service.configure({"selection_mode": "ensemble", "max_algorithms": 2, "disabled_algorithms": disabled})
        payload = {"query": "stock quantity", "items": [{"id": str(i), "text": "stock quantity evidence" if i < 3 else "unrelated travel " + str(i)} for i in range(10)]}
        original = copy.deepcopy(payload)
        ensemble = self.service.request("retrieval_ranking", payload, company="ensemble")
        self.assertEqual(len(ensemble["results"]), 2, ensemble)
        self.service.configure({"selection_mode": "sequence", "algorithm_parameters": {"bm25": {"rerank_items": 2}, "tfidf": {"rerank_items": 2}}})
        chain = self.service.request("retrieval_ranking", payload, company="sequence")
        self.assertEqual(len(chain["results"]), 2, chain)
        self.assertEqual(len(chain["results"][-1]["item_ids"]), 2)
        self.assertEqual(set(chain["ranking"]), {str(i) for i in range(10)})
        self.assertEqual(payload, original)

    def test_slow_adapter_is_stopped_and_next_request_recovers(self):
        registry = AlgorithmRegistry([SlowAlgorithm()])
        slow = IntelligenceService(Path(self.temporary.name) / "slow", registry=registry)
        self.addCleanup(slow.close)
        slow.configure({"max_runtime_ms": 25, "max_algorithms": 1})
        began = time.monotonic()
        result = slow.request("retrieval_ranking", {"items": [{"id": "one"}]})
        self.assertEqual(result["status"], "fallback")
        self.assertTrue(any("time budget" in error["reason"] for error in result["errors"]), result)
        self.assertLess(time.monotonic() - began, 8)
        self.assertIsNone(slow.executor.process)
        from getittaxed.intelligence.algorithms.retrieval import Retrieval
        registry.register(Retrieval("bm25"))
        slow.configure({"max_runtime_ms": 3000, "disabled_algorithms": ["slow_test"]})
        result = slow.request("retrieval_ranking", {"query": "stock", "items": [{"id": "one", "text": "stock"}]})
        self.assertEqual(result["status"], "executed", result)

    def test_sequence_keeps_entity_pairs_bound_to_their_item_ids(self):
        keep = {"levenshtein", "jaro_winkler"}
        self.service.configure({"selection_mode": "sequence", "max_algorithms": 2,
            "disabled_algorithms": [a["id"] for a in self.service.algorithms()["algorithms"] if a["id"] not in keep],
            "algorithm_parameters": {name: {"rerank_items": 2} for name in keep}})
        result = self.service.request("entity_resolution", {
            "items": [{"id": "bad"}, {"id": "close"}, {"id": "exact"}],
            "pairs": [["stock", "zzzzz"], ["stock", "stoke"], ["stock", "stock"]]})
        self.assertEqual(len(result["results"]), 2, result)
        self.assertEqual(result["results"][1]["item_ids"], ["exact", "close"])
        self.assertEqual(result["results"][1]["output"]["scores"][0], 1.)
        self.assertEqual(result["ranking"][0], "exact")
        self.assertEqual(set(result["ranking"]), {"bad", "close", "exact"})

    @unittest.skipUnless(sys.platform.startswith("linux") or sys.platform == "win32", "Sampled RSS guard uses native Windows/Linux APIs")
    def test_worker_memory_budget_stops_large_adapter(self):
        service = IntelligenceService(Path(self.temporary.name) / "memory-bound", registry=AlgorithmRegistry([MemoryAlgorithm()]))
        self.addCleanup(service.close)
        service.configure({"max_memory_mb": 16, "resource_adaptation": False, "max_runtime_ms": 3000})
        result = service.request("retrieval_ranking", {"items": [{"id": "one"}]})
        self.assertEqual(result["status"], "fallback")
        self.assertTrue(any("memory budget" in error["reason"] for error in result["errors"]), result)
        self.assertIsNone(service.executor.process)

    def test_measured_memory_reserve_applies_without_changing_saved_settings(self):
        from getittaxed.intelligence import resources
        observed = {"available_bytes": 400 * 1024 * 1024, "available_cores": 1, "warnings": []}
        with patch.object(resources, "_cache", observed), patch.object(resources, "_cache_time", time.monotonic()):
            result = resources.resources(self.service.config())
        self.assertEqual(result["worker_memory_budget_bytes"], 144 * 1024 * 1024)
        self.assertEqual(self.service.config()["max_memory_mb"], 1024)

    def test_model_parameters_are_pinned_and_tampering_abstains(self):
        model = self.teach(algorithm="naive_bayes")
        current = {"items": [{"id": "one", "features": synthetic_samples()[1]["x"]}]}
        first = self.service.request("memory_ranking", current, company="client")
        self.service.configure({"algorithm_parameters": {"naive_bayes": {"alpha": 1000000}}})
        second = self.service.request("memory_ranking", current, company="client")
        self.assertEqual(first["scores"], second["scores"])
        with self.service.store.db() as db:
            row = db.execute("SELECT payload FROM models WHERE id=?", (model["id"],)).fetchone()
            payload = json.loads(row[0]); payload["parameters"]["alpha"] = 123
            db.execute("UPDATE models SET payload=? WHERE id=?", (canonical(payload), model["id"]))
        result = self.service.request("memory_ranking", current, company="client")
        self.assertEqual(result["status"], "fallback")
        self.assertIn("evaluation receipt changed", result["reason"])

    def test_active_models_use_current_resource_limits_with_original_hyperparameters(self):
        model = self.teach()
        original = copy.deepcopy(model["parameters"])
        self.service.configure({"max_memory_mb": 128, "memory_reserve_mb": 64, "max_items": 256,
                                "worker_startup_timeout_ms": 30000,
                                "algorithm_parameters": {"online_sgd": {"epochs": 100}}})
        self.service.executor.close()  # A persisted model must cold-start with the current operational budget.
        with patch.object(self.service.executor, "execute", wraps=self.service.executor.execute) as executed:
            result = self.service.request("memory_ranking", {"items": [{"id": "one", "features": synthetic_samples()[1]["x"]}]}, company="client")
            self.assertEqual(result["status"], "executed", result)
            used = executed.call_args.kwargs["config"]
        self.assertEqual(used["max_memory_mb"], 128)
        self.assertEqual(used["memory_reserve_mb"], 64)
        self.assertEqual(used["max_items"], 256)
        self.assertEqual(used["worker_startup_timeout_ms"], 30000)
        self.assertEqual(self.service.executor.last_startup["budget_ms"], 30000)
        self.assertEqual(used.get("epochs"), original.get("epochs"))
        self.assertEqual(model["parameters"], original)

    def test_active_learning_prioritizes_authorized_labels_not_ordinary_action_usefulness(self):
        for i, row in enumerate(synthetic_samples(32)):
            self.service.record_feedback("personalization", row["x"], row["y"], company="client", run_id=row["group"],
                source="approved_preference", evidence_ids=["usefulness:" + str(i)], auto_train=False)
        trained = self.service.learner.train("client", "personalization", "active_learning")
        self.assertTrue(any(m.get("status") == "active" for m in trained["models"]), trained)
        payload = {"items": [{"id": "uncertain", "features": {"signal": .5, "score": .5, "prediction": .5}},
                             {"id": "certain", "features": synthetic_samples()[1]["x"]}]}
        ordinary = self.service.request("personalization", payload, company="client")
        self.assertNotIn("active_learning", ordinary["algorithms"])
        review = self.service.request("personalization", {**payload, "goal": "request_authorized_labels"}, company="client")
        self.assertEqual(review["algorithms"], ["active_learning"])
        self.assertEqual(review["ranking"][0], "uncertain")
        self.assertFalse(review["financial_authority"])

    def test_decision_history_does_not_copy_current_document_text(self):
        secret_text = "private-customer-text-do-not-retain-523678"
        result = self.service.request("retrieval_ranking", {"query": "private", "items": [{"id": "evidence-1", "text": secret_text}]})
        events = self.service.dispatch("intelligence.events", {})
        self.assertEqual(result["status"], "executed")
        self.assertNotIn(secret_text, json.dumps(events))
        self.assertIn("input_sha256", events["events"][0])

    def test_no_label_diversity_cannot_claim_a_trained_improvement(self):
        for i in range(24):
            self.service.record_feedback("memory_ranking", {"signal": i % 2}, 1, company="client",
                run_id="audit-" + str(i // 4), source="approved_preference", evidence_ids=["authorized:" + str(i)], auto_train=False)
        result = self.service.learner.train("client", "memory_ranking", "online_sgd")
        self.assertEqual(result["models"][0]["status"], "insufficient_label_variation")
        self.assertEqual(self.service.status("client")["counts"]["active_models"], 0)

    def test_export_import_requires_scope_match_and_explicit_review(self):
        self.teach()
        destination = Path(self.temporary.name) / "learning.json"
        self.service.export("client", destination)
        other = IntelligenceService(Path(self.temporary.name) / "other")
        self.addCleanup(other.close)
        with self.assertRaisesRegex(ValueError, "different user, organization or company"):
            other.import_data("wrong client", destination)
        result = other.import_data("client", destination)
        self.assertEqual(result["models_activated"], 0)
        self.assertEqual(other.status("client")["counts"]["feedback"], 0)
        other.import_data("client", destination, approve_preferences=True)
        self.assertGreater(other.status("client")["counts"]["feedback"], 0)
        self.assertEqual(other.status("client")["counts"]["active_models"], 0)

    def test_observed_drift_restores_better_previous_model(self):
        self.service.configure({"drift_window": 4, "drift_tolerance": .15,
                                "algorithm_parameters": {"online_sgd": {"epochs": 1, "learning_rate": .01}}})
        weak = self.teach()
        self.service.configure({"algorithm_parameters": {"online_sgd": {"epochs": 30, "learning_rate": .08}}})
        result = self.service.learner.train("client", "memory_ranking", "online_sgd")
        strong = next(m for m in result["models"] if m.get("status") == "active")
        self.assertLess(strong["metrics"]["loss"], weak["metrics"]["loss"])
        for i in range(8):
            row = synthetic_samples()[i % 2]
            self.service.record_feedback("memory_ranking", row["x"], row["y"] if i < 4 else 1 - row["y"],
                company="client", run_id="new-observation-" + str(i), source="approved_preference",
                evidence_ids=["observed:" + str(i)], feedback_id="drift:" + str(i), auto_train=False)
        scope = self.service.store.scope("client")["key"]
        drift = self.service.store.events(scope, 100, "drift")
        self.assertTrue(any(e.get("rollback", {}).get("model_id") == weak["id"] for e in drift), drift)
        self.assertEqual(self.service.store.champions(scope, "memory_ranking")[0]["id"], weak["id"])
        before = len(self.service.store.events(scope, 100, "prequential"))
        row = synthetic_samples()[1]
        self.service.record_feedback("memory_ranking", row["x"], 1 - row["y"], company="client",
            run_id="new-observation-7", source="approved_preference", evidence_ids=["observed:7"],
            feedback_id="drift:7", auto_train=False)
        self.assertEqual(len(self.service.store.events(scope, 100, "prequential")), before)

    def test_algorithm_implementation_change_requires_new_evaluation(self):
        model = self.teach()
        adapter = self.service.registry.get("online_sgd")
        adapter.spec = replace(adapter.spec, implementation_version=adapter.spec.implementation_version + 1)
        result = self.service.request("memory_ranking", {"items": [{"id": "one", "features": {"signal": 1}}]}, company="client")
        self.assertFalse(result["model_versions"])
        with self.assertRaisesRegex(ValueError, "valid local training lineage"):
            self.service.dispatch("intelligence.promote", {"company": "client", "model_id": model["id"]})

    def test_old_model_remains_evaluable_after_replay_groups_advance(self):
        model = self.teach()
        self.service.configure({"replay_groups": 3, "max_training_samples": 12})
        for i in range(32):
            row = synthetic_samples()[i % 2]
            self.service.record_feedback("memory_ranking", row["x"], row["y"], company="client",
                run_id="later-group-" + str(i // 4), source="approved_preference", evidence_ids=["later:" + str(i)], auto_train=False)
        result = self.service.learner.evaluate("client", model["id"])
        self.assertEqual(result["status"], "evaluated")
        self.assertEqual(result["metrics"], model["metrics"])

    def test_import_failure_rolls_back_every_row(self):
        self.teach()
        path = Path(self.temporary.name) / "learning-atomic.json"
        self.service.export("client", path)
        envelope = json.loads(path.read_text())
        duplicate = copy.deepcopy(envelope["payload"]["feedback"][0])
        duplicate["y"] = 1 - duplicate["y"]
        envelope["payload"]["feedback"].append(duplicate)
        envelope["sha256"] = digest(envelope["payload"])
        path.write_text(json.dumps(envelope))
        other = IntelligenceService(Path(self.temporary.name) / "other-import")
        self.addCleanup(other.close)
        with self.assertRaisesRegex(ValueError, "cannot change"):
            other.import_data("client", path, approve_preferences=True)
        with other.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM feedback").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM feedback_receipts").fetchone()[0], 0)

    def test_library_admission_and_credentials_cannot_be_overridden_in_parameters(self):
        for settings in ({"_dependency_paths": ["/unreviewed"]}, {"local_asset": {"path": "/unreviewed"}}, {"api_key": "private"}):
            with self.assertRaises(ValueError):
                self.service.configure({"algorithm_parameters": {"online_sgd": settings}})

    def test_finished_run_teaches_original_workspace_after_switch(self):
        self.service.configure({"organization_id": "original", "user_id": "first", "auto_learn": True})
        captured = self.service.config()
        run_id = "a" * 32
        path = Path(self.temporary.name) / "runs" / run_id / "run.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"intelligence_contract": 1, "intelligence_config": captured}))
        self.service.configure({"organization_id": "different", "user_id": "second"})
        self.service.record_feedback("memory_ranking", {"signal": 1}, 1, company="client", run_id=run_id,
            source="approved_preference", evidence_ids=["approved:one"], auto_train=False)
        self.assertEqual(self.service.status("client")["counts"]["feedback"], 0)
        original = self.service.store.scope("client", captured)
        self.assertEqual(self.service.store.counts(original["key"])["feedback"], 1)

    def test_personalized_desktop_suggestion_changes_after_real_choices(self):
        allowed = {"bm25", "content_recommendation"}
        disabled = [r["id"] for r in self.service.algorithms()["algorithms"] if r["id"] not in allowed]
        self.service.configure({"auto_learn": True, "selection_mode": "single", "exploration": 0.,
                                "latency_weight": 0., "disabled_algorithms": disabled})
        actions = [{"id": "review", "label": "Review choices"}, {"id": "train", "label": "Train models"}]
        for index in range(8):
            result = self.service.recommendations("client", actions)
            self.service.preference("client", result["decision_id"], "train")
        after = self.service.recommendations("client", actions)
        self.assertTrue(after["learned"], after)
        self.assertEqual(after["ranking"][0], "train")
        self.assertEqual(after["actions_performed"], 0)
        with self.assertRaisesRegex(ValueError, "actually presented"):
            self.service.preference("client", after["decision_id"], "delete-all")


if __name__ == "__main__":
    unittest.main()
