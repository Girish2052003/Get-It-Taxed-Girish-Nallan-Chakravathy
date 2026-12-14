"""Universal Business Analytics Engine, template-free and local.

Decimal strings carry all numeric measures. Reconciliation covers calculations
on the selected named records. It cannot certify that a chosen field is additive,
that a business dump contains every event, or that a target's scope is correct.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction
from statistics import median

from . import analytics_accounting
from .analytics_clock import ending_day
from .analytics_temporal import select_calendar, profile, evidence
from .analytics_relationships import evidence as relationship_evidence
from .analytics_windows import group_comparisons, verify_running
from .analytics_period_kpis import period_kpis
from .analytics_change_drivers import change_drivers
from .analytics_distribution import describe as describe_distribution
from .workspace_task_fields import bind_measure, bind_dimensions, validate as validate_field_plan
from .workspace_scope_intent import bind_scope
from .analytics_multi_measures import analyze_measures
from .analytics_transforms import unpivot, currency_conversion, pivot, ranked
from .analytics_input import (
    COUNT_METRIC, read_tables, combine, scope, resolve, normalize, decimal_value, verify_units, missing,
)
from .analytics_periods import (
    check_rolling_budget, verify_latest_window, comparison, periods, time_series, ratio, checked, text, total, frequency,
)


def _distinct(records, roles, role):
    key = roles.get(role)
    if not key:
        return None
    # Repeated invoice IDs in different branches do not mean one invoice.
    context = [roles[k] for k in ("company", "branch") if k in roles and k != role]
    if role in ("invoice", "occasion") and "customer" in roles:
        context.append(roles["customer"])
    keys = [*context, key]
    if any(missing(r.fields[k]) for r in records for k in keys):
        return None
    return len({tuple(r.fields[k] for k in keys) for r in records})


def _single_identity(records, roles, role):
    """A denominator tied to a single entity needs one complete scoped identity."""
    return _distinct(records, roles, role) == 1


def _repeat_invoices(records, roles, invoices, customers):
    if invoices is None or customers is None:
        return None
    # The same display label can represent one customer per company and branch.
    # Rebuild invoice sets by scoped customer, independently of _distinct.
    fields = [roles[k] for k in ("company", "branch", "customer") if k in roles]
    groups = defaultdict(set)
    for record in reversed(records):
        key = tuple(record.fields[k] for k in fields)
        groups[key].add(record.fields[roles["invoice"]])
    repeats = sum(len(ids) - 1 for ids in groups.values())
    if len(groups) != customers or repeats != invoices - customers:
        raise ArithmeticError("Customer-scoped invoice frequencies did not reconcile.")
    return repeats


def _sum_field(records, key, separator):
    if not key:
        return None
    values = [decimal_value(r.fields[key], separator) for r in records]
    if None in values:
        return None
    return checked(sum(values, Decimal(0)), sum(Fraction(v) for v in reversed(values)))


def _return_documents(records, base, separator):
    """Require a fact-level document on every return and no ambiguous markers."""
    roles = base.roles
    physical = base.info["columns"]
    measures = [roles[r] for r in ("returns", "return_qty") if r in roles and roles[r] in physical]
    document = roles["return_document"]
    if document not in physical or not measures:
        return None
    keys = [roles[k] for k in ("company", "branch", "customer") if k in roles] + [document]
    identities = set()
    by_scope = defaultdict(set)
    for row in records:
        values = [decimal_value(row.fields[c], separator) for c in measures]
        if None in values:
            return None
        if not any(values):
            if not missing(row.fields[document]):
                return None
            continue
        if any(missing(row.fields[c]) for c in keys):
            return None
        identities.add(tuple((type(row.fields[c]), row.fields[c]) for c in keys))
        scope = tuple((type(row.fields[c]), row.fields[c]) for c in keys[:-1])
        literal = row.fields[document]
        by_scope[scope].add((type(literal), literal))
    if len(identities) != sum(map(len, by_scope.values())):
        raise ArithmeticError("Return document counts disagree across business identities")
    return len(identities)


def _diagnostics(series, config):
    """Optional current-input AICL advice. Scores cannot change quantities."""
    if not config.get("enabled", True):
        return {"status": "disabled", "models": []}
    if len(series) < 3:
        return {"status": "insufficient_data", "models": []}
    from .intelligence.registry import AlgorithmRegistry
    from .diagnostic_parameters import ObservedControls
    from .contracts import fingerprint

    registry = AlgorithmRegistry()
    input_digest = fingerprint([[row["date"], str(row["value"])] for row in series])
    values = [row["value"] for row in series]
    choices = ["ewma", "cusum"]
    if len(series) >= 6:
        choices.append("isolation_forest")
    results = []
    for name in choices:
        if name in config.get("disabled_algorithms", []):
            continue
        model = registry.get(name)
        item = {"id": name, "implementation_version": model.spec.implementation_version,
                "backend": model.spec.backend, "input_sha256": input_digest,
                "observations": len(values), "fit_scope": "current_series", "parameters": {}}
        try:
            settings = ObservedControls(registry.execution_parameters(name, config))
            item["parameters"] = settings.observed
            payload = {"values": values} if name != "isolation_forest" else {"matrix": [[v] for v in values]}
            recommendation = model.run(payload, config=settings)
            scores = recommendation["scores"]
            item.update(status=recommendation["status"], kind=recommendation["score_kind"],
                        score_count=len(scores), scores_sha256=fingerprint(scores))
            if scores and len(scores) == len(series) and min(scores) != max(scores):
                largest = max(range(len(scores)), key=scores.__getitem__)
                item.update(review_date=series[largest]["date"], review_score=scores[largest])
        except (ValueError, ArithmeticError, TypeError):
            item.update(status="unavailable", reason="Review the numeric input and the selected algorithm limits.")
        item["receipt_sha256"] = fingerprint(item)
        results.append(item)
    return {"status": "advisory", "models": results,
            "note": "The strongest changes are investigation leads. Scores are not probabilities or financial amounts."}


def _achievement(records, dimension, roles, metric, params, places):
    if (params.get("currency_to") or analytics_accounting.policy(params) != "reject" or
            not dimension or dimension != roles.get("seller") or metric != roles.get("amount")
            or not roles.get("target") or any(params.get(k) for k in ("start", "end"))):
        return None, None
    if any(resolve_name != roles["seller"] for resolve_name in params.get("filters", {})):
        return None, None
    if not _single_identity(records, roles, "seller"):
        return None, None
    # The default target grain is one value per salesperson over the requested
    # dump. A supplied grain can disambiguate e.g. monthly versus annual goals.
    grain = params.get("target_grain", [])
    if not isinstance(grain, list) or not all(c in records[0].fields for c in grain):
        raise ValueError("target_grain must name additional key fields in the current data")
    goals = {}
    for r in records:
        key = tuple(r.fields[c] for c in grain)
        goal = decimal_value(r.fields[roles["target"]], params.get("decimal_separator", "."))
        if (goal is None or goal <= 0 or any(missing(v) for v in key)
                or key in goals and goals[key] != goal):
            return None, None
        goals[key] = goal
    target = checked(sum(goals.values()), sum(map(Fraction, goals.values())))
    return text(target), ratio(total(records), target, places)


def _retention(records, roles, windows, places):
    if not roles.get("customer"):
        return []
    keys = [roles[k] for k in ("company", "branch", "customer") if k in roles]
    if any(missing(r.fields[c]) for c in keys for r in records):
        return []
    results = []
    for name, a, b, c, d in windows:
        if name not in ("MoM", "YoY", "Custom"):
            continue
        current = {tuple(r.fields[k] for k in keys) for r in records if a <= r.when <= b}
        previous = {tuple(r.fields[k] for k in keys) for r in records if c <= r.when <= d}
        if current and previous:
            results.append({"period": name, "retained": len(current & previous), "new_to_window": len(current - previous),
                            "absent_from_window": len(previous - current), "previous": len(previous),
                            "retention_pct": ratio(len(current & previous), len(previous), places)})
    return results


def _facts(records, dimension, base, metric, params, places, grand, anchor, eligible, calendar_filtered):
    roles = base.roles
    value = total(records)
    separator = params.get("decimal_separator", ".")
    result = {"lines": len(records), "value": text(value), "contribution_pct": ratio(value, grand, places),
              "evidence": [r.ref for r in records],
              "lookup_evidence": sorted({key for r in records for key in r.links})}
    for role, name in (("invoice", "invoices"), ("customer", "customers"), ("area", "areas"),
                       ("product", "products"), ("occasion", "occasions"), ("transaction", "transactions")):
        result[name] = _distinct(records, roles, role)
    if params.get("weight_column"):
        key = resolve(base.info["columns"], params["weight_column"])
        weights = [decimal_value(r.fields[key], separator) for r in records]
        if any(w is None or w < 0 for w in weights):
            raise ValueError("Weights must be complete, numeric and nonnegative.")
        mass = checked(sum(weights), sum(map(Fraction, weights)))
        product = checked(sum(r.amount * w for r, w in zip(records, weights, strict=True)),
                          sum(Fraction(w)*Fraction(r.amount) for w, r in zip(weights, records, strict=True)))
        result.update(weight_column=key, weight_total=text(mass), weighted_sum=text(product),
                      weighted_mean=ratio(product, mass, places, 1))
    result["coverage_pct"] = None
    if eligible and "area" in roles:
        # A supplied universe of area labels is flat. Scoped area identities
        # can repeat a label across branches, so report both actual operands.
        labels = {r.fields[roles["area"]] for r in records}
        served = {v for v in labels if not missing(v)}
        if not served <= eligible:
            raise ValueError("Observed area missing from eligible_areas")
        result["coverage_eligible"] = len(eligible)
        result["coverage_served"] = len(served) if labels == served else None
        result["coverage_pct"] = ratio(result["coverage_served"], result["coverage_eligible"], places)
    day_known = anchor and not any(r.precision in ("year", "month") for r in records)
    active_days = len({r.when for r in records}) if day_known else None
    result.update(active_days=active_days, value_per_active_day=ratio(value, active_days, places, 1),
                  value_per_invoice=ratio(value, result["invoices"], places, 1),
                  invoices_per_customer=ratio(result["invoices"], result["customers"], places, 1))
    if dimension and dimension == roles.get("customer"):
        result["repeat_invoices"] = _repeat_invoices(records, roles, result["invoices"], result["customers"])
    if day_known:
        result["last_activity"] = max(r.when for r in records).isoformat()
        result["inactive_days"] = (anchor - max(r.when for r in records)).days
    mixed_units = "unit" in roles and (len({r.fields[roles["unit"]] for r in records}) > 1
                                      or missing(records[0].fields[roles["unit"]]))
    def field_sum(role):
        name = roles.get(role)
        if not name or name not in base.info["columns"]:
            return None  # never multiply a many-to-one lookup amount
        if mixed_units and role in ("quantity", "return_qty", "movement"):
            return None
        return _sum_field(records, name, separator)
    result["quantity"] = text(field_sum("quantity"))
    result["return_quantity"] = text(field_sum("return_qty"))
    result["stock_movement"] = text(field_sum("movement"))
    if "return_document" in roles:
        result["return_documents"] = _return_documents(records, base, separator)
    result["target"], result["achievement_pct"] = ((None, None) if calendar_filtered else
        _achievement(records, dimension, roles, metric, params, places))
    if metric == roles.get("amount") and not params.get("currency_to") and analytics_accounting.policy(params) == "reject":
        cost, returns = field_sum("cost"), field_sum("returns")
        if cost is not None:
            profit = checked(value - cost, Fraction(value) - Fraction(cost))
            result.update(cost=text(cost), gross_profit=text(profit), margin_pct=ratio(profit, value, places))
            if ("average_inventory" in roles and dimension and dimension == roles.get("product")
                    and not calendar_filtered and _single_identity(records, roles, "product")
                    and not params.get("start") and not params.get("end") and not params.get("filters")):
                inventory = {decimal_value(r.fields[roles["average_inventory"]], separator) for r in records}
                if len(inventory) == 1 and None not in inventory and min(inventory) > 0:
                    average = inventory.pop()
                    result.update(average_inventory=text(average), inventory_turnover=ratio(cost, average, places, 1))
        if returns is not None:
            result.update(return_value=text(returns), return_to_sales_pct=ratio(returns, value, places),
                          return_lines=sum(decimal_value(r.fields[roles["returns"]], separator) != 0 for r in records))
    return result


def _groups(records, dimension, windows, calendar, forecasts=None, **context):
    by_key = defaultdict(list)
    for r in records:
        by_key[r.fields[dimension]].append(r)
    groups = []
    for key, members in by_key.items():
        facts = _facts(members, dimension, **context)
        row = {"dimension": dimension, "group": "" if key is None else str(key), "missing_group": key is None,
               **facts}
        if forecasts is not None and calendar:
            points, lineage = time_series(members, calendar)
            verify_running(members, calendar, points, lineage, context["places"])
            forecasts.append({"dimension": dimension, "group": row["group"], "series": points,
                              "series_lineage": lineage, "missing_group": key is None})
        for window in windows:
            if window[0] in ("MoM", "YoY", "Custom"):
                cmp = comparison(members, window, context["places"], evidence=False)
                prefix = window[0].lower()
                for field in ("current", "previous", "difference", "absolute_difference", "change_pct"):
                    row[prefix + "_" + field] = cmp[field]
        groups.append(row)
    groups.sort(key=lambda g: (-Decimal(g["value"]), g["group"], g["missing_group"]))
    rank, prior = 0, None
    for pos, group in enumerate(groups, 1):
        amount = Decimal(group["value"])
        if prior != amount:
            rank = pos
        prior = amount
        group["rank"] = rank
    return groups


def _reconcile(records, rows, dimensions, grand):
    """Independent keyed population reconstruction from the exact selected inputs."""
    by_dimension = defaultdict(list)
    for row in rows:
        by_dimension[row["dimension"]].append(row)
    if set(by_dimension) != set(dimensions):
        raise ArithmeticError("Dimension reconciliation failed")
    for dimension in dimensions:
        partitions = defaultdict(dict)
        for record in reversed(records):
            raw = record.fields[dimension]
            key = ("" if raw is None else str(raw), raw is None)
            partitions[key][record.ref] = Fraction(record.amount)
        amount = Fraction(0)
        for row in by_dimension[dimension]:
            expected = partitions.pop((row["group"], row["missing_group"]), None)
            if (not expected or len(expected) != row["lines"] or
                    Counter(row["evidence"]) != Counter(expected.keys()) or
                    sum(expected.values()) != Fraction(row["value"])):
                raise ArithmeticError("Independent group amounts or provenance disagree")
            amount += Fraction(row["value"])
        if partitions or amount != Fraction(grand):
            raise ArithmeticError("A dimension does not reconcile to the selected population")


def analyze(params: dict) -> dict:
    """Analyze the selected source. No template, remote traffic or model is required."""
    # Inputs have at most 160 characters and exponent magnitude 300. This
    # precision preserves all their integer/decimal places through aggregation.
    with localcontext() as ctx:
        ctx.prec = 2400
        return _analyze(params)


def _analyze(params):
    places = params.get("places", 2)
    if type(places) is not int or not 0 <= places <= 100:
        raise ValueError("Choose a display precision between 0 and 100 places")
    freq = frequency(params.get("frequency", "monthly"))
    warnings = []
    tables, commitment = read_tables(params.get("source"), params.get("roles", {}), params.get("unpivot"))
    unpivot(tables, params)
    plan = params.get("_intent_fields", {})
    validate_field_plan(plan)
    if "metric" in plan:
        bound = bind_measure(tables, plan["metric"])
        if params.get("unpivot") and normalize(bound) != normalize("Value"):
            raise ValueError("Choose the unpivoted Value measure or remove the unpivot option.")
        params = {**params, "metric": bound}
    if "measures" in plan:
        requested = [bind_measure(tables, item) for item in plan["measures"]]
        if params.get("additional_metrics") and params["additional_metrics"] != requested:
            raise ValueError("Additional measures conflict with the current controls. Review or clear them first.")
        params = {**params,"additional_metrics":requested}
    check_radix = params.get("decimal_separator") == "check"
    if check_radix:
        params = dict(params)
        del params["decimal_separator"]
    base, metric, metrics, duplicates = combine(tables, params, warnings, check_radix=check_radix)
    structural = [row for table in tables for row in table.info.pop("structural_evidence", [])]
    roles = base.roles
    prior_filters = params.get("filters", {})
    question_scope = {}
    if "scope" in plan:
        params, question_scope = bind_scope(params, base.columns, plan["scope"])
    named_date = roles.get("date")
    records, excluded = scope(base, metric, params, warnings)
    date_basis = None
    if roles.get("date"):
        selection = ("date_column" if params.get("date_column") else
                     "role" if params.get("roles", {}).get("date") else
                     "header" if named_date else "inferred")
        date_basis = {"column": roles["date"], "selection": selection,
                      "format": params.get("date_format") or "auto"}
    records, calendar, closed = select_calendar(records, params, excluded, warnings)
    verify_units(base, records, metric, params)
    if calendar:
        freq = calendar.frequency
    accounting = analytics_accounting.reconcile(records, params, metric, base, normalize)
    converted = currency_conversion(records, roles, metric, params)
    if converted:
        warnings.append("Only the selected amount was converted. Original currencies identify source rows. Margins, returns and targets are withheld.")
    windows = periods(records, params, calendar)
    anchor = max(ending_day(r) for r in records) if calendar else None
    available = [c for c in base.columns if c not in metrics and c != roles.get("date") and c != roles.get("target")]
    selected = params.get("dimension")
    explicit_list = params.get("dimensions")
    if explicit_list is not None and (not isinstance(explicit_list, list) or not 1 <= len(explicit_list) <= 16
            or not all(isinstance(value, str) and value.strip() for value in explicit_list)):
        raise ValueError("Choose one to 16 named grouping dimensions.")
    if selected and explicit_list and "dimensions" not in plan:
        raise ValueError("Choose a single grouping field or a list of grouping fields, not both.")
    if "dimensions" in plan:
        dimensions = bind_dimensions(base.columns, roles, plan["dimensions"])
        prior = [selected] if selected else (explicit_list or [])
        filters = prior_filters
        if any(normalize(name) in {normalize(key) for key in filters}
               and resolve(base.columns, name) not in dimensions for name in prior):
            raise ValueError("Clear or review the previous grouping filter before changing grouping fields.")
        selected = True
    elif explicit_list:
        dimensions = [resolve(base.columns, value) for value in explicit_list]
        selected = True
    else:
        dimensions = [resolve(base.columns, selected)] if selected else available.copy()
    if len(set(dimensions)) != len(dimensions):
        raise ValueError("Grouping dimensions must be distinct physical fields.")
    if selected:
        available.extend(d for d in dimensions if d not in available)
    eligible = params.get("eligible_areas", [])
    if (not isinstance(eligible, list) or any(not isinstance(a, str) or missing(a) for a in eligible)
            or len(eligible) != len(set(eligible))):
        raise ValueError("Provide unique, nonempty eligible area names")
    if roles.get("area") and not eligible:
        warnings.append("Area counts are observed. Coverage percentage needs an eligible_areas list.")
    if closed and ("target" in roles or "average_inventory" in roles):
        warnings.append("Closed dates removed source records. Full-dump target and inventory ratios are withheld.")
    if roles.get("seller"):
        if roles.get("target"):
            warnings.append("Check that each target covers the full sales scope. Conflicting or nonpositive targets are withheld.")
        else:
            warnings.append("No target field. Salesperson achievement percentage is unavailable.")
    if roles.get("customer") and not roles.get("occasion"):
        warnings.append("A line, an invoice and a visit are different. Visits need a distinct occasion identifier.")
    if windows:
        warnings.append("Windows use observed rows through the latest selected date. Missing periods are not zero.")
    if "average_inventory" in roles:
        warnings.append("Inventory turnover uses total item cost over one consistent positive average inventory value per product for the full selected dump.")
    if "cost" in roles:
        warnings.append("Profit uses total line costs, not unit costs. Confirm the basis before relying on margins.")
    if roles.get("company") and len({r.fields[roles["company"]] for r in records}) > 1:
        if params.get("consolidate") is not True:
            raise ValueError("Multiple companies. Filter by company or explicitly request consolidation.")
        warnings.append("Consolidated across companies by explicit request. No intercompany eliminations applied.")
    grand = total(records)
    context = dict(base=base, metric=metric, params=params, places=places, grand=grand,
                   anchor=anchor, eligible=set(eligible), calendar_filtered=bool(closed))
    overview = _facts(records, None, **context)
    if "return_document" in roles and overview["return_documents"] is None:
        warnings.append("Return documents require consistent original return amounts or quantities, "
                        "one document ID per nonzero return line and complete scoped identities.")
    forecast_groups = params.get("forecast_groups") is True or (params.get("action") == "forecast" and selected)
    grouped = forecast_groups or (selected and calendar and not calendar.rolling_days)
    check_rolling_budget(records, calendar, dimensions if grouped else [], params.get("max_memory_mb", 256))
    forecasts = [] if grouped else None
    rows = [row for d in dimensions for row in _groups(records, d, windows, calendar, forecasts=forecasts, **context)]
    _reconcile(records, rows, dimensions, grand)
    cells, margins = pivot(records, dimensions, base.columns, params, grand)
    rows, ranking = ranked(rows, params)
    if ranking and forecasts and not forecast_groups:
        visible = {(r["dimension"], r["group"], r["missing_group"]) for r in rows}
        forecasts = [r for r in forecasts if (r["dimension"], r["group"], r["missing_group"]) in visible]
    if ranking:
        warnings.append("Ranking filters the displayed groups only. Overall and pivot totals include the entire selected population.")
    series, lineage = time_series(records, calendar)
    verify_running(records, calendar, series, lineage, places)
    observed = evidence(records, dimensions if grouped else [])
    temporal = profile(records, series, calendar, closed, params, lineage, forecasts)
    warnings.extend(temporal["warnings"])
    values = [r.amount for r in records]
    middle = median(values)
    checked(middle, median([Fraction(v) for v in reversed(values)]))
    comparisons = [comparison(records, w, places, calendar=calendar) for w in windows]
    verify_latest_window(series, lineage, comparisons, calendar)
    group_windows = group_comparisons(records, rows, windows, comparisons, calendar, params, warnings)
    comparative_kpis = period_kpis(records, base, comparisons, group_windows, params, warnings)
    attribution, drivers = change_drivers(records, rows, comparisons, ranking, params, warnings)
    distribution_enabled = params.get("analytics_distribution", True)
    if type(distribution_enabled) is not bool:
        raise ValueError("analytics_distribution must be true or false.")
    distribution = describe_distribution(values, places) if distribution_enabled else {}
    multi = analyze_measures(records,base,tables,metric,metrics,rows,ranking,lineage,comparisons,group_windows,params,warnings,
                             check_radix=check_radix,rolling=bool(calendar and calendar.rolling_days))
    if params.get("weight_column") and overview["weighted_mean"] is None:
        warnings.append("Weights sum to zero. Weighted mean is undefined.")
    checks = ["snapshot and reader integrity", "named table row counts", "decimal totals versus exact rational sums",
              "group identity, membership, totals and lineage", "half-even ratios versus integer arithmetic"]
    if structural:
        checks.append("Report title spans, unique fields, source SUM coordinates, numeric operands and physical row coverage")
    if params.get("metric") == COUNT_METRIC:
        checks.append("One observation per selected physical detail row including duplicates")
        if grand != len(records):
            raise ArithmeticError("Physical count and selected row count differ.")
    if calendar:
        checks.append("complete trailing windows and exact observations" if calendar.rolling_days else
                      "series count, membership, amounts and running totals versus reverse rational reconstruction")
    if params.get("weight_column"):
        checks.append("nonnegative weights, weighted sum and denominator versus exact rational products")
    if any(t.info.get("kind") == "lookup" for t in tables):
        checks.append("one lookup match per fact and step, scoped key equality, row identity and linked values")
    if group_windows:
        checks.append("group period membership, sums, changes and contributions versus full period totals")
    if comparative_kpis:
        checks.append("comparative business KPIs on reconciled period populations; exact quantities and scoped identity counts")
    if attribution:
        checks.append("observed change attribution; independent group membership and exact partition margins")
    if multi["names"]:
        checks.append("additional additive measures; exact common row membership, separate units, period sums and rank residuals")
    if distribution:
        checks.append("inclusive quantiles, median absolute deviation and exact distribution fences")
    if accounting:
        checks.append("declared accounting polarity and original indicators versus independent signed fractions")
    if converted:
        checks.append("dated direct currency rates and exact products")
    if margins:
        checks.append("pivot counts, both margins and grand total")
    if ranking:
        checks.append("shown and omitted groups reconcile to the full population")
    if params.get("unpivot"):
        checks.append("unpivot cardinality, field values and original coordinates")
    suffix = " " + params["currency_to"] if converted else ""
    result = {"summary": f"{len(records):,} lines · {metric} totals {text(grand)}{suffix} · {len(dimensions)} breakdowns",
              "ranking": ranking, "pivot_cells": cells, "pivot_totals": margins,
              "accounting_evidence": accounting,
              "currency_conversions": converted, "currency_to": params.get("currency_to"),
              "verified": True, "verification": {"passed": True, "checks": checks,
                "scope": "Arithmetic and row membership for the selected named dumps. Business semantics and completeness beyond the supplied rows require review."},
              "metric_type": "physical_row_count" if params.get("metric") == COUNT_METRIC else "field",
              "structural_evidence": structural, "calendar": calendar.settings if calendar else {},
              "date_basis": date_basis,
              "time_evidence": observed, "temporal_profile": temporal, "calendar_exclusions": closed,
              "metric": metric, "metrics": metrics, "dimensions": available, "roles": roles,
              "selected_dimensions": dimensions if selected else [],
              "additional_metrics": multi["names"], "additional_measures":multi,
              "field_binding": {"metric": metric, "dimensions": dimensions if selected else [],
                                "focus": plan.get("focus", "default"), "question_scope": question_scope,
                                "basis": "named source headings and unique declared semantic roles"},
              "lines": len(records), "total": text(grand), "overview": overview,
              "statistics": {"minimum": text(min(values)), "maximum": text(max(values)),
                             "mean": ratio(grand, len(records), places, 1), "median": text(middle),
                             "weighted_mean": overview.get("weighted_mean")},
              "rows": rows, "series": series, "group_series": forecasts or [], "series_lineage": lineage, "frequency": freq,
              "comparisons": comparisons, "group_comparisons": group_windows, "period_kpis": comparative_kpis,
              "change_attribution": attribution, "change_drivers": drivers, "distribution": distribution,
              "relationship_evidence": relationship_evidence(records, tables),
              "retention": _retention(records, roles, windows, places),
              "diagnostics": _diagnostics(series, params.get("_learning", {})),
              "sources": [t.info for t in tables], "input_sha256": commitment,
              "duplicates": duplicates, "excluded": excluded, "warnings": warnings,
              "policy": {"dates": "inclusive", "week_start": "Monday", "anchor": anchor.isoformat() if anchor else None,
                         "fiscal_month": params.get("fiscal_month", 1), "filters": params.get("filters", {}),
                         "start": params.get("start"), "end": params.get("end"),
                         "target_grain": params.get("target_grain", []), "eligible_areas": eligible,
                         "rounding": "half_even", "ratio_places": places, "duplicates": params.get("duplicates", "retain"),
                         "headers": "Full-column SUM coverage and recorded report structure" if structural else "Named records, native headings or first populated row",
                         "accounting_sign": analytics_accounting.policy(params),
                         "group_periods": "Shown groups with at least one observation in either window. Shares use full selected period totals.",
                         "decimal_separator": params.get("decimal_separator", ".")}}
    if params.get("export_path"):
        from .analytics_export import save
        result["export_path"] = save(params["export_path"], params["source"], result)
    return result
