"""Versioned non-secret workspace profiles. Only explicitly changed fields shadow global settings."""

from __future__ import annotations

import copy
import itertools
import json
import re
import unicodedata
from pathlib import Path

from .config import atomic_json, unique_fields
from .hardware import recommend_workers
from .intelligence.store import canonical, digest
from .modes import MODES, mode_name, requested_mode
from .workspace_catalog import (
    ALIASES,
    APPEARANCE,
    FACTORY_VERSION,
    FREQUENCIES,
    INTELLIGENCE,
    PERMISSIONS,
    ROLES,
    RUNTIME,
    catalog,
    instruction,
    schema,
    search,
)
from .workspace_runtime import RuntimeChange, can_recover
from .workspace_shared import catalog as shared_catalog, reviewed_change
from .workspace_factory import restore as restore_application, progress as factory_progress


def forecast_options(values):
    """Map editor strings to validated, typed calendar options without adding an implicit restriction."""
    result = {}

    def selected(key):
        text = values.get(key, "")
        return [v.strip() for v in text.split(",")] if text else []

    frequencies = selected("frequencies")
    if frequencies:
        primary = [] if values["frequency"] == "auto" else [values["frequency"]]
        result["frequencies"] = list(dict.fromkeys(primary + frequencies))
    active = {values["frequency"], *frequencies}
    if "rolling" in active:
        result["rolling_days"] = values["rolling_days"]
    if active & {"financial_year", "quarterly", "half_yearly", "custom"}:
        result["fiscal_month"] = values["fiscal_month"]
    if "custom" in active:
        if values["custom_boundaries"]:
            result["custom_boundaries"] = selected("custom_boundaries")
        else:
            result.update(interval_size=values["interval_size"], interval_unit=values["interval_unit"])
    if active & {"custom", "fortnightly"} and values["interval_anchor"]:
        result["interval_anchor"] = values["interval_anchor"]
    if values["working_days"] != "1,2,3,4,5,6,7":
        result["working_days"] = list(map(int, selected("working_days")))
    if values["holidays"]:
        result["holidays"] = selected("holidays")
    return result


def _validate_text(key, value, *, persisted=False):
    if not value.isprintable() or value != value.strip() or len(value) > 262144:
        return False
    if key in {"accent", "surface_color", "background_color", "text_color"}:
        return value == ("system" if key == "accent" else "auto") or re.fullmatch(r"#[a-fA-F0-9]{6}", value)
    if key == "font_family":
        return re.fullmatch(r"[\w .()+-]{1,128}", value)
    if key == "chart_currency":
        return len(value) <= 8 and all(c.isascii() and c.isalpha() or unicodedata.category(c) == "Sc" for c in value)
    if key == "dashboard_layout":
        keys = re.findall(r"([a-z]+):", value)
        from .workspace_presentation import COMPONENTS
        return (re.fullmatch(r"(?:[a-z]{3,15}:[0-7][0-2],){0,12}", value)
                and len(keys) == len(set(keys)) and (persisted or set(keys) <= COMPONENTS.keys()))
    parts = [piece.strip() for piece in value.split(",")] if value else []
    if len(parts) != len(set(parts)) or "" in parts:
        return False
    if key == "working_days":
        return parts and all(re.fullmatch(r"[1-7]", part) for part in parts)
    if key == "frequencies":
        return all(item in FREQUENCIES and item != "auto" for item in parts)
    from .calendar_math import iso_day
    from .forecast_calendar import stamp

    if key == "holidays":
        return all(iso_day(v) for v in parts)
    if key == "interval_anchor":
        return not value or stamp(value)
    if key == "custom_boundaries":
        dates = [stamp(v) for v in parts]
        return not dates or (
            len(dates) >= 2
            and len(set(map(type, dates))) == 1
            and len({getattr(v, "tzinfo", None) for v in dates}) == 1
            and all(a < b for a, b in itertools.pairwise(dates))
        )
    return False


def _validate(profile, fields, *, persisted=False):
    if not isinstance(profile, dict) or set(profile) - fields.keys():
        raise ValueError("Unknown or incompatible workspace setting. Check the execution mode.")
    for key, value in profile.items():
        field = fields[key]
        # A provider may have been removed since this override was saved.
        # Keep the original identifier editable without accepting a new
        # assignment or silently substituting an inherited route.
        if (persisted and key.endswith("_profile") and isinstance(value, str)
                and re.fullmatch(r"[A-Za-z0-9._-]{1,80}", value)):
            continue
        try:
            ok = (
                (type(value) in (int, float) if field["type"] == "number" else type(value) is type(field["default"]))
                and ("options" not in field or value in field["options"])
                and ("min" not in field or field["min"] <= value <= field["max"])
                and ("min_nonzero" not in field or value == 0 or value >= field["min_nonzero"])
                and (field["type"] != "str" or _validate_text(key, value, persisted=persisted))
            )
        except (ValueError, TypeError, OverflowError):
            ok = False
        if not ok:
            raise ValueError("Invalid or unavailable value for " + field["label"] + ".")
    return profile


