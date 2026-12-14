"""Observation and calendar contracts shared by direct and verified-source forecasts."""
from __future__ import annotations

import statistics
from calendar import monthrange
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal as D

from .forecast_calendar import calendar_for, stamp
from .forecast_evidence import display, number


class Insufficient(ValueError):
    """Missing or unsuitable historical evidence, not an observed zero."""


def labels(data):
    entries = []
    for row in data:
        if not isinstance(row, dict) or not row.get("date") or row.get("value") in ("", None):
            raise Insufficient("Every observation needs a date and a known value.")
        raw = row["date"]
        if isinstance(raw, str) and len(raw) in (4, 7):
            # A year/month is a whole period. Preserve that distinction for
            # precision checks below instead of treating it as a dated event.
            from .analytics_clock import observation
            entries.append(observation(raw, allow_year=True)[0])
        else:
            entries.append(stamp(raw))
    if len({type(d) for d in entries}) != 1:
        raise ValueError("Use consistent date or timestamp precision in an observed series.")
    return entries


def validate_native_label(stamp, precision, calendar):
    """Each label in a direct series represents one complete native interval."""
    from .analytics_temporal import validate_precision

    validate_precision(stamp, precision, calendar)
    if precision in ("year", "month"):
        last = (stamp.replace(month=12, day=31) if precision == "year"
                else stamp.replace(day=monthrange(stamp.year, stamp.month)[1]))
        if calendar.bucket(stamp) != stamp or calendar.end(stamp) != last + timedelta(days=1):
            raise Insufficient(f"A single {precision} total does not cover the declared interval. "
                               "Supply consecutive source periods before combining them.")


def series(data, stamps, calendar, horizon):
    for row, d in zip(data, stamps, strict=True):
        raw = row["date"]
        if isinstance(raw, str) and len(raw) in (4, 7):
            validate_native_label(d, "year" if len(raw) == 4 else "month", calendar)
    result = sorted(({"date": d.isoformat(), "value": format(number(row["value"]), "f")}
                     for d, row in zip(stamps, data)), key=lambda row: row["date"])
    first = min(stamps)
    if calendar.timed and not isinstance(first, datetime):
        raise Insufficient("Subday forecasts require observed timestamps. Calendar dates cannot supply them.")
    if calendar.frequency == "financial_year" and (first.month != calendar.settings["fiscal_month"] or first.day != 1):
        raise ValueError("Financial years must be labelled by their declared start.")
    if calendar.frequency == "custom":
        opening = first.replace(day=1) if calendar.settings.get("label_day") else first
        if calendar.bucket(first) != opening:
            raise ValueError("Use the opening boundary of each custom period as its label.")
    for index, row in enumerate(result):
        if index and row["date"] == result[index - 1]["date"]:
            raise Insufficient("Duplicate observation date. Aggregate only after confirming the intended period.")
        expected = calendar.shift(first, index)
        if ((calendar.minutes or calendar.days == 1) and not calendar.is_open(expected)
                or row["date"] != expected.isoformat()):
            raise Insufficient("Missing or irregular observation near " + row["date"] +
                               ". Supply consecutive periods. No implicit zeros or future interpolation.")
    calendar.shift(first, len(result) - 1 + horizon)
    return result


def check_period_overlap(analysis):
    """Reject mixed-grain histories that double count or leave hidden holes."""
    events = analysis.get("time_evidence", [])
    if not any(row["precision"] in ("year", "month") for row in events):
        return
    years, months, detail_months = set(), set(), set()
    detail_days = set()
    for event in events:
        day = event["instant"]
        if event["precision"] == "year":
            years.add(day[:4])
        elif event["precision"] == "month":
            months.add(day[:7])
        else:
            detail_months.add(day[:7])
            detail_days.add(day[:10])
    if months & detail_months or any(key[:4] in years for key in months | detail_months):
        raise Insufficient("Whole-period amounts overlap finer observations. "
                           "Separate them or supply a reconciled series at one grain.")
    if years and any(count != 12 for count in Counter(m[:4] for m in months | detail_months).values()):
        raise Insufficient("Incomplete monthly coverage alongside whole-year amounts. "
                           "Supply all twelve months for each year of finer observations.")
    # A history mixing whole months/years with dated transactions needs
    # evidence for every open day before those transactions can replace a
    # whole-period amount. A closed day is excluded only by the chosen calendar.
    calendar = analysis.get("calendar", {})
    weekdays = set(calendar.get("working_days", range(1, 8)))
    holidays = set(calendar.get("holidays", []))
    for key in detail_months:
        year, month = map(int, key.split("-"))
        for day in range(1, monthrange(year, month)[1] + 1):
            current = date(year, month, day)
            if (current.isoweekday() in weekdays and current.isoformat() not in holidays
                    and current.isoformat() not in detail_days):
                raise Insufficient("Incomplete open-day coverage alongside whole-period amounts. "
                                   "Supply the missing observations or a reconciled single-grain history.")


