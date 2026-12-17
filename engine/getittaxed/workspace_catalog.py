"""Public, versioned workspace settings metadata. No secret values or live model requests."""

from __future__ import annotations

import re

from .config import DEFAULTS
from .modes import MODES, mode_name
from .forecast_models import MODELS

FACTORY_VERSION = "0.8.3-maximum.1"
RUNTIME = (
    "worker_selection",
    "max_workers",
    "task_timeout_seconds",
    "run_timeout_seconds",
    "planning_page_selection",
    "planning_page_bytes",
    "max_tool_calls",
    "max_tokens_per_run",
)
ROLES = ("planner", "verifier", "repair")
FREQUENCIES = (
    "daily",
    "weekly",
    "monthly",
    "quarterly",
    "yearly",
    "minutely",
    "hourly",
    "fortnightly",
    "half_yearly",
    "financial_year",
    "rolling",
    "custom",
    "auto",
)
LEVELS = ("simple", "advanced", "expert")
PERMISSIONS = frozenset({"personalize_ui", "remember_history", "track_forecasts"})
APPEARANCE = frozenset(range(2, 11))
INTELLIGENCE = frozenset({11, 12, 14, 15, 16, 18})

# Descriptions link parameters managed by an existing, dedicated editor to that
# editor. Invariants are deliberately discoverable without a setting to disable them.
_SECTIONS = [
    ("General preferences", "Workspace", "Choose the starting execution mode for a new workspace."),
    ("Appearance and themes", "Workspace", "Follow your device or choose fixed or scheduled colours."),
    ("Colors and accents", "Workspace", "Use the device accent, custom colours and adaptive contrast."),
    (
        "Transparency and blur",
        "Workspace",
        "Adjust surface materials and depth within device and accessibility limits.",
    ),
    ("Typography", "Workspace", "Adjust the font family, size, weight and text scaling."),
    ("Layout and density", "Workspace", "Adjust spacing, navigation width and content layout."),
    ("Animations and motion", "Workspace", "Choose motion intensity or follow the device preference."),
    ("Accessibility", "Workspace", "Change contrast, keyboard focus and the size of interaction targets."),
    ("Language and localization", "Workspace", "Choose a formatting region and text direction."),
    ("Display and multi-monitor", "Workspace", "Restore window placement where the display is available."),
    ("AIUX adaptation", "Workspace", "Adjust intelligent assistance without changing calculation rules."),
    ("Dynamic UI generation", "Workspace", "Control contextual components and automatic layout changes."),
    ("Conversational workspace", "Workspace", "Ask about current results and choose a preferred answer format."),
    ("Personalization", "Workspace", "Allow recommendations from authorized local interactions."),
    ("Recommendations", "Workspace", "Control how frequently suggestions appear and how they are presented."),
    ("Navigation and shortcuts", "Workspace", "Preserve your navigation choices against automatic changes."),
    ("Charts and visualization", "Workspace", "Adjust chart selection, labels, display units, currency and precision."),
    ("Dashboard customization", "Workspace", "Save layout preferences and lock generated components."),
    ("Notifications", "Workspace", "Choose whether to expand contextual evidence. Material warnings stay visible."),
    ("Interaction history", "Workspace", "Manage optional local question history and forecast tracking."),
    ("Full Deterministic mode", "Audit", MODES["deterministic"]["description"]),
    ("Partial Agentic mode", "Audit", MODES["hybrid"]["description"]),
    ("Full Agentic mode", "Audit", MODES["agentic"]["description"]),
    ("Audit execution", "Audit", "Set audit time budgets and review the current template and output folder."),
    ("Source discovery and indexing", "Audit", "Choose sources, extra roots and hidden file coverage."),
    ("Financial verification", "Audit", "Independent calculation and evidence checks are mandatory in every mode."),
    (
        "Report publication",
        "History",
        "Review verified results and partial workbooks, export reports and inspect evidence.",
    ),
    ("UBAE business analytics", "Workspace", "Select measures, grouping dimensions, filters, dates and source roles."),
    ("UFE universal forecasting", "Workspace", "Choose granularity, horizon, model and a business calendar."),
    (
        "Scenario simulation and optimization",
        "Workspace",
        "Explore hypothetical changes and simulation counts separately from observations.",
    ),
    ("AI providers", "Providers", "Configure authorized local or remote provider profiles and protocols."),
    (
        "Credentials and endpoints",
        "Providers",
        "Manage endpoint addresses and private credentials in their dedicated editor.",
    ),
    ("Model selection and routing", "Providers", "Assign saved models to planner, verifier and repair tasks."),
    (
        "Reasoning and generation",
        "Providers",
        "Configure model reasoning, token limits and provider-specific parameters.",
    ),
    ("Local models and runtimes", "Local models", "Inspect installed runtimes and available local models."),
    ("AICL algorithm configuration", "Learning", "Review algorithm choices, parameters and evaluation settings."),
    ("ALIA autonomous intelligence", "Learning", "Inspect agent permissions and authorized learning strategies."),
    ("Training and evaluation", "Learning", "Control forecast training and held-out evaluation windows."),
    ("Memory and knowledge", "Audit memory", "Review retained methods and evidence before allowing reuse."),
    ("Background learning", "Learning", "Manage opt-in learning, idle conditions, resource budgets and retries."),
    ("Hardware and acceleration", "Runtime", "Inspect processor, memory and available accelerator information."),
    ("Performance and parallelism", "Runtime", "Use measured worker capacity or set manual execution budgets."),
    ("Storage and cache", "Learning", "Choose learning storage limits and retained model counts."),
    ("Network policy", "Runtime", "Manage offline access and explicit authorization for remote AI."),
    ("Privacy and security", "Runtime", "Review permissions without exposing stored secrets."),
    ("Diagnostics and logging", "Diagnostics", "Export redacted diagnostic data only when requested."),
    ("Updates and maintenance", "Updates", "Check signed updates, maintenance options and installation status."),
    ("Settings profiles and backup", "Workspace", "Duplicate, import and export compatible workspace preferences."),
    ("Factory restoration", "Workspace", "Preview a reset for a setting, group, mode or all workspace profiles."),
    (
        "Recovery and compatibility",
        "Updates",
        "Undo the latest preference change or manage startup rollback separately.",
    ),
]
ALIASES = {
    "Forecast": 29,
    "General": 1,
    "Appearance": 2,
    "Evaluation": 38,
    "Analysis": 28,
    "Source discovery": 25,
    "AI routing": 33,
    "Privacy": 20,
    "Scenarios": 30,
    "Performance": 42,
}
AGENT_KEYS = {
    "max_tokens_per_run",
    "max_tool_calls",
    "planning_page_selection",
    "planning_page_bytes",
    *(role + "_profile" for role in ROLES),
}


