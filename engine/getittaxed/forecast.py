"""Chronological forecasting for regular, observed business series.

Selection, interval calibration and the final reported test occupy disjoint
periods. Models only receive the prefix ending immediately before each target.
Predictions are estimates and never enter the audit evidence population.
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from fractions import Fraction
import time
from datetime import timedelta
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_EVEN, localcontext

from .calendar_math import add_months, iso_day
from .forecast_decisions import scenarios
from .forecast_evidence import (check_previous, digest, display, export_workbook, number,
                                receipt, rounded, score, verify_row_counts, verify_scores)
from .forecast_models import MODELS, candidates


class Insufficient(ValueError):
    """Missing or unsuitable historical evidence, not an observed zero."""


class Rejected(ValueError):
    """The configured acceptance or resource policy does not allow publication."""


_PERIODS = {"daily": (1, 0, 7), "weekly": (7, 0, 52), "monthly": (0, 1, 12),
            "quarterly": (0, 3, 4), "yearly": (0, 12, 0)}
_NAMES = dict(zip(("day", "week", "month", "quarter", "year"), _PERIODS))


def _int(params, field, default, minimum, maximum):
    value = params.get(field, default)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{field} must be a whole number from {minimum} to {maximum}.")
    return value


def _settings(params, n):
    params = {k: v for k, v in params.items() if not
              (k in {"season_length", "training_window", "backtest_windows"} and type(v) is int and v == 0)}
    frequency = params.get("frequency", "monthly")
    frequency = _NAMES.get(frequency, frequency)
    if frequency not in _PERIODS:
        raise ValueError("Choose daily, weekly, monthly, quarterly or yearly periods.")
    confidence = number(params.get("confidence", "0.9"))
    if not 0 < confidence < 1:
        raise ValueError("Confidence must lie strictly between zero and one.")
    model = params.get("model", "auto")
    if model not in ("auto", "ensemble", *MODELS):
        raise ValueError("Unknown model. Choose auto, ensemble or " + ", ".join(MODELS) + ".")
    criterion = params.get("error_metric", "mae")
    if criterion not in ("mae", "rmse"):
        raise ValueError("Choose mae or rmse for model selection.")
    ml = params.get("learning_enabled", True)
    disabled = params.get("disabled_algorithms", [])
    if type(ml) is not bool or not isinstance(disabled, list) or not all(isinstance(s, str) for s in disabled):
        raise ValueError("Invalid learning preference.")
    memory = _int(params, "max_memory_mb", 256, 1, 2**31 - 1)
    horizon = _int(params, "horizon", 6, 1, 3652059)
    if n * 2048 + horizon * 3072 > memory * 1024**2:
        raise Rejected("Forecast exceeds the estimated memory budget. Shorten the range or raise max_memory_mb.")
    default_test = min(12, max(2, n // 8))
    test = _int(params, "backtest_windows", default_test, 2, 256)
    calibration = _int(params, "calibration_windows", min(24, max(2, n // 5)), 2, 256)
    selection = _int(params, "selection_windows", min(12, max(2, n // 5)), 2, 256)
    if n - test - calibration - selection < 4:
        raise Insufficient(f"Need at least {test + calibration + selection + 4} consecutive observations "
                           "for training, model selection, interval calibration and independent evaluation.")
    return {"frequency": frequency, "horizon": horizon, "confidence": str(confidence),
            "model": model, "error_metric": criterion, "learning_enabled": ml,
            "disabled_algorithms": sorted(disabled), "max_memory_mb": memory,
            "season_length": _int(params, "season_length", _PERIODS[frequency][2], 0, 3652059),
            "training_window": _int(params, "training_window", n, 4, 3652059),
            "moving_window": _int(params, "moving_window", 3, 1, 3652059),
            "ml_window": _int(params, "ml_window", 256, 4, 8192),
            "epochs": _int(params, "epochs", 5, 1, 100),
            "seed": _int(params, "seed", 17, 0, 2**32 - 1),
            "simulations": _int(params, "simulations", 1000, 1, 100000),
            "places": _int(params, "places", 6, 0, 24),
            "training_budget_seconds": _int(params, "training_budget_seconds", 120, 1, 86400),
            "selection_windows": selection, "calibration_windows": calibration, "backtest_windows": test}


def _shift(day, frequency, steps):
    days, months, _ = _PERIODS[frequency]
    if days:
        return (iso_day(day) + timedelta(days=steps * days)).isoformat()
    return add_months(day, months * steps)


def _series(params, cfg):
    result = []
    for row in params["series"]:
        if not isinstance(row, dict) or not row.get("date") or row.get("value") in ("", None):
            raise Insufficient("Every observation needs a date and a known value.")
        day = iso_day(row["date"])
        value = number(row["value"])
        result.append({"date": day.isoformat(), "value": format(value, "f")})
    result.sort(key=lambda row: row["date"])
    frequency = cfg["frequency"]
    for index, row in enumerate(result):
        if index and row["date"] == result[index - 1]["date"]:
            raise Insufficient("Duplicate observation date. Aggregate only after confirming the intended period.")
        if row["date"] != _shift(result[0]["date"], frequency, index):
            raise Insufficient("Missing or irregular observation near " + row["date"] +
                               ". Supply consecutive periods. No implicit zeros or future interpolation.")
    _shift(result[0]["date"], frequency, len(result) - 1 + cfg["horizon"])
    return result


def _diagnostics(y, observed, cfg):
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


def _estimate(y, origin, methods, cfg, horizon=1):
    train = y[max(0, origin - cfg["training_window"]):origin]
    models = [MODELS[name][0](train, horizon, cfg) for name in methods]
    if any(len(values) != horizon or not all(v.is_finite() for v in values) for values in models):
        raise ArithmeticError("Incomplete or non-finite forecast.")
    estimates = [rounded(sum(values) / len(values), cfg["places"]) for values in zip(*models)]
    # Apply the same decision rule at selection, calibration, test and projection.
    if cfg.get("metric_type") == "physical_row_count":
        return [max(D(0), point) for point in estimates]
    return estimates


def _group_forecasts(params, result, deadline):
    """Check each partition before modeling. Never sum independently chosen dimensions."""
    groups = params.get("group_series", [])
    if not isinstance(groups, list):
        raise ValueError("Group data must be a list.")
    if not groups:
        result.update(groups=[], bottom_up=[])
        return
    cfg = result["settings"]
    expected = {p["date"]: Fraction(p["value"]) for p in result["observed"]}
    expected_rows = Counter((r["date"], ref) for r in result["series_lineage"] for ref in r["evidence"])
    by_dimension = defaultdict(dict)
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("dimension"), str):
            raise ValueError("A group must have a dimension.")
        dimension = group["dimension"]
        key = group["group"], group.get("missing_group", False)
        if not isinstance(key[0], str) or type(key[1]) is not bool or key in by_dimension[dimension]:
            raise ValueError("Invalid or duplicate group identity.")
        by_dimension[dimension][key] = group
    cost = sum(len(g["series"]) for g in groups) * 1024 + len(expected) * 2048
    cost += (1 + len(groups) + len(by_dimension)) * (cfg["horizon"] * 3072 + 12288)
    if groups and cost > cfg["max_memory_mb"] * 1024**2:
        raise Rejected("Group forecasts exceed the estimated memory budget. Choose a narrower dimension or raise it.")
    # Scenarios, policy targets and prior aggregates belong only to the overall series.
    common = {k: v for k, v in params.items() if k not in (
        "group_series", "export_path", "previous_forecast", "risk_threshold", "stock_on_hand",
        "profit_scenario", "scenario_pct", "warnings", "max_mae", "sources")}
    entries, reconciled = [], []
    for dimension, children in by_dimension.items():
        totals = defaultdict(Fraction)
        rows = Counter()
        for child in children.values():
            for point in child["series"]:
                totals[point["date"]] += Fraction(number(point["value"]))
            for row in child.get("series_lineage", []):
                rows.update((row["date"], ref) for ref in row["evidence"])
        if dict(totals) != expected or rows != expected_rows:
            raise ValueError("Group rows or values do not reconcile to the selected observed periods.")
        estimates = defaultdict(list)
        count = 0
        for (group, missing), child in children.items():
            entry = {"dimension": dimension, "group": group, "missing_group": missing,
                     "observations": len(child["series"]), "input_sha256": digest(child)}
            if time.monotonic() > deadline:
                raise Rejected("Group training exceeded the shared forecast budget.")
            try:
                if missing:
                    raise Insufficient("The group key is missing.")
                if not child["series"] or max(v["date"] for v in child["series"]) != result["observed"][-1]["date"]:
                    raise Insufficient("The group has no observations in the last selected period.")
                run = _execute(dict(common, series=child["series"], series_lineage=child.get("series_lineage", []),
                                    scope_id=digest([result["scope_sha256"], dimension, group])), deadline,
                               row_count=cfg.get("metric_type") == "physical_row_count")
                if [x["date"] for x in run["predictions"]] != [x["date"] for x in result["predictions"]]:
                    raise Insufficient("The group has a different projection calendar.")
                count += 1
                entry.update({k: run[k] for k in ("status", "predictions", "model", "members", "summary",
                                                   "warnings", "interval", "evaluation", "verification", "receipt_sha256")})
                for value in run["predictions"]:
                    estimates[value["date"]].append(D(value["value"]))
            except (Insufficient, Rejected) as exc:
                entry.update(status="insufficient_evidence" if isinstance(exc, Insufficient) else "rejected",
                             summary=str(exc), predictions=[], warnings=[str(exc)])
            entries.append(entry)
        bottom = {"dimension": dimension, "groups": len(children), "forecasted": count, "predictions": []}
        if count == len(children):
            for point in result["predictions"]:
                parts = estimates[point["date"]]
                amount = sum(parts)
                if len(parts) != count or Fraction(amount) != sum(map(Fraction, parts)):
                    raise ArithmeticError("Bottom-up forecast does not reconcile to the children.")
                bottom["predictions"].append({"date": point["date"], "value": display(amount, cfg["places"]),
                                              "difference_from_direct": display(amount - D(point["value"]), cfg["places"])})
            bottom["status"] = "ok"
        else:
            bottom["status"] = "partial"
            result["warnings"].append(f"{dimension} has {len(children) - count} unresolved groups. Bottom-up total withheld.")
        reconciled.append(bottom)
    result.update(groups=entries, bottom_up=reconciled)
    if entries:
        result["summary"] += f" Group estimates available for {sum(g['status'] == 'ok' for g in entries)} of {len(entries)} groups."


def _execute(params, deadline=None, *, row_count=False):
    data = params.get("series")
    metric = params.get("metric") or "Value"
    if not isinstance(metric, str):
        raise ValueError("Metric must be a column name.")
    if isinstance(data, dict):
        if not params.get("metric") and len(data) == 1:
            metric = next(iter(data))
        if metric not in data:
            raise ValueError("Choose a metric present in the time series.")
        data = data[metric]
        params = dict(params, series=data)
    if not isinstance(data, list) or not data:
        raise Insufficient("No dated series. Select a numeric measure and an unambiguous date field.")
    n = len(data)
    cfg = _settings(params, n)
    if deadline is None:
        deadline = time.monotonic() + cfg["training_budget_seconds"]

    def budget():
        if time.monotonic() > deadline:
            raise Rejected("Training budget exhausted. No late projection was published.")

    observed = _series(params, cfg)
    if row_count:
        verify_row_counts(observed, params.get("series_lineage"))
        if params.get("stock_on_hand") not in (None, ""):
            raise ValueError("A physical row count does not establish stock demand. Choose a demand measure.")
        cfg.update(metric_type="physical_row_count", minimum="0")
    values = [D(row["value"]) for row in observed]
    test_at = n - cfg["backtest_windows"]
    calibrate_at = test_at - cfg["calibration_windows"]
    select_at = calibrate_at - cfg["selection_windows"]
    earliest = values[max(0, select_at - cfg["training_window"]):select_at]
    admitted, skipped = candidates(earliest, cfg)
    model = cfg["model"]
    if "naive" not in admitted:
        raise Rejected("A naive comparison is mandatory. Restore the baseline to run validation.")
    if model not in ("auto", "ensemble") and model not in admitted:
        raise Insufficient(model + " unavailable. " + skipped[model])
    warnings = list(params.get("warnings", []))
    if not all(isinstance(v, str) for v in warnings):
        raise ValueError("Warnings must be text.")
    sources = params.get("sources", [])
    if not isinstance(sources, list) or not all(isinstance(s, dict) for s in sources):
        raise ValueError("Malformed source metadata.")
    scope = {k: params.get(k) for k in ("filters", "unit", "company", "branch", "scope_id", "date_column", "source")}
    if scope["source"] is not None:
        scope["source"] = str(scope["source"])
    scope.update(metric=metric, frequency=cfg["frequency"])
    if row_count:
        scope.update(metric_type=cfg["metric_type"])
        warnings.append("Workload counts selected physical rows per period. Forecast means may be "
                        "fractional. Estimates, ranges and simulated counts have a zero floor.")
    series_sha256 = digest(observed)
    trials, losses = [], {}
    for name in admitted:
        if model not in ("auto", "ensemble", name, "naive"):
            continue
        forecasts = []
        try:
            for origin in range(select_at, calibrate_at):
                budget()
                forecasts.append(_estimate(values, origin, [name], cfg)[0])
        except Rejected:
            raise
        except (ValueError, ArithmeticError, ImportError) as exc:
            if model == name or name == "naive":
                raise Rejected(f"{name} could not complete its evaluation.") from exc
            skipped[name] = "Failed training or evaluation"
            continue
        errors = [known - estimate for known, estimate in zip(values[select_at:calibrate_at], forecasts)]
        # Selection uses unrounded total losses on a common population. Division
        # and the square root are monotone and applied only for presentation.
        losses[name] = sum(map(abs, errors)) if cfg["error_metric"] == "mae" else sum(e * e for e in errors)
        trials.append({"model": name, "selection_loss_sum": format(losses[name], "f"), "family": MODELS[name][2], "version": 1, **score(errors),
                       "trial_sha256": digest([name, cfg, observed[:calibrate_at], [str(p) for p in forecasts]])})
    trials.sort(key=lambda trial: losses[trial["model"]])
    if model == "ensemble":
        selected = [row["model"] for row in trials[:3]]
        if len(selected) < 2:
            raise Insufficient("An ensemble needs two eligible, evaluated models.")
    elif model == "auto":
        selected = [trials[0]["model"]]
    else:
        selected = [model]
    # The model is now locked. No selection decision reads calibration or test outcomes.
    calibration_by_lead, tests = defaultdict(list), defaultdict(list)
    for origin in range(calibrate_at, n):
        budget()
        # Even multi-step calibration may not see a single test target.
        end = test_at if origin < test_at else n
        predictions = _estimate(values, origin, selected, cfg, min(cfg["horizon"], end - origin))
        for lead, prediction in enumerate(predictions, 1):
            target = origin + lead - 1
            if origin < test_at:
                calibration_by_lead[lead].append(values[target] - prediction)
            else:
                tests[lead].append({"trained_through": observed[origin - 1]["date"],
                                    "date": observed[target]["date"], "prediction": format(prediction, "f"),
                                    "actual": observed[target]["value"], "baseline": observed[origin - 1]["value"]})
    calibration = calibration_by_lead[1]
    widths = {}
    for lead, residuals in calibration_by_lead.items():
        rank = int((D(cfg["confidence"]) * (len(residuals) + 1)).to_integral_value(rounding=ROUND_CEILING))
        if rank <= len(residuals):
            widths[lead] = sorted(map(abs, residuals))[rank - 1]
    width = widths.get(1, max(map(abs, calibration)))

    def half_width(lead):
        if lead in widths:
            return widths[lead]
        return width * D(lead).sqrt()

    def bounds(point, radius):
        low = point - radius
        if row_count:
            low = max(D(0), low)
        return display(low, cfg["places"]), display(point + radius, cfg["places"])

    lead_scores = []
    for lead, rows in tests.items():
        residuals = [D(row["actual"]) - D(row["prediction"]) for row in rows]
        baseline = [D(row["actual"]) - D(row["baseline"]) for row in rows]
        radius = half_width(lead)
        if row_count:
            # Report coverage for the same rounded, constrained bounds a reader sees.
            limits = [bounds(D(row["prediction"]), radius) for row in rows]
            covered = sum(D(low) <= D(row["actual"]) <= D(high)
                          for row, (low, high) in zip(rows, limits))
        else:
            covered = sum(abs(e) <= radius for e in residuals)
        evaluation = {"lead": lead, **score(residuals), "baseline": score(baseline),
                      "covered": covered, "empirical_radius": lead in widths,
                      "calibration_count": len(calibration_by_lead.get(lead, [])),
                      "holdout_coverage": display(D(covered) / len(rows))}
        verify_scores(observed, rows, evaluation, lead=lead)
        verify_scores(observed, rows, evaluation["baseline"], lead=lead, predictor="baseline")
        lead_scores.append(evaluation)
    errors = [D(row["actual"]) - D(row["prediction"]) for row in tests[1]]
    baseline_errors = [D(row["actual"]) - D(row["baseline"]) for row in tests[1]]
    backtest = {**lead_scores[0], "folds": tests[1], "by_lead": lead_scores}
    if params.get("max_mae") not in (None, ""):
        threshold = number(params["max_mae"])
        if threshold < 0:
            raise ValueError("The maximum accepted MAE cannot be negative.")
        cfg["max_mae"] = str(threshold)
        if sum(map(abs, errors)) > threshold * len(errors):
            raise Rejected(f"Holdout MAE {backtest['mae']} exceeds the configured tolerance.")
    if sum(map(abs, errors)) > sum(map(abs, baseline_errors)):
        warnings.append("The selected method underperformed the naive baseline on the final holdout.")
    if 1 not in widths:
        warnings.append("Insufficient calibration for the requested level. One-step bounds use the largest observed error.")
    if not width:
        warnings.append("One-step calibration errors were zero. Identical bounds do not guarantee future certainty.")
    interval = {"method": "Lead-specific empirical errors where available, else one-step radius scaled by square root of lead.",
                "confidence_requested": cfg["confidence"], "sample_count": len(calibration),
                "rank_available": 1 in widths, "one_step_radius": display(width, 24),
                "empirical_through": max(widths, default=0), "tested_through": max(tests),
                "holdout_coverage": backtest["holdout_coverage"]}
    warnings.append(f"Tested up to {max(tests)} periods ahead. Longer ranges are exploratory. Coverage is not guaranteed.")
    if len(widths) < cfg["horizon"]:
        warnings.append(f"Leads beyond {len(widths)} use an approximate range, not a calibrated prediction interval.")
    if cfg["horizon"] > n:
        warnings.append("The forecast exceeds the entire history. Treat it as extrapolation.")
    if params.get("source"):
        warnings.append("Aggregates assume comparable complete periods. Check the first and last periods.")
    diagnostics = _diagnostics(values, observed, cfg)
    if diagnostics.get("page_hinkley", {}).get("change_dates"):
        warnings.append("Page-Hinkley detected a possible shift. Review the stability of the forecast.")
    budget()
    projected = _estimate(values, n, selected, cfg, cfg["horizon"])
    predictions = []
    limited = 0
    for i, point in enumerate(projected, 1):
        radius = half_width(i)
        if row_count and point < radius:
            limited += 1
        low, high = bounds(point, radius)
        predictions.append({"date": _shift(observed[0]["date"], cfg["frequency"], n - 1 + i),
                            "value": display(point, cfg["places"]), "lower": low, "upper": high})
    if row_count:
        interval["method"] += " Intersect displayed ranges with the nonnegative count domain."
        interval["lower_bounds_limited_to_zero"] = limited
    scenario, decisions = scenarios(params, predictions, calibration, cfg)
    if "inventory" in decisions and min(values) < 0:
        raise ValueError("Inventory simulation requires a nonnegative demand history.")
    label = selected[0] if len(selected) == 1 else "ensemble"
    result = {
        "status": "ok", "kind": "forecast", "metric": metric, "model": label, "members": selected,
        "mode": params.get("mode", "deterministic"), "frequency": cfg["frequency"], "settings": cfg,
        "observed": observed, "predictions": predictions, "scenario": scenario, "decisions": decisions,
        "summary": (f"{metric} · {label} · {cfg['horizon']} {cfg['frequency']} periods. "
                    f"Estimate for {predictions[-1]['date']} is {predictions[-1]['value']}. "
                    f"Holdout MAE {backtest['mae']} vs naive {backtest['baseline']['mae']}."),
        "interval": interval, "trials": trials, "skipped": skipped, "diagnostics": diagnostics,
        "backtest": backtest, "warnings": warnings, "sources": sources, "sources_sha256": digest(sources),
        "series_sha256": series_sha256, "scope_sha256": digest(scope),
        "series_lineage": params.get("series_lineage", []),
        "evaluation": {"selection_start": observed[select_at]["date"], "calibration_start": observed[calibrate_at]["date"],
                       "holdout_start": observed[test_at]["date"], "mae": backtest["mae"], "rmse": backtest["rmse"],
                       "naive_mae": backtest["baseline"]["mae"]},
        "verification": {"passed": True, "holdout_score": "independent rational recomputation", "units": "original measure",
                         "projection_rounding": "half_even", "rounding_places": cfg["places"],
                         "forecast_is_audit_evidence": False},
    }
    if row_count:
        result["verification"]["count_basis"] = "One unit per distinct selected source row reference."
        result["verification"]["units"] = "physical rows"
    _group_forecasts(params, result, deadline)
    if "previous_forecast" in params:
        if not cfg["learning_enabled"]:
            raise Rejected("Previous-outcome comparison is disabled by the learning preference.")
        result["outcome"] = check_previous(params["previous_forecast"], result)
    budget()
    result["receipt_sha256"] = receipt(result)
    if params.get("export_path"):
        result.update(export_workbook(result, params["export_path"], params.get("source")))
    return result


def forecast(params: dict) -> dict:
    """Forecast a UBAE source or a caller-provided list of dated decimal observations."""
    return _forecast(params, None)


def _forecast(params, analysis):
    """The worker passes verified analytics separately. Caller-supplied series stay signed."""
    try:
        if not isinstance(params, dict):
            raise ValueError("Forecast settings must be an object.")
        if analysis is None and "series" not in params and params.get("source"):
            from .analytics import analyze
            request = {k: v for k, v in params.items() if k != "export_path"}
            if "learning_enabled" in params:
                request["_learning"] = {**request.get("_learning", {}), "enabled": params["learning_enabled"],
                                        "disabled_algorithms": params.get("disabled_algorithms", [])}
            request["action"] = "forecast"
            analysis = analyze(request)
        row_count = False
        if analysis is not None:
            if analysis.get("verified") is not True or analysis.get("verification", {}).get("passed") is not True:
                raise Insufficient("Analysis must complete before forecasting.")
            row_count = analysis.get("metric_type") == "physical_row_count"
            params = {**params, **{k: analysis[k] for k in ("metric", "frequency", "series", "sources", "warnings", "series_lineage", "group_series")}}
        with localcontext() as ctx:
            ctx.prec = 256
            ctx.rounding = ROUND_HALF_EVEN
            return _execute(params, row_count=row_count)
    except Insufficient as exc:
        status, message = "insufficient_evidence", str(exc)
    except Rejected as exc:
        status, message = "rejected", str(exc)
    except (TypeError, KeyError, ValueError, OverflowError) as exc:
        status, message = "invalid", str(exc)
    except (ArithmeticError, OSError) as exc:
        status, message = "failed", f"Forecast or verified export failed ({type(exc).__name__})."
    return {"status": status, "summary": message, "warnings": [message], "predictions": [], "scenario": []}
