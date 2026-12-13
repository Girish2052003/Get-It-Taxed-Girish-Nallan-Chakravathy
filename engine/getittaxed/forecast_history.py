"""Observation and calendar contracts shared by direct and verified-source forecasts."""
from __future__ import annotations

import statistics
from datetime import datetime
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
        entries.append(stamp(row["date"]))
    if len({type(d) for d in entries}) != 1:
        raise ValueError("Use consistent date or timestamp precision in an observed series.")
    return entries


def series(data, stamps, calendar, horizon):
    result = sorted(({"date": d.isoformat(), "value": format(number(row["value"]), "f")}
                     for d, row in zip(stamps, data)), key=lambda row: row["date"])
    first = min(stamps)
    if calendar.timed and not isinstance(first, datetime):
        raise Insufficient("Subday forecasts require observed timestamps. Calendar dates cannot supply them.")
    if calendar.frequency == "financial_year" and (first.month != calendar.settings["fiscal_month"] or first.day != 1):
        raise ValueError("Financial years must be labelled by their declared start.")
    if calendar.frequency == "custom" and calendar.bucket(first) != first:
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