def schema(mode, config):
    mode_name(mode)
    fields = {}

    def add(
        key,
        default,
        section,
        description,
        options=(),
        *,
        bounds=None,
        unit="",
        dependencies=(),
        level="advanced",
        minimum_nonzero=None,
        label=None,
    ):
        if key in AGENT_KEYS and mode == "deterministic":
            return
        if key in fields or level not in LEVELS or not description:
            raise ValueError("Invalid setting metadata")
        field = {
            "key": key,
            "default": default,
            "category_id": section,
            "category": _SECTIONS[section - 1][0],
            "description": description,
            "label": label or key.replace("_", " ").capitalize(),
            "level": level,
            "unit": unit,
            "depends_on": list(dependencies),
            "factory_version": FACTORY_VERSION,
            "modes": ["hybrid", "agentic"] if key in AGENT_KEYS else list(MODES),
            "global_only": key == "default_mode",
            "requires_consent": key in PERMISSIONS,
            "type": "choice" if options else {int: "int", bool: "bool", str: "str"}[type(default)],
        }
        if options:
            field["options"] = list(options)
        if bounds:
            field.update(min=bounds[0], max=bounds[1])
        if minimum_nonzero:
            field["min_nonzero"] = minimum_nonzero
        fields[key] = field

    add("default_mode", "deterministic", 1, "Mode for opening a new workspace or audit.", MODES, level="simple")
    add(
        "theme",
        "system",
        2,
        "Follow the OS or choose a fixed or scheduled theme.",
        ("system", "light", "dark", "scheduled"),
        level="simple",
    )
    for key, start in (("light_hour", 7), ("dark_hour", 19)):
        add(
            key,
            start,
            2,
            "Local hour when this scheduled theme starts.",
            bounds=(0, 23),
            unit="hour",
            dependencies=("theme",),
        )
    add("accent", "#3956DC", 3, "Use system or a custom #RRGGBB accent colour.", level="simple")
    for key in ("surface_color", "text_color", "background_color"):
        add(key, "auto", 3, "Use auto or a custom #RRGGBB colour. Accessibility contrast takes precedence.")
    add("adaptive_contrast", True, 3, "Improve contrast automatically when the palette changes.")
    add(
        "material",
        "auto",
        4,
        "Automatic surfaces use supported effects with an opaque fallback.",
        ("auto", "solid", "glass", "tint"),
    )
    for key, default, low, high, desc in (
        ("opacity_pct", 92, 75, 100, "Surface opacity. Readability takes priority."),
        ("blur_pct", 60, 0, 100, "Requested depth of background diffusion on supported surfaces."),
        ("shadow_depth", 3, 0, 12, "Visual depth of raised surfaces."),
        ("corner_radius", 12, 0, 24, "Rounding for panel corners."),
        ("border_width", 1, 0, 5, "Width of panel borders."),
    ):
        add(key, default, 4, desc, bounds=(low, high), unit="%" if key.endswith("_pct") else "px")
    add("gradients", True, 4, "Use subtle transitions between surface colours.")
    add("adaptive_effects", True, 4, "Reduce optional visual effects under resource pressure.")
    add("adaptive_ui_latency", True, 4, "Adjust optional effects after repeated measured interface delays; restore visual quality when responsive.", dependencies=("adaptive_effects",))
    add("font_family", "system", 5, "Use system or the name of an installed font.")
    add("font_size", 14, 5, "Base interface text size before scaling.", bounds=(10, 40), unit="px", level="simple")
    add("font_weight", "normal", 5, "Default emphasis for interface text.", ("normal", "medium", "bold"))
    add(
        "text_scale_pct",
        0,
        5,
        "Zero follows the device. Manual scaling starts at 80%.",
        bounds=(0, 200),
        minimum_nonzero=80,
        unit="%",
    )
    add("density", "comfortable", 6, "Space between controls.", ("comfortable", "compact", "spacious"), level="simple")
    add("spacing", 8, 6, "Space between items in a row.", bounds=(0, 24), unit="px")
    add("padding", 12, 6, "Interior panel spacing.", bounds=(0, 32), unit="px")
    add("sidebar_width", 220, 6, "Preferred width of expanded navigation.", bounds=(150, 450), unit="px")
    add("sidebar_collapsed", False, 6, "Start with compact navigation.")
    add(
        "motion",
        "auto",
        7,
        "Respect platform preferences or choose a motion policy.",
        ("auto", "full", "reduced", "off"),
        level="simple",
    )
    add("motion_pct", 60, 7, "Strength of enabled transitions.", bounds=(0, 100), unit="%", dependencies=("motion",))
    add("high_contrast", False, 8, "Use the high contrast palette.", level="simple")
    add("follow_accessibility", True, 8, "Honor supported system accessibility preferences.")
    add("focus_width", 2, 8, "Keyboard focus indicator width.", bounds=(1, 6), unit="px")
    add("target_size", 36, 8, "Minimum size for an interaction target.", bounds=(24, 60), unit="px")
    add(
        "locale",
        "system",
        9,
        "Display dates and numbers using regional conventions.",
        ("system", "en-US", "en-GB", "fi-FI", "hi-IN", "ar-SA", "fr-FR", "de-DE", "ja-JP", "es-ES"),
    )
    add("direction", "auto", 9, "Text reading direction.", ("auto", "ltr", "rtl"))
    add("restore_window", True, 10, "Restore window position and size on supported displays.")
    add(
        "adaptation_level",
        "maximum",
        11,
        "Set the upper limit on intelligent interface changes.",
        ("static", "minimal", "balanced", "advanced", "maximum"),
        level="simple",
    )
    add(
        "dynamic_components",
        True,
        12,
        "Generate interactive components from checked results.",
        dependencies=("adaptation_level",),
        level="simple",
    )
    add(
        "adaptive_layout",
        True,
        12,
        "Adapt unlocked layouts to the current task.",
        dependencies=("adaptation_level", "lock_layout"),
    )
    add("adaptive_result_focus", True, 12, "Start with task-relevant result sections; open others when needed.", dependencies=("adaptive_layout",))
    add("guided_actions", True, 15, "Show context-aware shortcuts to applicable result sections.", dependencies=("dynamic_components",))
    add("show_comparison_component", True, 12, "Generate a period-comparison workspace when checked comparisons exist.", dependencies=("dynamic_components",))
    add("show_scenario_component", True, 12, "Offer receipt-bound what-if previews when a checked forecast is available.", dependencies=("dynamic_components",))
    add(
        "preferred_component",
        "auto",
        13,
        "Preferred presentation when compatible with the result.",
        ("auto", "table", "chart", "cards", "comparison", "scenario"),
        dependencies=("dynamic_components",),
    )
    add(
        "personalize_ui",
        False,
        14,
        "Suggest favorites from permitted local history. Also requires behavior learning permission.",
        dependencies=("remember_history",),
    )
    add(
        "recommendation_frequency",
        "frequent",
        15,
        "How often eligible suggestions appear.",
        ("off", "occasional", "normal", "frequent"),
        dependencies=("adaptation_level",),
    )
    add(
        "recommendation_relevance",
        "broad",
        15,
        "Evidence needed before suggesting a favorite.",
        ("strict", "balanced", "broad"),
    )
    add("recommendation_style", "inline", 15, "How contextual recommendations appear.", ("inline", "cards", "compact"))
    add("lock_navigation", False, 16, "Preserve user-selected navigation against automation.")
    add("show_charts", True, 17, "Include visualizations beside the exact result values.", level="simple")
    for key, options, desc in (
        ("chart_type", ("auto", "bars", "line", "dots"), "Choose a chart automatically or use a preferred type."),
        ("chart_palette", ("auto", "accessible", "monochrome"), "Series colours and non-colour cues."),
        ("chart_axis", ("zero", "fit"), "Start at zero or fit the plotted series."),
        ("chart_unit", ("raw", "thousands", "millions"), "Scale only the displayed values."),
        ("chart_series", ("all", "values", "intervals"), "Choose point values or uncertainty series."),
    ):
        add(key, options[0], 17, desc, options, dependencies=("show_charts",))
    add(
        "chart_precision",
        -1,
        17,
        "Decimal places for displayed values. Use -1 for original precision.",
        bounds=(-1, 12),
        dependencies=("show_charts",),
    )
    add(
        "chart_currency",
        "",
        17,
        "Optional unit label, up to 8 characters. No currency conversion.",
        dependencies=("show_charts",),
    )
    add("chart_legend", True, 17, "Show the series legend.", dependencies=("show_charts",))
    add("chart_labels", True, 17, "Show point labels.", dependencies=("show_charts",))
    add("lock_layout", False, 18, "Preserve your selected layout against automatic rearrangement.")
    add("lock_components", False, 18, "Preserve component choices against automatic changes.")
    add(
        "dashboard_layout",
        "",
        18,
        "Saved component order, size and pin state. Use component controls to edit.",
        level="expert",
    )
    add("auto_evidence", True, 19, "Automatically present evidence when available.")
    add("remember_history", False, 20, "Save recent questions and summaries locally for this profile.", level="simple")
    add("track_forecasts", False, 20, "Save local forecasts for later comparison. Requires authorized learning.")
    add(
        "include_hidden_sources",
        True,
        25,
        "Include hidden files and directories. Exclusions remain visible in the inventory.",
    )
    add(
        "frequency",
        "auto",
        29,
        "Infer the available data interval or select an explicit calendar.",
        FREQUENCIES,
        level="simple",
    )
    add(
        "horizon",
        0,
        29,
        "Zero recommends a horizon. Calendar, memory and time constraints apply.",
        bounds=(0, 2147483647),
        unit="periods",
        level="simple",
    )
    add("analytics_change_drivers", True, 28, "Explain observed period changes using exact group contributions.", level="advanced")
    add("analytics_distribution", True, 28, "Show exact quantiles, variability and review leads.", level="advanced")
    add("confidence_pct", 90, 29, "Requested prediction interval. Coverage is estimated.", bounds=(1, 99), unit="%")
    add(
        "forecast_model",
        "auto",
        29,
        "Compare eligible models chronologically or choose a method.",
        ("auto", "ensemble", *MODELS),
    )
    add("fiscal_month", 1, 29, "First month of the financial year.", bounds=(1, 12))
    add(
        "rolling_days",
        7,
        29,
        "Length of a rolling window.",
        bounds=(1, 3652059),
        unit="days",
        dependencies=("frequency",),
    )
    add(
        "interval_size",
        1,
        29,
        "Size of a regular custom period.",
        bounds=(1, 2147483647),
        dependencies=("interval_unit",),
    )
    add(
        "interval_unit",
        "day",
        29,
        "Base unit for custom intervals.",
        ("minute", "hour", "day", "week", "month", "quarter", "year"),
    )
    add("interval_anchor", "", 29, "Optional ISO start date or local timestamp for custom intervals.", level="expert")
    add("working_days", "1,2,3,4,5,6,7", 29, "Comma-separated ISO weekday numbers, Monday 1 through Sunday 7.")
    add("holidays", "", 29, "Excluded calendar days as comma-separated ISO dates.", level="expert")
    add("custom_boundaries", "", 29, "Strictly increasing ISO period ends separated by commas.", level="expert")
    add("frequencies", "", 29, "Additional simultaneous calendar resolutions separated by commas.", level="expert")
    add("scenario_pct", 0, 30, "Change applied only to the hypothetical forecast.", bounds=(-100, 1000000), unit="%")
    add(
        "simulations", 1000, 30, "Number of simulated paths for risk estimates.", bounds=(1, 100000), unit="simulations"
    )
    add("error_metric", "mae", 38, "Rank forecast candidates by chronological selection error, before the independent holdout.", ("mae", "rmse"))
    add("forecast_selection_leads", 0, 38, "Model selection across multiple forecast leads. Zero selects an evidence-aware range; explicit values are limited by observed selection targets.", bounds=(0, 256), unit="leads")
    add("forecast_baseline_policy", "report", 38, "Show all evaluated estimates or require the final holdout to equal or beat the naive baseline.", ("report", "not_worse_than_baseline"))
    add("forecast_min_coverage_pct", 0, 38, "Optional minimum final holdout interval coverage at the first forecast lead. Zero reports without rejecting.", bounds=(0, 100), unit="%")
    add("forecast_lag_count", 3, 38, "Number of preceding observations used by fitted lag models.", bounds=(1, 12), unit="periods")
    add("forecast_neighbors", 5, 38, "Number of nearest observed analogs for lag KNN.", bounds=(1, 32))
    add("forecast_ridge_pct", 5, 38, "Regularization strength for the multi-lag ridge model.", bounds=(1, 100), unit="%")
    for key, low, high, default, minimum, unit, desc in (
        ("backtest_windows", 0, 256, 0, 2, "periods", "Rolling validation periods."),
        ("calibration_windows", 0, 256, 0, 2, "periods", "Periods reserved for interval calibration."),
        ("selection_windows", 0, 256, 0, 2, "periods", "Periods reserved for model selection."),
        ("season_length", 0, 2147483647, 0, 2, "periods", "Periods per seasonal cycle."),
        ("training_window", 0, 2147483647, 0, 4, "periods", "Maximum history for each fit."),
        ("moving_window", 1, 2147483647, 3, None, "periods", "Recent observations in a moving average."),
        ("ml_window", 4, 8192, 256, None, "periods", "Most recent observations available per learning fit."),
        ("epochs", 1, 100, 5, None, "passes", "Training passes per neural fit."),
        ("seed", 0, 2147483647, 17, None, "", "Reproducible model and simulation seed."),
        ("training_budget_seconds", 1, 86400, 120, None, "seconds", "Maximum time for model training and evaluation."),
    ):
        if minimum:
            desc += f" Zero selects automatic. Manual values start at {minimum}."
        add(key, default, 38, desc, bounds=(low, high), minimum_nonzero=minimum, unit=unit, level="expert")
    for key, low, high, desc, unit in (
        ("max_workers", 1, 2147483647, "Manual parallel worker count.", "workers"),
        ("task_timeout_seconds", 1, 604800, "Deadline for a single task.", "seconds"),
        ("run_timeout_seconds", 1, 604800, "Deadline for the full execution.", "seconds"),
        ("planning_page_bytes", 2048, 65536, "Budget for evidence on a planning page.", "bytes"),
        ("max_tokens_per_run", 1, 2147483647, "Total model token allowance for a new run.", "tokens"),
        ("max_tool_calls", 1, 2147483647, "Maximum model tool calls.", "calls"),
    ):
        deps = {"max_workers": ("worker_selection",), "planning_page_bytes": ("planning_page_selection",)}
        add(
            key,
            DEFAULTS[key],
            24 if key.endswith("_seconds") else 42,
            desc + " Retained audits keep their original budgets.",
            bounds=(low, high),
            dependencies=deps.get(key, ()),
            unit=unit,
        )
        if key in ("task_timeout_seconds", "run_timeout_seconds"):
            fields[key]["type"] = "number"
    add(
        "worker_selection",
        "automatic",
        42,
        "Choose safe concurrency from measured device limits or a manual count.",
        ("automatic", "manual"),
    )
    add(
        "planning_page_selection",
        "automatic",
        42,
        "Use the model context budget or a manual page size.",
        ("automatic", "manual"),
    )
    for role in ROLES:
        add(
            role + "_profile",
            "(inherit)",
            33,
            f"Use a saved authorized provider for the {role} role.",
            ("(inherit)", *(p["id"] for p in config["profiles"])),
        )
    return fields


