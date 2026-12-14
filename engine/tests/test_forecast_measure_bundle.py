"""Multiple independently verified forecasts, source evidence and publication."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from openpyxl import load_workbook
from getittaxed.analytics import analyze
from getittaxed.forecast import forecast, _forecast
from getittaxed.forecast_evidence import receipt
from getittaxed.forecast_measure_bundle import source_analysis
from getittaxed.service import Application


class MeasureBundle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.csv"
        self.write(72)
        self.params = {"source":str(self.source), "metric":"Sales", "additional_metrics":["Quantity","Expenses"],
                       "frequency":"monthly", "horizon":3, "model":"trend", "learning_enabled":False}

    def write(self, months):
        self.source.write_text("Month,Product,Region,Sales,Quantity,Expenses\n" + "".join(
            f"{2020+i//12:04}-{i%12+1:02},{group},East,{100+2*i+j},{1+i+j},{40+3*i+j}\n"
            for i in range(months) for j,group in enumerate(("A","B"))),encoding="utf-8")

    def test_independent_group_forecasts_units_and_workbook(self):
        destination=self.root/"combined.xlsx"
        out=forecast({**self.params,"dimension":"Product","export_path":str(destination)})
        self.assertEqual(out["status"],"ok",out["summary"])
        bundle=out["measure_forecasts"]
        self.assertEqual(bundle["status"],"complete",bundle)
        self.assertEqual(bundle["successful"],3)
        self.assertEqual(out["receipt_sha256"],receipt(out))
        self.assertEqual(out["predictions"][0]["value"],str(201+4*72))
        for entry, expected in zip(bundle["results"],(3+2*72,81+6*72),strict=True):
            report=entry["report"]
            self.assertEqual(report["predictions"][0]["value"],str(expected))
            self.assertEqual(report["receipt_sha256"],receipt(report))
            self.assertEqual(report["verification"]["common_population_sha256"],bundle["population_sha256"])
            self.assertFalse(report["verification"]["forecast_is_audit_evidence"])
            self.assertEqual(len(report["groups"]),2)
            self.assertEqual(report["bottom_up"][0]["predictions"][0]["difference_from_direct"],"0")
            self.assertEqual([x["date"] for x in report["predictions"]],[x["date"] for x in out["predictions"]])
        book=load_workbook(destination,read_only=True)
        self.addCleanup(book.close)
        self.assertIn("Measure forecast status",book.sheetnames)
        self.assertIn("M1 Forecast",book.sheetnames)
        self.assertIn("M2 Forecast",book.sheetnames)
        self.assertEqual(list(book["M1 Forecast"].values)[1][1],str(3+2*72))

    def test_calendar_resolutions_reuse_the_same_measure_population(self):
        out=forecast({**self.params,"additional_metrics":["Quantity"],"frequencies":["monthly","quarterly"],
                      "resolution_horizons":{"monthly":6,"quarterly":2},"multiresolution":True})
        self.assertEqual(out["status"],"ok",out["summary"])
        child=out["measure_forecasts"]["results"][0]["report"]
        self.assertEqual(child["status"],"ok",child["summary"])
        self.assertEqual([r["frequency"] for r in child["multiresolution"]["results"]],["monthly","quarterly"])
        for r in child["multiresolution"]["results"]:
            self.assertEqual(r["receipt_sha256"],receipt(r))
        self.assertEqual(child["multiresolution"]["results"][0]["predictions"][0]["value"],str(3+2*72))
        self.assertEqual(Fraction(child["multiresolution"]["results"][1]["predictions"][0]["value"]),
                         sum(Fraction(3+2*i) for i in range(72,75)))

    def test_tampering_and_source_free_additional_names_fail_closed(self):
        analysis=analyze({**self.params,"action":"forecast"})
        child,_,_=source_analysis(analysis,"Quantity")
        self.assertEqual(Fraction(child["total"]),sum(Fraction(row["value"]) for row in child["series"]))
        bad=deepcopy(analysis)
        values=bad["additional_measures"]["forecast_basis"]["Quantity"]
        key=next(iter(values))
        values[key]="999"
        out=_forecast(self.params,bad)
        self.assertEqual(out["status"],"failed")
        self.assertFalse(out["predictions"])
        out=forecast({"series":[{"date":"2025-01-01","value":"1"}],"additional_metrics":["Quantity"]})
        self.assertEqual(out["status"],"invalid")

    def test_unit_specific_limits_are_not_applied_to_another_measure(self):
        out=forecast({**self.params,"scenario_pct":"20","max_mae":"1"})
        self.assertEqual(out["status"],"ok",out["summary"])
        for entry in out["measure_forecasts"]["results"]:
            report=entry["report"]
            self.assertNotIn("max_mae",report["settings"])
            self.assertEqual(report["scenario"],[])
            self.assertNotIn("scenario_pct",report["decisions"])

    def test_live_request_and_previous_outcome_scope(self):
        app=Application(self.root/"state")
        try:
            request={"source":str(self.source),"mode":"deterministic","model":"trend",
                     "prompt":"Forecast sales and quantity for the next six months"}
            response=app.dispatch("workspace.run",request)
            self.assertEqual(response["resolved"]["additional_metrics"],["Quantity"])
            child=response["forecast"]["measure_forecasts"]["results"][0]["report"]
            self.assertEqual(child["status"],"ok",child["summary"])
            self.assertEqual(len(child["predictions"]),6)
            self.assertNotIn("forecast_basis",response["analytics"]["additional_measures"])
        finally:
            app.shutdown()
        first=forecast({**self.params,"additional_metrics":["Quantity"],"learning_enabled":True})
        self.write(74)
        later=forecast({**self.params,"additional_metrics":["Quantity"],"learning_enabled":True,"previous_forecast":first})
        self.assertEqual(later["status"],"ok",later["summary"])
        child=later["measure_forecasts"]["results"][0]["report"]
        self.assertEqual(child["outcome"]["windows"],2)
        self.assertEqual(child["outcome"]["mae"],"0")

    def test_each_measure_and_resolution_has_its_own_frozen_scenario(self):
        from unittest.mock import patch
        app=Application(self.root/"state")
        try:
            request={**self.params,"mode":"deterministic","action":"forecast","company":"A","workspace_id":"W",
                     "additional_metrics":["Quantity"],"frequencies":["monthly","quarterly"],
                     "resolution_horizons":{"monthly":6,"quarterly":2},"multiresolution":True}
            result=app.dispatch("workspace.run",request)
            self.assertEqual(result["forecast"]["status"],"ok",result["message"])
            choices=result["scenario_preview"]["options"]
            self.assertEqual({(row["metric"],row["frequency"]) for row in choices},
                             {("Sales","monthly"),("Sales","quarterly"),("Quantity","monthly"),("Quantity","quarterly")})
            root=result["forecast"]
            child=root["measure_forecasts"]["results"][0]["report"]
            reports=[root,child,*(r for r in root["multiresolution"]["results"] if r["frequency"]!="monthly"),
                     *(r for r in child["multiresolution"]["results"] if r["frequency"]!="monthly")]
            by_receipt={r["receipt_sha256"]:r for r in reports}
            original=deepcopy(result)
            with patch("getittaxed.workspace._execute",side_effect=AssertionError("unexpected recomputation")):
                for choice in choices:
                    args={"mode":"deterministic","company":"A","workspace_id":"W",
                          "receipt_sha256":choice["receipt_sha256"],"scenario_pct":"25"}
                    preview=app.dispatch("workspace.scenario.preview",args)
                    report=by_receipt[choice["receipt_sha256"]]
                    self.assertEqual((preview["metric"],preview["frequency"]),(report["metric"],report["frequency"]))
                    self.assertEqual(Fraction(preview["first"]["value"]),Fraction(report["predictions"][0]["value"])*Fraction(5,4))
                    self.assertFalse(preview["forecast_is_audit_evidence"])
                    with self.assertRaises(ValueError):
                        app.dispatch("workspace.scenario.preview",{**args,"company":"Other"})
            self.assertEqual(result,original)
            app.dispatch("workspace.run",{"mode":"deterministic","prompt":"help"})
            with self.assertRaises(ValueError):
                app.dispatch("workspace.scenario.preview",args)
        finally:
            app.shutdown()

    def test_independent_explicit_measure_choices_and_scope(self):
        choices={"Quantity":{"model":"trend","frequencies":["quarterly"],"horizon":2,
                             "confidence":"0.8","scenario_pct":"25","risk_threshold":"100"},
                 "Expenses":{"model":"trend","horizon":4,"max_mae":"0"}}
        result=forecast({**self.params,"measure_forecast_options":choices})
        self.assertEqual(result["status"],"ok",result["summary"])
        self.assertEqual(result["frequency"],"monthly")
        self.assertEqual(len(result["predictions"]),3)
        by_name={r["metric"]:r for r in result["measure_forecasts"]["results"]}
        quantity=by_name["Quantity"]["report"]
        self.assertEqual(quantity["status"],"ok",quantity["summary"])
        self.assertEqual(quantity["frequency"],"quarterly")
        self.assertEqual(len(quantity["predictions"]),2)
        self.assertEqual(quantity["settings"]["confidence"],"0.8")
        self.assertEqual(Fraction(quantity["scenario"][0]["value"]),Fraction(quantity["predictions"][0]["value"])*Fraction(5,4))
        self.assertEqual(quantity["decisions"]["threshold"]["threshold"],"100")
        self.assertEqual(by_name["Quantity"]["requested_options"],choices["Quantity"])
        expenses=by_name["Expenses"]["report"]
        self.assertEqual(expenses["status"],"ok",expenses["summary"])
        self.assertEqual(len(expenses["predictions"]),4)
        self.assertEqual(expenses["settings"]["max_mae"],"0")
        self.assertFalse(expenses["scenario"])
        self.assertEqual(result["receipt_sha256"],receipt(result))
        self.assertNotEqual(quantity["scope_sha256"],result["scope_sha256"])

    def test_invalid_measure_choices_are_rejected_before_publication(self):
        for choices in ({"Sales":{"model":"trend"}},{"Unknown":{"horizon":1}},
                        {"Quantity":{"source":"/other"}},{"Quantity":{"horizon":True}},
                        {"Quantity":{"frequencies":["weekly","week"]}},
                        {"Quantity":{"frequencies":["monthly"],"resolution_horizons":{"weekly":4}}},
                        {"Quantity":{"scenario_pct":"-101"}},
                        {"Quantity":{"model":"unknown"}},[]):
            with self.subTest(choices=choices):
                result=forecast({**self.params,"measure_forecast_options":choices})
                self.assertEqual(result["status"],"invalid",result["summary"])
                self.assertFalse(result["predictions"])

    def test_unavailable_primary_does_not_replace_it_with_another_measure(self):
        self.source.write_text("Month,Sales,Quantity\n"+"".join(
            f"{2020+i//12:04}-{i%12+1:02},100,{4 if i%3==0 else 0}\n"
            for i in range(72)),encoding="utf-8")
        out=forecast({**self.params,"additional_metrics":["Quantity"],"model":"croston"})
        self.assertNotEqual(out["status"],"ok")
        self.assertFalse(out["predictions"])
        self.assertEqual(out["measure_forecasts"]["status"],"partial")
        self.assertEqual(out["measure_forecasts"]["results"][0]["status"],"ok")
