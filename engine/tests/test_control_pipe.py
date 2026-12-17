"""End-to-end desktop pairing, revocation and MCP dispatch on isolated local data."""
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from getittaxed.assistant_connection import serve_connection
from getittaxed.control_pipe import DesktopPipe, request
from getittaxed.service import Application


class DesktopPipeChecks(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.data=Path(root.name).resolve()/"state"
        self.app=Application(self.data)
        self.addCleanup(self.app.shutdown)
        self.app.control_pipe=DesktopPipe(self.app)
        self.addCleanup(self.app.control_pipe.close)
        self.options={"confirmed":True,"share_results":False,"full_control":True,
                      "template_path":"","source_path":"","output_dir":"","first_row_headings":False}

    def pair(self):
        reply=self.app.dispatch("assistant.connect",self.options)
        grant=json.loads((self.data/"assistant"/"selection.json").read_bytes())
        with zipfile.ZipFile(reply["package"]) as package:
            self.assertNotIn(grant["pipe_secret"],b"".join(package.read(n) for n in package.namelist()).decode())
        return grant

    def test_control_over_framed_mcp_pipe(self):
        grant=self.pair()
        calls=[("initialize",{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"qa","version":"1"}}),
               ("notifications/initialized",{}),("tools/list",{}),
               ("tools/call",{"name":"get_it_taxed_search","arguments":{"query":"appearance"}}),
               ("tools/call",{"name":"get_it_taxed_execute","arguments":{"operation":"appearance","parameters":{"values":{"theme":"dark"}}}}),
               ("tools/call",{"name":"get_it_taxed_query","arguments":{"operation":"history.list"}})]
        inputs=b"".join(json.dumps({"jsonrpc":"2.0","method":method,"params":params,
                       **({} if i==1 else {"id":i})}).encode()+b"\n" for i,(method,params) in enumerate(calls))
        output=io.BytesIO()
        serve_connection(self.data,grant["id"],io.BytesIO(inputs),output)
        results=[json.loads(line)["result"] for line in output.getvalue().splitlines()]
        self.assertTrue(results[2]["structuredContent"]["operations"])
        self.assertEqual(results[3]["structuredContent"]["effective"]["theme"],"dark")
        self.assertTrue(results[4]["isError"])
        self.assertEqual(self.app.dispatch("workspace.settings",{})["effective"]["theme"],"dark")
        self.app.dispatch("assistant.disconnect",{"confirmed":True})
        with self.assertRaises((ValueError,FileNotFoundError)):
            serve_connection(self.data,grant["id"],io.BytesIO(inputs),io.BytesIO())

    def test_replace_pairing_never_reuses_existing_permission(self):
        initial=self.pair()
        self.assertFalse(request(initial,"info",{})["share_results"])
        self.options["share_results"]=True
        replacement=self.pair()
        self.assertNotEqual(initial["pipe_secret"],replacement["pipe_secret"])
        with self.assertRaises(ValueError):
            serve_connection(self.data,initial["id"],io.BytesIO(),io.BytesIO())
        self.assertTrue(request(replacement,"info",{})["share_results"])

    def test_live_discovery_and_permission_filtering_for_every_registered_operation(self):
        from getittaxed.control_catalog import OPERATIONS
        from getittaxed.mcp_workspace import ToolError
        for sharing in (False, True):
            self.options["share_results"] = sharing
            grant = self.pair()
            expected = {name for name, op in OPERATIONS.items()
                        if op.effect != "local" and (sharing or not op.private)}
            self.assertEqual(request(grant, "info", {})["operation_count"], len(expected))
            seen = []
            offset = 0
            while offset is not None:
                page = request(grant, "search", {"offset": offset})
                self.assertEqual(page["total"], len(expected))
                seen.extend(op["name"] for op in page["operations"])
                offset = page["next_offset"]
                if offset is not None:
                    self.assertEqual(offset, len(seen))
                    self.assertLess(offset, len(expected))
            self.assertEqual(seen, sorted(expected))
            for name, op in OPERATIONS.items():
                with self.subTest(operation=name, sharing=sharing):
                    if name in expected:
                        spec = request(grant, "describe", {"operation": name})
                        self.assertEqual(spec["inputSchema"], op.schema)
                        self.assertEqual(spec["effect"], op.effect)
                    else:
                        with self.assertRaisesRegex(ToolError, "unavailable"):
                            request(grant, "describe", {"operation": name})

    def test_change_of_learning_owner_retires_grant_and_blocks_replay(self):
        first = self.pair()
        selection = self.data / "assistant" / "selection.json"
        original = selection.read_bytes()
        self.app.dispatch("intelligence.configure", {"config": {"behavior_enabled": False}})
        self.assertTrue(request(first, "info", {})["full_control"])
        self.app.dispatch("intelligence.configure", {"config": {"user_id": "other"}})
        self.assertFalse(selection.exists())
        self.assertIsNone(self.app.control_pipe.current)
        selection.write_bytes(original)
        self.assertFalse(self.app.dispatch("assistant.status", {})["connected"])
        with self.assertRaisesRegex(ValueError, "current user"):
            self.app.control_pipe.refresh()
        second = self.pair()
        self.assertNotEqual(first["owner"], second["owner"])
        self.assertTrue(request(second, "info", {})["full_control"])
