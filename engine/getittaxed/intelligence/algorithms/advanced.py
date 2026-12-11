"""Bounded ALIA methods with JSON state and explicitly advisory outputs.

These are executable statistical methods, not pretrained semantic models. The
same adapters run in the existing isolated AICL worker and evaluation lifecycle.
"""
from __future__ import annotations

import copy
import math
import random
import statistics
from collections import Counter

from ..contracts import Algorithm, AlgorithmSpec
from .common import abstain, bound, features, items, matrix, number, params, result, softmax, training
from .supervised import CLASSIFY, classify_output


def _scale(data):
    width = len(data[0]) if data else 0
    center = [statistics.mean(row[j] for row in data) for j in range(width)]
    scale = [max(1e-8, statistics.pstdev(row[j] for row in data)) for j in range(width)]
    return center, scale


def _transform(data, center, scale):
    return [[max(-50., min(50., (value - center[j]) / scale[j])) for j, value in enumerate(row)] for row in data]


class FewShotPrototype(Algorithm):
    spec = AlgorithmSpec("few_shot_prototypes", "document", CLASSIFY, supervised=True, min_samples=2,
                         parameter_space={"temperature": (.25, 1., 4.), "shrinkage": (0., .25, 1.)},
                         description="Standardized nearest class prototypes with few-shot shrinkage and frozen feature transfer")

    def fit(self, samples, *, config=None, previous=None):
        rows = training(samples, config)
        if not rows:
            return {}
        # A previous transform can transfer a fixed feature representation. It
        # does not transfer labels or old prototypes into the new population.
        basis = (previous or {}).get("basis")
        data, names = matrix(rows, basis.get("features") if basis else None, config)
        if not names:
            return {}
        if basis:
            center, scale = basis["center"], basis["scale"]
            if len(center) != len(names) or len(scale) != len(names) or any(number(s) <= 0 for s in scale):
                raise ValueError("The frozen feature basis is incompatible.")
        else:
            center, scale = _scale(data)
        data = _transform(data, center, scale)
        classes = sorted({str(row["y"]) for row in rows})
        shrinkage = number(params(config).get("shrinkage", .25))
        if not 0 <= shrinkage <= 100:
            raise ValueError("Prototype shrinkage must be between zero and 100.")
        counts = Counter(str(row["y"]) for row in rows)
        prototypes = []
        for label in classes:
            selected = [vector for vector, row in zip(data, rows) if str(row["y"]) == label]
            prototypes.append([sum(row[j] for row in selected) / (len(selected) + shrinkage) for j in range(len(names))])
        return {"basis": {"features": names, "center": center, "scale": scale}, "classes": classes,
                "prototypes": prototypes, "counts": dict(counts), "samples": len(rows),
                "feature_transfer": bool(basis), "label_transfer": False}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("prototypes"):
            return abstain("Few-shot adaptation requires reliable labelled examples.")
        basis = state["basis"]
        data, _ = matrix(items(payload, config), basis["features"], config)
        data = _transform(data, basis["center"], basis["scale"])
        temperature = number(params(config).get("temperature", 1.))
        if not .001 <= temperature <= 100:
            raise ValueError("Prototype temperature must be between .001 and 100.")
        probabilities = [softmax([-sum((x - y) ** 2 for x, y in zip(row, prototype)) /
                                   (temperature * max(1, len(row))) for prototype in state["prototypes"]]) for row in data]
        output = classify_output(probabilities, state["classes"])
        output["details"].update(samples=state["samples"], feature_transfer=state["feature_transfer"],
                                 probabilities_calibrated=False, financial_authority=False)
        return output


