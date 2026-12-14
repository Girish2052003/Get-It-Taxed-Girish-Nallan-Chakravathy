"""Financial rules are supplied by the current workbook. No jurisdiction assumptions."""
import copy
from decimal import Decimal
import hashlib
import random

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from engine.tests.verified_output_case import VerifiedOutputCase
from getittaxed import execution


class AuthoredCalculations(VerifiedOutputCase):
    def assert_table(self, caption, headings, expected):
        self.book.active["A1"] = caption + " starting at B7"
        for index, name in enumerate(headings, 2):
            self.book.active.cell(6, index, name)
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual(len(expected) + 6, saved.active.max_row)
            self.assertEqual(len(headings) + 1, saved.active.max_column)
            rows = list(saved.active.iter_rows(min_row=7, min_col=2, values_only=True))
            self.assertEqual(rows, expected)
        finally:
            saved.close()

    def test_signed_inventory_value_and_absolute_tolerance_include_exact_boundary(self):
        # Distinguish two bins of the same SKU and two SKUs differing only by a leading zero.
        book = Workbook()
        try:
            book.active.title = "Measured"
            book.active.append(["Code", "Rack", "Physical", "Observed on"])
            other = book.create_sheet("Book stock")
            other.append(["Item", "Location", "Booked", "Cost", "Tolerance", "Snapshot date"])
            for code, rack, counted, expected, price, limit in (
                ("017", "A", 8, 10, 5, 10), ("017", "B", 8, 10, 5.005, 10),
                ("17", "A", 13, 9, 2.5, 10), ("017", "C", 10, 10, 5, 0),
                ("090", "D", 21, 20, 10.01, 10),
            ):
                book.active.append([code, rack, counted, "2124-02-29"])
                other.append([code, rack, expected, price, limit, "2124-02-29"])
            for index, page in enumerate(book):
                page.add_table(Table(displayName=f"Count{index}", ref=page.dimensions))
            book.save(self.source / "comparison.xlsx")
        finally:
            book.close()
        labels = ["Code", "Rack", "Movement", "Variance", "Decision"]
        caption = ("List Code, Rack, Movement, Variance, Decision from Measured; "
                   "left join Book stock on Code = Item and Rack = Location as exact many to one; "
                   "Calculate Movement = [Physical]-[Booked]; Calculate Variance = [Movement]*[Cost]; "
                   "Calculate Decision = IF(ABS([Variance])>[Tolerance],1,0)")
        expected = [("017", "A", -2, -10, 0), ("017", "B", -2, -10.01, 1),
                    ("17", "A", 4, 10, 0), ("017", "C", 0, 0, 0), ("090", "D", 1, 10.01, 1)]
        for text in (caption, caption.replace(",1,0)", ", 1, 0)")):
            self.assert_table(text, labels, expected)
        self.assert_table(caption.replace(">[Tolerance]", ">=[Tolerance]"), labels,
                          [(*row[:-1], 1) for row in expected])

    def test_compact_expression_literals_do_not_authorize_grouped_or_invented_values(self):
        self.records([{"Value": "4"}])
        self.assert_table("List Value, Flag; Calculate Flag = IF([Value]>3,1,000)",
                          ["Value", "Flag"], [("4", 1)])
        task, = self.plan["tasks"]
        for substituted in ("1000", "7", "-1", "3.01"):
            with self.subTest(substituted=substituted):
                changed = copy.deepcopy(task)
                column = changed["operation"]["columns"][1]
                column["expression"] = "IF([Value]>3,1," + substituted + ")"
                # Even an unselected arm needs the original signed constant.
                result = execution.execute_task(changed, self.context)
                self.assertEqual((result["status"], result["category"], result["writes"]),
                                 ("unresolved", "ungrounded_requirement", []))
        changed = copy.deepcopy(task)
        changed["requirement_refs"][0]["text"] += " plus 1000"
        self.assertEqual(execution.execute_task(changed, self.context)["category"], "ungrounded_requirement")

    def test_signed_decimal_arguments_keep_prose_grouping_and_ignore_quoted_fields(self):
        def ground(citation, value):
            op = {"type": "expression", "expression": value}
            task = {"kind": "expression", "operation": op,
                    "requirement_refs": [{"sheet": "Rules", "cell": "A1", "text": citation}]}
            execution.validate_task_grounding(task, template_cells={("Rules", "A1"): {"value": citation}})

        text = "List Result; Calculate Result = IF([Year 2025]>4,-1.25,2e2); where Quantity > 12,800"
        for literal in ("4", "-1.25", "200", "12800"):
            ground(text, literal)
        for literal in ("2025", "1.25", "2", "12", "800"):
            with self.subTest(literal=literal), self.assertRaises(execution.EvidenceError):
                ground(text, literal)
        for wording in ("(9); " + text, text + "; (9)", "Threshold (1,000); (9)"):
            ground(wording, "9")
            with self.assertRaises(execution.EvidenceError):
                ground(wording, "-9")
        ground("(1,000)", "-1000")
        for wording in ("Amount > 1,23 (restricted)", 'Description "Calculate Result = IF([X],1,2)"',
                        "Value: IF([X],1,2) trailing material", "For display (1,2)"):
            with self.subTest(wording=wording), self.assertRaises(execution.EvidenceError):
                ground(wording, "2")

    def test_rate_changes_and_discount_order_distinguish_inclusive_and_exclusive_prices(self):
        labels = ["Item", "Net", "Gross", "Levy"]
        caption = ("List Item, Net, Gross, Levy; "
                   "Calculate Net = [Price]*(1-[Discount])+[Surcharge]; "
                   "Calculate Gross = [Net]*(1+[Tax]); Calculate Levy = [Gross]-[Net]")
        rows = [dict(Item="A", Price="80", Discount="0.05", Surcharge="4", Tax="0.20"),
                dict(Item="B", Price="160", Discount="0.25", Surcharge="5", Tax="0.12"),
                dict(Item="C", Price="-80", Discount="0.05", Surcharge="-4", Tax="0.20")]
        self.records(rows)
        expected = [("A", 80, 96, 16), ("B", 125, 140, 15), ("C", -80, -96, -16)]
        self.assert_table(caption, labels, expected)
        before_discount = caption.replace("[Price]*(1-[Discount])+[Surcharge]",
                                          "([Price]+[Surcharge])*(1-[Discount])")
        self.assert_table(before_discount, labels,
                          [("A", 79.8, 95.76, 15.96), ("B", 123.75, 138.6, 14.85), ("C", -79.8, -95.76, -15.96)])
        rows[0]["Tax"] = "0.025"
        self.records(rows)
        self.assert_table(caption, labels, [("A", 80, 82, 2), *expected[1:]])
        self.records([dict(Item=r["Item"], Gross=str(inc), Tax=rate)
                      for r, inc, rate in zip(rows, (96, 140, -96), ("0.20", "0.12", "0.20"))])
        inclusive = ("List Item, Net, Gross, Levy; Calculate Net = [Gross]/(1+[Tax]); "
                     "Calculate Levy = [Gross]-[Net]")
        self.assert_table(inclusive, labels, [(item, net, str(gross), tax) for item, net, gross, tax in expected])

    def test_six_comparators_and_alternative_inequality_at_decimal_neighbors(self):
        # Distinct powers of two identify the exact population, even for two equal records.
        tokens = [">", ">=", "<", "<=", "=", "!=", "<>"]
        for sign in (-1, 0, 1):
            bound = Decimal(sign) * Decimal("13.0625")
            delta = Decimal("0.00000000000001")
            self.records([dict(Units=str(x), Amount=2**i)
                          for i, x in enumerate((bound - delta, bound, bound, bound + delta))])
            for i, token in enumerate(tokens, 2):
                self.book.active[f"A{i}"] = f"Write sum of Amount where Units {token} {bound} in C{i}"
            saved = load_workbook(self.checked_report(), data_only=True)
            try:
                self.assertEqual([saved.active[f"C{i}"].value for i in range(2, 9)], [8, 14, 1, 7, 6, 9, 9])
            finally:
                saved.close()

    def test_seeded_four_population_summaries_bind_signed_oracles_and_input_bytes(self):
        kinds = ("Sales", "Purchase", "Expense", "Revenue")
        for i, kind in enumerate(kinds, 2):
            self.book.active[f"A{i}"] = f'Write sum of Amount where Kind = "{kind}" in D{i}'
        for seed, committed, oracle in (
            (47571, "82c2c2fab09d0102984b6946d2309f8db99108057275e161cc793353bf66a710",
             [-244718, 52188, 665841, -85871]),
            (710933, "1ba9111676aad4f33ea0bd0f91d53beb9e48325029aae74e31692aa06e9b48bc",
             [427666, 424177, -338679, 568218]),
        ):
            with self.subTest(seed=seed):
                rng = random.Random(seed)
                rows = [{"Identity": f"{n:04}", "Kind": k, "Amount": rng.randint(-100000, 100000)}
                        for n in range(71) for k in kinds]
                rows.extend(rows[30:38])  # Eight repeated transactions must still contribute.
                rng.shuffle(rows)
                self.assertEqual(oracle, [sum(r["Amount"] for r in rows if r["Kind"] == k) for k in kinds])
                path = self.records(rows)
                self.assertEqual(committed, hashlib.sha256(path.read_bytes()).hexdigest())
                saved = load_workbook(self.checked_report(), data_only=True)
                try:
                    self.assertEqual(oracle, [saved.active[f"D{i}"].value for i in range(2, 6)])
                finally:
                    saved.close()
                self.assertEqual(committed, self.inventory["files"][0]["sha256"])
                for result in self.context["upstream"].values():
                    self.assertEqual(73, result["evidence"]["matching_records"])

    def test_one_character_mutations_select_different_verified_populations_and_formulas(self):
        self.records([{"Code": "A1", "Units": 24, "Amount": 11},
                      {"Code": "A1", "Units": 25, "Amount": 17},
                      {"Code": "A1", "Units": 26, "Amount": 31},
                      {"Code": "A2", "Units": 25, "Amount": 53}])
        sheet = self.book.active
        for label, amount, adjusted in (
            ("baseline", 48, 96), ("identifier", 53, 106), ("comparator", 31, 62),
            ("threshold", 59, 118), ("formula", 48, 50),
        ):
            with self.subTest(label=label):
                caption = 'Write sum of Amount where Code = "A1" and Units >= 25 in C5'
                if label == "identifier":
                    caption = caption.replace("A1", "A2")
                elif label == "comparator":
                    caption = caption.replace(">=", ">")
                elif label == "threshold":
                    caption = caption.replace("25", "24")
                sheet["A1"] = caption
                sheet["D7"] = "=C5+2" if label == "formula" else "=C5*2"
                saved = load_workbook(self.checked_report(), data_only=True)
                try:
                    self.assertEqual((amount, adjusted), (saved.active["C5"].value, saved.active["D7"].value))
                finally:
                    saved.close()

    def test_surcharge_rate_applies_only_to_the_requested_discounted_basis(self):
        labels = ["Item", "Net", "Fee", "Gross"]
        rule = ("List Item, Net, Fee, Gross; Calculate Net = [Price]*(1-[Discount]); "
                "Calculate Fee = [Net]*[Surcharge]; Calculate Gross = ([Net]+[Fee])*(1+[Tax])")
        self.records([dict(Item="A", Price="100", Discount="0.2", Surcharge="0.075", Tax="0.2"),
                      dict(Item="B", Price="100", Discount="0.2", Surcharge="0.025", Tax="0.2")])
        self.assert_table(rule, labels, [("A", 80, 6, 103.2), ("B", 80, 2, 98.4)])
        self.assert_table(rule.replace("[Net]*", "[Price]*"), labels,
                          [("A", 80, 7.5, 105), ("B", 80, 2.5, 99)])

    def test_all_numeric_reductions_distinguish_zero_total_and_empty_population(self):
        self.records([dict(Units=4, Credit=amount) for amount in (-20, 2, 2, 16)])
        captions = ["Count of rows", "Count of Credit", "Count distinct Credit", "Sum Credit",
                    "Maximum Credit", "Minimum Credit", "Mean Credit", "Median Credit"]
        for i, caption in enumerate(captions, 2):
            self.book.active[f"A{i}"] = f"{caption} where Units >= 4 in D{i}"
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual([4, 4, 3, 0, 16, -20, 0, 2], [saved.active[f"D{i}"].value for i in range(2, 10)])
        finally:
            saved.close()
        for i in range(2, 10):
            cell = self.book.active[f"A{i}"]
            cell.value = cell.value.replace(">=", ">")
        tasks = self.compile_plan()
        self.assertCountEqual([t["operation"]["aggregate"] for t in tasks],
                              ["count", "count_nonblank", "count_distinct", "sum", "max", "min", "average", "median"])
        for task in tasks:
            result = execution.execute_task(task, self.context)
            self.assertEqual(0, result["evidence"]["matching_records"])
            if task["operation"]["aggregate"].startswith("count"):
                self.assertEqual(("computed", "0"), (result["status"], result["value"]))
                self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
            else:
                self.assertEqual(("unresolved", "missing", None, []),
                                 (result["status"], result["category"], result["value"], result["writes"]))
                self.assertIn("No matching source records", result["reason"])

    def test_current_cell_and_named_range_bounds_mutate_inclusive_population(self):
        from openpyxl.workbook.defined_name import DefinedName
        from getittaxed.deterministic.language import condition, RuleError
        from getittaxed.deterministic.compiler import _bound_filter_cells
        from getittaxed import workbooks

        self.records([{"Units": "24.99", "Amount": 1}, {"Units": "25", "Amount": 2},
                      {"Units": "50", "Amount": 4}, {"Units": "50.01", "Amount": 8}])
        settings = self.book.create_sheet("Range Inputs")
        self.book.defined_names.add(DefinedName("UpperBound", attr_text="'Range Inputs'!$B$3"))
        self.book.active["A1"] = "Write sum of Amount where [Units] between cell 'range inputs'!$B$2 and named cell UpperBound in C5"
        for lower, upper, expected in ((25, 50, 6), (50, 50.01, 12), (24.99, 25, 3)):
            settings["B2"], settings["B3"] = lower, upper
            saved = load_workbook(self.checked_report(), data_only=True)
            try:
                self.assertEqual(expected, saved.active["C5"].value)
            finally:
                saved.close()
            task, = self.plan["tasks"]
            self.assertCountEqual([("Range Inputs", "B2"), ("Range Inputs", "B3")],
                                  [(r["sheet"], r["cell"]) for r in task["deterministic"]["filter_parameters"]])
            self.assertTrue(all(any(ref["sheet"] == "Range Inputs" and ref["cell"] == address
                                    for ref in task["requirement_refs"]) for address in ("B2", "B3")))
        settings["B2"], settings["B3"] = 51, 50
        self.book.save(self.master)
        manifest = workbooks.inspect_template(self.master)
        intent = {"filters": condition("[Units] between cell 'range inputs'!B2 and named cell UpperBound", {})}
        with self.assertRaisesRegex(RuleError, "reversed"):
            _bound_filter_cells(intent, {"sheet": self.book.active.title, "refs": []}, manifest)
        for wording in ("[Rate] between 50% and 25%", "[Rate] between 50 percentage points and 25 percentage points",
                        "[Date] between 2026-06-30 and 2026-04-01"):
            with self.subTest(wording=wording), self.assertRaisesRegex(RuleError, "lower range"):
                condition(wording, {})

    def test_percentage_formatted_reference_requires_current_fraction_semantics(self):
        from getittaxed import workbooks
        from getittaxed.deterministic.compiler import _bound_filter_cells
        from getittaxed.deterministic.language import condition, RuleError

        settings = self.book.create_sheet("Rates")
        settings["B2"], settings["B3"] = 0.125, 0.25
        settings["B2"].number_format = settings["B3"].number_format = "0.0%"
        self.book.save(self.master)
        manifest = workbooks.inspect_template(self.master)
        requirement = {"sheet": self.book.active.title, "refs": []}
        wording = "Rate between cell Rates!B2 and cell Rates!B3"
        with self.assertRaisesRegex(RuleError, "fraction unit"):
            _bound_filter_cells({"filters": condition(wording, {})}, requirement, manifest)
        intent = {"filters": condition(wording, {}), "units": {"Rate": "fraction"}}
        bound = _bound_filter_cells(intent, requirement, manifest)
        self.assertEqual([("ge", Decimal("0.125")), ("le", Decimal("0.25"))],
                         [(item["op"], Decimal(item["value"])) for item in intent["filters"]])
        self.assertCountEqual([("Rates", "B2"), ("Rates", "B3")],
                              [(ref["sheet"], ref["cell"]) for ref in bound["refs"]])
        self.assertTrue(all("range_pair" not in item and "value_cell" not in item for item in intent["filters"]))

    def test_mixed_current_bound_range_and_exact_parameter_tamper(self):
        import copy
        from openpyxl.workbook.defined_name import DefinedName
        from getittaxed import execution
        from openpyxl import load_workbook

        self.records([{"Units": "24", "Amount": 1}, {"Units": "25", "Amount": 2},
                      {"Units": "50", "Amount": 4}, {"Units": "51", "Amount": 8}])
        settings = self.book.create_sheet("Owner's settings")
        settings["B2"], settings["B3"] = 25, 50
        self.book.defined_names.add(DefinedName("Floor", attr_text="'Owner''s settings'!$B$2"))
        self.book.active["A1"] = "Write sum of Amount where [Units] between named cell Floor and cell 'Owner''s settings'!B3 in C5"
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual(6, saved.active["C5"].value)
        finally:
            saved.close()
        task, = self.plan["tasks"]
        for mutation in ("wrong_cell_value", "swapped", "operator", "missing", "extra"):
            forged = copy.deepcopy(task)
            filters = forged["operation"]["filters"]
            if mutation == "wrong_cell_value":
                filters[0]["value"] = "50"
            elif mutation == "swapped":
                filters[0]["value"], filters[1]["value"] = filters[1]["value"], filters[0]["value"]
            elif mutation == "operator":
                filters[0]["op"] = "gt"
            elif mutation == "missing":
                filters.pop()
            else:
                filters.append(dict(filters[0], op="lt"))
            result = execution.execute_task(forged, self.context)
            self.assertEqual(("unresolved", "ungrounded_requirement", []),
                             (result["status"], result["category"], result["writes"]), mutation)
        for caption, expected in (
            ("Write sum of Amount where [Units] between named cell Floor and 51 in C5", 14),
            ("Write sum of Amount where [Units] between 24 and cell 'Owner''s settings'!B3 in C5", 7),
        ):
            self.book.active["A1"] = caption
            saved = load_workbook(self.checked_report(), data_only=True)
            try:
                self.assertEqual(expected, saved.active["C5"].value)
            finally:
                saved.close()
