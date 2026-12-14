"""Closed, independently configurable forecast choices for named measures.

Only forecast settings can be overridden. A measure cannot change its source,
population, permissions, shared resource budget, or financial verification.
"""
from .forecast_calendar import FREQUENCIES, MAX_PERIODS, frequency
from .forecast_evidence import number
from .forecast_models import MODELS
from .forecast_quality import POLICIES

_INTEGER_LIMITS = {
    "horizon": (0, MAX_PERIODS),
    "forecast_selection_leads": (0, 256),
    "forecast_min_coverage_pct": (0, 100),
    "forecast_lag_count": (1, 12),
    "forecast_neighbors": (1, 32),
    "forecast_ridge_pct": (1, 100),
}
_DECIMAL_LIMITS = {
    "scenario_pct": (-100, 1000000),
    "max_mae": (0, None),
    "risk_threshold": (None, None),
}
_CHOICES = {
    "model": ("auto", "ensemble", *MODELS),
    "error_metric": ("mae", "rmse"),
    "forecast_baseline_policy": POLICIES,
}
_ALLOWED = set(_INTEGER_LIMITS) | set(_DECIMAL_LIMITS) | set(_CHOICES) | {
    "confidence", "frequencies", "resolution_horizons"
}


def validate(raw, names, native):
    if not isinstance(raw, dict) or set(raw) - set(names):
        raise ValueError("Separate forecast choices must name selected additional measures by their exact source headings.")
    if len(raw) > 8:
        raise ValueError("Choose at most eight additional measure configurations.")
    output = {}
    for name, changes in raw.items():
        if not isinstance(changes, dict) or set(changes) - _ALLOWED:
            raise ValueError("Use only supported forecast choices for " + name + ".")
        result = {}
        for key, value in changes.items():
            if key in _INTEGER_LIMITS:
                low, high = _INTEGER_LIMITS[key]
                if type(value) is not int or not low <= value <= high:
                    raise ValueError(f"{name}: {key} must be a whole number from {low} to {high}.")
                result[key] = value
            elif key in _CHOICES:
                if not isinstance(value, str) or value not in _CHOICES[key]:
                    raise ValueError(f"{name}: unknown {key} choice.")
                result[key] = value
            elif key in _DECIMAL_LIMITS:
                decimal = number(value)
                low, high = _DECIMAL_LIMITS[key]
                if (low is not None and decimal < low) or (high is not None and decimal > high):
                    raise ValueError(f"{name}: {key} is outside its permitted range.")
                result[key] = format(decimal, "f")
            elif key == "confidence":
                decimal = number(value)
                if not 0 < decimal < 1:
                    raise ValueError(f"{name}: confidence must be between zero and one.")
                result[key] = format(decimal, "f")
        if "frequencies" in changes:
            raw_frequencies = changes["frequencies"]
            if not isinstance(raw_frequencies, list) or not 1 <= len(raw_frequencies) <= len(FREQUENCIES):
                raise ValueError(f"{name}: choose at least one supported output frequency.")
            selected = [native if (canonical := frequency(value)) == "auto" else canonical
                        for value in raw_frequencies]
            if len(set(selected)) != len(selected):
                raise ValueError(f"{name}: output frequencies must be distinct.")
            result["frequencies"] = selected
        if "resolution_horizons" in changes:
            raw_horizons = changes["resolution_horizons"]
            if "frequencies" not in result or not isinstance(raw_horizons, dict):
                raise ValueError(f"{name}: choose explicit output frequencies before setting their individual horizons.")
            horizons = {}
            for raw_frequency, horizon in raw_horizons.items():
                canonical = frequency(raw_frequency)
                key = native if canonical == "auto" else canonical
                if (key not in result["frequencies"] or key in horizons
                        or type(horizon) is not int or not 0 <= horizon <= MAX_PERIODS):
                    raise ValueError(f"{name}: each individual horizon must name one selected frequency and a valid period count.")
                horizons[key] = horizon
            result["resolution_horizons"] = horizons
        if result:
            output[name] = result
    return output


def apply(base, choices):
    result = dict(base)
    if "horizon" in choices or "frequencies" in choices:
        # A more specific horizon or frequency choice must not be silently
        # superseded by an inherited map of calendar-specific horizons.
        result.pop("resolution_horizons", None)
    if "frequencies" in choices:
        result["multiresolution"] = True
    result.update(choices)
    return result