class MarkovWorkflow(Algorithm):
    spec = AlgorithmSpec("markov_workflow", "personalization", ("workflow_prediction",), supervised=True,
                         online=True, min_samples=2, parameter_space={"smoothing": (.25, 1., 4.)},
                         description="First-order conditional workflow transition probabilities with page-specific backoff")

    @staticmethod
    def context(row):
        raw = row.get("x", row.get("features", {}))
        previous = str(raw.get("previous_action", raw.get("previous_page", "__start__")))[:128]
        page = str(raw.get("page", ""))[:128]
        return page + "\x1f" + previous

    def fit(self, samples, *, config=None, previous=None):
        value = copy.deepcopy(previous or {"transitions": {}, "counts": {}, "samples": 0})
        for row in training(samples, config):
            label = str(row["y"])
            if len(label) > 128:
                raise ValueError("Workflow labels must be bounded action identifiers.")
            context = self.context(row)
            transitions = value["transitions"].setdefault(context, {})
            transitions[label] = transitions.get(label, 0) + 1
            value["counts"][label] = value["counts"].get(label, 0) + 1
            value["samples"] += 1
        if len(value["transitions"]) > bound(config, "max_workflow_contexts", 2048, high=16384):
            raise ValueError("The workflow context budget was exceeded.")
        return value

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("counts"):
            return abstain("Workflow prediction requires permitted observed transitions.")
        alpha = number(params(config).get("smoothing", 1.))
        if not 0 < alpha <= 100:
            raise ValueError("Markov smoothing must be positive and bounded.")
        classes = sorted(state["counts"])
        total = sum(state["counts"].values())
        prior = [(state["counts"][label] + alpha) / (total + alpha * len(classes)) for label in classes]
        probabilities, support = [], []
        for row in items(payload, config):
            counts = state["transitions"].get(self.context(row), {})
            n = sum(counts.values())
            support.append(n)
            probabilities.append([(counts.get(label, 0) + alpha * base) / (n + alpha)
                                  for label, base in zip(classes, prior)])
        output = classify_output(probabilities, classes)
        output["details"].update(transition_support=support, recommendation_only=True, actions_performed=0)
        return output


class TaskSimilarityPortfolio(Algorithm):
    spec = AlgorithmSpec("task_similarity_portfolio", "optimization", ("strategy_selection",),
                         supervised=True, min_samples=4, target_kind="reward",
                         parameter_space={"neighbors": (3, 5, 9), "distance_floor": (.01, .1, 1.)},
                         description="Context-neighbor algorithm portfolio from evaluated task utilities")

    def fit(self, samples, *, config=None, previous=None):
        rows = training(samples, config)
        data, names = matrix(rows, config=config)
        if not rows or not names:
            return {}
        labels = [number(row["y"]) for row in rows]
        if any(not 0 <= value <= 1 for value in labels):
            raise ValueError("Portfolio utilities must lie between zero and one.")
        center, scale = _scale(data)
        return {"features": names, "center": center, "scale": scale,
                "data": _transform(data, center, scale), "utilities": labels,
                "samples": len(rows), "groups": [str(row.get("group", "")) for row in rows]}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("data"):
            return abstain("Portfolio selection needs independently observed algorithm utilities.")
        data, _ = matrix(items(payload, config), state["features"], config)
        data = _transform(data, state["center"], state["scale"])
        k = min(len(state["data"]), bound(config, "neighbors", 5, high=256))
        floor = number(params(config).get("distance_floor", .1))
        if not 0 < floor <= 100:
            raise ValueError("The portfolio distance floor must be positive and bounded.")
        scores, supports = [], []
        for row in data:
            nearest = sorted((sum((a - b) ** 2 for a, b in zip(row, other)), index)
                             for index, other in enumerate(state["data"]))[:k]
            weights = [1 / (floor + distance) for distance, _ in nearest]
            scores.append(sum(weight * state["utilities"][index] for weight, (_, index) in zip(weights, nearest)) / sum(weights))
            supports.append(len({state["groups"][index] for _, index in nearest}))
        return result(scores, "neighbor_expected_utility", predictions=scores,
                      details={"independent_neighbor_groups": supports, "causal_improvement_claim": False,
                               "configuration_changed": False})


