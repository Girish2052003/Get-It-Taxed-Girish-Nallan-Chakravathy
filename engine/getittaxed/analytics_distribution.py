"""Exact descriptive distribution summaries for the selected observation population."""
from decimal import Decimal as D
from fractions import Fraction
from statistics import median

from .analytics_periods import checked, ratio, text


def _quantile(values, numerator, denominator):
    """Inclusive linear interpolation (the endpoints are observed minima/maxima)."""
    ordered = sorted(values)
    index, rest = divmod((len(ordered) - 1) * numerator, denominator)
    left = ordered[index]
    right = ordered[min(index + 1, len(ordered) - 1)]
    answer = left + (right - left) * D(rest) / denominator
    # Independent order-statistic arithmetic, with no floating point conversion.
    exact = sorted(map(Fraction, reversed(values)))
    expected = (exact[index] * (denominator - rest)
                + exact[min(index + 1, len(exact) - 1)] * rest) / denominator
    return checked(answer, expected)


def describe(values, places):
    if not values:
        raise ValueError("A distribution needs observations.")
    q1, q3 = _quantile(values, 1, 4), _quantile(values, 3, 4)
    p10, p90 = _quantile(values, 1, 10), _quantile(values, 9, 10)
    middle = median(values)
    exact_middle = median(list(map(Fraction, values)))
    deviation = median([abs(v - middle) for v in values])
    checked(deviation, median([abs(Fraction(v) - exact_middle) for v in reversed(values)]))
    iqr = checked(q3 - q1, Fraction(q3) - Fraction(q1))
    low, high = q1 - D("1.5") * iqr, q3 + D("1.5") * iqr
    below, above = sum(v < low for v in values), sum(v > high for v in values)
    if (below != sum(Fraction(v) < Fraction(q1) - Fraction(3, 2) * Fraction(iqr) for v in values)
            or above != sum(Fraction(v) > Fraction(q3) + Fraction(3, 2) * Fraction(iqr) for v in values)):
        raise ArithmeticError("Independent distribution fences disagree.")
    return {"count": len(values), "p10": text(p10), "q1": text(q1), "q3": text(q3),
            "p90": text(p90), "interquartile_range": text(iqr),
            "median_absolute_deviation": text(deviation),
            "lower_fence": text(low), "upper_fence": text(high),
            "below_fence": below, "above_fence": above,
            "outside_fence_pct": ratio(below + above, len(values), places),
            "method": "Inclusive linear quantiles and 1.5 IQR fences; unusual observations are review leads, not errors."}
