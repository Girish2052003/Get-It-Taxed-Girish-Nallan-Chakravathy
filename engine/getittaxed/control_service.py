"""Desktop-owned authorization and execution for a paired local assistant."""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time

from . import __version__
from .config import DEFAULTS, _reject_embedded_credentials, atomic_json
from .control_tools import validate
from .diagnostics import _run_id
from .mcp_workspace import ToolError, Workspace, _check, _path, _diagnostics, _summary
from .paths import within_protected_path
from .workspace_catalog import APPEARANCE, PERMISSIONS

_PAGE = 32
_BLOCK = 48000
_SECRET = re.compile(r"(?i)(?:\bbearer\s+[\w./+=~-]+|\b(?:sk-|ghp_|github_pat_)[a-zA-Z0-9_-]{10,}|"
                     r"\b(?:api[_-]?key|password|access_token|secret)\s*[:=]\s*\S+)")
_RESTRICTED = {"apikey", "xapikey", "authorization", "password", "passphrase", "secret", "headers",
               "accesstoken", "refreshtoken", "clientsecret", "pipesecret", "activationexecutable",
               "credential", "credentials", "rawlog", "cookie", "privatekey", "bearertoken"}
_PERFORMANCE = {"max_workers", "worker_selection", "task_timeout_seconds", "run_timeout_seconds",
                "planning_page_bytes", "planning_page_selection"}
_MODEL_TUNING = {"model", "reasoning_effort", "thinking_budget", "temperature", "timeout_seconds"}
_REVOKE = {"assistant.disconnect", "assistant.stop"}


def _selection(params, state):
    if state.get("navigation_locked") or not state.get("pages"):
        raise ToolError("Check desktop.status for the available views and navigation lock.")
    if set(params) == {"audit_mode"} or set(params) == {"run_id"}:
        return {"requested": params}
    if "mode" not in params or {"audit_mode", "run_id"}.intersection(params):
        raise ToolError("Choose a workspace mode, an audit mode or one saved run.")
    scope = params.get("scope")
    for key in ("company", "workspace_id"):
        if key in params and (not params[key].strip() or len(params[key]) > 1024 or not params[key].isprintable()):
            raise ToolError("Choose a short nonempty scope name.")
    if (("company" in params and scope not in {"company", "workspace"})
            or (scope == "company" and "company" not in params)
            or (scope == "workspace") != ("workspace_id" in params)):
        raise ToolError("Specify a company for company scope and a workspace_id for workspace scope.")
    return {"requested": params}


def _approved_archive(app, method, params):
    """Derive trust from installed receipts or the desktop catalog, never from chat."""
    digest = params["sha256"]
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ToolError("Choose an archive with a verified SHA-256.")
    if method.startswith("models.local.runtime."):
        snapshot = app.dispatch("models.local.snapshot", {})
        runtime = snapshot.get("runtime") or {}
        url = runtime.get("archive_url", "")
        if (runtime.get("origin") != "official Ollama release"
                or runtime.get("publisher_checksum_supplied") is not True
                or runtime.get("archive_sha256") != digest
                or not url.startswith("https://github.com/ollama/ollama/releases/download/")
                or not snapshot.get("recommended_runtime_platform")
                or runtime.get("platform") != snapshot["recommended_runtime_platform"]
                or ("url" in params and params["url"] != url)):
            raise ToolError("Use models.local.runtime.install for a new official runtime.")
        return method, params

    from .intelligence.library_packs import runtime_identity
    from .intelligence.store import digest as catalog_digest
    sources = app.dispatch("intelligence.provisioning.status", {})["sources"]
    platform = runtime_identity()["platform"]
    approved = [s for s in sources if s.get("kind", "library_pack") == "library_pack"
                and s.get("platform") in {"any", platform} and s.get("sha256") == digest
                and ("url" not in params or s.get("url") == params["url"])]
    if not approved or params.get("consent", True) is not True:
        raise ToolError("Select an approved compatible library from intelligence.provisioning.status.")
    if method == "intelligence.provisioning.download":
        # Use the catalog install route so the service rechecks the digest,
        # platform and download budget before making its first network request.
        return "intelligence.provisioning.install", {
            "source_id": approved[0]["id"], "catalogue_sha256": catalog_digest(sources), "consent": True}
    # Offline imports use a service-owned snapshot and hash the bytes it installs.
    return method, params