class BayesianBootstrapEnsemble(Algorithm):
    spec = AlgorithmSpec("bayesian_bootstrap_ensemble", "reliability", ("reliability", "personalization", "provider_ranking"),
                         supervised=True, min_samples=4, target_kind="reward", complexity=3.,
                         parameter_space={"bandwidth": (.5, 1., 2.), "draws": (16, 32, 64)},
                         description="Dirichlet Bayesian bootstrap of kernel expected utility, with posterior uncertainty")

    def fit(self, samples, *, config=None, previous=None):
        rows = training(samples, config)
        if len(rows) > bound(config, "max_bootstrap_samples", 512, high=2048):
            raise ValueError("Bayesian-bootstrap memory budget exceeded.")
        data, names = matrix(rows, config=config)
        if not data or not names:
            return {}
        labels = [number(row["y"]) for row in rows]
        if any(not 0 <= value <= 1 for value in labels):
            raise ValueError("Bayesian utility observations must lie between zero and one.")
        center, scale = _scale(data)
        # One bootstrap weight per independent group prevents a large audit
        # from masquerading as many independent observations.
        groups = list(dict.fromkeys(str(row.get("group", index)) for index, row in enumerate(rows)))
        group_index = {group: index for index, group in enumerate(groups)}
        rng = random.Random(bound(config, "seed", 17, low=0))
        draws = bound(config, "draws", 32, low=8, high=256)
        weights = []
        for _ in range(draws):
            raw = [rng.expovariate(1.) for _ in groups]
            weights.append([value / sum(raw) for value in raw])
        return {"features": names, "center": center, "scale": scale, "data": _transform(data, center, scale),
                "labels": labels, "groups": [group_index[str(row.get("group", index))] for index, row in enumerate(rows)],
                "weights": weights, "samples": len(rows), "independent_groups": len(groups)}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("weights"):
            return abstain("Bayesian uncertainty needs observed utilities from independent groups.")
        data, _ = matrix(items(payload, config), state["features"], config)
        data = _transform(data, state["center"], state["scale"])
        bandwidth = number(params(config).get("bandwidth", 1.))
        if not .001 <= bandwidth <= 100:
            raise ValueError("Kernel bandwidth must be between .001 and 100.")
        scores, variances, intervals = [], [], []
        for row in data:
            distances = [sum((a - b) ** 2 for a, b in zip(row, known)) / max(1, len(row)) for known in state["data"]]
            nearest = min(distances)
            kernel = [math.exp(-(distance - nearest) / (2 * bandwidth * bandwidth)) for distance in distances]
            posterior = []
            for group_weights in state["weights"]:
                weights = [value * group_weights[group] for value, group in zip(kernel, state["groups"])]
                posterior.append(sum(weight * label for weight, label in zip(weights, state["labels"])) / sum(weights))
            scores.append(statistics.mean(posterior))
            variances.append(statistics.pvariance(posterior))
            ordered = sorted(posterior)
            intervals.append([ordered[int(.05 * (len(ordered) - 1))], ordered[math.ceil(.95 * (len(ordered) - 1))]])
        return result(scores, "bayesian_bootstrap_expected_utility", predictions=scores,
                      details={"posterior_mean_variance": variances, "posterior_mean_intervals": intervals,
                               "independent_groups": state["independent_groups"], "draws": len(state["weights"]),
                               "coverage_guarantee": False,
                               "assumptions": "Exchangeable independent groups; intervals describe expected utility, not future financial outcomes."})


