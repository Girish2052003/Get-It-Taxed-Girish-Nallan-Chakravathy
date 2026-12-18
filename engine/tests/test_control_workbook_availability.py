"""Desktop workbook availability must follow the current publication, even on resume."""
import base64
import hashlib
from itertools import product
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed.control_service import Control, ToolError
from getittaxed.diagnostics import _STATUSES
from getittaxed.service import Application


class PublicationAdmission(unittest.TestCase):
    def test_only_stopped_completed_runs_with_both_locations_can_be_listed(self):
        # Enumerate the metadata gate only. Folder, identity and digest checks
        # still apply separately before a workbook can be transferred.
        statuses = sorted(_STATUSES | {"reporting", "unknown", "malformed"})
        admitted = []
        for status, active, root, workbook in product(
                statuses, (True, False, None), ("root", "", None), ("book.xlsx", "", None)):
            record = dict(status=status, invocation_active=active, guided_root=root, result_workbook=workbook)
            if Control._publication(record) is not None:
                admitted.append((status, active, root, workbook))
        self.assertEqual(admitted, [("partial", False, "root", "book.xlsx"),
                                    ("verified", False, "root", "book.xlsx")])


class WorkbookAvailability(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = Application(self.root / "private")
        self.addCleanup(self.app.shutdown)
        self.grant = dict(confirmed=True, full_control=True, share_results=True, autonomous=True)
        self.control = Control(self.app, self.grant, lambda: True, lambda *_: False)

    def query(self, operation, run, **params):
        return self.control.call("query", dict(operation=operation, parameters=dict(run_id=run, **params)))

    def checkpoint(self):
        source = self.root / "source"
        source.mkdir()
        with patch.object(self.app, "_launch"):
            return self.app.dispatch("audit.start", dict(execution_mode="deterministic", guided_output=True,
                template_path=str(self.root / "master.xlsx"), source_path=str(source),
                output_dir=str(self.root / "output")))["run_id"]

    def publish(self, run, amount):
        folder = self.root / "output" / "audit" / "Results"
        folder.mkdir(parents=True, exist_ok=True)
        book = Workbook()
        book.active["B1"] = amount
        result = folder / "result.xlsx"
        book.save(result)
        book.close()
        self.app._update(run, status="verified", guided_root=str(folder.parent), result_dir=str(folder),
                         result_workbook=str(result), filled_templates=[str(result)], result_kind="template",
                         result_sha256={result.name: hashlib.sha256(result.read_bytes()).hexdigest()})
        return result

    def unavailable(self, run, reason, action):
        result = self.query("audit.workbooks", run)
        self.assertEqual((result["kind"], result["reason"], result["next_operation"]),
                         ("unavailable", reason, action))
        self.assertEqual((result["total_artifacts"], result["artifacts"]), (0, []))
        self.assertNotIn(str(self.root), str(result))
        self.assertNotIn("private message", str(result))
        with self.assertRaises(ToolError):
            self.query("audit.read", run, artifact_id=0)

    def test_completed_demo_has_plan_review_and_no_transferable_files(self):
        run = self.control.call("execute", dict(operation="demo.start"))["run_id"]
        deadline = time.monotonic() + 120
        while run in self.app.active:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.05)
        record = self.app.record(run)
        self.assertEqual(record["status"], "verified")
        self.assertEqual(len(record["reports"]), 2)
        self.unavailable(run, "not_guided", "audit.review")
        self.assertEqual(self.query("audit.review", run)["scope_count"], 2)
        with self.assertRaises(ToolError):
            self.query("audit.review", run, report_path=record["reports"][0])
        self.grant["share_results"] = False
        with self.assertRaises(ToolError):
            self.query("audit.workbooks", run)

    def test_failed_before_output_selection_has_no_folder_or_private_error(self):
        run = self.checkpoint()
        self.app._update(run, status="failed", issues=[{"category": "timeout", "reason": "private message"}])
        self.unavailable(run, "no_publication", "control.explain")
        diagnostic = self.query("control.explain", run)
        self.assertEqual(diagnostic["issues"][0]["category"], "timeout")
        self.assertNotIn("private message", str(diagnostic))
        self.app._update(run, status="partial")
        self.unavailable(run, "no_publication", "control.explain")

    def test_active_audit_withholds_previous_results_and_requires_new_listing(self):
        run = self.checkpoint()
        self.publish(run, 10)
        self.query("audit.workbooks", run)
        with patch.dict(self.app.active, {run: object()}):
            self.unavailable(run, "in_progress", "audit.status")
            self.assertTrue(self.query("audit.status", run)["invocation_active"])
        with self.assertRaises(ToolError):
            self.query("audit.read", run, artifact_id=0)
        self.assertEqual(self.query("audit.workbooks", run)["total_artifacts"], 1)

    def test_resume_withdraws_previously_admitted_results_even_when_file_still_exists(self):
        run = self.checkpoint()
        first = self.publish(run, 10)
        self.query("audit.workbooks", run)
        prior = self.query("audit.read", run, artifact_id=0)
        self.assertEqual(base64.b64decode(prior["base64"]), first.read_bytes())
        self.app._hold_previous_reports(run, refresh=False)
        self.app._update(run, status="waiting")
        self.assertTrue(first.exists())
        with self.assertRaises(ToolError):
            self.query("audit.read", run, artifact_id=0)
        self.unavailable(run, "no_publication", "control.explain")
        second = self.publish(run, 20)
        self.query("audit.workbooks", run)
        current = self.query("audit.read", run, artifact_id=0)
        self.assertNotEqual(prior["sha256"], current["sha256"])
        self.assertEqual(base64.b64decode(current["base64"]), second.read_bytes())

    def test_changed_receipt_invalidates_cached_digest_and_a_read_in_progress(self):
        run = self.checkpoint()
        result = self.publish(run, 10)
        self.query("audit.workbooks", run)
        self.query("audit.read", run, artifact_id=0)
        read = self.control.artifacts._read_artifact

        def withdraw(*args):
            payload = read(*args)
            self.app._update(run, result_sha256={result.name: "0" * 64})
            return payload

        with patch.object(self.control.artifacts, "_read_artifact", side_effect=withdraw):
            with self.assertRaises(ToolError):
                self.query("audit.read", run, artifact_id=0)
        with self.assertRaises(ToolError):
            self.query("audit.read", run, artifact_id=0)
        self.query("audit.workbooks", run)
        with self.assertRaises(ToolError):
            self.query("audit.read", run, artifact_id=0)
