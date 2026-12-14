"""Portable fitted lag models, admitted and evaluated on chronological prefixes.

No future observation, external service, retained cross-company model or
unqualified dependency is consulted. Actual published forecasts still pass the
UFE's existing independently checked selection/calibration/holdout contract.
"""
from decimal import Decimal as D
from heapq import nsmallest
import math


def seasonal_drift(y, horizon, cfg):
    """Seasonal naive with a fitted additive per-cycle change."""
    p = cfg["season_length"]
    if p < 2 or len(y) < 2 * p:
        raise ValueError("Seasonal drift requires two complete training seasons.")
    growth = sum(y[i] - y[i-p] for i in range(p, len(y))) / (len(y) - p)
    return [y[-p + i % p] + growth * (1 + i // p) for i in range(horizon)]


def _window(y, cfg):
    y = y[-cfg["ml_window"]:]
    lag = cfg.get("forecast_lag_count", 3)
    if type(lag) is not int or not 1 <= lag <= 12 or len(y) - lag < 2 * lag:
        raise ValueError("Not enough training lag windows.")
    center = sum(y) / len(y)
    scale = max(abs(value - center) for value in y) or D(1)
    return [(v - center) / scale for v in y], lag, center, scale


def _solve(matrix, target):
    """Small pivoted Decimal elimination; never depend on platform BLAS."""
    n = len(target)
    rows = [list(row) + [value] for row, value in zip(matrix, target, strict=True)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda j: abs(rows[j][i]))
        if not rows[pivot][i]:
            raise ValueError("Singular lag fit.")
        rows[i], rows[pivot] = rows[pivot], rows[i]
        scale = rows[i][i]
        rows[i] = [v / scale for v in rows[i]]
        for j in range(n):
            if j != i:
                factor = rows[j][i]
                rows[j] = [a - factor * b for a, b in zip(rows[j], rows[i], strict=True)]
    return [row[-1] for row in rows]


def ridge_lags(y, horizon, cfg):
    """Regularized multi-lag linear regression with a stable recursive map.

    Fit centered lag features and the target independently. Shrink the total
    absolute coefficient mass to at most 0.99 for bounded recursive forecasts.
    This is a regularized autoregression, not a full ARIMA implementation.
    """
    data, lag, center, scale = _window(y, cfg)
    x = [data[i-lag:i] for i in range(lag, len(data))]
    targets = data[lag:]
    count = len(x)
    means = [sum(row[j] for row in x) / count for j in range(lag)]
    mean_y = sum(targets) / count
    rows = [[v-m for v, m in zip(row, means, strict=True)] for row in x]
    penalty = D(cfg.get("forecast_ridge_pct", 5)) / 100
    if not D(".01") <= penalty <= D(1):
        raise ValueError("Invalid lag regularization.")
    gram = [[sum(r[i] * r[j] for r in rows) + (penalty * count if i == j else 0)
             for j in range(lag)] for i in range(lag)]
    cross = [sum(r[i] * (v-mean_y) for r, v in zip(rows, targets, strict=True)) for i in range(lag)]
    weights = _solve(gram, cross)
    mass = sum(map(abs, weights))
    if mass > D(".99"):
        weights = [w * D(".99") / mass for w in weights]
    intercept = mean_y - sum(w * m for w, m in zip(weights, means, strict=True))
    state, output = data[-lag:], []
    for _ in range(horizon):
        prediction = intercept + sum(w * v for w, v in zip(weights, state, strict=True))
        output.append(center + prediction * scale)
        state = state[1:] + [prediction]
    return output


def lag_knn(y, horizon, cfg):
    """Fit historical lag/next-value pairs; forecast by nearest analogs.

    Select neighbors only from observed prefix pairs. Do not feed forecasts
    back into the training set. Equal distances are resolved by source order.
    """
    data, lag, center, scale = _window(y, cfg)
    pairs = [(tuple(map(float, data[i-lag:i])), data[i]) for i in range(lag, len(data))]
    k = cfg.get("forecast_neighbors", 5)
    if type(k) is not int or not 1 <= k <= min(32, len(pairs)):
        raise ValueError("Insufficient historical analogs for the selected neighbors.")
    state, output = list(map(float, data[-lag:])), []
    for _ in range(horizon):
        nearest = nsmallest(k, range(len(pairs)), key=lambda i: (
            sum((a-b)**2 for a, b in zip(pairs[i][0], state, strict=True)), i))
        predicted = sum(pairs[i][1] for i in nearest) / k
        output.append(center + predicted * scale)
        state = state[1:] + [float(predicted)]
    return output


def lag_quantile(y, horizon, cfg):
    """Fit the real bundled AICL median regressor to normalized lag features."""
    from .intelligence.registry import AlgorithmRegistry
    data, lag, center, scale = _window(y, cfg)
    adapter = AlgorithmRegistry().get("quantile_regression")
    options = {"quantile": .5, "epochs": cfg["epochs"], "max_items": 1,
               "max_samples": cfg["ml_window"], "max_features": lag}

    def features(sequence):
        return {"lag_" + str(i): float(v) for i, v in enumerate(sequence)}
    samples = [{"features": features(data[i-lag:i]), "y": float(data[i])}
               for i in range(lag, len(data))]
    fitted = adapter.fit(samples, config=options)
    state, output = data[-lag:], []
    for _ in range(horizon):
        result = adapter.run({"items": [{"features": features(state)}]}, state=fitted, config=options)
        if result.get("status") != "ok" or len(result.get("scores", ())) != 1:
            raise ValueError("AICL lag regression abstained.")
        raw = result["scores"][0]
        if not math.isfinite(raw):
            raise ArithmeticError("Nonfinite lag regression estimate.")
        predicted = D(str(raw))
        output.append(center + predicted * scale)
        state = state[1:] + [predicted]
    return output
