"""Chronological forecasting for regular, observed business series.

Selection, interval calibration and the final reported test occupy disjoint
periods. Models only receive the prefix ending immediately before each target.
Predictions are estimates and never enter the audit evidence population.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
import time
from datetime import datetime
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_EVEN, localcontext

from .forecast_calendar import MAX_PERIODS, automatic_horizon, calendar_for, frequency
from .forecast_history import (Insufficient, check_group_periods, check_period_overlap,
                               diagnostics as _diagnostics, labels, rolling_input, series)
from .forecast_decisions import scenarios
from .forecast_evidence import (available_forecast_bytes, check_previous, digest, display, export_workbook,
                                number, receipt, rounded, score, verify_row_counts, verify_scores)
from .forecast_models import MODELS, candidates
from .forecast_quality import POLICIES, relative_scores, gate as quality_gate
from .forecast_selection import evaluate as selection_evaluate, selected_leads


class Rejected(ValueError):
    """The configured acceptance or resource policy does not allow publication."""


def _int(params, field, default, minimum, maximum):
    value = params.get(field, default)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{field} must be a whole number from {minimum} to {maximum}.")
    return value


def _settings(params, calendar, stamps, lead_offset):
    n = len(stamps)
    params = {k: v for k, v in params.items() if not
              (k in {"season_length", "training_window", "backtest_windows"} and type(v) is int and v == 0)}
    frequency = calendar.frequency
    confidence = number(params.get("confidence", "0.9"))
    if not 0 < confidence < 1:
        raise ValueError("Confidence must lie strictly between zero and one.")
    model = params.get("model", "auto")
    if model not in ("auto", "ensemble", *MODELS):
        raise ValueError("Unknown model. Choose auto, ensemble or " + ", ".join(MODELS) + ".")
    criterion = params.get("error_metric", "mae")
    if criterion not in ("mae", "rmse"):
        raise ValueError("Choose mae or rmse for model selection.")
    quality_policy = params.get("forecast_baseline_policy", "report")
    if quality_policy not in POLICIES:
        raise ValueError("Choose a supported forecast baseline policy.")
    ml = params.get("learning_enabled", True)
    disabled = params.get("disabled_algorithms", [])
    if type(ml) is not bool or not isinstance(disabled, list) or not all(isinstance(s, str) for s in disabled):
        raise ValueError("Invalid learning preference.")
    memory = _int(params, "max_memory_mb", 256, 1, 2**31 - 1)
    horizon = _int(params, "horizon", 0, 0, MAX_PERIODS)
    if not horizon:
        if lead_offset:
            stamps = [*stamps[:-1], calendar.shift(stamps[-1], lead_offset)]
        horizon = automatic_horizon(calendar, stamps)
    if n * 2048 + (horizon + lead_offset) * 3072 > available_forecast_bytes(memory):
        raise Rejected("Forecast exceeds the estimated memory budget. Shorten the range or raise max_memory_mb.")
    default_test = min(12, max(2, n // 8))
    test = _int(params, "backtest_windows", default_test, 2, 256)
    calibration = _int(params, "calibration_windows", min(24, max(2, n // 5)), 2, 256)
    selection = _int(params, "selection_windows", min(12, max(2, n // 5)), 2, 256)
    # Each stage must start forecasting after all targets of the preceding
    # stage are known, including selection and calibration targets.
    required = test + calibration + selection + 3 * lead_offset + 4
    if n < required:
        raise Insufficient(f"Need at least {required} consecutive observations "
                           "for training, model selection, interval calibration and independent evaluation.")
    requested_leads = _int(params, "forecast_selection_leads", 0, 0, 256)
    lead_count = selected_leads(requested_leads, horizon, selection)
    if n * 2048 + (horizon + lead_offset) * 3072 + selection * lead_count * 640 > available_forecast_bytes(memory):
        raise Rejected("Model selection lead population exceeds the estimated memory budget.")
    return {"frequency": frequency, "horizon": horizon, "confidence": str(confidence),
            "forecast_selection_leads": requested_leads, "selection_leads": lead_count,
            "model": model, "error_metric": criterion, "learning_enabled": ml,
            "forecast_baseline_policy": quality_policy,
            "forecast_min_coverage_pct": _int(params, "forecast_min_coverage_pct", 0, 0, 100),
            "forecast_lag_count": _int(params, "forecast_lag_count", 3, 1, 12),
            "forecast_neighbors": _int(params, "forecast_neighbors", 5, 1, 32),
            "forecast_ridge_pct": _int(params, "forecast_ridge_pct", 5, 1, 100),
            "disabled_algorithms": sorted(disabled), "max_memory_mb": memory,
            "season_length": _int(params, "season_length", calendar.season, 0, MAX_PERIODS),
            "training_window": _int(params, "training_window", n, 4, MAX_PERIODS),
            "moving_window": _int(params, "moving_window", 3, 1, MAX_PERIODS),
            "ml_window": _int(params, "ml_window", 256, 4, 8192),
            "epochs": _int(params, "epochs", 5, 1, 100),
            "seed": _int(params, "seed", 17, 0, 2**32 - 1),
            "simulations": _int(params, "simulations", 1000, 1, 100000),
            "places": _int(params, "places", 6, 0, 24),
            "training_budget_seconds": _int(params, "training_budget_seconds", 120, 1, 86400),
            "selection_windows": selection, "calibration_windows": calibration, "backtest_windows": test}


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
    if groups and cost > available_forecast_bytes(cfg["max_memory_mb"]):
        raise Rejected("Group forecasts exceed the estimated memory budget. Choose a narrower dimension or raise it.")
    # Scenarios, policy targets and prior aggregates belong only to the overall series.
    common = {k: v for k, v in params.items() if k not in (
        "group_series", "export_path", "previous_forecast", "risk_threshold", "stock_on_hand",
        "profit_scenario", "scenario_pct", "warnings", "max_mae", "sources")}
    common.update(calendar=result["calendar"], horizon=cfg["horizon"])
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
                if child.get("incomplete_period"):
                    raise Insufficient("The group lacks one or more source periods inside a combined total.")
                if not child["series"] or max(v["date"] for v in child["series"]) != result["observed"][-1]["date"]:
                    raise Insufficient("The group has no observations in the last selected period.")
                run = _execute(dict(common, series=child["series"], series_lineage=child.get("series_lineage", []),
                                    scope_id=digest([result["scope_sha256"], dimension, group])), deadline,
                               row_count=cfg.get("metric_type") == "physical_row_count",
                               lead_offset=cfg.get("lead_offset", 0))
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


def _execute(params, deadline=None, *, row_count=False, lead_offset=0):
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
    stamps = labels(data)
    calendar = calendar_for(params.get("calendar", params), stamps)
    if calendar.months and calendar.month_ends:
        calendar.settings["label_position"] = "month_end"
    if not calendar.timed and isinstance(stamps[0], datetime):
        stamps = [s.date() for s in stamps]
    if type(lead_offset) is not int or lead_offset not in (0, 1):
        raise ValueError("At most one trailing partial period may be withheld.")
    first_lead = lead_offset + 1
    cfg = _settings(params, calendar, stamps, lead_offset)
    if lead_offset:
        cfg["lead_offset"] = lead_offset
        if params.get("stock_on_hand") not in (None, ""):
            raise Insufficient("The intervening period's stock movements are unknown. Supply a complete history.")
    if deadline is None:
        deadline = time.monotonic() + cfg["training_budget_seconds"]

    def budget():
        if time.monotonic() > deadline:
            raise Rejected("Training budget exhausted. No late projection was published.")

    observed = series(data, stamps, calendar, cfg["horizon"] + lead_offset)
    first = min(stamps)
    if row_count:
        verify_row_counts(observed, params.get("series_lineage"), calendar.rolling_days)
        if params.get("stock_on_hand") not in (None, ""):
            raise ValueError("A physical row count does not establish stock demand. Choose a demand measure.")
        cfg.update(metric_type="physical_row_count", minimum="0")
    values = [D(row["value"]) for row in observed]
    test_at = n - cfg["backtest_windows"]
    calibration_end = test_at - lead_offset
    calibrate_at = calibration_end - cfg["calibration_windows"]
    selection_end = calibrate_at - lead_offset
    select_at = selection_end - cfg["selection_windows"]
    start = select_at - lead_offset
    earliest = values[max(0, start - cfg["training_window"]):start]
    admitted, skipped = candidates(earliest, cfg)
    model = cfg["model"]
    if "naive" not in admitted:
        raise Rejected("A naive comparison is mandatory. Restore the baseline to run validation.")
    if model not in ("auto", "ensemble") and model not in admitted:
        raise Insufficient(model + " unavailable. " + skipped[model])
    warnings = list(params.get("warnings", []))
    if lead_offset:
        warnings.append("Skipped the final incomplete period. Selection, calibration and holdout begin at lead two. "
                        "A one-period gap between target sets keeps future outcomes out of each stage.")
    if not all(isinstance(v, str) for v in warnings):
        raise ValueError("Warnings must be text.")
    sources = params.get("sources", [])
    if not isinstance(sources, list) or not all(isinstance(s, dict) for s in sources):
        raise ValueError("Malformed source metadata.")
    scope = {k: params.get(k) for k in ("filters", "unit", "company", "branch", "scope_id", "date_column", "source")}
    if scope["source"] is not None:
        scope["source"] = str(scope["source"])
    scope.update(metric=metric, frequency=cfg["frequency"])
    if params.get("accounting_sign", "reject") != "reject":
        scope["accounting_sign"] = cfg["accounting_sign"] = params["accounting_sign"]
    if set(calendar.settings) != {"frequency"}:
        scope["calendar_sha256"] = cfg["calendar_sha256"] = digest(calendar.settings)
    if calendar.rolling_days:
        warnings.append(f"Trailing totals cover {calendar.rolling_days} open days ending on each label. "
                        "Overlapping windows share observations and errors can be correlated.")
    if calendar.boundaries:
        warnings.append("Explicit intervals can differ in duration. Estimates are totals per period without rate adjustment.")
    if params.get("horizon", 0) == 0:
        warnings.append(f"Recommended {cfg['horizon']} periods using observed length, season and calendar limits.")
    if row_count:
        scope.update(metric_type=cfg["metric_type"])
        warnings.append("Workload counts selected physical rows per period. Forecast means may be "
                        "fractional. Estimates, ranges and simulated counts have a zero floor.")
    series_sha256 = digest(observed)
    trials, losses = [], {}
    for name in admitted:
        if model not in ("auto", "ensemble", name, "naive"):
            continue
        try:
            selection = selection_evaluate(observed, start, selection_end, lead_offset, cfg["selection_leads"],
                lambda origin, count: _estimate(values, origin, [name], cfg, count), budget)
        except Rejected:
            raise
        except (ValueError, ArithmeticError, ImportError) as exc:
            if model == name or name == "naive":
                raise Rejected(f"{name} could not complete its evaluation.") from exc
            skipped[name] = "Failed training or evaluation"
            continue
        # Every candidate receives the same triangular population; longer
        # leads have fewer observed targets. Compare exact pooled losses.
        losses[name] = selection["absolute_loss" if cfg["error_metric"] == "mae" else "squared_loss"]
        trials.append({"model": name, "selection_loss_sum": format(losses[name], "f"), "family": MODELS[name][2], "version": 2,
                       **selection["scores"], "origins": selection["origins"], "by_lead": selection["by_lead"],
                       "selection_population_sha256": selection["population_sha256"],
                       "trial_sha256": digest([name, cfg, observed[:selection_end], selection["by_lead"], selection["population_sha256"]])})
    if len({trial["selection_population_sha256"] for trial in trials}) != 1:
        raise ArithmeticError("Model candidates were evaluated on different populations.")
    trials.sort(key=lambda trial: losses[trial["model"]])
    warnings.append(f"Selection compared {cfg['selection_leads']} displayed lead(s) on a shared chronological population. "
                    "Longer leads have fewer observed validation targets; no holdout outcomes enter selection.")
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
    for first_target in range(calibrate_at, n):
        if calibration_end <= first_target < test_at:
            continue
        budget()
        # Even multi-step calibration may not see a single test target.
        origin = first_target - lead_offset
        end = calibration_end if first_target < test_at else n
        steps = min(cfg["horizon"], end - first_target) + lead_offset
        predictions = _estimate(values, origin, selected, cfg, steps)
        for lead, prediction in enumerate(predictions[lead_offset:], first_lead):
            target = origin + lead - 1
            if first_target < test_at:
                calibration_by_lead[lead].append(values[target] - prediction)
            else:
                tests[lead].append({"trained_through": observed[origin - 1]["date"],
                                    "date": observed[target]["date"], "prediction": format(prediction, "f"),
                                    "actual": observed[target]["value"], "baseline": observed[origin - 1]["value"]})
    calibration = calibration_by_lead[first_lead]
    widths = {}
    for lead, residuals in calibration_by_lead.items():
        rank = int((D(cfg["confidence"]) * (len(residuals) + 1)).to_integral_value(rounding=ROUND_CEILING))
        if rank <= len(residuals):
            widths[lead] = sorted(map(abs, residuals))[rank - 1]
    width = widths.get(first_lead, max(map(abs, calibration)))

    def half_width(lead):
        if lead in widths:
            return widths[lead]
        return width * (D(lead) / first_lead).sqrt()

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
        # Replay the same published endpoints for signed amounts and counts.
        # A rounded bound can exclude a precise actual inside the raw radius.
        limits = [bounds(D(row["prediction"]), radius) for row in rows]
        covered = sum(D(low) <= D(row["actual"]) <= D(high)
                      for row, (low, high) in zip(rows, limits))
        evaluation = {"lead": lead, **score(residuals), "baseline": score(baseline),
                      "covered": covered, "empirical_radius": lead in widths,
                      "calibration_count": len(calibration_by_lead.get(lead, [])),
                      "holdout_coverage": display(D(covered) / len(rows))}
        verify_scores(observed, rows, evaluation, lead=lead)
        verify_scores(observed, rows, evaluation["baseline"], lead=lead, predictor="baseline")
        evaluation.update(relative_scores(rows))
        lead_scores.append(evaluation)
    folds = tests[first_lead]
    errors = [D(row["actual"]) - D(row["prediction"]) for row in folds]
    baseline_errors = [D(row["actual"]) - D(row["baseline"]) for row in folds]
    backtest = {**lead_scores[0], "folds": folds, "by_lead": lead_scores}
    if reason := quality_gate(folds, backtest, cfg):
        raise Rejected(reason)
    if params.get("max_mae") not in (None, ""):
        threshold = number(params["max_mae"])
        if threshold < 0:
            raise ValueError("The maximum accepted MAE cannot be negative.")
        cfg["max_mae"] = str(threshold)
        if sum(map(abs, errors)) > threshold * len(errors):
            raise Rejected(f"Holdout MAE {backtest['mae']} exceeds the configured tolerance.")
    if sum(map(abs, errors)) > sum(map(abs, baseline_errors)):
        warnings.append("The selected method underperformed the naive baseline on the final holdout.")
    if first_lead not in widths:
        warnings.append(f"Insufficient calibration for the requested level. Lead {first_lead} uses its largest observed error.")
    if not width:
        warnings.append(f"Lead {first_lead} calibration errors were zero. Identical bounds do not guarantee future certainty.")
    interval = {"method": "Lead-specific empirical errors where available, else one-step radius scaled by square root of lead.",
                "confidence_requested": cfg["confidence"], "sample_count": len(calibration),
                "rank_available": first_lead in widths, "one_step_radius": display(width, 24),
                "empirical_through": max(widths, default=0), "tested_through": max(tests),
                "holdout_coverage": backtest["holdout_coverage"]}
    if lead_offset:
        interval.update(first_lead=first_lead, first_lead_radius=interval.pop("one_step_radius"),
                        method="Empirical errors by lead where available, else lead-two radius scaled by sqrt(lead/2).")
    warnings.append(f"Tested up to {max(tests)} periods ahead. Longer ranges are exploratory. Coverage is not guaranteed.")
    if len(widths) < cfg["horizon"]:
        warnings.append(f"Leads beyond {max(widths, default=lead_offset)} use approximate ranges. Coverage is uncertain.")
    if cfg["horizon"] > n:
        warnings.append("The forecast exceeds the entire history. Treat it as extrapolation.")
    if params.get("source"):
        warnings.append("Aggregates assume comparable complete periods. Check the first and last periods.")
    diagnostics = _diagnostics(values, observed, cfg)
    if diagnostics.get("page_hinkley", {}).get("change_dates"):
        warnings.append("Page-Hinkley detected a possible shift. Review the stability of the forecast.")
    budget()
    projected = _estimate(values, n, selected, cfg, cfg["horizon"] + lead_offset)
    predictions = []
    limited = 0
    for i, point in enumerate(projected[lead_offset:], first_lead):
        radius = half_width(i)
        if row_count and point < radius:
            limited += 1
        low, high = bounds(point, radius)
        predictions.append({"date": calendar.shift(first, n - 1 + i).isoformat(),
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
        "calendar": calendar.settings,
        "summary": (f"{metric} · {label} · {cfg['horizon']} {cfg['frequency']} periods. "
                    f"Estimate for {predictions[-1]['date']} is {predictions[-1]['value']}. "
                    f"Holdout MAE {backtest['mae']} vs naive {backtest['baseline']['mae']}."),
        "interval": interval, "trials": trials, "skipped": skipped, "diagnostics": diagnostics,
        "backtest": backtest, "warnings": warnings, "sources": sources, "sources_sha256": digest(sources),
        "quality": {"status": "accepted", "baseline_policy": cfg["forecast_baseline_policy"],
                    "minimum_coverage_pct": cfg["forecast_min_coverage_pct"],
                    "lead": first_lead, "baseline_comparison": backtest["baseline_comparison"],
                    "mae_skill_pct": backtest["mae_skill_pct"], "wape_pct": backtest["wape_pct"],
                    "basis": backtest["relative_error_basis"]},
        "series_sha256": series_sha256, "scope_sha256": digest(scope),
        "series_lineage": params.get("series_lineage", []),
        "evaluation": {"selection_start": observed[select_at]["date"], "selection_last_target": observed[selection_end-1]["date"],
                       "selection_leads": cfg["selection_leads"], "selection_pairs": trials[0]["windows"],
                       "calibration_start": observed[calibrate_at]["date"],
                       "holdout_start": observed[test_at]["date"], "mae": backtest["mae"], "rmse": backtest["rmse"],
                       "naive_mae": backtest["baseline"]["mae"]},
        "verification": {"passed": True, "holdout_score": "independent rational recomputation", "units": "original measure",
                         "projection_rounding": "half_even", "rounding_places": cfg["places"],
                         "forecast_is_audit_evidence": False},
    }
    if row_count:
        result["verification"]["count_basis"] = "One unit per distinct selected source row reference."
        result["verification"]["units"] = "physical rows"
    result["verification"]["calendar_sha256"] = digest(calendar.settings)
    if lead_offset:
        result["evaluation"].update(selection_end=observed[selection_end-1]["date"],
                                    calibration_end=observed[calibration_end-1]["date"],
                                    embargo_periods_per_stage=lead_offset, first_lead=first_lead)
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


def _forecast(params, analysis, *, allow_bundle=True, deadline=None):
    """The worker passes verified analytics separately. Caller-supplied series stay signed."""
    try:
        if not isinstance(params, dict):
            raise ValueError("Forecast settings must be an object.")
        params = {"frequency": "auto", "horizon": 0, **params}
        if analysis is None and "series" not in params and params.get("source"):
            from .analytics import analyze
            request = {k: v for k, v in params.items() if k != "export_path"}
            if "learning_enabled" in params:
                request["_learning"] = {**request.get("_learning", {}), "enabled": params["learning_enabled"],
                                        "disabled_algorithms": params.get("disabled_algorithms", [])}
            request["action"] = "forecast"
            analysis = analyze(request)
        if analysis is None and (params.get("additional_metrics") or params.get("measure_forecast_options")):
            raise ValueError("Additional forecasts require a verified source population and named additive measures.")
        if allow_bundle and "measure_forecast_options" in params and (not isinstance(params["measure_forecast_options"],dict)
                or (params["measure_forecast_options"] and not (analysis or {}).get("additional_metrics"))):
            raise ValueError("Separate forecast choices need named additional measures.")
        if allow_bundle and analysis is not None and analysis.get("additional_metrics"):
            if analysis.get("verified") is not True or analysis.get("verification", {}).get("passed") is not True:
                raise Insufficient("Analysis must complete before forecasting multiple measures.")
            from .forecast_measure_bundle import run as run_measures
            return run_measures(params, analysis, _forecast, deadline=deadline)
        row_count = False
        if analysis is not None:
            if analysis.get("verified") is not True or analysis.get("verification", {}).get("passed") is not True:
                raise Insufficient("Analysis must complete before forecasting.")
            check_period_overlap(analysis)
            temporal = analysis.get("temporal_profile", {})
            if temporal.get("incomplete_latest_window"):
                raise Insufficient("The last observed day has no complete trailing window. Supply consecutive open dates.")
            if temporal.get("incomplete_groups"):
                raise Insufficient("Incomplete group windows cannot reconcile to the selected history.")
            row_count = analysis.get("metric_type") == "physical_row_count"
            params = {**params, **{k: analysis[k] for k in ("metric", "frequency", "series", "sources", "warnings", "series_lineage", "group_series")}}
            if "calendar" in analysis:
                params["calendar"] = analysis["calendar"]
            # Use the actually bound restrictions, including exact question
            # filters, when building forecast scope and resolution inputs.
            policy = analysis.get("policy", {})
            params.update({k: policy[k] for k in ("filters", "start", "end") if k in policy and policy[k] is not None})
        evidence = (analysis or {}).get("accounting_evidence", [])
        if params.get("accounting_sign", "reject") != "reject" and not evidence:
            raise ValueError("A debit or credit convention requires original source amounts and indicators.")
        # Attach the independently checked input once even when many resolutions
        # are fitted. Never accept caller-supplied accounting evidence.
        signed_export = params.pop("export_path", None) if evidence else None
        with localcontext() as ctx:
            ctx.prec = 256
            ctx.rounding = ROUND_HALF_EVEN
            from .multiresolution import complete_source, requested, run
            if requested(params):
                report = run(params, analysis, _execute, deadline=deadline)
            else:
                lead_offset = 0
                if analysis is not None:
                    params, lead_offset = complete_source(params, analysis)
                    params = check_group_periods(params, analysis)
                elif "series" in params and frequency(params.get("frequency", "monthly")) == "rolling":
                    params = rolling_input(params)
                report = _execute(params, deadline, row_count=row_count, lead_offset=lead_offset)
            if evidence and report["status"] == "ok":
                report["verification"] = {**report["verification"], "accounting_evidence_sha256": digest(evidence)}
                report["receipt_sha256"] = receipt(report)
                if signed_export:
                    report.update(export_workbook(report, signed_export, params.get("source"), accounting=evidence))
            return report
    except Insufficient as exc:
        status, message = "insufficient_evidence", str(exc)
    except Rejected as exc:
        status, message = "rejected", str(exc)
    except (TypeError, KeyError, ValueError, OverflowError) as exc:
        status, message = "invalid", str(exc)
    except (ArithmeticError, OSError) as exc:
        status, message = "failed", f"Forecast or verified export failed ({type(exc).__name__})."
    return {"status": status, "summary": message, "warnings": [message], "predictions": [], "scenario": []}