class MatrixProfile(Algorithm):
    spec = AlgorithmSpec("matrix_profile", "analytics", ("anomaly_detection", "temporal_change"),
                         input_kind="values", target_kind="diagnostic", complexity=4.,
                         parameter_space={"window": (4, 8, 16)},
                         description="Exact bounded z-normalized subsequence self-join with a nontrivial-match exclusion zone")

    def run(self, payload, *, state=None, config=None):
        values = payload.get("values")
        if values is None:
            values = [features(row).get("value") for row in items(payload, config)]
        if not isinstance(values, list) or len(values) > bound(config, "max_profile_samples", 512, high=2048):
            raise ValueError("The matrix-profile observation budget was exceeded.")
        if any(value is None for value in values):
            return abstain("Matrix profiles require an ordered complete numeric series.")
        values = [number(value) for value in values]
        window = bound(config, "window", 4, low=2, high=256)
        count = len(values) - window + 1
        exclusion = max(1, math.ceil(window / 2))
        if count <= exclusion + 1:
            return abstain("There are too few non-overlapping subsequences for a self-join.")
        if count * count * window > bound(config, "max_profile_work", 4_000_000, high=32_000_000):
            raise ValueError("The exact matrix-profile quadratic work budget was exceeded.")
        subsequences, constants = [], []
        for start in range(count):
            row = values[start:start + window]
            mean, scale = statistics.mean(row), statistics.pstdev(row)
            constants.append(scale <= 1e-12)
            subsequences.append([(value - mean) / scale for value in row] if scale > 1e-12 else [0.] * window)
        profile, neighbors = [math.inf] * count, [-1] * count
        for left in range(count):
            for right in range(left + exclusion + 1, count):
                if constants[left] and constants[right]:
                    distance = 0.
                elif constants[left] or constants[right]:
                    distance = math.sqrt(window)
                else:
                    distance = math.sqrt(sum((a - b) ** 2 for a, b in zip(subsequences[left], subsequences[right])))
                if distance < profile[left]:
                    profile[left], neighbors[left] = distance, right
                if distance < profile[right]:
                    profile[right], neighbors[right] = distance, left
        if any(not math.isfinite(value) for value in profile):
            return abstain("Some subsequences have no admissible nontrivial match; provide a longer series.")
        # Explicit point projection preserves the population presented to AICL;
        # the actual subsequence profile and neighbor identities are retained.
        scores = [max(profile[max(0, position - window + 1):min(position + 1, count)]) for position in range(len(values))]
        return result(scores, "maximum_covering_subsequence_distance",
                      details={"matrix_profile": profile, "neighbor_start_indices": neighbors, "window": window,
                               "exclusion_zone": exclusion, "statistic_is_probability": False,
                               "financial_anomaly_verified": False})


def _symmetric_eigen(value):
    """Jacobi eigendecomposition for the small Gram matrices admitted below."""
    matrix_ = [row[:] for row in value]
    width = len(matrix_)
    vectors = [[float(i == j) for j in range(width)] for i in range(width)]
    for _ in range(max(1, 40 * width * width)):
        if width < 2:
            break
        left, right = max(((i, j) for i in range(width) for j in range(i + 1, width)), key=lambda pair: abs(matrix_[pair[0]][pair[1]]))
        if abs(matrix_[left][right]) < 1e-10:
            break
        angle = .5 * math.atan2(2 * matrix_[left][right], matrix_[right][right] - matrix_[left][left])
        sine, cosine = math.sin(angle), math.cos(angle)
        a, b, d = matrix_[left][left], matrix_[left][right], matrix_[right][right]
        matrix_[left][left] = cosine * cosine * a - 2 * sine * cosine * b + sine * sine * d
        matrix_[right][right] = sine * sine * a + 2 * sine * cosine * b + cosine * cosine * d
        matrix_[left][right] = matrix_[right][left] = 0.
        for index in range(width):
            if index not in (left, right):
                a, b = matrix_[index][left], matrix_[index][right]
                matrix_[index][left] = matrix_[left][index] = cosine * a - sine * b
                matrix_[index][right] = matrix_[right][index] = sine * a + cosine * b
            a, b = vectors[index][left], vectors[index][right]
            vectors[index][left], vectors[index][right] = cosine * a - sine * b, sine * a + cosine * b
    return [max(0., matrix_[i][i]) for i in range(width)], vectors


