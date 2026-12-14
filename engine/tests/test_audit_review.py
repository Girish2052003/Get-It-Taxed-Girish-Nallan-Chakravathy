"""Private audit scope review reads only the selected run and report commitments."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from getittaxed.service import Application


class AuditReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.app = Application(Path(temp.name))
        cls.addClassCleanup(cls.app.shutdown)
        cls.identity = cls.app.dispatch("demo.start", {})["run_id"]
        until = time.monotonic() + 120
        while cls.identity in cls.app.active and time.monotonic() < until:
            time.sleep(.05)
        cls.record = cls.app.record(cls.identity)
        if cls.record["status"] != "verified":
            raise AssertionError(cls.record["issues"])

    def read(self, **params):
        return self.app.dispatch("audit.review", {"run_id": self.identity, **params})

    def test_scope_and_assumptions_before_and_after_completion(self):
        def check(value):
            scopes = [line["scope"] for line in value["items"] if "scope" in line]
            self.assertEqual({s["branch"] for s in scopes}, {"East", "West"})
            self.assertTrue(all((s["company"], s["period_start"], s["period_end"]) ==
                                ("Example Trading", "2026-04-01", "2026-06-30") for s in scopes))
            self.assertIn("Quantity > 25", json.dumps(value))
            self.assertTrue(any(line.get("rules", {}).get("deduplicate") is False for line in value["items"]))
            self.assertNotIn(self.record["source_path"], json.dumps(value))
        check(self.read())
        # Reuse the real scheduler publication before branch summaries are available.
        active = {**self.record, "status": "running", "completed_branches": [], "reports": []}
        with patch.object(self.app, "record", return_value=active), patch.dict(self.app.active, {self.identity: True}):
            value = self.read()
            self.assertEqual(value["basis"], "running")
            check(value)
        with patch("getittaxed.audit_review.PAGE", 1):
            self.assertNotEqual(self.read()["items"], self.read(page=1)["items"])
            with self.assertRaises(ValueError):
                self.read(page=9999)

    def test_published_workbook_scope_and_cell_evidence_are_isolated(self):
        for entry in self.record["completed_branches"]:
            result = self.read(report_path=entry["report"])
            self.assertEqual(result["scope"]["branch"], entry["scope"]["branch"])
            self.assertTrue(any(item["sources"] for item in result["items"]))
            self.assertTrue(any(item["status"] == "verified" for item in result["items"]))
            self.assertNotIn("output_dir", json.dumps(result))
        for bad in ({"report_path": self.record["template_path"]}, {"page": True}, {"branch": "East"}):
            with self.assertRaises(ValueError):
                self.read(**bad)
        with patch.object(self.app.memory, "_namespace_for_run", return_value="other"):
            with self.assertRaises(ValueError):
                self.read()

    def test_changed_plan_ledger_or_workbook_is_rejected(self):
        entry = self.record["completed_branches"][0]
        report = {"report_path": entry["report"]}
        work = [(self.app._run_path(self.identity) / "plan.json", {}),
                (Path(entry["report"]), report),
                (Path(self.record["output_dir"]) / entry["accountability"]["name"], report)]
        for path, args in work:
            original = path.read_bytes()
            try:
                path.write_bytes(original + b" ")
                with self.assertRaises(ValueError):
                    self.read(**args)
            finally:
                path.write_bytes(original)
