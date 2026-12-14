"""Re-plan and reopen synthetic reports after changing the current workbook."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from getittaxed import execution, publication, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner


class ScopeRevisionEvidence(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        sources_dir = self.root / "tables"
        sources_dir.mkdir()
        (sources_dir / "current.json").write_text(json.dumps([
            {"Company":"North", "Date":"2024-01-02", "Debit":70},
            {"Company":"North", "Date":"2024-02-29", "Debit":45},
            {"Company":"North", "Date":"2024-03-01", "Debit":30},
            {"Company":"Other", "Date":"2024-02-29", "Debit":1000}]))
        self.inv = sources.index_sources(sources_dir, self.root / "cache")
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.summary = self.book.active
        self.summary.title = "Summary"
        self.summary["A4"] = "Sum Debit in E12"
        self.owner = self.book.create_sheet("Who")
        self.owner.sheet_state = "hidden"
        self.owner["D15"] = "Company"
        self.owner["E15"] = "North"
        self.dates = self.book.create_sheet("When")
        self.dates.sheet_state = "veryHidden"
        self.dates["H8"] = "Period"
        self.dates["I8"] = "2024-01-01 to 2024-02-29"

    def compile(self, label):
        template = self.root / (label + ".xlsx")
        self.book.save(template)
        manifest = workbooks.inspect_template(template)
        planner = DeterministicPlanner(self.root / label)
        plan = planner.build(manifest, self.inv)
        return template, manifest, plan

    def reopen(self, label, expected):
        path, manifest, plan = self.compile(label)
        self.assertEqual([], plan["issues"])
        self.assertEqual({ws.title:ws.sheet_state for ws in self.book},
                         {s["name"]:s["state"] for s in manifest["sheets"]})
        self.assertEqual(set(expected), {(t["sheet"],t["target"]) for t in plan["tasks"]})
        context = {"inventory":self.inv, "scope":plan["scope"], "template_path":str(path),
                   "upstream":{}, "cell_input_policy":execution.build_cell_input_policy(plan,manifest)}
        writes = []
        for task in plan["tasks"]:
            result = execution.execute_task(task, context)
            self.assertEqual("computed", result["status"], result)
            self.assertTrue(execution.verify_task(task, result, context)["passed"])
            writes.extend(result["writes"])
        out = self.root / (label + "-result.xlsx")
        workbooks.write_report(path, out, writes)
        publication.verify_saved_report(path, out, writes, [])
        book = load_workbook(out, data_only=True)
        try:
            self.assertEqual(self.book.sheetnames, book.sheetnames)
            self.assertEqual(expected, {(s,c):book[s][c].value for s,c in expected})
        finally:
            book.close()
        return out

    def test_insert_reorder_rename_and_remove_obligations_including_hidden_sheets(self):
        fixed = {("Summary","E12"):115}
        first = self.reopen("original", fixed)
        new = self.book.create_sheet("Unfamiliar")
        new.sheet_state = "hidden"
        new["C27"] = "Count of rows in F43"
        extended = self.reopen("addition", {**fixed, ("Unfamiliar","F43"):2})
        digest = hashlib.sha256(extended.read_bytes()).digest()
        self.book.move_sheet(new, offset=-3)
        new.title = "Schedule 105.7"
        self.summary.title = "Revised"
        self.owner.title = "Identity controls"
        self.dates.title = "Period controls"
        self.dates["I8"] = "2024-02-29 to 2024-03-01"
        self.reopen("move", {("Revised","E12"):75, ("Schedule 105.7","F43"):2})
        self.book.remove(new)
        self.reopen("removal", {("Revised","E12"):75})
        self.assertEqual(digest, hashlib.sha256(extended.read_bytes()).digest())
        self.assertTrue(first.exists())

    def test_conflict_explains_inclusive_window_difference_and_stops_calculation(self):
        self.summary["B10"] = "Period: 2024-02-29 to 2024-03-01"
        _, _, plan = self.compile("overlap")
        self.assertEqual(["unresolved"], [t["kind"] for t in plan["tasks"]])
        message = next(i["reason"] for i in plan["issues"] if i["category"] == "scope_ambiguous")
        for token in ("2024-01-01", "2024-02-28", "2024-02-29", "2024-03-01", "only", "inclusive"):
            self.assertIn(token, message)
        self.assertNotIn("North", message)

    def test_equivalent_periods_agree_and_invalid_declarations_are_never_inferred(self):
        self.summary["B10"] = "Period: Jan 2024 to Feb 2024"
        self.reopen("equivalent", {("Summary","E12"):115})
        self.summary["B10"] = "Period: unreviewed-guess"
        _, _, plan = self.compile("unknown")
        self.assertEqual(["unresolved"], [t["kind"] for t in plan["tasks"]])
        self.assertNotIn("unreviewed-guess", " ".join(i["reason"] for i in plan["issues"]))

    def test_disjoint_nested_and_multiple_ranges_remain_blocked(self):
        for label, periods, spans in [
            ("disjoint", ["2024-06-01 to 2024-06-30"],
             ["2024-06-01 to 2024-06-30 fall only within B",
              "2024-01-01 to 2024-02-29 fall only within A"]),
            ("nested", ["2024-01-15 to 2024-01-31"],
             ["2024-01-01 to 2024-01-14 and 2024-02-01 to 2024-02-29 fall only within A"]),
            ("many", ["Q2 2024", "Q3 2024", "Q4 2024"], ["4 different ranges"]),
        ]:
            for n, value in enumerate(periods):
                self.summary.cell(17+n, 6, "Period: " + value)
            _, _, plan = self.compile(label)
            self.assertEqual(["unresolved"], [t["kind"] for t in plan["tasks"]])
            message = next(i["reason"] for i in plan["issues"] if i["category"] == "scope_ambiguous")
            for part in spans:
                self.assertIn(part, message)
