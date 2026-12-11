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
    if not isinstance(value, str) or value not in MODES:
        raise ValueError("Choose deterministic, hybrid, or agentic execution.")
    return value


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


def capture_mode(params, settings):
    """Capture an explicit choice without modifying saved provider settings."""
    selected = mode_of(params.get("execution_mode", "agentic"))
    return selected, {**settings, "execution_mode": selected, "execution_mode_contract": MODE_CONTRACT_VERSION}


def validate_run_mode(record):
    """The choice is immutable across resume and model routing changes."""
    settings = record.get("settings", {})
    if "execution_mode_contract" not in record:
        if "execution_mode" in record or "execution_mode" in settings:
            raise ModeViolation("The audit has a mode without its required versioned commitment.")
        return "agentic"
    if record.get("execution_mode_contract") != MODE_CONTRACT_VERSION:
        raise ModeViolation("The retained audit uses an unsupported execution-mode contract.")
    selected = mode_of(record)
    if (mode_of(settings) != selected
            or settings.get("execution_mode_contract") != MODE_CONTRACT_VERSION
            or mode_of(record.get("initial_execution_settings", settings)) != selected):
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
