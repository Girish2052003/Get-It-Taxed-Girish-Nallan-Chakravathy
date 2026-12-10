"""Current-evidence anomaly and pattern models with serializable fitted state."""
from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from itertools import combinations

from ..contracts import Algorithm, AlgorithmSpec
from .common import abstain, bound, distance, items, matrix, number, params, result, softmax
from .supervised import standardize


def rows_from(payload, config):
    if payload.get("matrix"):
        rows = payload["matrix"]
        if len(rows) > bound(config, "max_items", 2048) or any(len(row) != len(rows[0]) for row in rows):
            raise ValueError("Invalid or oversized numeric matrix")
        return [{"features": {str(j): number(x) for j, x in enumerate(row)}} for row in rows]
    return items(payload, config)


def path_adjust(n):
    return 0.0 if n <= 1 else 2 * sum(1 / i for i in range(1, n)) - 2 * (n - 1) / n


class IsolationForest(Algorithm):
    spec = AlgorithmSpec("isolation_forest", "analytics", ("anomaly_detection",), complexity=3,
                         description="Random isolation trees scored by normalized path length")

    def fit(self, samples, *, config=None, previous=None):
        data, names = matrix(samples, config=config)
        if not data or not names:
            return {}
        rng = random.Random(bound(config, "seed", 17, low=0))
        size = min(len(data), bound(config, "subsample", 128, high=1024))
        max_depth = max(1, math.ceil(math.log2(max(2, size))))
        def grow(rows, depth):
            if len(rows) <= 1 or depth >= max_depth:
                return {"size": len(rows)}
            columns = [j for j in range(len(names)) if min(r[j] for r in rows) < max(r[j] for r in rows)]
            if not columns:
                return {"size": len(rows)}
            j = rng.choice(columns)
            cut = rng.uniform(min(r[j] for r in rows), max(r[j] for r in rows))
            return {"column": j, "cut": cut, "left": grow([r for r in rows if r[j] <= cut], depth + 1), "right": grow([r for r in rows if r[j] > cut], depth + 1)}
        trees = [grow(rng.sample(data, size), 0) for _ in range(bound(config, "n_trees", 24, high=256))]
        return {"features": names, "trees": trees, "subsample": size, "samples": len(data)}

    def run(self, payload, *, state=None, config=None):
        rows = rows_from(payload, config)
        state = state or self.fit(rows, config=config)
        if not state.get("trees") or state["subsample"] < 2:
            return abstain("Isolation scoring needs at least two numeric observations")
        data, _ = matrix(rows, state["features"], config)
        scores = []
        for row in data:
            lengths = []
            for tree in state["trees"]:
                depth = 0
                while "column" in tree:
                    tree = tree["left"] if row[tree["column"]] <= tree["cut"] else tree["right"]
                    depth += 1
                lengths.append(depth + path_adjust(tree["size"]))
            scores.append(2 ** (-sum(lengths) / len(lengths) / path_adjust(state["subsample"])))
        return result(scores, "isolation_anomaly", details={"trees": len(state["trees"]), "reference_samples": state["samples"]})


class LocalOutlierFactor(Algorithm):
    spec = AlgorithmSpec("local_outlier_factor", "analytics", ("anomaly_detection",), complexity=4,
                         description="k-neighbor local reachability-density ratio")

    def fit(self, samples, *, config=None, previous=None):
        if len(samples) > bound(config, "max_density_samples", 512, high=4096):
            raise ValueError("Local-density training exceeds its quadratic resource budget")
        data, names = matrix(samples, config=config)
        if len(data) < 3 or not names:
            return {}
        normalized, mean, scale = standardize(data)
        data = [row[:-1] for row in normalized]
        k = min(len(data) - 1, bound(config, "neighbors", 10))
        distances = [[distance(a, b) for b in data] for a in data]
        neighbors = [sorted((j for j in range(len(data)) if j != i), key=lambda j: (distances[i][j], j))[:k] for i in range(len(data))]
        kdist = [distances[i][near[-1]] for i, near in enumerate(neighbors)]
        densities = [k / max(1e-12, sum(max(kdist[j], distances[i][j]) for j in near)) for i, near in enumerate(neighbors)]
        return {"features": names, "data": data, "mean": mean, "scale": scale, "k": k, "kdist": kdist, "densities": densities,
                "training_scores": [sum(densities[j] for j in near) / k / densities[i] for i, near in enumerate(neighbors)], "samples": len(data)}

    def run(self, payload, *, state=None, config=None):
        rows = rows_from(payload, config)
        fitted_now = not state
        state = state or self.fit(rows, config=config)
        if not state:
            return abstain("Local density needs at least three numeric observations")
        if fitted_now:
            return result(state["training_scores"], "local_outlier_factor")
        data, _ = matrix(rows, state["features"], config)
        data, _, _ = standardize(data, state)
        scores = []
        for row in data:
            distances = [distance(row[:-1], known) for known in state["data"]]
            near = sorted(range(len(distances)), key=lambda j: (distances[j], j))[:state["k"]]
            density = state["k"] / max(1e-12, sum(max(state["kdist"][j], distances[j]) for j in near))
            scores.append(sum(state["densities"][j] for j in near) / len(near) / density)
        return result(scores, "novelty_local_outlier_factor")


