"""Additional dependency-free, prefix-only forecasting candidates.

All methods work in every execution mode. Parameters are fixed transparent
model definitions, not optimized using holdout data. The UFE evaluator selects,
calibrates and measures each candidate using its existing chronological split.
"""
from decimal import Decimal as D


def ses(y, horizon, cfg):
    """Simple exponential smoothing (fixed alpha 0.3)."""
    if len(y) < 2:
        raise ValueError("SES needs two observations.")
    alpha = D("0.3")
    level = y[0]
    for value in y[1:]:
        level += alpha * (value - level)
    return [level] * horizon


def _positive_events(y):
    if any(value < 0 for value in y):
        raise ValueError("Intermittent demand requires nonnegative observations.")
    events = [(i, value) for i, value in enumerate(y) if value > 0]
    if len(events) < 2:
        raise ValueError("Intermittent demand needs two positive observations.")
    return events


def croston(y, horizon, cfg):
    """Classical Croston; separately smooth positive sizes and interarrival gaps."""
    events = _positive_events(y)
    alpha = D("0.15")
    last, size = events[0]
    interval = D(last + 1)
    for index, value in events[1:]:
        size += alpha * (value - size)
        interval += alpha * (D(index - last) - interval)
        last = index
    return [size / interval] * horizon


def tsb(y, horizon, cfg):
    """Teunter-Syntetos-Babai; update event probability during zero-demand periods."""
    events = _positive_events(y)
    first, size = events[0]
    alpha = beta = D("0.15")
    probability = D(1) / (first + 1)
    for value in y[first + 1:]:
        happened = value > 0
        probability += beta * (D(int(happened)) - probability)
        if happened:
            size += alpha * (value - size)
    return [size * probability] * horizon


def holt_winters_additive(y, horizon, cfg):
    """Additive level/trend/seasonal smoothing using two complete training seasons.

    Works on signed measures; positivity is not inferred from historical values.
    Initialization uses only the supplied training prefix. The existing UFE
    checks memory, rounding, finiteness, and the published prediction domain.
    """
    period = cfg["season_length"]
    if type(period) is not int or period < 2 or len(y) < 2 * period:
        raise ValueError("Additive Holt-Winters needs two complete training seasons.")
    alpha, beta, gamma = D("0.35"), D("0.15"), D("0.25")
    first = sum(y[:period]) / period
    second = sum(y[period:2 * period]) / period
    slope = (second - first) / period
    center = D(period - 1) / 2
    level = first + center * slope
    seasonal = [value - (first + (i - center) * slope) for i, value in enumerate(y[:period])]
    for i in range(period, len(y)):
        offset = i % period
        before = level
        level = alpha * (y[i] - seasonal[offset]) + (1 - alpha) * (level + slope)
        slope = beta * (level - before) + (1 - beta) * slope
        seasonal[offset] = gamma * (y[i] - level) + (1 - gamma) * seasonal[offset]
    return [level + (i + 1) * slope + seasonal[(len(y) + i) % period]
            for i in range(horizon)]
