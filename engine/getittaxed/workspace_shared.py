"""Reviewed shared AICL/ALIA tuning, using the owning store's validator and CAS.

This is not a cross-store reset. Each operation has one durable commit point.
The current profile, account and complete owning configuration are bound into
the confirmation token. No permission, credential, identity, asset, or history
is changed by a shared tuning transaction.
"""
from __future__ import annotations

from .intelligence.store import (
    DEFAULTS as LEARNING_DEFAULTS, INTEGER_TUNING_LIMITS, REAL_TUNING_LIMITS,
    SELECTION_MODES, TUNING_CHOICES, digest, validate_config,
)
from .intelligence.alia.policy import DEFAULT_POLICY, RESOURCE_LIMITS, PolicyStore, validate_policy
from .intelligence.algorithm_policy import options as algorithm_options, validate_exclusions

_VERSION = 2
ALIA_PERMISSIONS = ("persistent_runtime", "login_startup", "proactive",
                    "autonomous_provisioning", "prepare_selected_sources")
LEARNING_PERMISSIONS = ("enabled", "auto_learn", "auto_promote", "behavior_enabled",
                        "behavior_personalization", "background_learning", "strategy_learning")
_DESCRIPTIONS = {
    "disabled_algorithms": "Exclude selected registered AICL and UFE methods. Allowed methods still require suitable data, resources and installed dependencies.",
    "max_runtime_ms": "Maximum time for a learning inference.",
    "training_timeout_ms": "Maximum time for a training job.",
    "worker_startup_timeout_ms": "Maximum time to start a local worker.",
    "max_training_samples": "Maximum admitted training examples.",
    "min_training_samples": "Minimum examples required before fitting.",
    "max_algorithms": "Maximum candidate algorithms in a learning decision.",
    "selection_mode": "How the learning engine chooses or combines eligible algorithms.",
    "resource_adaptation": "Adapt work to measured resource availability.",
    "neural_acceleration": "Use supported hardware acceleration when qualified.",
    "max_pack_bytes": "Maximum bytes in a single authorized library or model archive.",
    "daily_download_bytes": "Maximum aggregate authorized download bytes per day.",
    "min_free_disk_mb": "Keep this much disk space available before preparation.",
    "experiment_interval_seconds": "Interval between eligible autonomous experiments.",
    "recovery_interval_seconds": "Interval between eligible recovery checks.",
    "preparation_max_bytes": "Maximum bytes in an authorized source preparation.",
    "preparation_poll_seconds": "Interval between authorized source preparation checks.",
    "preparation_timeout_seconds": "Maximum time for an individual preparation attempt.",
}


def _unit(key):
    for suffix, unit in (("_bytes", "bytes"), ("_ms", "milliseconds"), ("_seconds", "seconds"),
                         ("_mb", "MiB"), ("_percent", "%")):
        if key.endswith(suffix):
            return unit
    return ""


def _fields(subsystem, current, registry=None):
    if subsystem == "aicl":
        defaults, integers, numbers, permissions = (
            LEARNING_DEFAULTS, INTEGER_TUNING_LIMITS, REAL_TUNING_LIMITS, LEARNING_PERMISSIONS)
        keys = sorted(TUNING_CHOICES)
    else:
        defaults, integers, numbers, permissions = DEFAULT_POLICY, RESOURCE_LIMITS, {}, ALIA_PERMISSIONS
        keys = sorted(RESOURCE_LIMITS)
    fields = []
    for key in keys:
        initial = defaults[key]
        item = {"key": key, "label": key.replace("_", " ").capitalize(),
                "description": _DESCRIPTIONS.get(key, "Shared " + key.replace("_", " ") + " limit or policy."),
                "factory": initial, "current": current[key],
                "type": "bool" if type(initial) is bool else "int" if key in integers else
                        "number" if key in numbers else "choice",
                "unit": _unit(key), "scope": "application"}
        if key in integers or key in numbers:
            item["min"], item["max"] = (integers if key in integers else numbers)[key]
        if key == "selection_mode":
            item["options"] = list(SELECTION_MODES)
        if key == "disabled_algorithms":
            item["type"] = "algorithm_exclusions"
            item["options"] = algorithm_options(registry, current[key])
        fields.append(item)
    return fields, [{"key": k, "factory": defaults[k], "current": current[k],
                     "editable_here": False} for k in permissions]


def catalog(app, learning, available, *, policy=None):
    """Expose typed, non-secret settings from the actual stores, without a model call."""
    result = []
    if available:
        fields, permissions = _fields("aicl", learning, app.intelligence.registry)
        result.append({"id": "aicl", "label": "Shared machine learning tuning", "available": True,
                       "factory_version": _VERSION, "fields": fields, "permissions": permissions})
    else:
        result.append({"id": "aicl", "label": "Shared machine learning tuning", "available": False,
                       "fields": [], "permissions": [], "reason": "Learning configuration is unavailable."})
    try:
        if not available:
            raise ValueError("Learning configuration unavailable.")
        current = policy if policy is not None else PolicyStore(app.data_dir).get()
        fields, permissions = _fields("alia", current)
        result.append({"id": "alia", "label": "Shared autonomous intelligence resources", "available": True,
                       "factory_version": _VERSION, "fields": fields, "permissions": permissions})
    except (ValueError, OSError):
        result.append({"id": "alia", "label": "Shared autonomous intelligence resources", "available": False,
                       "fields": [], "permissions": [], "reason": "Persistent resource policy is unavailable."})
    return result


