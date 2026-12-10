"""Stream changes and held-out calibration, with explicit statistical limits."""
from __future__ import annotations

import math
import statistics

from ..contracts import Algorithm, AlgorithmSpec
from .common import abstain, bound, features, items, number, params, result, sigmoid, training


def stream(payload, config):
    values = payload.get("values")
    if values is None:
        values = [row.get("features", {}).get("value", row.get("value")) for row in items(payload, config)]
    if len(values) > bound(config, "max_items", 2048):
        raise ValueError("The stream observation budget was exceeded")
    if any(v is None for v in values):
        return []
    return [number(v) for v in values]


class Temporal(Algorithm):
    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "temporal", ("temporal_change",), input_kind="values", online=mode != "change_point",
                                  target_kind="diagnostic",
                                  description={"cusum": "Two-sided cumulative standardized deviations", "ewma": "Exponentially weighted moving-average innovations", "change_point": "Penalized least-squares dynamic-programming segmentation", "seasonal_decomposition": "Centered moving-average seasonal and residual decomposition"}[mode])

    def fit(self, samples, *, config=None, previous=None):
        values = [number(s["y"]) for s in training(samples, config)]
        return {"mean": statistics.mean(values), "variance": statistics.pvariance(values), "samples": len(values)} if values else {}

    def run(self, payload, *, state=None, config=None):
        values = stream(payload, config)
        if len(values) < 3:
            return abstain("Change analysis needs at least three ordered observations")
        if self.mode == "ewma":
            alpha = number(params(config).get("alpha", .2))
            if not 0 < alpha <= 1:
                raise ValueError("EWMA alpha must be between zero and one")
            mean = (state or {}).get("mean", values[0])
            scores, smoothed = [], []
            for value in values:
                scores.append(abs(value - mean))
                mean = alpha * value + (1 - alpha) * mean
                smoothed.append(mean)
            return result(scores, "ewma_absolute_innovation", details={"smoothed": smoothed})
        if self.mode == "cusum":
            warmup = min(len(values), bound(config, "warmup", max(2, len(values) // 5)))
            mean = (state or {}).get("mean", statistics.mean(values[:warmup]))
            variance = (state or {}).get("variance", statistics.pvariance(values[:warmup]))
            deviation = max(math.sqrt(variance), number(params(config).get("minimum_scale", 1e-6)))
            allowance = number(params(config).get("allowance", .5))
            positive = negative = 0.0
            scores = []
            for value in values:
                z = (value - mean) / deviation
                positive, negative = max(0, positive + z - allowance), max(0, negative - z - allowance)
                scores.append(max(positive, negative))
            return result(scores, "standardized_cusum", details={"reference_mean": mean, "reference_scale": deviation, "warmup": warmup})
        if self.mode == "seasonal_decomposition":
            if len(values) < 6:
                return abstain("Seasonal decomposition needs at least two periods")
            if "period" in params(config):
                period = bound(config, "period", 2, low=2)
            else:
                mean = statistics.mean(values)
                period = max(range(2, max(3, min(len(values) // 2, 48) + 1)), key=lambda lag: sum((values[i] - mean) * (values[i - lag] - mean) for i in range(lag, len(values))) / max(1, len(values) - lag))
            if len(values) < 2 * period:
                return abstain("Seasonal decomposition needs two full requested periods")
            trend = [statistics.mean(values[max(0, i - period // 2):min(len(values), i + (period + 1) // 2)]) for i in range(len(values))]
            seasonal = [statistics.mean([values[i] - trend[i] for i in range(phase, len(values), period)]) for phase in range(period)]
            center = statistics.mean(seasonal)
            seasonal = [v - center for v in seasonal]
            residuals = [x - trend[i] - seasonal[i % period] for i, x in enumerate(values)]
            return result([abs(v) for v in residuals], "absolute_seasonal_residual", details={"period": period, "trend": trend, "seasonal": seasonal, "residuals": residuals})
        if len(values) > bound(config, "max_segment_samples", 512, high=4096):
            raise ValueError("Change-point segmentation exceeds its quadratic resource budget")
        minimum = bound(config, "min_segment", 3)
        prefix, squares = [0.0], [0.0]
        for value in values:
            prefix.append(prefix[-1] + value)
            squares.append(squares[-1] + value * value)
        penalty = max(0, number(params(config).get("penalty", max(1e-8, statistics.pvariance(values)) * math.log(len(values)))))
        costs, previous = [0.0] + [math.inf] * len(values), [-1] * (len(values) + 1)
        for end in range(minimum, len(values) + 1):
            for start in range(0, end - minimum + 1):
                if start and start < minimum:
                    continue
                length = end - start
                sse = max(0, squares[end] - squares[start] - (prefix[end] - prefix[start]) ** 2 / length)
                candidate = costs[start] + sse + (penalty if start else 0)
                if candidate < costs[end]:
                    costs[end], previous[end] = candidate, start
        ends, cursor = [], len(values)
        while cursor > 0 and previous[cursor] >= 0:
            ends.append(previous[cursor])
            cursor = previous[cursor]
        changes = sorted(x for x in ends if x)
        return result([float(i in changes) for i in range(len(values))], "penalized_change_point_indicator", details={"change_points": changes, "penalty": penalty})


class Drift(Algorithm):
    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "reliability", ("reliability", "temporal_change"), input_kind="values", online=True,
                                  target_kind="diagnostic",
                                  description="DDM Bernoulli error-rate drift detector" if mode == "ddm" else "Page-Hinkley cumulative mean-change detector")

    def run(self, payload, *, state=None, config=None):
        values = stream(payload, config)
        minimum = bound(config, "warmup", 20)
        if len(values) < minimum:
            return abstain("The drift detector needs its configured warmup observations")
        if self.mode == "ddm" and any(v not in (0, 1) for v in values):
            return abstain("DDM requires verified binary error indicators, not arbitrary measurements")
        scores, changes = [], []
        if self.mode == "ddm":
            total, best_p, best_s = 0.0, math.inf, math.inf
            for i, error in enumerate(values, 1):
                total += error
                p = total / i
                s = math.sqrt(p * (1 - p) / i)
                if i >= minimum and p + s < best_p + best_s:
                    best_p, best_s = p, s
                score = (p + s - best_p) / max(1e-12, best_s) if i >= minimum else 0.0
                scores.append(max(0, score))
                if i >= minimum and p + s > best_p + number(params(config).get("threshold", 3)) * best_s:
                    changes.append(i - 1)
        else:
            mean, cumulative, low = 0.0, 0.0, 0.0
            delta = number(params(config).get("delta", .005))
            threshold = number(params(config).get("threshold", 10))
            for i, value in enumerate(values, 1):
                mean += (value - mean) / i
                cumulative += value - mean - delta
                low = min(low, cumulative)
                score = cumulative - low
                scores.append(score)
                if i >= minimum and score > threshold:
                    changes.append(i - 1)
        return result(scores, "drift_statistic", details={"drift_detected": bool(changes), "change_indices": changes})


class Calibration(Algorithm):
    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "reliability", ("reliability",), supervised=True, min_samples=8,
                                  target_kind="interval" if mode == "conformal_prediction" else "classification",
                                  description={"platt_scaling": "Fitted sigmoid calibration of held-out scores", "isotonic_regression": "Pool-adjacent-violators monotone calibration", "conformal_prediction": "Split-conformal residual intervals with finite-sample quantile"}[mode])

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        field = "prediction" if self.mode == "conformal_prediction" else "score"
        if not samples or any(field not in features(s) for s in samples):
            return {}
        data = [(features(s)[field], number(s["y"])) for s in samples]
        if self.mode == "conformal_prediction":
            return {"residuals": sorted(abs(x - y) for x, y in data), "samples": len(data)}
        if any(y not in (0, 1) for _, y in data):
            raise ValueError("Probability calibration needs verified binary labels")
        if self.mode == "isotonic_regression":
            grouped = {}
            for x, y in data:
                values = grouped.setdefault(x, [0.0, 0])
                values[0] += y
                values[1] += 1
            blocks = []
            for x, (total, count) in sorted(grouped.items()):
                blocks.append([x, x, total, count])
                while len(blocks) > 1 and blocks[-2][2] / blocks[-2][3] > blocks[-1][2] / blocks[-1][3]:
                    right, left = blocks.pop(), blocks.pop()
                    blocks.append([left[0], right[1], left[2] + right[2], left[3] + right[3]])
            return {"blocks": blocks, "samples": len(data)}
        a = b = 0.0
        positive = sum(y for _, y in data)
        high, low = (positive + 1) / (positive + 2), 1 / (len(data) - positive + 2)
        mean = statistics.mean(x for x, _ in data)
        scale = max(1e-6, statistics.pstdev(x for x, _ in data))
        normalized = [((x - mean) / scale, high if y else low) for x, y in data]
        for _ in range(bound(config, "epochs", 100, high=1000)):
            ga = gb = 0.0
            for x, y in normalized:
                error = sigmoid(a * x + b) - y
                ga += error * x
                gb += error
            a -= .1 * ga / len(data)
            b -= .1 * gb / len(data)
        return {"a": a, "b": b, "mean": mean, "scale": scale, "samples": len(data)}

    def run(self, payload, *, state=None, config=None):
        if not state:
            return abstain("Calibration needs independent labelled calibration examples")
        current = items(payload, config)
        field = "prediction" if self.mode == "conformal_prediction" else "score"
        if any(field not in features(row) for row in current):
            return abstain("Calibration input is missing " + field)
        values = [features(row)[field] for row in current]
        if self.mode == "conformal_prediction":
            residuals = state.get("residuals", [])
            alpha = number(params(config).get("alpha", .1))
            if not 0 < alpha < 1:
                raise ValueError("Conformal alpha must be between zero and one")
            rank = math.ceil((len(residuals) + 1) * (1 - alpha))
            if not residuals or rank > len(residuals):
                return abstain("There are too few calibration examples for a finite requested interval")
            width = residuals[rank - 1]
            return result([width] * len(values), "conformal_interval_half_width", False,
                          predictions=values,
                          details={"intervals": [[x - width, x + width] for x in values], "alpha": alpha,
                                   "assumptions": "Independent calibration split and exchangeable future examples; drift may invalidate coverage"})
        if self.mode == "platt_scaling":
            if "a" not in state:
                return abstain()
            scores = [sigmoid(state["a"] * (v - state["mean"]) / state["scale"] + state["b"]) for v in values]
        else:
            blocks = state.get("blocks", [])
            if not blocks:
                return abstain()
            scores = []
            for value in values:
                block = next((b for b in blocks if value <= b[1]), blocks[-1])
                scores.append(block[2] / block[3])
        return result(scores, "empirically_calibrated_probability", details={"calibration_samples": state["samples"]})
