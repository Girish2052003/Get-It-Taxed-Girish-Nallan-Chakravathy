"""Forecast cadence and elapsed duration are independent."""

import unittest
from getittaxed.workspace import interpret


class PeriodQuestions(unittest.TestCase):
    def test_examples(self):
        for phrase, freq, count in [
            ("Daily sales for the next 90 days", "daily", 90),
            ("Weekly collections for the next 26 weeks", "weekly", 26),
            ("Monthly expenses for the next five years", "monthly", 60),
            ("Hourly usage for the next 3 days", "hourly", 72),
            ("Minute-wise throughput for the next 2 hours", "minutely", 120),
            ("Half-yearly revenue for the next 3 years", "half_yearly", 6),
            ("The next four financial years", "financial_year", 4),
            ("The next 19 fortnights", "fortnightly", 19),
            ("By [Store] quarterly for two years", "quarterly", 8),
            ("Yearly sales for 120 months", "yearly", 10),
            ("Row count for the next 2 hours", "hourly", 2),
            ("Activity for the next 100 years", "yearly", 100),
        ]:
            with self.subTest(phrase=phrase):
                action, edits = interpret("Forecast " + phrase)
                self.assertEqual("forecast", action)
                self.assertEqual(freq, edits["frequency"])
                self.assertEqual(count, edits["horizon"])

    def test_explicit_cadence_rolling_window_and_number_of_periods(self):
        for phrase, target in [
            (
                "Forecast every 15 minutes for the next two hours",
                {
                    "frequency": "custom",
                    "interval_size": 15,
                    "interval_unit": "minute",
                    "custom_boundaries": [],
                    "horizon": 8,
                },
            ),
            (
                "Forecast sales every two weeks for the next 26 periods",
                {
                    "frequency": "custom",
                    "interval_size": 2,
                    "interval_unit": "week",
                    "custom_boundaries": [],
                    "horizon": 26,
                },
            ),
            (
                "Predict rolling 7-day totals daily for the next four weeks",
                {"frequency": "rolling", "rolling_days": 7, "horizon": 28},
            ),
            (
                "Forecast expenses monthly for the next 60 periods",
                {"frequency": "monthly", "horizon": 60},
            ),
        ]:
            with self.subTest(phrase=phrase):
                self.assertEqual(interpret(phrase), ("forecast", target))
        for phrase in (
            "Forecast every 3 hours for 7 hours",
            "Forecast rolling 5 months",
            "Forecast every 0 months",
            "Forecast daily for 4 periods and for 5 days",
        ):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                interpret(phrase)

    def test_multi_and_scope(self):
        action, edits = interpret(
            "Forecast daily and weekly for the next 28 days by [Monthly quotes]"
        )
        self.assertEqual(action, "forecast")
        self.assertEqual(edits["dimension"], "Monthly quotes")
        self.assertEqual(edits["frequencies"], ["daily", "weekly"])
        self.assertEqual(edits["resolution_horizons"], {"daily": 28, "weekly": 4})
        self.assertEqual(edits["horizon"], 28)

    def test_impossible_exact_duration_never_rounded(self):
        for phrase in (
            "Forecast weekly for 8 days",
            "Forecast daily for one month",
            "Forecast hourly for 0 hours",
            "Forecast monthly for 3 months for 4 months",
        ):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                interpret(phrase)


class CapturedPreferences(unittest.TestCase):
    def test_running_forecast_keeps_calendar_and_application_rejects_privilege_edits(
        self,
    ):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from getittaxed.service import Application
        from getittaxed import workspace

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "observations.csv"
            source.write_text(
                "Date,Units\n"
                + "".join(f"2024-05-{day:02d},{day}\n" for day in range(1, 32)),
                encoding="utf-8",
            )
            service = Application(Path(folder) / "app")
            arrived, resume = Event(), Event()
            execute = workspace._execute

            def pause(app, payload, deadline, cancel):
                arrived.set()
                if not resume.wait(20):
                    raise AssertionError("Profile update did not finish")
                return execute(app, payload, deadline, cancel)

            params = {"mode": "deterministic"}
            run = {
                **params,
                "action": "forecast",
                "source": str(source),
                "metric": "Units",
                "date_column": "Date",
            }

            def save(**fields):
                return service.dispatch("workspace.save", {**params, "values": fields})

            try:
                save(horizon=3, frequency="daily")
                with (
                    ThreadPoolExecutor(max_workers=1) as pool,
                    patch.object(workspace, "_execute", pause),
                ):
                    future = pool.submit(service.dispatch, "workspace.run", run)
                    try:
                        self.assertTrue(arrived.wait(10))
                        changed = save(horizon=9, theme="dark")
                        self.assertEqual(changed["effective"]["horizon"], 9)
                        for edits in [
                            dict(horizon=20, default_mode="agentic"),
                            dict(remember_history=True),
                            dict(run_timeout_seconds=1),
                        ]:
                            with self.assertRaises(ValueError):
                                save(**edits)
                        with self.assertRaises(ValueError):
                            service.dispatch(
                                "workspace.reset", {**params, "all_modes": True}
                            )
                    finally:
                        resume.set()
                    first = future.result(timeout=90)
                second = service.dispatch("workspace.run", run)
                for observed, n in ((first, 3), (second, 9)):
                    self.assertEqual(observed["resolved"]["frequency"], "daily")
                    self.assertEqual(observed["resolved"]["horizon"], n)
                    self.assertEqual(len(observed["forecast"]["predictions"]), n)
                    self.assertFalse(observed["routing"]["agent_attempted"])
                self.assertEqual(
                    service.dispatch("workspace.settings", params)["effective"][
                        "theme"
                    ],
                    "dark",
                )
            finally:
                service.shutdown()
