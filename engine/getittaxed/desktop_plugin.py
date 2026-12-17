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
    files = {name: (SOURCE / name).read_bytes() for name in ("plugin.json", "mcp.json", SKILL_PATH)}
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


def on_startup(app):
    """Check the bundled source on every desktop start. Never create a grant."""
    from .assistant_connection import _selection, _owner
    path = _selection(app.data_dir)
    files = _source()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _check(path.parent)
    prepared = path.parent / "prepared.json"
    values = {"app": __version__, "plugin": json.loads(files["plugin.json"])["version"],
              "source": {k: _hash(v) for k, v in files.items()}}
    if not prepared.exists() or json.loads(_read_checked(prepared)) != values:
        atomic_json(prepared, values)
    if not path.exists():
        return
    grant = json.loads(_read_checked(path), object_pairs_hook=unique_fields)
    if (grant.get("autonomous") is True and grant.get("full_control") is True and
            grant.get("confirmed") is True and grant.get("share_results") is True and
            grant.get("owner") == _owner(grant["id"], app.memory._namespace())):
        # Keep the pairing ID and connection secret stable across compatible releases.
        personal_marketplace.install(Path.home(), bound_files(grant["id"]))


def mark_seen(data_dir, grant):
    """A completed call is evidence of client activity, never of the client's identity."""
    if grant.get("autonomous") is not True:
        return
    from .assistant_connection import _selection
    path = _selection(data_dir)
    with _TIME_LOCK:
        if json.loads(_read_checked(path))["id"] != grant["id"]:
            return
        atomic_json(path.parent / "connection.json", {
            "id": grant["id"], "version": __version__, "last_seen_utc": datetime.now(timezone.utc).isoformat()})


def status(path, grant):
    files = bound_files(grant["id"])
    try:
        details = personal_marketplace.inspect_marketplace(Path.home(), files)
    except BAD_SOURCE:
        details = {"marketplace": False}
    seen = ""
    state, message = "prepared", "Approve the plugin in ChatGPT Desktop and ask it to check the app version."
    try:
        receipt = json.loads(_read_checked(path.parent / "connection.json"))
        if receipt["id"] == grant["id"] and receipt["version"] == __version__:
            observed = datetime.fromisoformat(receipt["last_seen_utc"])
            age = (datetime.now(timezone.utc) - observed).total_seconds()
            if age >= 0:
                seen = observed.isoformat()
                state = "active" if age <= 120 else "idle"
                message = ("A local plugin call succeeded recently." if state == "active" else
                           "No recent tool calls. Ask the plugin to check the version in a new local chat.")
    except BAD_SOURCE:
        pass
    if not details["marketplace"]:
        state = "repair"
        message = ("The personal plugin entry needs attention. Try Repair connection or Export plugin ZIP. "
                   "Existing marketplace entries were protected.")
        details = {"marketplace": False, "marketplace_path": "", "config_path": "", "install_url": ""}
    return {**details, "config_sha256": _hash(files["mcp.json"]) if details["marketplace"] else "",
            "state": state, "last_seen_utc": seen, "message": message,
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