def _namespace(learning):
    return digest([learning["organization_id"], learning["user_id"]])


def _fresh():
    return {
        "version": 2,
        "factory_version": FACTORY_VERSION,
        "revision": 0,
        "global": {},
        "profiles": {},
        "companies": {},
        "workspaces": {},
        "rejections": {},
        "undo": None,
    }


def _preferences(snapshot):
    return {k: snapshot[k] for k in ("global", "profiles", "companies", "workspaces", "rejections")}


def _prune(snapshot):
    """Empty edit scopes carry no settings and must not consume the undo record."""
    for group in ("profiles", "rejections"):
        snapshot[group] = {k: v for k, v in snapshot[group].items() if v}
    for layer in ("companies", "workspaces"):
        for key in list(snapshot[layer]):
            table = snapshot[layer][key]
            remaining = {mode: fields for mode, fields in table.items() if fields}
            if remaining:
                snapshot[layer][key] = remaining
            else:
                del snapshot[layer][key]


def _other_overrides(snapshot):
    """Audit the reach of a profile-wide change without exporting profile identifiers."""
    yield ("global", "all", None), snapshot["global"]
    for mode, values in snapshot["profiles"].items():
        yield ("mode", mode, None), values
    for section, layer in (("companies", "company"), ("workspaces", "workspace")):
        for identity, profiles in snapshot[section].items():
            for mode, values in profiles.items():
                yield (layer, mode, identity), values


def _scope_id(params, key):
    value = params.get(key)
    if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 1024):
        raise ValueError("Choose a short non-empty " + key + " scope.")
    return digest(value) if value else None


def _scope(params):
    company = _scope_id(params, "company")
    workspace = _scope_id(params, "workspace_id")
    return company, (company or "") + ":" + workspace if workspace else None


def _validate_schedules(candidate):
    """A parent edit must not invalidate even an unopened company or workspace."""
    for mode in MODES:
        base = {
            "theme": "system",
            "light_hour": 7,
            "dark_hour": 19,
            **candidate["global"],
            **candidate["profiles"].get(mode, {}),
        }

        def verify(profile):
            if profile["theme"] == "scheduled" and profile["light_hour"] == profile["dark_hour"]:
                raise ValueError("This change makes light and dark hours coincide in an inherited schedule.")

        verify(base)
        for company in candidate["companies"].values():
            verify({**base, **company.get(mode, {})})
        for key, workspace in candidate["workspaces"].items():
            parent = candidate["companies"].get(key.partition(":")[0], {})
            verify({**base, **parent.get(mode, {}), **workspace.get(mode, {})})


def _policy(raw, learning):
    """Apply constraints without losing the underlying preference for a later mode switch."""
    effective, reasons = dict(raw), {}

    def apply(key, value, reason):
        if effective[key] != value:
            effective[key] = value
            reasons[key] = reason

    level = raw["adaptation_level"]
    if level == "static":
        for key in ("dynamic_components", "adaptive_layout", "auto_evidence"):
            apply(key, False, "Static adaptation keeps the interface fixed.")
        apply("recommendation_frequency", "off", "Static adaptation disables contextual suggestions.")
    if level == "minimal":
        apply("adaptive_layout", False, "Minimal adaptation preserves the chosen layout.")
        if effective["recommendation_frequency"] != "off":
            apply("recommendation_frequency", "occasional", "Minimal adaptation limits suggestions.")
    if level == "balanced" and effective["recommendation_frequency"] == "frequent":
        apply("recommendation_frequency", "normal", "Balanced adaptation limits frequent suggestions.")
    if level == "advanced" and effective["recommendation_relevance"] == "broad":
        apply("recommendation_relevance", "balanced", "Advanced adaptation uses focused recommendations.")
    if raw["lock_layout"]:
        apply("adaptive_layout", False, "The layout is locked.")
    if not effective["dynamic_components"]:
        apply("adaptive_layout", False, "Dynamic components are turned off.")
    if not learning.get("enabled") or not learning.get("auto_learn"):
        apply("track_forecasts", False, "Tracking requires authorized automatic learning.")
    if (
        level in {"minimal", "static"}
        or not raw["remember_history"]
        or raw["lock_components"]
        or not all(learning.get(k) for k in ("enabled", "auto_learn", "behavior_enabled", "behavior_personalization"))
    ):
        apply(
            "personalize_ui",
            False,
            "Requires local history, behavior learning permission, unlocked components and at least balanced adaptation.",
        )
    return effective, reasons


