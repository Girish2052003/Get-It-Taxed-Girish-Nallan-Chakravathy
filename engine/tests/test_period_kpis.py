"""Independent business-window checks; no forecast or missing-event fabrication."""
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook
from getittaxed.analytics import analyze


class PeriodKpiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "source.csv"

    def run_rows(self, rows, **params):
        self.path.write_text("Date,Branch,Product,Customer,Invoice,Amount,Qty,UOM,Area,Salesperson\n" + rows, encoding="utf-8")
        return analyze({"source": str(self.path), "dimension": "Product",
                        "_learning": {"enabled": False}, **params})

    def test_scoped_counts_quantities_period_changes_and_export(self):
        rows = ("2025-01-10,A,X,C,I,10,2,EA,East,Ada\n"
                "2025-01-10,A,X,C,I,20,3,EA,East,Ada\n"
                "2025-02-10,A,X,C,I,40,4,EA,East,Ada\n"
                "2025-02-10,B,X,C,I,60,6,EA,West,Bob\n")
        target = self.root / "out.xlsx"
        result = self.run_rows(rows, export_path=str(target))
        self.assertTrue(result["verified"])
        for dimension in (None, "Product"):
            kpis = {x["kpi"]: x for x in result["period_kpis"]
                    if x["period"] == "MoM" and x["dimension"] == dimension}
            for label, current, previous in (("Quantity", "10", "5"), ("Distinct invoices", "2", "1"),
                                             ("Distinct customers", "2", "1"), ("Observed lines", "2", "2"),
                                             ("Distinct areas", "2", "1")):
                self.assertEqual((kpis[label]["current"], kpis[label]["previous"]), (current, previous))
            self.assertEqual(kpis["Quantity"]["difference"], "5")
            self.assertEqual(kpis["Quantity"]["change_pct"], "100.00")
            self.assertEqual(kpis["Quantity"]["unit"], "EA")
        book = load_workbook(target, read_only=True)
        self.addCleanup(book.close)
        self.assertIn("Comparative KPIs", book.sheetnames)
        self.assertEqual(sum(1 for _ in book["Comparative KPIs"].values), len(result["period_kpis"]) + 1)

    def test_incomplete_windows_missing_identifiers_and_mixed_units(self):
        rows = ("2025-01-10,A,X,C,I,10,2,EA,East,Ada\n"
                "2025-02-10,A,X,,I,0,4,BOX,East,Ada\n")
        result = self.run_rows(rows)
        kpis = {x["kpi"]: x for x in result["period_kpis"]
                if x["period"] == "MoM" and x["dimension"] is None}
        self.assertIsNone(kpis["Quantity"]["current"])
        self.assertIsNone(kpis["Quantity"]["previous"])
        self.assertIsNone(kpis["Distinct customers"]["current"])
        self.assertEqual(kpis["Distinct customers"]["previous"], "1")
        self.assertIsNone(kpis["Distinct invoices"]["current"])
        self.assertEqual(kpis["Observed lines"]["current"], "1")
        missing_day = next(x for x in result["period_kpis"]
                           if x["period"] == "DoD" and x["dimension"] is None and x["kpi"] == "Observed lines")
        self.assertIsNone(missing_day["previous"])
        self.assertIsNone(missing_day["difference"])

    def test_ambiguous_secondary_radix_needs_explicit_basis(self):
        rows = ("2025-01-10,A,X,C,I,10,\"1,000\",EA,East,Ada\n"
                "2025-02-10,A,X,C,I,20,2,EA,East,Ada\n")
        def qty(result):
            return next(x for x in result["period_kpis"]
                        if x["period"] == "MoM" and x["dimension"] is None and x["kpi"] == "Quantity")
        self.assertIsNone(qty(self.run_rows(rows))["previous"])
        self.assertEqual(qty(self.run_rows(rows, decimal_separator="."))["previous"], "1000")