def reviewed_change(profiles, method, params, mode):
    """Review or apply exactly one store's safe tuning fields."""
    common = {"mode", "scope", "workspace_id", "company", "level", "search", "preview", "confirmation", "revision"}
    if method == "workspace.save":
        if set(params) - common - {"shared_settings"}:
            raise ValueError("Review shared tuning separately from profile edits.")
        request = params.get("shared_settings")
        if not isinstance(request, dict) or set(request) != {"subsystem", "values"}:
            raise ValueError("Choose one shared subsystem and a settings object.")
        subsystem, changes = request["subsystem"], request["values"]
        if not isinstance(changes, dict) or not changes:
            raise ValueError("Choose at least one shared setting.")
    elif method == "workspace.reset":
        if set(params) - common - {"group"}:
            raise ValueError("Review one shared reset at a time.")
        subsystem = {"aicl_tuning": "aicl", "alia_resources": "alia"}.get(params["group"])
        changes = None
    else:
        raise ValueError("Unknown shared tuning operation.")
    if not isinstance(subsystem, str) or subsystem not in ("aicl", "alia"):
        raise ValueError("Choose machine learning tuning or autonomous resources.")
    if not profiles.available:
        raise ValueError("Restore the local learning configuration first.")
    app = profiles.app
    if (app.active or app.workspace_cancel is not None or app.intelligence_busy or app.reconfiguring
            or app.local_models.is_busy or (app.ml_provisioner is not None and app.ml_provisioner.busy)):
        raise ValueError("Finish the current task before changing shared intelligence settings.")
    if type(params.get("preview", False)) is not bool:
        raise ValueError("Preview must be a boolean.")
    if "revision" in params and (type(params["revision"]) is not int or
                                  params["revision"] != profiles.data["revision"]):
        raise ValueError("Workspace preferences changed. Review again.")
    if subsystem == "aicl":
        allowed, defaults = TUNING_CHOICES, LEARNING_DEFAULTS
        current = profiles.learning
        store = None
    else:
        allowed, defaults = RESOURCE_LIMITS.keys(), DEFAULT_POLICY
        store = PolicyStore(app.data_dir)
        current = store.get()
    if changes is None:
        changes = {key: defaults[key] for key in sorted(allowed)}
    if set(changes) - allowed:
        raise ValueError("Permissions, identities, model assets and other settings require their dedicated editor.")
    if subsystem == "aicl" and "disabled_algorithms" in changes:
        validate_exclusions(app.intelligence.registry, changes["disabled_algorithms"], current["disabled_algorithms"])
    candidate = (validate_config(changes, current) if subsystem == "aicl"
                 else validate_policy({**current, **changes}))
    delta = [{"key": key, "before": current[key], "after": candidate[key]}
             for key in sorted(changes) if current[key] != candidate[key]]
    args = {k: v for k, v in params.items() if k not in ("preview", "confirmation")}
    token = digest([_VERSION, "shared_tuning", subsystem, mode, args, profiles.data,
                    profiles.learning, current, candidate, delta])
    read_args = {k: v for k, v in args.items() if k in common and k != "revision"}
    if params.get("preview"):
        response = profiles.dispatch("workspace.settings", read_args)
        response["preview"] = {"scope": "application", "token": token, "changes": delta,
            "consequences": ["These shared settings apply across all execution modes.",
                             "Existing profiles, permissions, identities, credentials, installed assets and history stay unchanged.",
                             "Review and commit each subsystem separately. No reset deletes reports or source data."]}
        return response
    if params.get("confirmation") != token:
        raise ValueError("Review this exact change to shared intelligence settings first.")
    # Prepare the complete view before the store's single commit point.
    old_learning = profiles.learning
    try:
        if subsystem == "aicl":
            profiles.learning = candidate
        else:
            profiles._shared_policy_preview = candidate
        response = profiles.dispatch("workspace.settings", read_args)
    finally:
        profiles.learning = old_learning
        profiles.__dict__.pop("_shared_policy_preview", None)
    if not delta:
        return response
    with app._foreground("maintenance"):
        live, available = app._capture_learning()
        if not available or live != old_learning or profiles._load() != profiles.data:
            raise ValueError("The active account, learning settings or workspace changed. Review again.")
        if subsystem == "aicl":
            app.intelligence.configure_reviewed_tuning(changes, expected=current)
        else:
            store.configure_resources(changes, expected=current)
    response["shared_applied"] = {"subsystem": subsystem, "changes": delta}
    return response