def check_group_periods(data, analysis):
    """Keep the evidenced totals while marking groups with hidden gaps inside them."""
    events = analysis.get("time_evidence", [])
    groups = data.get("group_series", [])
    if not groups or not any(row["precision"] in ("year", "month") for row in events):
        return data
    # Whole-period labels were checked for overlap before aggregation.
    # Distinct dates identify their component periods even across a switch
    # from annual to monthly data or from monthly to daily observations.
    dates = {row["ref"]: row["instant"][:10] for row in events}
    expected = {p["date"]: {dates[ref] for ref in p["evidence"]} for p in data["series_lineage"]}
    checked = []
    for group in groups:
        incomplete = any({dates[ref] for ref in p["evidence"]} != expected[p["date"]]
                         for p in group["series_lineage"])
        checked.append({**group, "incomplete_period": True} if incomplete else group)
    return {**data, "group_series": checked}


def rolling_input(params):
    """Build overlapping trailing totals from an explicitly supplied daily history."""
    data = params["series"]
    if isinstance(data, dict):
        key = params.get("metric") or (next(iter(data)) if len(data) == 1 else None)
        if key not in data:
            raise ValueError("Choose a metric present in the time series.")
        data = data[key]
        params = dict(params, metric=key)
    if not isinstance(data, list) or not data:
        raise Insufficient("A rolling forecast needs daily observations.")
    if params.get("series_lineage") or params.get("group_series"):
        raise ValueError("For grouped or source-linked trailing totals, select the underlying source.")
    dates = labels(data)
    if isinstance(dates[0], datetime):
        raise ValueError("Supply daily totals as ISO dates, or select the underlying timestamped source.")
    cal = calendar_for(params, dates)
    daily = series(data, dates, cal, 0)
    width = cal.rolling_days
    result, total = [], D(0)
    for i, row in enumerate(daily):
        total += D(row["value"])
        if i >= width:
            total -= D(daily[i-width]["value"])
        if i + 1 >= width:
            result.append({"date": row["date"], "value": format(total, "f")})
    if not result:
        raise Insufficient("No complete trailing window is observed.")
    return dict(params, series=result, calendar=cal.settings)


def diagnostics(y, observed, cfg):
    middle = statistics.median(y)
    deviation = statistics.median(abs(v - middle) for v in y)
    outliers = [row["date"] for row, v in zip(observed, y) if abs(v - middle) > 5 * deviation]
    season = cfg["season_length"]
    result = {"observations": len(y), "zeros": y.count(0), "median": display(middle),
              "mad": display(deviation), "outlier_count": len(outliers),
              "outlier_dates_preview": outliers[:30], "outlier_rule": "Over 5 MAD from median. All retained.",
              "drift_per_period": display((y[-1] - y[0]) / (len(y) - 1))}
    if season and len(y) >= 2 * season:
        errors = [abs(a - b) for a, b in zip(y, y[season:])]
        result["seasonal_mae"] = display(sum(errors) / len(errors))
    if cfg["learning_enabled"] and "page_hinkley" not in cfg["disabled_algorithms"]:
        from .intelligence.registry import AlgorithmRegistry
        adapter = AlgorithmRegistry().get("page_hinkley")
        values = y[-cfg["ml_window"]:]
        # Dimensionless monitor. Values never return from an ML adapter as audited amounts.
        scale = max(abs(v - middle) for v in values) or D(1)
        output = adapter.run({"values": [float((v - middle) / scale) for v in values]},
                             config={"max_items": cfg["ml_window"], "warmup": 12, "threshold": 3})
        indices = output.get("details", {}).get("change_indices", [])
        result["page_hinkley"] = {"status": output["status"], "window": len(values),
                                  "version": adapter.spec.implementation_version,
                                  "change_dates": [observed[len(y) - len(values) + i]["date"] for i in indices]}
    return result
