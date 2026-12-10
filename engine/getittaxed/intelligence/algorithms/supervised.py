"""Portable fitted classifiers and regressors, including real online updates."""
from __future__ import annotations

import copy
import math
import random
from collections import Counter

from ..contracts import Algorithm, AlgorithmSpec
from .common import abstain, bound, dot, features, items, matrix, number, params, result, softmax, training

RANK = ("memory_ranking", "repair_ranking", "personalization", "provider_ranking", "task_ordering")
CLASSIFY = ("document_classification", "spreadsheet_structure", "online_prediction") + RANK


def positive(classes):
    for candidate in ("1", "1.0", "True", "relevant", "accepted"):
        if candidate in classes:
            return classes.index(candidate)
    return None


def classify_output(probabilities, classes, kind="model_probability_uncalibrated"):
    chosen = positive(classes)
    labels = [classes[max(range(len(p)), key=p.__getitem__)] for p in probabilities]
    scores = [p[chosen] if chosen is not None else max(p) for p in probabilities]
    return result(scores, kind, labels=labels, details={"classes": classes, "class_scores": probabilities})


class NaiveBayes(Algorithm):
    spec = AlgorithmSpec("naive_bayes", "document", CLASSIFY, supervised=True, online=True,
                         min_samples=2, description="Fitted multinomial Naive Bayes with additive smoothing")

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        counts = copy.deepcopy((previous or {}).get("counts", {}))
        classes = dict((previous or {}).get("classes", {}))
        for sample in samples:
            label = str(sample["y"])
            classes[label] = classes.get(label, 0) + 1
            row = counts.setdefault(label, {})
            for key, value in features(sample).items():
                row[key] = row.get(key, 0.0) + max(0.0, value)
        return {"counts": counts, "classes": classes, "samples": sum(classes.values())}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("classes"):
            return abstain()
        classes = sorted(state["classes"])
        vocabulary = set().union(*(set(row) for row in state["counts"].values()))
        alpha = max(1e-8, number(params(config).get("alpha", 1)))
        probabilities = []
        for item in items(payload, config):
            row = features(item)
            scores = []
            for label in classes:
                counts = state["counts"][label]
                score = math.log(state["classes"][label] / state["samples"])
                denominator = sum(counts.values()) + alpha * max(1, len(vocabulary))
                for key, value in row.items():
                    if key in vocabulary:
                        score += max(0, value) * math.log((counts.get(key, 0) + alpha) / denominator)
                scores.append(score)
            probabilities.append(softmax(scores))
        return classify_output(probabilities, classes)


def standardize(data, previous=None):
    if not data or not data[0]:
        return [[1.0] for _ in data], [], []
    width = len(data[0])
    mean = (previous or {}).get("mean") or [sum(r[j] for r in data) / len(data) for j in range(width)]
    scale = (previous or {}).get("scale") or [max(1.0, math.sqrt(sum((r[j] - mean[j]) ** 2 for r in data) / len(data))) for j in range(width)]
    return [[max(-20, min(20, (v - mean[j]) / scale[j])) for j, v in enumerate(row)] + [1.0] for row in data], mean, scale


