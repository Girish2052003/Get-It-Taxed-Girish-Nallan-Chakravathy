"""Explicitly hypothetical scenario calculations, separate from historical evidence."""
from __future__ import annotations

import random
from decimal import Decimal as D
from fractions import Fraction

from .forecast_evidence import display, number


def _factor(percent):
    value = number(percent)
    if value < -100:
        raise ValueError("A percentage reduction cannot exceed 100%.")
    return 1 + value / 100


def profit_scenario(inputs, places):
    fields = {"revenue", "procurement", "expenses"}
    changes = {"volume_pct", "unit_cost_pct", "expense_pct"}
    if not isinstance(inputs, dict) or not fields <= inputs.keys() <= fields | changes:
        raise ValueError("Supply revenue, procurement, expenses and explicit percentage changes.")
    revenue, procurement, expenses = (number(inputs[key]) for key in ("revenue", "procurement", "expenses"))
    volume, unit_cost, expense = (_factor(inputs.get(k, 0)) for k in ("volume_pct", "unit_cost_pct", "expense_pct"))
    actual = revenue - procurement - expenses
    parts = revenue * volume, procurement * volume * unit_cost, expenses * expense
    projected = parts[0] - parts[1] - parts[2]
    oracle = (Fraction(volume) * (Fraction(revenue) - Fraction(unit_cost) * Fraction(procurement))
              - Fraction(expenses) * Fraction(expense))
    if Fraction(projected) != oracle:
        raise ArithmeticError("Scenario did not reconcile with independent rational computation.")
    return {"assumptions": "Fixed selling prices and mix. Procurement quantity follows sales volume.",
            "inputs": inputs, "baseline_profit": display(actual, places),
            "revenue": display(parts[0], places), "procurement": display(parts[1], places),
            "expenses": display(parts[2], places), "profit": display(projected, places),
            "profit_change_pct": display(100 * (projected - actual) / actual, places) if actual else None,
            "margin_pct": display(100 * projected / parts[0], places) if parts[0] else None}


def scenarios(params, predictions, residuals, cfg):
    """Residual bootstrap describes one-step risk only. It never simulates known facts."""
    decisions, hypothetical = {}, []
    places = cfg["places"]
    if "scenario_pct" in params and params["scenario_pct"] not in (None, ""):
        multiplier = _factor(params["scenario_pct"])
        for row in predictions:
            hypothetical.append({"date": row["date"], **{
                k: display(D(row[k]) * multiplier, places) for k in ("value", "lower", "upper")}})
        decisions["scenario_pct"] = str(params["scenario_pct"])
        decisions["scope"] = "One proportional shock applied to every displayed forecast period."
    if "profit_scenario" in params:
        decisions["operating_profit"] = profit_scenario(params["profit_scenario"], places)
    if params.get("risk_threshold") not in (None, "") or params.get("stock_on_hand") not in (None, ""):
        rng = random.Random(cfg["seed"])
        current = D(predictions[0]["value"])
        draws = sorted(current + rng.choice(residuals) for _ in range(cfg["simulations"]))
        decisions["simulation"] = {
            "assumptions": "Next period only. Signed calibration errors resampled independently with replacement.",
            "draws": len(draws), "residual_count": len(residuals), "seed": cfg["seed"]}
        if cfg.get("lead_offset"):
            decisions["simulation"]["assumptions"] = (
                "First displayed forecast only. Lead-two calibration errors resampled with replacement.")
        if cfg.get("metric_type") == "physical_row_count":
            decisions["simulation"]["assumptions"] += " Physical row counts have a zero floor."
            decisions["simulation"]["draws_limited_to_zero"] = sum(x < 0 for x in draws)
            draws = [max(D(0), x) for x in draws]
        if params.get("risk_threshold") not in (None, ""):
            target = number(params["risk_threshold"])
            misses = sum(x < target for x in draws)
            decisions["threshold"] = {"threshold": str(target),
                                      "simulated_below_fraction": display(D(misses) / len(draws))}
        if params.get("stock_on_hand") not in (None, ""):
            stock = number(params["stock_on_hand"])
            if stock < 0:
                raise ValueError("On-hand inventory must be nonnegative.")
            service = number(params.get("service_level", "0.95"))
            if not 0 < service <= 1:
                raise ValueError("Service level must be in (0,1].")
            index = int((service * len(draws)).to_integral_value(rounding="ROUND_CEILING")) - 1
            quantity = max(D(0), draws[index] - stock)
            # Round upward, never below the requested empirical service level.
            order = quantity.quantize(D(1).scaleb(-places), rounding="ROUND_CEILING")
            decisions["inventory"] = {
                "assumptions": "Metric is next-period demand in stock units, immediate supply and no other movements.",
                "on_hand": str(stock), "service_level": str(service), "minimum_order": display(order, places),
                "simulated_stockout_fraction": display(D(sum(x > stock for x in draws)) / len(draws))}
    return hypothetical, decisions
