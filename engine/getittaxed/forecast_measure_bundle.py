"""Independent per-measure forecasts on a single checked business population.

A bundle never adds unlike measures or treats any estimate as audit evidence.
Each child reuses the ordinary source, calendar, fitting, interval and group
contracts. A failed measure is visible rather than replaced by the primary.
"""
from collections import Counter
from decimal import Decimal as D, localcontext
from fractions import Fraction
import json
import time

from .contracts import fingerprint
from .forecast_evidence import available_forecast_bytes, digest, export_workbook, receipt
from .forecast_measure_options import validate as validate_options, apply as apply_options


def _revalue(lineage, values, rolling):
    points, origins = [], []
    cumulative, exact = D(0), Fraction()
    for row in lineage:
        refs = row["evidence"]
        if len(set(refs)) != len(refs) or len(refs) != row["lines"] or any(ref not in values for ref in refs):
            raise ArithmeticError("Additional forecast lineage does not match the admitted rows.")
        amount = sum((values[ref] for ref in refs), D(0))
        independent = sum((Fraction(values[ref]) for ref in reversed(refs)), Fraction())
        cumulative += amount
        exact += independent
        if Fraction(amount) != independent or Fraction(cumulative) != exact:
            raise ArithmeticError("Additional forecast amount or running total disagrees.")
        points.append({"date": row["date"], "value": format(amount, "f")})
        origins.append({**row, "cumulative": None if rolling else format(cumulative, "f")})
    return points, origins


def source_analysis(analysis, metric):
    """Rebuild one source view from trusted, independently checked row values."""
    extra = analysis["additional_measures"]
    basis = extra.get("forecast_basis", {}).get(metric)
    totals = [r for r in extra["totals"] if r["metric"] == metric]
    if not isinstance(basis, dict) or len(totals) != 1:
        raise ArithmeticError("The additional forecast has no unique verified source basis.")
    total = totals[0]
    refs = analysis["overview"]["evidence"]
    if (len(refs) != len(set(refs)) or len(basis) != analysis["lines"] or set(basis) != set(refs)
            or total["lines"] != len(refs) or total["membership_sha256"] != fingerprint(sorted(refs))):
        raise ArithmeticError("Additional forecast row population does not reconcile.")
    with localcontext() as ctx:
        ctx.prec = 2400
        values = {key: D(value) for key, value in basis.items()}
        if any(not value.is_finite() for value in values.values()):
            raise ArithmeticError("A forecast measure is not finite.")
        grand = sum(values.values(), D(0))
        if Fraction(grand) != sum(map(Fraction, values.values())) or Fraction(grand) != Fraction(total["value"]):
            raise ArithmeticError("Additional forecast measure total disagrees.")
        events = analysis.get("time_evidence", [])
        if events:
            if len(events) != len(values) or {row["ref"] for row in events} != set(values):
                raise ArithmeticError("Additional forecast event identities disagree.")
        indexed = {row["ref"]: row for row in events}
        rolling = analysis.get("frequency") == "rolling"
        points, origins = _revalue(analysis["series_lineage"], values, rolling)
        declared = [r for r in extra["series"] if r["metric"] == metric]
        if len(declared) != len(points):
            raise ArithmeticError("Additional forecast history is incomplete.")
        for row, point, origin in zip(declared, points, origins, strict=True):
            if (row["date"] != point["date"] or Fraction(row["value"]) != Fraction(point["value"])
                    or row["lines"] != origin["lines"]
                    or row["membership_sha256"] != fingerprint(sorted(origin["evidence"]))):
                raise ArithmeticError("Additional forecast history failed independent reconciliation.")
        if origins and not rolling:
            if Counter(ref for row in origins for ref in row["evidence"]) != Counter(values.keys()):
                raise ArithmeticError("Additional forecast history lost source rows.")
        groups = []
        for original in analysis["group_series"]:
            dimension = original["dimension"]
            identity = None if original["missing_group"] else original["group"]
            for row in original["series_lineage"]:
                if any(indexed[ref]["groups"].get(dimension) != identity
                       or dimension not in indexed[ref]["groups"] for ref in row["evidence"]):
                    raise ArithmeticError("Additional forecast grouping disagrees with source events.")
            group_points, group_origins = _revalue(original["series_lineage"], values, rolling)
            groups.append({**original, "series": group_points, "series_lineage": group_origins})
        result = {k: analysis[k] for k in ("verified", "verification", "lines", "overview",
                    "frequency", "calendar", "temporal_profile", "sources", "warnings", "policy")
                  if k in analysis}
        result.update(metric=metric, metric_type="field", total=total["value"], series=points,
                      series_lineage=origins, group_series=groups,
                      time_evidence=[{**row, "value": basis[row["ref"]]} for row in events])
        result["warnings"] = [*result["warnings"],
            "Independent forecast of a different measure on the same checked rows. No cross-measure totals."]
        return result, total["unit_basis"], fingerprint(basis)


def _bytes(value):
    # A conservative estimate of retained Python objects and serialization.
    return 4 * sum(len(part.encode("utf-8")) for part in
                   json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":")).iterencode(value))


def _coverage(report):
    if report["status"] != "ok":
        return "unavailable"
    resolutions = report.get("multiresolution", {})
    if resolutions.get("skipped") or any(
            row.get("status") != "ok" for entry in resolutions.get("results", [report])
            for row in entry.get("groups", [])):
        return "partial"
    return "complete"


