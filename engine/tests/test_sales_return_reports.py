"""Reordered, renamed temporary sales schedules with independent rational oracles."""
import copy
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill

from getittaxed import execution, service, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner


class SalesReturnReports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "source"
        self.src.mkdir()
        self.template = self.root / "plan.xlsx"
        self.counter = 0

    @staticmethod
    def save(path, rows):
        wb = Workbook()
        wb.active.title = "Variable"
        for row in rows:
            wb.active.append(row)
        wb.save(path)
        wb.close()

    def master(self, instructions, columns):
        self.save(self.template, [["Company: Wave"], ["Period: Q1 2126"], ["Repeated source rows", "Remove exact repeats"],
                                  [], *[[s] for s in instructions], [None, None, *columns]])

    def export(self, title, labels, rows, key="a", office="Jetty", period="From: 01-Jan-26 To: 31-Mar-26"):
        self.save(self.src / (key + ".xlsx"), [["Wave"], ["Branch: " + office], [title], [period], [], labels, *rows])
        path = self.src / (key + ".xlsx")
        wb = load_workbook(path)
        for row in range(1, 5):
            wb.active.merge_cells(start_row=row, start_column=1, end_row=row, end_column=len(labels))
        wb.save(path)
        wb.close()

    def plan(self):
        snapshot = workbooks.inspect_template(self.template)
        inventory = sources.index_sources(self.src, self.root / "cache")
        self.counter += 1
        self.planned = DeterministicPlanner(self.root / f"run{self.counter}").build(snapshot, inventory)
        self.context = {"template_path": str(self.template), "inventory": inventory, "upstream": {},
                        "cell_input_policy": execution.build_cell_input_policy(self.planned, snapshot)}
        (task,) = self.planned["tasks"]
        if task["kind"] == "table":
            self.scopes = service.discover_scopes(self.planned, inventory, context=self.context)
            self.context["scope"] = self.scopes[0]
        return task

    def execute(self, task, expected="computed"):
        self.assertEqual("table", task["kind"], task["operation"].get("reason"))
        result = execution.execute_task(task, self.context)
        self.assertEqual(expected, result["status"], result.get("reason"))
        if expected != "unresolved":
            receipt = execution.verify_task(task, result, self.context)
            self.assertTrue(receipt["passed"], receipt.get("reason"))
        return result

    def customer(self, threshold="above 12.5%", rows=None):
        self.master([f"Show clients whose sales returns are {threshold} of sales during the period"],
                    ["Customer", "Code", "Sales", "S.Return", "%", None, "BRK.EXP.", "%", "Due amount"])
        if rows is None:
            rows = [
                ["001", "A", 80, 10, 12.5, 0, 0, 12],
                ["01", "B", 80, 11, 13.75, "-", "-", 0],
                ["007", "C", 85, "-", "-", "-", "-", "-"],
                ["9", "D", 0, 90, "-", "-", "-", 100],
                ["3", "E", 13, 0, 0, "-", "-", 0],
                ["4", "F", 150, 25, 16.67, 3, 2, "-"],
            ]
        self.export("Customer performance report",
                    ["Code", "Party Name", "Sales", "S.Return", "%", "BRK.EXP.", "%", "Due amt."], rows)
        return self.plan()

    def test_customer_zero_dash_and_threshold_reconciled(self):
        task = self.customer()
        result = self.execute(task, "partial")
        writes = {w["cell"]: w["value"] for w in result["writes"]}
        self.assertEqual({"C7": "B", "D7": "01", "E7": "80", "F7": "11", "G7": "13.75", "K7": "0",
                          "C8": "F", "D8": "4", "E8": "150", "F8": "25", "G8": "16.67", "I8": "3", "J8": "2"},
                         writes)
        self.assertEqual(["I7", "J7", "K8"], [c["cell"] for c in result["unresolved_cells"]])
        evidence = result["evidence"]["return_comparison"]
        self.assertEqual({"threshold": 2, "returns_unreported": 1, "nonpositive_sales": 1},
                         {k: len(v) for k, v in evidence["excluded"].items()})
        self.assertTrue(any("Coverage" in issue["reason"] for issue in self.planned["issues"]))
        result["writes"][0]["value"] = "D"
        self.assertFalse(execution.verify_task(task, result, self.context)["passed"])
        self.assertEqual(3, self.execute(self.customer("at least 12.5%"), "partial")["evidence"]["selected_count"])

    def test_duplicate_customer_changed_percentage_and_missing_denominator_fail_closed(self):
        valid = ["01", "B", 80, 11, 13.75, 0, 0, 0]
        for rows in ([valid, ["01", "B", 80, 15, 18.75, 0, 0, 0]],
                     [["01", "B", 80, 11, 13.77, 0, 0, 0]],
                     [["01", "B", None, 11, 13.75, 0, 0, 0]]):
            with self.subTest(rows=rows):
                result = self.execute(self.customer(rows=rows), "unresolved")
                self.assertFalse(result.get("writes"))

    def item(self, basis="amount", stock="sales export date", title=None, returns=None, sales=None,
             labels=None, day="2126-04-04"):
        instructions = [title or "List of products where absolute sales returns more than 25% of sales"]
        if basis is not None:
            instructions.append(f"Compare by {basis}. Use stock from the {stock}. "
                                "Round percentage points half up to 2 decimal places.")
        self.master(instructions, labels or ["Item name", "Code", "Sales", "S.Return", "%", "Closing stock"])
        fields = ["Barcode", "Amount", "Product name", "Qty.", "Closing Stock as of " + day]
        self.export("All item sales", fields, sales or [
            ["01", 100, "One", 20, 7], ["01", 50, "One", 4, 7],
            ["001", 50, "Another", 10, 0], ["2", 0, "Other", 0, 1], ["3", 7, "Extra", 1, 0]])
        self.export("All item sales returns", fields, returns or [
            ["01", -23, "One", -3, 7], ["01", -27, "One", -3, 7],
            ["001", -12.5, "Another", -4, 0], ["2", -20, "Other", -1, 1], ["4", -18, "More", -1, 0]],
            key="b")
        return self.plan()

    def test_new_copy_choices_retain_heading_positions_and_explicit_scope(self):
        from getittaxed.workspace_clarify import choices
        self.assertEqual("unresolved", self.item(basis=None)["kind"])
        choices_found = choices(workbooks.inspect_template(self.template))["choices"]
        self.assertEqual(len(choices_found), 4)
        selected = next(i for i in choices_found if i["label"] == "Quantity with stock at sales export date")
        task = self.item(basis=None, title=selected["instruction"])
        self.assertEqual("C7", task["target"])
        result = self.execute(task)
        self.assertEqual([["Another", "001", "10", "4", "40", "0"]], result["value"])
        self.assertFalse(choices(workbooks.inspect_template(self.template))["choices"])

    def test_signed_returns_need_a_reviewed_choice_and_style_is_only_a_suggestion(self):
        from getittaxed.workspace_clarify import choices

        title = "Show items whose sales returns are above 23% of sales"
        self.assertEqual(self.item(basis=None, title=title)["kind"], "unresolved")
        # The output starts in C7, with the percentage in G7.
        self.assertEqual(self.format_ratio({"G7": "0.000%"})["kind"], "unresolved")
        original = self.template.read_bytes()
        options = choices(workbooks.inspect_template(self.template))["choices"]
        self.assertEqual(self.template.read_bytes(), original)
        captions = [item["instruction"] for item in options
                    if "Compare by amount. Use stock from the sales export date." in item["instruction"]]
        self.assertEqual(len(captions), 2)
        plain, absolute = captions
        self.assertIn("Round percentage points half up to 3 decimal places.", absolute)
        self.assertIn("absolute return", self.execute(self.item(basis=None, title=plain), "unresolved")["reason"])
        self.item(basis=None, title=absolute)
        result = self.execute(self.format_ratio({"G7": "0.000%"}))
        self.assertEqual(result["value"][0][4], "0.33333")
        self.assertEqual(result["evidence"]["return_comparison"]["selected_count"], 2)
        self.assertFalse(choices(workbooks.inspect_template(self.template))["choices"])
        mixed = self.item(basis=None, title=absolute, returns=[
            ["01", -30, "One", -3, 7], ["01", 20, "One", 2, 7]])
        self.assertIn("Mixed signs", self.execute(mixed, "unresolved")["reason"])

    def test_literal_percent_and_general_never_suggest_a_precision(self):
        from getittaxed.workspace_clarify import choices
        self.item(basis=None, title="Show items where sales return above 20%")
        for pattern in ("General", '0.00"%"', '0.00%;0.0%', '0.0%%'):
            self.format_ratio({"G7": pattern})
            options = choices(workbooks.inspect_template(self.template))["choices"]
            self.assertTrue(options)
            self.assertFalse(any("Round percentage" in item["instruction"] for item in options))

    def test_exact_amount_presentation_preserves_aggregate_and_checks_authority(self):
        long_amount = "100.000000000000019"
        sales = [["01", long_amount, "One", 5, 0]]
        returns = [["01", -30, "One", -3, 0]]
        ordinary = self.item(sales=sales, returns=returns)
        self.assertEqual(["E8"], [c["cell"] for c in self.execute(ordinary, "partial")["unresolved_cells"]])
        caption = ("Show items where sales return above 25% of sales Compare by amount. "
                   "Use stock from the sales export date. Use absolute returns. "
                   "Preserve long amounts as text. Round percentage points half up to 2 decimal places.")
        task = self.item(basis=None, title=caption, sales=sales, returns=returns)
        result = self.execute(task)
        amount, = [w for w in result["writes"] if w["cell"] == "E7"]
        self.assertEqual((amount["value_type"], amount["value"]), ("text", long_amount))
        self.assertEqual(result["value"][0][4], "30.00")
        self.assertEqual(result["evidence"]["exact_decimal_text"]["cells"][0]["cell"], "E7")
        amount["value"] = "100.00"
        self.assertFalse(execution.verify_task(task, result, self.context)["passed"])
        self.execute(self.format_ratio({"E7": "0.00"}), "partial")
        self.execute(self.format_ratio({"E7": "General"}, dependent=True), "partial")
        invalid = self.item(basis=None, title=caption.replace("by amount", "by quantity"))
        self.assertIn("requires an amount", invalid["operation"]["reason"])

    def test_explicit_basis_changes_membership_and_single_stock_is_never_summed(self):
        for basis, expected in (("amount", ["One", "01", "150", "50", "33.33", "7"]),
                                ("quantity", ["Another", "001", "10", "4", "40.00", "0"])):
            with self.subTest(basis=basis):
                task = self.item(basis)
                result = self.execute(task)
                ratio = Fraction(50, 150) if basis == "amount" else Fraction(4, 10)
                self.assertGreater(ratio, Fraction(1, 4))
                self.assertEqual([expected], result["value"])
                receipt = result["evidence"]["return_comparison"]
                self.assertEqual(2, len(receipt["excluded"]["unmatched_code"]))
                self.assertEqual(1, len(receipt["excluded"]["nonpositive_sales"]))
                self.assertEqual(1, len(receipt["excluded"]["threshold"]))
                self.assertEqual({"returns": "2126-04-04", "sales": "2126-04-04"}, receipt["stock_dates"])

    def test_stock_period_and_caption_are_bound(self):
        self.assertIn("printed closing stock date", self.execute(self.item(stock="period end"), "unresolved")["reason"])
        self.execute(self.item(stock="2126-04-04"))
        task = self.item(basis=None)
        self.assertEqual("unresolved", task["kind"])
        self.assertIn("amount or quantity", task["operation"]["reason"])
        self.assertIn("stock date", task["operation"]["reason"])
        task = self.item()
        for change in ("operator", "basis", "stock", "remove"):
            mutation = copy.deepcopy(task)
            op = mutation["operation"]
            if change == "operator":
                op["sales_return_report"]["operator"] = "ge"
            elif change == "basis":
                op["relation"]["left"]["input"]["fields"]["sales"] = "Qty."
            elif change == "stock":
                op["relation"]["left"]["measures"][2]["aggregate"] = "sum"
            else:
                del op["sales_return_report"]
            self.assertEqual("ungrounded_requirement", self.execute(mutation, "unresolved")["category"])

    def test_one_citation_scan_per_grounding_without_stale_reuse(self):
        task = self.item()
        result = self.execute(task)
        with patch.object(execution, "inspect_template", wraps=execution.inspect_template) as inspect:
            execution.validate_task_grounding(task, self.context)
            self.assertEqual(inspect.call_count, 1)
            wb = load_workbook(self.template)
            wb.active["A5"] = wb.active["A5"].value.replace("25%", "35%")
            wb.save(self.template)
            wb.close()
            check = execution.verify_task(task, result, self.context)
            self.assertFalse(check["passed"])
            self.assertIn("Changed sales return instruction or heading", check["reason"])
            self.assertGreater(inspect.call_count, 1)

    def test_conflicting_stock_names_and_unknown_return_sign(self):
        mismatch = self.item(returns=[["01", -93, "One", -3, 6]])
        result = self.execute(mismatch, "partial")
        self.assertEqual(1, len(result["evidence"]["return_comparison"]["stock_exceptions"]))
        self.assertEqual(["H8"], [c["cell"] for c in result["unresolved_cells"]])
        for task in (
            lambda: self.item(returns=[["01", -93, "Two", -3, 6]]),
            lambda: self.item(sales=[["01", 100, "One", 20, 7], ["01", 50, "One", 4, 8]]),
            lambda: self.item(title="List items with sales returns above 25% of sales"),
        ):
            self.assertFalse(self.execute(task(), "unresolved").get("writes"))

    def test_published_partial_keeps_instruction_spacer_and_literal_zero(self):
        self.customer()
        wb = load_workbook(self.template)
        caption = wb.active["A5"].value
        for row in (7, 8):
            for col in range(3, 12):
                wb.active.cell(row, col).number_format = "General"
                wb.active.cell(row, col).fill = PatternFill(patternType="solid")
        wb.active["H7"] = "Protected note"
        wb.save(self.template)
        wb.close()
        subprocess.run([sys.executable, "-B", "-m", "getittaxed", "run", "--mode", "deterministic",
                        "--data-dir", str(self.root / "state"), "--source", str(self.src),
                        "--template", str(self.template), "--output", str(self.root / "out")],
                       capture_output=True, timeout=60)
        run = json.loads(next((self.root / "state").glob("runs/*/run.json")).read_text())
        self.assertEqual("partial", run["status"], run.get("issues", [])[:2])
        self.assertEqual(13, run["summary"]["verified_cells"], run["issues"][:4])
        saved = load_workbook(run["reports"][0], data_only=True)
        self.assertEqual(caption, saved.active["A5"].value)
        self.assertEqual("Protected note", saved.active["H7"].value)
        self.assertEqual("01", saved.active["D7"].value)
        self.assertEqual(0, saved.active["K7"].value)
        self.assertEqual(16.67, saved.active["G8"].value)
        self.assertIsNone(saved.active["I7"].value)
        self.assertIn("UNRESOLVED", saved.active["I7"].comment.text)
        saved.close()

    def test_bad_layout_does_not_consume_original_text(self):
        self.customer()
        wb = load_workbook(self.template)
        wb.active["I7"] = "Never replace"
        wb.save(self.template)
        wb.close()
        subprocess.run([sys.executable, "-B", "-m", "getittaxed", "run", "--mode", "deterministic",
                        "--data-dir", str(self.root / "state"), "--source", str(self.src),
                        "--template", str(self.template), "--output", str(self.root / "out")],
                       capture_output=True, timeout=60)
        run = json.loads(next((self.root / "state").glob("runs/*/run.json")).read_text())
        self.assertEqual("partial", run["status"], run.get("issues", [])[:2])
        self.assertEqual(0, run["summary"]["verified_cells"])
        saved = load_workbook(run["reports"][0], data_only=True)
        self.assertEqual("Never replace", saved.active["I7"].value)
        saved.close()

    def test_partial_retry_retains_machine_verified_reason_and_exact_text(self):
        from getittaxed import workers

        task = self.customer(rows=[["01", "B", 80, 11, "13.750000000000001", "-", "-", "0"]])
        ctx = {**self.context, "attempt_number": 2}
        result = workers.execute_task(task, ctx)
        self.assertEqual("partial", result["status"])
        self.assertEqual("2 requested table cells remain explicitly unresolved.", result["reason"])
        self.assertEqual({"cell": "G7", "observed_decimal": "13.750000000000001", "published_type": "text",
                          "observed_unit": "percent_points"}, result["evidence"]["exact_decimal_text"]["cells"][0])
        self.assertTrue(workers.verify_task(task, result, ctx)["passed"])
        result["reason"] = "Pretend this is a complete listing."
        self.assertFalse(workers.verify_task(task, result, ctx)["passed"])

    def test_rounded_output_does_not_change_membership_or_relabel_mixed_bases(self):
        task = self.item(sales=[["01", 100000, "One", 5, 0]],
                         returns=[["01", -25001, "One", -3, 0]])
        result = self.execute(task)
        self.assertEqual([["One", "01", "100000", "25001", "25.00", "0"]], result["value"])
        conflict = self.item(labels=["Item name", "Code", "Sales quantity", "Return amount", "%", "Closing stock"])
        self.assertEqual("unresolved", conflict["kind"])
        self.assertIn("one measure", conflict["operation"]["reason"])

    def test_incomplete_or_conflicting_current_evidence_never_assumes_the_prior_snapshot(self):
        for day in ("31-Mar-25", "2126-02-29", "04/05/26"):
            with self.subTest(day=day):
                task = self.item(day=day)
                self.assertEqual("unresolved", task["kind"])
        mixed = self.item(returns=[["01", -30, "One", -3, 7], ["01", 20, "One", 2, 7]])
        self.assertIn("Mixed signs", self.execute(mixed, "unresolved")["reason"])
        self.item()
        other = self.src / "b.xlsx"
        wb = load_workbook(other)
        wb.active["A4"] = "From: 01-Jan-26 To: 28-Feb-26"
        wb.save(other)
        wb.close()
        task = self.plan()
        self.assertEqual("unresolved", task["kind"])
        self.assertIn("interval", task["operation"]["reason"])

    def test_other_offices_cannot_supply_a_missing_sales_denominator(self):
        self.item()
        self.export("All item sales returns", ["Barcode", "Amount", "Product name", "Qty.", "Closing Stock as of 2126-04-04"],
                    [["01", -50, "One", -2, 7]], key="c", office="Delta")
        task = self.plan()
        self.assertEqual(2, len(self.scopes))
        for scope in self.scopes:
            self.context["scope"] = scope
            if scope["branch"] == "Delta":
                self.assertFalse(self.execute(task, "unresolved").get("writes"))
            else:
                self.assertEqual("50", self.execute(task)["value"][0][3])

    def format_ratio(self, styles, dependent=False):
        wb = load_workbook(self.template)
        for loc, code in styles.items():
            wb.active[loc].number_format = code
        wb.save(self.template)
        wb.close()
        task = self.plan()
        if dependent:
            other = {"id": "downstream", "sheet": task["sheet"], "target": "Z151",
                     "depends_on": [task["id"]], "operation": {"type": "formula"}}
            plan = {**self.planned, "tasks": [task, other]}
            self.context["cell_input_policy"] = execution.build_cell_input_policy(
                plan, workbooks.inspect_template(self.template))
        return task

    def test_fraction_written_only_for_scaling_formats_and_rechecked(self):
        self.item()
        task = self.format_ratio({"G8": "0.00%"})
        result = self.execute(task)
        ratio, = (w for w in result["writes"] if w["cell"] == "G8")
        self.assertEqual((ratio["value"], ratio["unit"]), ("0.3333", "fraction"))
        self.assertEqual(result["value"][0][4], ratio["value"])
        self.assertEqual(result["evidence"]["return_percentage_storage"][0]["percentage_points"], "33.33")
        for field, altered in (("unit", "percent_points"), ("value", "33.33")):
            fake = copy.deepcopy(result)
            next(w for w in fake["writes"] if w["cell"] == "G8")[field] = altered
            self.assertFalse(execution.verify_task(task, fake, self.context)["passed"])
        del result["evidence"]["return_percentage_storage"]
        self.assertFalse(execution.verify_task(task, result, self.context)["passed"])

    def test_return_percent_never_inferred_from_literal_conditional_or_consumed_cells(self):
        self.item()
        for code, downstream in (('0.00"%"', False), ('0.00\\%', False), ('0.00%%', False),
                                 ('[>1]0.00%;0.00', False), ('0.00%', True)):
            with self.subTest(code=code, downstream=downstream):
                task = self.format_ratio({"G8": code}, downstream)
                result = self.execute(task)
                ratio, = (w for w in result["writes"] if w["cell"] == "G8")
                self.assertEqual((ratio["value"], ratio["unit"]), ("33.33", "percent_points"))
                self.assertNotIn("return_percentage_storage", result["evidence"])

    def test_multiple_percentage_cells_use_their_own_current_styles(self):
        self.customer()
        task = self.format_ratio({"G7": "0.0%", "G8": "General", "J8": "0%"})
        result = self.execute(task, "partial")
        writes = {w["cell"]: (w["value"],w.get("unit")) for w in result["writes"]}
        self.assertEqual(writes["G7"], ("0.1375", "fraction"))
        self.assertEqual(writes["G8"], ("16.67", "percent_points"))
        self.assertEqual(writes["J8"], ("0.02", "fraction"))
        self.assertEqual(len(result["evidence"]["return_percentage_storage"]), 2)

    def test_saved_return_ratio_matches_rounded_points_and_keeps_membership(self):
        self.item(sales=[["01", 100000, "One", 5, 0]], returns=[["01", -25001, "One", -3, 0]])
        self.format_ratio({"G8": "0.00%"})
        subprocess.run([sys.executable, "-B", "-m", "getittaxed", "run", "--mode", "deterministic",
                        "--data-dir", str(self.root / "state"), "--source", str(self.src),
                        "--template", str(self.template), "--output", str(self.root / "out")],
                       capture_output=True, timeout=85)
        run = json.loads(next((self.root / "state").glob("runs/*/run.json")).read_text())
        self.assertEqual(6, run["summary"]["verified_cells"], run.get("issues", [])[:2])
        saved = load_workbook(run["reports"][0], data_only=True)
        self.assertEqual("01", saved.active["D8"].value)
        self.assertEqual(0.25, saved.active["G8"].value)
        self.assertEqual("0.00%", saved.active["G8"].number_format)
        self.assertEqual(25001, saved.active["F8"].value)
        saved.close()
