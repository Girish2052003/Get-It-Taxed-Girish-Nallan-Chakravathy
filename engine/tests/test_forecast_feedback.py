"""Private protocol regressions for opt-in outcome comparison after a restart."""
from pathlib import Path
import tempfile
import unittest

from scripts.universal_acceptance import configure, host


class ForecastFeedbackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "loads.csv"
        self.state = self.root / "state"
        self.populate(24)
        self.query = dict(mode="deterministic", source=str(self.source), action="ask", metric="Load",
                          prompt="Forecast the next 6 months by [Service team]")

    def populate(self, months):
        rows = ["Date,Load,Service team"]
        for n in range(months):
            stamp = f"{2020+n//12}-{1+n%12:02}-01"
            rows.extend([f"{stamp},{n+1},First", f"{stamp},{2*(n+1)},Second"])
        self.source.write_text("\n".join(rows) + "\n", encoding="utf-8")

    def run_forecast(self, call, **edits):
        response = call("workspace.run", **{**self.query, **edits})
        self.assertEqual(response["status"], "ok", response.get("message"))
        self.assertEqual(response["action"], "forecast")
        self.assertTrue(response["analytics"]["verified"])
        self.assertFalse(response["routing"]["agent_attempted"])
        forecast = response["forecast"]
        self.assertEqual(forecast["observed"], response["analytics"]["series"])
        self.assertEqual(forecast["series_lineage"], response["analytics"]["series_lineage"])
        self.assertEqual(forecast["bottom_up"][0]["status"], "ok")
        self.assertEqual(len(forecast["groups"]), 2)
        return forecast

    def test_scoped_previous_predictions_and_no_replay_after_restart(self):
        with host(self.state) as call:
            configure(call, learning=True)
            profile = call("workspace.settings", mode="deterministic")["effective"]
            self.assertFalse(profile["track_forecasts"])
            untracked = self.run_forecast(call)
            self.assertNotIn("outcome", untracked)
            call("workspace.save", mode="deterministic",
                 values={"track_forecasts": True, "forecast_model": "naive"})
            first = self.run_forecast(call)
            self.assertNotIn("outcome", first)
            self.assertEqual(first["model"], "naive")
            self.assertEqual(first["predictions"][0]["value"], "72")
        self.populate(27)
        with host(self.state) as call:
            isolated = self.run_forecast(call, company="Other unit")
            self.assertNotIn("outcome", isolated)
            updated = self.run_forecast(call)
            self.assertEqual(updated["outcome"]["previous_sha256"], first["receipt_sha256"])
            self.assertEqual(updated["outcome"]["windows"], 3)
            self.assertEqual(updated["outcome"]["mae"], "6")
            self.assertEqual(updated["predictions"][0]["value"], "81")
            replay = self.run_forecast(call)
            self.assertEqual(replay["outcome"]["windows"], 0)
            call("workspace.reset", mode="deterministic", clear_forecasts=True)
            self.assertNotIn("outcome", self.run_forecast(call))
            call("intelligence.configure", config={"enabled": False, "auto_learn": False})
            disabled = self.run_forecast(call)
            self.assertNotIn("outcome", disabled)
            self.assertFalse(disabled["settings"]["learning_enabled"])
            self.assertNotIn("page_hinkley", disabled["diagnostics"])
