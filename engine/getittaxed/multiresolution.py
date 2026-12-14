"""Simultaneous forecasts over a single population of additive observations.

A source period is indivisible. Independent fits retain their own holdouts and
intervals. A temporal reconciliation is a second, explicitly labelled point
estimate, formed only over complete adjacent child intervals.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, time as midnight, timedelta
from decimal import Decimal
from fractions import Fraction
from itertools import combinations
import time

from .analytics_clock import observation
from .forecast_calendar import MAX_PERIODS, automatic_horizon, calendar_for, frequency
from .forecast_evidence import available_forecast_bytes, export_workbook, number, receipt
from .forecast_reconciliation import mixed_totals, segment_rows


def requested(params):
    if type(params.get("multiresolution", False)) is not bool:
        raise ValueError("multiresolution must be a boolean.")
    return params.get("multiresolution", False) or "frequencies" in params


def _clock(stamp):
    # The calendar admits only a common UTC offset. Compare civil boundaries
    # with civil midnight, even for an hourly-to-daily roll-up.
    return stamp.replace(tzinfo=None) if isinstance(stamp, datetime) else datetime.combine(stamp, midnight.min)


def _stamp(value):
    stamp, _ = observation(value, allow_year=True)
    return stamp


def _sum(values):
    parts = list(values)
    decimal = sum(parts, Decimal(0))
    if Fraction(decimal) != sum((Fraction(v) for v in reversed(parts)), Fraction()):
        raise ArithmeticError("Exact resolution total disagrees with decimal arithmetic.")
    return decimal


def _edge(calendar, stamp):
    edge = _clock(stamp)
    while calendar.restricted and not calendar.is_open(edge):
        edge = datetime.combine(edge.date() + timedelta(days=1), midnight.min)
    return edge


def _choose(params, native):
    raw = params.get("frequencies", [native, "daily", "weekly", "monthly", "quarterly", "yearly"])
    if not isinstance(raw, list) or not raw or any(not isinstance(f, str) or not f for f in raw):
        raise ValueError("Choose a nonempty list of forecast frequencies.")

    def canonical(name):
        key = frequency(name)
        return native if key == "auto" else key

    names = list(dict.fromkeys(canonical(f) for f in raw))
    overrides = params.get("resolution_horizons", {})
    if not isinstance(overrides, dict) or not all(isinstance(s, str) for s in overrides):
        raise ValueError("resolution_horizons must map frequency names to period counts.")
    horizons = {key: params.get("horizon", 0) for key in names}
    seen = set()
    for raw_key, value in overrides.items():
        key = canonical(raw_key)
        if key in seen or key not in horizons:
            raise ValueError("Each horizon must name one distinct requested resolution.")
        seen.add(key)
        horizons[key] = value
    if any(type(n) is not int or not 0 <= n <= MAX_PERIODS for n in horizons.values()):
        raise ValueError("Every resolution horizon must be zero for automatic choice or a positive period count in calendar range.")
    return horizons


def _validate_source(analysis, calendar):
    """Rebuild the value and membership of every native period from the admitted events."""
    refs, totals, indexed = defaultdict(set), defaultdict(Fraction), {}
    evidence = analysis["time_evidence"]
    for row in evidence:
        day = calendar.bucket(_stamp(row["instant"])).isoformat()
        refs[day].add(row["ref"])
        amount = Fraction(number(row["value"]))
        indexed[row["ref"]] = day, row["groups"], amount
        totals[day] += amount
    population = indexed.keys()
    if (len(population) != len(evidence) or len(population) != analysis["lines"]
            or population != set(analysis["overview"]["evidence"])
            or sum(totals.values()) != Fraction(analysis["total"])
            or totals != {r["date"]: Fraction(r["value"]) for r in analysis["series"]}
            or len(refs) != len(analysis["series_lineage"])):
        raise ArithmeticError("Source time evidence disagrees with verified analytics.")
    for row in analysis["series_lineage"]:
        if (row["lines"] != len(row["evidence"]) or row["lines"] != len(refs[row["date"]])
                or set(row["evidence"]) != refs[row["date"]]):
            raise ArithmeticError("Selected period and physical source references disagree.")
    for group in analysis["group_series"]:
        key = None if group["missing_group"] else group["group"]
        amounts = {p["date"]: Fraction(p["value"]) for p in group["series"]}
        for row in group["series_lineage"]:
            amount = Fraction()
            for ref in row["evidence"]:
                day, fields, value = indexed[ref]
                if day != row["date"] or fields[group["dimension"]] != key:
                    raise ArithmeticError("Group membership disagrees with dated source observations.")
                amount += value
            if amount != amounts[row["date"]] or row["lines"] != len(row["evidence"]):
                raise ArithmeticError("Grouped amount disagrees with the verified source observations.")


def _input(params, analysis, memory):
    """Use only the admitted population. A bare series declares its own native grain."""
    from .forecast import Insufficient, Rejected

    rows = params.get("series")
    if isinstance(rows, dict):
        key = params.get("metric") or (next(iter(rows)) if len(rows) == 1 else None)
        if key not in rows:
            raise ValueError("Choose a metric present in the time series.")
        params["metric"] = key
        rows = rows[key]
    if not isinstance(rows, list) or not rows:
        raise Insufficient("No dated observations to compare across time resolutions.")
    if len(rows) * 768 + len((analysis or {}).get("time_evidence", [])) * 144 > memory:
        raise Rejected("The input time grid exceeds available memory.")
    if not all(isinstance(r, dict) and r.get("date") and r.get("value") not in (None, "") for r in rows):
        raise Insufficient("Every input period needs a date and a known amount.")
    ordered = sorted(((_stamp(r["date"]), r) for r in rows), key=lambda pair: _clock(pair[0]))
    stamps = [s for s, _ in ordered]
    if len(set(map(_clock, stamps))) != len(stamps):
        raise Insufficient("Duplicate input period. Confirm its aggregation before forecasting.")
    config = params.get("calendar") or dict(params, frequency=params.get("frequency", "auto"))
    if analysis is None and frequency(config["frequency"]) == "rolling":
        # Match the single-resolution contract for direct trailing totals.
        config = dict(config, frequency="daily")
    origin = calendar_for(config, stamps)
    if analysis is not None:
        _validate_source(analysis, origin)
    else:
        from .forecast_history import validate_native_label
        for stamp, row in ordered:
            validate_native_label(stamp, observation(row["date"], allow_year=True)[1], origin)
            if (origin.minutes or origin.days == 1) and not origin.is_open(stamp):
                raise Insufficient("The supplied series includes observations on closed dates.")
    return origin, ordered


def _windows(origin, target, stamps, sparse):
    """Return ordered target periods and the half-open native row slices that form them."""
    from .forecast import Insufficient

    if origin.frequency == target.frequency and origin.settings == target.settings:
        return [(s, i, i + 1) for i, s in enumerate(stamps)], []
    if origin.frequency == "rolling":
        raise Insufficient("Overlapping historical windows cannot be summed into another interval.")
    if target.frequency == "rolling":
        daily = calendar_for(dict(target.settings, frequency="daily"), stamps)
        days, warnings = _windows(origin, daily, stamps, False)
        if any(daily.distance(a[0], b[0]) != 1 for a, b in zip(days, days[1:])):
            raise Insufficient("A rolling forecast needs a complete sequence of daily totals.")
        width = target.rolling_days
        if width > len(days):
            raise Insufficient("No complete trailing window is observed.")
        return [(days[i][0], days[i + 1 - width][1], days[i][2]) for i in range(width - 1, len(days))], warnings
    # A directly supplied hourly interval can start at 00:30. Replacing
    # that label by 00:00 invents coverage across the midnight boundary.
    # The analytics path has already assigned its events to real buckets.
    starts = stamps if origin.timed else [origin.bucket(s) for s in stamps]
    if origin.frequency == "custom" and origin.timed and any(origin.bucket(s) != s for s in stamps):
        raise Insufficient("Use declared custom interval starts before combining timestamped amounts.")
    if origin.frequency in ("weekly", "fortnightly") and any(_clock(s) != _clock(b) for s, b in zip(stamps, starts)):
        raise Insufficient("Use declared week starts as labels before combining weekly intervals.")
    ends = [origin.end(s) for s in starts]
    if len(set(starts)) != len(starts):
        raise Insufficient("The source contains multiple observations for one declared period.")
    gaps = any(_clock(a) != _clock(b) for a, b in zip(ends, starts[1:]))
    if gaps and not sparse:
        raise Insufficient("Missing native periods cannot be treated as zero.")
    warnings = []
    bins = {}
    for i, (start, end) in enumerate(zip(starts, ends)):
        outer = target.bucket(start)
        limit = target.end(outer)
        if _edge(origin, start) < _edge(target, outer) or _edge(origin, end) > _edge(target, limit):
            raise Insufficient("A source interval would be split. Finer or crossing calendar boundaries are unsupported.")
        if outer not in bins:
            bins[outer] = [i, i + 1]
        else:
            bins[outer][1] = i + 1
    windows = []
    for outer, (lo, hi) in bins.items():
        if ((lo == 0 and _edge(origin, starts[lo]) > _edge(target, outer))
                or (hi == len(starts) and _edge(origin, ends[hi-1]) < _edge(target, target.end(outer)))):
            warnings.append(f"Withheld incomplete boundary period {outer.isoformat()} from training.")
        else:
            windows.append((outer, lo, hi))
    if gaps:
        warnings.append("Coarser totals use observed events only. Gaps in finer activity were not filled.")
    if not windows:
        raise Insufficient("No complete history at this resolution.")
    return windows, warnings


def _pack(rows, lineage, labels, windows, rolling, *, check_components=False):
    """Aggregate one series without assigning a value to a missing group."""
    if not isinstance(rows, list) or not isinstance(lineage, list):
        raise ValueError("Dated group observations and evidence must be lists.")
    values = {row["date"]: number(row["value"]) for row in rows}
    refs = {row["date"]: row["evidence"] for row in lineage}
    if (len(values) != len(rows) or not values.keys() <= labels.keys()
            or lineage and (len(refs) != len(lineage) or refs.keys() != values.keys())):
        raise ValueError("Observation dates or source lineage disagree with the common calendar.")
    dates = sorted(values, key=labels.get)
    positions = [labels[d] for d in dates]
    days = [_clock(_stamp(d)).date() for d in dates] if rolling else []
    day_number = {d: i for i, d in enumerate(dict.fromkeys(days))}
    exact, decimal = [Fraction()], [Decimal(0)]
    for d in dates:
        exact.append(exact[-1] + Fraction(values[d]))
        decimal.append(decimal[-1] + values[d])
    points, origins = [], []
    incomplete = False
    cumulative = Decimal(0)
    for stamp, lo, hi in windows:
        a, b = bisect_left(positions, lo), bisect_left(positions, hi)
        if rolling and (a == b or day_number[days[b - 1]] - day_number[days[a]] + 1 != rolling):
            from .forecast import Insufficient
            raise Insufficient("A group lacks observations on one or more trailing-window dates.")
        if a == b:
            continue
        if check_components and b - a != hi - lo:
            incomplete = True
        key = stamp.isoformat()
        amount = decimal[b] - decimal[a]
        if Fraction(amount) != exact[b] - exact[a]:
            raise ArithmeticError("Aggregated observations disagree with their exact sum.")
        points.append({"date": key, "value": format(amount, "f")})
        if refs:
            evidence = [ref for d in dates[a:b] for ref in refs[d]]
            if len(evidence) != len(set(evidence)):
                raise ArithmeticError("Duplicate source reference inside a forecast period.")
            cumulative += amount
            origins.append({"date": key, "lines": len(evidence), "evidence": evidence,
                            "cumulative": None if rolling else format(cumulative, "f")})
            if rolling:
                origins[-1].update(window_start=days[a].isoformat(), window_end=days[b - 1].isoformat())
    packed = {"series": points, "series_lineage": origins}
    if incomplete:
        packed["incomplete_period"] = True
    return packed


def _cutoff(origin, cal, stamps, sparse):
    """Train through complete periods and skip an observed tail in every projection."""
    from .forecast import Insufficient

    windows, warnings = _windows(origin, cal, stamps, sparse)
    lead_offset = int(windows[-1][2] < len(stamps))
    if lead_offset:
        if cal.distance(windows[-1][0], cal.bucket(stamps[-1])) != 1:
            raise Insufficient("The last incomplete period follows a gap in measured history.")
        warnings.append("The trailing period is partly observed. Forecasts begin with the next full period.")
    return windows, warnings, lead_offset


def complete_source(params, analysis):
    """Keep the original verified analytics intact, trimming only forecast inputs.

    A single-resolution source request arrives aggregated at the selected
    frequency. Recover the finer timestamps before deciding whether its first
    and last aggregates cover complete intervals. Caller-declared series do
    not participate in this path.
    """
    profile = analysis.get("temporal_profile", {})
    # One labelled month per quarter still needs a coverage check, even
    # though no two timestamps were merged into the same output bucket.
    whole_periods = any(key in profile.get("source_precision", {}) for key in ("month", "year"))
    if not params.get("series") or not (profile.get("merged_timestamps") or whole_periods):
        return params, 0
    instants = [_stamp(row["instant"]) for row in analysis["time_evidence"]]
    target = calendar_for(analysis["calendar"], instants)
    # Date-only rows and local wall times can share a day, but cannot
    # establish a common clock more precise than that day.
    if any(not isinstance(s, datetime) for s in instants):
        instants = [_clock(s).date() for s in instants]
    options = {k: target.settings[k] for k in ("working_days", "holidays", "fiscal_month") if k in target.settings}
    native = profile["recommendation"]
    # Let the automatic clock detector anchor repeated subday steps at
    # the first actual timestamp instead of rounding back to midnight.
    if native["frequency"] == "custom":
        native = {"frequency": "auto"}
    origin = calendar_for({**options, **native}, instants)
    if origin.frequency == target.frequency and origin.settings == target.settings:
        return params, 0
    stamps = sorted({origin.bucket(s) for s in instants})
    windows, warnings, offset = _cutoff(origin, target, stamps, origin.frequency in ("minutely", "hourly", "daily"))
    eligible = {stamp.isoformat() for stamp, _, _ in windows}
    if not eligible <= {row["date"] for row in params["series"]}:
        raise ArithmeticError("Complete calendar periods disagree with verified analytics.")

    def retain(parent):
        points = [p for p in parent["series"] if p["date"] in eligible]
        lineage = []
        total, exact = Decimal(0), Fraction()
        amounts = {p["date"]: number(p["value"]) for p in points}
        for item in parent["series_lineage"]:
            key = item["date"]
            if key not in eligible:
                continue
            total += amounts[key]
            exact += Fraction(amounts[key])
            if Fraction(total) != exact:
                raise ArithmeticError("Retained cumulative values disagree with exact observed amounts.")
            lineage.append({**item, "cumulative": None if target.rolling_days else format(total, "f")})
        if set(amounts) != {item["date"] for item in lineage}:
            raise ArithmeticError("Withholding partial periods lost source references.")
        return {"series": points, "series_lineage": lineage}

    result = {**params, "warnings": [*params["warnings"], *warnings]}
    if len(eligible) != len(params["series"]):
        result.update(retain(params))
        result["group_series"] = [{**g, **retain(g)} for g in params["group_series"]]
    return result, offset


def _population(params, analysis, origin, ordered, cal, memory, earlier):
    from .forecast import Rejected

    stamps = [s for s, _ in ordered]
    labels = {row["date"]: i for i, (_, row) in enumerate(ordered)}
    if analysis and analysis.get("time_evidence"):
        from .analytics_temporal import validate_precision
        for row in analysis["time_evidence"]:
            validate_precision(_stamp(row["instant"]), row["precision"], cal)
    events = bool(analysis) and origin.frequency in ("minutely", "hourly", "daily")
    windows, warnings, lead_offset = _cutoff(origin, cal, stamps, events)
    groups = params.get("group_series", [])
    if not isinstance(groups, list):
        raise ValueError("Group data must be a list.")
    # Count retained periods, repeated lineage and every group forecast before building any windows.
    n = len(windows)
    if not params["horizon"]:
        available = [s for s, _, _ in windows]
        if lead_offset:
            available[-1] = cal.bucket(stamps[-1])
        params["horizon"] = automatic_horizon(cal, available)
        warnings.append(f"Recommended {params['horizon']} periods using observed length, season and calendar limits.")
    rolling = cal.rolling_days
    references = sum(len(r["evidence"]) for r in params.get("series_lineage", []))
    references += sum(len(r["evidence"]) for g in groups for r in g.get("series_lineage", []))
    per_row = min(n, rolling) if rolling else 1
    retained = references * per_row * 48 + n * 2048
    model_cost = (params["horizon"] + lead_offset) * 3072 + 12288
    retained += (len(groups) + 1 + len({g["dimension"] for g in groups})) * model_cost
    retained += sum(min(n, len(g["series"]) * per_row) * 1024 for g in groups)
    # A complete comparison needs at least one child and one parent per row.
    retained += params["horizon"] * 1024 + sum(
        min(params["horizon"], len(r["predictions"])) * 768 for r in earlier)
    if retained > memory:
        raise Rejected("Combined forecasts exceed the estimated memory budget.")
    data = _pack([r for _, r in ordered], params.get("series_lineage", []), labels, windows, rolling)
    data["group_series"] = [
        {**g, **_pack(g["series"], g.get("series_lineage", []), labels, windows, rolling,
                      check_components=analysis is None and bool(origin.months))} for g in groups
    ]
    if analysis is not None:
        from .forecast_history import check_group_periods
        data = check_group_periods(data, analysis)
    return data, warnings, retained, lead_offset


def _spans(result, cal):
    """Turn period labels into observed calendar edges without assuming week or year lengths."""
    spans = []
    for row in result["predictions"]:
        label = _stamp(row["date"])
        start = label if cal.timed else cal.bucket(label)
        lo, hi = _edge(cal, start), _edge(cal, cal.end(start))
        if lo >= hi or (spans and spans[-1][1] != lo):
            raise ValueError("Projection periods are not adjacent, nonempty intervals.")
        spans.append((lo, hi, row))
    return spans


def _reconcile(left, right, calendars, spans):
    # Choose the finer series by its actual future interval lengths. Width is
    # never used as evidence that an interval nests. Both edges must match.
    rows = []
    fine, coarse = left["frequency"], right["frequency"]
    status, reason = "skipped", ""
    try:
        if "rolling" in (fine, coarse):
            raise ValueError("Overlapping rolling windows cannot be summed.")
        if calendars[fine].zone != calendars[coarse].zone and all(calendars[f].timed for f in (fine, coarse)):
            raise ValueError("Projection calendars have different UTC offsets.")
        children, parents = spans[fine], spans[coarse]
        if not children or not parents:
            raise ValueError("The projection calendar lacks complete adjacent boundaries.")
        indexes = {start: i for i, (start, _, _) in enumerate(children)}
        indexes[children[-1][1]] = len(children)
        for start, end, parent in parents:
            lo, hi = indexes.get(start), indexes.get(end)
            if lo is None or hi is None or hi <= lo:
                continue
            parts = children[lo:hi]
            total = _sum(Decimal(p["value"]) for _, _, p in parts)
            direct = Decimal(parent["value"])
            delta = total - direct
            if Fraction(delta) + Fraction(direct) != Fraction(total):
                raise ArithmeticError("Resolution comparison disagrees with child amounts.")
            rows.append({"date": parent["date"], "value": format(total, "f"),
                         "direct": parent["value"], "difference_from_direct": format(delta, "f"),
                         "parts": len(parts), "first": parts[0][2]["date"], "last": parts[-1][2]["date"]})
        if rows:
            status = "ok" if len(rows) == len(parents) else "partial"
        reason = f"{len(rows)} of {len(parents)} periods fully covered."
        if status != "ok":
            reason += " Withheld incomplete or crossing intervals."
    except (ValueError, OverflowError) as exc:
        reason = str(exc)
    return {"from_frequency": fine, "to_frequency": coarse, "predictions": rows, "status": status,
            "summary": f"{fine} to {coarse} · {reason}"}


def _hierarchy(results, calendars):
    """Keep all pairwise comparisons and a single nested point series for each frequency.

    Earlier forecasts in the refinement order never read their parents.
    Child sums refer to the already reconciled points, allowing a year to
    contain both months with daily coverage and months without it.
    """
    spans = {}
    for r in results:
        key = r["frequency"]
        try:
            spans[key] = _spans(r, calendars[key]) if key != "rolling" else []
        except (ValueError, OverflowError):
            spans[key] = []

    def width(r):
        periods = spans[r["frequency"]]
        return min((end - start for start, end, _ in periods), default=timedelta.max), r["frequency"]

    order = sorted(results, key=width)
    links = [_reconcile(left, right, calendars, spans) for left, right in combinations(order, 2)]
    nested, available = [], {}
    for result in order:
        key = result["frequency"]
        selected = {}
        for comparison in links:
            if comparison["to_frequency"] != key:
                continue
            source = comparison["from_frequency"]
            positions, points = available[source]
            for row in comparison["predictions"]:
                if row["date"] in selected:
                    continue
                first, last = positions[row["first"]], positions[row["last"]]
                parts = points[first:last + 1]
                if len(parts) != row["parts"]:
                    raise ArithmeticError("Calendar reconciliation lost child periods.")
                amount = _sum(Decimal(p["value"]) for p in parts)
                selected[row["date"]] = {"date": row["date"], "value": format(amount, "f"),
                    "direct": row["direct"], "from_frequency": source, "parts": len(parts),
                    "first": row["first"], "last": row["last"]}
        mixed_totals(key, selected, available, spans)
        points = [selected.get(p["date"]) or {"date": p["date"], "value": p["value"],
                  "direct": p["value"], "from_frequency": key, "parts": 1,
                  "first": p["date"], "last": p["date"]} for p in result["predictions"]]
        available[key] = ({p["date"]: i for i, p in enumerate(points)}, points)
        nested.append({"frequency": key, "predictions": points,
            "status": "direct" if not selected else "ok" if len(selected) == len(points) else "partial",
            "summary": f"{key} · {len(selected)} complete child sums and {len(points) - len(selected)} direct estimates."})
    return links, nested


def run(params, analysis, execute, *, deadline=None):
    """Run independent chronological evaluations within one time and memory budget."""
    from .forecast import Insufficient, Rejected, _int

    params = dict(params)
    local_deadline = time.monotonic() + _int(params, "training_budget_seconds", 120, 1, 86400)
    deadline = min(deadline, local_deadline) if deadline is not None else local_deadline
    memory = available_forecast_bytes(_int(params, "max_memory_mb", 256, 1, 2**31 - 1))
    origin, ordered = _input(params, analysis, memory)
    row_count = analysis is not None and analysis.get("metric_type") == "physical_row_count"
    horizons = _choose(params, origin.frequency)
    previous = params.get("previous_forecast")
    past = {}
    if previous is not None:
        if not isinstance(previous, dict) or previous.get("receipt_sha256") != receipt(previous):
            raise ValueError("Previous forecast commitment mismatch.")
        past = {r["frequency"]: r for r in previous.get("multiresolution", {}).get("results", [previous])}
    base = {k: v for k, v in params.items() if k not in {
        "frequencies", "resolution_horizons", "multiresolution", "calendar", "export_path", "previous_forecast"}}
    if "utc_offset_minutes" in origin.settings:
        base["utc_offset_minutes"] = origin.settings["utc_offset_minutes"]
    results, skipped, calendars = [], [], {}
    for key, horizon in horizons.items():
        try:
            if time.monotonic() > deadline:
                raise Rejected("The shared training deadline expired.")
            request = dict(base, frequency=key, horizon=horizon)
            explicit = key == "custom" and (request.get("custom_boundaries") or request.get("interval_unit"))
            cal = (origin if key == origin.frequency and not explicit
                   else calendar_for(request, [s for s, _ in ordered]))
            data, warnings, retained, lead_offset = _population(request, analysis, origin, ordered, cal, memory, results)
            if key in past:
                request["previous_forecast"] = past[key]
            request.update(data, calendar=cal.settings, warnings=[*params.get("warnings", []), *warnings])
            result = execute(request, deadline, row_count=row_count, lead_offset=lead_offset)
            if result["frequency"] != key or receipt(result) != result["receipt_sha256"]:
                raise ArithmeticError("A resolution returned an inconsistent receipt.")
        except (ValueError, OverflowError) as exc:
            status = ("rejected" if isinstance(exc, Rejected) else
                      "insufficient_evidence" if isinstance(exc, Insufficient) else "incompatible")
            skipped.append({"frequency": key, "status": status, "reason": str(exc), "summary": f"{key} · {exc}"})
        else:
            horizons[key] = result["settings"]["horizon"]
            results.append(result)
            calendars[key] = cal
            memory -= retained
    links, nested = _hierarchy(results, calendars)
    if time.monotonic() > deadline:
        raise Rejected("Shared training and reconciliation budget exhausted. No late projection was published.")
    report = {"requested": list(horizons), "horizons": horizons, "source_frequency": origin.frequency,
              "primary": results[0]["frequency"] if results else None, "results": results, "skipped": skipped,
              "reconciliation": links, "nested": nested,
              "method": "Pairwise sums compare direct estimates. Nested totals sum previously reconciled points "
              "from a complete single calendar first, then a contiguous mix of whole finer periods. "
              "Uncovered periods keep their direct estimates. "
              "Intervals and backtests apply to each direct model. No independence of forecast errors is assumed."}
    if not results:
        status = "rejected" if any(r["status"] == "rejected" for r in skipped) else "insufficient_evidence"
        return {"status": status, "summary": " ".join(s["summary"] for s in skipped),
                "warnings": [s["summary"] for s in skipped], "multiresolution": report,
                "mode": params.get("mode", "deterministic"), "predictions": [], "scenario": []}
    main = dict(results[0], multiresolution=report)
    main["warnings"] = [*main["warnings"], *[s["summary"] for s in skipped]]
    main["summary"] += (f" {len(results)} of {len(horizons)} resolutions fitted. "
                        f"{sum(len(s['predictions']) for s in links)} complete period comparisons.")
    if skipped:
        main["summary"] += " Skipped " + ", ".join(s["frequency"] for s in skipped) + "."
    main["receipt_sha256"] = receipt(main)
    if params.get("export_path"):
        main.update(export_workbook(main, params["export_path"], params.get("source")))
    return main


def tables(result):
    """One readback-verified sheet per evidence type, including failed interval decisions."""
    report = result["multiresolution"]
    rows = report["results"]
    yield "Resolution status", ("Frequency", "Status", "Summary", "Receipt SHA256"), (
        (r["frequency"], r["status"], r["summary"], r.get("receipt_sha256", ""))
        for r in [*rows, *report["skipped"]])
    yield "Resolution forecasts", ("Frequency", "Period", "Estimate", "Lower", "Upper", "Model"), (
        (r["frequency"], p["date"], p["value"], p["lower"], p["upper"], r["model"])
        for r in rows for p in r["predictions"])
    yield "Resolution history", ("Frequency", "Observed period", "Amount"), (
        (r["frequency"], p["date"], p["value"]) for r in rows for p in r["observed"])
    yield "Resolution calendars", ("Frequency", "Field", "Position", "Value"), (
        (r["frequency"], key, str(i), str(value))
        for r in rows for key, values in r["calendar"].items()
        for i, value in enumerate(values if isinstance(values, list) else [values], 1))
    if any(r["series_lineage"] for r in rows):
        yield "Resolution source rows", ("Frequency", "Period", "Source row"), (
            (r["frequency"], p["date"], ref) for r in rows for p in r["series_lineage"] for ref in p["evidence"])
    if any(r["scenario"] for r in rows):
        yield "Resolution scenarios", ("Frequency", "Period", "Estimate", "Lower", "Upper"), (
            (r["frequency"], p["date"], p["value"], p["lower"], p["upper"]) for r in rows for p in r["scenario"])
    yield "Resolution limits", ("Frequency", "Warning"), (
        (r["frequency"], warning) for r in rows for warning in r["warnings"])
    yield "Resolution intervals", ("Frequency", "Confidence", "Calibration sample", "First lead", "First lead radius",
                                   "Calibrated through", "Tested through", "Method"), (
        (r["frequency"], r["interval"]["confidence_requested"], str(r["interval"]["sample_count"]),
         str(r["backtest"]["lead"]), str(r["interval"].get("first_lead_radius") or r["interval"]["one_step_radius"]),
         *(str(r["interval"][field]) for field in ("empirical_through", "tested_through", "method"))) for r in rows)
    yield "Resolution evaluation", ("Frequency", "Measure", "Value"), (
        (r["frequency"], key, str(value)) for r in rows for key, value in r["evaluation"].items())
    yield "Resolution models", ("Frequency", "Candidate", "MAE", "RMSE", "Bias", "Trial SHA256"), (
        (r["frequency"], *(str(trial[key]) for key in ("model", "mae", "rmse", "bias", "trial_sha256")))
        for r in rows for trial in r["trials"])
    yield "Resolution testing", ("Frequency", "Trained through", "Date", "Predicted", "Observed", "Baseline"), (
        (r["frequency"], f["trained_through"], f["date"], f["prediction"], f["actual"], f["baseline"])
        for r in rows for f in r["backtest"]["folds"])
    yield "Resolution accuracy", ("Frequency", "Lead", "Windows", "MAE", "RMSE", "Bias", "Coverage", "Empirical radius available"), (
        (r["frequency"], *(str(lead.get(k, "")) for k in (
            "lead", "windows", "mae", "rmse", "bias", "holdout_coverage", "empirical_radius")))
        for r in rows for lead in r["backtest"]["by_lead"])
    if any(r.get("groups") for r in rows):
        yield "Resolution groups", ("Frequency", "Dimension", "Group", "Status", "Period", "Estimate", "Lower", "Upper"), (
            (r["frequency"], g["dimension"], g["group"], g["status"],
             *(p.get(k, "") for k in ("date", "value", "lower", "upper")))
            for r in rows for g in r["groups"] for p in (g["predictions"] or [{}]))
        yield "Resolution group totals", ("Frequency", "Dimension", "Status", "Period", "Estimate", "Difference"), (
            (r["frequency"], b["dimension"], b["status"], p.get("date", ""), p.get("value", ""),
             p.get("difference_from_direct", "")) for r in rows for b in r["bottom_up"] for p in (b["predictions"] or [{}]))
    if report["reconciliation"]:
        if any("segments" in row for series in report["nested"] for row in series["predictions"]):
            yield "Mixed calendar coverage", ("Parent", "Period", "Order", "Source", "First", "Last",
                                              "Periods", "Subtotal"), segment_rows(report)
        yield "Nested point forecasts", ("Frequency", "Period", "Estimate", "Direct", "Source", "Periods", "First", "Last"), (
            (x["frequency"], p["date"], p["value"], p["direct"], p["from_frequency"],
             str(p["parts"]), p["first"], p["last"]) for x in report["nested"] for p in x["predictions"])
        yield "Calendar coverage", ("Children", "Parent", "Status", "Summary", "Method"), (
            (x["from_frequency"], x["to_frequency"], x["status"], x["summary"], report["method"])
            for x in report["reconciliation"])
        yield "Calendar sums", ("Children", "Parent", "Date", "First", "Last", "Parts", "Sum", "Direct", "Difference"), (
            (x["from_frequency"], x["to_frequency"], p["date"], p["first"], p["last"], str(p["parts"]),
             p["value"], p["direct"], p["difference_from_direct"])
            for x in report["reconciliation"] for p in x["predictions"])
