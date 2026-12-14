"""Independent lead-population and model-choice checks."""
from decimal import Decimal as D
from fractions import Fraction
from unittest import TestCase
from unittest.mock import patch

from getittaxed.forecast import forecast
from getittaxed.forecast_models import MODELS, naive
from getittaxed.forecast_selection import evaluate
from getittaxed.forecast_evidence import receipt


def monthly(n):
    return [{"date": f"{2010+i//12:04}-{i%12+1:02}-01", "value": str(i+1)} for i in range(n)]


class HorizonSelectionTests(TestCase):
    def test_calendar_embargo_and_exact_pair_population(self):
        observed = monthly(40)
        calls = []
        def estimate(origin, count):
            calls.append((origin, count))
            return [D(observed[origin-1]["value"])] * count
        answer = evaluate(observed, 10, 20, 1, 4, estimate, lambda: None)
        self.assertEqual([x["lead"] for x in answer["by_lead"]], [2,3,4,5])
        self.assertEqual([x["windows"] for x in answer["by_lead"]], [9,8,7,6])
        self.assertEqual(answer["origins"], 9)
        self.assertEqual(answer["absolute_loss"], sum(k*n for k,n in zip([2,3,4,5],[9,8,7,6])))
        self.assertEqual(answer["squared_loss"], sum(k*k*n for k,n in zip([2,3,4,5],[9,8,7,6])))
        self.assertEqual(calls, [(i, min(4, 19-i)+1) for i in range(10,19)])
        self.assertEqual(answer["first_target"], observed[11]["date"])
        self.assertEqual(answer["last_target"], observed[19]["date"])

    def test_horizon_selection_can_choose_a_better_longer_range_model(self):
        short = lambda y, h, cfg: [y[-1]+1] + [y[-1]+1000]*(h-1)
        long = lambda y, h, cfg: [y[-1]+i+2 for i in range(h)]
        with patch.dict(MODELS, {"naive": (naive, 1, "baseline"),
                                 "short_probe": (short, 2, "short test"),
                                 "long_probe": (long, 2, "long test")}, clear=True):
            opts = {"series": monthly(60), "horizon": 6, "frequency": "monthly",
                    "selection_windows": 12, "calibration_windows": 12, "backtest_windows": 6,
                    "learning_enabled": False}
            one = forecast({**opts, "forecast_selection_leads": 1})
            many = forecast({**opts, "forecast_selection_leads": 6})
            self.assertEqual(one["model"], "short_probe")
            self.assertEqual(many["model"], "long_probe")
            self.assertEqual(many["settings"]["selection_leads"], 6)
            self.assertEqual(len({t["selection_population_sha256"] for t in many["trials"]}), 1)
            self.assertTrue(all(t["windows"] == sum(range(7,13)) for t in many["trials"]))
            self.assertEqual(many["receipt_sha256"], receipt(many))
            modified = monthly(60)
            modified[-1]["value"] = "99999"
            later = forecast({**opts, "series": modified, "forecast_selection_leads": 6})
            self.assertEqual(later["trials"], many["trials"])
            self.assertEqual(later["members"], many["members"])

    def test_auto_and_explicit_capping_are_reported(self):
        result = forecast({"series": monthly(60), "horizon": 50, "model": "naive",
                           "forecast_selection_leads": 256, "selection_windows": 4,
                           "learning_enabled": False})
        self.assertEqual(result["status"], "ok", result["summary"])
        self.assertEqual(result["settings"]["selection_leads"], 4)
        self.assertEqual(result["trials"][0]["windows"], 10)
        self.assertEqual([row["windows"] for row in result["trials"][0]["by_lead"]], [4,3,2,1])
        self.assertTrue(any("Selection" in warning and "lead" in warning for warning in result["warnings"]))
        invalid = forecast({"series": monthly(60), "forecast_selection_leads": True})
        self.assertEqual(invalid["status"], "invalid")
