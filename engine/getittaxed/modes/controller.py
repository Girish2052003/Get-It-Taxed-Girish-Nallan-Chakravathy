"""Mode admission and an inherited, fail-closed generative inference boundary.

The boundary governs an audit, not the user's general provider preferences.
Missing mode in a historical run retains the original agentic behavior.
"""

from contextlib import contextmanager
from contextvars import ContextVar

MODE_CONTRACT_VERSION = 1
MODES = {
    "deterministic": {
        "label": "GO Full Deterministic",
        "description": "Use local rules, exact calculations and shared machine learning. No AI agents or provider calls. Unclear work stays visible for review.",
        "agents": False,
        "provider_required": False,
    },
    "hybrid": {
        "label": "GO Partial Agentic AI Assisted",
        "description": "Run supported work with local rules first. Ask the configured AI agents for help only with work that needs it. Keep completed work if AI is unavailable.",
        "agents": True,
        "provider_required": False,
    },
    "agentic": {
        "label": "GO Full Agentic AI Assisted",
        "description": "Let the existing AI agents investigate and plan the audit, with shared machine learning, exact calculations and independent checks.",
        "agents": True,
        "provider_required": True,
    },
}
_current_mode = ContextVar("getittaxed_execution_mode", default=None)


class ModeViolation(ValueError):
    """An operation attempted to cross the selected execution boundary."""


def mode_of(value=None):
    if isinstance(value, dict):
        value = value.get("execution_mode", "agentic")
    if value is None:
        value = "agentic"
    return mode_name(value)


def mode_name(value):
    """Only historical record readers may infer an agentic mode from missing fields."""
    if not isinstance(value, str) or value not in MODES:
        raise ValueError("Choose deterministic, hybrid, or agentic execution.")
    return value


def requested_mode(params, default, *, key="mode"):
    """Read an exact request key. Null, objects and ambiguous aliases are never defaults."""
    if not isinstance(params, dict):
        raise ValueError("Supply the execution settings as an object.")
    for name in params:
        if not isinstance(name, str) or (name != key and
                name.strip().casefold().replace("_", "").replace("-", "") in {"mode", "executionmode"}):
            raise ValueError(f"Use only {key} for this operation.")
    return mode_name(params.get(key, default))


def require_agents(settings=None):
    # A caller cannot reopen a deterministic audit by making a new gateway with
    # global settings, or by nesting a different execution mode in this context.
    if _current_mode.get() == "deterministic" or mode_of(settings) == "deterministic":
        raise ModeViolation("Full deterministic execution prohibits generative AI and agent calls.")


@contextmanager
def execution_boundary(value):
    requested = mode_of(value)
    if _current_mode.get() == "deterministic":
        requested = "deterministic"
    token = _current_mode.set(requested)
    try:
        yield requested
    finally:
        _current_mode.reset(token)


def capture_mode(params, settings, *, default="deterministic"):
    """Capture an explicit choice without modifying saved provider settings."""
    selected = requested_mode(params, default, key="execution_mode")
    return selected, {**settings, "execution_mode": selected, "execution_mode_contract": MODE_CONTRACT_VERSION}


def validate_run_mode(record):
    """The choice is immutable across resume and model routing changes."""
    settings = record.get("settings", {})
    initial = record.get("initial_execution_settings", settings)
    if not isinstance(settings, dict) or not isinstance(initial, dict):
        raise ModeViolation("The retained audit has invalid execution settings.")
    if "execution_mode_contract" not in record:
        if any("execution_mode" in obj or "execution_mode_contract" in obj for obj in (record, settings, initial)):
            raise ModeViolation("The audit has a mode without its required versioned commitment.")
        return "agentic"
    if type(record["execution_mode_contract"]) is not int or record["execution_mode_contract"] != MODE_CONTRACT_VERSION:
        raise ModeViolation("The retained audit uses an unsupported execution-mode contract.")
    selected = record.get("execution_mode")
    if (not isinstance(selected, str) or selected not in MODES
            or settings.get("execution_mode") != selected
            or type(settings.get("execution_mode_contract")) is not int
            or settings["execution_mode_contract"] != MODE_CONTRACT_VERSION
            or initial.get("execution_mode") != selected
            or type(initial.get("execution_mode_contract")) is not int
            or initial["execution_mode_contract"] != MODE_CONTRACT_VERSION):
        raise ModeViolation("The audit's selected mode differs from its captured execution settings.")
    return selected


def planner_for(mode, run_dir, emit=None, cancel=None, *, gateway=None, memory_store=None, settings=None):
    mode = mode_of(mode)
    if mode == "agentic":
        from ..planning import TemplatePlanner
        return TemplatePlanner(gateway, run_dir, emit, cancel, memory_store=memory_store)
    if mode == "hybrid":
        from .hybrid import HybridPlanner
        return HybridPlanner(run_dir, emit, cancel, gateway=gateway, memory_store=memory_store, settings=settings)
    from ..deterministic import DeterministicPlanner
    return DeterministicPlanner(run_dir, emit, cancel, memory_store=memory_store, settings=settings)


def catalog():
    return {"version": MODE_CONTRACT_VERSION, "default_for_existing_runs": "agentic",
            "shared_machine_learning": True, "shared_financial_verification": True,
            "modes": [{"id": key, **value} for key, value in MODES.items()]}
