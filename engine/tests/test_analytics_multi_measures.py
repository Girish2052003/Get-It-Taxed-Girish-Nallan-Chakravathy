"""Exact multi-measure calculations on common row membership."""
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from openpyxl import load_workbook
from getittaxed.analytics import analyze
from getittaxed.workspace_task_fields import plan_fields
from getittaxed.service import Application


class MultiMeasures(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.file=self.root/"data.csv"
        self.file.write_text("Date,Product,Region,Sales,Quantity,Expenses,Currency,UOM,Target\n"
                             "2025-01-03,A,East,20,2,7,EUR,EA,100\n"
                             "2025-01-04,B,East,40,4,11,EUR,EA,100\n"
                             "2025-02-03,A,East,60,6,9,EUR,EA,100\n"
                             "2025-02-04,B,East,90,9,13,EUR,EA,100\n"
                             "2025-02-05,A,West,1000,100,100,EUR,EA,100\n",encoding="utf-8")
        self.base={"source":str(self.file),"metric":"Sales","dimension":"Product","filters":{"Region":"East"}}

    def test_exact_totals_rank_residuals_and_periods(self):
        path=self.root/"out.xlsx"
        out=analyze({**self.base,"additional_metrics":["Quantity","Expenses"],"rank_limit":1,"export_path":str(path)})
        self.assertEqual(out["total"],"210")
        extra=out["additional_measures"]
        self.assertEqual({x["metric"]:x["value"] for x in extra["totals"]},{"Quantity":"21","Expenses":"40"})
        self.assertEqual({x["metric"]:x["value"] for x in extra["groups"]},{"Quantity":"13","Expenses":"24"})
        for part in extra["partitions"]:
            self.assertEqual(Fraction(part["shown"])+Fraction(part["omitted"]),Fraction(part["total"]))
            self.assertEqual(part["groups_omitted"],1)
        periods={x["metric"]:x for x in extra["comparisons"] if x["period"]=="MoM" and x["dimension"] is None}
        self.assertEqual((periods["Quantity"]["current"],periods["Quantity"]["previous"]),("15","6"))
        self.assertEqual((periods["Expenses"]["current"],periods["Expenses"]["previous"]),("22","18"))
        self.assertEqual(sum(Fraction(x["value"]) for x in extra["series"] if x["metric"]=="Quantity"),21)
        book=load_workbook(path,read_only=True)
        self.addCleanup(book.close)
        self.assertIn("Additional measures",book.sheetnames)
        self.assertIn("Measure groups",book.sheetnames)
        self.assertIn("Measure periods",book.sheetnames)
        self.assertTrue(out["verified"])

    def test_nonadditive_duplicate_and_wrong_units_fail(self):
        for names in (["Sales"],["Quantity","qty","Quantity"],["Target"],["Product"],["Date"],["unknown"]):
            with self.subTest(names=names), self.assertRaises(ValueError):
                analyze({**self.base,"additional_metrics":names})
        self.file.write_text(self.file.read_text().replace("90,9,13,EUR,EA","90,9,13,EUR,BOX"),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"Mixed or missing unit"):
            analyze({**self.base,"additional_metrics":["Quantity"]})

    def test_conversational_measures_and_live_workspace(self):
        query='Analyze sales and [Expenses] and quantity by product where [Region] = "East"'
        plan=plan_fields(query,"analytics")
        self.assertEqual([x["label"] for x in plan["measures"]],["Expenses","quantity"])
        self.assertEqual(plan_fields("Forecast sales and expenses for the next six months","forecast")["measures"],
                         [{"label":"expenses","exact":False}])
        app=Application(self.root/"state")
        try:
            result=app.dispatch("workspace.run",{"source":str(self.file),"mode":"deterministic","prompt":query})
            self.assertEqual(result["analytics"]["total"],"210")
            self.assertEqual(result["resolved"]["additional_metrics"],["Expenses","Quantity"])
            self.assertEqual({x["metric"]:x["value"] for x in result["analytics"]["additional_measures"]["totals"]},
                             {"Expenses":"40","Quantity":"21"})
        finally:
            app.shutdown()