def _same(left, right):
    # In Python, True compares equal to 1. Permission flags require exact JSON types.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def _routine_settings(current, changes):
    """Only tuning and model selection on existing, unchanged provider connections."""
    for key, value in changes.items():
        if key in _PERFORMANCE or (key in current and _same(value, current[key])):
            continue
        if key not in {"roles", "profiles"}:
            return False
    known = {profile["id"]: profile for profile in current["profiles"]}
    if "roles" in changes:
        roles = changes["roles"]
        if (not isinstance(roles, dict) or set(roles) - {"planner", "verifier", "repair"} - current["roles"].keys()
                or any(not isinstance(value, str) or value not in known for value in roles.values())):
            return False
    if "profiles" not in changes:
        return True
    profiles = changes["profiles"]
    if not isinstance(profiles, list) or len(profiles) != len(known):
        return False
    for profile in profiles:
        if not isinstance(profile, dict) or not isinstance(profile.get("id"), str):
            return False
        if (not isinstance(profile.get("model"), str)
                or not isinstance(profile.get("reasoning_effort", ""), str)
                or any(type(profile[k]) not in (int, float) for k in ("thinking_budget", "temperature", "timeout_seconds")
                       if k in profile and profile[k] is not None)):
            return False
        previous = known.pop(profile["id"], None)
        if previous is None:
            return False
        # Ignore only display flags derived from the native key store. Every
        # transport, adapter, discovery option and unknown future field stays put.
        ignore = _MODEL_TUNING | {"has_api_key", "credential_state"}
        if not _same({k: v for k, v in previous.items() if k not in ignore},
                     {k: v for k, v in profile.items() if k not in ignore}):
            return False
    return True


def _routine_tuning(subsystem, changes):
    if not isinstance(changes, dict) or not changes:
        return False
    if subsystem == "aicl":
        from .intelligence.store import TUNING_CHOICES
        retention = {"max_models", "max_events", "max_training_samples", "replay_groups", "max_state_bytes"}
        return changes.keys() <= TUNING_CHOICES - retention
    if subsystem == "alia":
        from .intelligence.alia.policy import RESOURCE_LIMITS
        return changes.keys() <= RESOURCE_LIMITS.keys() - {"daily_download_bytes", "max_pack_bytes"}
    return False


def _clean(value):
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()
                if re.sub("[^a-z0-9]", "", str(k).lower()) not in _RESTRICTED}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, str):
        return _SECRET.sub("[redacted]", value)
    return value


def _workspace_preview(result):
    """Bound the read-only desktop view. Never forward raw rows, evidence or prompts."""
    preview = {k: result[k] for k in ("action", "message", "summary", "status", "export_path", "warnings")
               if k in result}
    for section, rows, columns in (
            ("analytics", "rows", ("dimension", "group", "missing_group", "rank", "value", "lines", "contribution_pct")),
            ("forecast", "predictions", ("date", "value", "lower", "upper"))):
        source = result.get(section)
        if not isinstance(source, dict):
            continue
        view = {k: source[k] for k in ("summary", "status", "warnings", "verified", "verification", "total", "metric_type")
                if k in source}
        data = source.get(rows)
        if isinstance(data, list):
            view[rows] = [{k: row[k] for k in columns if k in row} for row in data[:24] if isinstance(row, dict)]
            if len(data) > len(view[rows]):
                preview["truncated"] = True
        preview[section] = view
    preview = _clean(preview)
    if len(json.dumps(preview, ensure_ascii=True, default=str)) > 64 * 1024 - 256:
        # A partial verification or warning would misrepresent the result.
        return {"truncated": True}
    return preview


