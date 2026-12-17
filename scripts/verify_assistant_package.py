"""Run both exported plugins with the packaged interpreter and a private test home."""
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
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

from openpyxl import Workbook, load_workbook
from getittaxed.assistant_connection import dispatch


def isolated_environment(home):
    # Neither subprocess may inherit a real profile, credentials or application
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

        def exchange(request):
            process.stdin.write(json.dumps(request).encode() + b"\n")
            process.stdin.flush()
            if "id" not in request:
                return
            deadline = time.monotonic() + 90
            while True:
                try:
                    line = inbox.get(timeout=max(0, deadline - time.monotonic()))
                except queue.Empty:
                    raise TimeoutError(f"No response to {request['method']}") from None
                assert line, f"Closed before reply to {request['method']}"
                reply = json.loads(line)
                if "event" in reply:
                    if reply["event"] == "assistant.changed":
                        events.append(reply["data"]["method"])
                    continue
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
        assert process.returncode == 0


@contextmanager
def plugin(package_path, env):
    with zipfile.ZipFile(package_path) as package:
        server = json.loads(package.read("mcp.json"))["mcpServers"]["get-it-taxed"]
    assert Path(server["command"]).samefile(sys.executable)
    with wire([server["command"], *server["args"]], server["cwd"], env) as (exchange, _):
        counter = itertools.count(1)

        def request(method, params, *, notify=False):
            body = {"jsonrpc": "2.0", "method": method, "params": params}
            if not notify:
                body["id"] = next(counter)
            return exchange(body)

        def call(name, **args):
            result = request("tools/call", {"name": "get_it_taxed_" + name, "arguments": args})
            assert not result.get("isError"), (name, result.get("content"))
            return result["structuredContent"]

        request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                              "clientInfo": {"name": "packaging", "version": "1"}})
        request("notifications/initialized", {}, notify=True)
        yield call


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


def verify_control(data, env):
    from getittaxed import __file__ as engine_file
    command = [sys.executable, "-B", "-E", "-X", "utf8", "-u", "-m", "getittaxed", "host", "--data-dir", str(data)]
    with wire(command, Path(engine_file).resolve().parents[1], env) as (exchange, events):
        counter = itertools.count()

        def host(method, **params):
            return exchange({"id": str(next(counter)), "method": method, "params": params})

        host("assistant.desktop", pages=["Workspace", "Diagnostics"], current_page="Workspace",
             navigation_locked=False, pace="Medium")
        grant = host("assistant.connect", full_control=True, share_results=True, confirmed=True,
                     template_path="", source_path="", output_dir="", first_row_headings=False)
        try:
            assert grant["connected"] and grant["full_control"] and grant["share_results"]
            with plugin(grant["package"], env) as call:
                assert call("info")["full_control"]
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


def verify(home):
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
    result = dispatch(data, "assistant.connect", {
        "confirmed": True, "share_results": True, "first_row_headings": False,
        "template_path": str(template), "source_path": str(source), "output_dir": str(output)})
    try:
        with plugin(result["package"], env) as call:
            verify_audit(call, output)
    finally:
        dispatch(data, "assistant.disconnect", {"confirmed": True})
    verify_control(data, env)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("The installed assistant checks require Python assertions.")
    with tempfile.TemporaryDirectory() as folder:
        verify(Path(folder).resolve())
