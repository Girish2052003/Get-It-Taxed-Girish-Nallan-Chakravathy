"""Independent exact-observation tests of the new UBAE analytics layer."""
from decimal import Decimal as D, localcontext
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from openpyxl import load_workbook
from getittaxed.analytics import analyze
from getittaxed.analytics_distribution import describe


class ChangeDriversTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "transactions.csv"

    def run_data(self, **kw):
        self.source.write_text(
            "Date,Department,Amount\n"
            "2025-01-03,East,100\n2025-01-05,West,70\n2025-01-07,Previous only,20\n"
            "2025-02-03,East,140\n2025-02-05,West,30\n2025-02-07,Current only,25\n",
            encoding="utf-8")
        return analyze({"source": str(self.source), "dimension": "Department", "_learning": {"enabled": False}, **kw})

    def test_exact_offsetting_changes_and_unobserved_sides(self):
        result = self.run_data()
        self.assertTrue(result["verified"])
        rows = {r["group"]: r for r in result["change_drivers"] if r["period"] == "MoM"}
        self.assertEqual({k: Fraction(r["observed_change"]) for k, r in rows.items()},
                         {"East": 40, "West": -40, "Previous only": -20, "Current only": 25})
        self.assertIsNone(rows["Current only"]["previous"])
        self.assertIsNone(rows["Previous only"]["current"])
        self.assertEqual(rows["Current only"]["observed_in"], "current_only")
        summary = next(r for r in result["change_attribution"] if r["period"] == "MoM")
        self.assertEqual(tuple(map(Fraction, (summary["net_change"], summary["positive_contributions"],
                                            summary["negative_contributions"], summary["absolute_movement"]))),
                         (5, 65, -60, 125))
        self.assertEqual(rows["East"]["net_change_share_pct"], "800.00")
        self.assertEqual(rows["East"]["absolute_movement_share_pct"], "32.00")
        self.assertEqual(rows["East"]["current_lines"], 1)
        self.assertEqual(len(rows["East"]["current_membership_sha256"]), 64)

    def test_rank_residual_reconciles_exactly_and_keeps_real_group_separate(self):
        result = self.run_data(rank_limit=1)
        rows = [r for r in result["change_drivers"] if r["period"] == "MoM"]
        self.assertEqual(len(rows), 2)
        omitted = next(r for r in rows if r["kind"] == "ranking_residual")
        self.assertEqual(Fraction(omitted["observed_change"]), -35)
        self.assertEqual(Fraction(omitted["current"]), 55)
        self.assertEqual(Fraction(omitted["previous"]), 90)
        self.assertEqual(sum(Fraction(r["observed_change"]) for r in rows), 5)

    def test_excel_and_opt_out(self):
        target = self.root / "report.xlsx"
        result = self.run_data(export_path=str(target))
        book = load_workbook(target, read_only=True)
        self.addCleanup(book.close)
        self.assertIn("Change drivers", book.sheetnames)
        self.assertIn("Change attribution", book.sheetnames)
        self.assertIn("Distribution", book.sheetnames)
        self.assertEqual(sum(1 for _ in book["Change drivers"].values),
                         len(result["change_drivers"]) + 1)
        disabled = self.run_data(analytics_change_drivers=False, analytics_distribution=False)
        self.assertEqual(disabled["change_drivers"], [])
        self.assertEqual(disabled["distribution"], {})
        self.assertEqual(result["total"], disabled["total"])
        self.assertEqual(result["comparisons"], disabled["comparisons"])

    def test_no_observation_is_not_zero_and_zero_net_share_is_undefined(self):
        self.source.write_text("Date,Department,Amount\n2025-01-03,A,12\n2025-02-03,B,12\n", encoding="utf-8")
        result = analyze({"source": str(self.source), "dimension": "Department"})
        rows = [r for r in result["change_drivers"] if r["period"] == "MoM"]
        self.assertTrue(rows)
        self.assertTrue(all(r["net_change_share_pct"] is None for r in rows))
        self.assertFalse(any(r["period"] == "DoD" for r in result["change_drivers"]))


class DistributionTests(unittest.TestCase):
    def test_exact_quantiles_and_outlier_counts(self):
        with localcontext() as ctx:
            ctx.prec = 100
            values = list(map(D, ("-10", "0", "2", "4", "6", "100")))
            result = describe(values, 2)
            self.assertEqual(Fraction(result["q1"]), Fraction(1, 2))
            self.assertEqual(Fraction(result["q3"]), Fraction(11, 2))
            self.assertEqual(Fraction(result["p10"]), -5)
            self.assertEqual(Fraction(result["p90"]), 53)
            self.assertEqual((result["below_fence"], result["above_fence"]), (1, 1))
            self.assertEqual(result["outside_fence_pct"], "33.33")
            singleton = describe([D("123456789012345678901.123")], 2)
            self.assertEqual(Fraction(singleton["q1"]), Fraction("123456789012345678901.123"))
            self.assertEqual(Fraction(singleton["interquartile_range"]), 0)
