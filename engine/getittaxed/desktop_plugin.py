"""One reviewed local plugin. The desktop owns all private launch bindings."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import threading
import zipfile

from . import __version__, personal_marketplace
from .config import atomic_json, unique_fields
from .mcp_workspace import _check, _read, _identity, ToolError

SOURCE = Path(__file__).with_name("plugin_source")
SKILL_PATH = "skills/get-it-taxed/SKILL.md"
INTERFACE = "get-it-taxed"
_TIME_LOCK = threading.Lock()
BAD_SOURCE = (ValueError, KeyError, TypeError, OSError, ToolError)


def _json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _source():
    files = {name: _read_checked(SOURCE / name, 1024 * 1024) for name in personal_marketplace.FILES}
    manifest = json.loads(files["plugin.json"], object_pairs_hook=unique_fields)
    if (manifest["name"] != INTERFACE or not manifest["extensions"]["com.openai"]["requires_local_executor"]
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", manifest["version"])):
        raise ValueError("Invalid local assistant interface.")
    return files


def bound_files(uid):
    """Render only typed launch fields. Do not copy approval or financial inputs."""
    if not re.fullmatch("[a-f0-9]{32}", uid):
        raise ValueError("Invalid local approval.")
    files = _source()
    mcp = json.loads(files["mcp.json"], object_pairs_hook=unique_fields)
    server = mcp["mcpServers"][INTERFACE]
    if (list(mcp["mcpServers"]) != [INTERFACE] or server != {
            "type": "stdio", "command": "__INSTALLED_ENGINE__", "cwd": "__ENGINE_DIRECTORY__",
            "args": ["-B", "-E", "-X", "utf8", "-u", "-m", "getittaxed.assistant_connection", "__PAIRING_ID__"]}):
        raise ValueError("Unsupported local assistant launcher.")
    server["command"] = str(Path(sys.executable).absolute())
    server["cwd"] = str(Path(__file__).resolve().parents[1])
    server["args"][-1] = uid
    files["mcp.json"] = _json(mcp)
    return files


def _read_checked(path, maximum=65536):
    identity = _identity(_check(path, file=True))
    if identity[2] > maximum:
        raise ValueError("Unexpected local assistant file size.")
    return _read(path, identity, 0, identity[2])


def _source_digest(files):
    return _hash(_json({name: _hash(files[name]) for name in sorted(files)}))


def _version(number):
    if isinstance(number, str) and re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){2}", number):
        return number
    return ""


def _prepared(path):
    try:
        record = json.loads(_read_checked(path), object_pairs_hook=unique_fields)
        return record if isinstance(record, dict) else {}
    except (FileNotFoundError, ValueError):
        # A damaged private diagnostic can be regenerated. Never use it to
        # reconstruct a missing approval or its secret.
        return {}


def on_startup(app):
    """Refresh approved, owned registrations from this running revision only."""
    from .assistant_connection import _selection, _owner
    path = _selection(app.data_dir)
    files = _source()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _check(path.parent)
    prepared = path.parent / "prepared.json"
    previous = _prepared(prepared)
    values = {"app": __version__, "plugin": json.loads(files["plugin.json"])["version"],
              "source": {k: _hash(v) for k, v in files.items()},
              "location": _hash(_json([str(Path(sys.executable).absolute()), str(SOURCE.parent)]))}
    old_app = _version(previous.get("app"))
    old_plugin = _version(previous.get("plugin"))
    if old_app and old_app != __version__:
        def parts(version):
            return tuple(map(int, version.split(".")))
        transition = "upgrade" if parts(__version__) > parts(old_app) else "rollback"
    elif previous.get("location") and previous["location"] != values["location"]:
        transition = "relocated"
    elif old_plugin and previous.get("source") != values["source"]:
        transition = "source_changed"
    else:
        transition = "current" if old_app else "first_start"
    maintenance = "not_authorized"
    if _check(path, file=True, missing_ok=True) is not None:
        raw = _read_checked(path)
        grant = json.loads(raw, object_pairs_hook=unique_fields)
        def approved():
            return (grant.get("autonomous") is True and grant.get("full_control") is True
                    and grant.get("confirmed") is True and grant.get("share_results") is True
                    and isinstance(grant.get("pipe_secret"), str)
                    and re.fullmatch("[a-f0-9]{64}", grant["pipe_secret"]) is not None
                    and grant.get("owner") == _owner(grant["id"], app.memory._namespace())
                    and _read_checked(path) == raw)
        if approved():
            # Rendering the launcher from this process also repairs relocation.
            # Pairing, sharing, routing and account ownership stay unchanged.
            maintenance = personal_marketplace.refresh(Path.home(), bound_files(grant["id"]), approved)
    elif previous:
        personal_marketplace.finish_removal(Path.home())
    values["handoff"] = {"transition": transition, "previous_app": old_app, "previous_plugin": old_plugin,
                         "maintenance": maintenance}
    if previous != values:
        atomic_json(prepared, values)
    return values["handoff"]


def _record_time(data_dir, grant, filename, field):
    if grant.get("autonomous") is not True:
        return
    from .assistant_connection import _selection
    path = _selection(data_dir)
    with _TIME_LOCK:
        if json.loads(_read_checked(path), object_pairs_hook=unique_fields) != grant:
            return
        atomic_json(path.parent / filename, {
            "id": grant["id"], "version": __version__, field: datetime.now(timezone.utc).isoformat(),
            "binding_sha256": _source_digest(bound_files(grant["id"]))})


def mark_seen(data_dir, grant):
    """Only a successful desktop pipe call can advance this receipt."""
    _record_time(data_dir, grant, "connection.json", "last_seen_utc")


def mark_contact(data_dir, grant):
    """A valid local MCP exchange does not imply a tool reached the PC."""
    _record_time(data_dir, grant, "mcp-contact.json", "last_contact_utc")


def _activity(path, grant, binding, field, now, lifetime):
    try:
        receipt = json.loads(_read_checked(path), object_pairs_hook=unique_fields)
        if (isinstance(receipt, dict) and receipt["id"] == grant["id"] and receipt["version"] == __version__
                and receipt.get("binding_sha256") == binding):
            observed = datetime.fromisoformat(receipt[field])
            age = (now - observed).total_seconds()
            if age >= 0:
                return observed.astimezone(timezone.utc).isoformat(), age < lifetime
    except BAD_SOURCE + (OverflowError, RecursionError):
        pass
    return "", False


def status(path, grant):
    files = bound_files(grant["id"])
    try:
        details = personal_marketplace.inspect_marketplace(Path.home(), files)
    except BAD_SOURCE:
        details = {"marketplace": False}
    now = datetime.now(timezone.utc)
    binding = _source_digest(files)
    contact, recent_contact = _activity(path.parent / "mcp-contact.json", grant, binding, "last_contact_utc", now, 90)
    seen, recent_tool = _activity(path.parent / "connection.json", grant, binding, "last_seen_utc", now, 120)
    state, message = "prepared", "Enable the local plugin in Codex and ask it to check the app version."
    if seen:
        state = "active" if recent_tool else "idle"
        message = ("A local plugin call succeeded recently." if recent_tool else
                   "No recent tool calls. Ask the plugin to check the version in a new local chat.")
    elif recent_contact:
        message = "Local plugin contact detected. Ask the plugin to check this PC's version to verify tool access."
    if not details["marketplace"]:
        state = "repair"
        message = ("The personal plugin entry needs attention. Try Repair connection or Export plugin ZIP. "
                   "Existing marketplace entries were protected.")
        details = {"marketplace": False, "marketplace_path": "", "config_path": "", "install_url": ""}
    cache = (personal_marketplace.inspect_cache(Path.home(), files) if details["marketplace"]
             else {"state": "unverified", "copies": []})
    guidance = {
        "stale": "Codex has an older or incomplete copy. Open the personal plugin, refresh or reinstall it, then start a new chat.",
        "multiple": "Several copies were found. Keep the current personal plugin in Codex and start a new chat.",
        "unverified": "Could not verify the local copy. Check the plugin in Codex.",
        "missing": "Open the personal plugin in Codex to install or enable it.",
        "current": "The cached source matches this installation. A successful tool call confirms access.",
    }
    try:
        prepared = _prepared(path.parent / "prepared.json")
    except BAD_SOURCE:
        prepared = {}
    handoff = prepared.get("handoff", {})
    if not isinstance(handoff, dict):
        handoff = {}
    transition = handoff.get("transition")
    maintenance = handoff.get("maintenance")
    lifecycle = {"cache": cache, "previous_app": _version(handoff.get("previous_app")),
                 "previous_plugin": _version(handoff.get("previous_plugin")),
                 "transition": transition if transition in ("first_start", "current", "upgrade", "rollback",
                     "relocated", "source_changed") else "unknown",
                 "maintenance": maintenance if maintenance in ("not_authorized", "current", "registration_missing",
                     "withdrawn", "registered", "recovered", "duplicates_removed", "refreshed", "restored") else "unknown"}
    return {**details, "config_sha256": _hash(files["mcp.json"]) if details["marketplace"] else "",
            "source_sha256": binding, "lifecycle": lifecycle,
            "cache_state": cache["state"], "refresh_required": cache["state"] in ("stale", "multiple"),
            "cache_message": guidance[cache["state"]] if details["marketplace"] else "",
            "last_contact_utc": contact, "plugin_contact_recent": recent_contact,
            "state": state, "last_seen_utc": seen, "tool_success_recent": recent_tool, "message": message,
            "plugin_version": json.loads(files["plugin.json"])["version"], "version": __version__}


def write_export(target, files):
    """Use a fresh filename for recovery. Never overwrite another user's file."""
    target.parent.mkdir(mode=0o700, exist_ok=True)
    _check(target.parent)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    with target.open("xb") as handle:
        handle.write(data.getvalue())
    return _hash(data.getvalue())


