"""Entity comparison suggestions. A match score never authorizes deduplication."""
from __future__ import annotations

import math

from ..contracts import Algorithm, AlgorithmSpec
from .common import abstain, bound, features, items, number, params, result, sigmoid, training


def levenshtein(left, right):
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        row = [i]
        for j, b in enumerate(right, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (a != b)))
        previous = row
    return previous[-1]


def jaro_winkler(left, right, prefix_scale=.1):
    if left == right:
        return 1.0
    if not left or not right:
        return 0.0
    window = max(0, max(len(left), len(right)) // 2 - 1)
    used_l, used_r = [False] * len(left), [False] * len(right)
    for i, a in enumerate(left):
        for j in range(max(0, i - window), min(len(right), i + window + 1)):
            if not used_r[j] and a == right[j]:
                used_l[i] = used_r[j] = True
                break
    matches = sum(used_l)
    if not matches:
        return 0.0
    a = [c for c, used in zip(left, used_l) if used]
    b = [c for c, used in zip(right, used_r) if used]
    transpositions = sum(x != y for x, y in zip(a, b)) / 2
    score = (matches / len(left) + matches / len(right) + (matches - transpositions) / matches) / 3
    prefix = 0
    for x, y in zip(left[:4], right[:4]):
        if x != y:
            break
        prefix += 1
    return score + prefix * prefix_scale * (1 - score) if score > .7 else score


class StringSimilarity(Algorithm):
    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "relationships", ("entity_resolution",), input_kind="pairs",
                                  description="Normalized edit distance" if mode == "levenshtein" else "Jaro matching-window/transposition similarity with Winkler prefix adjustment")

    def run(self, payload, *, state=None, config=None):
        pairs = payload.get("pairs")
        if pairs is None:
            pairs = [[payload.get("query", ""), row.get("text", "")] for row in items(payload, config)]
        if len(pairs) > bound(config, "max_items", 2048):
            raise ValueError("The entity pair budget was exceeded")
        scores = []
        for pair in pairs:
            left, right = (pair.get("left", ""), pair.get("right", "")) if isinstance(pair, dict) else pair
            left, right = str(left).casefold(), str(right).casefold()
            if max(len(left), len(right)) > bound(config, "max_string_length", 512, high=4096):
                raise ValueError("The entity text budget was exceeded")
            scores.append(1 - levenshtein(left, right) / max(1, len(left), len(right)) if self.mode == "levenshtein" else jaro_winkler(left, right))
        return result(scores, "string_similarity")


class FellegiSunter(Algorithm):
    spec = AlgorithmSpec("fellegi_sunter", "relationships", ("entity_resolution",),
                         description="Agreement/disagreement log-likelihood linkage with labelled estimates or two-component EM")

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        names = sorted({k for s in samples for k in features(s)})
        positive = [s for s in samples if bool(float(s["y"]))]
        negative = [s for s in samples if not bool(float(s["y"]))]
        if not positive or not negative:
            return {}
        def estimate(rows):
            return {k: (1 + sum(max(0, min(1, features(s).get(k, 0))) for s in rows)) / (len(rows) + 2) for k in names}
        return {"m": estimate(positive), "u": estimate(negative), "prior": len(positive) / len(samples), "samples": len(samples)}

    def run(self, payload, *, state=None, config=None):
        rows = [features(row) for row in items(payload, config)]
        if not rows and payload.get("pairs"):
            jw = StringSimilarity("jaro_winkler").run(payload, config=config)["scores"]
            lv = StringSimilarity("levenshtein").run(payload, config=config)["scores"]
            rows = [{"jaro": a, "edit": b} for a, b in zip(jw, lv)]
        if not rows:
            return abstain()
        names = sorted({k for row in rows for k in row})
        if not names:
            return abstain("Entity linkage needs comparison features")
        rows = [{k: max(0, min(1, row.get(k, 0))) for k in names} for row in rows]
        if not state or not state.get("m"):
            m, u, prior = {k: .8 for k in names}, {k: .2 for k in names}, .5
            for _ in range(bound(config, "em_iterations", 20, high=100)):
                weights = []
                for row in rows:
                    log_odds = math.log(prior / (1 - prior))
                    for k, x in row.items():
                        log_odds += x * math.log(m[k] / u[k]) + (1 - x) * math.log((1 - m[k]) / (1 - u[k]))
                    weights.append(sigmoid(log_odds))
                a, b = sum(weights), len(rows) - sum(weights)
                m = {k: (1 + sum(w * row[k] for w, row in zip(weights, rows))) / (a + 2) for k in names}
                u = {k: (1 + sum((1 - w) * row[k] for w, row in zip(weights, rows))) / (b + 2) for k in names}
                prior = (1 + a) / (len(rows) + 2)
            state = {"m": m, "u": u, "prior": prior}
        scores = []
        for row in rows:
            score = 0
            for k, m in state["m"].items():
                u = state["u"][k]
                x = row.get(k, 0)
                score += x * math.log(m / u) + (1 - x) * math.log((1 - m) / (1 - u))
            scores.append(score)
        return result(scores, "match_log_likelihood_ratio", details={"method": "labelled" if state.get("samples") else "unsupervised_em", "independence_assumption": True})


class Hungarian(Algorithm):
    spec = AlgorithmSpec("hungarian", "relationships", ("entity_resolution",), input_kind="matrix", complexity=3,
                         description="Minimum-cost one-to-one assignment by augmenting paths")

    def run(self, payload, *, state=None, config=None):
        cost = [[number(x) for x in row] for row in payload.get("matrix", [])]
        if not cost or not cost[0]:
            return abstain("Assignment needs a rectangular cost matrix")
        if any(len(row) != len(cost[0]) for row in cost) or max(len(cost), len(cost[0])) > bound(config, "max_assignment_size", 256, high=1024):
            raise ValueError("Invalid or oversized assignment matrix")
        original = cost
        transposed = len(cost) > len(cost[0])
        if transposed:
            cost = [list(row) for row in zip(*cost)]
        n, m = len(cost), len(cost[0])
        u, v, p, way = [0.] * (n + 1), [0.] * (m + 1), [0] * (m + 1), [0] * (m + 1)
        for i in range(1, n + 1):
            p[0], j0 = i, 0
            minimum, used = [math.inf] * (m + 1), [False] * (m + 1)
            while True:
                used[j0] = True
                i0, delta, j1 = p[j0], math.inf, 0
                for j in range(1, m + 1):
                    if not used[j]:
                        current = cost[i0 - 1][j - 1] - u[i0] - v[j]
                        if current < minimum[j]:
                            minimum[j], way[j] = current, j0
                        if minimum[j] < delta:
                            delta, j1 = minimum[j], j
                for j in range(m + 1):
                    if used[j]:
                        u[p[j]] += delta
                        v[j] -= delta
                    else:
                        minimum[j] -= delta
                j0 = j1
                if p[j0] == 0:
                    break
            while True:
                j1 = way[j0]
                p[j0] = p[j1]
                j0 = j1
                if j0 == 0:
                    break
        assignments = [(j - 1, p[j] - 1) if transposed else (p[j] - 1, j - 1) for j in range(1, m + 1) if p[j]]
        assignments.sort()
        costs = [original[i][j] for i, j in assignments]
        return result(costs, "assignment_cost", False, value={"assignments": [list(pair) for pair in assignments], "total_cost": sum(costs)})
