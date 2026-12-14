"""Learn from explicitly chosen dashboard views, never from their contents."""
from dataclasses import dataclass
import uuid

from .intelligence.behavioral import UI_COMPONENTS
from .intelligence.store import digest
from .modes import requested_mode


@dataclass(frozen=True)
class Opportunity:
    namespace: object
    context: str
    task: str
    token: str
    choices: tuple
    session: str


def _permitted(profiles, mode, params):
    if not profiles.available or profiles.root is None:
        return False
    v = profiles.values(mode, params)[2]
    return (v["personalize_ui"] and v["dynamic_components"]
            and not v["lock_layout"] and not v["lock_components"]
            and v["preferred_component"] == "auto"
            and v["recommendation_frequency"] != "off"
            and all(profiles.learning.get(k) for k in ("enabled", "auto_learn",
                        "behavior_enabled", "behavior_personalization")))


def _branch(context, task):
    # The source, company and workspace names never enter model features.
    return "ui-view-" + digest([context, task])


def attach(app, profiles, current, mode, params, response):
    if (profiles.root is None or profiles.root != current.root
            or not _permitted(current, mode, params)):
        return response
    task = response.get("action")
    if task not in ("analytics", "forecast", "audit"):
        return response
    choices = tuple(item["id"] for item in response["presentation"]["components"]
                    if item["id"] in UI_COMPONENTS)
    if len(choices) < 2 or len(set(choices)) != len(choices):
        return response
    with app.lock:
        session = getattr(app, "workspace_ui_session", None)
        if session is None:
            session = app.workspace_ui_session = uuid.uuid4().hex
        snap = Opportunity(current.root, current._context_key(mode, params),
                           task, uuid.uuid4().hex, choices, session)
        app.workspace_ui_opportunity = snap
    return {**response, "ui_learning": {"token": snap.token, "choices": list(choices),
            "task": task, "consent_required": True, "automatic_changes": False}}


def dispatch(app, profiles, method, params):
    if not isinstance(params, dict):
        raise ValueError("Choose a workspace learning operation.")
    common = {"mode", "company", "workspace_id"}
    mode = requested_mode(params, profiles.default_mode)
    context = profiles._context_key(mode, params)
    service = app.intelligence
    if method == "workspace.ui.forget":
        if set(params) - common or not profiles.available:
            raise ValueError("Choose the current workspace to clear its learned view preferences.")
        current = service.store.scope("", profiles.learning)
        branches = {_branch(context, task) for task in ("analytics", "forecast", "audit")}
        scopes = [s for s in service.store.namespace_scopes(current)
                  if s.get("company") == "" and s.get("branch") in branches]
        results = [service.dispatch("intelligence.behavior.forget", {
            "company": "", "branch": s["branch"], "expected_scope": s["key"]}) for s in scopes]
        app.workspace_ui_opportunity = None
        return {"status": "forgotten", "scopes_cleared": len(results),
                "feedback_removed": sum(r.get("feedback_removed", 0) for r in results),
                "settings_changed": False}
    allowed = common | {"token"}
    if method == "workspace.ui.feedback":
        allowed |= {"component"}
    elif method != "workspace.ui.recommend":
        raise ValueError("Unknown view learning operation.")
    if set(params) - allowed:
        raise ValueError("Only a view choice is accepted; no prompt or source data is recorded.")
    snap = getattr(app, "workspace_ui_opportunity", None)
    if (snap is None or profiles.root != snap.namespace or context != snap.context
            or params.get("token") != snap.token):
        raise ValueError("This learning choice belongs to an earlier result or a different workspace.")
    if not _permitted(profiles, mode, params):
        raise ValueError("View learning is not enabled for this profile.")
    branch = _branch(context, snap.task)
    scope = {"company": "", "branch": branch,
             "expected_scope": service.store.scope("", profiles.learning, branch=branch)["key"]}
    if method == "workspace.ui.feedback":
        chosen = params.get("component")
        if not isinstance(chosen, str) or chosen not in snap.choices:
            raise ValueError("Choose one of the views offered for this result.")
        event = {"version": 1, "event_id": digest([snap.token, "ui-choice"])[:32],
                 "session_id": snap.session, "kind": "setting", "page": "workspace",
                 "setting": "ui_component", "setting_value": chosen,
                 "candidate_values": list(snap.choices)}
        result = service.record_behavior({**scope, "event": event})
        return {"status": result["status"], "recorded": result.get("recorded", 0),
                "feedback_count": result.get("feedback_count", 0),
                "settings_changed": False, "financial_authority": False}
    result = service.behavior.preferences({**scope, "page": "workspace", "setting": "ui_component",
                                          "candidate_values": list(snap.choices)})
    learned = result.get("learned") is True and result.get("value") in snap.choices
    return {"status": result.get("status", "unavailable"), "learned": learned,
            "component": result.get("value") if learned else None,
            "model_versions": result.get("model_versions", {}) if learned else {},
            "settings_changed": False, "financial_authority": False,
            "summary": ("An evaluated local model suggests a view. You decide whether to use it."
                        if learned else "More independent choices are needed for a reliable learned suggestion.")}
