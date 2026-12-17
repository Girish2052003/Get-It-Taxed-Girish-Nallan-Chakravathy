"""Public MCP boundaries and real deterministic Excel output, without a network or API key."""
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
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed.mcp import AuditMCP, MODERN, PREFIX, MAX_LINE, _stdio
from getittaxed.mcp_workspace import CHUNK, ToolError


def request(method, params=None, identity=1):
    return {"jsonrpc": "2.0", "id": identity, "method": method, "params": params or {}}


CLIENT = {"name": "integration", "version": "1"}
INIT = request("initialize", {"protocolVersion": "2025-11-25", "clientInfo": CLIENT, "capabilities": {}})
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}


class LocalAuditMCP(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.template = self.root / "private-name.xlsx"
        self.source = self.root / "private-input"
        self.source.mkdir()
        (self.source / "private-orders.json").write_text(json.dumps([
            {"Amount": "4.50", "Code": "A"}, {"Amount": "1.75", "Code": "B"}]))
        book = Workbook()
        book.active["A1"] = "Write sum of Amount in B5"
        book.active["A2"] = "Write count of rows in B6"
        book.save(self.template)
        self.output = self.root / "private-output"
        self.data = self.root / "private-app"
        self.paths = (self.template, self.source, self.output, self.data)

    def server(self, share=False):
        server = AuditMCP(*self.paths, share_results=share)
        self.addCleanup(server.close)
        return server

    def ready(self, share=False):
        server = self.server(share)
        self.assertEqual("2025-11-25", server.handle(INIT)["result"]["protocolVersion"])
        self.assertIsNone(server.handle(READY))
        return server

    def call(self, server, name, **args):
        return server.handle(request("tools/call", {"name": "get_it_taxed_" + name, "arguments": args}))

    def test_stdio_cli_handshake_and_limited_tool_list(self):
        raw = b"".join(json.dumps(r).encode() + b"\n" for r in (INIT, READY, request("tools/list", identity="list")))
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", "-u", "-m", "getittaxed", "mcp",
                            "--template", str(self.template), "--source", str(self.source), "--output",
                            str(self.output), "--data-dir", str(self.data)], input=raw,
                           cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=30)
        self.assertEqual(0, p.returncode, p.stderr)
        first, second = map(json.loads, p.stdout.splitlines())
        self.assertEqual({"tools": {"listChanged": False}}, first["result"]["capabilities"])
        self.assertEqual("list", second["id"])
        tools = second["result"]["tools"]
        self.assertEqual({"get_it_taxed_" + name for name in ("info", "start", "status", "results", "diagnostics", "cancel")},
                         {t["name"] for t in tools})
        self.assertTrue(all(not t["inputSchema"]["additionalProperties"] for t in tools))
        self.assertFalse(self.data.exists())

    def test_modern_requests_carry_their_own_version(self):
        server = self.server()
        meta = {PREFIX + "protocolVersion": MODERN, PREFIX + "clientInfo": CLIENT,
                PREFIX + "clientCapabilities": {}}
        reply = server.handle(request("server/discover", {"_meta": meta}))["result"]
        self.assertEqual("complete", reply["resultType"])
        self.assertIn(MODERN, reply["supportedVersions"])
        self.assertIn("tools", server.handle(request("tools/list", {"_meta": meta}))["result"])
        self.assertIn("error", server.handle(request("tools/list")))
        del meta[PREFIX + "clientInfo"]
        self.assertIn("tools", server.handle(request("tools/list", {"_meta": meta}))["result"])
        del meta[PREFIX + "clientCapabilities"]
        self.assertEqual(-32602, server.handle(request("server/discover", {"_meta": meta}))["error"]["code"])
        meta[PREFIX + "clientCapabilities"] = {}
        meta[PREFIX + "protocolVersion"] = "2099-01-01"
        self.assertEqual(-32022, server.handle(request("tools/list", {"_meta": meta}))["error"]["code"])

    def test_framing_rejects_duplicate_fields_invalid_utf8_and_large_lines(self):
        server = self.ready()
        writer = io.BytesIO()
        data = (b'{"jsonrpc":"2.0","id":0,"method":"ping","method":"tools/call"}\n'
                + b'\xFF\n' + b"x" * (MAX_LINE + 1) + b"\n" + json.dumps(request("ping")).encode() + b"\n")
        _stdio(server, io.BytesIO(data), writer)
        responses = [json.loads(row) for row in writer.getvalue().splitlines()]
        self.assertEqual([-32700] * 3, [row["error"]["code"] for row in responses[:-1]])
        self.assertEqual({}, responses[-1]["result"])

    def test_no_ambient_desktop_authority(self):
        server = self.server()
        message = request("tools/call", {"name": "get_it_taxed_start", "arguments": {}})
        self.assertIn("error", server.handle(message))
        server.handle(INIT)
        self.assertIn("error", server.handle(message))
        server.handle(READY)
        message.pop("id")
        self.assertIsNone(server.handle(message))
        self.assertIn("error", server.handle(request("settings.get")))
        self.assertIn("error", self.call(server, "read", run_id="a" * 32, artifact_id=0))
        for args in ({"output_dir": str(self.output)}, {"execution_mode": "agentic"},
                     {"first_row_headings": True}, {"extra_source_paths": ["../"]}, {"plan": "x"}):
            self.assertTrue(self.call(server, "start", **args)["result"]["isError"])
        for identity in ("../", "f" * 32, None, False, {}, 1):
            self.assertTrue(self.call(server, "cancel", run_id=identity)["result"]["isError"])
        self.assertFalse(self.output.exists())
        self.assertFalse(self.data.exists())

    def test_folder_overlap_and_redirects(self):
        with self.assertRaises(ToolError):
            AuditMCP("relative.xlsx", self.source, self.output, self.data)
        overlap = AuditMCP(self.template, self.source, self.source / "out", self.data)
        self.addCleanup(overlap.close)
        overlap.handle(INIT)
        overlap.handle(READY)
        self.assertTrue(self.call(overlap, "start")["result"]["isError"])
        server = self.ready()
        try:
            self.output.symlink_to(self.source, target_is_directory=True)
        except OSError:
            self.skipTest("Current account cannot create a temporary symlink.")
        self.assertTrue(self.call(server, "start")["result"]["isError"])
        self.assertFalse(self.data.exists())

    def test_diagnostics_only_for_matching_desktop_selection_and_exclude_free_text(self):
        server = self.ready()
        rid = "a" * 32
        path = self.data / "runs" / rid / "run.json"
        path.parent.mkdir(parents=True)
        record = {"run_id": rid, "template_path": str(self.template), "source_path": str(self.source),
                  "output_dir": str(self.output / "some-private-dir"), "status": "waiting", "engine_version": "1.2.3",
                  "execution_mode": "agentic", "settings": {"api_key": "private-key"},
                  "local_preview_status": "partial", "local_preview_cells": 14,
                  "local_preview_workbook": "private-path", "local_preview_error": "private-error",
                  "progress": {"message": "private-caption"}, "summary": {"amount": 42197},
                  "issues": [{"category": "model_budget_exhausted", "reason": "private-log",
                              "used_calls": 16, "max_calls": 100, "reserved_tokens": "private-injection"},
                             {"category": "private-unknown-value"}]}
        path.write_text(json.dumps(record))
        response = self.call(server, "info")
        self.assertNotIn("private-", json.dumps(response))
        self.assertNotIn("42197", json.dumps(response))
        report = response["result"]["structuredContent"]["recent_matching_desktop_audit"]
        self.assertEqual("partial", report["local_preview_status"])
        self.assertEqual({"local_preview_cells": 14}, report["counts"])
        self.assertEqual({"used_calls": 16, "max_calls": 100}, report["budget"])
        self.assertEqual({"model_budget_exhausted", "other"}, {issue["category"] for issue in report["issues"]})
        path.write_text(json.dumps(dict(record, source_path=str(self.root))))
        self.assertIsNone(self.call(server, "info")["result"]["structuredContent"]["recent_matching_desktop_audit"])
        self.assertFalse(self.output.exists())

    def test_only_active_owned_runs_can_be_cancelled(self):
        server = self.ready()
        run = "b" * 32
        server.workspace.folders[run] = self.output
        with patch.object(server.workspace, "app") as app:
            app.dispatch.return_value = {"invocation_active": False}
            self.assertTrue(self.call(server, "cancel", run_id=run)["result"]["isError"])
            app.dispatch.assert_called_once_with("audit.status", {"run_id": run, "compact": False})
            app.dispatch.return_value = {"invocation_active": True}
            self.assertTrue(self.call(server, "cancel", run_id=run)["result"]["structuredContent"]["cancellation_requested"])
            app.dispatch.assert_called_with("audit.cancel", {"run_id": run})

    def test_review_only_output_cannot_be_mistaken_for_a_filled_template(self):
        server = self.ready()
        run = "a" * 32
        folder = self.output / "GetItTaxed-1234"
        server.workspace.folders[run] = folder
        results = folder / "private-branch" / "Results"
        results.mkdir(parents=True)
        path = results / "review.xlsx"
        path.touch()
        with patch.object(server.workspace, "app") as app:
            app.dispatch.return_value = {"status": "partial", "invocation_active": False, "result_kind": "review",
                                         "result_workbook": str(path), "result_dir": str(results),
                                         "guided_root": str(results.parent), "filled_templates": [], "filled_cells": 0}
            result = self.call(server, "results", run_id=run)["result"]["structuredContent"]
            self.assertEqual(("review", 0, 0), (result["kind"], result["filled_templates"], result["counts"]["filled_cells"]))
            self.assertEqual("review", result["artifacts"][0]["kind"])

    def test_shared_results_use_pinned_receipts_and_refuse_substitution(self):
        server = self.ready(share=True)
        run = "b" * 32
        folder = self.output / "GetItTaxed-1234"
        server.workspace.folders[run] = folder
        results = folder / "private-branch" / "Results"
        results.mkdir(parents=True)
        path = results / "generated.xlsx"
        payload = os.urandom(CHUNK + 25)
        record = {"result_dir": str(results), "guided_root": str(results.parent),
                  "result_workbook": str(path), "filled_templates": [str(path)], "result_kind": "template",
                  "result_sha256": {path.name: hashlib.sha256(payload).hexdigest()},
                  "status": "verified", "invocation_active": False, "summary": {"verified_cells": 1}}
        path.write_bytes(b"substituted file")
        with patch.object(server.workspace, "app") as app:
            app.dispatch.return_value = record
            self.call(server, "results", run_id=run)
            self.assertTrue(self.call(server, "read", run_id=run, artifact_id=0)["result"]["isError"])
            server.workspace.artifacts.clear()
            path.write_bytes(payload)
            self.call(server, "results", run_id=run)
            for args in ({"artifact_id": -1}, {"artifact_id": False}, {"artifact_id": 0, "offset": 1},
                         {"artifact_id": 0, "path": str(self.template)}):
                self.assertTrue(self.call(server, "read", run_id=run, **args)["result"]["isError"])
            first = self.call(server, "read", run_id=run, artifact_id=0)["result"]["structuredContent"]
            last = self.call(server, "read", run_id=run, artifact_id=0,
                             offset=first["next_offset"])["result"]["structuredContent"]
            self.assertIsNone(last["next_offset"])
            self.assertEqual(payload, base64.b64decode(first["base64"]) + base64.b64decode(last["base64"]))
            path.write_bytes(b"changed")
            self.assertTrue(self.call(server, "read", run_id=run, artifact_id=0)["result"]["isError"])

    def test_real_local_audit_exports_only_its_generated_workbook(self):
        server = self.ready(share=True)
        before = self.template.read_bytes()
        started = self.call(server, "start")["result"]["structuredContent"]
        run = started["run_id"]
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            status = self.call(server, "status", run_id=run)["result"]["structuredContent"]
            if not status["active"]:
                break
            time.sleep(.1)
        self.assertFalse(status["active"])
        self.assertEqual("verified", status["status"])
        self.assertEqual("deterministic", status["mode"])
        self.assertEqual(2, status["counts"]["verified_cells"])
        self.assertTrue(self.call(self.ready(), "status", run_id=run)["result"]["isError"])
        self.assertEqual([], self.call(server, "diagnostics", run_id=run)["result"]["structuredContent"]["issues"])
        results = self.call(server, "results", run_id=run)["result"]["structuredContent"]
        self.assertNotIn("private-", json.dumps(results))
        self.assertEqual("template", results["kind"])
        self.assertEqual(1, results["total_artifacts"])
        downloaded = self.call(server, "read", run_id=run, artifact_id=0)["result"]["structuredContent"]
        content = base64.b64decode(downloaded["base64"])
        excel = next((self.output / results["folder"]).glob("*/Results/*.xlsx"))
        self.assertEqual(excel.read_bytes(), content)
        self.assertEqual(before, self.template.read_bytes())
        sheet = load_workbook(io.BytesIO(content), data_only=True)["Sheet"]
        self.assertEqual((6.25, 2), (sheet["B5"].value, sheet["B6"].value))
        server.close()
        self.assertTrue(excel.exists())
        self.assertFalse((self.data / "settings.json").exists())
