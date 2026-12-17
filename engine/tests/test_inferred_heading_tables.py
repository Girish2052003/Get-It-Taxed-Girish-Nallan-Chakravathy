"""Empty report grids require corroboration from the current source catalog."""
from pathlib import Path
import tempfile
import time
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill

from getittaxed import execution, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.requirements import make_manifest
from getittaxed.service import Application, final_accountability


class HeadingTables(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "sources"
        folder = self.source / "Nested"
        folder.mkdir(parents=True)
        self.path = self.root / "output-layout.xlsx"
        data = Workbook()
        data.active.title = "Logs"
        data.active.append(["Operator", "Ticket_ID", "Dept", "Fee"])
        data.active.append(["Wave", "007", "Dock", 3])
        data.active.append(["Wave", "007", "Dock", 3])
        data.active.append(["Hill", "X-9", "North", 8])
        other = data.create_sheet("Other")
        other.append(["Station", "Distance"])
        other.append(["A1", 42])
        self.source_book = folder / "unnamed.xlsx"
        data.save(self.source_book)
        data.close()
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.book.active.title = "Report"
        self.fill = PatternFill("solid", fgColor="FFF0EA")

    def build(self, *, confirm=True):
        self.book.save(self.path)
        self.template = workbooks.inspect_template(self.path)
        self.inventory = sources.index_sources(self.source, self.root / "catalog")
        self.planner = DeterministicPlanner(self.root / "plan")
        self.planner.first_row_headings = confirm
        return self.planner.build(self.template, self.inventory)

    def test_application_fills_distinct_tabs_and_repeated_slots_without_a_caption(self):
        report = self.book.active
        report.append(["Ticket ID", None, "Fee", "Dept"])
        for row in range(2, 8):
            for col in range(1, 5):
                report.cell(row, col).fill = self.fill
        other = self.book.create_sheet("Moved")
        other.merge_cells("G8:J8")
        other["G8"] = "Audit Report"
        other["G12"], other["J12"] = "Distance", "Station"
        self.book.create_sheet("Totals").append(["Dept", "Sum of Fee"])
        self.book.save(self.path)
        before = self.path.read_bytes()
        app = Application(self.root / "state")
        self.addCleanup(app.shutdown)
        for mode in ("deterministic", "hybrid"):
            with self.subTest(mode=mode):
                run = app.start(dict(template_path=str(self.path), source_path=str(self.source),
                                     output_dir=str(self.root / "output"), first_row_headings=True,
                                     guided_output=True, execution_mode=mode))["run_id"]
                stop = time.monotonic() + 90
                while run in app.active and time.monotonic() < stop:
                    time.sleep(.05)
                self.assertNotIn(run, app.active)
                record = app.record(run)
                self.assertEqual(record["status"], "verified", [(i.get("task_id"), i.get("reason")) for i in record["issues"]][:10])
                self.assertEqual(record["summary"]["verified_cells"], 15)
                self.assertEqual(record["summary"]["required_cells"], 15)
                result = load_workbook(record["result_workbook"], data_only=True)
                self.addCleanup(result.close)
                grid = result["Report"]
                self.assertEqual([grid[f"A{row}"].value for row in (2, 3, 4)], ["007", "007", "X-9"])
                self.assertEqual([str(grid[f"C{row}"].value) for row in (2, 3, 4)], ["3", "3", "8"])
                self.assertIsNone(grid["B3"].value)
                self.assertIsNone(grid["D7"].value)
                self.assertEqual(grid["D7"].fill.fgColor.rgb[-6:], "FFF0EA")
                self.assertEqual(result["Moved"]["G8"].value, "Audit Report")
                self.assertEqual(result["Moved"]["J13"].value, "A1")
                self.assertEqual(str(result["Moved"]["G13"].value), "42")
                self.assertEqual(dict(list(result["Totals"].values)[1:]), {"Dock": 6, "North": 8})
                self.assertEqual(self.path.read_bytes(), before)

    def test_actual_scope_filters_rows_and_has_priority_over_layout(self):
        data = load_workbook(self.source_book)
        data.active["A1"] = "Company"
        data.save(self.source_book)
        data.close()
        self.book.active.append(["Company", "Wave"])
        self.book.active.append(["Company", "Ticket ID", "Dept", "Fee"])
        plan = self.build()
        self.assertEqual(plan["scope"]["company"], "Wave")
        task, = plan["tasks"]
        context = dict(inventory=self.inventory, scope=plan["scope"], template_path=str(self.path))
        result = execution.execute_task(task, context)
        self.assertTrue(execution.verify_task(task, result, context)["passed"])
        self.assertEqual([w["value"] for w in result["writes"] if w["cell"].startswith("A")], ["Wave", "Wave"])

    def test_missing_field_does_not_discard_verified_columns(self):
        self.book.active.append(["Dept", "Unknown reference", "Fee"])
        plan = self.build()
        task, = plan["tasks"]
        context = dict(inventory=self.inventory, scope=plan["scope"], template_path=str(self.path))
        result = execution.execute_task(task, context)
        self.assertEqual(result["status"], "partial")
        self.assertTrue(execution.verify_task(task, result, context)["passed"])
        _, writes, _, summary = final_accountability(
            plan, self.template, {"results": {}, "partial_results": {task["id"]: result}, "issues": []})
        self.assertEqual(summary["verified_cells"], 6)
        self.assertEqual(summary["unresolved_cells"], 3)
        self.assertFalse(any(w["cell"].startswith("B") and w["value"] is not None for w in writes))

    def test_header_authorization_is_required_even_when_heading_names_match(self):
        self.book.active.append(["Dept", "Fee"])
        task, = self.build(confirm=False)["tasks"]
        self.assertEqual(task["kind"], "unresolved")
        self.assertIn("row 1", task["operation"]["reason"])

    def test_matching_tabs_in_one_file_do_not_invent_a_union(self):
        data = load_workbook(self.source_book)
        data.copy_worksheet(data.active).title = "Separate"
        data.save(self.source_book)
        data.close()
        self.book.active.append(["Ticket ID", "Fee"])
        task, = self.build()["tasks"]
        self.assertEqual(task["kind"], "unresolved")
        self.assertEqual(task["operation"]["category"], "ambiguous")
        self.assertIn("Several sheets", task["operation"]["reason"])

    def test_explicit_list_with_a_field_named_like_a_directive(self):
        data = load_workbook(self.source_book)
        data.active["C1"] = "Record ID"
        data.save(self.source_book)
        data.close()
        self.book.active.append(["List Record ID, Fee"])
        self.book.active.append(["Record ID", "Fee"])
        plan = self.build()
        task, = plan["tasks"]
        self.assertEqual(task["kind"], "table")
        self.assertFalse(plan["issues"])

    def test_inference_preserved_after_other_inventory_review(self):
        self.book.active.append(["Dept", "Fee"])
        plan = self.build()
        issues = [{"sheet": "Report", "category": "ambiguous", "reason": "Additional review pending."}]
        reviewed = make_manifest(self.template, plan["requirement_manifest"]["requirements"], issues=issues)
        rebuilt = self.planner.build_from_inventory(self.template, self.inventory, reviewed, plan["scope"], issues)
        self.assertEqual(plan["tasks"], rebuilt["tasks"])

    def test_no_guessing_from_mixed_schemas_examples_or_reserved_slots(self):
        self.book.active.append(["Dept", "Fee", "Station"])
        self.book.create_sheet("Duplicate").append(["Dept", "Fee", "FEE"])
        self.book.create_sheet("Example").append(["Dept", "Fee"])
        self.book["Example"].append(["Dock", 42])
        self.book.create_sheet("Reserved").append(["Dept", "Fee", "Reserved"])
        note = self.book.create_sheet("Note")
        note.append(["Dept", "Fee"])
        note["B2"].comment = Comment("Leave blank", "Author")
        self.book.create_sheet("Hidden").append(["Dept", "Fee"])
        self.book["Hidden"].sheet_state = "hidden"
        self.assertFalse(any(t["kind"] == "table" for t in self.build()["tasks"]))

    def test_directed_caption_takes_priority_over_inference(self):
        self.book.active.append(["Dept", "Fee"])
        self.book.create_sheet("Rules")["A1"] = "List Dept, Fee where Fee > 5 at Report!A2"
        plan = self.build()
        task, = plan["tasks"]
        context = dict(inventory=self.inventory, scope=plan["scope"], template_path=str(self.path))
        result = execution.execute_task(task, context)
        self.assertEqual([w["value"] for w in result["writes"]], ["North", "8"])

    def test_instruction_on_a_separate_tab_binds_one_matching_grid(self):
        self.book.active.append(["Fee", "Dept"])
        self.book.create_sheet("Rules")["A1"] = "List Dept, Fee where Fee > 5"
        plan = self.build()
        self.assertFalse(plan["issues"])
        task, = plan["tasks"]
        context = dict(inventory=self.inventory, scope=plan["scope"], template_path=str(self.path))
        result = execution.execute_task(task, context)
        self.assertTrue(execution.verify_task(task, result, context)["passed"])
        self.assertEqual([w["value"] for w in result["writes"]], ["8", "North"])

    def test_undirected_caption_with_two_matching_grids_cannot_be_ignored(self):
        self.book.active.append(["Fee", "Dept"])
        self.book.create_sheet("Other").append(["Dept", "Fee"])
        self.book.create_sheet("Rules")["A1"] = "List Dept, Fee where Fee > 5"
        plan = self.build()
        self.assertTrue(plan["issues"])
        self.assertEqual([t["kind"] for t in plan["tasks"]], ["unresolved", "unresolved"])

    def test_unparsed_selection_cannot_turn_into_all_rows(self):
        self.book.active.append(["Fee", "Dept"])
        self.book.create_sheet("Rules")["A1"] = "Only include Dept and Fee where appropriate"
        plan = self.build()
        self.assertTrue(plan["issues"])
        self.assertEqual([t["kind"] for t in plan["tasks"]], ["unresolved"])

    def cover(self, caption="Audit Report"):
        page = self.book.active
        page.merge_cells("C2:F2")
        page["C2"] = caption
        page["C4"] = "Annexure - B"
        page["C6"], page["F6"] = "Dept", "Fee"
        return page

    def test_merged_title_and_section_identifiers_are_preserved(self):
        self.cover("Section 2.1 — Detail Report")
        plan = self.build()
        self.assertFalse(plan["issues"])
        task, = plan["tasks"]
        self.assertEqual(task["target"], "C7")
        self.assertEqual([x["role"] for x in plan["scope"]["metadata"]["report_context"]],
                         ["report_title", "section_label"])
        context = dict(inventory=self.inventory, scope=plan["scope"], template_path=str(self.path))
        result = execution.execute_task(task, context)
        self.assertTrue(execution.verify_task(task, result, context)["passed"])
        self.assertEqual([w["cell"] for w in result["writes"]], ["C7", "F7", "C8", "F8", "C9", "F9"])

    def test_dated_report_title_uses_current_period_and_scope_proof(self):
        data = load_workbook(self.source_book)
        for n, value in enumerate(["Date", "2029-01-02", "2029-01-31", "2029-02-01"], 1):
            data.active.cell(n, 5, value)
        data.save(self.source_book)
        data.close()
        self.cover("Audit report for 2029-01-01 to 2029-01-31")
        plan = self.build()
        self.assertFalse(plan["issues"])
        self.assertEqual(plan["scope"]["period_start"], "2029-01-01")
        self.assertEqual(plan["scope"]["period_end"], "2029-01-31")
        self.assertEqual(plan["scope"]["metadata"]["period_refs"][0]["cell"], "C2")
        task, = plan["tasks"]
        context = dict(inventory=self.inventory, scope=plan["scope"], template_path=str(self.path))
        result = execution.execute_task(task, context)
        self.assertTrue(execution.verify_task(task, result, context)["passed"])
        self.assertEqual([w["value"] for w in result["writes"]], ["Dock", "3", "Dock", "3"])

    def test_cover_period_cannot_override_conflicting_scope(self):
        self.cover("Report for 2029-01-01 to 2029-01-31")
        self.book.create_sheet("Scope").append(["Period", "2029-02-01 to 2029-02-28"])
        plan = self.build()
        self.assertIn("scope_ambiguous", {issue["category"] for issue in plan["issues"]})
        self.assertEqual([task["kind"] for task in plan["tasks"]], ["unresolved"])

    def test_ambiguous_dates_on_merged_cover_stay_unresolved(self):
        self.cover("Report — 01/02/2029 to 03/04/2029")
        plan = self.build()
        self.assertIn("scope_ambiguous", {issue["category"] for issue in plan["issues"]})
        self.assertEqual([task["kind"] for task in plan["tasks"]], ["unresolved"])

    def test_spanning_band_alone_never_dismisses_unknown_or_qualified_captions(self):
        for i, caption in enumerate(("Tickets with outstanding fees", "Audit Report where Fee is positive",
                                     "Report for 2029-01-01 to 2029-01-31 only above 10",
                                     "Section 5 — Overdue only", "Special terms apply", "Do not fill")):
            page = self.book.active if i == 0 else self.book.create_sheet("Page " + str(i))
            page.merge_cells("A1:C1")
            page["A1"] = caption
            page.append(["Dept", "Fee", "Ticket ID"])
        plan = self.build()
        self.assertNotIn("report_context", plan["scope"]["metadata"])
        self.assertFalse(any(task["kind"] == "table" for task in plan["tasks"]))


if __name__ == "__main__":
    unittest.main()
