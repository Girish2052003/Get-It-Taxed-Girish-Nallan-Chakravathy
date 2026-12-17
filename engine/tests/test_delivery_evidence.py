"""Checked financial outputs stay distinct from empty selections and review lists."""
import hashlib
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from lxml import etree as ET
from openpyxl import Workbook, load_workbook

from getittaxed.config import atomic_json
from getittaxed.contracts import PlanError
from getittaxed.guided_results import deliver, delivery_rows, _sheet
from getittaxed.workbooks import digest_file, tag, write_report, xml


class DeliveryEvidence(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.details = self.root / "Details"
        self.details.mkdir()
        self.template = self.root / "template.xlsx"
        book = Workbook()
        self.sheet = "A's figures"
        book.active.title = self.sheet
        book.active.sheet_view.tabSelected = True
        book.active["A1"] = "Source amount"
        book.active["A2"] = 542
        book.active["B2"] = "=1-1"
        book.create_sheet("Hidden").sheet_state = "hidden"
        book.save(self.template)
        self.manifest = {"execution_mode": "deterministic", "status": "partial", "run_id": "test",
                         "branches": [], "issues": [], "summary": {"source_files": 2},
                         "branch_issue_start": 0, "finished_at": "2026-01-02T13:00:00+00:00"}
        self.projections = {}

    def add_branch(self, cells, writes, status="partial"):
        index = len(self.manifest["branches"])
        report = self.details / f"report-{index}.xlsx"
        typed = [{"sheet": self.sheet, "kind": "value", **write} for write in writes]
        proof = write_report(self.template, report, typed)
        entries = [{"sheet": self.sheet, **cell} for cell in cells]
        issues = [e for e in entries if e.get("category")]
        summary = {k: sum(e["status"] == outcome for e in entries) for k, outcome in
                   (("verified_cells", "verified"), ("unresolved_cells", "unresolved"), ("no_matching_cells", "no_matching_records"))}
        summary["required_cells"] = len(entries)
        branch = {"index": index, "scope": {"company": "Example", "branch": f"Unit {index}"},
                  "status": status, "issues": issues, "summary": summary, "report": str(report), "structure": proof,
                  "accountability": {"name": f"{index}-accountability.json"}}
        self.manifest["branches"].append(branch)
        self.manifest["issues"].extend(issues)
        self.projections[index] = delivery_rows(entries, typed)
        return report

    def publish(self):
        result = deliver(self.details, self.manifest, self.projections, lambda: None)
        files = list(Path(result["result_dir"]).iterdir())
        self.assertEqual({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}, result["result_sha256"])
        self.assertEqual({result["result_workbook"], *result["filled_templates"]}, set(map(str, files)))
        book = load_workbook(result["result_workbook"])
        self.addCleanup(book.close)
        return result, book

    def test_unreadable_source_is_not_reported_as_missing_or_a_filled_template(self):
        self.manifest["issues"].append({"category": "source_processing", "reason": "=A1+1"})
        self.manifest["branch_issue_start"] = 1
        report = self.add_branch([{"cell": "A2", "status": "unresolved", "category": "missing", "reason": "No matching field"}],
                                 [{"cell": "A2", "value": None}])
        before = digest_file(report)
        result, book = self.publish()
        self.assertEqual("review", result["result_kind"])
        self.assertEqual([], result["filled_templates"])
        self.assertNotIn(self.sheet, book.sheetnames)
        self.assertEqual(before, digest_file(report))
        self.assertEqual("Source check failed", book.active["B7"].value)
        self.assertEqual("=A1+1", book.active["C7"].value)
        self.assertEqual("s", book.active["C7"].data_type)
        row = book["Results 1"][2]
        self.assertEqual("Source check incomplete", row[4].value)
        self.assertIsNone(row[5].value)
        self.assertIn("Fix the source errors", row[7].value)

    def test_cleared_prior_outputs_and_verified_no_matches_are_valid_but_not_filled(self):
        self.manifest["status"] = "verified"
        self.add_branch([{"cell": "A2", "status": "verified"}, {"cell": "A3", "status": "verified"}],
                        [{"cell": "A2", "value": None}, {"cell": "A3", "value": "  "}], "verified")
        self.add_branch([{"cell": "A2", "status": "no_matching_records"}],
                        [{"cell": "A2", "value": None}], "verified")
        result, book = self.publish()
        self.assertEqual(("review", 0, []), (result["result_kind"], result["filled_cells"], result["filled_templates"]))
        self.assertEqual("Verified", book.active["B1"].value)
        self.assertIsNone(book.active["G5"].hyperlink)
        self.assertIn("No matching records", book.active["G6"].value)
        self.assertEqual(["Checked blank", "Checked blank", "No matching records"],
                         [r[4] for r in list(book["Results 1"].values)[1:]])

    def test_only_real_output_branches_get_links_and_they_keep_false_and_zero(self):
        self.add_branch([{"cell": "A2", "status": "unresolved", "category": "missing", "reason": "No matching field"}],
                        [{"cell": "A2", "value": None}])
        self.add_branch([{"cell": "A2", "status": "verified"}, {"cell": "B2", "status": "verified"},
                         {"cell": "C2", "status": "verified"}, {"cell": "D2", "status": "unresolved",
                         "category": "dependency_blocked", "reason": "Another calculation is incomplete."}],
                        [{"cell": "A2", "value": None},
                         {"cell": "B2", "kind": "formula", "value": "=1-1", "cached_value": 0, "value_type": "number"},
                         {"cell": "C2", "value": False}, {"cell": "D2", "value": None}])
        result, book = self.publish()
        self.assertEqual("summary", result["result_kind"])
        self.assertEqual(2, result["filled_cells"])
        self.assertEqual(1, len(result["filled_templates"]))
        self.assertIsNone(book.active["G5"].hyperlink)
        self.assertEqual(Path(result["filled_templates"][0]).name, book.active["G6"].hyperlink.target)
        self.assertEqual("Missing evidence", book["Results 1"]["E2"].value)
        self.assertEqual("A1:H6", book["Results 1"].auto_filter.ref)
        self.assertIs(False, book["Results 1"]["F5"].value)
        filled = load_workbook(result["filled_templates"][0])
        self.addCleanup(filled.close)
        self.assertEqual("=1-1", filled[self.sheet]["B2"].value)
        self.assertEqual("hidden", filled["Hidden"].sheet_state)
        self.assertEqual("Audit status", filled.active.title)
        self.assertFalse(filled[self.sheet].sheet_view.tabSelected)
        hit = next(r for r in filled.active if r[0].value == self.sheet)
        self.assertEqual("'A''s figures'!B2", hit[1].hyperlink.location)
        self.assertEqual("0", hit[4].value)
        self.assertIn("checked blank", hit[3].value)
        self.assertTrue(any(r[2] == "Waiting on another cell" for r in filled.active.values))

    def test_workbook_without_an_original_view_opens_on_the_status_page(self):
        report = self.add_branch([{"cell": "A2", "status": "verified"}], [{"cell": "A2", "value": 82}])
        original = report.read_bytes()
        with ZipFile(BytesIO(original)) as src, ZipFile(report, "w") as out:
            for name in src.namelist():
                if name == "xl/workbook.xml":
                    workbook = xml(src, name)
                    workbook.remove(workbook.find(tag("bookViews")))
                    out.writestr(name, ET.tostring(workbook))
                else:
                    out.writestr(name, src.read(name))
        self.manifest["branches"][0]["structure"]["sha256"] = digest_file(report)
        result, book = self.publish()
        self.assertEqual("template", result["result_kind"])
        self.assertEqual("Audit status", book.active.title)
        self.assertEqual(82, book[self.sheet]["A2"].value)

    def test_changed_checked_report_keeps_results_directory_unpublished(self):
        report = self.add_branch([{"cell": "A2", "status": "verified"}], [{"cell": "A2", "value": 82}])
        report.write_bytes(report.read_bytes() + b"changed")
        with self.assertRaisesRegex(PlanError, "changed"):
            deliver(self.details, self.manifest, self.projections, lambda: None)
        self.assertFalse((self.root / "Results").exists())

    def test_delivery_readback_detects_a_changed_cell_even_when_zip_crc_is_valid(self):
        self.add_branch([{"cell": "A2", "status": "verified"}], [{"cell": "A2", "value": 82}])
        original = ZipFile.writestr

        def altered(archive, name, data, *args, **kwargs):
            if name == "xl/worksheets/sheet1.xml":
                data = data.replace(b">82<", b">83<")
            return original(archive, name, data, *args, **kwargs)

        with patch.object(ZipFile, "writestr", altered), self.assertRaisesRegex(PlanError, "differs"):
            deliver(self.details, self.manifest, self.projections, lambda: None)
        self.assertFalse((self.root / "Results").exists())

    def test_failed_branches_can_replace_a_review_list_when_rechecked(self):
        from getittaxed.service import Application

        issue = {"category": "branch_processing_failure", "reason": "The original report could not be saved."}
        self.manifest["issues"].append(issue)
        self.manifest["branches"].append({"scope": {}, "summary": {}, "status": "failed", "index": 0,
                                          "report": None, "issues": [issue]})
        previous, book = self.publish()
        self.assertEqual("review", previous["result_kind"])
        self.assertEqual("Check failed", book.active["B7"].value)
        book.close()
        app = Application(self.root / "private")
        self.addCleanup(app.shutdown)
        run = "a" * 32
        folder = app._run_path(run)
        folder.mkdir(parents=True)
        source = self.root / "source"
        source.mkdir()
        atomic_json(folder / "run.json", {**previous, "run_id": run, "status": "partial", "reports": [],
                    "output_dir": str(self.details), "template_path": str(self.template), "source_path": str(source),
                    "snapshot_path": str(folder / "template.xlsx"), "issues": [issue]})
        with patch.object(app, "_launch") as launch:
            app.resume(run)
            launch.assert_called_once_with(run)
        record = app.record(run)
        self.assertIsNone(record["result_workbook"])
        self.assertIsNone(record["result_dir"])
        self.assertFalse(record["retire_results"])
        self.assertEqual([], record["historical_reports"])
        self.assertEqual({}, record["result_sha256"])
        self.assertFalse(Path(previous["result_dir"]).exists(), record["issues"])
        self.assertEqual(1, len(list(self.root.glob("Previous results *"))))
        self.manifest["issues"].clear()
        self.manifest["branches"].clear()
        self.add_branch([{"cell": "A2", "status": "verified"}], [{"cell": "A2", "value": 93}])
        current, fresh = self.publish()
        self.assertEqual("template", current["result_kind"])
        self.assertEqual(93, fresh[self.sheet]["A2"].value)
        app._refresh_withheld_report_notice(run)
        self.assertTrue(Path(current["result_workbook"]).is_file())

    def test_large_status_tab_streams_complete_rows_and_internal_links(self):
        total = 10000
        rows = [(self.sheet, "B2", "verified", "9", "")]
        rows.extend((self.sheet, f"A{n}", "unresolved", None, "Needs a column") for n in range(1, total + 1))
        branch = {"scope": {}, "summary": {"required_cells": total + 1, "verified_cells": 1,
                  "unresolved_cells": total, "no_matching_cells": 0}, "status": "partial", "issues": []}
        data = BytesIO()
        _sheet(data, self.manifest, branch, rows, {self.sheet: "visible"}, ())
        root = ET.fromstring(data.getvalue())
        links = root.find(tag("hyperlinks"))
        self.assertEqual(total + 1, len(links))
        self.assertEqual("'A''s figures'!A10000", links[-1].get("location"))
        last = root.find(tag("sheetData"))[-1]
        self.assertEqual("B" + last.get("r"), links[-1].get("ref"))
        self.assertEqual("A10000", last[1][0][0].text)