class Linear(Algorithm):
    def __init__(self, mode="sgd"):
        self.mode = mode
        self.spec = AlgorithmSpec({"sgd": "online_sgd", "ftrl": "ftrl", "pa": "passive_aggressive", "svm": "linear_svm"}[mode],
                                  "continual", CLASSIFY, supervised=True, online=True, min_samples=2,
                                  description={"sgd": "Multiclass logistic stochastic gradient descent", "ftrl": "One-vs-rest FTRL-Proximal logistic updates", "pa": "Multiclass passive-aggressive margin updates", "svm": "One-vs-rest linear hinge-loss SVM optimized by SGD"}[mode])

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        if not samples:
            return previous or {}
        classes = sorted({str(s["y"]) for s in samples} | set((previous or {}).get("classes", [])))
        names = (previous or {}).get("features")
        data, names = matrix(samples, names, config)
        data, mean, scale = standardize(data, previous)
        width = len(data[0])
        old_classes = (previous or {}).get("classes", [])
        weights = [list(previous["weights"][old_classes.index(c)]) if previous and c in old_classes else [0.0] * width for c in classes]
        z = [list(previous["z"][old_classes.index(c)]) if previous and "z" in previous and c in old_classes else [0.0] * width for c in classes]
        n = [list(previous["n"][old_classes.index(c)]) if previous and "n" in previous and c in old_classes else [0.0] * width for c in classes]
        rate = max(1e-6, min(1.0, number(params(config).get("learning_rate", 0.08))))
        l1, l2 = max(0, number(params(config).get("l1", 0))), max(0, number(params(config).get("l2", 0.001)))
        epochs = bound(config, "epochs", 20, high=500)
        for epoch in range(epochs):
            for row, sample in zip(data, samples):
                target = classes.index(str(sample["y"]))
                scores = [dot(w, row) for w in weights]
                if self.mode == "pa" and len(classes) > 1:
                    rival = max((i for i in range(len(classes)) if i != target), key=scores.__getitem__)
                    loss = max(0, 1 - scores[target] + scores[rival])
                    tau = min(number(params(config).get("C", 1)), loss / max(1e-9, 2 * dot(row, row)))
                    weights[target] = [w + tau * x for w, x in zip(weights[target], row)]
                    weights[rival] = [w - tau * x for w, x in zip(weights[rival], row)]
                    continue
                probabilities = softmax(scores)
                for k, weight in enumerate(weights):
                    if self.mode == "svm":
                        y = 1 if k == target else -1
                        error = -y if y * scores[k] < 1 else 0
                    elif self.mode == "ftrl":
                        p = 1 / (1 + math.exp(-max(-60, min(60, scores[k]))))
                        error = p - (k == target)
                    else:
                        error = probabilities[k] - (k == target)
                    for j, x in enumerate(row):
                        gradient = max(-100, min(100, error * x))
                        if self.mode == "ftrl":
                            sigma = (math.sqrt(n[k][j] + gradient * gradient) - math.sqrt(n[k][j])) / rate
                            z[k][j] += gradient - sigma * weight[j]
                            n[k][j] += gradient * gradient
                            weight[j] = 0.0 if abs(z[k][j]) <= l1 else -(z[k][j] - math.copysign(l1, z[k][j])) / ((1 + math.sqrt(n[k][j])) / rate + l2)
                        else:
                            weight[j] -= rate / math.sqrt(1 + epoch) * (gradient + l2 * weight[j])
        return {"features": names, "mean": mean, "scale": scale, "classes": classes, "weights": weights,
                "z": z, "n": n, "samples": (previous or {}).get("samples", 0) + len(samples)}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("classes"):
            return abstain()
        data, _ = matrix(items(payload, config), state["features"], config)
        data, _, _ = standardize(data, state)
        probabilities = [softmax([dot(w, x) for w in state["weights"]]) for x in data]
        return classify_output(probabilities, state["classes"], "margin_softmax_uncalibrated" if self.mode in {"svm", "pa"} else "model_probability_uncalibrated")


