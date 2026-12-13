"""Versioned non-secret workspace profiles. Only explicitly changed fields shadow global settings."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .config import DEFAULTS, atomic_json
from .intelligence.store import canonical, digest
from .modes import MODES, mode_of

RUNTIME = ("worker_selection", "max_workers", "task_timeout_seconds", "run_timeout_seconds",
           "planning_page_selection", "planning_page_bytes", "max_tool_calls", "max_tokens_per_run")
ROLES = ("planner", "verifier", "repair")
FREQUENCIES = ("daily", "weekly", "monthly", "quarterly", "yearly")


def _field(key, default, category, description, *, options=(), bounds=None, label=None, global_only=False):
    item = dict(key=key, label=label or key.replace("_", " ").capitalize(), category=category,
                description=description, default=default, global_only=global_only,
                type="choice" if options else "bool" if type(default) is bool else "int" if type(default) is int else "str")
    if options:
        item["options"] = list(options)
    if bounds:
        item.update(min=bounds[0], max=bounds[1])
    return item


def schema(mode, config):
    result = [
        _field("default_mode", "deterministic", "General", "Used when opening a new workspace or audit.",
               options=MODES, global_only=True),
        _field("theme", "system", "Appearance", "Workspace colour palette.", options=["system", "light", "dark"]),
        _field("font_size", 14, "Accessibility", "Workspace text size.", bounds=(11, 32)),
        _field("density", "comfortable", "Appearance", "Spacing between workspace elements.", options=["comfortable", "compact"]),
        _field("show_charts", True, "Appearance", "Display charts next to the exact result tables."),
        _field("remember_history", False, "Privacy", "Keep recent questions and summaries locally for this profile. Clear separately."),
        _field("include_hidden_sources", True, "Source discovery", "Include hidden files and directories in new audits. Exclusions are listed in the inventory."),
        _field("frequency", "monthly", "Analysis", "Calendar period for aggregation and forecasts.", options=FREQUENCIES),
        _field("horizon", 6, "Forecast", "Number of future periods. Calendar and memory limits apply.", bounds=(1, 3652059)),
        _field("confidence_pct", 90, "Forecast", "Requested prediction interval in percent. Coverage is estimated.", bounds=(1, 99)),
        _field("scenario_pct", 0, "Scenarios", "Change applied only to the hypothetical forecast, in percent.", bounds=(-100, 1000000)),
        _field("forecast_model", "auto", "Forecast", "Allow chronological comparison or select an explicit model.",
               options=["auto", "ensemble", "naive", "seasonal", "trend", "holt", "moving_average", "sba", "ridge", "quantile_regression", "neural"]),
        _field("backtest_windows", 0, "Evaluation", "Rolling validation periods. Choose zero for automatic or at least two.", bounds=(0, 256)),
        _field("error_metric", "mae", "Evaluation", "Rank forecast candidates by held-out error.", options=["mae", "rmse"]),
        _field("season_length", 0, "Forecast", "Periods per seasonal cycle. Zero uses the inferred cycle.", bounds=(0, 3652059)),
        _field("training_window", 0, "Forecast", "Maximum history per fit. Zero uses all available history.", bounds=(0, 3652059)),
        _field("calibration_windows", 0, "Evaluation", "Zero for automatic. Otherwise choose at least two periods for interval calibration.", bounds=(0, 256)),
        _field("selection_windows", 0, "Evaluation", "Zero for automatic. Otherwise choose at least two periods for model selection.", bounds=(0, 256)),
        _field("moving_window", 3, "Forecast", "Number of recent observations for a moving mean.", bounds=(1, 3652059)),
        _field("ml_window", 256, "Forecast", "Most recent periods available per learning fit.", bounds=(4, 8192)),
        _field("epochs", 5, "Forecast", "Training passes per neural fit.", bounds=(1, 100)),
        _field("seed", 17, "Forecast", "Reproducible model and simulation seed.", bounds=(0, 2147483647)),
        _field("simulations", 1000, "Scenarios", "Number of simulated paths for risk estimates.", bounds=(1, 100000)),
        _field("training_budget_seconds", 120, "Forecast", "Maximum time for model training and evaluation.", bounds=(1, 86400)),
        _field("track_forecasts", False, "Privacy", "Retain forecasts locally for later comparison to observed outcomes. Requires learning enabled."),
    ]
    limits = {"max_workers": (1, 2147483647), "task_timeout_seconds": (1, 604800), "run_timeout_seconds": (1, 604800),
              "planning_page_bytes": (2048, 22000), "max_tokens_per_run": (1, 2147483647), "max_tool_calls": (1, 2147483647)}
    for key in RUNTIME:
        if mode == "deterministic" and key in ("max_tokens_per_run", "max_tool_calls", "planning_page_selection", "planning_page_bytes"):
            continue
        selector = key.endswith("_selection")
        result.append(_field(key, "automatic" if selector else DEFAULTS[key], "Performance",
                             "Affects new runs only. Automatic selection uses device or context measurements." if selector else
                             "Captured with each new audit. Retained runs keep their original budgets.",
                             options=["automatic", "manual"] if selector else (), bounds=limits.get(key)))
    if mode != "deterministic":
        profiles = [p["id"] for p in config["profiles"]]
        for role in ROLES:
            result.append(_field(role + "_profile", "(inherit)", "AI routing",
                                 "Use a saved provider profile with its reasoning and generation settings for this role.",
                                 options=["(inherit)", *profiles]))
    return {f["key"]: f for f in result}


def _validate(profile, fields):
    if not isinstance(profile, dict) or set(profile) - fields.keys():
        raise ValueError("Unknown or incompatible workspace setting. Check the execution mode.")
    for key, value in profile.items():
        field = fields[key]
        minimum = {"training_window": 4, "season_length": 2, "calibration_windows": 2,
                   "selection_windows": 2, "backtest_windows": 2}.get(key)
        if (type(value) is not type(field["default"]) or
                (minimum and value != 0 and value < minimum) or
                ("options" in field and value not in field["options"]) or
                ("min" in field and not field["min"] <= value <= field["max"])):
            raise ValueError("Invalid or unavailable value for " + field["label"] + ".")
    return profile


def _namespace(learning):
    return digest([learning["organization_id"], learning["user_id"]])


class Profiles:
    def __init__(self, app):
        self.app = app
        self.config = app.store.public_config()
        self.learning, self.available = app._capture_learning()
        self.root = app.data_dir / "workspace" / _namespace(self.learning)
        self.path = self.root / "profiles.json"
        if not self.available:
            # Do not silently use another namespace when learning storage is unavailable.
            self.root = self.path = None
        self.data = self._load()
        self.default_mode = mode_of(self.data["global"].get("default_mode", "deterministic"))

    def _load(self):
        if self.path is None or not self.path.exists():
            return {"version": 1, "global": {}, "profiles": {}, "companies": {}}
        value = json.loads(self.path.read_text(encoding="utf-8"))
        if value.get("version") != 1 or set(value) != {"version", "global", "profiles", "companies"}:
            raise ValueError("Cannot load this workspace profile version.")
        return value

    def _scope(self, params):
        company = params.get("company")
        if company is not None and (not isinstance(company, str) or not company.strip()):
            raise ValueError("Choose a non-empty company scope.")
        return digest(company) if company else None

    def values(self, mode, params):
        fields = schema(mode, self.config)
        company = self._scope(params)
        defaults = {k: v["default"] for k, v in fields.items()}
        saved = self.data["profiles"].get(mode, {})
        local = self.data["companies"].get(company, {}).get(mode, {})
        changes = {**{k: v for k, v in self.data["global"].items() if k in fields}, **saved, **local}
        _validate(changes, fields)
        base = {k: self.config[k] for k in RUNTIME if k in fields}
        return fields, defaults, {**defaults, **base, **changes}, changes

    def execution(self, mode, params):
        _, _, values, _ = self.values(mode, params)
        config = copy.deepcopy(self.config)
        config["execution_mode"] = mode
        for key in RUNTIME:
            if key in values:
                config[key] = values[key]
        for role in ROLES:
            identity = values.get(role + "_profile", "(inherit)")
            if identity != "(inherit)":
                config["roles"][role] = identity
        return config

    def outlook_dir(self, mode, params):
        return self.root / "outlooks" / digest([mode, self._scope(params)])

    def history_path(self, mode, params):
        if self.root is None:
            return None
        return self.root / ("history-" + digest([mode, self._scope(params)]) + ".json")

    def history(self, mode, params, addition=None):
        path = self.history_path(mode, params)
        if path is None or not self.values(mode, params)[2]["remember_history"]:
            return []
        rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        if addition:
            rows = [*rows[-49:], addition]
            atomic_json(path, rows)
        return rows

    def dispatch(self, method, params):
        mode = mode_of(params.get("mode", self.default_mode))
        fields = schema(mode, self.config)
        company = self._scope(params)
        layer = params.get("scope", "company" if company else "mode")
        if layer not in {"mode", "company", "global"} or layer == "company" and not company:
            raise ValueError("Choose a valid settings scope.")
        if method != "workspace.settings":
            if self.path is None:
                raise ValueError("Restore your local learning namespace before saving workspace preferences.")
            table = self.data["companies"].setdefault(company, {}) if layer == "company" else self.data["profiles"]
            target = self.data["global"] if layer == "global" else table.setdefault(mode, {})
            if method == "workspace.save":
                imported = params.get("import_path")
                changes = params.get("values")
                if imported:
                    path = Path(imported)
                    if path.stat().st_size > 1048576 or path.suffix.casefold() != ".json":
                        raise ValueError("Choose a small workspace profile JSON file.")
                    record = json.loads(path.read_text(encoding="utf-8"))
                    if (record.get("schema") != 1 or record.get("mode") != mode or
                            record.get("sha256") != digest(record.get("values"))):
                        raise ValueError("Workspace profile does not match the selected mode or checksum.")
                    changes = record["values"]
                    if any(changes.get(k) is True for k in ("remember_history", "track_forecasts")):
                        raise ValueError("Privacy permissions must be enabled directly in the app.")
                _validate(changes, fields)
                if imported:
                    target.clear()
                for key, value in changes.items():
                    if layer == "global" and key.endswith("_profile"):
                        raise ValueError("Choose AI routes separately for each mode.")
                    destination = self.data["global"] if fields[key]["global_only"] else target
                    destination[key] = value
            elif method == "workspace.reset":
                selectors = [k for k in ("clear_history", "all_modes", "key", "category", "clear_forecasts") if params.get(k)]
                if len(selectors) > 1:
                    raise ValueError("Choose a single recovery action.")
                for flag in ("clear_history", "all_modes", "clear_forecasts"):
                    if flag in params and type(params[flag]) is not bool:
                        raise ValueError("Recovery switches must be boolean.")
                if params.get("clear_history"):
                    self.history_path(mode, params).unlink(missing_ok=True)
                elif params.get("clear_forecasts"):
                    for path in self.outlook_dir(mode, params).glob("*.json"):
                        path.unlink()
                elif params.get("all_modes"):
                    self.data.update(profiles={}, companies={}, **{"global": {}})
                elif selectors:
                    keys = [k for k, f in fields.items() if k == params.get("key") or f["category"] == params.get("category")]
                    if not keys:
                        raise ValueError("Unknown profile setting or category.")
                    for key in keys:
                        (self.data["global"] if fields[key]["global_only"] else target).pop(key, None)
                else:
                    target.clear()
            else:
                raise ValueError("Unknown workspace operation.")
            self.values(mode, params)
            atomic_json(self.path, self.data)
        fields, defaults, effective, changes = self.values(mode, params)
        if method == "workspace.settings" and params.get("export_path"):
            path = Path(params["export_path"])
            if path.suffix.casefold() != ".json":
                raise ValueError("Choose a new JSON filename for your settings profile.")
            values = {k: v for k, v in changes.items() if k not in ("remember_history", "track_forecasts")}
            with path.open("x", encoding="utf-8") as file:
                file.write(canonical(dict(schema=1, mode=mode, values=values, sha256=digest(values))))
        return dict(version=1, mode=mode, schema=list(fields.values()), defaults=defaults, effective=effective,
                    overrides=changes, history=self.history(mode, params), persistence=self.available)