def export(path, grant, files):
    from .assistant_connection import _package
    target = _package(path, grant["id"])
    if target.exists():
        import secrets
        target = target.with_name(target.stem + "-" + secrets.token_hex(5) + target.suffix)
    digest = write_export(target, files)
    atomic_json(path.parent / "export.json", {"id": grant["id"], "package": target.name,
                                             "sha256": digest, "source": {k: _hash(v) for k, v in files.items()}})
    return str(target)


def find_export(path, grant):
    from .assistant_connection import _package
    target = _package(path, grant["id"])
    digest = grant.get("package_sha256")
    try:
        saved = json.loads(_read_checked(path.parent / "export.json"))
        if saved["id"] == grant["id"] and re.fullmatch(re.escape(target.stem) + r"(?:-[0-9a-f]{10})?\.zip", saved["package"]):
            if grant.get("autonomous") and saved["source"] != {k: _hash(v) for k, v in bound_files(grant["id"]).items()}:
                return ""
            target, digest = target.parent / saved["package"], saved["sha256"]
    except BAD_SOURCE:
        pass
    if digest and digest == _hash(_read_checked(target, 1024 * 1024)):
        return str(target)
    return ""


def stop_work(app):
    count = 0
    for cancel, _ in list(app.active.values()):
        cancel.set()
        count += 1
    if app.workspace_cancel is not None:
        app.workspace_cancel.set()
        count += 1
    failures = 0
    for subsystem, method in ((app.local_models, "models.local.cancel"),
                              (app.ml_provisioner, "intelligence.provisioning.cancel")):
        try:
            if subsystem is not None and (subsystem.is_busy if subsystem is app.local_models else subsystem.busy):
                if subsystem is app.local_models:
                    subsystem.dispatch(method, {})
                else:
                    subsystem.cancel()
                count += 1
        except Exception:
            failures += 1
    if app.intelligence is not None:
        try:
            active = app.intelligence.background.status().get("active_job")
            if active:
                app.intelligence.dispatch("intelligence.background.cancel", {"job_id": active})
                count += 1
        except Exception:
            failures += 1
    return count, failures
