"""Offline UFE models. Each fit sees a training prefix only and returns future estimates."""
from __future__ import annotations

import math
import random
from decimal import Decimal as D
from typing import Callable

from .forecast_classical import ses, croston, tsb, holt_winters_additive
from .forecast_lag_models import seasonal_drift, ridge_lags, lag_knn, lag_quantile


def _constant(value, horizon):
    return [value] * horizon


def naive(y, horizon, cfg):
    return _constant(y[-1], horizon)


def seasonal(y, horizon, cfg):
    period = cfg["season_length"]
    return [y[-period + step % period] for step in range(horizon)]


def moving_average(y, horizon, cfg):
    recent = y[-cfg["moving_window"]:]
    return _constant(sum(recent) / len(recent), horizon)


def trend(y, horizon, cfg):
    """OLS. Centered time coordinates avoid cancellation for large observations."""
    n = len(y)
    center = D(n - 1) / 2
    mean = sum(y) / n
    covariance = sum((index - center) * (value - mean) for index, value in enumerate(y))
    slope = covariance * 12 / (n * (n * n - 1))
    return [mean + (n + step - center) * slope for step in range(horizon)]


def holt(y, horizon, cfg):
    """Holt's damped additive trend, one forward pass."""
    alpha, beta, damp = D("0.4"), D("0.2"), D("0.94")
    level, slope = y[0], y[1] - y[0]
    for value in y[1:]:
        before = level
        level = alpha * value + (1 - alpha) * (level + damp * slope)
        slope = beta * (level - before) + (1 - beta) * damp * slope
    result = []
    for _ in range(horizon):
        slope *= damp
        level += slope
        result.append(level)
    return result


def sba(y, horizon, cfg):
    """Syntetos-Boylan approximation for intermittent nonnegative demand."""
    alpha = D("0.15")
    last, size, interval = -1, None, None
    for index, value in enumerate(y):
        if value < 0:
            raise ValueError("SBA requires nonnegative observations in every training prefix.")
        if value:
            gap = D(index - last)
            if size is None:
                size, interval = value, gap
            else:
                size += alpha * (value - size)
                interval += alpha * (gap - interval)
            last = index
    if not size:
        raise ValueError("SBA needs positive demand.")
    return _constant((1 - alpha / 2) * size / interval, horizon)


def ridge(y, horizon, cfg):
    """A regularized mean-reverting AR(1) fit with bounded recursion."""
    mean = sum(y) / len(y)
    x = [v - mean for v in y]
    variance = sum(v * v for v in x[:-1])
    weight = (sum(a * b for a, b in zip(x, x[1:])) / (variance * D("1.05"))
              if variance else D(0))
    weight = max(-1, min(1, weight))
    result, current = [], x[-1]
    for _ in range(horizon):
        current *= weight
        result.append(mean + current)
    return result


def quantile_regression(y, horizon, cfg):
    """Use the installed AICL regression adapter as an actual fitted candidate."""
    from .intelligence.registry import AlgorithmRegistry
    adapter = AlgorithmRegistry().get("quantile_regression")
    y = y[-cfg["ml_window"]:]
    options = {"quantile": .5, "epochs": cfg["epochs"], "max_items": 2048}
    samples = [{"features": {"time": i}, "y": float(value)} for i, value in enumerate(y)]
    state = adapter.fit(samples, config=options)
    predictions = []
    for start in range(len(y), len(y) + horizon, options["max_items"]):
        end = min(start + options["max_items"], len(y) + horizon)
        items = [{"features": {"time": i}} for i in range(start, end)]
        computed = adapter.run({"items": items}, state=state, config=options)
        if computed["status"] != "ok":
            raise ValueError("AICL regression abstained.")
        predictions.extend(D(str(value)) for value in computed["scores"])
    return predictions


