"""Empty grids with explicitly defined arithmetic, without a separate caption."""
import copy
import json
from pathlib import Path
import tempfile
import time
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from openpyxl.worksheet.table import Table

from getittaxed import execution, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.service import Application


class InlineReportGrids(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "source"
        self.folder.mkdir()
        data = Workbook()
        data.active.append(["Gross", "Ref", "Discount"])
        data.active.append([20.25, "007", 3.25])
        data.active.append([10.25, "7", 0])
        data.active.append([20.25, "007", 3.25])
        data.active.add_table(Table(displayName="Raw", ref="A1:C4"))
        data.save(self.folder / "ledger.xlsx")
        data.close()
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.book.active.title = "Settlement"
        self.path = self.root / "template.xlsx"

    def compile(self):
        self.book.save(self.path)
        self.template = workbooks.inspect_template(self.path)
        self.inv = sources.index_sources(self.folder, self.root / "catalog")
        return DeterministicPlanner(self.root / "run").build(self.template, self.inv)

    def test_exact_row_expression_keeps_offsets_duplicates_and_template_style(self):
        page = self.book.active
        page["C7"], page["F7"] = "Ref", "Net = [Gross] - [Discount]"
        page["F8"].number_format = "0.00"
        page["C8"].fill = PatternFill("solid", fgColor="E4EEFF")
        self.book.save(self.path)
        original = self.path.read_bytes()
        app = Application(self.root / "state")
        self.addCleanup(app.shutdown)
        run = app.start(dict(template_path=str(self.path), source_path=str(self.folder),
                             output_dir=str(self.root / "out"), execution_mode="deterministic",
                             guided_output=True))["run_id"]
        stop = time.monotonic() + 90
        while run in app.active and time.monotonic() < stop:
            time.sleep(.05)
        self.assertNotIn(run, app.active)
        record = app.record(run)
        self.assertEqual("verified", record["status"], record["issues"])
        self.assertEqual(6, record["summary"]["verified_cells"])
        result = load_workbook(record["result_workbook"], data_only=True)
        self.addCleanup(result.close)
        tab = result[page.title]
        self.assertEqual("Net = [Gross] - [Discount]", tab["F7"].value)
        self.assertEqual([("007", 17), ("7", 10.25), ("007", 17)],
                         [(tab[f"C{r}"].value, tab[f"F{r}"].value) for r in range(8, 11)])
        self.assertIsNone(tab["D8"].value)
        self.assertEqual("0.00", tab["F8"].number_format)
        self.assertEqual(original, self.path.read_bytes())

    def test_literal_group_heading_and_named_measures(self):
        self.book.active.append(["Ref", "Sales = SUM([Gross])", "Credits := SUM([Discount])"])
        plan = self.compile()
        self.assertFalse(plan["issues"])
        task, = plan["tasks"]
        context = dict(inventory=self.inv, scope=plan["scope"], template_path=str(self.path))
        result = execution.execute_task(task, context)
        self.assertTrue(execution.verify_task(task, result, context)["passed"], result)
        self.assertEqual([["007", "40.5", "6.5"], ["7", "10.25", "0"]], result["value"])

    def test_current_selection_on_separate_sheet_is_never_skipped(self):
        self.book.active.append(["Ref", "Net = [Gross] - [Discount]"])
        self.book.create_sheet("Rules")["A4"] = "List Ref, Net where Discount > 1"
        plan = self.compile()
        self.assertFalse(plan["issues"])
        task, = plan["tasks"]
        context = dict(inventory=self.inv, scope=plan["scope"], template_path=str(self.path))
        result = execution.execute_task(task, context)
        self.assertTrue(execution.verify_task(task, result, context)["passed"], result)
        self.assertEqual([["007", "17"], ["007", "17"]], result["value"])

    def test_qualifier_on_cited_operand_cannot_be_ignored(self):
        self.book.active.append(["Ref", "Net = [Gross] - [Discount]"])
        self.book.create_sheet("Rules")["A4"] = "Only include Gross above 15"
        plan = self.compile()
        self.assertFalse(any(task["kind"] == "table" for task in plan["tasks"]))

    def test_a_setting_outside_the_grid_cannot_silently_expand_the_population(self):
        self.book.active.append(["Ref", "Net = [Gross] - [Discount]"])
        self.book.create_sheet("Totals").append(["Ref", "Gross amount = SUM([Gross])"])
        settings = self.book.create_sheet("Audit Settings")
        settings.append(["Setting", "Value"])
        settings.append(["Currency", "EUR"])
        initial = self.compile()
        self.assertEqual(2, len(initial["tasks"]))
        context = dict(inventory=self.inv, scope=initial["scope"], template_path=str(self.path))
        originals = [(task, execution.execute_task(task, context)) for task in initial["tasks"]]
        for task, result in originals:
            self.assertTrue(execution.verify_task(task, result, context)["passed"], result)
        settings.append(["Ref", "007"])
        self.book.save(self.path)
        for task, result in originals:
            candidate = copy.deepcopy(task)
            candidate.pop("deterministic")
            self.assertFalse(execution.execute_task(candidate, context)["writes"])
            self.assertFalse(execution.verify_task(candidate, result, context)["passed"])
        updated = self.compile()
        self.assertFalse(any(task["kind"] == "table" for task in updated["tasks"]))

    def test_repair_cannot_invert_a_cited_operator_or_replace_a_measure(self):
        self.book.active.append(["Ref", "Net = [Gross] - [Discount]"])
        self.book.create_sheet("Totals").append(["Ref", "Sales = SUM([Gross])"])
        plan = self.compile()
        self.assertEqual(2, len(plan["tasks"]))
        context = dict(inventory=self.inv, scope=plan["scope"], template_path=str(self.path))
        for task in plan["tasks"]:
            good = execution.execute_task(task, context)
            self.assertTrue(execution.verify_task(task, good, context)["passed"], good)
            candidate = copy.deepcopy(task)
            op = candidate["operation"]
            if task["sheet"] == "Totals":
                op["relation"]["measures"][0]["aggregate"] = "max"
            else:
                op["columns"][1]["expression"] = "[Gross] + [Discount]"
            changed = execution.execute_task(candidate, context)
            self.assertEqual("unresolved", changed["status"], changed)
            self.assertFalse(execution.verify_task(candidate, good, context)["passed"])
            candidate.pop("deterministic")
            self.assertEqual("unresolved", execution.execute_task(candidate, context)["status"])
            numeric_id = copy.deepcopy(task)
            numeric_id["operation"]["columns"][0]["value_type"] = "decimal"
            self.assertEqual("unresolved", execution.execute_task(numeric_id, context)["status"])
            spoofed = copy.deepcopy(task)
            source = spoofed["operation"]["relation"]
            source = source.get("input", source)
            source["fields"]["Gross"] = "Discount"
            source["scope_fields"]["branch"] = "Gross"
            with self.assertRaises(execution.EvidenceError):
                execution.validate_task_grounding(spoofed, context)

    def test_repair_cannot_rebind_physical_company_or_pad_the_heading_citations(self):
        (self.folder / "ledger.xlsx").unlink()
        (self.folder / "ledger.json").write_text(json.dumps([
            {"Ref": "007", "Company": "X", "Branch": "A", "Other": "X", "Gross": 10, "Discount": 1},
            {"Ref": "007", "Company": "Y", "Branch": "X", "Other": "X", "Gross": 5, "Discount": 1},
        ]))
        self.book.active.append(["Company: X"])
        self.book.active.append(["Ref", "Net = [Gross] - [Discount]"])
        self.book.create_sheet("Totals").append(["Ref", "Sales = SUM([Gross])"])
        plan = self.compile()
        self.assertEqual(2, len(plan["tasks"]))
        context = dict(inventory=self.inv, scope=plan["scope"], template_path=str(self.path))
        for task in plan["tasks"]:
            good = execution.execute_task(task, context)
            self.assertTrue(execution.verify_task(task, good, context)["passed"], good)
            self.assertEqual([["007", "10" if task["sheet"] == "Totals" else "9"]], good["value"])
            for name in ("scope", "physical", "citation"):
                candidate = copy.deepcopy(task)
                candidate.pop("deterministic")
                op = candidate["operation"]
                node = op["relation"].get("input", op["relation"])
                if name == "scope":
                    node["scope_fields"]["company"] = "Branch"
                elif name == "physical":
                    node["fields"]["Company"] = "Other"
                else:
                    candidate["requirement_refs"].append({"sheet": "Settlement", "cell": "A1", "text": "Company: X"})
                    op["columns"][0]["value_type"] = "decimal"
                self.assertFalse(execution.execute_task(candidate, context)["writes"])
                self.assertFalse(execution.verify_task(candidate, good, context)["passed"])

    def test_no_guessing_for_assignments_collisions_and_unknown_operands(self):
        for i, caption in enumerate(("Net = 9999", "Net = [Missing] - [Discount]",
                                     "Net = [Gross] where Ref > 2", "Gross = [Discount] + 1",
                                     "Ref = [Gross] + [Discount]", "Note = keep blank",
                                     "Net = [Gross] = [Discount]", "Review = [Gross] + 1",
                                     "Net = SUM([Gross]); remove duplicates")):
            sheet = self.book.active if not i else self.book.create_sheet("Layout")
            sheet.append(["Ref", "Discount", caption])
        plan = self.compile()
        self.assertFalse(any(task["kind"] == "table" for task in plan["tasks"]))


if __name__ == "__main__":
    unittest.main()
