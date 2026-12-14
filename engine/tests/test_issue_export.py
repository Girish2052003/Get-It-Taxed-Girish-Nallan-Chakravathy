"""Issue exports must preserve branch ownership even for identical findings."""
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from getittaxed.service import Application
from getittaxed.source_artifacts import _metadata


class IssueExport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name)
        self.issue = {"category": "missing", "sheet": "Details", "cell": "D4",
                      "task_id": "same", "reason": "Missing quantity"}
        self.branches = [
            {"scope": {"company": company, "branch": branch}, "index": index,
             "report": report, "issues": [dict(self.issue)]}
            for index, (company, branch, report) in enumerate((
                ("Blue", "Dock", "C:\\working\\001-Blue-Dock-PARTIAL.xlsx"),
                ("Green", "Dock", "/working/002-Green-Dock-PARTIAL.xlsx"),
                ("Green", None, "/working/003-Green-All-PARTIAL.xlsx"),
                ("Green", "Field", None)))]
        self.manifest = {"run_id": "test", "status": "partial", "demonstration": False, "summary": {},
                         "reports": [b["report"] for b in self.branches if b["report"]],
                         "branches": self.branches, "branch_issue_start": 1,
                         "issues": [dict(self.issue) for _ in range(6)]}
        self.csv = self.output / "Unresolved issues.csv"

    def render(self):
        Application._write_summary(None, self.output, self.manifest)
        with self.csv.open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def classify(self, manifest):
        sha = hashlib.sha256(self.csv.read_bytes()).hexdigest()
        return _metadata(self.csv.name, self.csv, sha, manifest, {})

    def test_duplicates_missing_label_and_no_workbook_preserve_association(self):
        rows = self.render()
        self.assertEqual(len(rows), 6)
        self.assertEqual(list(rows[0])[:5], list(self.issue))
        self.assertEqual([(r["scope"], r["company"], r["branch"], r["report_number"], r["report_file"])
                          for r in rows], [
            ("run", "", "", "", ""),
            ("branch", "Blue", "Dock", "1", "001-Blue-Dock-PARTIAL.xlsx"),
            ("branch", "Green", "Dock", "2", "002-Green-Dock-PARTIAL.xlsx"),
            ("branch", "Green", "", "3", "003-Green-All-PARTIAL.xlsx"),
            ("branch", "Green", "Field", "4", ""),
            ("run", "", "", "", "")])
        self.assertEqual(self.classify(self.manifest), "issue_list")
        self.csv.write_bytes(self.csv.read_bytes().replace(b"Dock", b"Changed"))
        self.assertIsNone(self.classify(self.manifest))

    def test_unsafe_labels_are_plain_text_and_raw_evidence_is_unchanged(self):
        self.branches[0]["scope"].update(company=" \t=1+1", branch="@Dock<script>")
        self.manifest["issues"][0].update(sheet=" +1", task_id="-2", reason="\n=3+3")
        before = json.dumps(self.manifest)
        rows = self.render()
        self.assertEqual(json.dumps(self.manifest), before)
        self.assertEqual([rows[0][field] for field in ("sheet", "task_id", "reason")],
                         ["' +1", "'-2", "'\n=3+3"])
        self.assertEqual(rows[1]["company"], "' \t=1+1")
        self.assertEqual(rows[1]["branch"], "'@Dock<script>")
        page = (self.output / "Audit Summary.html").read_text(encoding="utf-8")
        self.assertIn("@Dock&lt;script&gt;", page)
        self.assertNotIn("<script>", page)
        self.assertEqual(self.classify(self.manifest), "issue_list")

    def test_legacy_csv_still_recognized_only_for_matching_legacy_manifest(self):
        self.csv.write_text("category,sheet,cell,task_id,reason\r\nmissing,Details,D4,same,'=1\r\n",
                            encoding="utf-8-sig", newline="")
        legacy = {"issues": [{**self.issue, "reason": "=1"}]}
        self.assertEqual(self.classify(legacy), "issue_list")
        self.assertIsNone(self.classify(dict(legacy, branch_issue_start=0, branches=[])))

    def test_invalid_claims_to_ownership_never_exclude_unrelated_input(self):
        self.render()
        self.branches[0]["issues"][0]["cell"] = "D5"
        self.assertIsNone(self.classify(self.manifest))
        self.manifest["branch_issue_start"] = "invalid"
        self.assertIsNone(self.classify(self.manifest))
