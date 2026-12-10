"""Measured preference/resource recommendations; no autonomous provider switch."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import random

from ..contracts import Algorithm, AlgorithmSpec
from .common import abstain, bound, dot, features, items, matrix, number, params, result, solve, training
from .retrieval import cosine
from .supervised import Linear, RANK, standardize


def arm(item):
    raw = item.get("features", item.get("x", {}))
    identifier = item.get("arm", item.get("item_id", raw.get("arm", raw.get("candidate_id", item.get("id")))))
    return str(identifier) if identifier is not None else hashlib.sha256(json.dumps(raw, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Bandit(Algorithm):
    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "personalization", ("personalization", "provider_ranking", "task_ordering"),
                                  supervised=True, online=True, min_samples=1, target_kind="reward",
                                  description="Beta-Bernoulli Thompson sampling" if mode == "thompson_sampling" else "Bounded-reward upper-confidence-bound arm selection")

    def fit(self, samples, *, config=None, previous=None):
        state = copy.deepcopy(previous or {"arms": {}, "samples": 0})
        for sample in training(samples, config):
            reward = number(sample["y"])
            if not 0 <= reward <= 1:
                raise ValueError("Bandit feedback must be a reward between zero and one")
            record = state["arms"].setdefault(arm(sample), {"reward": 0.0, "count": 0})
            record["reward"] += reward
            record["count"] += 1
            state["samples"] += 1
        return state

    def run(self, payload, *, state=None, config=None):
        state = state or {"arms": {}, "samples": 0}
        current = items(payload, config)
        rng = random.Random(bound(config, "seed", 17, low=0) + state["samples"])
        total = max(1, state["samples"])
        scores, predictions = [], []
        for item in current:
            record = state["arms"].get(arm(item), {"reward": 0.0, "count": 0})
            predictions.append((1 + record["reward"]) / (2 + record["count"]))
            if self.mode == "thompson_sampling":
                scores.append(rng.betavariate(1 + record["reward"], 1 + record["count"] - record["reward"]))
            elif not record["count"]:
                scores.append(2 + math.sqrt(2 * math.log(total + 1)))
            else:
                scores.append(record["reward"] / record["count"] + math.sqrt(2 * math.log(total + 1) / record["count"]))
        return result(scores, "posterior_reward_sample" if self.mode == "thompson_sampling" else "reward_upper_confidence_bound",
                      predictions=predictions, details={"feedback_samples": state["samples"], "recommendation_only": True,
                                                       "prediction_meaning": "beta_posterior_expected_reward"})


class LinUCB(Algorithm):
    spec = AlgorithmSpec("contextual_bandit", "personalization", ("personalization", "provider_ranking", "task_ordering"),
                         supervised=True, online=True, min_samples=2, complexity=3, target_kind="reward",
                         description="Shared linear contextual bandit with ridge posterior and exploration bound")

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        if not samples:
            return previous or {}
        data, names = matrix(samples, (previous or {}).get("features"), config)
        if len(names) > bound(config, "max_linear_dimensions", 48, high=128):
            raise ValueError("Linear-bandit matrix budget exceeded")
        data, mean, scale = standardize(data, previous)
        width = len(data[0])
        a = copy.deepcopy((previous or {}).get("A", [[float(i == j) for j in range(width)] for i in range(width)]))
        b = list((previous or {}).get("b", [0.] * width))
        for row, sample in zip(data, samples):
            reward = number(sample["y"])
            for i in range(width):
                b[i] += reward * row[i]
                for j in range(width):
                    a[i][j] += row[i] * row[j]
        return {"features": names, "mean": mean, "scale": scale, "A": a, "b": b, "samples": len(samples) + (previous or {}).get("samples", 0)}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("A"):
            return abstain("Contextual selection needs measured feature/reward examples")
        data, _ = matrix(items(payload, config), state["features"], config)
        data, _, _ = standardize(data, state)
        theta = solve(state["A"], state["b"])
        alpha = max(0, number(params(config).get("exploration", .5)))
        predictions = [dot(theta, row) for row in data]
        scores = [prediction + alpha * math.sqrt(max(0, dot(row, solve(state["A"], row)))) for row, prediction in zip(data, predictions)]
        return result(scores, "contextual_reward_upper_bound", predictions=predictions,
                      details={"prediction_meaning": "ridge_expected_reward_without_exploration_bonus"})


class ContentRecommendation(Algorithm):
    spec = AlgorithmSpec("content_recommendation", "personalization", ("personalization",) + RANK[:2], supervised=True,
                         online=True, min_samples=2, target_kind="ranking", description="Preference-weighted learned feature profile with cosine recommendation")

    def fit(self, samples, *, config=None, previous=None):
        profile = dict((previous or {}).get("profile", {}))
        samples = training(samples, config)
        for sample in samples:
            reward = number(sample["y"])
            if not 0 <= reward <= 1:
                raise ValueError("Preference feedback must be between zero and one")
            for key, value in features(sample).items():
                profile[key] = profile.get(key, 0.) + (2 * reward - 1) * value
        return {"profile": profile, "samples": len(samples) + (previous or {}).get("samples", 0)}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("profile"):
            return abstain("Personalized content ranking needs approved preferences")
        names = sorted(state["profile"])
        vector = [state["profile"][k] for k in names]
        data, _ = matrix(items(payload, config), names, config)
        return result([cosine(vector, row) for row in data], "learned_preference_cosine")


class ActiveLearning(Algorithm):
    spec = AlgorithmSpec("active_learning", "personalization", ("personalization", "reliability"), supervised=True,
                         min_samples=4, purpose="label_acquisition",
                         description="Predictive-entropy selection of examples needing human labels")

    def fit(self, samples, *, config=None, previous=None):
        return Linear("sgd").fit(samples, config=config, previous=previous)

    def run(self, payload, *, state=None, config=None):
        classified = None
        if not state:
            probabilities = payload.get("probabilities")
            if probabilities is None:
                return abstain("Active learning needs class probabilities or a fitted classifier")
        else:
            classified = Linear("sgd").run(payload, state=state, config=config)
            probabilities = classified["details"]["class_scores"]
        scores = []
        for row in probabilities:
            values = [number(x) for x in row]
            if any(x < 0 or x > 1 for x in values) or abs(sum(values) - 1) > 1e-6:
                raise ValueError("Active learning requires normalized class probabilities")
            scores.append(-sum(p * math.log(p) for p in values if p > 0))
        details = {"action": "request_authorized_label", "self_labels_allowed": False}
        extra = {}
        if classified:
            details.update(classified["details"])
            extra = {"labels": classified["labels"], "predictions": classified["scores"]}
        return result(scores, "predictive_entropy", details=details, **extra)


class EnsembleSelection(Algorithm):
    spec = AlgorithmSpec("ensemble_selection", "optimization", ("memory_ranking", "repair_ranking", "provider_ranking", "personalization"),
                         supervised=True, min_samples=4, target_kind="ranking", description="Greedy ensemble selection by observed validation squared loss")

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        data, names = matrix(samples, config=config)
        if not names or not data:
            return {}
        target = [number(s["y"]) for s in samples]
        totals, counts = [0.] * len(data), [0] * len(names)
        rounds = bound(config, "rounds", 20, high=200)
        for iteration in range(rounds):
            best = min(range(len(names)), key=lambda j: sum(((totals[i] + row[j]) / (iteration + 1) - target[i]) ** 2 for i, row in enumerate(data)))
            counts[best] += 1
            totals = [total + row[best] for total, row in zip(totals, data)]
        return {"features": names, "weights": [c / rounds for c in counts], "samples": len(data)}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("features"):
            return abstain("Ensemble fitting needs held-out candidate predictions and verified outcomes")
        data, _ = matrix(items(payload, config), state["features"], config)
        return result([dot(state["weights"], row) for row in data], "validation_selected_ensemble", details={"weights": dict(zip(state["features"], state["weights"]))})


class BayesianOptimization(Algorithm):
    spec = AlgorithmSpec("bayesian_optimization", "optimization", ("provider_ranking", "task_ordering"),
                         supervised=True, min_samples=4, complexity=5, target_kind="reward",
                         description="Gaussian-process surrogate with expected-improvement candidate selection")

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        if len(samples) > bound(config, "max_gp_samples", 96, high=256):
            raise ValueError("Gaussian-process cubic fitting budget exceeded")
        data, names = matrix(samples, config=config)
        if not data:
            return {}
        data, mean, scale = standardize(data)
        data = [row[:-1] for row in data]
        y = [number(s["y"]) for s in samples]
        target_mean = sum(y) / len(y)
        target_scale = max(1e-8, max(y) - min(y))
        y = [(v - target_mean) / target_scale for v in y]
        length = max(1e-6, number(params(config).get("length_scale", 1)))
        noise = max(1e-6, number(params(config).get("noise", .01)))
        kernel = [[math.exp(-sum((a - b) ** 2 for a, b in zip(left, right)) / (2 * length * length)) + (noise if i == j else 0) for j, right in enumerate(data)] for i, left in enumerate(data)]
        return {"features": names, "mean": mean, "scale": scale, "data": data, "kernel": kernel, "alpha": solve(kernel, y),
                "best": max(y), "length": length, "target_mean": target_mean, "target_scale": target_scale, "samples": len(samples)}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("data"):
            return abstain("Bayesian optimization needs measured candidate feature/reward observations")
        data, _ = matrix(items(payload, config), state["features"], config)
        data, _, _ = standardize(data, state)
        scores, predictions = [], []
        for row in data:
            vector = [math.exp(-sum((a - b) ** 2 for a, b in zip(row[:-1], known)) / (2 * state["length"] ** 2)) for known in state["data"]]
            mean = dot(vector, state["alpha"])
            predictions.append(mean * state["target_scale"] + state["target_mean"])
            sigma = math.sqrt(max(1e-12, 1 - dot(vector, solve(state["kernel"], vector))))
            improvement = mean - state["best"] - number(params(config).get("exploration", .01))
            z = improvement / sigma
            scores.append(max(0, improvement * .5 * (1 + math.erf(z / math.sqrt(2))) + sigma * math.exp(-z * z / 2) / math.sqrt(2 * math.pi)))
        return result(scores, "gaussian_process_expected_improvement", predictions=predictions,
                      details={"prediction_meaning": "gaussian_process_posterior_mean_in_original_reward_units"})
