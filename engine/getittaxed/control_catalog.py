"""The application operations that a paired assistant can discover.

Only trusted application code registers an operation. Unregistered calls never
acquire rights through name matching, even if a future RPC happens to exist.
Callers must also enforce the installation grant, path policy and confirmation.
Schemas check the request envelope. The normal service remains responsible for
cross-field rules, the live settings schema, artifact receipts and ownership.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
import re
from types import MappingProxyType

from .modes import MODES
from .workspace import _FIELDS as WORKSPACE_FIELDS


_TYPES = {"string": (str,), "boolean": (bool,), "integer": (int,), "number": (int, float),
          "array": (list,), "object": (dict,)}
_EFFECTS = {"read", "write", "destructive", "local"}
_ERRORS = {"invalid_parameters": "Check the declared input fields, types and allowed values.",
           "unavailable": "Check the connection, current permissions and available actions.",
           "failed": "Check activity and saved state before retrying a change."}


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    schema: dict
    effect: str
    private: bool = True
    network: bool = False
    reversible: bool = False
    result_schema: dict | None = field(default=None, kw_only=True)
    dependencies: tuple[str, ...] = field(default=(), kw_only=True)
    errors: dict[str, str] = field(default_factory=dict, kw_only=True)
    revision: int = field(default=0, kw_only=True)
    paired_only: bool = False

    def describe(self):
        from .control_tools import PREFIX
        methods = []
        if self.effect_for({}) == "read":
            methods.append(PREFIX + "query")
        if self.effect in {"write", "destructive"}:
            methods.append(PREFIX + "execute")
        return {"name": self.name, "description": self.description,
                "revision": self.revision, "parameters": list(self.schema["properties"]),
                "dependencies": list(self.dependencies),
                "execution": {"methods": methods, "operation": self.name, "result": "structuredContent",
                              "fragment": PREFIX + "fragment", "error": "isError",
                              "errorDetails": "content[0].text"},
                "resultSchema": deepcopy(self.result_schema) if self.result_schema else {"type": "object"},
                "errors": {**_ERRORS, **self.errors},
                "inputSchema": deepcopy(self.schema), "effect": self.effect,
                "private": self.private, "network": self.network, "reversible": self.reversible,
                "paired_only": self.paired_only}

    def effect_for(self, params):
        if self.name == "workspace.settings" and "export_path" not in params:
            return "read"
        if self.name == "appearance" and "values" not in params:
            return "read"
        return self.effect

    def validate(self, params):
        properties = self.schema["properties"]
        if not isinstance(params, dict) or set(params) - properties.keys():
            raise ValueError(f"Use only named parameters from the {self.name} schema.")
        missing = [key for key in self.schema["required"] if key not in params]
        if missing:
            raise ValueError("Provide " + ", ".join(missing) + ".")
        for key, value in params.items():
            rule = properties[key]
            if "type" in rule and type(value) not in _TYPES[rule["type"]]:
                raise ValueError(f"Use {rule['type']} for {key}.")
            if "enum" in rule and value not in rule["enum"]:
                raise ValueError(f"Choose a supported value for {key}.")


_operations: dict[str, Operation] = {}
OPERATIONS = MappingProxyType(_operations)


def validate_operation(operation: Operation):
    if (not isinstance(operation, Operation) or not isinstance(operation.name, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", operation.name)
            or not isinstance(operation.description, str) or not operation.description.strip() or operation.effect not in _EFFECTS
            or type(operation.private) is not bool or type(operation.network) is not bool or type(operation.paired_only) is not bool
            or type(operation.reversible) is not bool or (operation.reversible and operation.effect != "destructive")):
        raise ValueError("A service operation needs a name, description and explicit access policy.")
    schema = operation.schema
    if (not isinstance(schema, dict) or schema.get("type") != "object" or schema.get("additionalProperties") is not False
            or not isinstance(schema.get("properties"), dict) or not isinstance(schema.get("required"), list)
            or not all(isinstance(k, str) and k for k in (*schema["required"], *schema["properties"]))
            or not set(schema["required"]) <= schema["properties"].keys()
            or any(not isinstance(field, dict) or ("type" in field and field["type"] not in _TYPES)
                   for field in schema["properties"].values())):
        raise ValueError("Declare the allowed inputs and required fields.")
    if (not isinstance(operation.dependencies, tuple)
            or any(not isinstance(name, str) or not name for name in operation.dependencies)
            or len(set(operation.dependencies)) != len(operation.dependencies)
            or not isinstance(operation.errors, dict) or _ERRORS.keys() & operation.errors.keys()
            or any(not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", code)
                   or not isinstance(message, str) or not message.strip()
                   for code, message in operation.errors.items())
            or operation.revision != 0):
        raise ValueError("Invalid service dependencies, errors or revision.")
    json.dumps(operation.describe(), allow_nan=False)


def register(operation: Operation):
    """Add an explicitly reviewed service capability. Never replace an existing policy."""
    validate_operation(operation)
    if operation.name in OPERATIONS:
        raise ValueError("A service operation with that name already exists.")
    _operations[operation.name] = deepcopy(operation)


def _add(name, effect, description, fields="", *, private=True, network=False, choices=None,
         reversible=False, paired_only=False, dependencies=(), returns=""):
    """Fields use name, name:type or name:type? for optional inputs. Default type is string.

    Dependencies identify operations supplying state or input references. They
    are never automatically executed. Existing service results are open objects.
    Advertise their known fields without requiring every optional variant.
    """
    props, required = {}, []
    for field in fields.split():
        key, _, kind = field.rstrip("?").partition(":")
        if key in props:
            raise ValueError("Duplicate input " + key)
        props[key] = {} if kind == "value" else {"type": kind or "string"}
        if not field.endswith("?"):
            required.append(key)
        if key in ("mode", "execution_mode", "copy_from_mode"):
            props[key]["enum"] = list(MODES)
    for key, values in (choices or {}).items():
        props[key]["enum"] = list(values)
    schema = {"type": "object", "additionalProperties": False, "required": required, "properties": props}
    outputs = {}
    for field in returns.split():
        key, _, kind = field.partition(":")
        if key in outputs or (kind and kind not in _TYPES):
            raise ValueError("Invalid response field " + field)
        outputs[key] = {"type": kind or "string"}
    register(Operation(name, description, schema, effect, private, network, reversible, paired_only=paired_only,
                       dependencies=dependencies, result_schema={"type": "object", "properties": outputs}))


# The private desktop is the only authority for issuing or expanding a grant.
_APPROVAL = "template_path source_path output_dir first_row_headings:boolean share_results:boolean confirmed:boolean full_control:boolean?"
_add("assistant.connect", "local", "Approve access and create the personal plugin on this PC.", _APPROVAL)
_add("assistant.pair", "local", "Pair this account and grant routine control on this PC.", _APPROVAL)
_CHAT_STATUS = ("active:boolean connected:boolean version site_origin last_contact_utc tool_success_recent:boolean "
                "last_verified_utc remembered:boolean paused:boolean expired:boolean auto_reconnect:boolean "
                "idle:object lifetime:object")
_CHAT_ENDPOINT = "active:boolean url grant_id"
_add("assistant.chat.start", "local", "Start a ChatGPT connection after desktop approval.",
     "confirmed:boolean site_origin? remember:boolean?", returns=_CHAT_ENDPOINT)
_add("assistant.chat.status", "local", "Check ChatGPT availability and preferences on this PC.", returns=_CHAT_STATUS)
_add("assistant.chat.stop", "local", "End ChatGPT access and forget consent to reconnect.", returns=_CHAT_STATUS)
_add("assistant.chat.configure", "local", "Change ChatGPT connection preferences on this PC.",
     "confirmed:boolean auto_reconnect:boolean? idle:object? lifetime:object?", returns=_CHAT_STATUS)
_add("assistant.chat.pause", "local", "Pause ChatGPT access until manually resumed.", returns=_CHAT_STATUS)
_add("assistant.chat.resume", "local", "Resume an approved connection at the desktop user's request.", returns=_CHAT_ENDPOINT)
_add("assistant.chat.restore", "local", "Reconnect only under a valid remembered grant.", returns=_CHAT_ENDPOINT)
_add("assistant.repair", "write", "Repair the existing local registration without changing permissions.",
     "confirmed:boolean", paired_only=True,
     returns="connected:boolean state version marketplace:boolean exported:boolean")
_add("assistant.stop", "write", "Disconnect this client and request cancellation of active work. Verify job outcomes on the desktop.",
     "confirmed:boolean", paired_only=True,
     returns="connected:boolean state")
_add("assistant.export", "write", "Prepare a private recovery ZIP. Retrieve it in the desktop connection panel.", paired_only=True,
     returns="connected:boolean state version marketplace:boolean exported:boolean")
_add("assistant.status", "read", "Inspect this pairing and last activity without revealing private paths or identifiers.", paired_only=True,
     returns="connected:boolean state version marketplace:boolean exported:boolean cache_state "
             "plugin_contact_recent:boolean last_contact_utc tool_success_recent:boolean last_seen_utc")
_add("assistant.disconnect", "write", "Revoke this connection immediately. Reconnect on the desktop.",
     "confirmed:boolean", paired_only=True,
     returns="connected:boolean state")
_add("assistant.desktop", "local", "Only the desktop can report navigation state.",
     "pages:array current_page navigation_locked:boolean? pace? current_section? mode? audit_mode? scope?")
_add("credentials.unlock", "write", "Request the operating system's native unlock if locked. Never submit credentials.", paired_only=True,
     dependencies=("credentials.status",), returns="backend available:boolean")
_add("updates.automatic.check", "local", "Check the publisher channel for a required desktop update.",
     network=True, returns="available:boolean version platform message recovery_hold:boolean")
_add("updates.automatic.fetch", "write", "Fetch a signed release from the built-in publisher channel.",
     paired_only=True, network=True,
     returns="ready:boolean message version recovery_hold:boolean")
_add("updates.automatic.install", "write", "Stage only the publisher channel's pending verified release while idle. The app will restart.",
     paired_only=True,
     dependencies=("updates.automatic.fetch",), returns="restart_required:boolean version")

_add("hello", "read", "Check the engine name, version and protocol.", private=False,
     returns="name version protocol:integer")
_add("control.health", "read", "Check local service health and readiness for work.", private=False,
     returns="version active_audits:integer capabilities:integer model_busy:boolean")
_add("control.log", "read", "Review recent assistant operations without request or result contents.",
     "limit:integer?", private=False,
     returns="entries:array")
_add("control.explain", "read", "Diagnose an audit using its run ID.", "run_id",
     dependencies=("audit.status",), returns="status mode counts:object budget:object issues:array")
_add("desktop.status", "read", "Check desktop availability and navigation.", private=False,
     returns="pages:array current_page navigation_locked:boolean pace")
_add("desktop.navigate", "write", "Open a page in the connected desktop window.", "page", private=False,
     dependencies=("desktop.status",), returns="requested_page")
_add("desktop.select", "write", "Choose one of workspace mode and optional scope, audit_mode or a saved run_id. Check desktop.status for the resulting view.",
     "mode? audit_mode? scope? company? workspace_id? run_id?", paired_only=True,
     choices={"audit_mode": MODES, "scope": ("global", "mode", "company", "workspace")},
     dependencies=("desktop.status",), returns="requested:object")
_add("desktop.pace", "write", "Set the desktop interaction pace.", "pace", private=False,
     choices={"pace": ("Slow", "Medium", "Fast")},
     returns="requested_pace")
_add("appearance", "write", "Read appearance options or save selected appearance values such as theme and font size.",
     "values:object?", private=False,
     returns="revision:integer effective:object options:array")
_add("files.select", "write", "Request one local decision for audit inputs and output until desktop restart or disconnect. "
     "Read the template and source folder, create reports in the output folder. Omit all fields to return to saved access.",
     "template_path? source_path? output_dir? first_row_headings:boolean?", paired_only=True,
     returns="selection:object session_selection:boolean")
_add("files.list", "read", "Browse an approved location, paging from offset zero.",
     "root relative_path? offset:integer?", choices={"root": ("source", "output", "template")},
     returns="file folder items:array")
_add("credentials.status", "read", "Check the native key store without reading or unlocking credentials.", private=False,
     returns="backend available:boolean")
_add("settings.get", "read", "Load provider profiles, roles, network policy and execution limits without keys.",
     returns="settings:object")
_add("settings.patch", "write", "Change selected performance or execution settings and keep other settings.",
     "changes:object", private=False)
_add("settings.save", "destructive", "Save settings and model routes. Replacing profiles deletes omitted profiles and their keys. Enter keys locally.",
     "settings:object",
     dependencies=("settings.get",), returns="settings:object")
_add("hardware.discover", "read", "Measure CPU, memory, storage, graphics hardware and acceleration limits.", private=False)
_add("runtime.recommendations", "read", "Estimate safe parallel worker counts from current resources.", private=False)
_add("diagnostics.export", "write", "Save a redacted diagnostic bundle.", "output_path")
_add("guide.ask", "write", "Send a reviewed help question to the selected planner.",
     "topic question instructions profile endpoint model include_previous:boolean? previous:object?", network=True)
_add("demo.start", "write", "Run the built-in synthetic local example and return its run ID.", private=False,
     returns="run_id")
_add("history.list", "read", "List saved audits with statuses and result locations.",
     returns="runs:array")
_add("history.delete", "destructive", "Remove one saved checkpoint and ledger, retaining output workbooks.",
     "run_id confirmed:boolean",
     dependencies=("history.list",))
_add("history.clear", "destructive", "Clear the exact reviewed list of audit checkpoints, retaining output workbooks.",
     "run_ids:array confirmed:boolean",
     dependencies=("history.list",))
_add("updates.check", "read", "Check the selected feed for authenticated updates.", private=False, network=True,
     returns="available:boolean verified:boolean message version")
_add("updates.download", "write", "Download and inspect the signed update for this installation.", network=True,
     dependencies=("updates.check",), returns="package_path version platform")
_add("updates.inspect", "read", "Verify a local update before installing.", "package_path",
     returns="verified:boolean compatible:boolean version platform files:integer")
_add("updates.install", "destructive", "Stage a verified update when idle. Activation requires a restart.", "package_path",
     dependencies=("updates.inspect",), returns="restart_required:boolean version")
_add("updates.rollback", "destructive", "Stage restoration of the previous trusted application while idle.",
     returns="restart_required:boolean version")

_add("audit.modes", "read", "List available execution modes, provider requirements and agent use.", private=False,
     returns="modes:array default_for_existing_runs shared_financial_verification:boolean")
_add("audit.profile", "read", "Review a named company or workspace profile before applying it to an audit.",
     "execution_mode workspace_id? company?",
     dependencies=("audit.modes",))
_add("audit.start", "write", "Start a new audit. Use execution_mode to choose how to plan it. Poll audit.status.",
     "template_path source_path output_dir execution_mode? extra_source_paths:array? plan_path? "
     "guided_output:boolean? first_row_headings:boolean? local_preview:boolean? preview_first_row_headings:boolean? "
     "preference_scope:object?", network=True,
     dependencies=("audit.modes",), returns="run_id")
_add("audit.status", "read", "Check audit progress. Request compact output for long audits.",
     "run_id activity:boolean? compact:boolean?",
     dependencies=("history.list",), returns="run_id status invocation_active:boolean")
_add("audit.workbooks", "read", "List current guided workbooks from offset zero. If unavailable, call next_operation "
     "with the run ID alone. Use audit.review without a report path to inspect the demo plan.",
     "run_id offset:integer?",
     dependencies=("audit.status",),
     returns="status counts:object kind active:boolean reason next_operation artifacts:array total_artifacts:integer next_offset:integer")
_add("audit.read", "read", "Transfer a consented, verified workbook in chunks. Start at offset zero and follow next_offset.",
     "run_id artifact_id:integer offset:integer?",
     dependencies=("audit.workbooks",),
     returns="artifact_id:integer offset:integer bytes:integer sha256 base64")
_add("run.details", "read", "Read the saved audit, execution state and evidence summary.", "run_id",
     dependencies=("history.list",), returns="run_id status invocation_active:boolean")
_add("audit.configuration", "read", "Read this run's captured settings without credentials.", "run_id",
     dependencies=("history.list",), returns="run_id status settings:object invocation_active:boolean")
_add("audit.reconfigure", "destructive", "Replace model routing and resume while retaining existing limits and receipts.",
     "run_id settings:object", network=True,
     dependencies=("audit.configuration",), returns="run_id resumed:boolean settings:object")
_add("audit.resume", "write", "Resume a retained audit with its original mode and repair counters.", "run_id", network=True,
     dependencies=("audit.status",), returns="run_id")
_add("audit.cancel", "destructive", "Request cancellation of the selected audit.", "run_id", reversible=True,
     dependencies=("audit.status",), returns="run_id cancellation_requested:boolean")
_add("audit.scopes", "read", "List current branch indices, tasks and the invocation identifier.", "run_id",
     dependencies=("audit.status",), returns="branches:array tasks:array")
_add("audit.cancel_scope", "destructive", "Stop outstanding work on one active branch or task.",
     "run_id invocation index:integer task_id?", reversible=True,
     dependencies=("audit.scopes",), returns="run_id cancellation_requested:boolean scope")
_add("audit.review", "read", "Review paged scopes or the cell evidence in one report.", "run_id page:integer? report_path?",
     dependencies=("run.details",))
_add("audit.export", "write", "Export a verified report. For XLSX include layout with split=true and rows_per_part.",
     "run_id report_path output_path confirmed:boolean layout:object?",
     dependencies=("audit.review",))
_add("audit.consolidation.options", "read", "Review consolidation measures, units and branch data.", "run_id",
     dependencies=("run.details",))
_add("audit.consolidate", "write", "Consolidate approved measures using reviewed allocations and eliminations.",
     "run_id output_path confirmed:boolean measures:array allocations:array? eliminations:array? options_sha256?",
     dependencies=("audit.consolidation.options",))
_add("acceptance.compare", "write", "Compare against a matching accepted workbook and retain the evidence.",
     "run_id report_path baseline_path expected_scope:object? baseline_confirmed:boolean?",
     dependencies=("run.details",))
_add("acceptance.history", "read", "List saved baseline comparison receipts.", "run_id report_path",
     dependencies=("run.details",))
_add("acceptance.review", "read", "Inspect a saved comparison from page zero.",
     "run_id report_path receipt_sha256 page:integer? view? sheet?",
     choices={"view": ("differences", "sheets", "rows", "observations", "texts")},
     dependencies=("acceptance.history",))
_add("corrections.submit", "write", "Record a pending correction and optionally an edited workbook.",
     "run_id report_path category reason edited_path?",
     dependencies=("audit.review",))
_add("corrections.list", "read", "List correction requests.", "run_id?")
_add("corrections.get", "read", "Read one correction request.", "id",
     dependencies=("corrections.list",))
_add("corrections.investigate", "write", "Run a separate investigation of an existing correction.", "id", network=True,
     dependencies=("corrections.get",))
_add("corrections.approve", "destructive", "Approve a reviewed correction after evidence checks.",
     "id confirmed:boolean verified_run_id? report_path?",
     dependencies=("corrections.get",))
_add("corrections.reject", "destructive", "Reject a correction or revoke learned guidance.", "id reason?",
     dependencies=("corrections.get",))

_WORKSPACE = "mode? company? workspace_id? "
_EDITOR = _WORKSPACE + "scope? level? search? revision:integer? preview:boolean? confirmation? "
_add("workspace.settings", "write", "Read the live schema, effective settings and history. Optional export_path saves a profile.",
     _EDITOR + "export_path?",
     returns="revision:integer effective:object schema:array")
_add("workspace.save", "write", "Save settings for this scope. For guarded changes request preview first and return its token as confirmation.",
     _EDITOR + "values:object? preset? action? import_path? copy_from_mode? instruction? shared_settings:object?",
     dependencies=("workspace.settings",), returns="revision:integer effective:object schema:array")
_add("workspace.reset", "destructive", "Reset a field, group or mode. Preview maximum_application before a factory reset.",
     _EDITOR + "key? category? all_modes:boolean? clear_history:boolean? clear_forecasts:boolean? group?",
     dependencies=("workspace.settings",), returns="revision:integer effective:object schema:array")
_add("workspace.capabilities", "read", "List supported formulas, source formats, forecast models and routing availability.",
     _WORKSPACE + "queries:array?", private=False)
_add("workspace.discover", "read", "Find possible Excel templates in a folder without choosing between ambiguous matches.", "directory")
_add("workspace.clarify", "write", "Request action=choices, preview an edited instruction, then save an approved copy using its review digest.",
     "template_path action? reference_path? expected_template_sha256? sheet? cell? instruction? confirmed:boolean? review_sha256? export_path?")
_add("workspace.bind_snapshot", "write", "Preview external workbook references and bind approved values in a new copy.",
     "template_path source confirmed:boolean? review_sha256? export_path?")
_scan = "source language? min_confidence:integer?"
_add("workspace.ocr.inspect", "read", "Read a scan and show confidence before using the extracted data.", _scan)
_add("workspace.ocr.confirm", "write", "Export a reviewed scan with approved corrections.",
     _scan + " confirmed:boolean export_path review_sha256 corrections:object?",
     dependencies=("workspace.ocr.inspect",))
# Import the live analytics contract. Some parameters accept multiple forms.
# Their complete validation is owned by the analytics module.
_ANALYTICS = {key: "integer" for key in ("horizon", "season_length", "training_window", "offset", "backtest_windows",
                                        "epochs", "moving_window", "simulations", "seed", "ml_window", "rank_limit")}
_ANALYTICS.update({key: "string" for key in ("source", "frequency", "date_column", "date_format", "dimension", "metric")})
_add("workspace.run", "write", "Ask about data or run analytics and forecasts. Set source, action, metric and optional export_path for Excel.",
     _WORKSPACE + "action? prompt? run_id? export_path? " +
     " ".join(f"{key}:{_ANALYTICS.get(key, 'value')}?" for key in sorted(WORKSPACE_FIELDS)),
     network=True, choices={"action": ("ask", "help", "analytics", "forecast")},
     dependencies=("workspace.capabilities",), returns="message action analytics:object resolved:object")
_add("workspace.cancel", "destructive", "Cancel the active workspace calculation.", reversible=True,
     dependencies=("workspace.run",), returns="cancelled:boolean")
_add("workspace.scenario.preview", "read", "Preview a percentage scenario on a completed forecast.",
     _WORKSPACE + "receipt_sha256 scenario_pct:value offset:integer? limit:integer?",
     dependencies=("workspace.run",))
_add("workspace.ui.feedback", "write", "Record the chosen view for the current result.", _WORKSPACE + "token component",
     dependencies=("workspace.run",))
_add("workspace.ui.recommend", "read", "Suggest a view for the current result.", _WORKSPACE + "token",
     dependencies=("workspace.run",))
_add("workspace.ui.forget", "destructive", "Remove learned view choices for this workspace.", _WORKSPACE)

# Provider and local inference operations never request API keys from chat.
_add("models.list", "write", "Discover models through an authorized provider profile.", "profile:object", network=True,
     dependencies=("settings.get",))
_add("models.test", "write", "Test a reviewed provider profile with a sample request.", "profile:object", network=True,
     dependencies=("settings.get",))
_add("models.catalog", "write", "Inspect or refresh a provider's model catalog.",
     "profile_id? profile:object? refresh:boolean?", network=True,
     dependencies=("settings.get",))
_add("models.capabilities", "write", "Check supported parameters. Explicit probes can use provider credit.",
     "profile_id? profile:object? refresh:boolean? probe:boolean?", network=True,
     dependencies=("settings.get",))
_add("models.acceptance.start", "write", "Run a synthetic audit through the configured AI provider.", network=True,
     dependencies=("settings.get",), returns="run_id")
_add("models.local.snapshot", "read", "Inspect managed runtime state without probing.")
_add("models.local.status", "read", "Check local models, reachability and job progress.")
_add("models.local.recommendations", "read", "Compare available local models with CPU, RAM and GPU observations.")
_add("models.local.configure", "write", "Set the local endpoint or startup timeout in seconds.",
     "endpoint? startup_timeout_seconds:integer?")
_add("models.local.use", "write", "Assign an installed model to planner, verifier and repair roles.", "model",
     dependencies=("models.local.status",))
_add("models.local.cancel", "destructive", "Cancel a pending local model job.", reversible=True,
     dependencies=("models.local.status",))
_add("models.local.stop", "destructive", "Stop the inference service owned by Get It Taxed.", reversible=True,
     dependencies=("models.local.status",))
_add("models.local.start", "write", "Start approved local inference and monitor models.local.status.",
     "endpoint? startup_timeout_seconds:integer? deadline_seconds:number?")
_add("models.local.pull", "write", "Download a model through the configured local runtime.", "model", network=True)
_add("models.local.import", "write", "Import a local GGUF model from path or an ordered list of paths.",
     "model path? paths:array?")
_add("models.local.delete", "destructive", "Delete an installed local model.", "model",
     dependencies=("models.local.status",))
_add("models.local.runtime.install", "write", "Install the reviewed official runtime for this processor.", network=True)
_add("models.local.runtime.import", "write", "Reinstall an archive matching the official runtime receipt in models.local.snapshot.",
     "path sha256", paired_only=True,
     dependencies=("models.local.snapshot",))
_add("models.local.runtime.download", "write", "Reinstall the exact verified URL and digest from the official runtime receipt.",
     "url sha256", network=True, paired_only=True,
     dependencies=("models.local.snapshot",))

_add("memory.status", "read", "Inspect audit memory policy, storage and pending approvals.",
     returns="enabled:boolean counts:object entries:integer pending:integer")
_add("memory.configure", "write", "Change local audit memory and automatic learning preferences.",
     "enabled:boolean? auto_learn:boolean?",
     dependencies=("memory.status",), returns="enabled:boolean counts:object entries:integer pending:integer")
_add("memory.list", "read", "List audit memory by scope, trust state or layer.", "layer? state? company? offset:integer? limit:integer?",
     returns="entries:array total:integer")
_add("memory.get", "read", "Inspect one memory record and its history.", "id",
     dependencies=("memory.list",))
_add("memory.import_history", "write", "Import previous reports for review, with optional historical master and evidence.",
     "company report_paths:array template_path? source_path? title?",
     returns="id candidate_ids:array trust")
_add("memory.approve", "destructive", "Authorize a reviewed method for the company or as deidentified guidance.",
     "id scope?", choices={"scope": ("company", "global")},
     dependencies=("memory.get",))
_add("memory.add_mapping", "write", "Propose a company-specific label mapping.",
     "company mapping_kind logical physical schema_headers:array?")
_add("memory.invalidate", "destructive", "Withdraw trust in a memory entry.", "id reason?",
     dependencies=("memory.get",), returns="id invalidated_ids:array")
_add("memory.correct", "write", "Record a correction to a memory entry.", "id category note",
     dependencies=("memory.get",), returns="id invalidated_id trust")
_add("memory.feedback", "write", "Assess a suggestion's usefulness.", "id useful:boolean",
     dependencies=("memory.get",))
_add("memory.delete", "destructive", "Delete the selected memory entry.", "id",
     dependencies=("memory.get",), returns="deleted_ids:array removed_artifacts:integer")
_add("memory.export", "write", "Save validated audit memory for transfer.", "output_path",
     returns="path sha256 entries:integer")
_add("memory.backup", "write", "Create a backup of audit memory.", "output_path",
     returns="path sha256 entries:integer")
_add("memory.import", "write", "Import audit memory as pending evidence.", "package_path",
     returns="imported:integer entry_ids:array trust sha256")

_company = "company? "
_branch = _company + "branch? expected_scope? "
_add("intelligence.status", "read", "Inspect learning consent, settings and the selected local scope.", _company,
     returns="enabled:boolean config:object")
_add("intelligence.algorithms", "read", "Discover installed learning algorithms by capability.",
     _company + "capability?", private=False,
     returns="algorithms:array domains:array")
_add("intelligence.events", "read", "Read recent decisions for the selected company.", _company + "limit:integer?",
     returns="events:array")
_add("intelligence.models", "read", "List local model versions for this learning scope.", _company,
     returns="models:array")
_add("intelligence.validate", "read", "Check proposed learning changes without persisting them.", "config:object",
     returns="valid:boolean")
_add("intelligence.configure", "destructive", "Apply reviewed learning, privacy, resource and personalization settings.",
     "config:object",
     dependencies=("intelligence.validate",))
_add("intelligence.train", "write", "Train a local model for an installed capability.",
     _company + "capability? algorithm_id?",
     dependencies=("intelligence.algorithms",))
_add("intelligence.evaluate", "write", "Evaluate a local learning model against held-out evidence.", _company + "model_id",
     dependencies=("intelligence.models",))
_add("intelligence.promote", "destructive", "Activate a local model after evaluation.", _company + "model_id", reversible=True,
     dependencies=("intelligence.evaluate",))
_add("intelligence.rollback", "destructive", "Restore an evaluated model for one capability.",
     _company + "capability model_id?", reversible=True,
     dependencies=("intelligence.models",))
_add("intelligence.feedback", "write", "Rate usefulness from zero to one for a named decision.",
     _company + "decision_id score:number reason?",
     dependencies=("intelligence.label_candidates",))
_add("intelligence.preference", "write", "Choose a preferred action for a previous decision.",
     _company + "decision_id action_id reason?",
     dependencies=("intelligence.recommendations",))
_add("intelligence.label_candidates", "read", "Find local decisions that could benefit from feedback.", _company)
_add("intelligence.recommendations", "write", "Rank offered actions and record the scoped decision.",
     _company + "actions:array context:object?",
     returns="status ranking:array")
_add("intelligence.compact", "destructive", "Prune older feedback, events and jobs while retaining pinned and live evidence.", _company)
_add("intelligence.forget", "destructive", "Forget a company's learned state or invalidate selected evidence.",
     _company + "evidence_id?",
     returns="status scopes:integer results:array")
_add("intelligence.export", "write", "Export local learning data.", _company + "path",
     returns="status path sha256")
_add("intelligence.import", "write", "Import reviewed learning data.", _company + "path approve_preferences:boolean?",
     returns="status imported:integer models_activated:integer")
_add("intelligence.demo", "write", "Exercise local learning with an isolated synthetic example.")
_add("intelligence.runtime.status", "read", "Inspect optional library availability.")
_add("intelligence.runtime.import", "write", "Import a library archive pinned to the current compatible catalog.",
     "path sha256", paired_only=True,
     dependencies=("intelligence.provisioning.status",), returns="status pack:object")
_add("intelligence.background.status", "read", "Inspect the local training queue and resource limits.", _company)
_add("intelligence.background.cancel", "destructive", "Request cancellation of a training job.", _company + "job_id", reversible=True,
     dependencies=("intelligence.background.status",))
for _name in ("intelligence.behavior", "intelligence.behavior.record"):
    _add(_name, "write", "Record one permitted interaction under existing behavior consent.", _branch + "event:object")
_add("intelligence.behavior.record_batch", "write", "Record up to 64 consented interactions atomically.", _branch + "events:array")
_add("intelligence.behavior.activity", "local", "Only the desktop can report the user's idle time.", "idle_ms:integer")
_add("intelligence.behavior.recommendations", "write", "Rank available actions for the requested page.",
     _branch + "page actions:array context:object?")
_add("intelligence.behavior.preferences", "read", "Review learned hints without applying them.",
     _branch + "page setting? candidate_tokens:array? candidate_values:array?")
_add("intelligence.behavior.forget", "destructive", "Clear stored behavior and derived feedback for this scope.", _branch)
_add("intelligence.provisioning.recommendations", "read", "Recommend library groups for this device.")
_add("intelligence.provisioning.status", "read", "Inspect optional library, model asset and installation state.")
_add("intelligence.provisioning.cancel", "destructive", "Cancel a pending optional library job.", reversible=True,
     dependencies=("intelligence.provisioning.status",))
_add("intelligence.provisioning.discover", "write", "Retrieve the compatible published ML package catalog.",
     "consent:boolean", network=True)
_add("intelligence.provisioning.install", "write", "Install a reviewed ML package by its catalog identity.",
     "source_id consent:boolean catalogue_sha256?", network=True,
     dependencies=("intelligence.provisioning.status",))
_add("intelligence.provisioning.remove", "destructive", "Remove an optional library pack.", "pack_id consent:boolean",
     dependencies=("intelligence.provisioning.status",))
_add("intelligence.provisioning.asset", "write", "Inspect a local model directory containing safe tensor data under explicit user consent.",
     "algorithm_id path sha256? consent:boolean provenance:object?")
_add("intelligence.provisioning.configure", "local", "Review custom library suppliers in the app.", "sources:array")
_add("intelligence.provisioning.download", "write", "Install a compatible library by exact approved catalog URL and digest.",
     "url sha256 consent:boolean", network=True, paired_only=True,
     dependencies=("intelligence.provisioning.status",))
_add("intelligence.provisioning.import", "write", "Import a local library pinned to the current compatible catalog.",
     "path sha256 consent:boolean", paired_only=True,
     dependencies=("intelligence.provisioning.status",))

_cognitive = _branch + "execution_mode? expected_epoch:integer? "
_add("intelligence.alia.policy", "read", "Review local ALIA permissions and runtime state.")
_add("intelligence.alia.runtime.status", "read", "Inspect persistent learning and maintenance readiness.")
_add("intelligence.alia.runtime.start", "write", "Start allowed ALIA tasks under the existing policy.",
     dependencies=("intelligence.alia.policy",))
_add("intelligence.alia.runtime.stop", "destructive", "Stop the persistent ALIA runtime.", reversible=True,
     dependencies=("intelligence.alia.runtime.status",))
_add("intelligence.alia.onboard", "destructive", "Confirm the initial ALIA choices including background permission.",
     "choices:object? consent:boolean catalogue_sha256?", network=True)
_add("intelligence.alia.configure", "destructive", "Change ALIA background activity and provisioning policy.",
     "choices:object consent:boolean? catalogue_sha256?", network=True,
     dependencies=("intelligence.alia.policy",))
_add("intelligence.alia.source.authorize", "destructive", "Grant background access to the selected run's evidence folder.",
     _branch + "run_id consent:boolean",
     dependencies=("run.details",))
_add("intelligence.alia.source.revoke", "destructive", "Revoke a source permission and cancel dependent preparation.",
     _branch + "source_id",
     dependencies=("intelligence.alia.source.status",))
_add("intelligence.alia.source.status", "read", "Inspect the current source permissions.", _branch)
_add("intelligence.alia.operations.status", "read", "Inspect ALIA preparation jobs and resources.", _branch)
_add("intelligence.alia.operations.cancel", "destructive", "Cancel one ALIA preparation job.", _branch + "job_id", reversible=True,
     dependencies=("intelligence.alia.operations.status",))
_add("intelligence.alia.status", "read", "Inspect ALIA, including recent learning experiments.", _cognitive)
_add("intelligence.alia.snapshot", "read", "Review a scoped snapshot of current guidance.", _cognitive)
_add("intelligence.alia.bootstrap", "read", "Inspect local context discovery and structural classification.", _cognitive + "query?")
_add("intelligence.alia.knowledge", "read", "Query the scoped evidence graph.",
     _cognitive + "query? node_ids:array? source_hash? template_hash? limit:integer? depth:integer?")
_add("intelligence.alia.recommendations", "write", "Rank workflow options based on previous interactions.",
     _cognitive + "page actions:array? previous_action?")
_add("intelligence.alia.active_learning", "read", "Review uncertain structural observations.", _cognitive + "limit:integer?")
_add("intelligence.alia.experiments", "read", "Inspect recent local experiments.", _cognitive + "limit:integer?")
_add("intelligence.alia.cache", "read", "Review the cache plan and preserve pinned evidence.", _cognitive + "pinned_ids:array?")
_add("intelligence.alia.source_plan", "read", "Review which evidence sources need refreshing.", _cognitive)
_add("intelligence.alia.resources", "read", "Estimate resources using observed operations.", _cognitive)
_add("intelligence.alia.asset.evaluate", "write", "Check an admitted model asset and retain its evaluation.",
     _cognitive + "algorithm_id")
_optimization = _cognitive + "capability method? target_kind? trial_limit:integer? basis_model_id?"
_add("intelligence.alia.optimize", "write", "Run a bounded model comparison for a capability.",
     _optimization + " algorithm_ids:array?",
     dependencies=("intelligence.algorithms",))
_add("intelligence.alia.transfer", "write", "Evaluate transfer through few-shot prototypes.", _optimization,
     dependencies=("intelligence.algorithms",))
