"""Metrics distinguish probabilities, ordinal ranks, rewards and durations."""
from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence.contracts import Algorithm, AlgorithmSpec
from getittaxed.intelligence.evaluation import (IncompatiblePrediction, InsufficientComparisons,
    baseline_predictions, evaluation_contract, extra_metrics, measured_loss, prediction_values)
from getittaxed.intelligence.registry import AlgorithmRegistry


def samples(labels, group="query"):
    return [{"id": str(index), "x": {"signal": label}, "y": label, "group": group}
            for index, label in enumerate(labels)]


class TypedMetricTests(unittest.TestCase):
    def test_numeric_multiclass_uses_canonical_labels_not_positive_probability(self):
        training, held = samples([0, 1, 2]), samples([0., 1., 2.], "later")
        output = {"labels": ["0", "1.0", "2"], "scores": [.01, .98, .01],
                  "score_kind": "model_probability_uncalibrated",
                  "details": {"classes": ["0", "1", "2"], "class_scores": [[.98, .01, .01], [.01, .98, .01], [.01, .01, .98]]}}
        metric = evaluation_contract("classification", training, held, [(list(range(3)), output)])
        self.assertEqual("classification_error", metric["loss_kind"])
        values = prediction_values(output, [row["y"] for row in held], target_kind="classification", metric=metric)
        self.assertEqual(0., measured_loss(held, values, metric))
        self.assertAlmostEqual(2 / 3, measured_loss(held, baseline_predictions(metric, 3), metric))

    def test_binary_metric_requires_real_probability_and_never_clips_a_margin(self):
        rows = samples([0, 1])
        output = {"scores": [-100., 100.], "score_kind": "learned_rank_margin"}
        with self.assertRaises(IncompatiblePrediction):
            prediction_values(output, [0, 1], target_kind="classification", metric={"loss_kind": "brier"})
        with self.assertRaises(IncompatiblePrediction):
            measured_loss(rows, [-100., 100.], {"loss_kind": "brier"})
        with self.assertRaises(IncompatiblePrediction):
            evaluation_contract("classification", rows, rows,
                [([0, 1], {**output, "labels": ["0", "1"], "score_kind": "model_probability_uncalibrated"})])

    def test_ranking_is_query_relative_scale_invariant_and_has_a_tied_baseline(self):
        rows = samples([0, 1, 2]) + [{**row, "id": "other-" + row["id"]} for row in samples([0, 1], "other")]
        metric = evaluation_contract("ranking", rows, rows, [])
        self.assertEqual("grouped_pairwise_error", metric["loss_kind"])
        self.assertEqual(0., measured_loss(rows, [-100, 10, 900, -7, 50], metric))
        self.assertEqual(0., measured_loss(rows, [1100, 1210, 2100, 1193, 1250], metric))
        self.assertEqual(.5, measured_loss(rows, baseline_predictions(metric, len(rows)), metric))
        self.assertEqual(.5, measured_loss(rows, [-100, 10, 900, 50, -7], metric), "Each query contributes equally")
        self.assertEqual(1., measured_loss(rows, [100, -10, -900, 7, -50], metric))
        with self.assertRaises(InsufficientComparisons):
            evaluation_contract("ranking", samples([0, 1]), [{**row, "group": row["id"]} for row in samples([0, 1])], [])
        with self.assertRaises(InsufficientComparisons):
            evaluation_contract("ranking", samples([0, 1]),
                [{**row, "metadata": {"query_id": row["id"]}} for row in samples([0, 1])], [])

    def test_reward_evaluation_uses_expectation_not_exploration_score(self):
        rows = samples([0, 1])
        metric = evaluation_contract("reward", rows, rows, [])
        output = {"scores": [5., 8.], "predictions": [.1, .9], "score_kind": "reward_upper_confidence_bound"}
        values = prediction_values(output, [0, 1], target_kind="reward", metric=metric)
        self.assertAlmostEqual(.1, measured_loss(rows, values, metric))
        with self.assertRaises(IncompatiblePrediction):
            prediction_values({"scores": [5., 8.]}, [0, 1], target_kind="reward", metric=metric)

    def test_regression_scale_is_retained_training_scale_not_current_residual(self):
        training, held = samples([10., 20.]), samples([20., 50.], "later")
        metric = evaluation_contract("regression", training, held, [])
        self.assertEqual(10., metric["target_scale"])
        self.assertAlmostEqual(.1, measured_loss(held[:1], [19.], metric))
        self.assertEqual(3., measured_loss(held[1:], [20.], metric))
        self.assertAlmostEqual(3.2, measured_loss(held[1:], [18.], metric))

    def test_conformal_interval_score_penalizes_misses_and_reports_coverage(self):
        training, held = samples([0, 10, 20, 30]), samples([10, 20], "later")
        output = {"scores": [1, 1], "details": {"alpha": .1, "intervals": [[9, 11], [19, 21]]}}
        metric = evaluation_contract("interval", training, held, [([0, 1], output)])
        intervals = prediction_values(output, [10, 20], target_kind="interval", metric=metric)
        self.assertAlmostEqual(2 / 30, measured_loss(held, intervals, metric))
        self.assertEqual(1., extra_metrics(held, intervals, metric)["observed_coverage"])
        self.assertGreater(measured_loss(held, [[0, 0], [0, 0]], metric), 5.)
        with self.assertRaises(IncompatiblePrediction):
            prediction_values({"scores": [1, 1], "details": {"alpha": .1}}, [10, 20], target_kind="interval", metric=metric)


