"""Exercise the actual exported local plugin with only standard library client code."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from getittaxed import __version__
from getittaxed.assistant_connection import dispatch, serve_connection
from getittaxed.mcp_workspace import ToolError


def conversation():
    messages = [
        {"id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "clientInfo": {"name": "local-test", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": {"name": "get_it_taxed_info"}},
    ]
    return b"".join(json.dumps({"jsonrpc": "2.0", **m}).encode() + b"\n" for m in messages)


class AssistantConnection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        base = self.home / "Library" / "Application Support" if sys.platform == "darwin" else self.home
        self.data = base / "GetItTaxed"
        self.selection = self.data / "assistant" / "selection.json"
        folder = self.home / "private-case ä"
        folder.mkdir()
        template, source = folder / "private-template.xlsx", folder / "private-source"
        source.mkdir()
        # Discovery needs only the local selection, never workbook content.
        template.write_bytes(b"private-synthetic-template")
        (source / "private-input.csv").write_bytes(b"private-synthetic-evidence")
        self.options = {"confirmed": True, "share_results": False, "first_row_headings": False,
                        "template_path": str(template), "source_path": str(source),
                        "output_dir": str(folder / "private-output")}

    def export(self, **changes):
        result = dispatch(self.data, "assistant.connect", {**self.options, **changes})
        self.assertTrue(result["connected"])
        package = Path(result["package"])
        with zipfile.ZipFile(package) as archive:
            self.assertCountEqual(["plugin.json", "mcp.json", "skills/get-it-taxed/SKILL.md"], archive.namelist())
            for name in archive.namelist():
                for marker in (b"private-case", b"private-synthetic"):
                    self.assertNotIn(marker, archive.read(name))
            plugin = json.loads(archive.read("plugin.json"))
            self.assertEqual(__version__, plugin["version"])
            self.assertTrue(plugin["extensions"]["com.openai"]["requires_local_executor"])
            server = json.loads(archive.read("mcp.json"))["mcpServers"]["get-it-taxed"]
        self.assertEqual("stdio", server["type"])
        self.assertEqual(Path(sys.executable).absolute(), Path(server["command"]))
        self.assertEqual(Path(__file__).resolve().parents[1], Path(server["cwd"]))
        self.assertIn("-E", server["args"])
        self.assertEqual(json.loads(self.selection.read_bytes())["id"], server["args"][-1])
        return package, server

    def launch(self, server):
        # Do not let a test read a real desktop profile on any supported OS.
        env = dict(os.environ, HOME=str(self.home), LOCALAPPDATA=str(self.home), XDG_DATA_HOME=str(self.home))
        return subprocess.run([server["command"], *server["args"]], cwd=server["cwd"], env=env,
                              input=conversation(), capture_output=True, timeout=30)

    def test_requires_explicit_selection_and_confirmation(self):
        self.assertFalse(dispatch(self.data, "assistant.status", {})["connected"])
        for invalid in ({"confirmed": False}, {"confirmed": 1}, {"share_results": "yes"},
                        {"first_row_headings": 1}, {"execution_mode": "agentic"},
                        {"output_dir": self.options["source_path"]}):
            with self.subTest(invalid=invalid), self.assertRaises((ValueError, ToolError)):
                dispatch(self.data, "assistant.connect", {**self.options, **invalid})
        self.assertFalse(self.selection.exists())
        self.assertFalse(list(self.home.rglob("*.zip")))

    def test_exported_launcher_defaults_to_local_metadata_only(self):
        package, server = self.export()
        result = self.launch(server)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertNotIn(b"private-", result.stdout + result.stderr)
        init, listing, reply = map(json.loads, result.stdout.splitlines())
        self.assertEqual(__version__, init["result"]["serverInfo"]["version"])
        self.assertNotIn("get_it_taxed_read", [t["name"] for t in listing["result"]["tools"]])
        info = reply["result"]["structuredContent"]
        self.assertEqual("deterministic", info["mode"])
        self.assertFalse(info["share_results"])
        self.assertFalse(info["first_row_headings"])
        self.assertFalse(Path(self.options["output_dir"]).exists())
        self.assertFalse((self.data / "settings.json").exists())
        status = dispatch(self.data, "assistant.status", {})
        self.assertEqual(str(package), status["package"])
        for key in self.options.keys() - {"confirmed"}:
            self.assertEqual(self.options[key], status[key])
        package.write_bytes(b"substituted archive")
        self.assertEqual("", dispatch(self.data, "assistant.status", {})["package"])
        package.unlink()
        self.assertEqual("", dispatch(self.data, "assistant.status", {})["package"])

    def test_invalid_stored_approval_cannot_grant_permissions(self):
        _, server = self.export()
        stored = json.loads(self.selection.read_bytes())
        for key in ("confirmed", "first_row_headings", "share_results"):
            self.selection.write_bytes(json.dumps({**stored, key: 1}).encode())
            writer = io.BytesIO()
            with self.subTest(key=key), self.assertRaises(ValueError):
                serve_connection(self.data, server["args"][-1], io.BytesIO(conversation()), writer)
            self.assertEqual(b"", writer.getvalue())

    def test_replace_and_disconnect_revoke_already_exported_launchers(self):
        _, old = self.export()
        _, new = self.export(share_results=True, first_row_headings=True)
        self.assertNotEqual(old["args"][-1], new["args"][-1])
        for invalid in ({}, {"confirmed": False}, {"confirmed": 1}):
            with self.assertRaises(ValueError):
                dispatch(self.data, "assistant.disconnect", invalid)
        result = self.launch(new)
        self.assertEqual(0, result.returncode, result.stderr)
        _, listing, reply = map(json.loads, result.stdout.splitlines())
        self.assertIn("get_it_taxed_read", [t["name"] for t in listing["result"]["tools"]])
        self.assertTrue(reply["result"]["structuredContent"]["share_results"])
        self.assertTrue(reply["result"]["structuredContent"]["first_row_headings"])
        for server in (old, new):
            if server is new:
                dispatch(self.data, "assistant.disconnect", {"confirmed": True})
            refused = self.launch(server)
            self.assertNotEqual(0, refused.returncode)
            self.assertEqual(b"", refused.stdout)
            self.assertNotIn(b"private-", refused.stderr)
            self.assertNotIn(b"Traceback", refused.stderr)
        self.assertFalse(self.selection.exists())
        self.assertFalse(dispatch(self.data, "assistant.status", {})["connected"])

    def test_disconnect_also_revokes_an_open_stdio_session(self):
        _, server = self.export()
        writer = io.BytesIO()
        data_dir = self.data

        class RevokingClient(io.BytesIO):
            def readline(self, *args):
                line = super().readline(*args)
                if b"tools/list" in line:
                    dispatch(data_dir, "assistant.disconnect", {"confirmed": True})
                return line

        with self.assertRaises(ValueError):
            serve_connection(self.data, server["args"][-1], RevokingClient(conversation()), writer)
        self.assertEqual([1], [json.loads(row)["id"] for row in writer.getvalue().splitlines()])
