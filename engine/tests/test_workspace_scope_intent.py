"""Exact question scopes, conflict refusal and mode-independent financial checks."""
from pathlib import Path
import tempfile
import unittest

from getittaxed.analytics import analyze
from getittaxed.workspace_task_fields import plan_fields
from getittaxed.service import Application


class ScopeIntent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.csv"
        self.source.write_text("Date,Product,Region,Branch,Sales\n"
                               "2024-12-31,A,East,B,1000\n"
                               "2025-01-01,A,East,B,12\n"
                               "2025-01-02,A,West,B,999\n"
                               "2025-01-03,B,East,B,30\n"
                               "2025-01-04,C,East,B,30\n"
                               "2025-01-05,A,East,C,999\n"
                               "2025-02-01,A,East,B,1000\n", encoding="utf-8")
        self.question = ('Analyze sales by product where [Region] = "East" and [Branch] = "B" '
                         'from 2025-01-01 to 2025-01-31 top 1')

    def test_exact_filters_inclusive_dates_ranking_and_ties(self):
        plan = plan_fields(self.question, "analytics")
        data = analyze({"source":str(self.source), "_intent_fields":plan})
        self.assertEqual(data["total"], "72")
        self.assertEqual(data["lines"], 3)
        self.assertEqual({x["group"] for x in data["rows"]}, {"B","C"})
        self.assertEqual(data["ranking"][0]["omitted_total"], "12")
        self.assertEqual(data["policy"]["filters"], {"Region":"East","Branch":"B"})
        scope = data["field_binding"]["question_scope"]
        self.assertEqual(scope["start"],"2025-01-01")
        self.assertEqual(scope["rank_limit"],1)
        self.assertTrue(scope["include_ties"])
        self.assertTrue(data["verified"])
        for mode in ("deterministic","hybrid","agentic"):
            again = analyze({"source":str(self.source), "_intent_fields":plan, "mode":mode})
            self.assertEqual(again["rows"],data["rows"])

    def test_unsupported_or_conflicting_scopes_fail_closed(self):
        for question in ('Analyze sales where [Region] = "East" or [Region] = "West"',
                         'Analyze sales where [Region] = "East" and [Region] = "West"',
                         'Analyze sales from 2025-02-01 to 2025-01-01',
                         'Analyze sales from 2025-02-30 to 2025-03-01',
                         'Analyze sales where [Region] = East',
                         'Analyze sales by product top 0',
                         'Analyze sales by product top 1 bottom 1',
                         'Analyze sales where amount is positive'):
            with self.subTest(question=question), self.assertRaises(ValueError):
                plan_fields(question, "analytics")
        plan = plan_fields(self.question, "analytics")
        for conflict in ({"filters":{"Region":"West"}},{"start":"2024-01-01"},{"rank_limit":2}):
            with self.subTest(conflict=conflict), self.assertRaisesRegex(ValueError,"conflicts"):
                analyze({"source":str(self.source), "_intent_fields":plan, **conflict})
        with self.assertRaises(ValueError):
            analyze({"source":str(self.source), "_intent_fields":plan_fields('Analyze sales where [No field] = "East"', "analytics")})

    def test_actual_private_workspace_and_followup_controls(self):
        app=Application(self.root/"state")
        try:
            for mode in ("deterministic","hybrid"):
                answer=app.dispatch("workspace.run",{"source":str(self.source),"mode":mode,"prompt":self.question})
                self.assertEqual(answer["analytics"]["total"],"72")
                self.assertEqual(answer["resolved"]["question_scope"]["filters"],{"Region":"East","Branch":"B"})
                next_result=app.dispatch("workspace.run",{"source":str(self.source),"mode":mode,
                    "action":"analytics","metric":"Sales","dimension":"Product",**answer["resolved"]["question_scope"]})
                self.assertEqual(next_result["analytics"]["rows"],answer["analytics"]["rows"])
                self.assertFalse(answer["routing"]["agent_attempted"])
        finally:
            app.shutdown()
