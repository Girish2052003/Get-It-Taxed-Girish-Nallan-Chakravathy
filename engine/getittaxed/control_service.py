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
from .control_catalog import OPERATIONS
from .control_tools import validate
from .diagnostics import _run_id
from .mcp_workspace import ToolError, Workspace, _check, _path, _diagnostics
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


def _clean(value):
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()
                if re.sub("[^a-z0-9]", "", str(k).lower()) not in _RESTRICTED}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, str):
        return _SECRET.sub("[redacted]", value)
    return value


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
               + preview + "\n\nAllow this action once?")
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


def _settings(app, changes):
    current = app.store.get()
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


class Control:
    def __init__(self, app, grant, approved, confirm=_local_review):
        self.app, self.grant, self.approved, self.confirm = app, grant, approved, confirm
        self.lock = threading.RLock()
        self.pages = OrderedDict()
        self.log = app.data_dir / "assistant" / "activity.json"
        self.artifacts = Workspace(*(str(app.data_dir),) * 4, True, False)

    def _active(self):
        if (self.grant.get("confirmed") is not True or self.grant.get("full_control") is not True
                or not self.approved()):
            raise ToolError("The desktop withdrew this connection.")

    def _allowed(self, op):
        return op.effect != "local" and (not op.private or self.grant.get("share_results") is True)

    def _history(self):
        if not self.log.exists():
            return []
        _check(self.log, file=True)
        return json.loads(self.log.read_bytes())

    def _record(self, name, status, ref):
        with self.lock:
            self.log.parent.mkdir(exist_ok=True, mode=0o700)
            _check(self.log.parent)
            entry = {"time": datetime.now(timezone.utc).isoformat(), "operation": name,
                     "event": status, "request_id": ref}
            atomic_json(self.log, self._history()[-999:] + [entry])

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
        if tool == "info":
            result = {"app": "Get It Taxed", "version": __version__, "full_control": True,
                      "share_results": self.grant["share_results"], "desktop": True,
                      "operation_count": sum(self._allowed(v) for v in OPERATIONS.values())}
            if self.grant["share_results"]:
                result["selection"] = {k: self.grant.get(k) for k in (
                    "template_path", "source_path", "output_dir", "first_row_headings")}
            return result
        if tool == "search":
            terms = args.get("query", "").casefold().split()
            ops = sorted((o for o in OPERATIONS.values() if self._allowed(o) and
                          all(t in (o.name + " " + o.description).casefold() for t in terms)), key=lambda o: o.name)
            start = args.get("offset", 0)
            end = start + _PAGE
            return {"total": len(ops), "next_offset": end if end < len(ops) else None,
                    "operations": [{"name": o.name, "description": o.description,
                                    "effect": o.effect, "network": o.network} for o in ops[start:end]]}
        op = OPERATIONS.get(args["operation"])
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
            needs_review = self._authorize(op, params, effect)
            if needs_review and not self.confirm(op, params):
                raise ToolError("This action requires confirmation on the paired computer.")
            # Wait out any pending desktop mutation, including disconnect or
            # identity replacement. Do not hold this lock across the actual RPC:
            # foreground work may need another thread to cancel or complete it.
            with self.app.lock:
                self._active()
            result = self._invoke(op.name, params)
            if effect != "read" and not params.get("preview"):
                event = {"method": op.name}
                if isinstance(result, dict):
                    if op.name in {"audit.start", "audit.resume", "audit.reconfigure", "demo.start", "models.acceptance.start", "corrections.investigate"}:
                        event.update({k: result[k] for k in ("run_id", "execution_mode") if k in result})
                        if "execution_mode" in params:
                            event["execution_mode"] = params["execution_mode"]
                    if op.name in {"updates.install", "updates.rollback"}:
                        event.update({k: result[k] for k in ("restart_required", "activation_executable") if k in result})
                if op.name in ("history.delete", "history.clear"):
                    event.update({k: params[k] for k in ("run_id", "run_ids") if k in params})
                if op.name in ("desktop.navigate", "desktop.pace"):
                    event.update(params)
                self.app.emit({"event": "assistant.changed", "data": event})
        except Exception as exc:
            self._record(op.name, "failed_or_denied", ref)
            if isinstance(exc, ToolError):
                raise
            raise ToolError(f"{op.name} did not complete ({type(exc).__name__}). Check its schema, busy state and local permissions.") from None
        self._record(op.name, "completed", ref)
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

    def _authorize(self, op, p, effect):
        name = op.name
        self._check_runs(p)
        review = effect == "destructive" and not (name == "workspace.reset" and p.get("preview") is True)
        if name == "settings.patch":
            if set(p["changes"]) - _PERFORMANCE:
                raise ToolError("Use settings.save with sharing enabled to edit profiles, budgets or permissions.")
        if name.startswith("models.") and "profile" in p:
            current = self.app.store.get()
            _provider(current, p["profile"])
            if not any(x["id"] == p["profile"].get("id") for x in current["profiles"]):
                raise ToolError("Save the provider before making a request.")
        if name == "intelligence.configure" and {"local_assets", "organization_id", "user_id"} & p["config"].keys():
            raise ToolError("Manage machine identity and executable assets in the desktop app.")
        if name == "intelligence.provisioning.discover" and p.get("url"):
            raise ToolError("Use the configured catalogue. Change executable sources in the desktop app.")
        if name in {"models.local.configure", "models.local.start"} and "endpoint" in p:
            review = True
        if name == "workspace.save" and (
                any(k in p for k in ("shared_settings", "import_path")) or p.get("preset") == "undo"
                or PERMISSIONS.intersection(p.get("values", {}))):
            review = not p.get("preview")
        if name == "memory.configure" or (name == "intelligence.import" and p.get("approve_preferences")):
            review = True
        if name == "files.list":
            return False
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
            if not (any(self.grant.get(k) and path.is_relative_to(Path(self.grant[k])) for k in roots)
                    or (not writing and self.grant.get("template_path") == str(path))):
                review = True
            if field == "plan_path" or (writing and path.is_file()):
                review = True
        return review

    def _invoke(self, method, params):
        app = self.app
        if method == "history.list":
            namespace = app.memory._namespace()
            history = app.dispatch(method, params)
            return {"runs": [row for row in history["runs"] if self._owns_run(row, namespace)]}
        if method == "control.health":
            return {"version": __version__, "active_audits": len(app.active),
                    "model_busy": app.local_models.is_busy, "learning_ready": app.intelligence is not None,
                    "workspace_busy": app.workspace_cancel is not None, "maintenance_pending": app.maintenance.replacing,
                    "learning_busy": app.intelligence_busy, "capabilities": sum(map(self._allowed, OPERATIONS.values()))}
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
            return dict(app.desktop_state)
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
                return app.dispatch(method, {**params, "settings": _settings(app, params["settings"])})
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
                current = _settings(app, {k: v for k, v in changes.items() if k in ROUTING_FIELDS})
                return {**captured, **{k: current[k] for k in ROUTING_FIELDS if k in current}}

            return app.dispatch(method, {"run_id": params["run_id"], "settings": routing})
        if method == "files.list":
            return self._list(params)
        if method in {"audit.read", "audit.workbooks"}:
            run = params["run_id"]
            if not _run_id(run) or params.get("offset", 0) < 0:
                raise ToolError("Check the run ID and offset.")
            record = app.dispatch("audit.status", {"run_id":run})
            if not record.get("guided_root") or record.get("invocation_active"):
                raise ToolError("Use a completed guided audit with a result folder.")
            with self.lock:
                self.artifacts.folders[run] = Path(record["guided_root"]).parent
                if method == "audit.workbooks":
                    return self.artifacts._results(run, record, params.get("offset", 0))
                return self.artifacts._read_artifact(run, params["artifact_id"], params.get("offset", 0))
        return app.dispatch(method, params)

    def _list(self, params):
        key = {"template":"template_path", "source":"source_path", "output":"output_dir"}[params["root"]]
        base = _public_path(self.grant.get(key), self.app.data_dir)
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