def _not_run(metric, reason):
    return {"metric": metric, "status": "rejected", "summary": reason, "predictions": [], "scenario": []}


def run(params, analysis, single, *, deadline=None):
    """Fit independent measures sequentially within a shared time/memory budget."""
    from .forecast import _int
    names = analysis["additional_metrics"]
    if not isinstance(names, list) or not 1 <= len(names) <= 8 or len(set(names)) != len(names):
        raise ValueError("Choose distinct additional forecast measures.")
    primary = analysis["metric"]
    overrides = validate_options(params.get("measure_forecast_options", {}), names, analysis["frequency"])
    if primary in names:
        raise ValueError("A forecast measure must not be repeated.")
    limit = _int(params, "training_budget_seconds", 120, 1, 86400)
    own_deadline = time.monotonic() + limit
    deadline = min(deadline, own_deadline) if deadline is not None else own_deadline
    memory = available_forecast_bytes(_int(params, "max_memory_mb", 256, 1, 2**31 - 1))
    # Account for the new retained evidence, not just individual model fits.
    memory -= _bytes(analysis["additional_measures"].get("forecast_basis", {}))
    if memory < 1024**2:
        raise ValueError("The additional measure evidence exceeds the shared forecast memory budget.")
    base = {k: v for k, v in params.items() if k not in ("export_path", "additional_metrics", "_intent_fields", "measure_forecast_options")}
    base["max_memory_mb"] = memory // 1024**2
    previous = base.get("previous_forecast")
    past = {}
    if previous is not None:
        if not isinstance(previous, dict) or previous.get("receipt_sha256") != receipt(previous):
            raise ValueError("Previous forecast commitment mismatch.")
        past = {entry["metric"]: entry["report"] for entry in
                previous.get("measure_forecasts", {}).get("results", [])
                if entry["status"] == "ok" and "report" in entry}
    # Validate all additional populations before accepting even the primary.
    # Rebuild on demand rather than retaining a second full analysis per field.
    for name in names:
        if time.monotonic() >= deadline:
            raise ValueError("The shared training budget expired before measure evidence could be checked.")
        source_analysis(analysis, name)
    main = single(base, analysis, allow_bundle=False, deadline=deadline)
    if main["status"] == "ok" and main.get("receipt_sha256") != receipt(main):
        raise ArithmeticError("The primary forecast receipt disagrees.")
    memory -= _bytes(main)
    results = []
    for name in names:
        child, units, commitment = source_analysis(analysis, name)
        if time.monotonic() >= deadline or memory < 1024**2:
            report = _not_run(name, "The shared training or retained-report budget was exhausted.")
        else:
            # Monetary error thresholds, stock decisions and other unit-bound
            # scenario controls belong to the primary measure only.
            options = {k: v for k, v in base.items() if k not in ("previous_forecast", "risk_threshold",
                       "stock_on_hand", "profit_scenario", "scenario_pct", "max_mae", "unit")}
            options.update(metric=name, max_memory_mb=memory // 1024**2,
                           scope_id=digest([base.get("scope_id"), "additional-measure", name]))
            options = apply_options(options, overrides.get(name, {}))
            if name in past:
                options["previous_forecast"] = past[name]
            report = single(options, child, allow_bundle=False, deadline=deadline)
        if report["status"] == "ok":
            if report.get("receipt_sha256") != receipt(report) or report["metric"] != name:
                raise ArithmeticError("An additional forecast receipt disagrees.")
            report["verification"] = {**report["verification"], "measure_source_sha256": commitment,
                                      "common_population_sha256": fingerprint(sorted(analysis["overview"]["evidence"])),
                                      "unit_basis": units}
            report["receipt_sha256"] = receipt(report)
            retained = _bytes(report)
            if retained > memory:
                report = _not_run(name, "The independently fitted report exceeds the retained-report budget.")
            else:
                memory -= retained
        results.append({"metric": name, "unit_basis": units, "status": report["status"],
                        "coverage": _coverage(report), "summary": report["summary"], "report": report,
                        "requested_options": overrides.get(name, {})})
        del child
    count = int(main["status"] == "ok") + sum(row["status"] == "ok" for row in results)
    complete = (_coverage(main) == "complete" and all(row["coverage"] == "complete" for row in results))
    bundle = {"requested": [primary, *names], "primary": primary, "primary_status": main["status"],
              "primary_coverage": _coverage(main), "successful": count,
              "status": "complete" if complete else "partial" if count else "unavailable",
              "results": results, "population_sha256": fingerprint(sorted(analysis["overview"]["evidence"])),
              "method": "Independent forecasts; common source membership; shared resource budget; no combined units. "
                        "Shared unit-specific decision assumptions apply only to the primary measure; explicit additional choices apply to their own measure."}
    main["measure_forecasts"] = bundle
    main["summary"] += f" {count} of {len(names)+1} measures fitted. Bundle {bundle['status']}."
    if main["status"] == "ok":
        main["receipt_sha256"] = receipt(main)
        if params.get("export_path"):
            main.update(export_workbook(main, params["export_path"], params.get("source")))
    elif params.get("export_path"):
        main["warnings"].append("No combined workbook was published because the primary forecast did not verify.")
    return main
