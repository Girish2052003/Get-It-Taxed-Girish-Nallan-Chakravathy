"""Calendar-aware analytics. Historical rows are never expanded or imputed."""
from __future__ import annotations

from calendar import monthrange
from collections import Counter
from datetime import date, datetime, timedelta
from fractions import Fraction

from .analytics_clock import as_clock
from .forecast_calendar import calendar_for, recommend, frequency


def validate_precision(stamp: date | datetime, precision: str, cal) -> None:
    """Require each source period to fit in exactly one destination interval."""
    if precision == "year":
        last = stamp.replace(month=12, day=31)
    elif precision == "month":
        last = stamp.replace(day=monthrange(stamp.year, stamp.month)[1])
    elif precision == "day":
        last = stamp
    elif precision == "hour":
        last = stamp.replace(minute=59, second=59, microsecond=999999)
    elif precision == "minute":
        last = stamp.replace(second=59, microsecond=999999)
    elif precision == "second":
        last = stamp.replace(microsecond=999999)
    elif precision == "microsecond":
        last = stamp
    else:
        raise ValueError("A source timestamp is missing a supported precision")
    if cal.timed and not isinstance(stamp, datetime):
        raise ValueError(f"A {precision} observation cannot supply finer clock detail. Provide timestamps.")
    if (precision == "hour" and cal.frequency == "minutely" or
            precision in ("year", "month") and cal.frequency in ("weekly", "fortnightly", "daily", "rolling")):
        raise ValueError(f"A {precision} observation cannot supply finer {cal.frequency} detail.")
    if cal.bucket(stamp) != cal.bucket(last):
        raise ValueError(f"A {precision} observation straddles the requested {cal.frequency} intervals. "
                         "Choose aligned coarser boundaries or provide finer history.")


def _stamps(records):
    offsets = {r.instant.utcoffset() if isinstance(r.instant, datetime) else None for r in records}
    if len(offsets) != 1:
        raise ValueError("Use timestamps with a common UTC offset. Mixing different or missing offsets is ambiguous.")
    if any(type(r.instant) is date for r in records):
        return [r.when for r in records]
    return [r.instant for r in records]


def _recommend(records):
    result = recommend(_stamps(records))
    units = {r.precision for r in records}
    if "year" in units and result["frequency"] != "yearly":
        return {"frequency": "yearly", "reason": "A source observation covers a whole year."}
    if "month" in units and result["frequency"] not in ("yearly", "half_yearly", "quarterly", "monthly"):
        return {"frequency": "monthly", "reason": "A source observation covers a whole month."}
    return result


def select_calendar(records, params, excluded, warnings):
    """Apply explicit closures before totals, forecasts and conversion."""
    multiple = bool(params.get("frequencies")) or params.get("multiresolution") is True
    options = dict(params)
    if not records[0].when:
        if options.get("working_days") or options.get("holidays"):
            raise ValueError("A business calendar requires a date field")
        return records, None, []
    stamps = _stamps(records)
    if multiple:
        options["frequency"] = "auto"
        for key in ("interval_size", "interval_unit", "custom_boundaries", "interval_anchor"):
            options.pop(key, None)
    if "frequency" not in options:
        options["frequency"] = "yearly" if any(r.precision == "year" for r in records) else "monthly"
    if frequency(options["frequency"]) == "auto" and any(r.precision in ("year", "month") for r in records):
        coarse = _recommend(records)
        if coarse["frequency"] != recommend(stamps)["frequency"]:
            options["frequency"] = coarse["frequency"]
    cal = calendar_for(options, stamps)
    chosen, closed = [], []
    holidays = set(options.get("holidays", []))
    for r in records:
        # A month label on a Sunday does not establish a Sunday transaction.
        if r.precision not in ("year", "month") and not cal.is_open(r.instant):
            excluded.append(r.ref)
            closed.append({"ref": r.ref, "original": r.original, "instant": r.instant.isoformat(),
                           "precision": r.precision, "value": str(r.amount),
                           "reason": "holiday" if r.when.isoformat() in holidays else "nonworking_day"})
        else:
            validate_precision(r.instant, r.precision, cal)
            chosen.append(r)
    if not chosen:
        raise ValueError("No selected observations fall on open calendar dates")
    if len(chosen) + len(closed) != len(records):
        raise ArithmeticError("Explicit calendar membership did not reconcile")
    if closed:
        warnings.append(f"Excluded {len(closed)} observations on closed dates under the selected business calendar. "
                        "See calendar exclusions for their original references and amounts.")
    return chosen, cal, closed


