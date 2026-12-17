"""Public channel behavior against a real application with isolated synthetic inputs."""
import base64
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed.control_service import Control, ToolError
from getittaxed.service import Application
from getittaxed.updates import require_supported_host, UpdateError


class SharedControl(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        self.events = []
        self.app = Application(self.root / "state", self.events.append)
        self.addCleanup(self.app.shutdown)
        self.grant = {"confirmed": True, "full_control": True, "share_results": True,
                      "template_path":str(self.root / "Master.xlsx"), "source_path":str(self.source),
                      "output_dir": str(self.root / "out"), "first_row_headings": False}
        self.allowed = True
        self.prompts = []
        self.control = Control(self.app, self.grant, lambda: self.allowed,
                               lambda op, args: self.prompts.append(op.name) or False)

    def call(self, operation, *, write=False, **params):
        result = self.control.call("execute" if write else "query", {"operation":operation, "parameters":params})
        if "json_text" in result:
            parts = [result["json_text"]]
            while result["next_offset"] is not None:
                result = self.control.call("fragment", {"receipt":result["receipt"],"offset":result["next_offset"]})
                parts.append(result["json_text"])
            return json.loads("".join(parts))
        return result

    def test_shared_appearance_events_persist_and_scope(self):
        self.grant["share_results"] = False
        for theme in ("light", "system", "dark"):
            changes = {"theme":theme, "blur_pct":36, "opacity_pct":85, "font_size":18, "accent":"#15897F"}
            result = self.call("appearance", write=True, values=changes)
            for k,v in changes.items():
                self.assertEqual(result["effective"][k], v)
            self.assertEqual(self.app.dispatch("workspace.settings", {})["effective"]["theme"], theme)
            self.assertEqual(self.events[-1]["event"], "assistant.changed")
        self.app.dispatch("workspace.save", {"scope":"global", "values":{"font_size":21}})
        self.assertEqual(self.call("appearance")["effective"]["font_size"], 21)
        with self.assertRaises(ToolError):
            self.call("appearance", write=True, values={"default_mode":"agentic"})
        self.assertFalse(self.prompts)

    def test_settings_device_navigation_and_scope(self):
        self.app.dispatch("assistant.desktop",{"pages":["Workspace","History"], "current_page":"History"})
        self.assertIn("Workspace",self.call("desktop.status")["pages"])
        self.call("desktop.navigate", write=True, page="Workspace")
        self.assertEqual(self.events[-1]["data"]["page"],"Workspace")
        self.call("desktop.pace",write=True,pace="Slow")
        self.assertEqual(self.events[-1]["data"]["pace"],"Slow")
        with self.assertRaises(ToolError):
            self.call("desktop.navigate", write=True, page="unknown")
        self.call("settings.patch",write=True,changes={"worker_selection":"manual","max_workers":2})
        self.assertEqual(self.app.store.get()["max_workers"],2)
        self.assertTrue(self.call("runtime.recommendations")["recommended_workers"] > 0)
        self.assertEqual(self.call("control.health")["active_audits"],0)
        self.assertIn("agentic",json.dumps(self.call("audit.modes")))

    def test_destructive_approval_is_local_and_rechecked(self):
        with self.assertRaises(ToolError):
            self.call("history.clear", write=True, confirmed=True, run_ids=[])
        self.assertEqual(self.prompts, ["history.clear"])
        def revoke(op, params):
            self.allowed = False
            return True
        self.control.confirm = revoke
        with self.assertRaisesRegex(ToolError, "withdrew"):
            self.call("settings.save", write=True, settings={"max_workers":2})
        with self.assertRaises(ToolError):
            self.control.call("search", {})

    def test_least_authority_and_receipt_redaction(self):
        self.grant["share_results"] = False
        for op in ("history.list", "workspace.settings", "files.list", "audit.start", "workspace.run",
                   "updates.automatic.fetch", "assistant.connect", "credentials.unlock"):
            with self.assertRaises(ToolError):
                self.control.call("describe", {"operation":op})
        for method,params in [("settings.patch", {"changes":{"network_mode":"online"}}),
                              ("appearance", {"values":{"api_key":"do-not-return"}})]:
            with self.assertRaises(ToolError):
                self.call(method, write=True, **params)
        with self.assertRaises(ToolError):
            self.call("settings.patch", changes={"max_workers":9})
        self.call("appearance",write=True,values={"font_family":"Test Person"})
        logged=json.dumps(self.call("control.log"))
        self.assertIn("appearance",logged)
        self.assertNotIn("Test Person",logged)
        self.assertNotIn("do-not-return",logged)
        self.assertNotIn("private-password",json.dumps(self.control._bounded({"payload":{"api_key":"private-password"}})))

    def test_no_modification_of_update_trust_or_stored_profile_destination(self):
        self.control.confirm=lambda op,params: True
        with self.assertRaisesRegex(ToolError,"trust"):
            self.call("settings.save",write=True,settings={"updates":{"manifest_url":"https://example.invalid"}})
        profile = {"id":"p","model":"offline","base_url":"http://127.0.0.1:12345","protocol":"ollama"}
        self.call("settings.save",write=True,settings={"profiles":[profile]})
        with self.assertRaisesRegex(ToolError,"provider ID"):
            self.call("models.test",write=True,profile={**profile, "base_url":"https://example.invalid"})
        with self.assertRaisesRegex(ToolError,"provider ID"):
            self.call("settings.save",write=True,settings={"profiles":[{**profile,"protocol":"json_http"}]})

    def test_path_controls_and_private_input_boundaries(self):
        (self.source / "records.csv").write_text("Units\n1\n")
        self.assertEqual(self.call("files.list",root="source")["items"][0]["name"],"records.csv")
        with self.assertRaises(ToolError):
            self.call("files.list",root="source",relative_path="../state")
        for path in (self.root / "state",self.root / "other",self.root / "a.pem"):
            with self.assertRaises(ToolError):
                self.call("workspace.discover",directory=str(path))
        self.assertEqual(self.prompts, ["workspace.discover"])

    def test_workspace_analytics_forecast_and_learning(self):
        self.grant["autonomous"] = True
        source = self.source / "records.csv"
        source.write_text("Date,Team\n" + "".join(f"2024-04-{day:02d},{team}\n"
                          for day in range(1,31) for team in ("Alpha","Alpha","Beta")))
        args = {"source":str(source),"mode":"deterministic","filters":{"Team":"Alpha"}}
        with patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError):
            result = self.call("workspace.run",write=True,prompt="Count rows by [Team]",**args)
            self.assertEqual(result["analytics"]["total"],"60")
            view = self.events[-1]["data"]["result"]
            self.assertEqual(view["analytics"]["total"], "60")
            self.assertTrue(view["analytics"]["verification"]["passed"])
            self.assertNotIn("history", view)
            self.assertNotIn("evidence", view["analytics"]["rows"][0])
            result = self.call("workspace.run",write=True,prompt="Forecast row count next 7 days",**args)
            self.assertEqual(len(result["forecast"]["predictions"]),7)
            view = self.events[-1]["data"]["result"]
            self.assertEqual(len(view["forecast"]["predictions"]), 7)
            self.assertEqual(view["forecast"]["warnings"], result["forecast"]["warnings"])
        with patch.object(self.app, "dispatch", return_value={"action": "forecast", "forecast": {
                "predictions": [], "warnings": ["example" * 10000]}}):
            self.call("workspace.run", write=True, action="forecast", **args)
            self.assertEqual(self.events[-1]["data"]["result"], {"truncated": True})
        self.assertTrue(self.call("intelligence.validate",config={"auto_learn":False})["valid"])
        self.assertTrue(self.call("intelligence.alia.status"))
        self.assertTrue(self.call("memory.status"))
        self.assertTrue(self.call("intelligence.algorithms"))

    def test_saved_excel_transfer_and_redacted_explanation(self):
        book = Workbook()
        book.active["A1"]="Write sum of Units in B5"
        book.active["A2"]="Write count of rows in B6"
        book.save(self.grant["template_path"])
        book.close()
        (self.source / "events.json").write_text('[{"Units":"1.25"},{"Units":"5.50"}]')
        paths={k:self.grant[k] for k in ("template_path","source_path","output_dir")}
        run = self.call("audit.start",write=True,**paths,execution_mode="deterministic",guided_output=True)["run_id"]
        deadline = time.monotonic()+120
        while self.call("audit.status",run_id=run,compact=True)["invocation_active"]:
            self.assertLess(time.monotonic(),deadline)
            time.sleep(.2)
        self.assertEqual(self.call("control.explain",run_id=run)["status"],"verified")
        self.assertEqual(self.call("audit.workbooks",run_id=run)["total_artifacts"],1)
        payload=bytearray()
        while True:
            result=self.call("audit.read",run_id=run,artifact_id=0,offset=len(payload))
            payload.extend(base64.b64decode(result["base64"], validate=True))
            if result["next_offset"] is None:
                break
        self.assertEqual(hashlib.sha256(payload).hexdigest(),result["sha256"])
        self.assertEqual(self.app.dispatch("history.list",{})["runs"][0]["run_id"],run)

    def test_host_gate(self):
        # Release builds from the first Windows 10 through Windows 11.
        # Edition names never participate in the updater decision.
        for target in ("win-arm64", "win-x64"):
            for build in (10240, 10586, 14393, 15063, 16299, 17134, 17763,
                          18362, 18363, 19041, 19042, 19043, 19044, 19045,
                          22000, 22621, 22631, 26100, 26200):
                with self.subTest(target=target, build=build):
                    require_supported_host(target, build)
            for build in (0, 9600, 10239, None, "22621", float("nan")):
                with self.subTest(target=target, build=build), self.assertRaises(UpdateError):
                    require_supported_host(target, build)
        for target in ("linux-x64", "osx-arm64", "win-x86", "win-unknown"):
            with self.subTest(target=target), self.assertRaises(UpdateError):
                require_supported_host(target, 26100)