class Trees(Algorithm):
    def __init__(self, mode="decision_tree"):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "document", CLASSIFY, supervised=True, min_samples=2,
                                  complexity=2.0 if mode == "decision_tree" else 4.0,
                                  description="Gini classification trees; random forest bootstraps rows and features; extra trees randomize thresholds")

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        data, names = matrix(samples, config=config)
        classes = sorted({str(s["y"]) for s in samples})
        if not data or not classes:
            return {}
        labels = [classes.index(str(s["y"])) for s in samples]
        rng = random.Random(bound(config, "seed", 17, low=0))
        depth = bound(config, "max_depth", 6, high=20)
        leaf_size = bound(config, "min_leaf", 1)

        def leaf(indices):
            counts = Counter(labels[i] for i in indices)
            return {"p": [counts.get(k, 0) / len(indices) for k in range(len(classes))]}

        def impurity(indices):
            counts = Counter(labels[i] for i in indices)
            return len(indices) - sum(v * v for v in counts.values()) / max(1, len(indices))

        def grow(indices, level):
            node = leaf(indices)
            if level >= depth or len(indices) < 2 * leaf_size or impurity(indices) < 1e-12 or not names:
                return node
            columns = list(range(len(names)))
            if self.mode != "decision_tree":
                columns = rng.sample(columns, max(1, int(math.sqrt(len(columns)))))
            best = None
            for j in columns:
                values = sorted({data[i][j] for i in indices})
                if len(values) < 2:
                    continue
                if self.mode == "extra_trees":
                    cuts = [rng.uniform(values[0], values[-1])]
                else:
                    step = max(1, len(values) // bound(config, "split_candidates", 32, high=256))
                    cuts = [(values[k] + values[k + 1]) / 2 for k in range(0, len(values) - 1, step)]
                for cut in cuts:
                    left = [i for i in indices if data[i][j] <= cut]
                    right = [i for i in indices if data[i][j] > cut]
                    if min(len(left), len(right)) < leaf_size:
                        continue
                    score = impurity(left) + impurity(right)
                    if best is None or score < best[0]:
                        best = score, j, cut, left, right
            if best is not None and best[0] + 1e-12 < impurity(indices):
                _, column, cut, left, right = best
                node.update({"column": column, "cut": cut, "left": grow(left, level + 1), "right": grow(right, level + 1)})
            return node
        count = 1 if self.mode == "decision_tree" else bound(config, "n_trees", 12, high=128)
        forest = []
        for _ in range(count):
            indices = [rng.randrange(len(data)) for _ in data] if self.mode == "random_forest" else list(range(len(data)))
            forest.append(grow(indices, 0))
        return {"features": names, "classes": classes, "trees": forest, "samples": len(samples)}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("trees"):
            return abstain()
        data, _ = matrix(items(payload, config), state["features"], config)
        probabilities = []
        for row in data:
            total = [0.0] * len(state["classes"])
            for tree in state["trees"]:
                while "column" in tree:
                    tree = tree["left"] if row[tree["column"]] <= tree["cut"] else tree["right"]
                total = [a + b / len(state["trees"]) for a, b in zip(total, tree["p"])]
            probabilities.append(total)
        return classify_output(probabilities, state["classes"])


class QuantileRegression(Algorithm):
    spec = AlgorithmSpec("quantile_regression", "optimization", ("workload_prediction", "task_ordering"), supervised=True,
                         online=True, min_samples=2, target_kind="regression", description="Linear pinball-loss regression for observed resource/latency quantiles")

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        if not samples:
            return previous or {}
        data, names = matrix(samples, (previous or {}).get("features"), config)
        data, mean, scale = standardize(data, previous)
        targets = [number(s["y"]) for s in samples]
        offset = (previous or {}).get("target_mean", sum(targets) / len(targets))
        spread = (previous or {}).get("target_scale", max(1.0, max(targets) - min(targets)))
        weights = list((previous or {}).get("weights", [0.0] * len(data[0])))
        quantile = number(params(config).get("quantile", 0.5))
        if not 0 < quantile < 1:
            raise ValueError("The quantile must be between zero and one")
        for epoch in range(bound(config, "epochs", 40, high=500)):
            for row, y in zip(data, targets):
                error = quantile - (((y - offset) / spread) < dot(weights, row))
                weights = [w + 0.05 / math.sqrt(1 + epoch) * error * x for w, x in zip(weights, row)]
        return {"features": names, "mean": mean, "scale": scale, "weights": weights,
                "target_mean": offset, "target_scale": spread, "quantile": quantile, "samples": len(samples)}

    def run(self, payload, *, state=None, config=None):
        if not state or "weights" not in state:
            return abstain()
        data, _ = matrix(items(payload, config), state["features"], config)
        data, _, _ = standardize(data, state)
        scores = [state["target_mean"] + state["target_scale"] * dot(state["weights"], row) for row in data]
        return result(scores, "predicted_quantile", payload.get("goal") == "longest_ready_task_first", details={"quantile": state["quantile"], "units": "training_target_units"})
