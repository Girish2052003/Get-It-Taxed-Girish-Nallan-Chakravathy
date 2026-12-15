"""Current-caption authority and saved values for signed bill differences."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment

from getittaxed import comparison_reports, execution, service, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.deterministic.template_semantics import records


BASE = "Show items per invoice with selling rate below both retail price and purchase rate."
UNIT = " Variation per unit = selling rate minus purchase rate."
TOTAL = " Variation in value = quantity times variation per unit."
OUTPUTS = ["Variation in value", "Product code", "Bill no", "Batch", "Qty", "Customer", "Date",
           "Selling rate", "Retail price", "Purchase rate", "Product", "Pack", None, "Variation per unit"]


class ExplicitPriceVariation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "source"
        self.src.mkdir()
        self.template = self.root / "Tender.xlsx"
        self.source = self.src / "Lines.xlsx"
        self.counter = 0
        wb = Workbook()
        ws = wb.active
        for line in ("Tidal", "Branch: Ridge", "Items sold below retail price", "From: 01-Jan-43 To: 31-Mar-43"):
            ws.append([line])
            ws.merge_cells(start_row=ws.max_row, end_row=ws.max_row, start_column=1, end_column=11)
        ws.append(["Code", "Date", "Party", "Pack", "Item", "Quantity", "Invoice no", "Batch",
                   "Price to retailer", "Purchase price", "Selling rate"])
        for qty, number, retail, purchase, sale in (
            ("2.5", "001", "8.005", "6.735", "6.725"),
            ("0", "002", "5", "9", "2"),
            ("-3", "003", "12", "9.875", "8.75"),
            ("4", "004", "12", "6", "6"),
            ("5", "005", "5", "9", "5"),
        ):
            ws.append(["007", "2143-02-20", "Linden", "Box", "Reed", qty, number, "02", retail, purchase, sale])
        wb.save(self.source)
        wb.close()

    def master(self, caption=BASE + UNIT + TOTAL, labels=OUTPUTS, note=None, other=None):
        wb = Workbook()
        ws = wb.active
        ws.title = "Settlement"
        ws["A1"] = "Company: Tidal"
        ws["B2"] = "Period: Q1 2143"
        ws["A3"], ws["B3"] = "Repeated source rows", "Remove exact repeats"
        ws["B8"] = caption
        for i, label in enumerate(labels, 4):
            ws.cell(9, i, label)
        if note:
            ws["B8"].comment = Comment(note, "Reviewer")
        if other:
            ws["C6"] = other
        ws["P10"] = "spacer"
        wb.save(self.template)
        wb.close()

    def plan(self):
        template = workbooks.inspect_template(self.template)
        inventory = sources.index_sources(self.src, self.root / "index")
        self.counter += 1
        plan = DeterministicPlanner(self.root / f"case{self.counter}").build(template, inventory)
        self.context = {"template_path": str(self.template), "inventory": inventory, "upstream": {},
                        "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        (task,) = plan["tasks"]
        if task["kind"] == "table":
            self.context["scope"], = service.discover_scopes(plan, inventory, context=self.context)
        return plan, task

    def execute(self, expected="computed"):
        plan, task = self.plan()
        self.assertEqual("table", task["kind"], task["operation"])
        result = execution.execute_task(task, self.context)
        self.assertEqual(expected, result["status"], result.get("reason"))
        if expected != "unresolved":
            check = execution.verify_task(task, result, self.context)
            self.assertTrue(check["passed"], check.get("reason"))
        return plan, task, result

    def test_choose_calculation_in_a_new_copy_and_verify_new_values(self):
        self.master(BASE)
        original = self.template.read_bytes()
        app = service.Application(self.root / "settings")
        self.addCleanup(app.shutdown)
        options = app.dispatch("workspace.clarify", {"action": "choices", "template_path": str(self.template)})
        self.assertEqual(4, len(options["choices"]))
        choice = next(x for x in options["choices"] if x["label"] == "Purchase rate minus selling rate")
        self.assertEqual(("Settlement", "B8"), (choice["sheet"], choice["cell"]))
        args = {**choice, "template_path": str(self.template), "expected_template_sha256": options["template_sha256"]}
        with self.assertRaisesRegex(ValueError, "changed"):
            app.dispatch("workspace.clarify", {**args, "expected_template_sha256": "0"*64})
        review = app.dispatch("workspace.clarify", args)
        new = self.root / "chosen.xlsx"
        app.dispatch("workspace.clarify", {**args, "review_sha256": review["review_sha256"],
                                             "confirmed": True, "export_path": str(new)})
        self.assertEqual(original, self.template.read_bytes())
        self.template = new
        _, _, result = self.execute()
        self.assertEqual(["0.025", "0", "-3.375"], [r[0] for r in result["value"]])
        self.assertFalse(app.dispatch("workspace.clarify", {"action": "choices", "template_path": str(new)})["choices"])

    def test_signed_benchmarks_negative_and_zero_quantities_and_strict_membership(self):
        for clause, unit, value in (
            ("selling rate minus purchase rate", ["-0.01", "-7", "-1.125"], ["-0.025", "0", "3.375"]),
            ("purchase rate minus selling rate", ["0.01", "7", "1.125"], ["0.025", "0", "-3.375"]),
            ("selling rate minus retail price", ["-1.28", "-3", "-3.25"], ["-3.2", "0", "9.75"]),
            ("retail price minus selling rate", ["1.28", "3", "3.25"], ["3.2", "0", "-9.75"]),
        ):
            with self.subTest(clause=clause):
                self.master(BASE + "\nVARIATION per UNIT = " + clause + "." + TOTAL)
                plan, _, result = self.execute()
                self.assertEqual(["001", "002", "003"], [r[2] for r in result["value"]])
                self.assertEqual(unit, [r[-1] for r in result["value"]])
                self.assertEqual(value, [r[0] for r in result["value"]])
                self.assertEqual(39, len(result["writes"]))
                self.assertEqual(2, len(result["evidence"]["price_comparison"]["selected_nonpositive_quantities"]))
                self.assertTrue(any("Observed bill lines" in issue["reason"] for issue in plan["issues"]))
                self.assertFalse(any("benchmark and sign" in issue["reason"] for issue in plan["issues"]))

    def test_unstated_convention_remains_partial(self):
        self.master(BASE)
        _, _, result = self.execute("partial")
        self.assertEqual({"D10", "D11", "D12", "Q10", "Q11", "Q12"},
                         {c["cell"] for c in result["unresolved_cells"]})
        self.assertTrue(all(c["category"] == "ambiguous" for c in result["unresolved_cells"]))

    def test_no_partial_or_invented_caption_authority(self):
        for caption in (BASE + UNIT, BASE + TOTAL, BASE + " Do not use" + UNIT + TOTAL,
                        BASE + UNIT + TOTAL + UNIT, BASE + UNIT + TOTAL + " Round to cents.",
                        BASE + UNIT.replace("selling", "retail") + TOTAL,
                        BASE + UNIT.replace("purchase", "selling") + TOTAL,
                        BASE + UNIT.replace("purchase", "unknown") + TOTAL,
                        BASE + UNIT + TOTAL.replace("times", "plus"),
                        BASE + UNIT.replace("minus", "minus ABS") + TOTAL,
                        '="' + BASE + UNIT + TOTAL + '"'):
            with self.subTest(caption=caption):
                self.master(caption)
                self.assertFalse(list(comparison_reports.discover(list(records(workbooks.inspect_template(self.template))))))
        for labels in (OUTPUTS[:-1], [*OUTPUTS[:-1], '="Variation per unit"'], [*OUTPUTS, "Value variance"]):
            self.master(labels=labels)
            self.assertFalse(list(comparison_reports.discover(list(records(workbooks.inspect_template(self.template))))))

    def test_reconstructs_current_projection_and_rejects_competing_authority(self):
        self.master()
        _, task, result = self.execute()
        for expression in ("[retail]-[sale]", "[sale]-[retail]", "[purchase]-[sale]"):
            changed = deepcopy(task)
            changed["operation"]["columns"][-1]["expression"] = expression
            self.assertEqual("ungrounded_requirement", execution.execute_task(changed, self.context)["category"])
            self.assertFalse(execution.verify_task(changed, result, self.context)["passed"])
        bogus = deepcopy(result)
        bogus["value"][0][0] = bogus["writes"][0]["value"] = "0.025"
        self.assertFalse(execution.verify_task(task, bogus, self.context)["passed"])
        conflict = "Variation per unit = retail price minus selling rate."
        contrary = BASE + " " + conflict + TOTAL
        for changes in ({"caption": BASE}, {"note": conflict}, {"other": conflict},
                        {"note": contrary}, {"other": contrary}):
            self.master(**changes)
            self.assertEqual("ungrounded_requirement", execution.execute_task(task, self.context)["category"])
            self.assertFalse(execution.verify_task(task, result, self.context)["passed"])

    def test_separate_tables_may_choose_different_benchmarks(self):
        self.master()
        wb = load_workbook(self.template)
        wb.active["A22"] = BASE + UNIT.replace("purchase rate", "retail price") + TOTAL
        for i, label in enumerate(OUTPUTS, 2):
            wb.active.cell(23, i, label)
        wb.save(self.template)
        wb.close()
        snapshot = workbooks.inspect_template(self.template)
        inventory = sources.index_sources(self.src, self.root / "tables")
        plan = DeterministicPlanner(self.root / "parallel").build(snapshot, inventory)
        self.assertEqual(["table", "table"], [t["kind"] for t in plan["tasks"]])
        self.assertEqual({"[variation_sale]-[variation_purchase]", "[variation_sale]-[variation_retail]"},
                         {t["operation"]["columns"][-1]["expression"] for t in plan["tasks"]})

    def test_unavailable_operand_on_any_line_blocks_membership(self):
        self.master()
        for cell, value in (("F6", None), ("F6", "=1+1"), ("K10", "=4+1")):
            wb = load_workbook(self.source)
            wb.active["F6"] = "2.5"
            wb.active[cell] = value
            wb.save(self.source)
            wb.close()
            _, _, result = self.execute("unresolved")
            self.assertFalse(result.get("writes"))

    def replace_rate(self, cell, raw, fmt="0.00", *, numeric=True):
        wb = load_workbook(self.source)
        wb.active[cell] = 7.54 if numeric else raw
        wb.active[cell].number_format = fmt
        wb.save(self.source)
        wb.close()
        if numeric:
            with ZipFile(self.source) as z:
                parts = {k: z.read(k) for k in z.namelist()}
            with ZipFile(self.source, "w") as z:
                for key, data in parts.items():
                    if key == "xl/worksheets/sheet1.xml":
                        self.assertEqual(1, data.count(b"<v>7.54</v>"))
                        data = data.replace(b"<v>7.54</v>", f"<v>{raw}</v>".encode())
                    z.writestr(key, data)

    def test_numeric_identity_changes_only_variation_and_is_independently_rechecked(self):
        self.master()
        raw = "7.5399999999999999"
        self.replace_rate("J6", raw)
        _, task, result = self.execute()
        first = result["value"][0]
        self.assertEqual((raw, "-0.815", "-2.0375"), (first[9], first[-1], first[0]))
        evidence = result["evidence"]["price_comparison"]["variation"]
        proof, = evidence["binary64_equivalences"]
        self.assertEqual(("J6", "purchase", raw, "7.54", "0.00"),
                         tuple(proof[k] for k in ("cell", "field", "raw_xml", "fixed_decimal", "format")))
        proof["fixed_decimal"] = "7.53"
        self.assertFalse(execution.verify_task(task, result, self.context)["passed"])
        changed = deepcopy(task)
        changed["operation"]["relation"]["fields"]["variation_purchase"] = "Price to retailer"
        self.assertEqual("ungrounded_requirement", execution.execute_task(changed, self.context)["category"])

    def test_distinct_hidden_digits_text_and_general_never_round_to_the_display(self):
        self.master()
        for raw, fmt, numeric in (("7.539999999999999", "0.00", True),
                                  ("7.5399999999999999", "0.00", False),
                                  ("7.5399999999999999", "General", True)):
            with self.subTest(raw=raw, fmt=fmt, numeric=numeric):
                self.replace_rate("J6", raw, fmt, numeric=numeric)
                _, _, result = self.execute()
                self.assertEqual([], result["evidence"]["price_comparison"]["variation"]["binary64_equivalences"])
                self.assertEqual(Decimal("6.725") - Decimal(raw), Decimal(result["value"][0][-1]))

    def test_binary_identity_cannot_erase_a_selected_strict_difference(self):
        self.master()
        wb = load_workbook(self.source)
        wb.active["J6"] = "7.54"
        wb.save(self.source)
        wb.close()
        self.replace_rate("K6", "7.5399999999999999")
        _, _, result = self.execute()
        self.assertEqual("001", result["value"][0][2])
        self.assertEqual(Decimal("-1e-16"), Decimal(result["value"][0][-1]))
        self.assertEqual([], result["evidence"]["price_comparison"]["variation"]["binary64_equivalences"])

    def test_saved_numeric_cells_and_preserved_review(self):
        self.master()
        subprocess.run([sys.executable, "-B", "-m", "getittaxed", "run", "--mode", "deterministic",
                        "--data-dir", str(self.root / "store"), "--template", str(self.template),
                        "--source", str(self.src), "--output", str(self.root / "out")],
                       capture_output=True, timeout=90)
        run = json.loads(next((self.root / "store").glob("runs/*/run.json")).read_text())
        self.assertEqual("partial", run["status"], run.get("issues"))
        self.assertTrue(any("Observed bill lines" in issue["reason"] for issue in run["issues"]))
        self.assertEqual(39, run["summary"]["verified_cells"], run.get("issues"))
        self.assertEqual(0, run["summary"]["repairs"])
        report, = run["reports"]
        wb = load_workbook(report, data_only=True)
        ws = wb["Settlement"]
        self.assertEqual(BASE + UNIT + TOTAL, ws["B8"].value)
        self.assertEqual("spacer", ws["P10"].value)
        for loc, expected in {"D10": "-0.025", "D11": "0", "D12": "3.375",
                              "Q10": "-0.01", "Q11": "-7", "Q12": "-1.125"}.items():
            self.assertEqual("n", ws[loc].data_type)
            self.assertEqual(Decimal(expected), Decimal(str(ws[loc].value)))
        self.assertIsNone(ws["D13"].value)
        wb.close()
