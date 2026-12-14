"""Combine complete, non-overlapping finer forecasts on a common civil calendar."""
from __future__ import annotations

from bisect import bisect_left
from decimal import Decimal
from fractions import Fraction


def _cover(lo, hi, spans, available):
    """Find a contiguous path between two calendar edges, with no interpolation.

    A greedy choice can leave a gap even when a complete cover exists. Work
    backwards from the end, accepting an edge only if its end can reach the
    parent boundary. For ties retain the existing finer-first preference.
    """
    starts = {}
    for frequency in available:
        children = spans[frequency]
        i = bisect_left(children, lo, key=lambda span: span[0])
        while i < len(children):
            start, end, _ = children[i]
            if end > hi:
                break
            starts.setdefault(start, []).append((end, frequency, i))
            i += 1
    route = {hi: None}
    for start in sorted(starts, reverse=True):
        for edge in starts[start]:
            if edge[0] in route:
                route[start] = edge
                break
    if lo not in route:
        return []
    cursor, segments = lo, []
    while cursor < hi:
        cursor, frequency, i = route[cursor]
        if segments and segments[-1][0] == frequency and segments[-1][2] == i:
            segments[-1] = (frequency, segments[-1][1], i + 1)
        else:
            segments.append((frequency, i, i + 1))
    return segments


def mixed_totals(key, selected, available, spans):
    """Fill uncovered parents only. Intervals and backtests remain with the direct fit."""
    if len(available) < 2:
        return
    for lo, hi, parent in spans[key]:
        if parent["date"] in selected:
            continue
        segments = _cover(lo, hi, spans, available)
        if len(segments) < 2:
            continue
        details, total, exact, count = [], Decimal(0), Fraction(), 0
        cursor = lo
        for frequency, first, stop in segments:
            points = available[frequency][1]
            amount = Decimal(0)
            for i in range(first, stop):
                start, end, direct = spans[frequency][i]
                point = points[i]
                if (start != cursor or end <= start or end > hi
                        or point["date"] != direct["date"] or point["direct"] != direct["value"]):
                    raise ArithmeticError("Mixed calendar reconciliation lost a date or split a child.")
                cursor = end
                count += 1
                amount += Decimal(point["value"])
                exact += Fraction(point["value"])
            total += amount
            details.append({"frequency": frequency, "first": points[first]["date"],
                            "last": points[stop - 1]["date"], "parts": stop - first,
                            "value": format(amount, "f")})
        if cursor != hi or Fraction(total) != exact or exact != sum(Fraction(s["value"]) for s in details):
            raise ArithmeticError("Mixed child amounts disagree with complete parent coverage.")
        selected[parent["date"]] = {
            "date": parent["date"], "value": format(total, "f"), "direct": parent["value"],
            "from_frequency": "mixed", "parts": count, "segments": details,
            "first": details[0]["first"], "last": details[-1]["last"],
        }


def segment_rows(report):
    for series in report["nested"]:
        for row in series["predictions"]:
            for index, interval in enumerate(row.get("segments", []), 1):
                yield (series["frequency"], row["date"], str(index), interval["frequency"],
                       interval["first"], interval["last"], str(interval["parts"]), interval["value"])
