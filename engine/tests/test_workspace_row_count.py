"""Constrain physical row counts to explicit, unambiguous workspace requests."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.service import Application
from getittaxed.workspace import interpret


class WorkspaceRowCountTests(unittest.TestCase):
    def test_explicit_grammar_preserves_grouping_spelling_and_forecast_unit(self):
        for question in ("Count rows", "How many rows?", "Count of rows", "Show the row count"):
            self.assertEqual(interpret(question), ("analytics", {"metric": "Count of rows"}))
        self.assertEqual(interpret("Forecast row count by [Route A] for the next six months"),
                         ("forecast", {"metric": "Count of rows", "dimension": "Route A",
                                       "horizon": 6, "frequency": "monthly"}))
        self.assertEqual(interpret("Forecast the next 100 years", metric="Count of rows"),
                         ("forecast", {"metric": "Count of rows", "horizon": 100, "frequency": "yearly"}))
        self.assertEqual(interpret('Analyze metric "Visitor Count"'), ("analytics", {"metric": "Visitor Count"}))

    def test_conflicts_and_unbound_qualifiers_fail_before_model_routing(self):
        with tempfile.TemporaryDirectory() as temp:
            app = Application(temp)
            try:
                with patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError), \
                     patch("getittaxed.workspace._execute", side_effect=AssertionError):
                    for request in (
                        {"prompt": "Count rows by [Area]", "dimension": "Region"},
                        {"prompt": "Count rows", "metric": "Amount"},
                        {"prompt": "Forecast planned sales", "metric": "Count of rows"},
                        {"prompt": "Count distinct items"}, {"prompt": "Count rows where amount is positive"},
                        {"prompt": "Count rows excluding returns"}, {"prompt": "Count rows in 2024"},
                        {"prompt": "Forecast row count metric [Amount] for six months"},
                        {"prompt": "Forecast metric [Count of rows] for a selected customer"},
                        {"prompt": "Count rows by [Area] after 2024-01-01"},
                        {"prompt": "Count rows", "action": "forecast"},
                    ):
                        with self.subTest(request=request), self.assertRaisesRegex(ValueError, "count|Count"):
                            app.dispatch("workspace.run", {**request, "mode": "agentic"})
            finally:
                app.shutdown()

    def test_real_count_filter_and_forecast_without_an_amount_column(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "observations.csv"
            source.write_text("Date,Team\n" + "".join(f"2024-04-{day:02d},{team}\n"
                              for day in range(1, 31) for team in ("Alpha", "Alpha", "Beta")), encoding="utf-8")
            app = Application(Path(folder) / "app")
            try:
                query = {"source": str(source), "mode": "deterministic", "filters": {"Team": "Alpha"}}
                with patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError):
                    result = app.dispatch("workspace.run", {**query, "prompt": "Count rows by [Team]"})
                    self.assertEqual(result["analytics"]["total"], "60")
                    self.assertEqual(result["analytics"]["metric_type"], "physical_row_count")
                    result = app.dispatch("workspace.run", {**query, "prompt": "Forecast row count next 7 days"})
                    self.assertEqual(result["forecast"]["settings"]["minimum"], "0")
                    self.assertEqual(len(result["forecast"]["predictions"]), 7)
                    self.assertEqual(result["forecast"]["predictions"][0]["date"], "2024-05-01")
            finally:
                app.shutdown()

    def test_quantity_question_keeps_explicit_measure_and_operation(self):
        from getittaxed.workspace import _route
        for phrase in ("How many units might follow?", "What number of pieces will be needed?"):
            for action in ("forecast", "analytics"):
                chosen, edits, info = _route(None, None, "deterministic",
                                             {"action": action, "metric": "Produced volume"}, phrase)
                self.assertEqual(chosen, action)
                self.assertEqual(edits, {})
                self.assertFalse(info["agent_attempted"])
        for phrase in ("How many data rows?", "Number of physical rows",
                       "How many distinct parts?", "How many records where output is positive?"):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                interpret(phrase, metric="Produced volume")
