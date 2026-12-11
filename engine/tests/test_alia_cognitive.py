"""Synthetic executable evidence for ALIA's shared cognitive boundaries."""
from __future__ import annotations

import copy
import json
import math
import tempfile
import unittest
import uuid

from getittaxed.intelligence.algorithms.advanced import (
    BayesianBootstrapEnsemble, FewShotPrototype, MarkovWorkflow, MatrixProfile, RobustPCA, TaskSimilarityPortfolio)
from getittaxed.intelligence.alia.automl import bayesian_search, hyperband, successive_halving
from getittaxed.intelligence.alia.bootstrap import _bundled_prior
from getittaxed.intelligence.alia.cognitive import CognitiveIntelligence
from getittaxed.intelligence.alia.optimization import resource_proposal, schedule_proposal
from getittaxed.intelligence.registry import AlgorithmRegistry
from getittaxed.intelligence.runtime import LearningInterrupted
from getittaxed.intelligence.service import IntelligenceService
from getittaxed.intelligence.source_index import SourceIndex, _member
from getittaxed.intelligence.store import DEFAULTS, canonical, digest


class InlineExecutor:
    """Deterministic unit harness; isolated-worker integration is tested separately."""
    def __init__(self):
        self.calls = []
        self.hook = None

    def execute(self, adapter, action, payload, *, state=None, config=None, timeout_ms=1000, cancelled=None, deadline=None):
        if cancelled is not None and cancelled():
            raise LearningInterrupted("Preempted synthetic experiment.")
        self.calls.append((adapter.spec.id, action, copy.deepcopy(payload)))
        if self.hook:
            self.hook(adapter, action, payload)
        if cancelled is not None and cancelled():
            raise LearningInterrupted("Preempted synthetic experiment.")
        return adapter.fit(payload, previous=state, config=config) if action == "fit" else adapter.run(payload, state=state, config=config)

    def close(self):
        pass


def source_fixture(label="Identifier", revision="a"):
    file_hash = digest(["synthetic-file", revision])
    return {"root": "/authorized/synthetic", "sha256": digest(["inventory", revision]), "index_version": "test-current",
            "files": [{"path": "/authorized/synthetic/source.csv", "sha256": file_hash, "status": "indexed"}],
            "tables": [{"id": "table-1", "path": "/authorized/synthetic/source.csv", "sheet": "Dynamic report", "sha256": file_hash,
                        "columns": [label, "Quantity"], "row_count": 12, "index_version": "test-current", "metadata": {}}], "errors": []}


def template_fixture(instruction="Review all supported quantities", revision="a"):
    return {"path": "/authorized/synthetic/template.xlsx", "sha256": digest(["template", revision]),
            "sheets": [{"name": "Renamable requirements", "cells": [
                {"address": "C8", "value": instruction}, {"address": "F20", "value": 17},
                {"address": "G20", "value": 31}, {"address": "G21", "value": None, "formula": "=G20"}]}]}


