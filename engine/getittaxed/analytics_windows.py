"""Per-dimension evidence for every supported business comparison."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from fractions import Fraction

from .analytics_periods import comparison, ratio


def _fraction(value):
    return None if value is None else Fraction(Decimal(value))


def _percentage(numerator, denominator, places):
    if numerator is None or not denominator:
        return None
    scale = 10 ** places
    return Fraction(round(numerator * 100 * scale / denominator), scale)


def _verify(records, window, result, calendar, places):
    """Check period membership, source amounts and rounded changes independently."""
    name, a, b, c, d = window
    if result["period"] != name:
        raise ArithmeticError("Unexpected comparison period")
    full_days = int(name.split()[1][:-1]) if calendar.rolling_days and name.startswith("Rolling ") else None
    values = []
    for side, start, end in (("current", a, b), ("previous", c, d)):
        refs = {}
        days = set()
        for row in reversed(records):
            if start <= row.when <= end:
                refs[row.ref] = Fraction(row.amount)
                days.add(row.when)
        observed = sum(refs.values(), Fraction()) if refs else None
        value = observed
        if full_days is not None:
            if (len(days) != result[side+"_days"] or full_days != result["required_days"] or
                    observed != _fraction(result[side+"_observed_sum"])):
                raise ArithmeticError("Group rolling coverage disagrees")
            if len(days) != full_days:
                value = None
        if (result[side+"_start"] != start.isoformat() or result[side+"_end"] != end.isoformat()
                or len(refs) != result[side+"_lines"] or Counter(result[side+"_evidence"]) != Counter(refs.keys())
                or _fraction(result[side]) != value):
            raise ArithmeticError("Comparison amount, dates or row membership disagree")
        values.append(value)
    current, previous = values
    delta = current - previous if None not in values else None
    if (_fraction(result["difference"]) != delta
            or _fraction(result["absolute_difference"]) != (abs(delta) if delta is not None else None)
            or _fraction(result["change_pct"]) != _percentage(delta, previous, places)):
        raise ArithmeticError("Comparison changes disagree")
    return values


def group_comparisons(records, groups, windows, overall, calendar, params, warnings):
    """Only materialize observed pairs. Each share uses its own full period.

    Ranked displays can omit groups. Denominators always come from the complete
    selected population, never from a ranked subtotal or from the other period.
    """
    if not windows:
        return []
    places = params.get("places", 2)
    totals = [_verify(records, window, result, calendar, places)
              for window, result in zip(windows, overall, strict=True)]
    if not groups:
        return []
    output = []
    by_ref = {r.ref: r for r in records}
    memory_mb = params.get("max_memory_mb", 256)
    if type(memory_mb) is not int or memory_mb < 1:
        raise ValueError("max_memory_mb must be a positive whole number")
    budget = memory_mb * 1024 * 1024
    for group in groups:
        members = [by_ref[ref] for ref in group["evidence"]]
        for window, denominators, whole in zip(windows, totals, overall, strict=True):
            result = comparison(members, window, places, calendar=calendar)
            values = _verify(members, window, result, calendar, places)
            for i, side in enumerate(("current", "previous")):
                total = denominators[i]
                # Decimal division of the underlying observed total, checked
                # against the independent rational reconstruction above.
                amount = result[side]
                denominator = whole[side]
                share = ratio(None if amount is None else Decimal(amount),
                              None if denominator is None else Decimal(denominator), places)
                if _fraction(share) != _percentage(values[i], total, places):
                    raise ArithmeticError("Window contribution does not reconcile")
                result[side+"_contribution_pct"] = share
            prefix = window[0].lower()
            if prefix in ("mom", "yoy", "custom"):
                for field in ("current", "previous", "difference", "absolute_difference", "change_pct"):
                    if group[prefix + "_" + field] != result[field]:
                        raise ArithmeticError("Breakdown and period evidence disagree")
            if not (result["current_lines"] or result["previous_lines"]):
                continue
            # Estimate the extra in-memory report and its serialized copy
            # before retaining each row. Never present a truncated matrix.
            budget -= (3072 + 96 * (result["current_lines"] + result["previous_lines"])
                       + 4 * (len(group["group"]) + len(group["dimension"])))
            if budget < 0:
                if params.get("dimension"):
                    raise ValueError("Group comparisons exceed the memory budget. Narrow the scope or increase max_memory_mb.")
                warnings.append("Additional group period detail exceeds the memory budget. Select a dimension or increase "
                                "max_memory_mb. The overall comparisons and regular breakdowns remain available.")
                return None
            output.append({k: group[k] for k in ("dimension", "group", "missing_group")} | result)
    return output


def verify_running(records, calendar, points, lineage, places):
    """Prove every forward prefix by removing whole periods from the end.

    The same timestamp can have several distinct sales. Evidence belongs to
    exactly one disjoint period. There is no prefix sum for overlapping windows.
    """
    if not calendar:
        return
    if calendar.rolling_days:
        if any(row["cumulative"] is not None for row in lineage):
            raise ArithmeticError("Overlapping periods cannot form a running total")
        return
    by_period = {}
    remaining = Fraction()
    count = len(records)
    for row in reversed(records):
        stamp = calendar.bucket(row.instant or row.when)
        group = by_period.setdefault(stamp, {})
        if row.ref in group:
            raise ArithmeticError("Repeated source reference in the running population")
        group[row.ref] = Fraction(row.amount)
        remaining += group[row.ref]
    periods = sorted(by_period)
    if len(periods) != len(points) or len(points) != len(lineage):
        raise ArithmeticError("Unexpected running period count")
    for pos in reversed(range(len(periods))):
        stamp = periods[pos]
        point, detail = points[pos], lineage[pos]
        sources = by_period[stamp]
        amount = sum(sources.values(), Fraction())
        if (point["date"] != stamp.isoformat() or detail["date"] != point["date"]
                or detail["lines"] != len(sources) or Counter(detail["evidence"]) != Counter(sources.keys())
                or _fraction(point["value"]) != amount or _fraction(detail["cumulative"]) != remaining):
            raise ArithmeticError("Running total, period or evidence does not reconcile")
        prior = periods[pos-1] if pos else None
        gap = calendar.distance(prior, stamp) - 1 if prior is not None else None
        if gap is not None and gap < 0:
            raise ArithmeticError("Running periods are out of calendar order")
        previous = delta = None
        if gap == 0:
            previous = Decimal(points[pos-1]["value"])
            delta = Decimal(point["value"]) - previous
            if _fraction(delta) != amount - sum(by_period[prior].values(), Fraction()):
                raise ArithmeticError("Consecutive period changes disagree")
        detail.update(cumulative_lines=count, previous_observed_period=prior.isoformat() if prior else None,
                      missing_periods_since_previous=gap,
                      previous=format(previous, "f") if previous is not None else None,
                      difference=format(delta, "f") if delta is not None else None,
                      change_pct=ratio(delta, previous, places))
        remaining -= amount
        count -= len(sources)
    if remaining or count:
        raise ArithmeticError("Running totals left unassigned records")