def neural(y, horizon, cfg):
    """Portable lag regressor with two trained tanh hidden layers and a linear readout.

    Deterministic initialization and prefix-only normalization. No asset, external
    service, future observation or cross-scope parameter cache is consulted.
    """
    y = y[-cfg["ml_window"]:]
    center = sum(y) / len(y)
    spread = max(abs(v - center) for v in y) or D(1)
    data = [float((v - center) / spread) for v in y]
    rng = random.Random(cfg["seed"])
    widths = (5, 6, 3, 1)
    layers = [[[rng.uniform(-.45, .45) for _ in range(inputs)] + [0.]
               for _ in range(outputs)] for inputs, outputs in zip(widths, widths[1:])]

    def forward(sequence):
        activations = [sequence[-widths[0]:] + [1.]]
        for layer in layers:
            next_layer = [sum(x * w for x, w in zip(activations[-1], weights)) for weights in layer]
            if layer is not layers[-1]:
                next_layer = [math.tanh(x) for x in next_layer]
            activations.append(next_layer + [1.])
        return activations

    for epoch in range(cfg["epochs"]):
        rate = .025 / math.sqrt(epoch + 1)
        for t in range(widths[0], len(data)):
            activations = forward(data[t - widths[0]:t])
            delta = [activations[-1][0] - data[t]]
            for layer_id in reversed(range(len(layers))):
                layer = layers[layer_id]
                inputs = activations[layer_id]
                if layer_id:
                    upstream = [(1 - x * x) * sum(w[i] * d for w, d in zip(layer, delta))
                                for i, x in enumerate(inputs[:-1])]
                for weights, error in zip(layer, delta):
                    for i, x in enumerate(inputs):
                        weights[i] -= rate * error * x
                if layer_id:
                    delta = upstream
    predictions = []
    for _ in range(horizon):
        data.append(forward(data)[-1][0])
        predictions.append(center + spread * D(str(data[-1])))
    return predictions


# Only trusted local callables. Order is the preference among exact score ties.
# The minimum applies to the earliest training fold, never the full sample.
MODELS: dict[str, tuple[Callable, int, str]] = {
    "naive": (naive, 1, "last observation"),
    "seasonal": (seasonal, 2, "seasonal baseline"),
    "moving_average": (moving_average, 3, "moving average"),
    "trend": (trend, 4, "least squares"),
    "holt": (holt, 5, "damped exponential smoothing"),
    "sba": (sba, 6, "intermittent demand"),
    "ridge": (ridge, 8, "regularized autoregression"),
    "quantile_regression": (quantile_regression, 10, "AICL median regression"),
    "neural": (neural, 64, "two hidden layer lag network"),
    "ses": (ses, 2, "simple exponential smoothing"),
    "croston": (croston, 6, "classical intermittent demand"),
    "tsb": (tsb, 6, "intermittent demand with decaying occurrence probability"),
    "holt_winters_additive": (holt_winters_additive, 4, "additive level, trend and seasonal smoothing"),
    "seasonal_drift": (seasonal_drift, 4, "additive seasonal drift"),
    "ridge_lags": (ridge_lags, 12, "regularized multi-lag autoregression"),
    "lag_knn": (lag_knn, 12, "nearest historical lag analog regression"),
    "lag_quantile": (lag_quantile, 12, "AICL fitted median lag regression"),
}
ML_MODELS = frozenset({"ridge", "quantile_regression", "neural", "ridge_lags", "lag_knn", "lag_quantile"})
LAG_MODELS = frozenset({"ridge_lags", "lag_knn", "lag_quantile"})


def candidates(prefix, cfg):
    active, skipped = {}, {}
    for model, (fit, minimum, family) in MODELS.items():
        reason = None
        if model in ML_MODELS and not cfg["learning_enabled"]:
            reason = "Learning disabled"
        elif model in cfg["disabled_algorithms"] or (model == "lag_quantile" and "quantile_regression" in cfg["disabled_algorithms"]):
            reason = "Disabled by algorithm preferences"
        elif len(prefix) < minimum:
            reason = f"Needs {minimum} periods before the first backtest"
        elif model in ("quantile_regression", "neural") and cfg["ml_window"] < minimum:
            reason = "Configured ML training window is too short"
        elif model == "seasonal" and not (2 <= cfg["season_length"] <= len(prefix)):
            reason = "No complete training season"
        elif model in ("holt_winters_additive", "seasonal_drift") and not (2 <= cfg["season_length"] <= len(prefix) // 2):
            reason = "Requires two complete training seasons"
        elif model in LAG_MODELS and min(len(prefix), cfg["ml_window"]) - cfg.get("forecast_lag_count", 3) < max(
                2 * cfg.get("forecast_lag_count", 3), cfg.get("forecast_neighbors", 5) if model == "lag_knn" else 0):
            reason = "Insufficient prefix history for selected lags or neighbors"
        elif model in ("sba", "croston", "tsb") and (min(prefix) != 0 or sum(v > 0 for v in prefix) < 2):
            reason = "Requires intermittent nonnegative demand with at least two occurrences"
        if reason:
            skipped[model] = reason
        else:
            active[model] = fit
    return active, skipped
