"""Calendar windows and two-path arithmetic for the template-free workspace."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction

from .analytics_clock import ending_day
from .calendar_math import add_months
from .forecast_calendar import calendar_for, frequency as frequency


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


def _periods(anchor, params, calendar):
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
        if calendar and calendar.rolling_days:
            start = calendar.shift(anchor, 1 - length)
            prior = calendar.shift(anchor, 1 - 2*length)
            yield f"Rolling {length}d", start, anchor, prior, calendar.shift(anchor, -length)
        else:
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


def periods(records, params, calendar=None):
    if not records[0].when:
        return []
    anchor = max(ending_day(r) for r in records)
    spans = {(r.when, ending_day(r)) for r in records if r.precision in ("month", "year")}
    try:
        windows = list(_periods(anchor, params, calendar))
        if not spans:
            return windows
        usable = []
        for window in windows:
            name, a, b, c, d = window
            if any(first < x <= last or first <= y < last
                   for first, last in spans for x, y in ((a, b), (c, d))):
                if name == "Custom":
                    raise ValueError("Custom comparisons cannot split an observed month or year.")
                continue
            usable.append(window)
        return usable
    except OverflowError as exc:
        raise ValueError("Comparison exceeds the calendar range") from exc


def comparison(records, window, places, evidence=True, calendar=None):
    name, a, b, c, d = window
    left = [r for r in records if a <= r.when <= b]
    right = [r for r in records if c <= r.when <= d]
    current, previous = total(left), total(right)
    coverage = {}
    if calendar and calendar.rolling_days and name.startswith("Rolling "):
        # Apply the same complete open-day contract as the overlapping series.
        length = calendar.distance(a, b) + 1
        if length != calendar.distance(c, d) + 1 or calendar.shift(d, 1) != a:
            raise ArithmeticError("Trailing comparison windows do not have equal adjacent open-day spans")
        present, prior = len({r.when for r in left}), len({r.when for r in right})
        coverage = {"window_basis": "open_days", "required_days": length,
                    "current_days": present, "previous_days": prior,
                    "current_observed_sum": text(current), "previous_observed_sum": text(previous)}
        if present != length:
            current = None
        if prior != length:
            previous = None
    delta = None if current is None or previous is None else checked(
        current-previous, Fraction(current)-Fraction(previous))
    data = {"period": name, "current": text(current), "previous": text(previous),
            "difference": text(delta), "absolute_difference": text(abs(delta)) if delta is not None else None,
            "change_pct": ratio(delta, previous, places), **coverage,
            "current_start": a.isoformat(), "current_end": b.isoformat(),
            "previous_start": c.isoformat(), "previous_end": d.isoformat(),
            "current_lines": len(left), "previous_lines": len(right)}
    if evidence:
        data.update(current_evidence=[r.ref for r in left], previous_evidence=[r.ref for r in right])
    if coverage and (current is None or previous is None):
        data["reason"] = "At least one trailing window lacks complete open-day observations."
    elif not left or not right:
        data["reason"] = "At least one window has no observed rows."
    elif not previous:
        data["reason"] = "The previous amount is zero. Change percentage is undefined."
    return data


def verify_latest_window(series, lineage, comparisons, calendar):
    """Match the independently filtered interval against the trailing deque."""
    if not calendar or not calendar.rolling_days:
        return
    selected = [w for w in comparisons if w["period"] == f"Rolling {calendar.rolling_days}d"]
    if len(selected) != 1:
        raise ArithmeticError("The selected trailing interval has no unique comparison")
    observed = selected[0]
    latest = bool(series and series[-1]["date"] == observed["current_end"])
    if latest != (observed["current"] is not None):
        raise ArithmeticError("Trailing comparison coverage differs from the time series")
    if latest and (not lineage or lineage[-1]["window_start"] != observed["current_start"]
                   or lineage[-1]["window_end"] != observed["current_end"]
                   or Fraction(series[-1]["value"]) != Fraction(observed["current"])
                   or Counter(lineage[-1]["evidence"]) != Counter(observed["current_evidence"])):
        raise ArithmeticError("Trailing comparison value or source rows differ from the time series")


def check_rolling_budget(records, cal, dimensions, memory_mb):
    """Count complete-window memberships before expanding any repeated lineage.

    Distinct-day counts suffice. An absent open date resets the window. The
    estimate includes list slots, JSON output, separate group metadata and
    per-window objects. It never multiplies an unobserved, user-supplied span.
    """
    if not cal or not cal.rolling_days:
        return
    if type(memory_mb) is not int or memory_mb < 1:
        raise ValueError("max_memory_mb must be a positive whole number")
    width = cal.rolling_days
    if width > len(records):
        return
    limit = memory_mb * 1024**2
    member_bytes = 64 + max(len(r.ref) for r in records)
    estimate = 0
    for dimension in (None, *dimensions):
        by_group = defaultdict(Counter)
        for record in records:
            key = record.fields[dimension] if dimension is not None else None
            by_group[key][record.when] += 1
        for counts in by_group.values():
            if len(counts) < width:
                continue
            window, refs, previous = deque(), 0, None
            for day, count in sorted(counts.items()):
                if previous and cal.distance(previous, day) != 1:
                    window.clear()
                    refs = 0
                previous = day
                window.append(count)
                refs += count
                if len(window) > width:
                    refs -= window.popleft()
                if len(window) == width:
                    estimate += refs * member_bytes + 2048
                    if estimate > limit:
                        raise ValueError("Rolling window evidence exceeds the estimated memory budget. "
                                         "Reduce the selected history or increase max_memory_mb.")


def time_series(records, cal):
    """Build a partition, or a sequence of fully observed trailing windows."""
    if not records[0].when:
        return [], []
    if isinstance(cal, str):
        cal = calendar_for({"frequency": cal}, [r.instant or r.when for r in records])
    if cal.rolling_days > len(records):
        return [], []
    bins = defaultdict(list)
    for r in records:
        bins[cal.bucket(r.instant or r.when)].append(r)
    result, lineage = [], []
    running = Decimal(0)
    window = deque()
    for start, rows in sorted(bins.items()):
        if cal.rolling_days:
            if window and cal.distance(window[-1][0], start) != 1:
                window.clear()
            window.append((start, rows))
            if len(window) > cal.rolling_days:
                window.popleft()
            if len(window) < cal.rolling_days:
                continue
            rows = [r for _, block in window for r in block]
            if (cal.shift(start, 1 - cal.rolling_days) != window[0][0]
                    or len({r.when for r in rows}) != cal.rolling_days
                    or any(not window[0][0] <= r.when <= start for r in rows)):
                raise ArithmeticError("Rolling window has missing or out-of-range observations")
        value = total(rows)
        running += value
        result.append({"date": start.isoformat(), "value": text(value)})
        item = {"date": start.isoformat(), "lines": len(rows),
                "evidence": [r.ref for r in rows], "cumulative": None if cal.rolling_days else text(running)}
        if cal.rolling_days:
            item["window_start"] = window[0][0].isoformat()
            item["window_end"] = start.isoformat()
        lineage.append(item)
    if not cal.rolling_days and (running != total(records) or
            Counter(ref for row in lineage for ref in row["evidence"]) != Counter(r.ref for r in records)):
        raise ArithmeticError("Time series does not reconcile to the selected rows")
    return result, lineage