class Profiles:
    def __init__(self, app):
        self.app = app
        self.config = app.store.public_config()
        self.learning, self.available = app._capture_learning()
        self.root = app.data_dir / "workspace" / _namespace(self.learning) if self.available else None
        self.path = self.root / "profiles-v2.json" if self.available else None
        if self.available and not self.path.exists() and (self.root / "profiles.json").exists():
            # The old reader can still open its last committed file after rollback.
            self.path = self.root / "profiles.json"
        self.data = self._load()
        self.default_mode = mode_name(self.data["global"].get("default_mode", "deterministic"))

    def _load(self):
        if self.path is None or not self.path.exists():
            return _fresh()
        value = json.loads(self.path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
        if not isinstance(value, dict) or type(value.get("version")) is not int:
            raise ValueError("Invalid workspace settings file.")
        if value.get("version") == 1 and set(value) == {"version", "global", "profiles", "companies"}:
            return {**_fresh(), **{k: value[k] for k in ("global", "profiles", "companies")}}
        if (
            value.get("version") != 2
            or set(value) != set(_fresh())
            or type(value["revision"]) is not int
            or any(
                not isinstance(value[k], dict) for k in ("global", "profiles", "companies", "workspaces", "rejections")
            )
        ):
            raise ValueError("Cannot load this workspace profile version.")
        return value

    def _context_key(self, mode, params):
        company, workspace = _scope(params)
        return digest([mode, company, workspace] if workspace else [mode, company])

    def _view(self, mode, params, data):
        fields = schema(mode, self.config)
        company, workspace = _scope(params)
        layer = params.get("scope", "workspace" if workspace else "company" if company else "mode")
        scopes = {"global": data["global"], "mode": data["profiles"].get(mode, {})}
        if company:
            scopes["company"] = data["companies"].get(company, {}).get(mode, {})
        if workspace:
            scopes["workspace"] = data["workspaces"].get(workspace, {}).get(mode, {})
        if not isinstance(layer, str) or layer not in scopes:
            raise ValueError("Choose a valid settings scope with a company or workspace identifier when required.")
        defaults = {k: item["default"] for k, item in fields.items()}
        runtime = {k: self.config[k] for k in RUNTIME if k in fields}
        configured = {**defaults, **runtime}
        origins = {k: ("application" if k in runtime else "factory") for k in fields}
        overrides = {}
        for name, changes in scopes.items():
            if name == "global":
                changes = {k: v for k, v in changes.items() if k in fields}
            if name == layer:
                inherited = dict(configured)
                saved = dict(changes)
            _validate(changes, fields, persisted=True)
            configured.update(changes)
            overrides.update(changes)
            origins.update(dict.fromkeys(changes, name))
        if configured["theme"] == "scheduled" and configured["light_hour"] == configured["dark_hour"]:
            raise ValueError("Choose different starting hours for light and dark themes.")
        effective, reasons = _policy(configured, self.learning)
        # A mode override may shadow the global value. The editor must show
        # (and increment) the selected layer, while execution follows the
        # most specific applicable override.
        editing = {**inherited, **saved}
        for role in ROLES:
            key = role + "_profile"
            if key in fields and configured[key] not in fields[key]["options"]:
                reasons[key] = "Saved provider unavailable. Choose a provider or reset this assignment before use."
        return {
            "fields": fields,
            "defaults": defaults,
            "editing": editing,
            "configured": configured,
            "effective": effective,
            "reasons": reasons,
            "origins": origins,
            "overrides": overrides,
            "saved": saved,
            "inherited": inherited,
            "scope": layer,
        }

    def values(self, mode, params):
        view = self._view(mode, params, self.data)
        return tuple(view[k] for k in ("fields", "defaults", "effective", "overrides"))

    def outlook_dir(self, mode, params):
        return self.root / "outlooks" / self._context_key(mode, params)

    def history_path(self, mode, params):
        if self.root is None:
            return None
        return self.root / ("history-" + self._context_key(mode, params) + ".json")

    def execution(self, mode, params):
        _, _, values, _ = self.values(mode, params)
        return self._execution(mode, values)

    def _execution(self, mode, values):
        config = copy.deepcopy(self.config)
        config["execution_mode"] = mode
        for key in RUNTIME:
            if key in values:
                config[key] = values[key]
        for role in ROLES:
            identity = values.get(role + "_profile", "(inherit)")
            if identity != "(inherit)":
                if not any(profile["id"] == identity for profile in config["profiles"]):
                    raise ValueError(f"The saved {role} provider is unavailable. Select or reset it in Settings.")
                config["roles"][role] = identity
        return config

    def audit_profile(self, mode, names):
        """Resolve only a specifically saved profile. No financial scope comes from these labels."""
        mode_name(mode)
        if not self.available:
            raise ValueError("Restore the account before reviewing saved audit preferences.")
        if not names or names.keys() - {"company", "workspace_id"}:
            raise ValueError("Choose a saved company or workspace profile by its exact name.")
        if any(not isinstance(v, str) or not v or not v.isprintable() or v != v.strip() for v in names.values()):
            raise ValueError("Use exact, non-empty profile names without surrounding whitespace.")
        view = self._view(mode, names, self.data)
        if not view["saved"]:
            raise ValueError("No saved profile at this exact scope and mode. Check the names or save it in Workspace.")
        values = view["effective"]
        settings = self._execution(mode, values)
        keys = [k for k in (*RUNTIME, "include_hidden_sources") if k in values]
        origins = {k: view["origins"][k] for k in keys}
        limits = {k: values[k] for k in keys}
        routes = {}
        if mode != "deterministic":
            for role in ROLES:
                key = role + "_profile"
                routes[role] = settings["roles"].get(role)
                origins[key] = "application" if values[key] == "(inherit)" else view["origins"][key]
        # The review binds provider configuration without returning endpoints,
        # credentials, learning data, profile labels, or the account identity.
        review = dict(version=1, execution_mode=mode, scope=view["scope"], revision=self.data["revision"],
                      values=limits, origins=origins, roles=routes, network_mode=settings["network_mode"],
                      allow_remote_ai=settings["allow_remote_ai"])
        bound = {**review, "namespace": _namespace(self.learning), "identity": self._context_key(mode, names),
                 "providers": [p for p in settings["profiles"] if p["id"] in routes.values()]}
        review["review_sha256"] = digest(["audit.preferences.v1", bound])
        return review, settings

    def audit_execution(self, mode, request):
        """A missing selection never means 'use the last opened company'."""
        for key in request:
            if key != "preference_scope" and key.strip().casefold().replace("_", "").replace("-", "") in {
                "company", "workspace", "workspaceid", "scope", "preferencescope", "profilescope", "auditprofile",
            }:
                raise ValueError("Use only preference_scope to apply a reviewed audit profile.")
        if "preference_scope" not in request:
            values = self.values(mode, {})[2]
            return self._execution(mode, values), values["include_hidden_sources"], None
        choice = request["preference_scope"]
        if "execution_mode" not in request or not isinstance(choice, dict) or set(request) - {
            "template_path", "source_path", "extra_source_paths", "output_dir", "plan_path",
            "execution_mode", "preference_scope", "guided_output",
        }:
            raise ValueError("Use an explicit execution mode and a reviewed profile for this new audit.")
        names = {key: value for key, value in choice.items() if key != "review_sha256"}
        review, settings = self.audit_profile(mode, names)
        if choice.get("review_sha256") != review["review_sha256"]:
            raise ValueError("The audit profile has changed or needs review. Review the saved profile again.")
        # Only receipt metadata enters the run. Role assignments and actual
        # resource limits are already captured in initial_execution_settings.
        receipt = {key: review[key] for key in ("version", "execution_mode", "scope", "revision", "origins", "review_sha256")}
        return settings, review["values"]["include_hidden_sources"], receipt

    def history(self, mode, params, addition=None):
        path = self.history_path(mode, params)
        if path is None or not self.values(mode, params)[2]["remember_history"]:
            return []
        rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        if addition:
            rows = [*rows[-49:], addition]
            atomic_json(path, rows)
        return rows

    def suggest(self, mode, params, action):
        """Only opted-in recent activity may generate an optional, explained suggestion."""
        values = self.values(mode, params)[2]
        if (
            action not in {"analytics", "forecast", "audit"}
            or not self.available
            or not all(
                self.learning.get(k) for k in ("enabled", "auto_learn", "behavior_enabled", "behavior_personalization")
            )
            or not values["personalize_ui"]
            or not values["remember_history"]
            or values["lock_components"]
            or not values["dynamic_components"]
            or values["preferred_component"] != "auto"
            or values["recommendation_frequency"] == "off"
        ):
            return None
        if self.data.get("rejections", {}).get(self._context_key(mode, params), {}).get(action):
            return None
        history = self.history(mode, params)
        count = sum(row.get("action") == action for row in history)
        minimum = {"broad": 2, "balanced": 3, "strict": 5}[values["recommendation_relevance"]]
        spacing = {"frequent": 1, "normal": 3, "occasional": 8}[values["recommendation_frequency"]]
        if count < minimum or (count - minimum) % spacing:
            return None
        presentation = (
            "table"
            if action == "audit"
            or not values["show_charts"]
            or action == "analytics"
            and (params.get("pivot") or params.get("rank_limit") or not params.get("dimension"))
            else "chart"
        )
        return {
            "action": action,
            "changes": {"preferred_component": presentation},
            "reason": f"Your last {len(history)} saved interactions include {count} {action} requests. "
            f"Consider a {presentation} first for this workspace. Applying it is optional.",
        }

    def _target(self, candidate, layer, mode, params):
        if layer == "global":
            return candidate["global"]
        company, workspace = _scope(params)
        if layer == "company":
            table = candidate["companies"].setdefault(company, {})
        elif layer == "workspace":
            table = candidate["workspaces"].setdefault(workspace, {})
        else:
            table = candidate["profiles"]
        return table.setdefault(mode, {})

    @staticmethod
    def _import(raw, mode, fields):
        path = Path(raw)
        if path.suffix.casefold() != ".json" or path.stat().st_size > 1048576 or not path.is_file():
            raise ValueError("Choose a small workspace profile JSON file.")
        record = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
        if not isinstance(record, dict) or record.get("mode") != mode:
            raise ValueError("Workspace profile does not match the selected mode.")
        version = record.get("schema")
        values = record.get("values")
        if type(version) is not int or version not in (1, 2):
            raise ValueError("Unsupported profile version.")
        payload = {k: v for k, v in record.items() if k != "sha256"}
        if set(payload) != (
            {"schema", "mode", "values"} if version == 1 else {"schema", "mode", "values", "factory_version"}
        ) or record.get("sha256") != digest(values if version == 1 else payload):
            raise ValueError("Workspace profile does not match the selected mode or checksum.")
        _validate(values, fields)
        if any(values.get(k) is True for k in PERMISSIONS):
            raise ValueError("Privacy permissions must be enabled directly in the app.")
        if any(k.endswith("_profile") or fields[k]["global_only"] for k in values):
            raise ValueError("Set AI provider routing and the default mode directly after import.")
        return values

    def _save(self, params, before, candidate, mode, recommendations):
        action = params.get("preset")
        layer = before["scope"]
        fields = before["fields"]
        if sum(k in params for k in ("values", "preset", "copy_from_mode", "instruction", "import_path")) != 1:
            raise ValueError("Choose one change, import, profile or instruction.")
        if action == "undo":
            undo = self.data["undo"]
            if not undo or undo.get("sha256") != digest(undo.get("state")):
                raise ValueError("No previous valid preference snapshot is available.")
            if undo["context"] != self._context_key(mode, params) or undo["scope"] != layer:
                raise ValueError("Return to the previous mode and scope to undo its change.")
            candidate.update(copy.deepcopy(undo["state"]))
            candidate["undo"] = None
            return
        if action == "reject":
            task = params.get("action")
            if task not in ("analytics", "forecast", "audit"):
                raise ValueError("Choose the suggestion to reject.")
            candidate["rejections"].setdefault(self._context_key(mode, params), {})[task] = True
            return
        target = self._target(candidate, layer, mode, params)
        if "import_path" in params:
            changes = self._import(params["import_path"], mode, fields)
            # An imported file cannot grant permissions or rebind model providers.
            for k in list(target):
                if k not in PERMISSIONS and not k.endswith("_profile") and k in fields and not fields[k]["global_only"]:
                    target.pop(k)
        elif "copy_from_mode" in params:
            if params["copy_from_mode"] is None:
                raise ValueError("Choose a source mode.")
            source = mode_name(params["copy_from_mode"])
            if layer == "global" or source == mode:
                raise ValueError("Choose a different source mode and a mode-specific destination.")
            selected = self._view(source, params, self.data)["overrides"]
            changes = {
                k: v
                for k, v in selected.items()
                if k in fields and k not in PERMISSIONS and not k.endswith("_profile") and not fields[k]["global_only"]
            }
        elif "instruction" in params:
            changes = instruction(params["instruction"], fields, before["editing"])
        elif action == "maximum":
            maximize = {
                "adaptation_level",
                "dynamic_components",
                "show_comparison_component",
                "show_scenario_component",
                "guided_actions",
                "adaptive_result_focus",
                "analytics_change_drivers",
                "analytics_distribution",
                "adaptive_layout",
                "recommendation_frequency",
                "recommendation_relevance",
                "auto_evidence",
                "show_charts",
                "adaptive_effects",
                "adaptive_ui_latency",
                "adaptive_contrast",
                "gradients",
                "material",
                "motion",
            }
            changes = {
                k: fields[k]["default"] for k in sorted(maximize) if before["editing"][k] != fields[k]["default"]
            }
        elif action == "recommended":
            changes = {
                k: v
                for k, v in recommendations.items()
                if k not in before["overrides"]
                and v != before["configured"][k]
                and k not in PERMISSIONS
                and not (k == "max_workers" and before["configured"]["worker_selection"] == "manual")
            }
        elif "values" in params:
            changes = params["values"]
        else:
            raise ValueError("Unknown settings preset.")
        _validate(changes, fields)
        for key, value in changes.items():
            if layer == "global" and key.endswith("_profile"):
                raise ValueError("Choose AI routes separately for each mode.")
            destination = candidate["global"] if fields[key]["global_only"] else target
            destination[key] = value

    def _reset(self, params, before, candidate, mode):
        for key in ("clear_history", "all_modes", "clear_forecasts"):
            if key in params and type(params[key]) is not bool:
                raise ValueError("Recovery switches must be boolean.")
        controls = {"clear_history", "all_modes", "key", "category", "clear_forecasts", "group"}
        selectors = [k for k in controls if params.get(k)]
        if len(selectors) > 1 or (not selectors and controls.intersection(params)):
            raise ValueError("Choose a single recovery action.")
        if params.get("clear_history") or params.get("clear_forecasts"):
            return
        if params.get("all_modes"):
            candidate.update(_fresh())
            return
        target = self._target(candidate, before["scope"], mode, params)
        # Removing an explicit opt-out must never silently turn activity
        # retention on through inheritance from a more general scope.
        opt_outs = {k: False for k in PERMISSIONS if target.get(k) is False and before["inherited"][k]}
        if not selectors:
            # A global profile also stores budgets hidden in deterministic
            # mode. Reset only the fields in the current editor. Resetting
            # every mode has its own cross-profile review above.
            for key in before["fields"]:
                if key not in opt_outs:
                    target.pop(key, None)
            candidate["rejections"].pop(self._context_key(mode, params), None)
            return
        fields = before["fields"]
        if "group" in params:
            if params["group"] not in ("appearance", "intelligence"):
                raise ValueError("Choose appearance or intelligence.")
            if params["group"] == "intelligence":
                candidate["rejections"].pop(self._context_key(mode, params), None)
            sections = APPEARANCE if params["group"] == "appearance" else INTELLIGENCE | {13, 19}
            keys = [k for k, f in fields.items() if f["category_id"] in sections]
        elif "category" in params:
            section = params["category"]
            keys = [
                k
                for k, f in fields.items()
                if f["category"] == section
                or str(f["category_id"]) == str(section)
                or f["category_id"] == ALIASES.get(section)
            ]
        else:
            keys = [k for k in fields if k == params["key"]]
        if not keys:
            raise ValueError("Unknown profile setting or category.")
        for key in keys:
            if key not in opt_outs:
                (candidate["global"] if fields[key]["global_only"] else target).pop(key, None)

    def _recommendations(self, view):
        device = recommend_workers(self.config)
        advice = {"max_workers": device["recommended_workers"]}
        why = {
            "max_workers": "Measured CPU and memory headroom. Automatic worker selection rechecks before each new audit."
        }
        memory = device["memory"]["available_bytes"]
        if view["configured"]["adaptive_effects"] and memory is not None and memory < 2 * 1024**3:
            for k, v in (("material", "solid"), ("motion", "reduced"), ("gradients", False)):
                advice[k] = v
                why[k] = "Less than 2 GiB available. Simpler effects can reduce display overhead."
        return advice, why

    def _preview(self, method, params, mode, before, after, candidate):
        context = self._context_key(mode, params)
        changes = []
        for key, field in before["fields"].items():
            old, new = before["effective"][key], after["effective"][key]
            if (
                old != new
                or before["saved"].get(key) != after["saved"].get(key)
                or before["configured"][key] != after["configured"][key]
            ):
                changes.append(
                    {
                        "key": key,
                        "before": old,
                        "after": new,
                        "saved": after["editing"][key],
                        "reason": after["reasons"].get(key, field["description"]),
                    }
                )
        consequences = [
            "Applies to new work. Captured runs retain their settings.",
            "Verification, remote access policy, credentials, reports and source files stay protected.",
        ]
        for change in changes:
            key = change["key"]
            if before["editing"][key] != after["editing"][key] and (
                before["editing"][key] != change["before"] or after["editing"][key] != change["after"]
            ):
                consequences.append(
                    f"{key} in {before['scope']} changes from {before['editing'][key]} to {after['editing'][key]}. "
                    "Other overrides or permissions can change the effective value."
                )
        if method == "workspace.reset" and any(
            after["saved"].get(k) is False and after["inherited"][k] for k in PERMISSIONS
        ):
            consequences.append("Explicit privacy opt-outs remain in place when a parent profile allows tracking.")
        if params.get("all_modes"):
            counts = {k: len(self.data[k]) for k in ("global", "profiles", "companies", "workspaces")}
            consequences.append(
                "All profile overrides will reset, including other modes and scopes. "
                f"{counts['profiles']} mode, {counts['companies']} company and {counts['workspaces']} workspace records."
            )
        if params.get("preset") == "undo":
            consequences.append("Restore the prior workspace snapshot including its prior permission choices.")
        if params.get("all_modes") or params.get("preset") == "undo":
            # Include every other affected profile. A quiet current screen
            # must not hide resets outside the active mode or company.
            previous, upcoming = dict(_other_overrides(self.data)), dict(_other_overrides(candidate))
            company, workspace = _scope(params)
            for i, identifier in enumerate(sorted(set(previous) | set(upcoming)), 1):
                scope, other_mode, context_id = identifier
                if (
                    scope == before["scope"]
                    and mode == other_mode
                    and context_id == {"mode": None, "company": company, "workspace": workspace}.get(scope)
                ):
                    continue
                old_profile, new_profile = previous.get(identifier, {}), upcoming.get(identifier, {})
                for key in sorted(old_profile.keys() | new_profile.keys()):
                    if scope == before["scope"] == "global" and key in before["fields"]:
                        continue
                    if old_profile.get(key) != new_profile.get(key):
                        changes.append(
                            {
                                "key": f"global {key}" if scope == "global" else f"{other_mode} {scope} {i} {key}",
                                "before": old_profile.get(key),
                                "after": new_profile.get(key),
                                "reason": "Saved override outside the active profile.",
                            }
                        )
                        if key in PERMISSIONS and new_profile.get(key):
                            consequences.append(
                                "A saved permission for " + key + " will be restored in another profile."
                            )
        if params.get("preset") == "reject":
            consequences.append("Stop showing this suggestion for the active scope until reset or undo.")
        for key, label in (
            ("clear_history", "saved workspace conversations"),
            ("clear_forecasts", "tracked forecasts"),
        ):
            if params.get(key):
                consequences.append("Permanently remove " + label + " in the current scope. This cannot be undone.")
        for change in changes:
            if change["key"] in PERMISSIONS or change.get("saved", change["after"]) != change["after"]:
                consequences.append(change["key"] + " — " + change["reason"])
        # Bind the exact proposed state, operation, active account, scope and
        # reviewed revision. No prior preview can authorize a different change.
        args = {k: v for k, v in params.items() if k not in ("preview", "confirmation")}
        token = digest(
            [FACTORY_VERSION, _namespace(self.learning), context, mode, method, args, self.data, candidate, changes]
        )
        return {"token": token, "changes": changes, "consequences": consequences, "scope": before["scope"]}

    def _runtime_change(self, params, mode):
        if set(params) & {"clear_history", "clear_forecasts", "all_modes", "key", "category"}:
            raise ValueError("Choose only the shared runtime limits operation.")
        if (
            self.app.active
            or self.app.workspace_cancel is not None
            or self.app.intelligence_busy
            or self.app.reconfiguring
            or self.app.local_models.is_busy
            or (self.app.ml_provisioner is not None and self.app.ml_provisioner.busy)
        ):
            raise ValueError("Finish the current task before changing shared execution limits.")
        change = RuntimeChange(self.app.store.path, self.root, params["group"] == "runtime_undo")
        if any(self.config[key] != value for key, value in change.previous.items()):
            raise ValueError("Reload the shared runtime settings and review again.")
        args = {k: v for k, v in params.items() if k not in ("preview", "confirmation")}
        token = digest(
            [
                FACTORY_VERSION,
                "shared-runtime",
                _namespace(self.learning),
                mode,
                args,
                self.data,
                change.current,
                change.candidate,
                change.changes,
            ]
        )
        request = {k: v for k, v in args.items() if k != "group"}
        if params.get("preview"):
            result = self.dispatch("workspace.settings", request)
            result["preview"] = {
                "scope": "application",
                "token": token,
                "changes": change.changes,
                "consequences": [
                    "Shared runtime limits apply across all modes and users on this installation.",
                    "Existing runs and saved global, mode, company and workspace overrides stay unchanged.",
                    "Providers, endpoints, credentials, permissions, learning, updates and reports stay unchanged.",
                    (
                        "This consumes the previous runtime recovery record."
                        if change.undo
                        else "Undo is available only while shared settings still match the restored configuration."
                    ),
                ],
            }
            return result
        if params.get("confirmation") != token:
            raise ValueError("Review this exact change to shared runtime limits before applying it.")
        # Validate and prepare the entire response before the one commit point.
        original = self.config
        self.config = {**original, **change.proposed}
        try:
            result = self.dispatch("workspace.settings", request)
            learning, available = self.app._capture_learning()
            if not available or _namespace(learning) != _namespace(self.learning) or self._load() != self.data:
                raise ValueError("The active account or workspace changed. Review the settings again.")
            change.commit()
        except Exception:
            self.config = original
            raise
        if change.changes:
            result["runtime_undo_available"] = not change.undo
        return result

    def dispatch(self, method, params):
        controls = {
            "mode",
            "scope",
            "workspace_id",
            "company",
            "level",
            "search",
            "preview",
            "confirmation",
            "revision",
        }
        supported = {
            "workspace.settings": {"export_path"},
            "workspace.save": {"values", "preset", "action", "import_path", "copy_from_mode", "instruction", "shared_settings"},
            "workspace.reset": {"key", "category", "all_modes", "clear_history", "clear_forecasts", "group"},
        }
        if (
            method not in supported
            or set(params) - controls - supported[method]
            or ("mode" in params and params["mode"] is None)
        ):
            raise ValueError("Unknown or incompatible workspace operation.")
        mode = requested_mode(params, self.default_mode)
        if method == "workspace.reset" and params.get("group") == "maximum_application":
            return restore_application(self, params, mode)
        if ((method == "workspace.save" and "shared_settings" in params)
                or (method == "workspace.reset" and params.get("group") in ("aicl_tuning", "alia_resources"))):
            return reviewed_change(self, method, params, mode)
        before = self._view(mode, params, self.data)
        fields = before["fields"]
        items, sections = search(
            fields,
            catalog(fields, self.config, self.learning if self.available else None),
            params.get("search", ""),
            params.get("level", "expert"),
        )
        advice, explanations = self._recommendations(before)
        extra = {}
        view = before
        if method != "workspace.settings":
            if self.path is None:
                raise ValueError("Restore your local learning namespace before saving workspace preferences.")
            if type(params.get("preview", False)) is not bool:
                raise ValueError("Preview must be a boolean.")
            if "revision" in params and (
                type(params["revision"]) is not int or params["revision"] != self.data["revision"]
            ):
                raise ValueError("Workspace preferences have changed. Reload the previous draft.")
            if method == "workspace.reset" and params.get("group") in ("runtime", "runtime_undo"):
                return self._runtime_change(params, mode)
            candidate = copy.deepcopy(self.data)
            if method == "workspace.save":
                self._save(params, before, candidate, mode, advice)
            elif method == "workspace.reset":
                self._reset(params, before, candidate, mode)
            else:
                raise ValueError("Unknown workspace operation.")
            _prune(candidate)
            _validate_schedules(candidate)
            after = self._view(mode, params, candidate)
            preview = self._preview(method, params, mode, before, after, candidate)
            if params.get("preview"):
                extra["preview"] = preview
            else:
                guarded = any(
                    k in params for k in ("group", "preset", "copy_from_mode", "instruction", "confirmation")
                ) or params.get("all_modes")
                if guarded and params.get("confirmation") != preview["token"]:
                    raise ValueError(
                        "Review this exact change first. The profile or proposed settings may have changed."
                    )
                if (
                    self.path.name == "profiles.json" and (self.root / "profiles-v2.json").exists()
                ) or self._load() != self.data:
                    raise ValueError("Workspace preferences have changed. Reload and review your changes.")
                if params.get("clear_history"):
                    self.history_path(mode, params).unlink(missing_ok=True)
                elif params.get("clear_forecasts"):
                    for path in self.outlook_dir(mode, params).glob("*.json"):
                        path.unlink()
                elif _preferences(candidate) != _preferences(self.data):
                    if params.get("preset") != "undo":
                        old = _preferences(self.data)
                        candidate["undo"] = {
                            "state": old,
                            "sha256": digest(old),
                            "context": self._context_key(mode, params),
                            "scope": before["scope"],
                        }
                    candidate.update(revision=self.data["revision"] + 1, factory_version=FACTORY_VERSION)
                    destination = self.root / "profiles-v2.json"
                    atomic_json(destination, candidate)
                    self.path, self.data = destination, candidate
                    self.default_mode = mode_name(candidate["global"].get("default_mode", "deterministic"))
                    view = after
        elif params.get("export_path"):
            path = Path(params["export_path"])
            if path.suffix.casefold() != ".json":
                raise ValueError("Choose a new JSON filename for your settings profile.")
            values = {
                k: v
                for k, v in before["overrides"].items()
                if k not in PERMISSIONS and not k.endswith("_profile") and not before["fields"][k]["global_only"]
            }
            payload = {"schema": 2, "factory_version": FACTORY_VERSION, "mode": mode, "values": values}
            raw = canonical({**payload, "sha256": digest(payload)})
            if len(raw.encode()) > 1048576:
                raise ValueError("Settings export exceeds the 1 MiB profile limit.")
            with path.open("x", encoding="utf-8") as file:
                file.write(raw)
        view.pop("fields")
        # The native selector must be able to display a retired provider. Do
        # this only after validation, never in the schema for incoming writes.
        for item in items:
            key = item["key"]
            if key.endswith("_profile") and view["editing"][key] not in item["options"]:
                item["options"].append(view["editing"][key])
        undo = self.data.get("undo")
        return dict(
            version=2,
            factory_version=FACTORY_VERSION,
            mode=mode,
            revision=self.data["revision"],
            runtime_undo_available=can_recover(self.app.store.path, self.root),
            factory_reset_progress=factory_progress(self),
            undo_available=bool(
                undo and undo["context"] == self._context_key(mode, params) and undo["scope"] == view["scope"]
            ),
            schema=items,
            categories=sections,
            shared_configuration=shared_catalog(self.app, self.learning, self.available,
                                               policy=getattr(self, "_shared_policy_preview", None)),
            recommended=advice,
            recommendation_reasons=explanations,
            history=self.history(mode, params),
            persistence=self.available,
            **view,
            **extra,
        )