class InlineExecutor:
    """Controlled core-metric fixture; actual adapter math is still executed."""
    def __init__(self):
        self.calls = []

    def execute(self, adapter, action, payload, *, state=None, config=None, timeout_ms=None, deadline=None):
        self.calls.append((adapter.spec.id, action, copy.deepcopy(payload), copy.deepcopy(config)))
        return adapter.fit(payload, config=config, previous=state) if action == "fit" else adapter.run(payload, state=state, config=config)

    def close(self):
        pass


class ControlledRegression(Algorithm):
    """Predictable residuals isolate monitor/rollback math from model fitting."""
    spec = AlgorithmSpec("controlled_regression", "optimization", ("workload_prediction",), supervised=True,
                         target_kind="regression", min_samples=2)

    def fit(self, examples, *, config=None, previous=None):
        return {"slope": config["slope"]}

    def run(self, payload, *, state=None, config=None):
        predictions = [item["features"]["signal"] * state["slope"] for item in payload["items"]]
        return {"scores": predictions, "predictions": predictions, "score_kind": "predicted_duration", "higher_is_better": False}


class LearningMetricLifecycleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def service(self, algorithms=None):
        executor = InlineExecutor()
        service = IntelligenceService(self.root, registry=AlgorithmRegistry(algorithms), executor=executor)
        self.addCleanup(service.close)
        service.configure({"auto_learn": False, "min_training_samples": 8, "max_algorithms": 1})
        return service, executor

    @staticmethod
    def feedback(service, capability, *, groups=6, labels=(0, 1, 2), singleton=False):
        for group in range(groups):
            for index, label in enumerate(labels):
                service.record_feedback(capability, {"signal": index}, label, company="fixture",
                    run_id=f"query-{group}-{index}" if singleton else f"query-{group}", source="approved_preference",
                    evidence_ids=[f"fixture:{group}:{index}"], feedback_id=f"fixture:{group}:{index}", auto_train=False)

    def test_actual_multiclass_tree_is_promoted_and_reproduces_categorical_evaluation(self):
        from getittaxed.intelligence.algorithms.supervised import Trees
        service, _ = self.service([Trees()])
        self.feedback(service, "document_classification")
        result = service.learner.train("fixture", "document_classification", "decision_tree")
        model = next(model for model in result["models"] if model.get("status") == "active")
        self.assertEqual("classification_error", model["metrics"]["loss_kind"])
        self.assertEqual(0., model["metrics"]["loss"])
        self.assertEqual("evaluated", service.learner.evaluate("fixture", model["id"])["status"])

    def test_actual_pairwise_ranker_uses_query_metric_and_singletons_cannot_promote(self):
        from getittaxed.intelligence.algorithms.retrieval import PairwiseRanker
        service, _ = self.service([PairwiseRanker()])
        self.feedback(service, "memory_ranking")
        result = service.learner.train("fixture", "memory_ranking", "pairwise_ranker")
        model = next(model for model in result["models"] if model.get("status") == "active")
        self.assertEqual("grouped_pairwise_error", model["metrics"]["loss_kind"])
        self.assertEqual(0., model["metrics"]["loss"])
        self.assertEqual(.5, model["metrics"]["baseline_loss"])
        self.assertEqual("evaluated", service.learner.evaluate("fixture", model["id"])["status"])
        first = service.learner.observe_before_learning("fixture", "memory_ranking", {"signal": 0}, 0, [], "future-query")
        self.assertEqual("insufficient_comparisons", first[0]["status"])
        second = service.learner.observe_before_learning("fixture", "memory_ranking", {"signal": 2}, 2, [], "future-query")
        self.assertEqual(0., second[0]["error"])
        self.assertEqual(1, second[0]["comparable_pairs"])
        service.configure({"organization_id": "singletons"})
        self.feedback(service, "memory_ranking", singleton=True)
        rejected = service.learner.train("fixture", "memory_ranking", "pairwise_ranker")
        self.assertEqual("insufficient_comparisons", rejected["models"][0]["status"])
        self.assertEqual(0, service.status("fixture")["counts"]["active_models"])

    def test_champion_numbers_are_compared_only_under_a_common_metric_contract(self):
        from getittaxed.intelligence.algorithms.retrieval import PairwiseRanker
        from getittaxed.intelligence.algorithms.supervised import Linear
        service, _ = self.service([PairwiseRanker(), Linear()])
        self.feedback(service, "memory_ranking", labels=(0, 1))
        ranked = next(model for model in service.learner.train("fixture", "memory_ranking", "pairwise_ranker")["models"]
                      if model.get("status") == "active")
        classified = next(model for model in service.learner.train("fixture", "memory_ranking", "online_sgd")["models"]
                          if model.get("status") == "active")
        self.assertEqual("brier", classified["metrics"]["loss_kind"])
        self.assertEqual([], classified["metrics"]["champion_comparisons"])
        self.assertEqual(ranked["id"], classified["metrics"]["excluded_champion_comparisons"][0]["model_id"])
        again = service.learner.train("fixture", "memory_ranking", "pairwise_ranker")["models"][0]
        self.assertEqual("rejected", again["status"], "Equal ordering is not a demonstrated ranking improvement")
        self.assertEqual({"grouped_pairwise_error"}, {item["loss_kind"] for item in again["metrics"]["champion_comparisons"]})
        self.assertEqual({ranked["id"], classified["id"]}, {item["model_id"] for item in again["metrics"]["champion_comparisons"]})

    def test_actual_conformal_model_is_promoted_by_interval_score_not_width_as_prediction(self):
        from getittaxed.intelligence.algorithms.reliability import Calibration
        service, _ = self.service([Calibration("conformal_prediction")])
        service.configure({"algorithm_parameters": {"conformal_prediction": {"alpha": .2}}})
        for group in range(8):
            for target in range(4):
                service.record_feedback("reliability", {"prediction": target + .25}, target, company="fixture",
                    run_id=f"query-{group}", source="approved_preference", evidence_ids=[f"fixture:{group}:{target}"], auto_train=False)
        outcome = service.learner.train("fixture", "reliability", "conformal_prediction")
        model = next(model for model in outcome["models"] if model.get("status") == "active")
        self.assertEqual("scaled_interval_score", model["metrics"]["loss_kind"])
        self.assertEqual(.8, model["metrics"]["nominal_coverage"])
        self.assertEqual(1., model["metrics"]["observed_coverage"])
        self.assertLess(model["metrics"]["loss"], model["metrics"]["baseline_loss"])
        self.assertEqual("evaluated", service.learner.evaluate("fixture", model["id"])["status"])

    def test_regression_drift_grows_on_fixed_scale_and_compares_previous_on_same_scale(self):
        service, executor = self.service([ControlledRegression()])
        service.configure({"auto_learn": True, "algorithm_parameters": {"controlled_regression": {"slope": 9.}},
                           "drift_window": 4, "drift_tolerance": .15})
        for group in range(6):
            for signal in (1, 2):
                service.record_feedback("workload_prediction", {"signal": signal}, 10. * signal, company="fixture",
                    run_id=f"query-{group}", source="observed_operation", evidence_ids=[f"duration:{group}:{signal}"], auto_train=False)
        weak = next(model for model in service.learner.train("fixture", "workload_prediction")["models"] if model.get("status") == "active")
        service.configure({"algorithm_parameters": {"controlled_regression": {"slope": 10.}}, "max_items": 3,
                           "max_memory_mb": 128, "memory_reserve_mb": 64, "resource_adaptation": False})
        strong = next(model for model in service.learner.train("fixture", "workload_prediction")["models"] if model.get("status") == "active")
        self.assertEqual(10., strong["metrics"]["target_scale"])
        self.assertEqual("scaled_absolute_error", strong["metrics"]["champion_comparisons"][0]["loss_kind"])
        previous = copy.deepcopy(service.store.model(service.store.scope("fixture")["key"], weak["id"]))
        previous["metrics"]["evaluation"]["target_scale"] = 1000.
        with patch.object(service.store, "previous_model", return_value=previous):
            results = [service.learner.observe_before_learning("fixture", "workload_prediction", {"signal": 2},
                       20. if index < 4 else 50., [], f"future-{index}")[0] for index in range(8)]
        self.assertEqual([0.] * 4 + [3.] * 4, [row["error"] for row in results])
        self.assertAlmostEqual(3.2, results[-1]["previous_error"])
        scope = service.store.scope("fixture")["key"]
        self.assertTrue(service.store.events(scope, 100, "drift"))
        old_model_calls = [config for identity, action, payload, config in executor.calls if action == "run" and config.get("slope") == 9.]
        self.assertTrue(any(config["max_items"] == 3 and config["max_memory_mb"] == 128 for config in old_model_calls))

    def test_monitor_history_exceeds_public_cap_and_keeps_model_metric_scope_boundaries(self):
        from getittaxed.intelligence.store import canonical
        service, _ = self.service([ControlledRegression()])
        with self.assertRaisesRegex(ValueError, "two drift windows"):
            service.configure({"max_events": 1000, "drift_window": 501})
        service.configure({"max_events": 1300, "drift_window": 600})
        scope = service.store.scope("fixture")["key"]
        foreign = service.store.scope("other-company")["key"]
        rows = [(f"retained-{index}", scope, "prequential", "workload_prediction", "fixture-time",
                 canonical({"model_id": "selected-model", "evaluation_contract": "selected-metric", "index": index}))
                for index in range(1200)]
        for identity, owner, model, metric, kind in (
            ("foreign-scope", foreign, "selected-model", "selected-metric", "prequential"),
            ("foreign-model", scope, "other-model", "selected-metric", "prequential"),
            ("foreign-metric", scope, "selected-model", "other-metric", "prequential"),
            ("foreign-kind", scope, "selected-model", "selected-metric", "decision"),
        ):
            rows.append((identity, owner, kind, "workload_prediction", "fixture-time",
                         canonical({"model_id": model, "evaluation_contract": metric, "index": -1})))
        with service.store.db() as db:
            db.executemany("INSERT INTO events(id,scope,kind,capability,created_at,payload) VALUES(?,?,?,?,?,?)", rows)
        self.assertEqual(1000, len(service.store.events(scope, 2000, "prequential")))
        history = service.store.monitor_history(scope, "selected-model", "selected-metric", 1200)
        self.assertEqual(list(reversed(range(1200))), [row["index"] for row in history])
        for limit in (0, 20001):
            with self.assertRaises(ValueError):
                service.store.monitor_history(scope, "selected-model", "selected-metric", limit)

    def test_interleaved_event_pruning_reports_insufficient_monitor_history(self):
        service, _ = self.service([ControlledRegression()])
        service.configure({"auto_learn": True, "algorithm_parameters": {"controlled_regression": {"slope": 10.}},
                           "max_events": 100, "drift_window": 4})
        for group in range(6):
            for signal in (1, 2):
                service.record_feedback("workload_prediction", {"signal": signal}, 10. * signal, company="fixture",
                    run_id=f"query-{group}", source="observed_operation", evidence_ids=[f"duration:{group}:{signal}"], auto_train=False)
        model = next(model for model in service.learner.train("fixture", "workload_prediction")["models"]
                     if model.get("status") == "active")
        scope = service.store.scope("fixture")["key"]
        for index in range(12):
            for unrelated in range(30):
                service.store.add_event(scope, "decision", "retrieval_ranking", {"fixture_index": [index, unrelated]})
            observation = service.learner.observe_before_learning("fixture", "workload_prediction", {"signal": 2},
                20. if index < 4 else 50., [], f"future-{index}")[0]
            self.assertEqual(model["id"], observation["model_id"])
            monitor = observation["drift_monitor"]
            self.assertEqual("insufficient_retained_history", monitor["status"])
            self.assertLess(monitor["retained_observations"], monitor["required_observations"])
            self.assertEqual(8, monitor["required_observations"])
        self.assertEqual(monitor, service.store.events(scope, 1, "prequential")[0]["drift_monitor"])
        self.assertFalse(service.store.events(scope, 100, "drift"))

    def test_sequence_evaluation_keeps_unrelated_audit_groups_separate(self):
        from getittaxed.intelligence.algorithms.sequence import HiddenMarkov
        adapter = HiddenMarkov()
        service, executor = self.service([adapter])
        training = [{**row, "id": f"{group}:{row['id']}", "x": {"same": 1}}
                    for group in range(4) for row in samples([0, 1], f"sequence-{group}")]
        state = adapter.fit(training)
        held = [{**row, "id": f"{group}:{row['id']}", "x": {"same": 1}}
                for group in range(2) for row in samples([0, 1], f"held-{group}")]
        outputs = service.learner._outputs(adapter, state, held, service.config())
        self.assertEqual([[0, 1], [2, 3]], [positions for positions, output in outputs])
        self.assertEqual(outputs[0][1]["details"]["class_scores"], outputs[1][1]["details"]["class_scores"])
        physical = [{**row, "group": "same-audit", "metadata": {"sequence_id": "table-" + str(index // 2),
                     "sequence_position": index % 2 + 1}} for index, row in enumerate(held)]
        outputs = service.learner._outputs(adapter, state, physical, service.config())
        self.assertEqual([[0, 1], [2, 3]], [positions for positions, output in outputs])
        physical[1]["metadata"]["sequence_position"] = 4
        outputs = service.learner._outputs(adapter, state, physical, service.config())
        self.assertEqual([[0], [1], [2, 3]], [positions for positions, output in outputs])


if __name__ == "__main__":
    unittest.main()
