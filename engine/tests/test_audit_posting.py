"""Audit-mode sign conventions with exact known answers and saved workbooks."""
import copy
from decimal import Decimal
import unittest

from openpyxl import load_workbook
from getittaxed import execution, expressions
from engine.tests.verified_output_case import VerifiedOutputCase


class AuditPostingTests(VerifiedOutputCase):
    def test_exact_inline_and_column_marker_signs(self):
        for raw, marker, policy, expected in (
                ("1,23,456.78 CR", None, "debit_positive", "-123456.78"),
                ("DR:0.005", None, "debit_positive", "0.005"),
                ("(7.50 DR)", None, "credit_positive", "-7.50"),
                ("+3.1", "CR", "credit_positive", "3.1"),
                ("1e-8", "D", "credit_positive", "-0.00000001"),
                ("-2", "credit", "debit_positive", "-2"),
                ("0 CR", None, "debit_positive", "0")):
            with self.subTest(raw=raw, marker=marker, policy=policy):
                expression = ('POSTING_AMOUNT([raw], [side], "' if marker is not None
                              else 'POSTING_AMOUNT([raw], "') + policy + '")'
                variables = {"raw": raw, "side": marker}
                self.assertEqual(Decimal(expected), expressions.evaluate(expression, variables))
                self.assertEqual(Decimal(expected), expressions.evaluate_independent(expression, variables))

    def test_invalid_or_conflicting_polarity_cannot_be_a_number(self):
        for raw, marker in (("100", None), ("CR 10 DR", None), ("-5 DR", None),
                            ("+5 CR", None), ("12,34 CR", None), ("10 CR", "CR"),
                            ("(10)", "DR"), ("10", "?"), ("10", ""), ("10", 1),
                            (True, "DR"), ("NaN", "DR")):
            expression = ('POSTING_AMOUNT([raw], [side], "debit_positive")' if marker is not None
                          else 'POSTING_AMOUNT([raw], "debit_positive")')
            for evaluator in (expressions.evaluate, expressions.evaluate_independent):
                with self.subTest(raw=raw, marker=marker, evaluator=evaluator.__name__), self.assertRaises(ValueError):
                    evaluator(expression, {"raw": raw, "side": marker})
        for expression in ('POSTING_AMOUNT([raw], [raw], "debit_positive")',
                           'POSTING_AMOUNT([raw], [policy])',
                           'POSTING_AMOUNT([raw], "unknown")',
                           '=POSTING_AMOUNT(A1,"debit_positive")'):
            with self.assertRaises(ValueError):
                expressions.inspect_expression(expression)

    def test_saved_audit_changes_polarity_without_changing_original_amounts(self):
        self.records([{"Code": "001", "Raw amount": "12.55", "Side": "DR"},
                      {"Code": "001", "Raw amount": "2.50", "Side": "CR"},
                      {"Code": "002", "Raw amount": "2.50", "Side": "CR"},
                      {"Code": "003", "Raw amount": "0", "Side": "DR"}])
        caption = ('List Code, Net; group by Code; '
                   'Calculate Net = SUM(POSTING_AMOUNT([Raw amount], [Side], "debit_positive")) starting at B7')
        self.book.active["B6"], self.book.active["C6"] = "Code", "Net"
        for policy, expected in (("debit_positive", [("001", 10.05), ("002", -2.5), ("003", 0)]),
                                 ("credit_positive", [("001", -10.05), ("002", 2.5), ("003", 0)])):
            self.book.active["A1"] = caption.replace("debit_positive", policy)
            saved = load_workbook(self.checked_report(), data_only=True)
            try:
                self.assertCountEqual(expected, list(saved.active.iter_rows(min_row=7, min_col=2, max_col=3, values_only=True)))
            finally:
                saved.close()
        task, = self.plan["tasks"]
        from getittaxed.relation_schema import relation_specs
        changed = copy.deepcopy(task)
        columns = [c for stage in relation_specs(changed["operation"].get("relation"))
                   for c in stage.get("columns", []) if "POSTING_AMOUNT" in c.get("expression", "")]
        self.assertTrue(columns)
        columns[0]["expression"] = columns[0]["expression"].replace("credit_positive", "debit_positive")
        denied = execution.execute_task(changed, self.context)
        self.assertEqual(("unresolved", "ungrounded_requirement", []),
                         (denied["status"], denied["category"], denied["writes"]))
