"""Exercise the installed personal plugin and both ZIP modes in a private test home."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote
import zipfile

from openpyxl import Workbook, load_workbook
from getittaxed import __file__ as engine_file, __version__
from getittaxed.personal_marketplace import install as register_source


ENGINE = Path(engine_file).resolve().parents[1]
PLUGIN_FILES = ("plugin.json", "mcp.json", "skills/get-it-taxed/SKILL.md")
FULL_CONTROL = dict(full_control=True, share_results=True, confirmed=True,
                    template_path="", source_path="", output_dir="", first_row_headings=False)


def isolated_environment(home):
    # No subprocess may inherit a real profile, credentials or application
    # overrides from a developer's shell or the build runner.
    allowed = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC",
               "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME",
                              "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "TEMP", "TMP", "TMPDIR"), str(home)))
    return env


@contextmanager
def wire(command, cwd, env):
    """Bound each exchange and close both host and plugin even on probe failure."""
    with subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        inbox = queue.Queue()

        def read():
            try:
                for line in process.stdout:
                    inbox.put(line)
            finally:
                inbox.put(None)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        events = []

        revoked = False

        def exchange(request, *, expect_revoked=False):
            nonlocal revoked
            try:
                process.stdin.write(json.dumps(request).encode() + b"\n")
                process.stdin.flush()
            except BrokenPipeError:
                if not expect_revoked:
                    raise
                assert process.wait(timeout=10) == 2, "Unexpected exit after revocation"
                revoked = True
                return
            if "id" not in request:
                return
            deadline = time.monotonic() + 90
            while True:
                try:
                    line = inbox.get(timeout=max(0, deadline - time.monotonic()))
                except queue.Empty:
                    raise TimeoutError(f"No response to {request['method']}") from None
                if line is None and expect_revoked:
                    assert process.wait(timeout=10) == 2, "Unexpected exit after revocation"
                    revoked = True
                    return
                assert line, f"Closed before reply to {request['method']}"
                reply = json.loads(line)
                if "event" in reply:
                    if reply["event"] == "assistant.changed":
                        events.append(reply["data"]["method"])
                    continue
                assert not expect_revoked, "A stale client received a reply after Stop"
                assert reply.get("id") == request["id"] and "result" in reply, reply.get("error")
                return reply["result"]

        try:
            yield exchange, events
        finally:
            try:
                process.stdin.close()
                process.wait(timeout=20)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)
                reader.join(timeout=5)
        assert process.returncode == (2 if revoked else 0)


def plugin_files(source):
    source = Path(source)
    if source.is_dir():
        return {name: (source / name).read_bytes() for name in PLUGIN_FILES}
    with zipfile.ZipFile(source) as archive:
        assert sorted(archive.namelist()) == sorted(PLUGIN_FILES)
        return {name: archive.read(name) for name in PLUGIN_FILES}


def plugin_command(files, *, full_control=True, synthetic_previous=False):
    descriptor = json.loads(files["plugin.json"])
    assert descriptor["name"] == "get-it-taxed"
    assert not synthetic_previous or full_control
    expected = "0.0.0" if synthetic_previous else ("1.0.0" if full_control else __version__)
    assert descriptor["version"] == expected
    assert descriptor["extensions"]["com.openai"]["requires_local_executor"] is True
    assert b"get_it_taxed_info" in files["skills/get-it-taxed/SKILL.md"]
    servers = json.loads(files["mcp.json"])["mcpServers"]
    assert set(servers) == {"get-it-taxed"}
    server = servers["get-it-taxed"]
    assert server["type"] == "stdio" and Path(server["command"]).samefile(sys.executable)
    assert Path(server["cwd"]).samefile(ENGINE)
    assert server["args"][:-1] == ["-B", "-E", "-X", "utf8", "-u", "-m", "getittaxed.assistant_connection"]
    assert re.fullmatch("[a-f0-9]{32}", server["args"][-1])
    return [server["command"], *server["args"]]


@contextmanager
def plugin(source, env, *, full_control=True, synthetic_previous=False):
    command = plugin_command(plugin_files(source), full_control=full_control, synthetic_previous=synthetic_previous)
    with wire(command, ENGINE, env) as (exchange, _):
        counter = itertools.count(1)

        def request(method, params, *, notify=False, expect_revoked=False):
            body = {"jsonrpc": "2.0", "method": method, "params": params}
            if not notify:
                body["id"] = next(counter)
            return exchange(body, expect_revoked=expect_revoked)

        def call(name, *, expect_revoked=False, **args):
            result = request("tools/call", {"name": "get_it_taxed_" + name, "arguments": args},
                             expect_revoked=expect_revoked)
            if expect_revoked:
                return
            assert not result.get("isError"), (name, result.get("content"))
            return result["structuredContent"]

        request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                              "clientInfo": {"name": "packaging", "version": "1"}})
        request("notifications/initialized", {}, notify=True)
        yield call


def verify_discovery(call):
    """Compare every advertised action with the installed engine without executing it."""
    from getittaxed.control_catalog import OPERATIONS

    expected = {name: op for name, op in OPERATIONS.items() if op.effect != "local"}
    info = call("info")
    assert info["version"] == __version__ and info["autonomous"] and info["share_results"]
    assert info["operation_count"] == len(expected) > 0
    seen = set()
    while True:
        page = call("search", offset=len(seen))
        assert page["operations"] and page["total"] == len(expected)
        for item in page["operations"]:
            name = item["name"]
            assert name in expected and name not in seen, name
            for field in ("description", "network", "effect", "revision"):
                assert item[field] == getattr(expected[name], field), (name, field)
            seen.add(name)
        if page["next_offset"] is None:
            break
        assert page["next_offset"] == len(seen) < len(expected)
    assert seen == set(expected)
    descriptions = {}
    for name in sorted(seen):
        response = call("describe", operation=name)
        for field, value in expected[name].describe().items():
            assert response[field] == value, (name, field)
        descriptions[name] = response
    wire_catalog = json.dumps(descriptions, sort_keys=True, separators=(",", ":")).encode()
    return {"app_version": info["version"], "paired_operations": len(expected), "discovered": len(seen),
            "described": len(descriptions), "catalog_sha256": hashlib.sha256(wire_catalog).hexdigest()}


def verify_audit(call, output):
    assert call("info")["mode"] == "deterministic"
    run = call("start")["run_id"]
    deadline = time.monotonic() + 120
    while (status := call("status", run_id=run))["active"]:
        assert time.monotonic() < deadline, "MCP Excel run timed out"
        time.sleep(.25)
    assert status["status"] == "verified", call("diagnostics", run_id=run)
    results = call("results", run_id=run)
    assert results["kind"] == "template" and results["total_artifacts"] == 1
    buffer = bytearray()
    while True:
        block = call("read", run_id=run, artifact_id=0, offset=len(buffer))
        buffer.extend(base64.b64decode(block["base64"], validate=True))
        if block["next_offset"] is None:
            break
        assert len(buffer) == block["next_offset"]
    saved, = (output / results["folder"]).glob("*/Results/*.xlsx")
    assert buffer == saved.read_bytes()
    book = load_workbook(io.BytesIO(buffer), data_only=True)
    assert (book["Sheet"]["B5"].value, book["Sheet"]["B6"].value) == (6.75, 2)
    book.close()
    print("Local plugin verified two Excel results. SHA256", hashlib.sha256(buffer).hexdigest())


@contextmanager
def desktop(data, env):
    command = [sys.executable, "-B", "-E", "-X", "utf8", "-u", "-m", "getittaxed", "host", "--data-dir", str(data)]
    with wire(command, ENGINE, env) as (exchange, events):
        counter = itertools.count()

        def host(method, **params):
            return exchange({"id": str(next(counter)), "method": method, "params": params})

        host("assistant.desktop", pages=["Workspace", "Diagnostics"], current_page="Workspace",
             navigation_locked=False, pace="Medium")
        yield host, events


def verify_control(data, env):
    with desktop(data, env) as (host, events):
        grant = host("assistant.connect", **FULL_CONTROL)
        try:
            assert grant["connected"] and grant["full_control"] and grant["share_results"]
            with plugin(grant["package"], env) as call:
                info = call("info")
                assert info["full_control"] and not info["autonomous"]
                actions = call("search", query="appearance")["operations"]
                assert any(item["name"] == "appearance" for item in actions)
                modes = call("query", operation="audit.modes", parameters={})["modes"]
                assert {"deterministic", "hybrid", "agentic"} <= {mode["id"] for mode in modes}
                assert call("query", operation="desktop.status")["current_page"] == "Workspace"
                call("execute", operation="desktop.navigate", parameters={"page": "Diagnostics"})
                # Each side must observe the other's write on the same live engine.
                host("workspace.save", scope="global", values={"theme": "light"})
                assert call("query", operation="appearance")["effective"]["theme"] == "light"
                call("execute", operation="appearance", parameters={"values": {"theme": "dark"}})
                assert host("workspace.settings", scope="global")["effective"]["theme"] == "dark"
                assert "desktop.navigate" in events and "appearance" in events
        finally:
            host("assistant.disconnect", confirmed=True)
        assert host("assistant.status")["connected"] is False
    print("Full plugin verified live desktop discovery, navigation events, all mode IDs and shared theme.")


def verify_marketplace(home, env):
    data = home / "GetItTaxed"
    source = home / ".codex/plugins/get-it-taxed"
    config = source / "mcp.json"
    catalogue = home / ".agents/plugins/marketplace.json"
    selection = data / "assistant/selection.json"
    link = "codex://plugins/get-it-taxed?marketplacePath=" + quote(str(catalogue), safe="")
    with desktop(data, env) as (host, events):
        assert not host("assistant.status")["connected"]
        assert not source.exists() and not catalogue.exists() and not selection.exists()
        prepared = json.loads((data / "assistant/prepared.json").read_bytes())
        assert prepared["app"] == __version__ and prepared["plugin"] == "1.0.0"
        bundled = ENGINE / "getittaxed/plugin_source"
        assert prepared["source"] == {name: hashlib.sha256((bundled / name).read_bytes()).hexdigest()
                                      for name in PLUGIN_FILES}
        # A stale saved selection cannot break app control or leave a partial file grant.
        options = {**FULL_CONTROL, "template_path": str(home / "Missing.xlsx"),
                   "source_path": str(home / "Source"), "output_dir": str(home / "Reports"),
                   "first_row_headings": True}
        grant = host("assistant.pair", **options)
        empty = dict(template_path="", source_path="", output_dir="", first_row_headings=False)
        for response in (grant, host("assistant.status")):
            assert response["connected"] and response["marketplace"] and response["state"] == "prepared"
            assert response["selection_warning"] and all(response[k] == v for k, v in empty.items())
            assert response["version"] == __version__ and response["message"] and not response["last_seen_utc"]
            assert not response["package"] and response["install_url"] == link
            assert Path(response["marketplace_path"]) == catalogue and Path(response["config_path"]) == config
        assert not list((data / "assistant").rglob("*.zip"))
        for path in (catalogue, selection, *(source / name for name in PLUGIN_FILES)):
            assert path.resolve(strict=True) == path and path.is_file()
        entries = json.loads(catalogue.read_bytes())["plugins"]
        entry, = [item for item in entries if item["name"] == "get-it-taxed"]
        assert entry["source"]["source"] == "local"
        assert (home / entry["source"]["path"]).resolve(strict=True) == source
        generated = plugin_files(source)
        assert grant["config_sha256"] == hashlib.sha256(generated["mcp.json"]).hexdigest()
        for name in ("plugin.json", "skills/get-it-taxed/SKILL.md"):
            assert generated[name] == (bundled / name).read_bytes()
        command = plugin_command(generated)
        approval = json.loads(selection.read_bytes())
        assert command[-1] == approval["id"]
        assert all(approval["pipe_secret"].encode() not in item
                   for item in (*generated.values(), catalogue.read_bytes()))
        with plugin(source, env) as call:
            # Protocol initialization alone is not proof of a working tool.
            assert host("assistant.status")["state"] == "prepared"
            info = call("info")
            assert info["full_control"] and info["autonomous"] and info["share_results"]
            assert info["selection"] == empty
            active = host("assistant.status")
            assert active["state"] == "active" and active["last_seen_utc"]
            for theme in ("light", "dark"):
                # This reversible action would ask for confirmation in the
                # older full-control ZIP. The private test host has no operator.
                assert call("execute", operation="workspace.cancel")["cancelled"] is False
                call("execute", operation="appearance", parameters={"values": {"theme": theme}})
                assert host("workspace.settings", scope="global")["effective"]["theme"] == theme
            assert events.count("appearance") == 2 and events.count("workspace.cancel") == 2
            exported = Path(host("assistant.export")["package"])
            assert exported.resolve(strict=True).is_relative_to(data)
            assert plugin_files(exported) == generated
            assert Path(host("assistant.status")["package"]) == exported
            assert call("query", operation="desktop.status")["current_page"] == "Workspace"

            config.unlink()
            assert host("assistant.status")["state"] == "repair"
            host("assistant.repair", confirmed=True)
            assert plugin_files(source) == generated
            assert call("query", operation="appearance")["effective"]["theme"] == "dark"
            (source / "skills/get-it-taxed/SKILL.md").unlink()
            monitoring = call("query", operation="assistant.status")
            assert monitoring["state"] == "repair" and monitoring["selection_warning"]
            assert not {"config_path", "install_url", "template_path", "pipe_secret", "id"} & monitoring.keys()
            repaired = call("execute", operation="assistant.repair", parameters={"confirmed": True})
            assert repaired["marketplace"] and repaired["connected"] and repaired["state"] == "active"
            assert plugin_files(source) == generated and json.loads(selection.read_bytes()) == approval
        with plugin(exported, env) as call:
            assert call("info")["autonomous"]

    # Simulate the app-managed source left by a previous version. The next
    # installed host must update it without rotating the user's permission.
    old = {**json.loads(generated["plugin.json"]), "version": "0.0.0"}
    # Register it as an owned revision with matching hashes, never as a user edit.
    previous = {**generated, "plugin.json": json.dumps(old).encode()}
    register_source(home, previous)
    assert plugin_files(source) == previous
    # Construct only in the probe's disposable, initially empty home. The host
    # must leave this simulated ChatGPT cache intact even when access expires.
    assert json.loads(catalogue.read_bytes())["name"] == "local-personal"
    cache = home / ".codex/plugins/cache/local-personal/get-it-taxed/local"
    cache.mkdir(parents=True, exist_ok=False)
    for name, contents in previous.items():
        target = cache / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(contents)
    timestamps = {name: (cache / name).stat().st_mtime_ns for name in previous}
    with desktop(data, env) as (host, events):
        assert plugin_files(source) == generated
        assert json.loads(selection.read_bytes()) == approval
        status = host("assistant.status")
        assert status["cache_state"] == "stale" and status["refresh_required"] and status["cache_message"]
        cached, = status["lifecycle"]["cache"]["copies"]
        assert cached["reason"] == "plugin_version" and cached["binding_current"]
        assert cached["version"] == "0.0.0" and cached["config_sha256"] == grant["config_sha256"]
        assert plugin_files(cache) == previous
        with plugin(cache, env, synthetic_previous=True) as call:
            discovery = verify_discovery(call)
            monitoring = call("query", operation="assistant.status")
            assert monitoring["state"] == "active" and monitoring["version"] == __version__
            assert monitoring["plugin_version"] == prepared["plugin"] and monitoring["cache_state"] == "stale"
            assert monitoring["refresh_required"] and monitoring["cache_message"]
        with plugin(source, env) as call:
            assert call("query", operation="appearance")["effective"]["theme"] == "dark"
            assert host("assistant.status")["state"] == "active"
            run = call("execute", operation="demo.start")["run_id"]
            stopped = host("assistant.stop", confirmed=True)
            assert not stopped["connected"] and stopped["cancel_requested"] >= 1
            assert not host("assistant.status")["connected"] and not selection.exists()
            assert not config.exists() and not json.loads(catalogue.read_bytes())["plugins"]
            # Try to write from the already authenticated process, then try
            # launching a fresh process with a cached command from the ZIP.
            call("execute", operation="appearance", parameters={"values": {"theme": "light"}}, expect_revoked=True)
        stale = subprocess.run(command, cwd=ENGINE, env=env, input=b"", capture_output=True, timeout=30)
        assert stale.returncode == 2 and not stale.stdout
        deadline = time.monotonic() + 60
        while (status := host("audit.status", run_id=run))["invocation_active"]:
            assert time.monotonic() < deadline, "Stop did not release its synthetic audit"
            time.sleep(.2)
        assert status["status"] == "cancelled"
        assert host("workspace.settings", scope="global")["effective"]["theme"] == "dark"
        assert "appearance" not in events
        fresh = host("assistant.pair", **FULL_CONTROL)
        assert fresh["marketplace"] and fresh["state"] == "prepared" and not fresh["selection_warning"]
        updated = json.loads(selection.read_bytes())
        assert updated["id"] != approval["id"] and updated["pipe_secret"] != approval["pipe_secret"]
        expired, = fresh["lifecycle"]["cache"]["copies"]
        assert fresh["cache_state"] == "stale" and expired["reason"] == "expired_binding"
        stale = subprocess.run(command, cwd=ENGINE, env=env, input=b"", capture_output=True, timeout=30)
        assert stale.returncode == 2 and not stale.stdout
        with plugin(source, env) as call:
            assert call("info")["version"] == __version__
            receipt = call("execute", operation="assistant.disconnect", parameters={"confirmed": True})
            assert receipt == {"connected": False, "state": "disconnected"}
            call("info", expect_revoked=True)
        assert not host("assistant.status")["connected"] and not selection.exists()
        assert not config.exists() and not json.loads(catalogue.read_bytes())["plugins"]
    assert plugin_files(cache) == previous
    assert timestamps == {name: (cache / name).stat().st_mtime_ns for name in previous}
    print(json.dumps({"personal_marketplace": {**discovery, "cached_version": cached["version"],
                      "plugin_version": prepared["plugin"], "cached_files_untouched": True,
                      "stale_selection_cleared": True, "monitor_repair": True,
                      "reconnect_invalidated_old_command": True, "self_disconnect": True}}, sort_keys=True))
    print("Personal marketplace verified local MCP execution, repair, upgrade refresh, ZIP export and revocation.")


def verify(home):
    if not home.is_absolute() or home != home.resolve(strict=True) or any(home.iterdir()):
        raise ValueError("The installed assistant probe requires an empty temporary home.")
    source = home / "Source"
    source.mkdir()
    template, data, output = home / "Template.xlsx", home / "GetItTaxed", home / "Reports"
    (source / "rows.json").write_text('[{"Units": "1.25"}, {"Units": "5.50"}]', encoding="utf-8")
    workbook = Workbook()
    workbook.active["A1"] = "Write sum of Units in B5"
    workbook.active["A2"] = "Write count of rows in B6"
    workbook.save(template)
    workbook.close()
    env = isolated_environment(home)
    verify_marketplace(home, env)
    with desktop(data, env) as (host, _):
        result = host("assistant.connect", confirmed=True, share_results=True, first_row_headings=False,
                      template_path=str(template), source_path=str(source), output_dir=str(output))
        try:
            with plugin(result["package"], env, full_control=False) as call:
                verify_audit(call, output)
        finally:
            host("assistant.disconnect", confirmed=True)
    verify_control(data, env)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("The installed assistant checks require Python assertions.")
    with tempfile.TemporaryDirectory() as folder:
        verify(Path(folder).resolve())
