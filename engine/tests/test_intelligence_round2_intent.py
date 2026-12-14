"""Source-bound conversational names, multi-dimensional results and mode isolation."""
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from getittaxed.analytics import analyze
from getittaxed.workspace import interpret
from getittaxed.workspace_task_fields import plan_fields


class TaskFieldTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.csv"
        self.source.write_text("Date,Item Code,Customer ID,Region,Sales Amount,Expenses\n"
                               "2025-01-03,P1,C1,East,100,20\n"
                               "2025-02-03,P1,C2,West,120,40\n"
                               "2025-02-07,P2,C1,East,50,5\n", encoding="utf-8")

    def test_exact_or_semantic_names_and_distinct_dimensions(self):
        plan = plan_fields("Compare sales by product and customer", "analytics")
        self.assertEqual(plan["focus"], "comparison")
        self.assertEqual([x["label"] for x in plan["dimensions"]], ["product", "customer"])
        result = analyze({"source": str(self.source), "_intent_fields": plan})
        self.assertEqual(result["metric"], "Sales Amount")
        self.assertEqual(result["selected_dimensions"], ["Item Code", "Customer ID"])
        self.assertEqual({row["dimension"] for row in result["rows"]}, {"Item Code", "Customer ID"})
        self.assertEqual(result["total"], "270")
        self.assertEqual(result["field_binding"]["focus"], "comparison")
        expenses = analyze({"source": str(self.source),
                            "_intent_fields": plan_fields("Analyze expenses by region", "analytics")})
        self.assertEqual(expenses["total"], "65")
        self.assertEqual(expenses["selected_dimensions"], ["Region"])
        direct = analyze({"source": str(self.source), "metric": "Expenses", "dimensions": ["Item Code", "Region"]})
        self.assertEqual(direct["selected_dimensions"], ["Item Code", "Region"])
        self.assertEqual(direct["total"], "65")

    def test_calendar_and_labels_remain_independent(self):
        plan = plan_fields('Forecast daily and weekly for the next 28 days by [Monthly quotes]', "forecast")
        self.assertNotIn("metric", plan)
        self.assertEqual(plan["dimensions"], [{"label": "Monthly quotes", "exact": True}])
        self.assertEqual(plan_fields("Forecast expenses monthly for the next 60 periods", "forecast")["metric"],
                         {"label": "expenses", "exact": False})
        self.assertEqual(plan_fields("Analyze and forecast sales by product for the next 6 months", "forecast")["metric"]["label"], "sales")
        self.assertEqual(interpret('Analyze metric "Forecast Amount"'), ("analytics", {"metric": "Forecast Amount"}))

    def test_no_silent_fallback_or_scope_change(self):
        for question in ("Analyze imaginary by region", "Compare sales by unknown",
                         "Compare sales by product and item"):
            plan = plan_fields(question, "analytics")
            with self.subTest(question=question), self.assertRaises(ValueError):
                analyze({"source": str(self.source), "_intent_fields": plan})
        for question in ("Compare sales by product where amount is positive",
                         "Forecast expenses and forecast sales", "Analyze sales in 2024"):
            with self.assertRaises(ValueError):
                plan_fields(question, "forecast" if question.startswith("Forecast") else "analytics")
        plan = plan_fields("Compare sales by customer", "analytics")
        with self.assertRaisesRegex(ValueError, "filter"):
            analyze({"source": str(self.source), "dimension": "Item Code",
                     "filters": {"Item Code": "P1"}, "_intent_fields": plan})

    def test_real_private_workspace_binds_and_keeps_context_without_provider(self):
        from getittaxed.service import Application
        app = Application(self.root / "private")
        try:
            for mode in ("deterministic", "hybrid"):
                with patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError("unexpected provider")):
                    response = app.dispatch("workspace.run", {"source": str(self.source), "mode": mode,
                                            "prompt": "Compare sales by product and customer"})
                    self.assertTrue(response["analytics"]["verified"])
                    self.assertEqual(response["resolved"]["dimensions"], ["Item Code", "Customer ID"])
                    self.assertEqual(response["resolved"]["metric"], "Sales Amount")
                    self.assertEqual(response["presentation"]["primary"], "comparison")
                    self.assertFalse(response["routing"]["agent_attempted"])
        finally:
            app.shutdown()

    def test_source_metric_ambiguity_is_not_resolved_by_file_order(self):
        extra = self.root / "extra.csv"
        extra.write_text("Date,Amount\n2025-01-03,900\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            analyze({"source": str(self.root), "_intent_fields": plan_fields("Analyze sales", "analytics")})
