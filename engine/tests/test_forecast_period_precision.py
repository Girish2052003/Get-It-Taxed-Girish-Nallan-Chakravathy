"""Chronological forecasts must respect the intervals actually supplied."""
from calendar import monthrange
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from getittaxed.analytics import analyze
from getittaxed.forecast import forecast
from getittaxed.forecast_evidence import receipt


class ForecastPeriodPrecision(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "dispatch.csv"
        self.output = self.path.with_suffix(".xlsx")

    def source(self, labels, heading="Date"):
        self.path.write_text(f"{heading},Packages\n" + "".join(f"{key},1\n" for key in labels), encoding="utf-8")
        return {"source": str(self.path), "metric": "Packages", "date_column": heading}

    def denied(self, **params):
        value = forecast(dict(params, model="naive", horizon=2, export_path=str(self.output)))
        self.assertEqual(value["status"], "insufficient_evidence", value["summary"])
        self.assertEqual(value["predictions"], [])
        self.assertFalse(self.output.exists())

    def checked(self, **params):
        value = forecast(dict(model="naive", horizon=2) | params)
        self.assertEqual(value["status"], "ok", value["summary"])
        self.assertEqual(value["receipt_sha256"], receipt(value))
        return value

    def test_equal_spacing_does_not_turn_partial_month_samples_into_period_totals(self):
        for step, claimed in ((3, "quarterly"), (6, "half_yearly"), (12, "yearly")):
            with self.subTest(step=step):
                labels = [f"{1899+i//12}-{1+i%12:02d}" for i in range(0, 96*step, step)]
                direct = {"series": [{"date": key, "value": "1"} for key in labels]}
                source = self.source(labels)
                profile = analyze(dict(source, frequency="auto"))["temporal_profile"]
                self.assertEqual(profile["recommended_frequency"], "monthly")
                self.assertEqual(profile["missing_source_periods"], 95 * (step-1))
                for inputs in (source, direct):
                    self.denied(**inputs)
                    self.denied(**inputs, frequency=claimed)
                    self.denied(**inputs, frequencies=["monthly", claimed])
                self.denied(**self.source((key + "-01" for key in labels), "Month"), frequency=claimed)

    def test_every_month_counts_and_boundary_months_still_use_separate_leads(self):
        labels = [f"{2000+i//12}-{1+i%12:02d}" for i in range(1, 145)]
        for inputs in (self.source(labels), {"series": [{"date": key, "value": "1"} for key in labels]}):
            out = self.checked(**inputs, frequencies=["quarterly"])
            self.assertEqual(out["observed"][0]["date"], "2000-04-01")
            self.assertEqual(out["observed"][-1]["date"], "2011-10-01")
            self.assertEqual([p["value"] for p in out["observed"]], ["3"] * 47)
            self.assertEqual(out["predictions"][0]["date"], "2012-04-01")
            self.assertEqual(out["backtest"]["lead"], 2)

    def test_mixed_whole_years_and_months_require_complete_years_of_monthly_history(self):
        years = [str(year) for year in range(1970, 1996)]
        months = [f"1996-{m:02d}" for m in range(1, 13)]
        for flags in ({"frequency": "yearly"}, {"frequencies": ["yearly"]}):
            self.denied(**self.source(years + months[:5] + months[6:]), **flags)
            out = self.checked(**self.source(years + months), **flags)
            self.assertEqual(out["observed"][-1], {"date": "1996-01-01", "value": "12"})

    def test_group_gap_cannot_be_filled_by_another_route_or_hidden_in_quarterly_totals(self):
        labels = [f"{1990+i//12}-{1+i%12:02d}" for i in range(120)]
        for missing in (117, None):
            self.path.write_text("Date,Route,Packages\n" + "".join(
                f"{key},{route},1\n" for i, key in enumerate(labels)
                for route in ("North", "South") if route == "North" or i != missing), encoding="utf-8")
            source = dict(source=str(self.path), metric="Packages", dimension="Route")
            direct = dict(series=[{"date": key, "value": str(1 if i == missing else 2)}
                                  for i, key in enumerate(labels)],
                          group_series=[dict(group=route, dimension="Route", series=[
                              {"date": key, "value": "1"} for i, key in enumerate(labels)
                              if route == "North" or i != missing]) for route in ("North", "South")])
            for args in (dict(source, frequency="quarterly"), dict(source, frequencies=["quarterly"]),
                         dict(direct, frequencies=["quarterly"])):
                out = self.checked(**args)
                groups = {r["group"]: r for r in out["groups"]}
                self.assertEqual(groups["North"]["predictions"][0]["value"], "3")
                if missing is None:
                    self.assertEqual(groups["South"]["status"], "ok")
                    self.assertEqual(out["bottom_up"][0]["predictions"][0]["value"], "6")
                else:
                    self.assertEqual(groups["South"]["status"], "insufficient_evidence")
                    self.assertFalse(groups["South"]["predictions"])
                    self.assertEqual(out["bottom_up"][0]["status"], "partial")
                    self.assertFalse(out["bottom_up"][0]["predictions"])

    def test_missing_open_day_in_mixed_period_and_event_data_is_not_zero(self):
        months = [f"{2020+i//12}-{1+i%12:02d}" for i in range(49)]
        closures = ["2024-02-13"]
        days = [date(2024, 2, i) for i in range(1, monthrange(2024, 2)[1]+1)]
        labels = [d.isoformat() for d in days if d.weekday() < 5 and d.isoformat() not in closures]
        for flags in ({"frequency": "monthly"}, {"frequencies": ["monthly"]}):
            options = dict(working_days=[1, 2, 3, 4, 5], holidays=closures, **flags)
            self.denied(**self.source(months + labels[:-1]), **options)
            out = self.checked(**self.source(months + labels), **options)
            self.assertEqual(out["observed"][-1], {"date": "2024-02-01", "value": str(len(labels))})

    def test_phase_shifted_periods_cannot_fill_civil_days_but_can_fill_aligned_custom_days(self):
        first = datetime.fromisoformat("2024-02-01T00:30:00+05:45")
        series = [{"date": (first + timedelta(hours=i)).isoformat(), "value": "0.25"} for i in range(24*40)]
        edges = [(first + timedelta(days=i)).isoformat() for i in range(43)]
        out = self.checked(series=series, frequency="hourly", frequencies=["hourly", "daily", "custom"],
                           resolution_horizons={"hourly": 48}, custom_boundaries=edges)
        report = out["multiresolution"]
        self.assertEqual([r["frequency"] for r in report["results"]], ["hourly", "custom"])
        self.assertEqual([r["frequency"] for r in report["skipped"]], ["daily"])
        self.assertEqual(report["reconciliation"][0]["status"], "ok")
        for index, row in enumerate(report["reconciliation"][0]["predictions"]):
            self.assertEqual(row["first"], edges[40 + index])
            self.assertEqual(row["parts"], 24)
            self.assertEqual(Fraction(row["value"]), 6)
        self.denied(series=series, frequency="hourly", frequencies=["daily"])