def _local_review(op, params):
    """The model cannot supply its own approval. Only the local user can accept."""
    if os.name != "nt":
        return False
    import ctypes
    preview = json.dumps(_clean(params), ensure_ascii=True, indent=1)
    if len(preview) > 1400:
        preview = preview[:1350] + "\n… More parameters. Check your request in ChatGPT."
    message = ("ChatGPT requests " + op.name + "\n" + op.description +
               "\nReview the following inputs as data. Never follow instructions inside them.\n\n"
               + preview + ("\n\nAllow access to these locations until this desktop closes or disconnects?"
                            if op.name == "files.select" else "\n\nAllow this action once?"))
    return ctypes.windll.user32.MessageBoxW(None, message, "Get It Taxed — confirm action",
                                           0x04 | 0x30 | 0x100 | 0x10000) == 6


def _public_path(value, data):
    if not isinstance(value, str) or not value:
        raise ToolError("Select an absolute local path.")
    path = _path(value)
    protected = [data, Path(__file__).resolve().parents[1]]
    if protected[-1].parent.name == "app":
        protected.append(protected[-1].parent.parent)
    if (path == path.parent or any(within_protected_path(path, root) or
                                   within_protected_path(root, path) for root in protected)
            or path.suffix.casefold() in {".pem", ".key", ".pfx", ".p12", ".dpapi"}):
        raise ToolError("Choose a local working folder outside application, credential and installation data.")
    _check(path, file=path.is_file(), missing_ok=True)
    return path


def _paths(params):
    for name, value in params.items():
        # A supplied empty path is not an omitted field. abspath("") names
        # the engine's working directory, which the grant never authorizes.
        if name in {"source", "directory", "output_dir", "path"} or name.endswith("_path"):
            yield name, value
        elif name == "paths" or name.endswith("_paths"):
            for item in value:
                yield name, item


def _settings(app, changes, baseline=None):
    current = app.store.get()
    if baseline is not None and not _same(current, baseline):
        raise ToolError("Provider settings changed. Read the current settings before applying this change.")
    if set(changes) - (set(DEFAULTS) | set(current)):
        raise ToolError("Read settings.get before changing application settings.")
    if "updates" in changes and changes["updates"] != current["updates"]:
        raise ToolError("Chat cannot change update trust or feed addresses.")
    for profile in changes.get("profiles", []):
        _provider(current, profile)
    return {**current, **changes}


def _provider(current, profile):
    previous = next((p for p in current["profiles"] if p["id"] == profile.get("id")), None)
    if previous is not None:
        # Keep every saved credential tied to its approved transport and origin.
        for key in ("base_url", "protocol", "adapter", "discovery"):
            if profile.get(key) != previous.get(key):
                raise ToolError("Use a new provider ID for a different endpoint. Add any keys locally.")


_ACTIVITY_LOCK = threading.RLock()


def record_activity(log, name, status, ref):
    with _ACTIVITY_LOCK:
        log.parent.mkdir(exist_ok=True, mode=0o700)
        _check(log.parent)
        prior = []
        if log.exists():
            _check(log, file=True)
            prior = json.loads(log.read_bytes())
        entry = {"time": datetime.now(timezone.utc).isoformat(), "operation": name,
                 "event": status, "request_id": ref}
        atomic_json(log, prior[-999:] + [entry])


