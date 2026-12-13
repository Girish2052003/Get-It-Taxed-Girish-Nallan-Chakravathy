"""Calendar windows and two-path arithmetic for the template-free workspace."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction

from .calendar_math import add_months

_FREQUENCIES = {"day": "daily", "week": "weekly", "month": "monthly", "quarter": "quarterly", "year": "yearly"}


def frequency(value):
    resolved = _FREQUENCIES.get(value, value)
    if resolved not in _FREQUENCIES.values():
        raise ValueError(f"Unknown frequency {value}")
    return resolved


def text(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def checked(value, exact):
    if Fraction(value) != exact:
        raise ArithmeticError("Independent rational reconciliation failed")
    return value


def total(records):
    if not records:
        return None
    # Forward decimal reduction and reverse addition of exact integer ratios.
    return checked(sum((r.amount for r in records), Decimal(0)),
                   sum((Fraction(r.amount) for r in reversed(records)), Fraction(0)))


def ratio(value, denominator, places, scale=100):
    if value is None or denominator is None or denominator == 0:
        return None
    rounded = (Decimal(value) * scale / denominator).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)
    independent = Fraction(value) * scale / Fraction(denominator)
    expected = Fraction(round(independent * 10**places), 10**places)
    return text(checked(rounded, expected))


def bucket(d, freq):
    if freq == "daily":
        return d
    if freq == "weekly":
        return d - timedelta(days=d.weekday())
    if freq == "monthly":
        return d.replace(day=1)
    if freq == "quarterly":
        return d.replace(month=(d.month-1)//3*3+1, day=1)
    return d.replace(month=1, day=1)


def _shift(d, months):
    return date.fromisoformat(add_months(d.isoformat(), months))


def _periods(anchor, params):
    fiscal = params.get("fiscal_month", 1)
    if type(fiscal) is not int or not 1 <= fiscal <= 12:
        raise ValueError("fiscal_month must be an integer from 1 to 12")
    for name, days, freq in (("DoD", 1, "daily"), ("WoW", 7, "weekly")):
        start = bucket(anchor, freq)
        yield name, start, anchor, start - timedelta(days=days), start - timedelta(days=1)
    for name, amount, unit in (("MoM", 1, "monthly"), ("QoQ", 3, "quarterly"), ("YoY", 12, "yearly")):
        start = bucket(anchor, unit)
        previous = _shift(start, -amount)
        yield name, start, anchor, previous, start - timedelta(days=1)
        yield name[0]+"TD", start, anchor, previous, _shift(anchor, -amount)
    start = date(anchor.year - (anchor.month < fiscal), fiscal, 1)
    yield "FYTD", start, anchor, _shift(start, -12), _shift(anchor, -12)
    lengths = [7, 30, 90]
    if "rolling_days" in params:
        length = params["rolling_days"]
        if type(length) is not int or length < 1:
            raise ValueError("rolling_days must be a positive whole number")
        if length not in lengths:
            lengths.append(length)
    for length in lengths:
        start = anchor - timedelta(days=length-1)
        yield f"Rolling {length}d", start, anchor, start - timedelta(days=length), start - timedelta(days=1)
    if "current" in params or "previous" in params:
        pairs = (params.get("current"), params.get("previous"))
        if any(not isinstance(p, (tuple, list)) or len(p) != 2 for p in pairs):
            raise ValueError("Both current and previous require two inclusive ISO dates")
        a, b, c, d = (date.fromisoformat(x) for pair in pairs for x in pair)
        if b < a or d < c:
            raise ValueError("Comparison period ends before its start")
        yield "Custom", a, b, c, d


def periods(records, params):
    if not records[0].when:
        return []
    anchor = max(r.when for r in records)
    try:
        return list(_periods(anchor, params))
    except OverflowError as exc:
        raise ValueError("Comparison exceeds the calendar range") from exc


def comparison(records, window, places, evidence=True):
    name, a, b, c, d = window
    left = [r for r in records if a <= r.when <= b]
    right = [r for r in records if c <= r.when <= d]
    current, previous = total(left), total(right)
    delta = None if current is None or previous is None else checked(
        current-previous, Fraction(current)-Fraction(previous))
    data = {"period": name, "current": text(current), "previous": text(previous),
            "difference": text(delta), "change_pct": ratio(delta, previous, places),
            "current_start": a.isoformat(), "current_end": b.isoformat(),
            "previous_start": c.isoformat(), "previous_end": d.isoformat(),
            "current_lines": len(left), "previous_lines": len(right)}
    if evidence:
        data.update(current_evidence=[r.ref for r in left], previous_evidence=[r.ref for r in right])
    if not left or not right:
        data["reason"] = "At least one window has no observed rows."
    elif not previous:
        data["reason"] = "The previous amount is zero. Change percentage is undefined."
    return data


def time_series(records, freq):
    if not records[0].when:
        return [], []
    bins = defaultdict(list)
    for r in records:
        bins[bucket(r.when, freq)].append(r)
    result, lineage = [], []
    running = Decimal(0)
    for start, rows in sorted(bins.items()):
        value = total(rows)
        running += value
        result.append({"date": start.isoformat(), "value": text(value)})
        lineage.append({"date": start.isoformat(), "lines": len(rows),
                        "evidence": [r.ref for r in rows], "cumulative": text(running)})
    if running != total(records) or sum(row["lines"] for row in lineage) != len(records):
        raise ArithmeticError("Time series does not reconcile to the selected rows")
    return result, lineage
