"""Behavioral evidence for the actual algorithms, using only synthetic inputs."""
from __future__ import annotations

import json
import itertools
import math
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from getittaxed.intelligence.algorithms import get_algorithms
from getittaxed.intelligence.algorithms.common import query_groups, sequence_groups, solve
from getittaxed.intelligence.algorithms.optional import Boosting, CRF, NeuralText, local_asset
from getittaxed.intelligence.algorithms.relationships import jaro_winkler, levenshtein


def samples(count=40):
    return [{"x": {"signal": float(i % 2), "other": i % 3 / 10, "score": .8 if i % 2 else .2,
                    "prediction": .9 if i % 2 else .1}, "y": i % 2, "group": "audit-" + str(i // 8),
             "arm": "preferred" if i % 2 else "unhelpful"} for i in range(count)]


def payload_for(identifier):
    rows = samples(40)
    current = [{"id": "preferred" if i % 2 else "unhelpful", "text": "matching inventory evidence" if i % 2 else "unrelated travel document",
                "features": row["x"]} for i, row in enumerate(rows)]
    payload = {"items": current, "query": "inventory evidence", "values": [0.] * 40 + [1.] * 40,
               "pairs": [["North Company", "North Company"], ["North Company", "Unrelated"]],
               "transactions": [["x", "y"], ["x", "y"], ["x", "z"], ["y", "z"]],
               "query_features": rows[1]["x"]}
    if identifier == "hungarian":
        payload["matrix"] = [[4, 1, 3], [2, 0, 5], [3, 2, 2]]
    if identifier in {"seasonal_decomposition", "change_point", "cusum", "ewma"}:
        payload["values"] = [float(i % 4) for i in range(24)] + [10 + float(i % 4) for i in range(24)]
    return payload


class IntelligenceAlgorithms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.adapters = {a.spec.id: a for a in get_algorithms()}

    def test_all_bundled_adapters_execute_real_fit_or_current_evidence(self):
        domains = set()
        for identifier, adapter in self.adapters.items():
            if adapter.spec.backend != "builtin":
                continue
            with self.subTest(algorithm=identifier):
                domains.add(adapter.spec.domain)
                self.assertTrue(adapter.availability()["available"])
                state = adapter.fit(samples()) if adapter.spec.supervised else None
                if state is not None:
                    json.dumps(state, allow_nan=False)
                output = adapter.run(payload_for(identifier), state=state)
                self.assertEqual(output["status"], "ok", output)
                self.assertTrue(output["scores"], output)
                self.assertTrue(all(math.isfinite(x) for x in output["scores"]))
                json.dumps(output, allow_nan=False)
        self.assertEqual(domains, {"document", "spreadsheet", "semantic", "retrieval", "relationships", "analytics", "patterns", "temporal", "continual", "reliability", "personalization", "optimization"})

    def test_classifiers_learn_unseen_feature_combinations(self):
        for identifier in ("naive_bayes", "online_sgd", "ftrl", "passive_aggressive", "linear_svm", "decision_tree", "random_forest", "extra_trees"):
            with self.subTest(algorithm=identifier):
                algorithm = self.adapters[identifier]
                state = algorithm.fit(samples())
                prediction = algorithm.run({"items": [{"features": {"signal": 0, "other": .17, "score": .25, "prediction": .12}},
                                                      {"features": {"signal": 1, "other": .13, "score": .75, "prediction": .88}}]}, state=state)
                self.assertEqual(prediction["labels"], ["0", "1"])
                self.assertLess(prediction["scores"][0], prediction["scores"][1])

    def test_online_state_changes_and_roundtrips_without_pickle(self):
        algorithm = self.adapters["online_sgd"]
        state = algorithm.fit(samples())
        future = [{"features": {"signal": 1, "score": .8, "prediction": .9}}]
        before = algorithm.run({"items": future}, state=state)["scores"][0]
        corrected = [{"x": row["x"], "y": 1 - row["y"], "group": "new-audit"} for row in samples()]
        updated = algorithm.fit(corrected, previous=state)
        after = algorithm.run({"items": future}, state=json.loads(json.dumps(updated)))["scores"][0]
        self.assertLess(after, before)
        self.assertEqual(updated["samples"], 80)

    def test_retrieval_prefers_relevant_current_documents(self):
        payload = {"query": "inventory quantity", "items": [{"id": "good", "text": "inventory quantity stock evidence"}, {"id": "bad", "text": "travel holiday calendar"}]}
        for identifier in ("bm25", "tfidf", "minhash", "lsh", "rrf", "latent_semantic"):
            with self.subTest(algorithm=identifier):
                scores = self.adapters[identifier].run(payload)["scores"]
                self.assertGreater(scores[0], scores[1])

    def test_pairwise_model_needs_within_group_comparisons(self):
        algorithm = self.adapters["pairwise_ranker"]
        state = algorithm.fit(samples())
        scores = algorithm.run({"items": [{"features": samples()[i]["x"]} for i in (0, 1)]}, state=state)["scores"]
        self.assertLess(scores[0], scores[1])
        no_pairs = algorithm.fit([{"x": s["x"], "y": s["y"], "group": str(i)} for i, s in enumerate(samples())])
        self.assertEqual(algorithm.run(payload_for("pairwise_ranker"), state=no_pairs)["status"], "insufficient_data")

    def test_relevance_pairs_do_not_cross_tasks_within_one_audit(self):
        rows = [{"x": {"signal": value}, "y": value, "group": "one-audit", "metadata": {"query_id": query}}
                for query, value in (("a", 1), ("a", 1), ("b", 0), ("b", 0))]
        self.assertEqual(query_groups(rows), [[0, 1], [2, 3]])
        self.assertEqual(self.adapters["pairwise_ranker"].fit(rows)["pairs"], 0)
        rows[1]["y"], rows[2]["y"] = 0, 1
        self.assertEqual(self.adapters["pairwise_ranker"].fit(rows)["pairs"], 2)
        self.assertEqual(query_groups([{k: v for k, v in row.items() if k != "metadata"} for row in rows]), [[0, 1, 2, 3]])

    def test_sequence_learning_never_connects_tables_or_unobserved_rows(self):
        declarations = [("a", 1, "header"), ("b", 1, "record"), ("a", 2, "record"),
                        ("a", 4, "header"), ("b", 3, "header"), ("a", None, "record"),
                        ("a", 5, "record"), ("a", 6, "header")]
        rows = [{"x": {"nonempty": 1}, "y": label, "group": "audit", "metadata": {"sequence_id": table, "sequence_position": position}}
                for table, position, label in declarations]
        self.assertEqual(sequence_groups(rows), [[0, 2], [1], [3], [4], [5], [6, 7]])
        state = self.adapters["hidden_markov"].fit(rows)
        self.assertEqual(state["starts"], {"header": 3, "record": 3})
        self.assertEqual(state["transitions"], {"header": {"record": 1}, "record": {"header": 1}})
        generic = [{"group": "a"}, {"group": "b"}, {"group": "a"}]
        self.assertEqual(sequence_groups(generic), [[0, 2], [1]])
        malformed = [{"group": "a", "metadata": metadata} for metadata in
                     ({"sequence_id": "t", "sequence_position": True}, {"sequence_id": "t", "sequence_position": -1},
                      {"sequence_position": 1}, {"sequence_position": 2})]
        self.assertEqual(sequence_groups(malformed), [[0], [1], [2], [3]])

    def test_native_ranker_and_crf_receive_real_nested_boundaries(self):
        rows = [{"x": {"signal": value}, "y": value, "group": "audit", "metadata": {"query_id": query}}
                for query, value in (("a", 10), ("b", 1), ("a", 2), ("b", 2))]
        ranker = SimpleNamespace(fit=Mock())
        factory = Mock(return_value=ranker)
        with patch.dict(sys.modules, {"lightgbm": SimpleNamespace(LGBMRanker=factory)}):
            Boosting("lambdamart").build(rows, {})
        self.assertEqual(ranker.fit.call_args.kwargs["group"], [2, 2])
        self.assertEqual(ranker.fit.call_args.args[1], [2, 1, 0, 1])
        self.assertEqual(factory.call_args.kwargs["label_gain"], [0, 1, 2])
        crf = SimpleNamespace(fit=Mock())
        rows = [{"x": {"signal": position}, "y": str(position), "group": "audit",
                 "metadata": {"sequence_id": "table", "sequence_position": position}} for position in (1, 2, 4)]
        with patch.dict(sys.modules, {"sklearn_crfsuite": SimpleNamespace(CRF=Mock(return_value=crf))}):
            CRF().build(rows, {})
        self.assertEqual(crf.fit.call_args.args[1], [["1", "2"], ["4"]])

    def test_known_edit_and_assignment_answers(self):
        self.assertEqual(levenshtein("kitten", "sitting"), 3)
        self.assertAlmostEqual(jaro_winkler("martha", "marhta"), .9611111111111111)
        self.assertEqual(self.adapters["hungarian"].run(payload_for("hungarian"))["value"]["total_cost"], 5)
        rectangular = self.adapters["hungarian"].run({"matrix": [[1, 9], [9, 1], [4, 4]]})
        self.assertEqual(rectangular["value"]["total_cost"], 2)

    def test_anomalies_detect_separated_outlier(self):
        payload = {"items": [{"features": {"x": (i % 5) / 10, "y": (i % 7) / 10}} for i in range(60)] + [{"features": {"x": 25., "y": 25.}}]}
        for identifier in ("isolation_forest", "local_outlier_factor", "autoencoder"):
            with self.subTest(algorithm=identifier):
                scores = self.adapters[identifier].run(payload)["scores"]
                self.assertGreater(scores[-1], sorted(scores[:-1])[len(scores) // 2])

    def test_clustering_learns_two_populations(self):
        payload = {"items": [{"features": {"x": x, "y": x / 2}} for x in [0, .1, .2, .3, 10, 10.1, 10.2, 10.3]]}
        for identifier in ("kmeans", "gaussian_mixture", "dbscan"):
            with self.subTest(algorithm=identifier):
                output = self.adapters[identifier].run(payload, config={"clusters": 2, "epsilon": .3, "min_neighbors": 2})
                self.assertEqual(len(set(output["labels"][:4])), 1)
                self.assertEqual(len(set(output["labels"][4:])), 1)
                self.assertNotEqual(output["labels"][0], output["labels"][-1])

    def test_apriori_and_prefix_tree_mining_agree_with_exact_counts(self):
        payload = payload_for("apriori")
        a = self.adapters["apriori"].run(payload, config={"min_support": .5})["details"]["patterns"]
        b = self.adapters["fp_growth"].run(payload, config={"min_support": .5})["details"]["patterns"]
        self.assertEqual(a, b)
        self.assertIn({"items": ["x", "y"], "count": 2, "support": .5}, a)

    def test_drift_stationary_control_and_shift(self):
        for identifier in ("ddm", "page_hinkley"):
            with self.subTest(algorithm=identifier):
                self.assertFalse(self.adapters[identifier].run({"values": [0.] * 80})["details"]["drift_detected"])
                self.assertTrue(self.adapters[identifier].run({"values": [0.] * 40 + [1.] * 40})["details"]["drift_detected"])
        points = self.adapters["change_point"].run({"values": [0.] * 15 + [10.] * 15})["details"]["change_points"]
        self.assertIn(15, points)

    def test_calibration_and_conformal_quantile(self):
        for identifier in ("platt_scaling", "isotonic_regression"):
            algorithm = self.adapters[identifier]
            state = algorithm.fit(samples())
            scores = algorithm.run({"items": [{"features": {"score": .2}}, {"features": {"score": .8}}]}, state=state)["scores"]
            self.assertLess(scores[0], scores[1])
        algorithm = self.adapters["conformal_prediction"]
        state = algorithm.fit([{"x": {"prediction": 0}, "y": i, "group": str(i)} for i in range(10)])
        output = algorithm.run({"items": [{"features": {"prediction": 20}}]}, state=state, config={"alpha": .2})
        self.assertEqual(output["details"]["intervals"], [[12, 28]])
        self.assertEqual(output["predictions"], [20])
        self.assertEqual(algorithm.spec.target_kind, "interval")
        self.assertEqual(algorithm.run({"items": [{"features": {"prediction": 20}}]}, state=state, config={"alpha": .01})["status"], "insufficient_data")

    def test_bandits_and_preferences_learn_actual_feedback(self):
        payload = {"items": [{"id": "preferred"}, {"id": "unhelpful"}]}
        for identifier in ("ucb", "thompson_sampling"):
            algorithm = self.adapters[identifier]
            scores = algorithm.run(payload, state=algorithm.fit(samples(80)))["scores"]
            self.assertGreater(scores[0], scores[1])
        active = self.adapters["active_learning"].run({"probabilities": [[.5, .5], [.99, .01]]})["scores"]
        self.assertGreater(active[0], active[1])

    def test_acquisition_utilities_are_distinct_from_evaluated_predictions(self):
        algorithm = self.adapters["ucb"]
        output = algorithm.run({"items": [{"id": "preferred"}, {"id": "unhelpful"}]}, state=algorithm.fit(samples(40)))
        self.assertGreater(output["scores"][0], output["predictions"][0])
        self.assertAlmostEqual(output["predictions"][0], 21 / 22)
        self.assertAlmostEqual(output["predictions"][1], 1 / 22)
        active = self.adapters["active_learning"]
        output = active.run({"items": [{"features": samples()[1]["x"]}]}, state=active.fit(samples()))
        self.assertEqual(output["labels"], ["1"])
        self.assertEqual(len(output["details"]["class_scores"][0]), 2)
        self.assertGreater(output["predictions"][0], .5)
        self.assertNotEqual(output["predictions"], output["scores"])

    def test_hmm_marginals_match_exhaustive_sequence_probabilities(self):
        algorithm = self.adapters["hidden_markov"]
        state = {"classes": ["0", "1"], "starts": {"0": 8, "1": 2},
                 "emissions": {"0": {"a": 9, "b": 1}, "1": {"a": 1, "b": 9}},
                 "transitions": {"0": {"0": 8, "1": 2}, "1": {"0": 1, "1": 9}}}
        observations = ["a", "b", "a"]
        output = algorithm.run({"items": [{"features": {token: 1}} for token in observations]}, state=state)
        paths = []
        for labels in itertools.product(state["classes"], repeat=3):
            probability = (state["starts"][labels[0]] + 1) / 12
            for index, token in enumerate(observations):
                probability *= (state["emissions"][labels[index]][token] + 1) / 12
                if index:
                    probability *= (state["transitions"][labels[index - 1]][labels[index]] + 1) / 12
            paths.append((probability, labels))
        total = sum(probability for probability, _ in paths)
        self.assertEqual(output["labels"], list(max(paths)[1]))
        self.assertAlmostEqual(output["details"]["sequence_log_likelihood"], math.log(total))
        for index, scores in enumerate(output["details"]["class_scores"]):
            for label, score in zip(state["classes"], scores):
                self.assertAlmostEqual(score, sum(p for p, labels in paths if labels[index] == label) / total)

    def test_workload_fit_predicts_unseen_linear_duration(self):
        algorithm = self.adapters["quantile_regression"]
        state = algorithm.fit([{"x": {"rows": i}, "y": 2 * i + 3, "group": str(i)} for i in range(30)], config={"epochs": 150})
        predictions = algorithm.run({"items": [{"features": {"rows": 5.5}}, {"features": {"rows": 25.5}}]}, state=state)["scores"]
        self.assertAlmostEqual(predictions[0], 14, delta=2)
        self.assertAlmostEqual(predictions[1], 54, delta=2)
        self.assertEqual(solve([[2, 0], [0, 4]], [6, 8]), [3, 2])

    def test_optional_dependencies_and_assets_never_download(self):
        with patch("getittaxed.intelligence.algorithms.optional.importlib.util.find_spec", return_value=None):
            for algorithm in self.adapters.values():
                if algorithm.spec.backend == "optional":
                    self.assertFalse(algorithm.availability()["available"])
        self.assertFalse(NeuralText("sentence_transformer").availability({"local_asset": "relative/model"})["available"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "weights.safetensors").write_bytes(b"not-a-model")
            with self.assertRaises(ValueError):
                local_asset({"local_asset": {"path": directory, "files": {"weights.safetensors": "0" * 64}}})

    def test_nonfinite_inputs_and_resource_limits_are_rejected(self):
        with self.assertRaises(ValueError):
            self.adapters["online_sgd"].fit([{"x": {"bad": float("nan")}, "y": 1}])
        with self.assertRaises(ValueError):
            self.adapters["bm25"].run({"items": [{"text": "a"}] * 4, "query": "a"}, config={"max_items": 3})
        with self.assertRaises(ValueError):
            self.adapters["apriori"].run({"transactions": [["a", "b", "c"]]}, config={"max_patterns": 1})


if __name__ == "__main__":
    unittest.main()
