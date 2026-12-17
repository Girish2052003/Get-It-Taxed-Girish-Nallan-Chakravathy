"""One local audit selection reused by later MCP requests in the same desktop."""
import tempfile
from pathlib import Path
import unittest

from openpyxl import Workbook

from getittaxed.control_service import Control
from getittaxed.mcp_workspace import ToolError
from getittaxed.service import Application
from scripts.measure_control_coverage import verified


class SessionFiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        source = home / "input"
        source.mkdir()
        (source / "records.csv").write_text("item,quantity\nA,2\n")
        template = home / "template.xlsx"
        book = Workbook()
        book.save(template)
        book.close()
        self.inputs = dict(template_path=str(template), source_path=str(source), output_dir=str(home / "Reports"))
        self.app = Application(home / "state")
        self.addCleanup(self.app.shutdown)
        self.grant = dict(confirmed=True, full_control=True, share_results=True, autonomous=True)
        self.requests = []
        self.control = Control(self.app, self.grant, lambda: True,
                               lambda op, p: self.requests.append(op.name) or True)

    def select(self, **params):
        return self.control.call("execute", dict(operation="files.select", parameters=params))

    def test_select_once_and_clear_without_repairing(self):
        self.assertTrue(self.select(**self.inputs)["session_selection"])
        self.assertEqual(self.control.call("info", {})["selection"]["source_path"], self.inputs["source_path"])
        self.select(**self.inputs)
        items = self.control.call("query", dict(operation="files.list", parameters={"root": "source"}))
        self.assertEqual(items["items"][0]["name"], "records.csv")
        verified("files.list")
        verified("files.select")
        self.control.call("query", dict(operation="workspace.discover", parameters={"directory": self.inputs["source_path"]}))
        self.assertEqual(self.requests, ["files.select"])
        fresh = Control(self.app, self.grant, lambda: True)
        self.assertFalse(fresh.call("info", {})["session_selection"])
        self.assertFalse(self.select()["session_selection"])
        self.assertFalse(self.control.call("info", {})["selection"]["template_path"])
        with self.assertRaises(ToolError):
            self.control.call("query", dict(operation="files.list", parameters={"root": "source"}))
        self.assertEqual(self.requests, ["files.select"])

    def test_deny_incomplete_overlapping_private_revoked_and_legacy_requests(self):
        for inputs in [dict(first_row_headings=True), dict(self.inputs, output_dir=str(self.app.data_dir)),
                       dict(self.inputs, output_dir=self.inputs["source_path"]),
                       dict(self.inputs, output_dir=str(Path(self.inputs["template_path"]).parent))]:
            with self.subTest(inputs=inputs), self.assertRaises(ToolError):
                self.select(**inputs)
        self.assertFalse(self.requests)
        self.control.confirm = lambda op, params: False
        with self.assertRaisesRegex(ToolError, "confirmation"):
            self.select(**self.inputs)
        self.grant["autonomous"] = False
        with self.assertRaisesRegex(ToolError, "unavailable"):
            self.select(**self.inputs)
        self.grant["autonomous"] = True

        def revoke(op, params):
            self.control.approved = lambda: False
            return True

        self.control.confirm = revoke
        with self.assertRaisesRegex(ToolError, "withdrew"):
            self.select(**self.inputs)
        self.assertIsNone(self.control.session_files)