def catalog(fields, config=None, learning=None):
    """Include actual dedicated-editor controls without echoing paths, account IDs or secrets."""
    from .intelligence.store import DEFAULTS as learning_defaults

    result = [
        {
            "id": n,
            "label": title,
            "description": desc,
            "destination": dest,
            "controls": [],
            "keys": [key for key, field in fields.items() if field["category_id"] == n],
        }
        for n, (title, dest, desc) in enumerate(_SECTIONS, 1)
    ]

    def control(section, key, initial, current):
        if type(current) is type(initial):
            result[section - 1]["controls"].append(
                {
                    "key": key,
                    "label": key.replace("_", " ").replace(".", " · ").capitalize(),
                    "factory_version": FACTORY_VERSION,
                    "default": initial,
                    "effective": current,
                }
            )

    if learning:
        for key, initial in learning_defaults.items():
            if key == "version" or (type(initial) not in (int, float, bool) and key != "selection_mode"):
                continue
            if key.startswith("background_"):
                section = 40
            elif key.startswith("behavior_"):
                section = 14
            elif key.startswith("strategy_"):
                section = 37
            elif key in ("max_state_bytes", "max_events", "max_models"):
                section = 43
            elif any(word in key for word in ("memory", "resource", "acceleration", "gpu", "vram")):
                section = 41
            elif key.startswith(("source_", "sample_")):
                section = 25
            elif "training" in key or key in ("holdout_fraction", "min_improvement", "replay_groups"):
                section = 38
            else:
                section = 36
            control(section, key, initial, learning.get(key))
    if config:
        for key in ("network_mode", "allow_remote_ai"):
            control(44 if key == "network_mode" else 45, key, DEFAULTS[key], config.get(key))
        for group, section, selected in (
            ("model_discovery", 31, ("auto_refresh", "auto_capabilities", "refresh_minutes")),
            ("updates", 47, ("auto_check", "auto_download")),
        ):
            for key in selected:
                control(section, group + "." + key, DEFAULTS[group][key], config.get(group, {}).get(key))
    for category in result:
        if category["controls"]:
            category["description"] += " " + ", ".join(item["label"] for item in category["controls"]) + "."
    return result