def kmeans(data, k, rng, iterations):
    centers = [list(rng.choice(data))]
    while len(centers) < k:
        weights = [min(distance(row, c) ** 2 for c in centers) for row in data]
        centers.append(list(rng.choices(data, weights=weights, k=1)[0]) if sum(weights) else list(data[len(centers) % len(data)]))
    for _ in range(iterations):
        labels = [min(range(k), key=lambda j: distance(row, centers[j])) for row in data]
        new = []
        for j in range(k):
            members = [row for row, label in zip(data, labels) if label == j]
            new.append([sum(row[d] for row in members) / len(members) for d in range(len(data[0]))] if members else centers[j])
        if sum(distance(a, b) for a, b in zip(new, centers)) < 1e-8:
            centers = new
            break
        centers = new
    return centers


class Clustering(Algorithm):
    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "patterns", ("pattern_discovery",), complexity=3,
                                  description={"kmeans": "K-means++ initialized Lloyd clustering", "dbscan": "Density-connected clusters and explicit noise", "gaussian_mixture": "Diagonal Gaussian-mixture expectation maximization"}[mode])

    def fit(self, samples, *, config=None, previous=None):
        data, names = matrix(samples, config=config)
        if not data or not names:
            return {}
        data, mean, scale = standardize(data)
        data = [r[:-1] for r in data]
        rng = random.Random(bound(config, "seed", 17, low=0))
        k = min(len(data), bound(config, "clusters", max(1, min(4, int(math.sqrt(len(data))))), high=64))
        centers = kmeans(data, k, rng, bound(config, "iterations", 30, high=300))
        state = {"features": names, "mean": mean, "scale": scale, "centers": centers, "samples": len(data)}
        if self.mode == "dbscan":
            if len(data) > bound(config, "max_density_samples", 512, high=4096):
                raise ValueError("DBSCAN exceeds its quadratic resource budget")
            minimum = bound(config, "min_neighbors", min(4, len(data)))
            distances = [[distance(a, b) for b in data] for a in data]
            kdist = sorted(sorted(row)[min(minimum - 1, len(data) - 1)] for row in distances)
            eps = number(params(config).get("epsilon", max(1e-8, kdist[len(kdist) // 2])))
            if eps <= 0:
                raise ValueError("DBSCAN epsilon must be positive")
            neighbors = [[j for j, d in enumerate(row) if d <= eps] for row in distances]
            labels, cluster, visited = [-1] * len(data), 0, set()
            for i in range(len(data)):
                if i in visited:
                    continue
                visited.add(i)
                if len(neighbors[i]) < minimum:
                    continue
                queue, queued = list(neighbors[i]), set(neighbors[i])
                labels[i] = cluster
                for j in queue:
                    if j not in visited:
                        visited.add(j)
                        if len(neighbors[j]) >= minimum:
                            for candidate in neighbors[j]:
                                if candidate not in queued:
                                    queued.add(candidate)
                                    queue.append(candidate)
                    if labels[j] == -1:
                        labels[j] = cluster
                cluster += 1
            state.update({"data": data, "labels": labels, "core": [i for i, ns in enumerate(neighbors) if len(ns) >= minimum], "epsilon": eps})
        if self.mode == "gaussian_mixture":
            variances = [[1.] * len(data[0]) for _ in centers]
            mixing = [1 / k] * k
            for _ in range(bound(config, "em_iterations", 25, high=200)):
                responsibilities = [softmax([math.log(max(1e-12, mixing[j])) - .5 * sum(math.log(2 * math.pi * v) + (x - m) ** 2 / v for x, m, v in zip(row, centers[j], variances[j])) for j in range(k)]) for row in data]
                for j in range(k):
                    total = max(1e-9, sum(r[j] for r in responsibilities))
                    centers[j] = [sum(r[j] * row[d] for row, r in zip(data, responsibilities)) / total for d in range(len(data[0]))]
                    variances[j] = [max(1e-5, sum(r[j] * (row[d] - centers[j][d]) ** 2 for row, r in zip(data, responsibilities)) / total) for d in range(len(data[0]))]
                    mixing[j] = total / len(data)
            state.update({"centers": centers, "variances": variances, "mixing": mixing})
        return state

    def run(self, payload, *, state=None, config=None):
        rows = rows_from(payload, config)
        current_fit = not state
        state = state or self.fit(rows, config=config)
        if not state:
            return abstain("Clustering needs numeric features")
        data, _ = matrix(rows, state["features"], config)
        data, _, _ = standardize(data, state)
        data = [r[:-1] for r in data]
        if self.mode == "dbscan":
            if current_fit:
                labels = state["labels"]
            else:
                labels = []
                for row in data:
                    candidates = [i for i in state["core"] if distance(row, state["data"][i]) <= state["epsilon"]]
                    labels.append(state["labels"][min(candidates, key=lambda i: distance(row, state["data"][i]))] if candidates else -1)
            return result([float(label == -1) for label in labels], "density_noise_indicator", labels=labels, details={"clusters": len(set(labels) - {-1})})
        if self.mode == "gaussian_mixture":
            scores, labels = [], []
            for row in data:
                logs = [math.log(max(1e-12, weight)) - .5 * sum(math.log(2 * math.pi * v) + (x - m) ** 2 / v for x, m, v in zip(row, center, variance)) for weight, center, variance in zip(state["mixing"], state["centers"], state["variances"])]
                maximum = max(logs)
                scores.append(-(maximum + math.log(sum(math.exp(x - maximum) for x in logs))))
                labels.append(logs.index(maximum))
            return result(scores, "negative_log_mixture_density", labels=labels)
        labels = [min(range(len(state["centers"])), key=lambda j: distance(row, state["centers"][j])) for row in data]
        return result([distance(row, state["centers"][label]) for row, label in zip(data, labels)], "distance_to_cluster", False, labels=labels)


class Associations(Algorithm):
    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "patterns", ("pattern_discovery",), input_kind="transactions", complexity=3,
                                  description="Frequent itemsets using Apriori candidate pruning" if mode == "apriori" else "Frequent itemsets mined from conditional prefix trees")

    def run(self, payload, *, state=None, config=None):
        transactions = [set(map(str, row)) for row in payload.get("transactions", [])]
        if not transactions:
            return abstain("Association mining needs current transactions")
        if len(transactions) > bound(config, "max_items", 2048):
            raise ValueError("Association transaction budget exceeded")
        vocabulary = set().union(*transactions)
        if len(vocabulary) > bound(config, "max_terms", 128, high=4096):
            raise ValueError("Association item vocabulary budget exceeded")
        support = number(params(config).get("min_support", .25))
        if not 0 < support <= 1:
            raise ValueError("Minimum support must be between zero and one")
        minimum, maximum = max(1, math.ceil(support * len(transactions))), bound(config, "max_pattern_length", 4, high=12)
        patterns = {}
        limit = bound(config, "max_patterns", 4096)
        def retain(pattern, count):
            patterns[tuple(sorted(pattern))] = count
            if len(patterns) > limit:
                raise ValueError("Association pattern budget exceeded")
        if self.mode == "apriori":
            current = {frozenset([item]) for item in vocabulary}
            for size in range(1, maximum + 1):
                frequent = set()
                for candidate in current:
                    count = sum(candidate <= row for row in transactions)
                    if count >= minimum:
                        retain(candidate, count)
                        frequent.add(candidate)
                current = {a | b for a in frequent for b in frequent if len(a | b) == size + 1 and all(frozenset(s) in frequent for s in combinations(a | b, size))}
                if len(current) > limit:
                    raise ValueError("Apriori candidate budget exceeded")
                if not current:
                    break
        else:
            def mine(weighted, suffix):
                counts = Counter()
                for row, count in weighted:
                    for item in row:
                        counts[item] += count
                frequent = {item: count for item, count in counts.items() if count >= minimum}
                root, headers = {"children": {}, "parent": None}, defaultdict(list)
                for row, count in weighted:
                    ordered = sorted((x for x in row if x in frequent), key=lambda x: (-frequent[x], x))
                    node = root
                    for item in ordered:
                        if item not in node["children"]:
                            child = {"item": item, "count": 0, "children": {}, "parent": node}
                            node["children"][item] = child
                            headers[item].append(child)
                        node = node["children"][item]
                        node["count"] += count
                for item in sorted(frequent, key=lambda x: (frequent[x], x)):
                    pattern = suffix + [item]
                    retain(pattern, frequent[item])
                    if len(pattern) >= maximum:
                        continue
                    conditional = []
                    for node in headers[item]:
                        path, parent = [], node["parent"]
                        while parent is not None and "item" in parent:
                            path.append(parent["item"])
                            parent = parent["parent"]
                        if path:
                            conditional.append((path, node["count"]))
                    if conditional:
                        mine(conditional, pattern)
            mine([(row, 1) for row in transactions], [])
        ordered = [{"items": list(pattern), "count": count, "support": count / len(transactions)} for pattern, count in sorted(patterns.items(), key=lambda p: (-p[1], p[0]))]
        scores = [sum(len(pattern) > 1 and set(pattern) <= row for pattern in patterns) for row in transactions]
        return result(scores, "frequent_pattern_membership_count", details={"patterns": ordered})
