"""Data-only next-step plans. Only local registered panels may be revealed."""
ACTIONS = {
    "review_evidence": "evidence", "review_audit": "audit",
    "compare_periods": "comparison", "inspect_values": "table",
    "review_forecast": "projection", "explore_scenario": "scenario",
    "explore_chart": "chart", "continue_task": "followup",
}


def plan(result, preferences, ids, primary, contextual):
    available = set(ids)
    if contextual and preferences["adaptive_result_focus"] and primary in available:
        expanded = [key for key in ids if key in (primary, "cards", "followup")]
    else:
        expanded = list(ids)
    focus = {"expanded": expanded, "deferred": [key for key in ids if key not in expanded]}
    if (not preferences["guided_actions"] or not preferences["dynamic_components"]
            or preferences["adaptation_level"] == "static"
            or preferences["recommendation_frequency"] == "off"):
        return focus, []
    action = result["action"]
    analytics = result.get("analytics") or {}
    forecast = result.get("forecast") or {}
    observed = analytics.get("verified") is True and analytics.get("verification", {}).get("passed") is True
    proposals = []
    if action == "audit":
        if result.get("issues") or result.get("populations") or result.get("evidence"):
            proposals.append("review_audit")
    elif observed:
        # A failed forecast can guide the user to checked observations, but
        # can never advertise a scenario for an unavailable projection.
        if action == "forecast" and "projection" not in available:
            proposals.extend(("review_evidence", "inspect_values", "compare_periods"))
        else:
            if analytics.get("warnings") or forecast.get("warnings"):
                proposals.append("review_evidence")
            if action == "forecast":
                proposals.extend(("review_forecast", "explore_scenario", "compare_periods"))
            else:
                proposals.extend(("compare_periods", "explore_chart", "inspect_values"))
            if preferences["recommendation_relevance"] != "strict":
                proposals.append("review_evidence")
    if preferences["recommendation_relevance"] == "broad":
        proposals.append("continue_task")
    limit = {"minimal": 1, "balanced": 2, "advanced": 3, "maximum": 4}.get(preferences["adaptation_level"], 0)
    steps = [{"id": name, "component": ACTIONS[name]} for name in dict.fromkeys(proposals)
             if ACTIONS[name] in available and ACTIONS[name] != primary]
    return focus, steps[:limit]
