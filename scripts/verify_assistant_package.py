"""Start the computer-specific plugin with the interpreter that exported it."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

from openpyxl import Workbook, load_workbook
from getittaxed.assistant_connection import dispatch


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
    result = dispatch(data, "assistant.connect", {
        "confirmed": True, "share_results": True, "first_row_headings": False,
        "template_path": str(template), "source_path": str(source), "output_dir": str(output)})
    with zipfile.ZipFile(result["package"]) as package:
        server = json.loads(package.read("mcp.json"))["mcpServers"]["get-it-taxed"]
    assert Path(server["command"]).samefile(sys.executable)
    env = dict(os.environ, HOME=str(home), LOCALAPPDATA=str(home), XDG_DATA_HOME=str(home))
    with subprocess.Popen([server["command"], *server["args"]], cwd=server["cwd"], env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        def request(method, params, seq=None):
            data = {"jsonrpc": "2.0", "method": method, "params": params}
            if seq is not None:
                data["id"] = seq
            process.stdin.write(json.dumps(data).encode() + b"\n")
            process.stdin.flush()
            if seq is not None:
                reply = json.loads(process.stdout.readline())
                assert reply["id"] == seq and "result" in reply, reply.get("error")
                return reply["result"]

        counter = iter(range(2, 100000))

        def call(name, **args):
            result = request("tools/call", {"name": "get_it_taxed_" + name, "arguments": args}, next(counter))
            assert not result.get("isError"), name
            return result["structuredContent"]

        try:
            request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                  "clientInfo": {"name": "packaging", "version": "1"}}, 1)
            request("notifications/initialized", {})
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
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                raise
            dispatch(data, "assistant.disconnect", {"confirmed": True})
        assert process.returncode == 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        verify(Path(folder).resolve())
