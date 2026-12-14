"""Cross-check scope-sensitive counts, units, denominators and comparison windows."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from getittaxed.analytics import analyze
from getittaxed.analytics_input import COUNT_METRIC
from getittaxed.analytics_periods import time_series


class DynamicScopeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        self.source.mkdir()

    def report(self, text, **options):
        (self.source / "ledger.csv").write_text(text, encoding="utf-8")
        return analyze({"source": str(self.source), **options})

    def test_scoped_repeats_are_per_customer_not_per_printed_label(self):
        ledger = ("Company,Branch,Customer,Invoice,Amount,Area\n"
                  "A,North,Alex,A01,2,West\nA,North,Alex,A01,3,West\n"
                  "A,North,Alex,A02,5,West\nA,South,Alex,A01,7,West\nB,South,Alex,A01,10,West\n")
        result = self.report(ledger, consolidate=True, dimension="Customer", eligible_areas=["West", "East"])
        row, = result["rows"]
        self.assertEqual((row["customers"], row["invoices"], row["repeat_invoices"]), (3, 4, 1))
        self.assertEqual((row["invoices_per_customer"], row["value_per_invoice"]), ("1.33", "6.75"))
        self.assertEqual(row["areas"], 3)
        self.assertEqual((row["coverage_served"], row["coverage_eligible"], row["coverage_pct"]), (1, 2, "50.00"))

    def test_missing_context_prevents_distinct_counts_retention_and_repeat_claims(self):
        for who, branch in (("", "A"), ("   ", "A"), ("Alex", " ")):
            ledger = (f"Date,Customer,Branch,Invoice,Amount\n2024-01-10,{who},{branch},1,2\n"
                      f"2024-02-12,{who},{branch},2,3\n")
            response = self.report(ledger, dimension="Customer")
            row, = response["rows"]
            self.assertEqual(response["retention"], [])
            self.assertEqual(row["value"], "5")
            for key in ("customers", "invoices", "repeat_invoices", "invoices_per_customer", "value_per_invoice"):
                self.assertIsNone(row[key], key)

    def test_area_coverage_requires_known_labels_and_exact_eligible_universe(self):
        text = "Area,Amount\nWest,20\n   ,2\n"
        self.assertIsNone(self.report(text, eligible_areas=["West"])["overview"]["coverage_pct"])
        self.assertRaisesRegex(ValueError, "Observed area", self.report, text, eligible_areas=["East"])
        self.assertRaisesRegex(ValueError, "eligible area", self.report, text, eligible_areas=["West", " "])

    def test_missing_seller_or_filtered_target_period_withholds_achievement(self):
        template = "Date,Salesperson,Amount,Target\n2024-01-02,{},10,20\n2024-01-03,{},10,20\n"
        for seller, controls, expected in (("", {}, None), (" ", {}, None), ("Ada", {}, "100.00"),
                                           ("Ada", {"holidays": ["2024-01-02"]}, None)):
            row, = self.report(template.format(seller, seller), dimension="Salesperson", **controls)["rows"]
            self.assertEqual(row["achievement_pct"], expected)
            self.assertEqual(row["target"], "20" if expected else None)

    def test_turnover_requires_one_complete_inventory_identity(self):
        header = "Product,Branch,Amount,Cost,Average Inventory\n"
        a, b = "X,North,7,6,2\n", "X,South,8,6,2\n"
        for lines, expected in ((a + a, "6.00"), (a + b, None), (a.replace("North", " "), None)):
            row, = self.report(header + lines, dimension="Product")["rows"]
            self.assertEqual(row.get("inventory_turnover"), expected)

    def test_unknown_measures_and_quantity_weights_require_one_unit(self):
        ledger = "Item,Mass,Amount,Qty,Unit\nA,10.123,5,10,kg\nB,1,100,1,lb\n"
        for options in (dict(metric="Mass"), dict(metric="Amount", weight_column="Qty")):
            self.assertRaisesRegex(ValueError, "Mixed or missing unit", self.report, ledger, **options)
        self.assertRaisesRegex(ValueError, "Mixed or missing unit", self.report,
                               ledger.replace("kg", "  ").replace("lb", "  "), metric="Qty")
        self.assertEqual(self.report(ledger, metric=COUNT_METRIC)["total"], "2")
        financial = self.report(ledger, metric="Amount", dimension="Unit")
        self.assertIsNone(financial["overview"]["quantity"])
        self.assertEqual(financial["total"], "105")
        self.assertEqual({r["group"]:r["quantity"] for r in financial["rows"]}, {"kg":"10", "lb":"1"})
        self.assertEqual(self.report(ledger, metric="Mass", filters={"Unit": "kg"})["total"], "10.123")
        monetary = ledger.replace("Mass", "Proceeds")
        self.assertEqual(self.report(monetary, metric="Proceeds", roles={"amount":"Proceeds"})["total"], "11.123")

    def test_whitespace_is_not_a_currency_or_lookup_key(self):
        self.assertRaisesRegex(ValueError, "missing currency", self.report, "Amount,Currency\n3,   \n")
        (self.source / "lookup.csv").write_text("Region,Manager\n   ,Alex\n", encoding="utf-8")
        self.assertRaisesRegex(ValueError, "missing lookup key", self.report, "Amount,Region\n3,   \n")

    def test_signed_and_absolute_deltas_and_zero_denominators(self):
        text = ("Date,Item,Amount\n2024-01-30,A,50\n2024-02-29,A,20\n"
                "2024-01-31,B,0\n2024-02-18,B,-70\n")
        result = self.report(text, dimension="Item")
        month = next(w for w in result["comparisons"] if w["period"] == "MoM")
        self.assertEqual((month["difference"], month["absolute_difference"], month["change_pct"]),
                         ("-100", "100", "-200.00"))
        rows = {r["group"]: r for r in result["rows"]}
        self.assertEqual(rows["A"]["mom_absolute_difference"], "30")
        self.assertEqual(rows["A"]["mom_change_pct"], "-60.00")
        self.assertIsNone(rows["B"]["mom_change_pct"])
        self.assertTrue(all(r["contribution_pct"] is None for r in rows.values()))

    def test_open_day_rolling_comparison_matches_series_readback_and_refuses_partial_baseline(self):
        header = "Date,Amount\n"
        body = "2024-01-04,13\n2024-01-05,11\n2024-01-08,5\n2024-01-10,7\n"
        options = dict(frequency="rolling", rolling_days=2, holidays=["2024-01-09"], working_days=[1, 2, 3, 4, 5])
        target = self.root / "review.xlsx"
        full = self.report(header + body, export_path=str(target), **options)
        def selected(report):
            return next(row for row in report["comparisons"] if row["period"] == "Rolling 2d")
        last = selected(full)
        self.assertEqual(last["current"], full["series"][-1]["value"])
        self.assertEqual((last["current"], last["previous"], last["change_pct"]), ("12", "24", "-50.00"))
        self.assertEqual((last["current_start"], last["previous_end"]), ("2024-01-08", "2024-01-05"))
        self.assertEqual(last["current_evidence"], ["S1:4", "S1:5"])
        book = load_workbook(target, data_only=False, read_only=True)
        try:
            fields, *values = list(book["Comparisons"].values)
            row = next(dict(zip(fields, r, strict=True)) for r in values if r[0] == "Rolling 2d")
            self.assertEqual((row["Current"], row["Previous"], row["Window basis"]), ("12", "24", "open_days"))
        finally:
            book.close()
        partial = selected(self.report(header + body.split("\n", 1)[1], **options))
        self.assertEqual(partial["previous_observed_sum"], "11")
        self.assertIsNone(partial["previous"])
        self.assertIsNone(partial["change_pct"])

    def test_mismatched_trailing_references_block_export(self):
        def corrupt(*args):
            series, evidence = time_series(*args)
            evidence[-1]["evidence"][0] = "S1:99"
            return series, evidence
        target = self.root / "rejected.xlsx"
        with patch("getittaxed.analytics.time_series", corrupt):
            self.assertRaisesRegex(ArithmeticError, "source rows", self.report, "Date,Amount\n2024-01-01,3\n2024-01-02,3\n",
                                   frequency="rolling", rolling_days=2, export_path=str(target))
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
