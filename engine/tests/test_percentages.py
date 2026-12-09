"""Percentage quantities, precision and calculated-unit integrity."""

from decimal import Decimal, localcontext
import unittest

from getittaxed import expressions
from getittaxed.percentages import (
    checked_unit, cited_percentage_values, infer_expression_unit,
    percentage_literal, percentage_operand,
)


class PercentageTests(unittest.TestCase):
    def test_independent_requirement_percentage_keeps_original_field_and_comparator(self):
        from getittaxed.requirements import checked_predicates, task_satisfies_requirement

        refs = [{"sheet": "Review", "cell": "A1", "text": "List Rate greater than 25% of current sales."}]
        predicate = {"op": "gt", "value": "25%", "field": "Rate", "value_type": "percentage"}
        checked = checked_predicates([predicate], refs)
        self.assertEqual([predicate], checked)
        requirement = {"sheet": "Review", "target": "A3", "metric": "table", "refs": refs,
                       "predicates": checked, "output_columns": [{"role": "value", "heading": "Rate"}]}
        task = {"sheet": "Review", "target": "A3", "kind": "table", "requirement_refs": refs,
                "operation": {"filters": [dict(predicate)], "columns": [{"heading": "Rate", "field": "Rate"}]}}
        self.assertTrue(task_satisfies_requirement(task, requirement))
        for mutation in ({"op": "ge"}, {"field": "Other"}, {"value": "26%"},
                         {"value": "25", "value_type": "decimal"}, {"value": "0.25", "value_type": "decimal"}):
            with self.subTest(mutation=mutation):
                task["operation"]["filters"] = [{**predicate, **mutation}]
                self.assertFalse(task_satisfies_requirement(task, requirement))
        for text in ("List Rate at least 25% of sales.", "List Other greater than 25% of sales.",
                     "List Rate greater than 25 records; elsewhere the rate is 25%."):
            with self.subTest(text=text), self.assertRaises(ValueError):
                checked_predicates([predicate], [{**refs[0], "text": text}])
        # Existing untyped decimal manifests retain their byte-level shape.
        self.assertEqual([{"op": "gt", "value": "25", "field": "Rate"}],
                         checked_predicates([{"op": "gt", "value": "25", "field": "Rate"}], refs))

    def test_explicit_percentage_literals_keep_exact_decimal_scales(self):
        with localcontext() as context:
            context.prec = 2
            self.assertEqual(Decimal("0.1234567890123456789"), percentage_literal("12.34567890123456789%"))
            self.assertEqual(Decimal("0.0325"), percentage_literal("3.25 percent"))
            self.assertEqual(Decimal("-0.0075"), percentage_literal("-0.75 per cent"))
        for invalid in ("25", "0.25", 25, None, "NaN%", "Infinity%", "25% extra"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                percentage_literal(invalid)
        self.assertEqual({Decimal("0.25"), Decimal("0.0325")},
                         cited_percentage_values("Above 25% of sales; contribution 3.25 percent; count 100."))

    def test_operand_units_normalize_points_without_changing_fractions(self):
        self.assertEqual(Decimal("0.30"), percentage_operand("30", "percent_points"))
        self.assertEqual(Decimal("0.30"), percentage_operand("0.30", "fraction"))
        self.assertEqual(Decimal("0.30"), percentage_operand("30%"))
        for missing in ("", None, True):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                percentage_operand(missing)

    def test_point_primitive_has_independent_exact_arithmetic_and_no_zero_fallback(self):
        for evaluator in (expressions.evaluate, expressions.evaluate_independent):
            with self.subTest(evaluator=evaluator.__name__):
                self.assertEqual(Decimal("30"), evaluator("PERCENT_POINTS([n],[d])", {"n": "30", "d": "100"}))
                self.assertEqual(Decimal("33.33"), evaluator("PERCENT_POINTS([n],[d])", {"n": "1", "d": "3"},
                                                           rounding={"places": 2, "mode": "half_up"}))
                for values in ({"n": "1", "d": "0"}, {"n": "1", "d": None}, {"n": "1", "d": "3"}):
                    with self.assertRaises(ValueError):
                        evaluator("PERCENT_POINTS([n],[d])", values)
                with self.assertRaisesRegex(ValueError, "not an Excel function"):
                    evaluator("=PERCENT_POINTS([n],[d])", {"n": "1", "d": "2"})

    def test_known_units_cannot_be_relabelled_or_hidden_in_wrappers(self):
        for expression in ("PERCENT_POINTS([n],[d])", "ROUND(PERCENT_POINTS([n],[d]),2)",
                           "IF([n]>0,PERCENT_POINTS([n],[d]),0)", "PERCENT_POINTS([n],[d])/2"):
            with self.subTest(expression=expression):
                inferred = infer_expression_unit(expression)
                self.assertEqual("percent_points", inferred)
                with self.assertRaises(ValueError):
                    checked_unit("fraction", inferred)
        self.assertEqual("fraction", infer_expression_unit("=[Points]%", {"Points": "percent_points"}))
        with self.assertRaises(ValueError):
            infer_expression_unit('[Ratio]+[Points]', {"Ratio": "fraction", "Points": "percent_points"})
        with self.assertRaises(ValueError):
            infer_expression_unit('TEXT([Points],"0.0")', {"Points": "percent_points"})


if __name__ == "__main__":
    unittest.main()
