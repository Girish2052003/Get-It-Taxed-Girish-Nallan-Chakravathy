"""Measure previously committed point and interval forecasts against later observations."""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
import re

from .forecast_calendar import calendar_for, stamp
from .forecast_evidence import display, score, verify_errors


def _published(value):
    # A displayed forecast interval can extend past the largest permitted
    # input amount. Accept only the fixed-point output format, with the
    # engine's precision limit and no unbounded exponents.
    if (not isinstance(value, str) or len(value) > 258
            or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]{1,24})?", value)):
        raise ValueError("Invalid previous prediction or interval bound.")
    return Decimal(value)


def evaluate(previous, observed):
    """The previous issue date stays fixed, even after the current fit has seen more rows."""
    n = len(previous["observed"])
    first = previous["backtest"]["lead"]
    points = previous["predictions"]
    if (not n or type(first) is not int or first not in (1, 2) or not isinstance(previous["settings"], dict)
            or not isinstance(points, list) or not points
            or first != 1 + previous["settings"].get("lead_offset", 0)
            or len(points) != previous["settings"]["horizon"]):
        raise ValueError("Invalid previous prediction horizon or start.")
    origin = observed[n - 1]
    dates = [stamp(r["date"]) for r in previous["observed"]]
    clock = calendar_for(previous["calendar"], dates)
    rows = []
    for lead, point in enumerate(points, first):
        index = n + lead - 1
        if point["date"] != clock.shift(dates[0], index).isoformat():
            raise ValueError("A previous prediction is off its declared calendar.")
        low, estimate, high = (_published(point[key]) for key in ("lower", "value", "upper"))
        if not low <= estimate <= high:
            raise ValueError("A previous prediction lies outside its published interval.")
        if index >= len(observed):
            continue
        actual = observed[index]
        if point["date"] != actual["date"] or actual["date"] <= origin["date"]:
            raise ValueError("A previous forecast date does not match the observed calendar.")
        value = Decimal(actual["value"])
        rows.append({"lead": lead, "date": point["date"], "actual": actual["value"],
                     "estimate": point["value"], "lower": point["lower"], "upper": point["upper"],
                     "covered": low <= value <= high, "error": format(value - estimate, "f"),
                     "baseline": origin["value"], "baseline_error": format(value - Decimal(origin["value"]), "f"),
                     "empirical_radius": lead <= previous["interval"]["empirical_through"]})
    outcome = {"previous_sha256": previous["receipt_sha256"], "model": previous["model"],
               "trained_through": origin["date"], "confidence_requested": previous["interval"]["confidence_requested"],
               "windows": len(rows), "pending": len(points) - len(rows), "by_lead": rows,
               "basis": "One earlier forecast origin. Later observations compared with the original displayed bounds."}
    if not rows:
        return outcome
    outcome.update(score([Decimal(row["error"]) for row in rows]))
    outcome["baseline"] = score([Decimal(row["baseline_error"]) for row in rows])
    hits = sum(row["covered"] for row in rows)
    outcome["covered"] = hits
    outcome["coverage"] = display(Decimal(hits) / len(rows))
    outcome["mean_width"] = display(sum(Decimal(r["upper"]) - Decimal(r["lower"]) for r in rows) / len(rows))
    _verify(previous, observed, outcome)
    return outcome


def _verify(previous, observed, outcome):
    """Independently join the original forecasts to new observations by date."""
    history = previous["observed"]
    unseen = {r["date"]: Fraction(r["value"]) for r in observed[len(history):]}
    errors, baseline_errors = [], []
    covered, widths = 0, Fraction()
    baseline = Fraction(history[-1]["value"])
    start = previous["backtest"]["lead"]
    for i, point in enumerate(previous["predictions"]):
        if point["date"] not in unseen:
            continue
        if len(errors) >= len(outcome["by_lead"]):
            raise ArithmeticError("Unexpected additional forecast date.")
        row = outcome["by_lead"][len(errors)]
        value = unseen[point["date"]]
        errors.append(value - Fraction(point["value"]))
        baseline_errors.append(value - baseline)
        lo, hi = Fraction(point["lower"]), Fraction(point["upper"])
        inside = lo <= value <= hi
        covered += inside
        widths += hi - lo
        if (row["date"] != point["date"] or row["lead"] != start + i or row["covered"] != inside
                or Fraction(row["error"]) != errors[-1] or Fraction(row["baseline_error"]) != baseline_errors[-1]):
            raise ArithmeticError("Independent later observation check failed.")
    count = len(errors)
    verify_errors(errors, outcome)
    verify_errors(baseline_errors, outcome["baseline"])
    if (covered != outcome["covered"] or len(outcome["by_lead"]) != count
            or Fraction(outcome["coverage"]) != round(Fraction(covered, count), 8)
            or Fraction(outcome["mean_width"]) != round(widths / count, 8)):
        raise ArithmeticError("Independent interval outcome check failed.")


def tables(result):
    evaluated = [(item["frequency"], item["outcome"])
                 for item in result.get("multiresolution", {}).get("results", [result]) if "outcome" in item]
    if not evaluated:
        return
    def summary():
        for frequency, outcome in evaluated:
            for key, value in outcome.items():
                if key == "baseline":
                    for field, score in value.items():
                        yield frequency, "baseline_" + field, str(score)
                elif key != "by_lead":
                    yield frequency, key, str(value)
    yield "Prior forecast evaluation", ("Frequency", "Field", "Value"), summary()
    columns = ("lead", "date", "actual", "estimate", "lower", "upper", "covered", "error",
               "baseline", "baseline_error", "empirical_radius")
    if any(entry["by_lead"] for _, entry in evaluated):
        yield "Later observations", ("Frequency", *columns), (
            (frequency, *(str(row[key]) for key in columns))
            for frequency, outcome in evaluated for row in outcome["by_lead"])