class AdvancedAlgorithms(unittest.TestCase):
    def test_existing_registry_is_preserved_and_real_advanced_methods_added(self):
        registry = AlgorithmRegistry()
        expected = {"few_shot_prototypes", "markov_workflow", "task_similarity_portfolio", "bayesian_bootstrap_ensemble", "matrix_profile", "robust_pca"}
        actual = {value["id"] for value in registry.catalogue(DEFAULTS)}
        self.assertTrue(expected <= actual)
        self.assertEqual(len(actual), 69)
        for original in ("online_sgd", "hidden_markov", "autoencoder", "sentence_transformer", "bayesian_optimization"):
            self.assertIn(original, actual)

    def test_few_shot_prototypes_transfer_features_without_old_labels(self):
        adapter = FewShotPrototype()
        old = adapter.fit([{"x": {"signal": value}, "y": "old_" + str(value), "group": str(index)}
                           for index, value in enumerate((0., 0.1, 1., 1.1))])
        new = adapter.fit([{"x": {"signal": 0.05}, "y": "first"}, {"x": {"signal": 1.05}, "y": "second"}], previous=old)
        self.assertEqual(old["basis"], new["basis"])
        self.assertTrue(new["feature_transfer"])
        self.assertFalse(new["label_transfer"])
        output = adapter.run({"items": [{"features": {"signal": .02}}, {"features": {"signal": 1.02}}]}, state=new)
        self.assertEqual(output["labels"], ["first", "second"])
        self.assertFalse(output["details"]["probabilities_calibrated"])

    def test_markov_predictions_are_conditional_transitions(self):
        adapter = MarkovWorkflow()
        rows = [{"x": {"previous_action": previous, "page": "audit"}, "y": following, "group": str(i)}
                for i in range(10) for previous, following in (("navigate_audit", "navigate_history"), ("navigate_reports", "report_open"))]
        state = adapter.fit(rows)
        output = adapter.run({"items": [{"features": {"previous_action": "navigate_audit", "page": "audit"}},
                                        {"features": {"previous_action": "navigate_reports", "page": "audit"}}]}, state=state)
        self.assertEqual(output["labels"], ["navigate_history", "report_open"])
        self.assertEqual(output["details"]["transition_support"], [10, 10])
        self.assertEqual(output["details"]["actions_performed"], 0)
        updated = adapter.fit([{ "x": {"previous_action": "navigate_audit", "page": "audit"}, "y": "report_open"}] * 30, previous=state)
        self.assertEqual(adapter.run({"items": [{"features": {"previous_action": "navigate_audit", "page": "audit"}}]}, state=updated)["labels"], ["report_open"])

    def test_portfolio_uses_similar_measured_task_contexts(self):
        adapter = TaskSimilarityPortfolio()
        rows = [{"x": {"algorithm": method, "size": size}, "y": reward, "group": f"g-{i}"}
                for i in range(6) for size, method, reward in ((1, "sparse", 1), (1, "dense", 0), (100, "sparse", 0), (100, "dense", 1))]
        state = adapter.fit(rows)
        output = adapter.run({"items": [{"features": {"algorithm": "sparse", "size": 1.1}},
                                        {"features": {"algorithm": "dense", "size": 1.1}}]}, state=state)
        self.assertGreater(output["scores"][0], output["scores"][1])
        self.assertFalse(output["details"]["causal_improvement_claim"])

    def test_group_bayesian_bootstrap_reports_uncertainty_without_coverage_claim(self):
        adapter = BayesianBootstrapEnsemble()
        rows = [{"x": {"signal": 1}, "y": index % 2, "group": str(index // 2)} for index in range(16)]
        state = adapter.fit(rows)
        self.assertEqual(state["independent_groups"], 8)
        result = adapter.run({"items": [{"features": {"signal": 1}}]}, state=state)
        self.assertAlmostEqual(result["predictions"][0], .5)
        self.assertFalse(result["details"]["coverage_guarantee"])
        self.assertNotIn("intervals", result["details"])
        state = adapter.fit([{ "x": {"signal": 1}, "y": index % 2, "group": str(index)} for index in range(16)])
        result = adapter.run({"items": [{"features": {"signal": 1}}]}, state=state)
        self.assertGreater(result["details"]["posterior_mean_variance"][0], 0)

    def test_exact_matrix_profile_retains_neighbor_and_exclusion_evidence(self):
        values = [0., 1., 0., -1.] * 8 + [0., 0., 8., 0.] + [0., 1., 0., -1.] * 8
        output = MatrixProfile().run({"values": values})
        self.assertEqual(output["status"], "ok")
        self.assertEqual(len(output["scores"]), len(values))
        details = output["details"]
        self.assertGreater(max(details["matrix_profile"][30:36]), max(details["matrix_profile"][:20]))
        self.assertTrue(all(abs(i - neighbor) > details["exclusion_zone"] for i, neighbor in enumerate(details["neighbor_start_indices"])))
        with self.assertRaises(ValueError):
            MatrixProfile().run({"values": [0.] * 1000}, config={"max_profile_samples": 32})

    def test_robust_pca_recovers_sparse_outlier_and_requires_convergence(self):
        current = [{"features": {"x": i % 5, "y": i % 5 + (20 if i == 29 else 0)}} for i in range(30)]
        output = RobustPCA().run({"items": current})
        self.assertEqual(output["status"], "ok")
        self.assertTrue(output["details"]["converged"])
        self.assertGreater(output["scores"][-1], 10 * max(output["scores"][:-1]))
        incomplete = RobustPCA().run({"items": current}, config={"iterations": 2})
        self.assertEqual(incomplete["status"], "insufficient_data")
        self.assertFalse(incomplete["scores"])


class CognitiveIntegration(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.executor = InlineExecutor()
        self.service = IntelligenceService(self.temporary.name, executor=self.executor)
        self.addCleanup(self.service.close)
        self.service.configure({"max_algorithms": 1, "min_training_samples": 8, "training_timeout_ms": 10000,
                                "max_training_samples": 256, "behavior_enabled": True, "background_learning": False})
        self.cognitive = CognitiveIntelligence(self.service)

    def teach(self, company="client", branch="", groups=10, *, varied=True, capability="document_classification"):
        for group in range(groups):
            for position in range(8):
                label = position % 2 if varied else (position // 2) % 2
                self.service.record_feedback(capability, {"signal": position % 2, "noise": group % 3 / 20}, label,
                    company=company, branch=branch, run_id="synthetic-run-" + str(group), evidence_ids=["verified-synthetic:" + str(group)],
                    feedback_id=f"example-{group}-{position}", source="verified_outcome", auto_train=False,
                    metadata={"branch": branch, "execution_mode": ("deterministic", "hybrid", "agentic")[group % 3]})

    def test_empty_branch_preserves_legacy_scope_and_branches_are_isolated(self):
        legacy = self.service.store.scope("Example")
        identity = {key: legacy[key] for key in ("installation", "organization_id", "user_id", "company")}
        self.assertEqual(legacy["key"], digest(identity))
        self.assertNotIn("branch", legacy)
        north = self.service.store.scope("Example", branch=" NORTH ")
        south = self.service.store.scope("Example", branch="South")
        self.assertNotEqual(north["key"], south["key"])
        self.assertEqual(north, self.service.store.scope("Example", {**self.service.config(), "_scope_branch": "north"}))

    def test_bootstrap_has_independent_synthetic_evaluation_without_client_feedback(self):
        before = self.service.store.counts(self.service.store.scope("client")["key"])["feedback"]
        result = self.cognitive.bootstrap({"company": "client", "execution_mode": "deterministic"})
        self.assertEqual(result["status"], "ready")
        prior = result["general_priors"][0]
        self.assertEqual(prior["correct"], prior["evaluated_items"])
        self.assertNotEqual(prior["training_sha256"], prior["evaluation_sha256"])
        self.assertFalse(prior["real_world_semantic_pretraining"])
        self.assertFalse(prior["provenance"]["third_party_weights"])
        self.assertTrue(prior["provenance"]["licence"])
        self.assertEqual(before, self.service.store.counts(self.service.store.scope("client")["key"])["feedback"])
        self.assertEqual(result["provider_calls"], 0)

    def test_current_discovery_active_questions_and_graph_have_no_financial_authority(self):
        result = self.cognitive.capture(company="client", branch="North", inventory=source_fixture(), template=template_fixture())
        self.assertEqual(result["status"], "captured")
        self.assertTrue(result["discovery"]["source_candidates"])
        self.assertNotIn("data_path", canonical(result))
        self.assertNotIn("/authorized/", canonical(result))
        graph = self.cognitive.knowledge({"company": "client", "branch": "north", "query": "Identifier"})
        self.assertTrue(graph["nodes"])
        self.assertTrue(graph["edges"])
        self.assertFalse(graph["current_evidence_validated"])
        scope = self.service.store.scope("client", branch="North")["key"]
        count = self.service.store.counts(scope)["feedback"]
        questions = self.cognitive.active_learning({"company": "client", "branch": "North"})
        self.assertTrue(questions["questions"])
        self.assertEqual(questions["labels_created"], 0)
        self.assertEqual(count, self.service.store.counts(scope)["feedback"])

    def test_graph_company_branch_user_and_stale_commitment_boundaries(self):
        self.cognitive.capture(company="client", branch="North", inventory=source_fixture("NorthField"), template=template_fixture())
        self.assertFalse(self.cognitive.knowledge({"company": "client", "branch": "South"})["nodes"])
        self.assertFalse(self.cognitive.knowledge({"company": "other", "branch": "North"})["nodes"])
        old = self.service.store.scope("client", branch="North")["key"]
        self.cognitive.capture(company="client", branch="North", inventory=source_fixture("ChangedField", "b"), template=template_fixture())
        self.assertFalse(self.cognitive.knowledge({"company": "client", "branch": "North", "source_hash": source_fixture()["sha256"]})["nodes"])
        self.service.configure({"user_id": "another-user"})
        self.assertFalse(self.cognitive.knowledge({"company": "client", "branch": "North"})["nodes"])
        with self.assertRaises(ValueError):
            self.cognitive.bootstrap({"company": "client", "branch": "North", "expected_scope": old})

    def test_revocation_removes_descendants_and_stale_replay_cannot_restore_them(self):
        self.cognitive.capture(company="client", inventory=source_fixture())
        scope = self.service.store.scope("client")["key"]
        result = self.cognitive.invalidate(scope, ["source:" + source_fixture()["sha256"]])
        self.assertGreater(result["graph_objects_invalidated"], 0)
        self.cognitive.capture(company="client", inventory=source_fixture())
        self.assertFalse(self.cognitive.knowledge({"company": "client"})["nodes"])
        before = self.cognitive.snapshot({"company": "client"})
        self.cognitive.forget(scope)
        with self.assertRaises(ValueError):
            self.cognitive.knowledge({"company": "client", "expected_epoch": before["epoch"]})

    def test_public_interface_cannot_assert_verified_sources_or_safety(self):
        for key in ("inventory", "template", "feedback", "verified", "evidence", "safety_passed", "model_state"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.cognitive.dispatch("intelligence.alia.bootstrap", {key: {"claimed": True}})
        with self.assertRaises(ValueError):
            self.cognitive.dispatch("intelligence.alia.execute_code", {})

    def test_graph_does_not_reuse_feedback_after_retention_removes_its_lineage(self):
        self.service.record_feedback("document_classification", {"signal": 1}, "record", company="client",
                                     evidence_ids=["synthetic-proof"], run_id="synthetic-run", auto_train=False)
        self.cognitive.capture(company="client")
        self.assertTrue(self.cognitive.knowledge({"company": "client"})["nodes"])
        scope = self.service.store.scope("client")["key"]
        with self.service.store.db() as db:
            db.execute("DELETE FROM feedback WHERE scope=?", (scope,))
        self.assertFalse(self.cognitive.knowledge({"company": "client"})["nodes"])

    def test_optional_pretrained_asset_is_not_claimed_without_provenance(self):
        scope = self.service.store.scope("client")
        result = self.cognitive.bootstrap_manager.evaluate_local_asset(scope, "sentence_transformer")
        self.assertEqual(result["status"], "missing_provenance")
        self.assertFalse(self.executor.calls)

    def test_workflow_learns_observed_navigation_and_opt_out_stops_personalization(self):
        for group in range(6):
            session = uuid.uuid4().hex
            events = [{"version": 1, "event_id": uuid.uuid4().hex, "session_id": session,
                       "kind": "navigation", "page": following, "previous_page": previous}
                      for previous, following in (("audit", "history"), ("providers", "runtime"))]
            self.service.behavior.record_batch({"company": "client", "events": events})
        synced = self.cognitive.observe_behavior({"company": "client"})
        self.assertEqual(synced["feedback_count"], 12)
        self.assertEqual(self.cognitive.observe_behavior({"company": "client"})["feedback_count"], 0)
        trained = self.service.learner.train("client", "workflow_prediction", "markov_workflow")
        self.assertTrue(any(row.get("status") == "active" for row in trained["models"]), trained)
        request = {"company": "client", "page": "audit", "actions": [{"id": "navigate_providers"}, {"id": "navigate_history"}]}
        result = self.cognitive.recommend(request)
        self.assertTrue(result["learned"], result)
        self.assertEqual(result["ranking"][0], "navigate_history")
        self.assertEqual(result["actions_performed"], 0)
        self.service.configure({"behavior_enabled": False})
        result = self.cognitive.recommend(request)
        self.assertFalse(result["learned"])
        self.assertEqual(self.cognitive.observe_behavior({"company": "client"})["status"], "disabled")

    def test_nested_automl_promotes_through_existing_store_and_reproduces_evaluation(self):
        self.teach()
        result = self.cognitive.optimize({"company": "client", "capability": "document_classification", "algorithm_ids": ["few_shot_prototypes"]})
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["models"][0]["status"], "active")
        scope = self.service.store.scope("client")["key"]
        model = self.service.store.model(scope, result["models"][0]["id"])
        self.assertFalse(set(model["training_ids"]) & set(model["holdout_ids"]))
        self.assertTrue(set(model["metrics"]["search_validation_ids"]) <= set(model["training_ids"]))
        for identifier, action, payload in self.executor.calls:
            if action == "fit" and identifier == "few_shot_prototypes":
                self.assertFalse(set(model["holdout_ids"]) & {row["id"] for row in payload})
        self.assertEqual(self.service.learner.evaluate("client", model["id"])["status"], "evaluated")
        again = self.cognitive.optimize({"company": "client", "capability": "document_classification", "algorithm_ids": ["few_shot_prototypes"]})
        self.assertTrue(again["reused_receipt"])
        fresh = self.cognitive.optimize({"company": "client", "capability": "document_classification", "method": "bayesian", "algorithm_ids": ["few_shot_prototypes"]})
        self.assertEqual(fresh["status"], "fresh_holdout_required")

    def test_feature_transfer_keeps_original_basis_and_independent_final_lineage(self):
        self.teach(groups=6)
        trained = self.service.learner.train("client", "document_classification", "few_shot_prototypes")
        scope = self.service.store.scope("client")["key"]
        source = self.service.store.model(scope, trained["models"][0]["id"])
        self.teach(groups=14)
        result = self.cognitive.dispatch("intelligence.alia.transfer", {"company": "client",
            "capability": "document_classification", "basis_model_id": source["id"]})
        self.assertEqual(result["status"], "completed", result)
        transferred = self.service.store.model(scope, result["models"][0]["id"])
        self.assertEqual(transferred["state"]["basis"], source["state"]["basis"])
        self.assertTrue(transferred["state"]["feature_transfer"])
        self.assertTrue(set(source["training_ids"]) <= set(transferred["training_ids"]))
        self.assertFalse(set(source["training_ids"] + source["holdout_ids"]) & set(transferred["holdout_ids"]))
        self.assertEqual(self.service.learner.evaluate("client", transferred["id"])["status"], "evaluated")

    def test_task_portfolio_learns_only_actual_per_algorithm_attribution_receipts(self):
        scope = self.service.store.scope("client")["key"]
        decision = self.service.request("retrieval_ranking", {"query": "quantity", "items": [
            {"id": "relevant", "text": "quantity evidence"}, {"id": "unrelated", "text": "travel"}]}, company="client", run_id="verified-run")
        retained = self.service.store.event(scope, decision["decision_id"])
        algorithm = decision["algorithms"][0]
        self.service.orchestrator.strategies.observe(scope, "retrieval_ranking", retained, 1.,
            algorithm_rewards={algorithm: .75}, receipt="verified-use", source="verified_candidate_use", evidence_ids=["observed-verification"])
        synced = self.cognitive.observe_strategies({"company": "client"})
        self.assertEqual(synced["feedback_count"], 1)
        samples = self.service.store.samples(scope, "strategy_selection")
        self.assertEqual(samples[0]["y"], .75)
        self.assertEqual(samples[0]["group"], "verified-run")
        self.assertEqual(samples[0]["x"]["algorithm_id"], algorithm)
        self.assertEqual(self.cognitive.observe_strategies({"company": "client"})["feedback_count"], 0)
        self.service.orchestrator.strategies.observe(scope, "retrieval_ranking", retained, 1.,
            algorithm_rewards={}, receipt="whole-strategy-only", source="explicit_user_usefulness", evidence_ids=["explicit-choice"])
        self.assertEqual(self.cognitive.observe_strategies({"company": "client"})["feedback_count"], 0)
        self.assertEqual(self.cognitive.observe_strategies({"company": "client"}, cancelled=lambda: True)["status"], "cancelled")

    def test_all_modes_and_branch_models_use_the_same_verified_lifecycle(self):
        for mode, method in (("deterministic", "successive_halving"), ("hybrid", "hyperband"), ("agentic", "bayesian")):
            with self.subTest(mode=mode):
                self.teach(mode, branch="north")
                result = self.cognitive.optimize({"company": mode, "branch": "north", "execution_mode": mode,
                    "capability": "document_classification", "algorithm_ids": ["few_shot_prototypes"], "method": method})
                self.assertEqual(result["status"], "completed", result)
                self.assertTrue(self.service.store.champions(self.service.store.scope(mode, branch="north")["key"]))
                self.assertFalse(self.service.store.champions(self.service.store.scope(mode, branch="south")["key"]))
                self.assertFalse(self.service.store.champions(self.service.store.scope(mode)["key"]))

    def test_cancelled_and_scope_changed_search_cannot_promote(self):
        self.teach()
        result = self.cognitive.optimize({"company": "client", "capability": "document_classification", "algorithm_ids": ["few_shot_prototypes"]}, cancelled=lambda: True)
        self.assertEqual(result["status"], "cancelled")
        scope = self.service.store.scope("client")["key"]
        self.assertFalse(self.service.store.champions(scope))
        changed = False
        def switch(adapter, action, payload):
            nonlocal changed
            if action == "fit" and not changed:
                changed = True
                self.service.store.configure({"user_id": "other"})
        self.executor.hook = switch
        result = self.cognitive.optimize({"company": "client", "capability": "document_classification", "algorithm_ids": ["few_shot_prototypes"]})
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(self.service.store.champions(scope))

    def test_forget_during_search_cannot_resurrect_experiment_or_model(self):
        self.teach()
        scope = self.service.store.scope("client")["key"]
        def forget(adapter, action, payload):
            if action == "fit":
                self.cognitive.forget(scope)
                self.service.store.forget(scope)
        self.executor.hook = forget
        result = self.cognitive.optimize({"company": "client", "capability": "document_classification", "algorithm_ids": ["few_shot_prototypes"]})
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(self.service.store.champions(scope))
        self.assertFalse(self.cognitive.automl.history(scope))

    def test_uninformative_candidate_is_rejected_without_changing_configuration(self):
        self.teach(varied=False)
        before = self.service.config()
        result = self.cognitive.optimize({"company": "client", "capability": "document_classification", "algorithm_ids": ["few_shot_prototypes"]})
        self.assertEqual(result["status"], "rejected", result)
        self.assertFalse(self.service.store.champions(self.service.store.scope("client")["key"]))
        self.assertEqual(before, self.service.config())

    def test_incremental_source_and_cache_proposals_use_existing_member_commitments(self):
        index = SourceIndex(self.service.store)
        scope = self.service.store.scope("client")["key"]
        inventory = source_fixture()
        table = inventory["tables"][0]
        with self.service.store.db() as db:
            collection, generation, _ = index._begin(db, scope, inventory, ())
        member = _member(table)
        with self.service.store.db() as db:
            db.execute("INSERT INTO source_members VALUES(?,?,?,?,?,?)", (scope, collection, table["id"], member, generation, "{}"))
            db.execute("INSERT INTO source_progress VALUES(?,?,?,?,?,?,?)", (scope, collection, table["id"], member, 4, 4, 0))
            db.execute("INSERT INTO source_items VALUES(?,?,?,?,?,?,?)", (scope, collection, "current", table["id"], member, "{}", 10.))
            db.execute("INSERT INTO source_items VALUES(?,?,?,?,?,?,?)", (scope, collection, "stale", table["id"], "old", "{}", 20.))
        plan = self.cognitive.operations.incremental_plan(scope, inventory)
        self.assertEqual(plan["reusable"], [table["id"]])
        self.assertEqual(plan["resume_coverage"][0]["visited"], 4)
        changed = self.cognitive.operations.incremental_plan(scope, source_fixture(revision="b"))
        self.assertEqual(len(changed["refresh"]), 1)
        cache = self.cognitive.operations.cache_plan(scope)
        self.assertEqual(cache["eviction_candidates"], [{"id": "stale", "bytes": 2, "reason": "stale_member"}])
        self.assertFalse(cache["index_mutated"])
        protected = self.cognitive.operations.cache_plan(scope, pinned_ids=["stale"])
        self.assertFalse(protected["eviction_candidates"])
        # A removed table can retain its member row while the collection has
        # advanced to another inventory generation. It is stale even when the
        # old row's content member still equals the cached item's member.
        with self.service.store.db() as db:
            index._begin(db, scope, source_fixture(revision="b"), ())
        changed_generation = self.cognitive.operations.cache_plan(scope)
        self.assertEqual({row["id"] for row in changed_generation["eviction_candidates"]}, {"current", "stale"})
        protected_generation = self.cognitive.operations.cache_plan(scope, pinned_ids=["current"])
        self.assertEqual([row["id"] for row in protected_generation["eviction_candidates"]], ["stale"])


class ExperimentScheduling(unittest.TestCase):
    def test_successive_halving_and_hyperband_spend_measured_resources(self):
        candidates = [{"id": str(i), "algorithm_id": "method", "parameters": {"setting": i}} for i in range(9)]
        def evaluate(candidate, resource):
            return {"status": "evaluated", "candidate_id": candidate["id"], "resource_groups": resource,
                    "loss": abs(int(candidate["id"]) - 3) + 1 / resource}
        for method in (successive_halving, hyperband, bayesian_search):
            with self.subTest(method=method.__name__):
                result = method(candidates, evaluate, max_resource=18, trial_limit=24)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["winner"]["id"], "3")
                self.assertLessEqual(len(result["trials"]), 24)
        limited = successive_halving(candidates, evaluate, max_resource=18, trial_limit=1)
        self.assertEqual(limited["status"], "budget_reached")
        self.assertIsNone(limited["winner"])

    def test_resource_proposals_preserve_unknowns_audit_priority_and_battery(self):
        self.assertEqual(resource_proposal(DEFAULTS, {})["status"], "unknown")
        observed = {"available_cores": 4, "available_bytes": 8 * 1024**3, "cpu_percent": 20, "on_battery": True, "battery_percent": 5}
        self.assertEqual(resource_proposal(DEFAULTS, observed)["reason"], "battery_reserve")
        self.assertEqual(resource_proposal(DEFAULTS, observed, audit_active=True)["reason"], "audit_priority")
        observed["battery_percent"] = 80
        proposal = resource_proposal(DEFAULTS, observed)
        self.assertGreater(proposal["recommended_workers"], 0)
        self.assertFalse(proposal["configuration_changed"])
        self.assertEqual(proposal["gpu_routing"], "worker_native_admission_required")
        self.assertFalse(proposal["gpu_execution_verified"])

    def test_queue_priority_keeps_audits_first_without_starting_work(self):
        result = schedule_proposal([{"id": "optional", "kind": "training", "state": "queued", "created_epoch": 1},
                                    {"id": "audit", "kind": "audit", "state": "queued", "created_epoch": 100},
                                    {"id": "blocked", "kind": "recovery", "state": "queued", "dependencies_ready": False}], now_epoch=200)
        self.assertEqual(result["ranking"][0], "audit")
        self.assertEqual(result["jobs_started"], 0)
        self.assertEqual(result["deferred"][0]["id"], "blocked")


if __name__ == "__main__":
    unittest.main()
