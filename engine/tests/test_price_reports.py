"""Finite admission and publication checks for observed prices at moved locations."""

from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill

from getittaxed import execution, service, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner


class ObservedPrices(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "source"
        self.src.mkdir()
        self.template = self.root / "plan.xlsx"
        self.counter = 0

    @staticmethod
    def save(path, rows, merge=()):
        wb = Workbook()
        wb.active.title = "Renamed"
        for row in rows:
            wb.active.append(row)
        for number in merge:
            wb.active.merge_cells(start_row=number, start_column=1, end_row=number, end_column=wb.active.max_column)
        wb.save(path)
        wb.close()

    def master(self, instructions, columns, policy="Remove exact repeats"):
        self.save(self.template, [["Company: Wave"], ["Period: Q1 2126"],
                                  ["Repeated source rows", policy] if policy else [],
                                  [], [instructions], [None, None, *columns]])

    def export(self, title, labels, rows, filename="arbitrary", office="Delta"):
        self.save(self.src / (filename + ".xlsx"),
                  [["Wave"], ["Branch: " + office], [title], ["From: 01-Jan-26 To: 31-Mar-26"], [], labels, *rows],
                  [1, 2, 3, 4, *(i for i, row in enumerate(rows, 7) if len(row) == 1)])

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

    def execute(self, task, expected="partial"):
        self.assertEqual("table", task["kind"], task["operation"].get("reason"))
        result = execution.execute_task(task, self.context)
        self.assertEqual(expected, result["status"], result.get("reason"))
        if expected != "unresolved":
            receipt = execution.verify_task(task, result, self.context)
            self.assertTrue(receipt["passed"], receipt.get("reason"))
        return result

    def batch(self, rows=None, policy="Remove exact repeats"):
        self.master("Show products in the same batch with distinct prices",
                    ["Lot", "Product name", "Pack", "Maker", "Quantity", None, "Price", "Variance %"], policy)
        self.labels = ["Company", "Rack", "Item Name", "Pack", "Qty", "Batch", "Rate"]
        if rows is None:
            rows = [
                ["Wave", "A", "Gem", "Small", 3, "0001", "3.20"],
                ["Wave", "A", "Gem", "Small", 3, "0001", "3.20"],
                ["Wave", "B", "Gem", "Small", 6, "0001", 3.2],
                ["Wave", "B", "Gem", "Large", 6, "0001", 2],
                ["Tide", "B", "Gem", "Small", 6, "0001", 9],
                ["Wave", "B", "Gem", "Small", 0, "1", 2],
                ["Wave", "C", "Gem", "Small", 2, "1", "1.99999999999999"],
            ]
        self.export("Multi-rate items", self.labels, rows)
        return self.plan()

    def bill(self, rows=None):
        self.master("List of items by bill with selling rate below both retail price and purchase rate",
                    ["Bill no", "Date", "Code", "Product", "Pack", "Batch", "Customer", "Qty",
                     "Selling rate", "Purchase price", "PTR", "Variation per unit", "Value variance"])
        self.labels = ["Barcode", "Date", "Party name", "Pack", "Item", "Quantity", "Invoice no", "Batch",
                       "Price to retailer", "Purchase price", "S.Rate"]
        if rows is None:
            common = ["001", "2126-01-03", "Client", "Pack", "Gem"]
            yes = [*common, 0, "0007", "A", 9, 7, 5]
            rows = [
                ["Manufacturer: North"], yes, yes,
                [*common, 3, "0008", "A", 9, 7, 7],
                [*common, 4, "0009", "B", 8, 1, 4],
                [*common, 9, "0010", "B", 3, 9, 3],
                ["Manufacturer: South"], yes,
                [*common, 2, "0011", "C", 10, 11, 9],
            ]
        self.export("Items sold below PTR", self.labels, rows)
        return self.plan()

    def customer_margin(self, rows=None, footer=None, *, extra=False, caption=None, formats=None):
        self.master(caption or "Show sales by customer below cost - verify credit notes",
                    ["Customer ID", "Customer", "Gross Profit %", None, "Cost", "Qty", "Sales", "Gross Profit"])
        labels = ["Code", "Name", "Qty", "Sale", "Cost", "G.P.Amt", "G.P(%)"]
        if rows is None:
            rows = [
                ["0001", "Delta", 1, 100, 105, -5, -5],
                ["01", "Delta", 3, 100, 100, 0, 0],
                ["1", "Gamma", 4, 100, 95, 5, 5],
                ["002", "Delta", -1, -100, -90, -10, 10],
            ]
        if footer is not None:
            rows = [*rows, footer]
        self.export("Gross profit by customer", labels, rows)
        if formats:
            path = self.src / "arbitrary.xlsx"
            workbook = load_workbook(path)
            for cell, pattern in formats.items():
                workbook.active[cell].number_format = pattern
            workbook.save(path)
            workbook.close()
        if extra:
            self.export("Customer gross profit", labels, [["0001", "Delta", 1, 20, 25, -5, -25]],
                        filename="other", office="Bay")
        return self.plan()

    def test_customer_comparison_scopes_membership_and_proves_terminal_sum_ranges(self):
        footer = ["Total", None, None, "=SUM(D7:D10)", "=SUM(E7:E10)", "=SUM(F7:F10)", -5]
        task = self.customer_margin(footer=footer, extra=True)
        self.assertEqual(len(self.scopes), 2)
        results = {}
        for scope in self.scopes:
            self.context["scope"] = scope
            results[scope["branch"]] = self.execute(task, "computed")
        result = results["Delta"]
        self.assertEqual([["0001", "Delta", "-5", "105", "1", "100", "-5"]], result["value"])
        self.assertEqual(["C7", "D7", "E7", "G7", "H7", "I7", "J7"], [w["cell"] for w in result["writes"]])
        self.assertEqual("-25", results["Bay"]["value"][0][2])
        self.assertTrue(result["evidence"]["comparison_sources"][0]["summary_reconstructed"])
        receipt = result["evidence"]["customer_comparison"]
        self.assertEqual(4, receipt["observed_customers"])
        self.assertEqual(1, len(receipt["nonpositive_sales"]))
        self.assertEqual(2, len(receipt["not_below_cost"]))
        self.assertTrue(any("claims" in issue["reason"] for issue in self.planned["issues"]))
        self.context["scope"] = next(s for s in self.scopes if s["branch"] == "Delta")
        forged = deepcopy(result)
        forged["evidence"]["customer_comparison"]["not_below_cost"] = []
        self.assertFalse(execution.verify_task(task, forged, self.context)["passed"])
        tampered = deepcopy(task)
        tampered["operation"]["columns"][0]["field"] = "customer"
        self.assertEqual("ungrounded_requirement", self.execute(tampered, "unresolved")["category"])

    def test_customer_conflicts_in_nonqualifying_rows_or_truncated_summaries_block_selection(self):
        first = ["01", "Alpha", 2, 100, 102, -2, -2]
        for other in (["02", "Beta", 2, 100, 98, 1, 1],
                      ["02", "Beta", 2, 100, 98, 2, 4],
                      ["01", "Alpha", 2, 100, 98, 2, 2],
                      ["02", "Beta", 2, 100, 98, "=D8-E8", 2]):
            with self.subTest(other=other):
                result = self.execute(self.customer_margin([first, other]), "unresolved")
                self.assertFalse(result.get("writes"))
        for formula, points in (("=SUM(E7:E9)", -5), ("=SUM(F7:F10)", -5), ("=SUM(E7:E10)", 8)):
            footer = ["Total", None, None, "=SUM(D7:D10)", formula, "=SUM(F7:F10)", points]
            self.assertFalse(self.execute(self.customer_margin(footer=footer), "unresolved").get("writes"))

    def test_customer_selection_uses_exact_sales_and_cost_not_rounded_percentage(self):
        task = self.customer_margin([["0004", "Alpha", 1, 100, "100.001", "-0.001", 0]],
                                    formats={"G7": "0.00"}, caption="List of customer-wise sales below cost price")
        result = self.execute(task, "computed")
        self.assertEqual("0004", result["value"][0][0])
        self.assertEqual("-0.001", result["value"][0][-1])

    def test_customer_rate_precision_is_source_bound_and_halfway_is_unresolved(self):
        for sale, pattern, expected in ((20001, "0.00", "computed"), (20000, "0.00", "unresolved"),
                                        (19999, "0.00", "unresolved"), (20001, "0.000", "unresolved"),
                                        (20001, "General", "unresolved"), (20001, "0.00%", "unresolved")):
            with self.subTest(sale=sale, pattern=pattern):
                task = self.customer_margin([["04", "Beta", 1, sale, sale + 1, -1, 0]],
                                            formats={"G7": pattern})
                result = self.execute(task, expected)
                if expected == "computed":
                    write, = [w for w in result["writes"] if w["cell"] == "E7"]
                    self.assertEqual("percent_points", write["unit"])
                    self.assertEqual("0", write["value"])
                else:
                    self.assertFalse(result.get("writes"))
        # No fixed money tolerance, even when the displayed cents agree.
        for pattern in ("General", "0.00"):
            bad = self.customer_margin([["01", "Beta", 1, 100, 105, -5.0000001, -5]],
                                       formats={"F7": pattern, "G7": "0.00"})
            self.assertFalse(self.execute(bad, "unresolved").get("writes"))
        # Exact-scale printed totals agree only with the declared rate format.
        for text, expected in (("-0.33", "computed"), ("-0.330", "unresolved")):
            footer = ["Total", None, None, "=SUM(D7:D7)", "=SUM(E7:E7)", "=SUM(F7:F7)", text]
            task = self.customer_margin([["01", "Beta", 1, 300, 301, -1, -0.33]], footer=footer,
                                        formats={"G7": "0.00", "G8": "0.00"})
            self.execute(task, expected)
        # A fraction stored under a scaling format cannot be copied as points.
        bad = self.customer_margin([["01", "Beta", 1, 100, 105, -5, -0.05]],
                                   formats={"G7": "0.00%"})
        self.assertEqual("unsupported", self.execute(bad, "unresolved")["category"])

    def test_customer_equivalence_retains_exact_decimal_and_rejects_real_hidden_digits(self):
        from zipfile import ZipFile
        self.customer_margin([["01", "Gamma", 1, 100, 100.1, -0.1, -0.1]],
                             formats={"E7": "0.00", "F7": "0.00", "G7": "0.00"})
        path = self.src / "arbitrary.xlsx"
        with ZipFile(path) as book:
            files = {f: book.read(f) for f in book.namelist()}
        for number, expected in ((b"100.09999999999999", "computed"), (b"100.09999999999998", "unresolved")):
            with ZipFile(path, "w") as book:
                for name, payload in files.items():
                    book.writestr(name, payload.replace(b"<v>100.1</v>", b"<v>" + number + b"</v>"))
            result = self.execute(self.plan(), expected)
            if expected == "computed":
                proof, = result["evidence"]["comparison_sources"][0]["binary64_equivalences"]
                self.assertEqual("E7", proof["cell"])
                self.assertEqual(number.decode(), result["value"][0][3])
            else:
                self.assertEqual("contradictory", result["category"])

    def test_batch_membership_uses_complete_identity_distinct_exact_rates_and_new_locations(self):
        task = self.batch()
        result = self.execute(task)
        self.assertEqual(12, len(result["writes"]))
        self.assertEqual(["J7", "J8"], [c["cell"] for c in result["unresolved_cells"]])
        self.assertEqual(["1", "Gem", "Small", "Wave", "0", "2"], result["value"][0][:6])
        self.assertEqual("1.99999999999999", result["value"][1][5])
        self.assertEqual(1, len(result["evidence"]["source_repeats"][0]["decisions"]))
        comparison = result["evidence"]["price_comparison"]
        self.assertEqual(4, comparison["batch_groups"])
        self.assertEqual(1, comparison["different_rate_groups"])
        self.assertEqual(1, len(comparison["selected_nonpositive_quantities"]))
        self.assertTrue(all(u["category"] == "ambiguous" for u in result["unresolved_cells"]))

    def valuation_case(self, title="Closing Inventory Valuation", value="Stock value", extra=None, filename="ledger"):
        self.save(self.src / (filename + ".xlsx"), [
            ["Wave"], ["Branch: Bay"], [title], [extra],
            ["Company", "Item Name", "Pack", "Qty", "Batch", "Rate", value],
            ["Wave", "Gem", "Small", 2, "0001", 85, 170],
        ], [1, 2, 3, 4])
        self.master("List products in the same batch with multiple rates",
                    ["Maker", "Item", "Pack", "Quantity", "Lot", "Rate", "Variance %"])
        self.export("Multi-rate items", ["Company", "Rack", "Item Name", "Pack", "Qty", "Batch", "Rate"], [
            ["Wave", "A", "Gem", "Small", 2, "0001", 3],
            ["Wave", "B", "Gem", "Small", 3, "0001", 4],
        ])
        return self.plan()

    def test_batch_separates_declared_valuation_with_provenance_and_no_implied_office_coverage(self):
        task = self.valuation_case()
        result = self.execute(task)
        self.assertEqual(["3", "4"], [row[5] for row in result["value"]])
        (receipt,) = result["evidence"]["population_exclusions"]
        rule = receipt["rule"]
        self.assertEqual("Rate", rule["requirement"]["text"])
        self.assertEqual("Multi-rate items", rule["selected"]["value"])
        self.assertEqual("Closing Inventory Valuation", rule["candidate"]["value"])
        self.assertEqual(64, len(receipt["index_sha256"]))
        for field in ("candidate", "selected"):
            altered = deepcopy(task)
            altered["operation"]["population_exclusions"][0][field]["value"] = "Generic"
            self.assertEqual("ungrounded_requirement", self.execute(altered, "unresolved")["category"])
        forged = deepcopy(result)
        forged["evidence"]["population_exclusions"] = []
        self.assertFalse(execution.verify_task(task, forged, self.context)["passed"])
        removed = deepcopy(task)
        del removed["operation"]["population_exclusions"]
        self.assertFalse(self.execute(removed, "unresolved").get("writes"))
        self.context["scope"]["branch"] = "Bay"
        self.assertEqual("missing", self.execute(task, "unresolved")["category"])

    def test_unclassified_compatible_partition_withholds_comparison_without_aborting_plan(self):
        for case in ({"title": "Inventory"}, {"value": "Warehouse"}, {"extra": "Supplementary rates"}):
            with self.subTest(case=case):
                task = self.valuation_case(**case)
                self.assertEqual("unresolved", task["kind"])
                self.assertIn("Unaccounted compatible source partitions", task["operation"]["reason"])
                self.assertEqual("ambiguous", task["operation"]["category"])
        # A proved exclusion cannot also exempt a second, unproved source.
        task = self.valuation_case(title="Valuation_of_closing_stock", filename="other")
        self.assertEqual("unresolved", task["kind"])
        self.assertIn("partitions (1)", task["operation"]["reason"])

    def test_batch_never_counts_a_mixed_valuation_and_rate_register(self):
        task = self.valuation_case(extra="Multiple batch rates")
        self.assertEqual("unresolved", task["kind"])
        self.assertIn("both closing valuation and multiple rates", task["operation"]["reason"])

    def test_bill_preserves_section_identity_exact_zero_and_both_strict_tests(self):
        task = self.bill()
        result = self.execute(task)
        self.assertEqual(["0007", "0007", "0011"], [r[0] for r in result["value"]])
        self.assertEqual(33, len(result["writes"]))
        self.assertEqual(6, len(result["unresolved_cells"]))
        for row in result["value"]:
            self.assertLess(Fraction(row[8]), min(map(Fraction, row[9:11])))
        comparison = result["evidence"]["price_comparison"]
        self.assertEqual(6, comparison["observed_count"])
        self.assertEqual(2, len(comparison["selected_nonpositive_quantities"]))
        self.assertEqual(2, len(result["evidence"]["comparison_sources"][0]["sections"]))
        self.assertIn("benchmark", result["unresolved_cells"][0]["reason"])
        forged = deepcopy(result)
        forged["evidence"]["price_comparison"]["selected_count"] = 2
        self.assertFalse(execution.verify_task(task, forged, self.context)["passed"])

    def test_missing_fields_dates_or_unproved_sections_fail_atomically(self):
        valid = ["01", "2126-01-03", "A", "Box", "Gem", 9, "006", "B", 9, 8, 6]
        for rows in ([valid, [*valid[:-1], None]], [["Heading"], valid], [valid, ["Manufacturer: North"]],
                     [[valid[0], "2126-04-01", *valid[2:]]]):
            with self.subTest(rows=rows):
                self.assertFalse(self.execute(self.bill(rows), "unresolved").get("writes"))
        self.assertEqual("ambiguous", self.execute(self.batch(policy=None), "unresolved")["category"])

    def test_cross_office_population_and_competing_exports_never_mix(self):
        self.batch([["Wave", "A", "Gem", "Small", 3, "0001", "3.20"]])
        records = [["Wave", "B", "Gem", "Small", 4, "0001", 2]]
        self.export("Multi-rate items", self.labels, records, filename="second", office="Bay")
        task = self.plan()
        self.assertEqual(2, len(self.scopes))
        for scope in self.scopes:
            self.context["scope"] = scope
            self.assertEqual("no_matching_records", self.execute(task, "computed")["outcome"])
        self.export("Multi-rate items", self.labels, records, filename="third", office="Delta")
        self.assertEqual("unresolved", self.plan()["kind"])

    def test_unapproved_switches_of_measure_variance_or_placement_fail_grounding(self):
        task = self.bill()
        for change in ("switch", "invent", "remove", "target"):
            altered = deepcopy(task)
            op = altered["operation"]
            if change == "switch":
                op["relation"]["fields"]["retail"] = "Purchase price"
            elif change == "invent":
                op["columns"][-1] = {"heading": "Value variance", "expression": "([sale]-[purchase])*[quantity]"}
            elif change == "remove":
                del op["observed_comparison"]
            else:
                altered["target"] = "C9"
            self.assertEqual("ungrounded_requirement", self.execute(altered, "unresolved")["category"])

    def test_published_partial_keeps_ambiguity_spacer_and_original_text(self):
        self.batch()
        wb = load_workbook(self.template)
        for row in (7, 8):
            for col in range(3, 11):
                wb.active.cell(row, col).fill = PatternFill(patternType="solid")
        wb.active["H7"] = "Keep this note"
        caption = wb.active["A5"].value
        wb.save(self.template)
        wb.close()
        subprocess.run([sys.executable, "-B", "-m", "getittaxed", "run", "--mode", "deterministic",
                        "--data-dir", str(self.root / "state"), "--source", str(self.src),
                        "--template", str(self.template), "--output", str(self.root / "out")],
                       capture_output=True, timeout=60)
        run = json.loads(next((self.root / "state").glob("runs/*/run.json")).read_text())
        self.assertEqual("partial", run["status"], run.get("issues", [])[:2])
        self.assertEqual(12, run["summary"]["verified_cells"], run["issues"][:4])
        saved = load_workbook(run["reports"][0], data_only=True)
        self.assertEqual(caption, saved.active["A5"].value)
        self.assertEqual("Keep this note", saved.active["H7"].value)
        self.assertEqual(0, saved.active["G7"].value)
        self.assertEqual(2, saved.active["I7"].value)
        self.assertIsNone(saved.active["J7"].value)
        self.assertIn("UNRESOLVED", saved.active["J7"].comment.text)
        saved.close()

    def orders(self, rows, bounds="20% to 80%"):
        self.save(self.template, [["Company: Wave"], ["Period: Q1 2126"],
                                  ["Repeated source rows", "Remove exact repeats"], [],
                                  ["Item-wise list of order shortfalls due to partial fulfillment"],
                                  [f"List of orders not fulfilled - {bounds} listed"],
                                  ["Order date", "Order No", "Party Code", "Party Name", "Item Code", "Item Name",
                                   "Pack", "Avg Sale 3 Mon", "Ord.Qty", "Loss Ord.", "Sale rate",
                                   "Loss Order Amt", "Issue Qty", "%", "Remarks"]])
        self.export("Loss of orders",
                    ["Ord.No", "Ord.Date", "PartyCode", "Party Name", "ItemCode", "Item Name", "Pack", "Avg Sale 3 Mon",
                     "Ord.Qty", "Loss Ord.", "Sale Rate", "Loss Order Amt.", "Iss.Qty", "%", "Remarks"], rows)
        return self.plan()

    @staticmethod
    def order(number, lost, date="2126-03-17", points=None):
        return [number, date, "007", "Delta", "001", "Gem", "Box", 9, 20, lost, 8, 8 * lost,
                20 - lost, 5 * lost if points is None else points, "Note"]

    def test_order_checks_both_edges_retains_missing_evidence_and_blocks_code_guess(self):
        changed = self.order("C", 16)
        changed[7] = changed[14] = None
        rows = [["Party Name: [007] Delta"], self.order("A", 4), self.order("B", 3),
                ["Party Name: [7] Delta"], changed, self.order("D", 17)]
        result = self.execute(self.orders(rows))
        self.assertEqual(["A", "C"], [r[1] for r in result["value"]])
        self.assertEqual(["C9", "H9", "O9"], [u["cell"] for u in result["unresolved_cells"]])
        self.assertEqual("contradictory", result["unresolved_cells"][0]["category"])
        self.assertEqual("007", result["value"][0][2])
        self.assertEqual(27, len(result["writes"]))
        self.assertEqual(["20", "80"], result["evidence"]["order_comparison"]["inclusive_points"])
        self.assertTrue(any("Observed partial orders" in issue["reason"] for issue in self.planned["issues"]))

    def test_order_never_uses_ambiguous_dates_unreconciled_facts_or_modified_range(self):
        bad_amount = self.order("B", 4)
        bad_amount[11] = 100
        bad_qty = self.order("C", 4)
        bad_qty[12] = 4
        for row in (bad_amount, bad_qty, self.order("A", 4, points=80), self.order("X", 4, date="02/03/2126")):
            with self.subTest(row=row[0]):
                self.assertFalse(self.execute(self.orders([row]), "unresolved").get("writes"))
        task = self.orders([self.order("X", 4, date="22/02/2126"), self.order("Y", 9, date="02/03/2126")])
        self.assertEqual(30, len(self.execute(task, "computed")["writes"]))
        task["operation"]["order_loss_bounds"][0] = "30"
        self.assertEqual("ungrounded_requirement", self.execute(task, "unresolved")["category"])
