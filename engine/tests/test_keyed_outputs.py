"""Current row identities must constrain aggregate and lookup results."""
import copy
from itertools import permutations
import json
from pathlib import Path
import tempfile
import time
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill

from getittaxed import execution, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.service import Application


class KeyedOutputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "current"
        self.source.mkdir()
        self.records = [
            {"Ref": "007", "Amount": "20.25", "Fee": "2", "Region": "East"},
            {"Ref": "7", "Amount": "6.25", "Fee": "1", "Region": "West"},
            {"Ref": "007", "Amount": "20.25", "Fee": "2", "Region": "East"},
        ]
        self.raw = self.source / "ledger.json"
        self.raw.write_text(json.dumps(self.records))
        self.path = self.root / "report.xlsx"
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.tab = self.book.active
        self.tab.title = "Settlement"
        self.fill = PatternFill("solid", fgColor="E4EEFF")
        self.sequence = 0

    def plan(self):
        self.book.save(self.path)
        self.sequence += 1
        self.template = workbooks.inspect_template(self.path)
        inventory = sources.index_sources(self.source, self.root / "catalog")
        planner = DeterministicPlanner(self.root / f"plan-{self.sequence}")
        plan = planner.build(self.template, inventory)
        self.context = dict(template_path=str(self.path), scope=plan["scope"], inventory=inventory,
                            cell_input_policy=execution.build_cell_input_policy(plan, self.template))
        return plan

    def run_checked(self, task):
        result = execution.execute_task(task, self.context)
        self.assertEqual("computed", result["status"], result)
        check = execution.verify_task(task, result, self.context)
        self.assertTrue(check["passed"], check)
        return result

    def test_literal_row_key_never_receives_an_unfiltered_total(self):
        self.tab.append(["Ref", "Sum of Amount"])
        self.tab.append(["007", "?"])
        self.tab["A3"] = "7"
        self.tab["B3"].fill = self.fill
        plan = self.plan()
        self.assertFalse(plan["issues"])
        values = {t["target"]: self.run_checked(t)["value"] for t in plan["tasks"]}
        self.assertEqual({"B2": "40.5", "B3": "6.25"}, values)

    def test_saved_workbooks_preserve_prefill_and_unrelated_columns_in_both_modes(self):
        self.tab["E4"], self.tab["B4"], self.tab["G4"] = "Ref", "Sum of Amount", "Region"
        self.tab["E5"], self.tab["B5"], self.tab["G5"] = "007", "[output]", "East"
        self.tab["E6"], self.tab["G6"] = "7", "<output>"
        self.tab["B6"].number_format = "0.00"
        self.tab["F5"].fill = self.fill
        self.book.save(self.path)
        before = self.path.read_bytes()
        app = Application(self.root / "state")
        self.addCleanup(app.shutdown)
        for mode in ("deterministic", "hybrid"):
            with self.subTest(mode=mode):
                run = app.start(dict(template_path=str(self.path), source_path=str(self.source),
                                     output_dir=str(self.root / "out"), execution_mode=mode,
                                     guided_output=True))["run_id"]
                stop = time.monotonic() + 90
                while run in app.active and time.monotonic() < stop:
                    time.sleep(.05)
                self.assertNotIn(run, app.active)
                record = app.record(run)
                self.assertEqual(record["status"], "verified", record["issues"])
                self.assertEqual(record["summary"]["verified_cells"], 3)
                for path in [*record["reports"], record["result_workbook"]]:
                    report = load_workbook(path, data_only=True)
                    self.addCleanup(report.close)
                    page = report[self.tab.title]
                    self.assertEqual([page[c].value for c in ("B5", "B6", "E5", "E6", "G5", "G6")],
                                     [40.5, 6.25, "007", "7", "East", "West"])
                    self.assertIsNone(page["F5"].value)
                    self.assertEqual(page["F5"].fill.fgColor.rgb[-6:], "E4EEFF")
                    self.assertEqual(page["B6"].number_format, "0.00")
                self.assertEqual(before, self.path.read_bytes())

    def test_stored_formula_receives_only_verified_row_dependencies(self):
        self.tab.append(["Ref", "Sum of Amount", "Doubled"])
        self.tab.append(["007", "?", "=B2*2"])
        plan = self.plan()
        by_cell = {t["target"]: t for t in plan["tasks"]}
        amount = self.run_checked(by_cell["B2"])
        self.assertEqual("40.5", amount["value"])
        self.assertEqual(["Settlement!B2"], by_cell["C2"]["depends_on"])
        self.assertEqual("=B2*2", by_cell["C2"]["operation"]["excel_formula"])
        missing = execution.execute_task(by_cell["C2"], self.context)
        self.assertEqual("dependency_blocked", missing["category"])
        self.assertFalse(missing["writes"])
        self.context["upstream"] = {"Settlement!B2": {"status": "verified", "result": amount}}
        self.assertEqual("81", self.run_checked(by_cell["C2"])["value"])

    def test_unplaced_qualifier_on_a_measure_operand_blocks_unfiltered_results(self):
        self.tab.append(["Ref", "Sum of Amount"])
        self.tab.append(["7", "?"])
        self.book.create_sheet("Rules")["A4"] = "Only include Amount above 15"
        plan = self.plan()
        task, = [t for t in plan["tasks"] if t["target"] == "B2"]
        self.assertEqual("unresolved", task["kind"])

    def test_missing_header_or_first_key_cannot_authorize_a_grand_total(self):
        for heading, key in ((None, "007"), ("Ref", None)):
            page = self.book.create_sheet("Incomplete")
            page.append([heading, "Sum of Amount"])
            page.append([key, "?"])
            page.append(["7", "?"])
            tasks = [t for t in self.plan()["tasks"] if t["sheet"] == page.title]
            self.assertEqual({"B2": "unresolved", "B3": "unresolved"},
                             {t["target"]: t["kind"] for t in tasks})

    def test_permutation_and_identity_domain(self):
        for columns in permutations(("Ref", "Sum of Amount", "Count of rows")):
            with self.subTest(columns=columns):
                for i, label in enumerate(columns, 1):
                    self.tab.cell(5, i).value = label
                    self.tab.cell(6, i).value = "007" if label == "Ref" else "?"
                plan = self.plan()
                values = {self.tab[t["target"][0]+"5"].value: self.run_checked(t)["value"]
                          for t in plan["tasks"]}
                self.assertEqual({"Sum of Amount": "40.5", "Count of rows": "2"}, values)

    def test_incompatible_keys_are_unknown_not_zero_or_the_first_source_row(self):
        self.tab.append(["Ref", "Lookup Region", "Sum of Amount"])
        self.tab.append(["007", "?", "?"])
        self.tab.append(["unseen", "?", "?"])
        plan = self.plan()
        results = {t["target"]: execution.execute_task(t, self.context) for t in plan["tasks"]}
        self.assertEqual({"B2", "C2", "B3", "C3"}, set(results))
        self.assertEqual(results["C2"]["value"], "40.5")
        self.assertEqual(results["B2"]["category"], "ambiguous")
        for target in ("B2", "B3", "C3"):
            self.assertEqual("unresolved", results[target]["status"])
            self.assertFalse(results[target]["writes"])
        self.assertEqual(results["C3"]["category"], "missing")

    def test_verify_rejects_rebinding_key_measure_population_or_authority(self):
        self.tab.append(["Ref", "Sum of Amount"])
        self.tab.append(["007", "?"])
        task, = self.plan()["tasks"]
        good = self.run_checked(task)
        for alter in (lambda op: op.update(filters=[]),
                      lambda op: op["filters"][0].update(value="7"),
                      lambda op: op["filters"][0].update(op="ne"),
                      lambda op: op["filters"][0].update(value_type="decimal"),
                      lambda op: op.update(aggregate="max"),
                      lambda op: op.update(field="Fee"),
                      lambda op: op["relation"]["fields"].update(Amount="Fee"),
                      lambda op: op.update(deduplicate=True)):
            forged = copy.deepcopy(task)
            alter(forged["operation"])
            with self.subTest(change=forged["operation"]):
                result = execution.execute_task(forged, self.context)
                self.assertEqual(result["status"], "unresolved", result)
                self.assertFalse(execution.verify_task(forged, good, self.context)["passed"])
        # A reviewed/repair candidate must retain the original citations.
        # Removing the compiler tag cannot authorize a whole-column sum.
        forged = copy.deepcopy(task)
        forged.pop("deterministic")
        forged["operation"]["filters"] = []
        self.assertEqual("unresolved", execution.execute_task(forged, self.context)["status"])
        self.context["cell_input_policy"]["static_cells"].remove("settlement!A2")
        self.assertFalse(execution.verify_task(task, good, self.context)["passed"])

    def test_unqualified_controls_and_competing_keys_never_fall_back_to_grand_totals(self):
        for change in (lambda s: s.__setitem__("A1", "Missing key field"),
                       lambda s: setattr(s["B2"], "comment", Comment("Do not fill", "Reviewer")),
                       lambda s: s.merge_cells("B2:C2"),
                       lambda s: s.__setitem__("D6", "Only include positive items"),
                       lambda s: (s.__setitem__("C1", "Region"), s.__setitem__("C2", "East")),
                       lambda s: s.__setitem__("A2", "=1+2"),
                       lambda s: s.__setitem__("A2", "Grand Total")):
            self.tab = self.book.create_sheet("Other")
            self.tab.append(["Ref", "Sum of Amount"])
            self.tab.append(["007", "?"])
            change(self.tab)
            plan = self.plan()
            with self.subTest(sheet=self.tab.title):
                target, = [t for t in plan["tasks"] if t["target"] == "B2" and t["sheet"] == self.tab.title]
                self.assertEqual("unresolved", target["kind"], target)


if __name__ == "__main__":
    unittest.main()