_SYNONYMS = {
    "text size": "font_size",
    "type size": "font_size",
    "larger text": "font_size",
    "bigger text": "font_size",
    "smaller text": "font_size",
    "font": "font_family",
    "text bigger": "font_size",
    "text larger": "font_size",
    "text smaller": "font_size",
    "appearance": "theme",
    "dark mode": "theme",
    "light mode": "theme",
    "accent color": "accent",
    "animations": "motion",
    "animation": "motion",
    "intelligent adaptation": "adaptation_level",
    "dynamic component generation": "dynamic_components",
    "layout adaptation": "adaptive_layout",
    "recommendations": "recommendation_frequency",
    "charts": "show_charts",
    "contrast": "high_contrast",
    "forecast horizon": "horizon",
    "forecast frequency": "frequency",
    "confidence": "confidence_pct",
    "confidence level": "confidence_pct",
    "workers": "max_workers",
    "text scaling": "text_scale_pct",
    "personalization": "personalize_ui",
}
_FILLERS = {
    "how",
    "do",
    "i",
    "change",
    "where",
    "can",
    "edit",
    "please",
    "show",
    "me",
    "the",
    "is",
    "to",
    "a",
    "for",
    "my",
    "would",
    "like",
    "set",
    "adjust",
    "make",
    "use",
    "find",
    "settings",
    "and",
}
_ACCENTS = {
    "blue": "#2563EB",
    "green": "#15803D",
    "teal": "#0F766E",
    "purple": "#7C3AED",
    "red": "#B91C1C",
    "orange": "#C2410C",
    "pink": "#BE185D",
    "indigo": "#4F46E5",
}


