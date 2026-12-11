"""Current, template-compiled replacements for the reviewed margin/cost family.

Original-body observations are recorded separately. These fixtures use renamed
sources and exact current identity/control instructions, never legacy client
names, fixed ERP aliases, implicit pack conversions or remembered cost rates.
"""
import copy
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution, sources, workbooks
from getittaxed.contracts import valid_partial_result, valid_result
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.publication import verify_saved_report
from getittaxed.scheduler import run_tasks
from getittaxed.service import Application, final_accountability


class CurrentMarginCostRecipes(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="portable-margin-cost-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.path = self.root / "moved-margin-template.xlsx"
        self.counter = 0

    def tables(self, tables):
        book = Workbook()
        book.remove(book.active)
        for index, (name, rows) in enumerate(tables.items()):
            sheet = book.create_sheet(name)
            for row in rows:
                sheet.append(row)
            sheet.add_table(Table(displayName="CurrentPopulation" + str(index), ref=sheet.dimensions))
        book.save(self.source / "renamed-multibook-facts.xlsx")
        book.close()

    def compile(self, caption, headings):
        self.counter += 1
        book = Workbook()
        sheet = book.active
        sheet.title = "Moved margin review"
        sheet["A1"] = caption + " starting at D7"
        sheet["B3"] = "Retain current margin annotation"
        for index, heading in enumerate(headings, 4):
            sheet.cell(6, index, heading)
        book.save(self.path)
        book.close()
        template = workbooks.inspect_template(self.path)
        inventory = sources.index_sources(self.source, self.root / ("snapshots-" + str(self.counter)))
        self.assertEqual([], inventory["errors"])
        plan = DeterministicPlanner(self.root / ("plan-" + str(self.counter))).build(template, inventory)
        task, = [task for task in plan["tasks"] if task["target"] == "D7"]
        self.assertNotEqual("unresolved", task["kind"], task)
        context = {"inventory": inventory, "scope": plan["scope"], "template_path": str(self.path),
                   "upstream": {}, "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        return task, context, plan, template

    def checked(self, fixture, status="computed"):
        task, context, _, _ = fixture
        result = execution.execute_task(task, context)
        self.assertEqual(status, result["status"], result)
        verified = execution.verify_task(task, result, context)
        self.assertTrue(verified["passed"], verified)
        return result

    def weighted(self, *, repeated=False, expected_paid=8, expected_free=2,
                 missing_returns=False, unknown_cost=False, threshold="20%", comparison="more than", gross=200, costs=(7, 17)):
        tables = {"Current items": [["Code", "Item", "Pack", "Gross", "Expected paid", "Expected free", "Signed returns", "Returns complete", "Summary cost"],
            ["001", "Cedar", "10 unit", gross, expected_paid, expected_free, None if missing_returns else -240, 0 if missing_returns else 1, 999]],
            "Dated invoice lines": [["Bill code", "Bill item", "Bill pack", "Invoice", "Party", "Batch", "Paid units", "Free units", "Unit cost"],
            ["001", "Cedar", "10 unit", "INV-1", "Customer one", "Batch-A", 2, 0, costs[0]],
            ["001", "Cedar", "10 unit", "INV-2", "Customer two", "Batch-B", 6, 2, None if unknown_cost else costs[1]]]}
        if repeated:
            tables["Dated invoice lines"].append(list(tables["Dated invoice lines"][2]))
        self.tables(tables)
        headings = ["Code", "Item", "Pack", "Gross rate", "Cost rate", "Margin fraction", "Net sales"]
        caption = ("List " + ", ".join(headings) + " from Current items; "
            "inner join Dated invoice lines on Code = Bill code and Item = Bill item and Pack = Bill pack as exact one to many; "
            "group by Code, Item, Pack; Calculate Gross total = Single(Gross); Calculate Paid total = Single(Expected paid); "
            "Calculate Free total = Single(Expected free); Calculate Actual paid = SUM(Paid units); Calculate Actual free = SUM(Free units); "
            "Calculate Cost total = SUM([Unit cost]*([Paid units]+[Free units])); "
            "Calculate Return total = Single(Signed returns); Calculate Return coverage = Single(Returns complete); "
            "Calculate Gross rate = [Gross total]/([Paid total]+[Free total]); "
            "Calculate Cost rate = [Cost total]/([Paid total]+[Free total]); "
            "Calculate Margin fraction = ([Gross total]-[Cost total])/[Gross total]; Margin fraction is a fraction; "
            "Calculate Net sales = IF([Return coverage]=1,[Gross total]+[Return total],NA()); "
            "where Paid units at least 0 and Free units at least 0; "
            "having [Actual paid] = [Paid total] as decimal and [Actual free] = [Free total] as decimal and Gross total more than 0; "
            f"having Margin fraction {comparison} {threshold}")
        if repeated:
            caption += ("; deduplicate by Code, Item, Pack, Bill code, Bill item, Bill pack, Invoice, Party, Batch, "
                        "Paid units, Free units, Unit cost, Gross, Expected paid, Expected free, Signed returns, Returns complete")
        return self.compile(caption, headings)

    def test_paid_plus_free_weighted_cost_and_signed_returns_use_gross_denominator(self):
        fixture = self.weighted(repeated=True)
        result = self.checked(fixture)
        self.assertEqual([["001", "Cedar", "10 unit", "20", "15", "0.25", "-40"]], result["value"])
        self.assertNotEqual("12", result["value"][0][4])  # The unweighted mean of 7 and 17 is incorrect.
        self.assertEqual(7, len(result["writes"]))
        stage = next(item for item in result["evidence"]["stages"] if item["type"] == "group")
        self.assertEqual(1, len(stage["excluded_rows"]["duplicate"]))
        self.assertEqual(2, stage["selected_count"])
        modified = copy.deepcopy(result)
        modified["value"][0][5] = "-1.25"
        self.assertFalse(execution.verify_task(fixture[0], modified, fixture[1])["passed"])

    def test_duplicates_cannot_be_restored_to_force_separate_quantity_reconciliation(self):
        fixture = self.weighted(repeated=True, expected_paid=14, expected_free=4)
        result = self.checked(fixture)
        self.assertEqual([], result["value"])
        # Equal delivered total with different paid/free composition also fails.
        result = self.checked(self.weighted(expected_paid=7, expected_free=3))
        self.assertEqual([], result["value"])

    def test_current_margin_boundary_and_missing_returns_preserve_proved_gross_margin(self):
        self.assertEqual([], self.checked(self.weighted(threshold="25%"))["value"])
        self.assertEqual("0.25", self.checked(self.weighted(threshold="25%", comparison="at least"))["value"][0][5])
        result = self.checked(self.weighted(missing_returns=True), "partial")
        self.assertEqual(["001", "Cedar", "10 unit", "20", "15", "0.25"], result["value"][0][:6])
        self.assertEqual(["J7"], [cell["cell"] for cell in result["unresolved_cells"]])
        self.assertTrue(valid_partial_result(result))
        self.assertFalse(valid_result(result))

    def test_explicit_positive_revenue_guard_does_not_invent_nonnegative_cost_policy(self):
        self.assertEqual([], self.checked(self.weighted(gross=0))["value"])
        self.assertEqual([], self.checked(self.weighted(gross=-40))["value"])
        result = self.checked(self.weighted(costs=(-2, -2)))
        self.assertEqual(("-2", "1.1"), (result["value"][0][4], result["value"][0][5]))
        task, context, _, _ = self.weighted(unknown_cost=True)
        failed = execution.execute_task(task, context)
        self.assertEqual(("unresolved", []), (failed["status"], failed["writes"]))

    def test_numeric_measure_expression_keeps_good_groups_but_unknown_membership_blocks(self):
        self.tables({"Complete lines": [["Code", "Paid", "Free", "Unit cost", "Gross"],
            ["A", 4, 1, 10, 200], ["A", 4, 1, None, 200], ["B", 8, 2, 15, 200]]})
        headings = ["Code", "Revenue", "Cost total", "Gross margin"]
        caption = ("List Code, Revenue, Cost total, Gross margin from Complete lines; group by Code; "
                   "Calculate Revenue = Single(Gross); Calculate Cost total = SUM([Unit cost]*([Paid]+[Free])); "
                   "Calculate Gross margin = ([Revenue]-[Cost total])/[Revenue]")
        fixture = self.compile(caption, headings)
        result = self.checked(fixture, "partial")
        self.assertEqual(["A", "200"], result["value"][0][:2])
        self.assertEqual(["B", "200", "150", "0.25"], result["value"][1])
        self.assertEqual({"F7", "G7"}, {cell["cell"] for cell in result["unresolved_cells"]})
        task, context, _, _ = self.compile(caption + "; having Gross margin more than 0.1", headings)
        failed = execution.execute_task(task, context)
        self.assertEqual(("unresolved", []), (failed["status"], failed["writes"]))
        tampered = copy.deepcopy(fixture[0])
        group = tampered["operation"]["relation"]
        next(measure for measure in group["measures"] if measure["heading"] == "Cost total")["expression"] += "+999"
        self.assertEqual("ungrounded_requirement", execution.execute_task(tampered, fixture[1])["category"])

    def test_group_rounding_is_applied_once_unless_row_expression_explicitly_rounds(self):
        self.tables({"Small costs": [["Code", "Rate", "Units"], ["A", "0.005", "1"], ["A", "0.005", "1"]]})
        caption = "List Code, Cost; group by Code; Calculate Cost = SUM([Rate]*[Units]); round results to 2 decimal places half up"
        self.assertEqual([["A", "0.01"]], self.checked(self.compile(caption, ["Code", "Cost"]))["value"])
        rounded_rows = caption.replace("SUM([Rate]*[Units])", "SUM(ROUND([Rate]*[Units],2))")
        self.assertEqual([["A", "0.02"]], self.checked(self.compile(rounded_rows, ["Code", "Cost"]))["value"])

    def transaction_bridge(self, variant="complete"):
        summary = [["Code", "Item", "Pack", "Gross", "Expected paid", "Expected free"],
                   ["001", "Cedar", "Box of ten", 200, 8, 2]]
        mapping = [["Printed code", "Bridge item", "Internal code", "Bridge pack", "Bridge invoice", "Bridge party", "Bridge batch",
                    "Bridge date", "Bridge paid", "Bridge free", "Bridge cost", "Bridge amount", "Bridge issuer", "Bridge site"],
                   ["001", "Cedar", "Internal-A", "10 unit", "INV-1", "Customer one", "Batch-A", "2026-03-10", 4, 1, 10, 50, "Synthetic issuer", "North"],
                   ["001", "Cedar", "Internal-A", "10 unit", "INV-2", "Customer two", "Batch-B", "2026-03-11", 4, 1, 20, 100, "Synthetic issuer", "North"]]
        costs = [["Bill code", "Bill item", "Bill pack", "Invoice", "Party", "Batch", "Date", "Paid units", "Free units", "Unit cost"],
                 ["Internal-A", "Cedar", "10 unit", "INV-1", "Customer one", "Batch-A", "2026-03-10", 4, 1, 10],
                 ["Internal-A", "Cedar", "10 unit", "INV-2", "Customer two", "Batch-B", "2026-03-11", 4, 1, 20]]
        if variant == "repeated":
            mapping.append(list(mapping[1])); costs.append(list(costs[1]))
        elif variant == "wrong_party":
            mapping[1][5] = "Another customer"
        elif variant == "unproven_pack":
            mapping[1][3] = "10 different units"
        elif variant == "bad_unit_cost":
            mapping[1][10] = "10.000002"
        elif variant == "bad_amount_control":
            mapping[1][11] = "50.03"
        elif variant == "different_internal_populations":
            mapping[2][2] = costs[2][0] = "Internal-B"
        elif variant == "two_external_owners":
            summary[1][4:6] = [4, 1]
            summary.append(["002", "Cedar", "Box of ten", 200, 4, 1])
            mapping[2][0] = "002"
        elif variant == "foreign_or_future_bridge":
            for field, value in ((12, "Other issuer"), (13, "South"), (7, "2026-04-01")):
                row = list(mapping[1]); row[field] = value; mapping.append(row)
        self.tables({"Current summaries": summary, "Current transaction bridge": mapping, "Current bill costs": costs})
        headings = ["Code", "Item", "Pack", "Gross rate", "Cost rate", "Margin fraction"]
        caption = ("List " + ", ".join(headings) + " from Current summaries; "
            "inner join Current transaction bridge on Code = Printed code and Item = Bridge item as exact one to many; "
            "inner join Current bill costs on Internal code = Bill code and Bridge item = Bill item and Bridge pack = Bill pack "
            "and Bridge invoice = Invoice and Bridge party = Party and Bridge batch = Batch and Bridge date = Date "
            "and Bridge paid = Paid units and Bridge free = Free units as exact one to one; "
            "where for Current transaction bridge: Bridge issuer = 'Synthetic issuer' and Bridge site = 'North' "
            "and Bridge date between 2026-01-01 and 2026-03-31; "
            "deduplicate for Current transaction bridge by " + ", ".join(mapping[0]) + "; "
            "deduplicate for Current bill costs by " + ", ".join(costs[0]) + "; "
            "Calculate External owners = Count distinct(Printed code) per Internal code, Bridge item, Bridge pack; "
            "Calculate Internal owners = Count distinct(Internal code) per Printed code, Bridge item; "
            "group by Code, Item, Pack; Calculate Owner count = MAX(External owners); Calculate Population count = MAX(Internal owners); "
            "Calculate Gross total = Single(Gross); Calculate Paid total = Single(Expected paid); Calculate Free total = Single(Expected free); "
            "Calculate Actual paid = SUM(Paid units); Calculate Actual free = SUM(Free units); "
            "Calculate Cost total = SUM([Unit cost]*([Paid units]+[Free units])); "
            "Calculate Gross rate = [Gross total]/([Paid total]+[Free total]); Calculate Cost rate = [Cost total]/([Paid total]+[Free total]); "
            "Calculate Margin fraction = ([Gross total]-[Cost total])/[Gross total]; "
            "where ABS([Bridge cost]-[Unit cost]) at most 0.000001 "
            "and ABS([Bridge amount]-[Bridge cost]*([Bridge paid]+[Bridge free])) at most 0.02; "
            "having Owner count exactly 1 and Population count exactly 1 and [Actual paid] = [Paid total] as decimal "
            "and [Actual free] = [Free total] as decimal")
        return self.compile(caption, headings)

    def test_explicit_transaction_bridge_checks_complete_identity_controls_and_unique_ownership(self):
        expected = [["001", "Cedar", "Box of ten", "20", "15", "0.25"]]
        for variant in ("complete", "repeated", "foreign_or_future_bridge"):
            with self.subTest(variant=variant):
                fixture = self.transaction_bridge(variant)
                self.assertEqual(expected, self.checked(fixture)["value"])
        for variant in ("wrong_party", "unproven_pack", "bad_unit_cost", "bad_amount_control",
                        "different_internal_populations", "two_external_owners"):
            with self.subTest(variant=variant):
                self.assertEqual([], self.checked(self.transaction_bridge(variant))["value"])

    def test_saved_margin_report_retains_six_known_outputs_and_explicit_missing_net(self):
        task, context, plan, template = self.weighted(missing_returns=True)
        app = Application(self.root / "application-data")
        self.addCleanup(app.shutdown)
        outcome = run_tasks(app.ledger, "margin-cost-synthetic", plan, context,
                            execute_task=execution.execute_task, verify_task=execution.verify_task)
        self.assertEqual("partial", outcome["status"], outcome)
        self.assertEqual({}, outcome["results"])
        self.assertEqual(1, len(outcome["partial_results"]))
        entries, writes, issues, summary = final_accountability(plan, template, outcome)
        self.assertEqual((6, 1), (summary["verified_cells"], summary["unresolved_cells"]))
        annotations = [{"sheet": item["sheet"], "cell": item["cell"],
                        "text": item["status"].upper() + ": " + item.get("reason", "Checked")}
                       for item in entries if item["status"] in {"verified", "unresolved"}]
        destination = self.root / "Current-margin-PARTIAL.xlsx"
        app._publish_workbook("margin-cost-synthetic", "", str(self.path), destination, writes, annotations, 4)
        verify_saved_report(self.path, destination, writes, annotations)
        book = load_workbook(destination, data_only=True)
        self.addCleanup(book.close)
        sheet = book["Moved margin review"]
        self.assertEqual(("001", "Cedar", "10 unit", 20, 15, 0.25, None), tuple(sheet[f"{column}7"].value for column in "DEFGHIJ"))
        self.assertEqual("Retain current margin annotation", sheet["B3"].value)
        self.assertTrue(sheet["J7"].comment.text.startswith("UNRESOLVED"))
        self.assertFalse(any(row["kind"] == "evidence.verified" for row in app.ledger.events("margin-cost-synthetic")))


if __name__ == "__main__":
    unittest.main()
