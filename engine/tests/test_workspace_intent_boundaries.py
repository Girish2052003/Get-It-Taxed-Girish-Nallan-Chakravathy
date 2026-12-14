"""The local router and the provider must respect explicit intent limits."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from getittaxed.workspace import _route, interpret


class IntentBoundaries(TestCase):
    def test_denials_or_unsupported_exclusions_cannot_authorize_work(self):
        for phrase in ("Don't analyze this", "Don’t forecast deposits", "Do not predict",
                       "Never compare the ledgers", "Analyze all except returns",
                       "Forecast fees excluding reserves", "Do NOT show unresolved annexures"):
            for mode in ("deterministic", "hybrid", "agentic"):
                for explicit in ("ask", "analytics", "forecast"):
                    with self.subTest(phrase=phrase, mode=mode, explicit=explicit):
                        with patch("getittaxed.workspace.ProviderGateway") as gateway:
                            p = Mock()
                            result = _route(Mock(), p, mode, {"action": explicit}, phrase)
                            self.assertEqual(("help", {}, {"method": "local", "agent_attempted": False}), result)
                            p.execution.assert_not_called()
                            gateway.assert_not_called()

    def test_quoted_negative_labels_are_data_and_do_not_clear_outside_denials(self):
        self.assertEqual(("analytics", {"metric": "Not Paid"}), interpret('Analyze metric "Not Paid"'))
        self.assertEqual(("forecast", {"dimension": "Never Seen"}), interpret("Forecast by [Never Seen]"))
        self.assertEqual(("help", {}), interpret('Never analyze metric "Not Paid"'))

    def test_real_router_offers_action_definitions_without_source_metadata(self):
        profiles, app = Mock(), Mock()
        profiles.execution.return_value = {"roles": {"planner": "review"}}
        with patch("getittaxed.workspace.ProviderGateway") as gateway:
            request = gateway.return_value.request_json
            for question, answer in (("Tally usage per programme", "analytics"),
                                     ("Estimate upcoming demand", "forecast")):
                request.return_value = {"action": answer}
                actual, _, routing = _route(app, profiles, "hybrid",
                                            {"source": "/private", "metric": "Sensitive"}, question)
                self.assertEqual(actual, answer)
                self.assertTrue(routing["agent_attempted"])
                role, guide, payload, _ = request.call_args.args
                self.assertEqual(role, "planner")
                self.assertIn("observed", guide)
                self.assertIn("future", guide)
                self.assertEqual({"action": "ask", "question": question}, json.loads(payload))

    def test_refusals_never_open_the_source_or_start_a_model(self):
        from pathlib import Path
        import tempfile
        from getittaxed.service import Application

        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            app = Application(root / "state")
            try:
                source, export = root / "input.csv", root / "estimate.xlsx"
                source.write_text("Date,Amount\n2026-01-01,3\n", encoding="utf-8")
                with patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError) as remote, \
                     patch("getittaxed.workspace._execute", side_effect=AssertionError) as worker, \
                     patch("getittaxed.workspace._audit_review", side_effect=AssertionError) as review:
                    for mode in ("deterministic", "hybrid", "agentic"):
                        for phrase in ("No forecast please", "Please stop forecasting", "Avoid a forecast",
                                       "NO: show unresolved annexures", "Cancel the sales analysis",
                                       "Donʼt compare", "Refrain from forecasting", "Show sales without discount",
                                       "ＮＯ forecast", "Do n\u200bot analyze", "Skip the forecast"):
                            with self.subTest(mode=mode, phrase=phrase):
                                result = app.dispatch("workspace.run", dict(prompt=phrase, mode=mode,
                                                      source=str(source), export_path=str(export)))
                                self.assertEqual(result["action"], "help")
                                self.assertFalse(result["routing"]["agent_attempted"])
                remote.assert_not_called()
                worker.assert_not_called()
                review.assert_not_called()
                self.assertFalse(export.exists())
            finally:
                app.shutdown()

    def test_control_words_do_not_suppress_explicit_column_names(self):
        for label in ("No of units", "No", "Stop", "Cancel", "Without discount"):
            self.assertEqual(("forecast", {"dimension": label}), interpret(f"Forecast by [{label}]"))
            self.assertEqual(("analytics", {"metric": label}), interpret(f'Analyze metric "{label}"'))
