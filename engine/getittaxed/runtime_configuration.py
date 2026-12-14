"""Auditable model routing changes without replacing a run's execution identity."""

import copy

from .config import DEFAULT_PLANNING_PAGE_BYTES, effective_token_limit
from .contracts import PlanError, fingerprint


ROUTING_FIELDS = frozenset({"profiles", "roles", "network_mode", "allow_remote_ai", "model_discovery"})


def execution_settings(settings):
    """Storage availability is a live observation, not new execution intent."""
    result = copy.deepcopy(settings)
    result.pop("credential_storage", None)
    for profile in result.get("profiles", []):
        profile.pop("credential_state", None)
    return result


def require_same_limits(original, updated):
    original, updated = execution_settings(original), execution_settings(updated)
    original.setdefault("worker_selection", "manual")
    updated.setdefault("worker_selection", "manual")
    # Existing runs already used this page size. Supplying its new visible
    # default must not change their page identities or block a model switch.
    original.setdefault("planning_page_bytes", DEFAULT_PLANNING_PAGE_BYTES)
    updated.setdefault("planning_page_bytes", DEFAULT_PLANNING_PAGE_BYTES)
    original.setdefault("planning_page_selection", "manual")
    updated.setdefault("planning_page_selection", "manual")
    # Older retained runs predate this optional maintenance preference. Its
    # absent value meant disabled; do not make a model switch change execution
    # limits merely because the current settings reader supplies that default.
    for settings in (original, updated):
        settings.setdefault("max_run_cost_usd", "")
        settings.setdefault("max_usd_per_million_tokens", "")
        effective_token_limit(settings)
        if isinstance(settings.get("updates"), dict):
            settings["updates"].setdefault("auto_download", False)
    changed = {key for key in original.keys() | updated.keys()
               if original.get(key) != updated.get(key)}
    if changed - ROUTING_FIELDS:
        raise ValueError("An active audit keeps its original execution limits and budgets. "
                         "Change provider profiles, agent models or network policy here; "
                         "save new resource limits between audits.")


def validate_history(record):
    """Detect incomplete or inconsistent routing revisions before resuming work."""
    initial = record.get("initial_execution_settings", record["settings"])
    previous, preceding = initial, None
    for number, revision in enumerate(record.get("configuration_revisions", []), 1):
        expected = {key: value for key, value in revision.items() if key != "sha256"}
        if (revision.get("number") != number or revision.get("previous_sha256") != preceding
                or revision.get("before_sha256") != fingerprint(previous)
                or revision.get("sha256") != fingerprint(expected)):
            raise PlanError("The audit's model configuration revision history is inconsistent.")
        updated = revision.get("settings", {})
        require_same_limits(previous, updated)
        if revision.get("after_sha256") != fingerprint(updated):
            raise PlanError("The revised model configuration failed its recorded integrity check.")
        previous, preceding = updated, revision["sha256"]
    if previous != record["settings"]:
        raise PlanError("The active model settings do not match their recorded revision history.")
    return copy.deepcopy(initial)


def make_revision(record, updated, timestamp):
    validate_history(record)
    require_same_limits(record["settings"], updated)
    revisions = record.get("configuration_revisions", [])
    revision = {"number": len(revisions) + 1, "changed_at": timestamp,
                "reason": "User applied model settings to the current audit.",
                "before_sha256": fingerprint(record["settings"]),
                "after_sha256": fingerprint(updated),
                "previous_sha256": revisions[-1]["sha256"] if revisions else None,
                "settings": copy.deepcopy(updated)}
    revision["sha256"] = fingerprint(revision)
    return revision