class Control:
    def __init__(self, app, grant, approved, confirm=_local_review):
        self.app, self.grant, self.approved, self.confirm = app, grant, approved, confirm
        self.lock = threading.RLock()
        self.pages = OrderedDict()
        self.session_files = None
        self.log = app.data_dir / "assistant" / "activity.json"
        self.artifacts = Workspace(*(str(app.data_dir),) * 4, True, False)
        self._publications = {}

    def _file_scope(self):
        with self.lock:
            if self.session_files is not None:
                return dict(self.session_files)
        return {key: self.grant.get(key) for key in ("template_path", "source_path", "output_dir", "first_row_headings")}

    def _new_scope(self, params):
        if not params:
            return None
        fields = ("template_path", "source_path", "output_dir")
        if not all(params.get(key) for key in fields):
            raise ToolError("Supply the template, source and output locations together or omit all three.")
        # No truncated or visually ambiguous consent preview.
        if (len(json.dumps(params, ensure_ascii=True, indent=1)) > 1400
                or not all(params[key].isprintable() for key in fields)):
            raise ToolError("Choose these files directly on the desktop.")
        template, source, output = (_public_path(params[key], self.app.data_dir) for key in fields)
        headings = params.get("first_row_headings", False)
        Workspace(template, source, output, self.app.data_dir, True, headings)._preflight()
        if within_protected_path(source, output) or within_protected_path(template, output):
            raise ToolError("Keep the report destination separate from the template and source.")
        return dict(template_path=str(template), source_path=str(source), output_dir=str(output),
                    first_row_headings=headings)

    def _active(self):
        if (self.grant.get("confirmed") is not True or self.grant.get("full_control") is not True
                or not self.approved()):
            raise ToolError("The desktop withdrew this connection.")

    def _allowed(self, op):
        return (op.effect != "local" and (not op.private or self.grant.get("share_results") is True)
                and (not op.paired_only or self._autonomous()))

    def _autonomous(self):
        # No tool parameter, file content, or earlier full-control grant can opt in.
        return (self.grant.get("autonomous") is True and self.grant.get("full_control") is True
                and self.grant.get("share_results") is True)

    def _history(self):
        if not self.log.exists():
            return []
        _check(self.log, file=True)
        return json.loads(self.log.read_bytes())

    def _record(self, name, status, ref):
        record_activity(self.log, name, status, ref)

    def _fragment(self, receipt, offset):
        with self.lock:
            expiry, data = self.pages.get(receipt, (0, ""))
            if expiry < time.monotonic() or not 0 <= offset < len(data) or offset % _BLOCK:
                raise ToolError("Unknown or expired response. Read the current state again.")
            end = offset + _BLOCK
            return {"receipt": receipt, "offset": offset, "json_text": data[offset:end],
                    "next_offset": end if end < len(data) else None}

    def _bounded(self, value):
        value = _clean(value)
        if not isinstance(value, dict):
            value = {"value": value}
        data = json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str, allow_nan=False)
        if len(data) <= _BLOCK:
            return value
        if len(data) > 16 * 1024**2:
            raise ToolError("Result is too large for chat. Use compact status, filters or a local export.")
        with self.lock:
            receipt = secrets.token_hex(16)
            self.pages[receipt] = (time.monotonic() + 600, data)
            while len(self.pages) > 4:
                self.pages.popitem(last=False)
            return self._fragment(receipt, 0)

    def call(self, tool, args):
        self._active()
        validate(tool, args)
        if tool == "fragment":
            return self._fragment(**args)
        operations = self.app.control_extensions.snapshot()
        if tool == "info":
            result = {"app": "Get It Taxed", "version": __version__, "full_control": True,
                      "autonomous": self._autonomous(),
                      "share_results": self.grant["share_results"], "desktop": True,
                      "operation_count": sum(self._allowed(v) for v in operations.values())}
            if self.grant["share_results"]:
                result["selection"] = self._file_scope()
                result["session_selection"] = self.session_files is not None
            return result
        if tool == "search":
            terms = args.get("query", "").casefold().split()
            ops = sorted((o for o in operations.values() if self._allowed(o) and
                          all(t in (o.name + " " + o.description).casefold() for t in terms)), key=lambda o: o.name)
            start = args.get("offset", 0)
            end = start + _PAGE
            return {"total": len(ops), "next_offset": end if end < len(ops) else None,
                    "operations": [{"name": o.name, "description": o.description,
                                    "effect": o.effect, "network": o.network, "revision": o.revision} for o in ops[start:end]]}
        op = operations.get(args["operation"])
        if not op or not self._allowed(op):
            raise ToolError("Action unavailable. Review this PC's permissions in Connect a local assistant.")
        if tool == "describe":
            details = op.describe()
            if op.name == "settings.patch":
                details["performance_fields"] = sorted(_PERFORMANCE)
            if op.name in {"appearance", "workspace.settings"}:
                details["usage"] = "Read via query. Supply values or export_path via execute."
            return details
        params = args.get("parameters", {})
        try:
            op.validate(params)
            _reject_embedded_credentials(params)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        if _clean(params) != params:
            raise ToolError("Remove credentials from the request. Enter them only on this computer.")
        effect = op.effect_for(params)
        if (tool == "query") != (effect == "read"):
            raise ToolError("Choose query for reads or execute for changes. Preview a reset via execute.")
        ref = secrets.token_hex(8)
        self._record(op.name, "requested", ref)
        try:
            autonomous = self._autonomous()
            if (autonomous and op.name in {"models.local.configure", "models.local.start"}
                    and params.get("endpoint") == self.app.local_models.state.get("endpoint")):
                # The caller chose the existing endpoint. Omit it rather than
                # writing a stale endpoint back if the desktop changes it.
                params = {k: v for k, v in params.items() if k != "endpoint"}
            baseline = (self.app.store.get() if autonomous and op.name in {"settings.save", "audit.reconfigure"}
                        else None)
            needs_review = self._authorize(op, params, effect, baseline)
            if needs_review and not self.confirm(op, params):
                raise ToolError("This action requires confirmation on the paired computer.")
            # Wait out any pending desktop mutation, including disconnect or
            # identity replacement. Do not hold this lock across the actual RPC:
            # foreground work may need another thread to cancel or complete it.
            with self.app.lock:
                self._active()
                if not self._allowed(op) or (autonomous and not self._autonomous()):
                    raise ToolError("The desktop withdrew this permission.")
                if op.name.startswith("models.") and "profile" in params:
                    # Check the credential's current destination after waiting for
                    # any concurrent profile save, before calling the provider.
                    current = self.app.store.get()
                    profile = params["profile"]
                    _provider(current, profile)
                    if not any(x["id"] == profile.get("id") for x in current["profiles"]):
                        raise ToolError("Save the provider before making a request.")
            if op.revision:
                result = self.app.control_extensions.dispatch_reviewed(op, params)
            else:
                result = self._invoke(op.name, params, baseline=None if needs_review else baseline)
            if effect != "read" and not params.get("preview"):
                event = {"method": op.name}
                if isinstance(result, dict):
                    if op.name in {"audit.start", "audit.resume", "audit.reconfigure", "demo.start", "models.acceptance.start", "corrections.investigate"}:
                        event.update({k: result[k] for k in ("run_id", "execution_mode") if k in result})
                        if "execution_mode" in params:
                            event["execution_mode"] = params["execution_mode"]
                    if op.name in {"updates.install", "updates.rollback", "updates.automatic.install"}:
                        event.update({k: result[k] for k in ("restart_required", "activation_executable") if k in result})
                    if (op.name == "workspace.run" and result.get("action") in {"analytics", "forecast"}
                            and self._autonomous() and self.approved()):
                        event["result"] = _workspace_preview(result)
                if op.name in ("history.delete", "history.clear"):
                    event.update({k: params[k] for k in ("run_id", "run_ids") if k in params})
                if op.name in ("desktop.navigate", "desktop.pace", "desktop.select"):
                    event.update(params)
                self.app.emit({"event": "assistant.changed", "data": event})
        except Exception as exc:
            self._record(op.name, "failed_or_denied", ref)
            if isinstance(exc, ToolError):
                raise
            raise ToolError(f"{op.name} did not complete ({type(exc).__name__}). Check its schema, busy state and local permissions.") from None
        self._record(op.name, "completed", ref)
        if op.name in _REVOKE and result == {"connected": False, "state": "disconnected"}:
            return result
        self._active()
        return self._bounded(result)

    def _owns_run(self, record, namespace):
        # Match MemoryStore._namespace_for_run, using the very snapshot we
        # disclose. A missing checkpoint must never imply current ownership.
        if not _run_id(record.get("run_id")):
            return False
        if record.get("intelligence_contract") != 1:
            return namespace == ("local", "local")
        if record.get("intelligence_namespace_available") is False:
            return False
        try:
            return self.app.memory._normalized_namespace(record.get("intelligence_config", {})) == namespace
        except ValueError:
            return False

    def _check_runs(self, params):
        selected = [params[key] for key in ("run_id", "verified_run_id") if key in params]
        selected.extend(params.get("run_ids", ()))
        if not selected:
            return
        namespace = self.app.memory._namespace()
        for run in selected:
            if not _run_id(run):
                raise ToolError("Select an audit in the current account.")
            record = self.app.record(run)
            if record.get("run_id") != run or not self._owns_run(record, namespace):
                raise ToolError("Select an audit in the current account.")

    def _authorize(self, op, p, effect, baseline=None):
        name = op.name
        self._check_runs(p)
        review = effect == "destructive" and not (name == "workspace.reset" and p.get("preview") is True)
        autonomous = self._autonomous()
        if autonomous:
            if op.reversible:
                review = False
            elif name in {"settings.save", "audit.reconfigure"} and baseline is not None:
                review = not _routine_settings(baseline, p["settings"])
            elif name == "intelligence.configure":
                review = not _routine_tuning("aicl", p["config"])
            elif name == "intelligence.alia.configure":
                review = (p.get("consent") is True or "catalogue_sha256" in p
                          or not _routine_tuning("alia", p["choices"]))
        if name == "settings.patch":
            if set(p["changes"]) - _PERFORMANCE:
                raise ToolError("Use settings.save with sharing enabled to edit profiles, budgets or permissions.")
        if name == "intelligence.configure" and {"local_assets", "organization_id", "user_id"} & p["config"].keys():
            raise ToolError("Manage machine identity and executable assets in the desktop app.")
        if name == "intelligence.provisioning.discover" and p.get("url"):
            raise ToolError("Use the configured catalogue. Change executable sources in the desktop app.")
        if name in {"models.local.configure", "models.local.start"} and "endpoint" in p:
            review = True
        if name == "workspace.save" and (
                any(k in p for k in ("shared_settings", "import_path")) or p.get("preset") == "undo"
                or PERMISSIONS.intersection(p.get("values", {}))):
            shared = p.get("shared_settings", {})
            tuning = (autonomous and "import_path" not in p and "preset" not in p and "values" not in p
                      and _routine_tuning(shared.get("subsystem"), shared.get("values")))
            review = not p.get("preview") and not tuning
        if name == "memory.configure" or (name == "intelligence.import" and p.get("approve_preferences")):
            review = True
        if name == "files.list":
            return False
        if name == "files.select":
            return bool(p) and self._new_scope(p) != self._file_scope()
        scope = self._file_scope()
        for field, value in _paths(p):
            if name in {"updates.install", "updates.inspect"} and field == "package_path":
                path = _path(value)
                if path.suffix.lower() != ".gitu":
                    raise ToolError("Choose a signed Get It Taxed update.")
                _check(path, file=True)
                continue
            path = _public_path(value, self.app.data_dir)
            # Selecting paths outside the saved scope requires one local decision.
            writing = field in {"output_path", "output_dir", "export_path"} or name == "intelligence.export"
            roots = ("output_dir",) if writing else ("output_dir", "source_path")
            if not (any(scope.get(k) and path.is_relative_to(Path(scope[k])) for k in roots)
                    or (not writing and scope.get("template_path") == str(path))):
                review = True
            if field == "plan_path" or (writing and path.is_file()):
                review = True
        return review

    def _invoke(self, method, params, *, baseline=None):
        app = self.app
        if method in {"assistant.status", "assistant.repair", "assistant.export", "assistant.disconnect", "assistant.stop"}:
            with app.lock:
                # Never stop or repair a different pairing that won the lock.
                self._active()
                if not self._autonomous() or (method in _REVOKE | {"assistant.repair"} and params.get("confirmed") is not True):
                    raise ToolError("Confirm the action on the current paired connection.")
                result = app.dispatch(method, params)
                if method in _REVOKE:
                    if result.get("connected") is not False:
                        raise ToolError("Check connection status in Get It Taxed.")
                    return {"connected": False, "state": "disconnected"}
                return {"exported": bool(result.get("package")), **{key: result[key] for key in (
                    "connected", "full_control", "share_results", "version", "plugin_version", "state",
                    "marketplace", "autonomous", "last_seen_utc", "cache_state", "refresh_required",
                    "last_contact_utc", "plugin_contact_recent", "tool_success_recent",
                    "cache_message", "selection_warning") if key in result}}
        if method == "credentials.unlock":
            # Windows DPAPI is already scoped to the logged-in user. Only a
            # locked backend needs its operating system's native unlock flow.
            status = app.dispatch("credentials.status", {})
            if status.get("locked") is True:
                self._active()
                status = app.dispatch(method, {})
            return {key: status.get(key) for key in ("backend", "available", "persistent", "locked", "requires_unlock")}
        if method in {"models.local.runtime.import", "models.local.runtime.download",
                      "intelligence.provisioning.download", "intelligence.provisioning.import", "intelligence.runtime.import"}:
            target, args = _approved_archive(app, method, params)
            self._active()
            return app.dispatch(target, args)
        if method == "history.list":
            namespace = app.memory._namespace()
            history = app.dispatch(method, params)
            return {"runs": [row for row in history["runs"] if self._owns_run(row, namespace)]}
        if method == "control.health":
            return {"version": __version__, "active_audits": len(app.active),
                    "model_busy": app.local_models.is_busy, "learning_ready": app.intelligence is not None,
                    "workspace_busy": app.workspace_cancel is not None, "maintenance_pending": app.maintenance.replacing,
                    "learning_busy": app.intelligence_busy, "capabilities": sum(map(self._allowed, app.control_extensions.snapshot().values()))}
        if method == "control.explain":
            if not _run_id(params["run_id"]):
                raise ToolError("Use an audit run ID.")
            return _diagnostics(app.dispatch("audit.status", {"run_id":params["run_id"]}))
        if method == "control.log":
            limit = params.get("limit", 25)
            if not 1 <= limit <= 200:
                raise ToolError("Request between 1 and 200 recent activity entries.")
            return {"entries": self._history()[-limit:]}
        if method == "desktop.status":
            return {key: value for key, value in app.desktop_state.items() if key in {
                "pages", "current_page", "current_section", "mode", "audit_mode", "scope", "navigation_locked", "pace"}}
        if method == "desktop.select":
            return _selection(params, app.desktop_state)
        if method == "desktop.navigate":
            if app.desktop_state["navigation_locked"] or params["page"] not in app.desktop_state["pages"]:
                raise ToolError("Use desktop.status to check the available pages and navigation lock.")
            return {"requested_page": params["page"]}
        if method == "desktop.pace":
            return {"requested_pace": params["pace"]}
        if method == "appearance":
            with app.lock:
                self._active()
                view = app.dispatch("workspace.settings", {"scope": "global"})
                fields = {v["key"]:v for v in view["schema"] if v["category_id"] in APPEARANCE}
                if "values" in params:
                    if set(params["values"]) - fields.keys():
                        raise ToolError("Read appearance to find editable fields and choices.")
                    view = app.dispatch("workspace.save", {"scope": "global", "values": params["values"],
                                                           "revision": view["revision"]})
                return {"revision": view["revision"], "effective": {k:view["effective"][k] for k in fields},
                        "options": list(fields.values())}
        if method == "settings.patch":
            with app.lock:
                self._active()
                result = app.dispatch("settings.save", {"settings": _settings(app, params["changes"])})
                return {k: result["settings"][k] for k in _PERFORMANCE}
        if method == "settings.save":
            with app.lock:
                self._active()
                return app.dispatch(method, {**params, "settings": _settings(app, params["settings"], baseline)})
        if method == "audit.reconfigure":
            from .runtime_configuration import ROUTING_FIELDS

            def routing(record):
                # The service calls this inside its admission lock, then releases
                # that lock while waiting for the old supervisor to stop.
                self._active()
                captured, changes = record["settings"], params["settings"]
                for key in changes.keys() - ROUTING_FIELDS:
                    if (key not in captured or type(changes[key]) is not type(captured[key])
                            or changes[key] != captured[key]):
                        raise ToolError("Only change model routing for a retained audit.")
                current = _settings(app, {k: v for k, v in changes.items() if k in ROUTING_FIELDS}, baseline)
                return {**captured, **{k: current[k] for k in ROUTING_FIELDS if k in current}}

            return app.dispatch(method, {"run_id": params["run_id"], "settings": routing})
        if method == "files.select":
            approved = self._new_scope(params)
            with self.lock:
                self._active()
                self.session_files = approved
                return {"selection": self._file_scope(), "session_selection": approved is not None}
        if method == "files.list":
            return self._list(params)
        if method in {"audit.read", "audit.workbooks"}:
            return self._workbooks(method, params)
        return app.dispatch(method, params)

    @staticmethod
    def _publication(record):
        if (record.get("invocation_active") is not False or record.get("status") not in {"verified", "partial"}
                or not record.get("guided_root") or not record.get("result_workbook")):
            return None
        # A resume can publish a different workbook under the same run ID and filename.
        return tuple(record.get(key) for key in ("run_id", "status", "guided_root", "result_dir", "result_kind",
                                                "result_workbook", "filled_templates", "result_sha256",
                                                "execution_completed_monotonic"))

    def _forget_publication(self, run):
        self._publications.pop(run, None)
        self.artifacts.folders.pop(run, None)
        for path, _, _ in self.artifacts.artifacts.pop(run, ()):
            self.artifacts._blocks.pop(path, None)

    def _workbooks(self, method, params):
        run, offset = params["run_id"], params.get("offset", 0)
        if not _run_id(run) or offset < 0:
            raise ToolError("Check the run ID and offset.")
        record = self.app.dispatch("audit.status", {"run_id": run})
        version = self._publication(record)
        changed = "The audit results changed. List audit.workbooks again from offset zero."
        with self.lock:
            if self._publications.get(run) != version:
                self._forget_publication(run)
            if version is None:
                if method == "audit.read":
                    raise ToolError("Use an artifact listed by audit.workbooks for a completed guided audit.")
                active = record.get("invocation_active") is True
                if active:
                    reason, action = "in_progress", "audit.status"
                elif record.get("status") in {"verified", "partial"} and not record.get("guided_output"):
                    reason, action = "not_guided", "audit.review"
                else:
                    reason, action = "no_publication", "control.explain"
                return {**_summary(record), "active": active, "kind": "unavailable", "reason": reason,
                        "next_operation": action, "total_artifacts": 0, "artifacts": []}
            if method == "audit.workbooks" and offset == 0:
                self.artifacts.folders[run] = Path(record["guided_root"]).parent
                result = self.artifacts._results(run, record, offset)
                self._publications[run] = version
            elif run not in self._publications:
                raise ToolError(changed)
            elif method == "audit.workbooks":
                result = self.artifacts._results(run, record, offset)
            else:
                result = self.artifacts._read_artifact(run, params["artifact_id"], offset)
        # Hashing the workbook can take long enough for a resume to withdraw it.
        latest = self.app.dispatch("audit.status", {"run_id": run})
        if self._publication(latest) != version:
            with self.lock:
                if self._publications.get(run) == version:
                    self._forget_publication(run)
            raise ToolError(changed)
        return result

    def _list(self, params):
        key = {"template":"template_path", "source":"source_path", "output":"output_dir"}[params["root"]]
        base = _public_path(self._file_scope().get(key), self.app.data_dir)
        sub = params.get("relative_path", "")
        if base.is_file() and not sub:
            return {"file": str(base)}
        path = _public_path(str(base / sub), self.app.data_dir)
        if not path.is_relative_to(base) or path.is_file():
            raise ToolError("Choose a folder inside the approved location.")
        offset = params.get("offset", 0)
        if offset < 0:
            raise ToolError("Invalid folder offset.")
        from itertools import islice
        with os.scandir(path) as items:
            rows = list(islice(items, offset, offset + _PAGE + 1))
        return {"folder":str(path), "next_offset":offset + _PAGE if len(rows) > _PAGE else None,
                "items":[{"name":item.name, "directory":item.is_dir(follow_symlinks=False)}
                         for item in rows[:_PAGE] if not item.is_symlink()]}