def evidence(records, dimensions):
    if not records[0].when:
        return []
    return [{"ref": r.ref, "original": r.original, "instant": r.instant.isoformat(),
             "offset": r.instant.strftime("%z") or None, "precision": r.precision,
             "value": format(r.amount, "f"), **({"native_midnight": r.midnight} if r.midnight else {}),
             "groups": {key: None if r.fields[key] is None else str(r.fields[key]) for key in dimensions}}
            for r in records]


def _calendar_gaps(stamps, cal):
    missing = 0
    runs = []
    for left, right in zip(stamps, stamps[1:]):
        gap = cal.distance(left, right) - 1
        if gap < 0:
            raise ArithmeticError("Calendar buckets must be strictly increasing")
        if gap:
            runs.append({"after": left.isoformat(), "before": right.isoformat(), "missing": gap})
            missing += gap
    return missing, runs


def _work_patterns(days):
    """Descriptive weekday support; never silently infer a day off."""
    seen = Counter(d.isoweekday() for d in days)
    first, last = days[0], days[-1]
    span = (last - first).days + 1
    support = []
    candidates = []
    for weekday in range(1, 8):
        offset = (weekday - first.isoweekday()) % 7
        possible = max(0, (span + 6 - offset) // 7)
        support.append({"weekday": weekday, "observed_days": seen[weekday], "opportunities": possible})
        if possible >= 4 and seen[weekday] * 4 >= 3 * possible:
            candidates.append(weekday)
    # A missing recurring date is evidence for review, never a holiday decree.
    missing = Counter()
    if candidates and len(days) >= 2 * len(candidates) * 52:
        observed = set(days)
        for offset in range(span):
            d = first + timedelta(days=offset)
            if d.isoweekday() in candidates and d not in observed:
                missing[d.strftime("%m-%d")] += 1
        for d in days:
            missing.pop(d.strftime("%m-%d"), None)
    return support, candidates, sorted(key for key, n in missing.items() if n >= 2)


def _cycles(series, cal, missing, params):
    """A transparent, calendar-aligned descriptive lag comparison, never a prediction."""
    standard = {"minutely": [60, 1440], "hourly": [24, 168], "daily": [7, 365], "weekly": [52],
                "fortnightly": [26], "monthly": [12], "quarterly": [4], "half_yearly": [2]}
    lags = set(standard.get(cal.frequency, []))
    lags.update(x for x in (cal.season, params.get("season_length")) if type(x) is int and x > 1)
    if missing:
        return {"status": "gaps", "cycles": [], "reason": "Unevenly spaced observations are not adjacent periods."}
    numbers = [Fraction(p["value"]) for p in series]
    cycles = []
    for lag in sorted(lags):
        if len(series) < 2 * lag:
            continue
        baseline = sum(abs(numbers[i] - numbers[i - 1]) for i in range(lag, len(series)))
        residual = sum(abs(numbers[i] - numbers[i - lag]) for i in range(lag, len(series)))
        score = round((1 - residual / baseline) * 10000) if baseline else None
        cycles.append({"periods": lag, "pairs": len(series) - lag, "complete_cycles": len(series) // lag,
                       "improvement_basis_points": score, "candidate": score is not None and score >= 2000})
    return {"status": "assessed" if cycles else "insufficient_history",
            "method": "Absolute error at each lag versus the previous period on identical pairs. "
                      "A candidate improves by at least 20% over two or more cycles. Descriptive only.",
            "cycles": cycles}


def _incomplete_groups(lineage, children):
    if not children:
        return False
    expected = {s["date"]: Counter(s["evidence"]) for s in lineage}
    coverage = {}
    for child in children:
        if {s["date"] for s in child["series_lineage"]} != expected.keys():
            return True
        subset = coverage.setdefault(child["dimension"], {})
        for window in child["series_lineage"]:
            subset.setdefault(window["date"], Counter()).update(window["evidence"])
    return any(slices != expected for slices in coverage.values())


def profile(records, series, cal, closed, params, lineage, children):
    if not cal:
        return {"status": "no_time_field", "warnings": []}
    chosen = _recommend(records)
    unique = sorted(set(_stamps(records)))
    days = sorted({r.when for r in records})
    buckets = sorted({cal.bucket(r.instant) for r in records})
    missing, gaps = _calendar_gaps(buckets, cal)
    raw = sorted({as_clock(r.instant) for r in records})
    durations = Counter(b - a for a, b in zip(raw, raw[1:]))
    support, working, recurring = _work_patterns(days)
    source_dates = [r.when for r in records if r.precision in ("month", "year")]
    seasonal = _cycles(series, cal, missing, params)
    alerts = []
    incomplete_groups = bool(cal.rolling_days and _incomplete_groups(lineage, children))
    if incomplete_groups:
        alerts.append("Some groups lack complete observations for the same trailing windows. "
                      "Their histories cannot be forecast as one reconciled partition.")
    candidate_fiscal = None
    if (chosen["frequency"] == "yearly" and len(days) >= 3 and days[0].month != 1 and
            all(d.month == days[0].month and d.day == 1 for d in days)):
        candidate_fiscal = days[0].month
        if cal.frequency != "financial_year":
            alerts.append(f"Annual observations start in month {candidate_fiscal}. "
                          "Confirm the fiscal year basis before using calendar-year totals.")
    missing_dates = None
    date_gaps = []
    if not source_dates and chosen["frequency"] in {"minutely", "hourly", "daily", "custom"}:
        if chosen.get("interval_unit") in (None, "minute", "hour", "day"):
            daily = calendar_for(dict(params, frequency="daily"), days)
            missing_dates, date_gaps = _calendar_gaps(days, daily)
    merged = len(raw) - len(buckets)
    if merged:
        alerts.append(f"Aggregation combines {merged} distinct observation times into other time buckets. "
                      "Within-period variation is hidden. Original timestamps and values are retained.")
    if missing:
        alerts.append(f"{missing} open periods have no observations between the first and last selected buckets. "
                      "Their values are unknown.")
    incomplete = bool(cal.rolling_days and (not series or series[-1]["date"] != buckets[-1].isoformat()))
    if incomplete:
        alerts.append("The newest observation has no complete trailing window. A projection would begin too early.")
    if cal.frequency == "rolling":
        alerts.append("Trailing windows overlap. Only complete windows are shown. Never sum their values as a grand total.")
    if source_dates:
        alerts.append("Period labels represent whole source periods. Their first-day keys do not establish daily activity.")
    if len({r.precision for r in records}) > 1:
        alerts.append("Mixed source precisions are recorded per observation. Review their common scope.")
    if recurring:
        alerts.append("Repeated absences are holiday candidates only. No unconfigured closures have been applied.")
    calendar_spaced = (chosen["frequency"] in {"monthly", "quarterly", "half_yearly", "yearly", "financial_year"}
                       or chosen.get("interval_unit") in {"month", "quarter", "year"})
    if calendar_spaced:
        strides = {(b.year - a.year) * 12 + b.month - a.month for a, b in zip(unique, unique[1:])}
        irregular = len(strides) > 1
    else:
        irregular = len(durations) > 1
    source_cal = calendar_for({**chosen, "working_days": list(cal.week),
                               "holidays": params.get("holidays", [])}, unique)
    source_buckets = sorted({source_cal.bucket(stamp) for stamp in unique})
    missing_source, source_gaps = _calendar_gaps(source_buckets, source_cal)
    if missing_source and cal.frequency != chosen["frequency"]:
        alerts.append(f"The suggested {chosen['frequency']} history has {missing_source} unobserved periods. "
                      "A coarser total can hide those gaps.")
    if irregular:
        alerts.append("Source observation spacing varies. Missing observations cannot be distinguished from inactivity.")
    return {"status": "observed", "detected_frequency": "irregular" if irregular else chosen["frequency"],
            "recommended_frequency": chosen["frequency"], "recommendation": chosen,
            "selected_frequency": cal.frequency, "first": raw[0].isoformat() if isinstance(unique[0], datetime) else days[0].isoformat(),
            "last": raw[-1].isoformat() if isinstance(unique[-1], datetime) else days[-1].isoformat(),
            "timestamps": len(raw), "repeated_timestamps": len(records) - len(raw),
            "source_precision": dict(Counter(r.precision for r in records)),
            "utc_offset": records[0].instant.strftime("%z") or None,
            "clock_basis": "fixed offset" if raw[0].tzinfo else "local as supplied",
            "irregular": irregular, "elapsed_intervals": len(durations),
            "common_intervals": [{"elapsed": str(delta), "occurrences": count}
                                 for delta, count in durations.most_common(5)],
            "incomplete_latest_window": incomplete, "incomplete_groups": incomplete_groups,
            "missing_dates": missing_dates, "missing_date_ranges": date_gaps,
            "missing_source_periods": missing_source, "missing_source_ranges": source_gaps,
            "candidate_fiscal_month": candidate_fiscal,
            "missing_periods": missing, "observed_buckets": len(buckets), "periods_output": len(series),
            "merged_timestamps": merged, "missing_ranges": gaps,
            "fiscal_month": params.get("fiscal_month", 1), "fiscal_basis": "configured" if "fiscal_month" in params else "calendar default",
            "configured_holidays": params.get("holidays", []),
            "holiday_observations": sum(r["reason"] == "holiday" for r in closed),
            "closed_observations": len(closed), "weekday_support": support if not source_dates else [],
            "possible_working_days": working if not source_dates else [],
            "possible_recurring_closures": recurring if not source_dates else [],
            "seasonality": seasonal, "warnings": alerts}