def search(fields, categories, query, level):
    if level not in LEVELS or not isinstance(query, str) or len(query) > 512:
        raise ValueError("Choose a settings view and a short search phrase.")
    words = [w for w in re.findall(r"\w+", query.casefold()) if w not in _FILLERS]
    words = [{"colour": "color", "colours": "colors", "fonts": "font"}.get(w, w) for w in words]
    target = _SYNONYMS.get(" ".join(words))

    def matches(item):
        text = " ".join(
            str(item.get(k, "")) for k in ("key", "label", "description", "category", "options", "unit")
        ).casefold()
        return all(word in text for word in words)

    items = [
        f
        for f in fields.values()
        if LEVELS.index(f["level"]) <= LEVELS.index(level) and (f["key"] == target or matches(f))
    ]
    groups = {f["category_id"] for f in items}
    return items, [c for c in categories if c["id"] in groups or matches(c)]


def instruction(text, fields, current):
    """Recognize complete local commands. Never infer a partial instruction or call a model."""
    if not isinstance(text, str) or len(text) > 512:
        raise ValueError("Use a short settings request.")
    text = " ".join(text.strip().rstrip(".!?").casefold().split())
    text = re.sub(r"^(?:please |i would like to |can you |could you )", "", text)
    # A persistence request at the end means save this preference set. It
    # grants neither conversation retention nor behavioral-learning consent.
    text = re.sub(r"(?:,? and |, )remember these settings for future audits$", "", text)
    if " and " in text or "," in text:
        changes = {}
        for clause in re.split(r", *(?:and )?| and ", text):
            part = instruction(clause, fields, current)
            if changes.keys() & part.keys():
                raise ValueError("Specify each setting only once per request.")
            changes.update(part)
        return changes
    names = {**_SYNONYMS, **{k.replace("_", " "): k for k in fields}}
    if (match := re.fullmatch(r"(?:use|set) (?:a |an )?([a-z]+) accent(?: colou?r)?", text)) and match[1] in _ACCENTS:
        return {"accent": _ACCENTS[match[1]]}
    if text in ("reduce motion", "reduce animations", "reduce visual animations", "use reduced motion"):
        return {"motion": "reduced"}
    if match := re.fullmatch(r"(increase|decrease) (?:the |my )?(?:font|text) size", text):
        return {"font_size": current["font_size"] + (1 if match[1] == "increase" else -1)}
    if match := re.fullmatch(r"make (?:my |the )?(?:tables|interface|layout) more (compact|spacious)", text):
        return {"density": match[1]}
    if match := re.fullmatch(r"make (?:my |the )?(?:interface|theme) (dark|light|compact|comfortable|spacious)", text):
        return {"theme" if match[1] in ("dark", "light") else "density": match[1]}
    if match := re.fullmatch(r"(?:set|use|switch to|enable) (dark|light|system) (?:mode|theme)", text):
        return {"theme": match[1]}
    if match := re.fullmatch(r"(?:make |use )?(?:the )?text (bigger|larger|smaller)", text):
        return {"font_size": current["font_size"] + (-1 if match[1] == "smaller" else 1)}
    if match := re.fullmatch(r"(?:turn (on|off)|(enable|disable)) (?:the )?(.+)", text):
        key = names.get(match[3])
        enabled = (match[1] or match[2]) in ("on", "enable")
        if key in ("motion", "recommendation_frequency", "adaptation_level"):
            return {key: fields[key]["default"] if enabled else ("static" if key == "adaptation_level" else "off")}
        value = enabled
    elif match := re.fullmatch(r"(increase|decrease) (?:the )?(.+?) by ([0-9]{1,9})", text):
        key = names.get(match[2])
        if key not in fields or fields[key]["type"] not in ("int", "number"):
            raise ValueError("Choose a numeric setting for this adjustment.")
        value = current[key] + int(match[3]) * (1 if match[1] == "increase" else -1)
    elif match := re.fullmatch(r"(?:set|change|switch) (?:the |my )?(.+?) (?:to |as |= )?([^ ]+)", text):
        key = names.get(match[1].replace("_", " "))
        raw = match[2]
        field = fields.get(key, {})
        if field.get("type") == "number" and re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,9})?", raw):
            value = float(raw)
        elif field.get("type") == "int" and re.fullmatch(r"-?[0-9]{1,10}%?", raw):
            if raw.endswith("%") and field.get("unit") != "%":
                raise ValueError("Select a percentage setting for percent units.")
            value = int(raw.rstrip("%"))
        elif field.get("type") == "bool" and raw in {"on", "off", "true", "false"}:
            value = raw in ("true", "on")
        elif key in ("accent", "surface_color", "text_color", "background_color"):
            value = _ACCENTS.get(raw, raw)
        else:
            value = next((v for v in field.get("options", ()) if v.casefold() == raw), None)
    else:
        raise ValueError("Try ‘set theme to dark’, ‘turn off charts’ or ‘increase font size by 2’.")
    if key not in fields or key in PERMISSIONS or key in AGENT_KEYS or key == "default_mode" or value is None:
        raise ValueError("Choose a supported setting. Change permissions and execution routes directly in Settings.")
    return {key: value}
