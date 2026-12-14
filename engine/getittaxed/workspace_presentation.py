"""Versioned, evidence-driven presentation plans for the private workspace.

A plan is advisory: it never executes an action, changes a calculation, grants
permission or makes a forecast an audited fact. The desktop retains its
registered renderers and its live user preferences. No model or source text
can supply component IDs, callbacks, expressions, or display reasons.
"""
from __future__ import annotations

from .workspace_guidance import plan as guide

VERSION = 1
MODES = frozenset(("deterministic", "hybrid", "agentic"))
ACTIONS = frozenset(("analytics", "forecast", "audit", "help"))
PREFERENCE_KEYS = (
    "adaptation_level", "dynamic_components", "adaptive_layout",
    "show_charts", "lock_layout", "lock_components", "preferred_component",
    "show_comparison_component", "show_scenario_component",
    "guided_actions", "adaptive_result_focus", "recommendation_frequency", "recommendation_relevance",
)
COMPONENTS = {
    "cards": ("observations", "analytics.overview"),
    "chart": ("visualization", "analytics.series"),
    "projection": ("estimates", "forecast.predictions"),
    "comparison": ("interactive_comparison", "analytics.comparisons"),
    "scenario": ("hypothetical_interaction", "scenario_preview"),
    "table": ("observations", "analytics.rows"),
    "evidence": ("evidence", "analytics.verification"),
    "audit": ("evidence", "evidence"),
    "followup": ("interaction", "resolved"),
}
REASONS = {
    "fixed": "Your current settings preserve the standard layout.",
    "preference": "Your preferred view takes priority.",
    "forecast_chart": "Show dated estimates and their uncertainty.",
    "forecast_table": "Show forecast estimates and validation by period.",
    "forecast_unavailable": "Review observed data before attempting another forecast.",
    "group_table": "A table helps compare ranked or pivoted values.",
    "requested_comparison": "Show the requested period and group comparisons first.",
    "timeline": "A timeline helps compare observed periods.",
    "observations": "Start with checked totals and their contributing records.",
    "audit": "Review evidence for the selected audit.",
    "help": "Show the available guidance.",
}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _rows(value):
    return isinstance(value, list) and bool(value)


def _preferences(values):
    defaults = {
        "adaptation_level": "static", "dynamic_components": False,
        "adaptive_layout": False, "show_charts": False, "lock_layout": True,
        "lock_components": True, "preferred_component": "auto",
        "show_comparison_component": True, "show_scenario_component": True,
        "guided_actions": True, "adaptive_result_focus": True,
        "recommendation_frequency": "frequent", "recommendation_relevance": "broad",
    }
    out = {}
    for key in PREFERENCE_KEYS:
        value = values.get(key, defaults[key])
        if type(value) is not type(defaults[key]):
            raise ValueError("Invalid presentation preference: " + key)
        out[key] = value
    if out["adaptation_level"] not in ("static", "minimal", "balanced", "advanced", "maximum"):
        raise ValueError("Unknown interface adaptation level.")
    if out["preferred_component"] not in ("auto", "cards", "table", "chart", "comparison", "scenario"):
        raise ValueError("Unknown preferred component.")
    if out["recommendation_frequency"] not in ("off", "occasional", "normal", "frequent") or out["recommendation_relevance"] not in ("strict", "balanced", "broad"):
        raise ValueError("Invalid guidance preferences.")
    return out


def compose(result, values):
    """Build a bounded view description from a result already returned by the host.

    Only proven analytical responses can supply observation components.
    Forecast availability and verification are tested separately. The output
    contains fixed data references, not source contents or arbitrary JSON paths.
    """
    if not isinstance(result, dict) or not isinstance(values, dict):
        raise ValueError("A workspace result and effective preferences are required.")
    mode, action = result.get("mode"), result.get("action")
    if mode not in MODES or action not in ACTIONS:
        raise ValueError("Unknown workspace mode or action.")
    p = _preferences(values)
    dynamic = p["dynamic_components"] and p["adaptation_level"] != "static"
    contextual = (dynamic and p["adaptive_layout"] and not p["lock_layout"]
                  and not p["lock_components"]
                  and p["adaptation_level"] in ("balanced", "advanced", "maximum"))
    analytics, forecast = _mapping(result.get("analytics")), _mapping(result.get("forecast"))
    observed = (action in ("analytics", "forecast") and analytics.get("verified") is True
                and _mapping(analytics.get("verification")).get("passed") is True)
    projected = (observed and action == "forecast" and forecast.get("status") == "ok"
                 and _mapping(forecast.get("verification")).get("passed") is True
                 and _mapping(forecast.get("verification")).get("forecast_is_audit_evidence") is False
                 and _rows(forecast.get("predictions")))
    chart = (observed and dynamic and p["show_charts"]
             and (_rows(analytics.get("rows")) or _rows(analytics.get("series")) or projected))
    ids = []
    if observed:
        if dynamic:
            ids.append("cards")
        if chart:
            ids.append("chart")
        if dynamic and p["show_comparison_component"] and _rows(analytics.get("comparisons")):
            ids.append("comparison")
        if projected:
            ids.append("projection")
            if dynamic and p["show_scenario_component"] and _mapping(result.get("scenario_preview")).get("available") is True:
                ids.append("scenario")
        ids.extend(("table", "evidence"))
    else:
        ids.append("audit")
    if dynamic and (observed or action == "audit"):
        ids.append("followup")

    primary, reason = "auto", "fixed"
    preferred = p["preferred_component"]
    if dynamic and preferred != "auto":
        requested = "projection" if projected and preferred == "table" else preferred
        if requested in ids:
            primary, reason = requested, "preference"
    elif contextual:
        if action == "audit":
            primary, reason = "audit", "audit"
        elif projected:
            primary, reason = ("chart", "forecast_chart") if chart else ("projection", "forecast_table")
        elif observed and action == "forecast":
            primary, reason = "table", "forecast_unavailable"
        elif observed:
            if _mapping(result.get("task_context")).get("focus") == "comparison":
                primary, reason = ("comparison" if "comparison" in ids else "table"), "requested_comparison"
            elif _rows(analytics.get("pivot_cells")) or bool(analytics.get("ranking")):
                primary, reason = "table", "group_table"
            elif chart and _rows(analytics.get("series")) and len(analytics["series"]) >= 2:
                primary, reason = "chart", "timeline"
            else:
                primary, reason = "cards", "observations"
        elif action == "help":
            primary, reason = "audit", "help"
    ordered = sorted(ids, key=lambda item: item != primary)
    components = []
    for identity in ordered:
        kind, binding = COMPONENTS[identity]
        if identity == "chart":
            binding = ("forecast.predictions" if projected else
                       "analytics.series" if _rows(analytics.get("series")) else "analytics.rows")
        components.append({"id": identity, "kind": kind, "binding": binding})
    focus, next_steps = guide(result, p, ordered, primary, contextual)
    return {"version": VERSION, "mode": mode, "action": action,
            "focus": focus, "next_steps": next_steps,
            "preferences": p, "adaptive": contextual, "primary": primary,
            "reason": reason, "explanation": REASONS[reason], "components": components}


def attach(result, values):
    """Add presentation advice without changing any financial receipt."""
    return {**result, "presentation": compose(result, values)}