def _singular_shrink(value, threshold):
    width = len(value[0])
    gram = [[sum(row[i] * row[j] for row in value) for j in range(width)] for i in range(width)]
    eigenvalues, vectors = _symmetric_eigen(gram)
    factors = [max(0., 1 - threshold / math.sqrt(item)) if item > 1e-18 else 0. for item in eigenvalues]
    transform = [[sum(vectors[i][k] * factors[k] * vectors[j][k] for k in range(width)) for j in range(width)] for i in range(width)]
    return [[sum(row[k] * transform[k][j] for k in range(width)) for j in range(width)] for row in value]


class RobustPCA(Algorithm):
    spec = AlgorithmSpec("robust_pca", "analytics", ("anomaly_detection", "pattern_discovery"),
                         target_kind="diagnostic", complexity=6.,
                         description="Principal-component pursuit via nuclear and sparse soft-thresholding with a checked residual")

    def run(self, payload, *, state=None, config=None):
        current = items(payload, config)
        data, names = matrix(current, config=config)
        if len(data) < 3 or not names:
            return abstain("Robust PCA needs at least three multivariate observations.")
        if len(data) > bound(config, "max_rpca_rows", 128, high=512) or len(names) > bound(config, "max_rpca_dimensions", 12, high=24):
            raise ValueError("The bounded robust-PCA matrix budget was exceeded.")
        center = [statistics.median(row[j] for row in data) for j in range(len(names))]
        data = [[value - center[j] for j, value in enumerate(row)] for row in data]
        norm = math.sqrt(sum(value * value for row in data for value in row))
        if norm <= 1e-12:
            return result([0.] * len(data), "sparse_component_row_norm", details={"converged": True, "relative_residual": 0., "iterations": 0})
        rows, width = len(data), len(names)
        gram = [[sum(row[i] * row[j] for row in data) for j in range(width)] for i in range(width)]
        spectral = math.sqrt(max(_symmetric_eigen(gram)[0]))
        penalty = 1 / math.sqrt(max(rows, width))
        dual_norm = max(spectral, max(abs(value) for row in data for value in row) / penalty)
        dual = [[value / dual_norm for value in row] for row in data]
        sparse = [[0.] * width for _ in data]
        mu = 1.25 / max(1e-12, spectral)
        limit = bound(config, "iterations", 60, low=2, high=200)
        tolerance = number(params(config).get("tolerance", 1e-6))
        if not 1e-10 <= tolerance <= .01:
            raise ValueError("Robust-PCA tolerance is outside its supported range.")
        for iteration in range(1, limit + 1):
            low_rank = _singular_shrink([[data[i][j] - sparse[i][j] + dual[i][j] / mu for j in range(width)] for i in range(rows)], 1 / mu)
            sparse = [[math.copysign(max(0., abs(data[i][j] - low_rank[i][j] + dual[i][j] / mu) - penalty / mu),
                                     data[i][j] - low_rank[i][j] + dual[i][j] / mu) for j in range(width)] for i in range(rows)]
            residual = [[data[i][j] - low_rank[i][j] - sparse[i][j] for j in range(width)] for i in range(rows)]
            error = math.sqrt(sum(value * value for row in residual for value in row)) / norm
            if error <= tolerance:
                break
            dual = [[dual[i][j] + mu * residual[i][j] for j in range(width)] for i in range(rows)]
            mu = min(mu * 1.5, 1e7 / max(1e-12, spectral))
        output = result([math.sqrt(sum(value * value for value in row)) for row in sparse], "sparse_component_row_norm",
                        details={"converged": error <= tolerance, "relative_residual": error, "iterations": iteration,
                                 "features": names, "financial_anomaly_verified": False,
                                 "assumptions": "Low-rank structure with a sparse corruption component; scale and domain appropriateness require review."})
        if error > tolerance:
            output.update(status="insufficient_data", scores=[], abstention_reason="Robust-PCA did not meet its residual tolerance within the work budget.")
        return output


def advanced_algorithms():
    return [FewShotPrototype(), MarkovWorkflow(), TaskSimilarityPortfolio(), BayesianBootstrapEnsemble(), MatrixProfile(), RobustPCA()]
