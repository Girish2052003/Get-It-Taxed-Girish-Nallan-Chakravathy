"""Sentence punctuation must not erase a current template's decimal threshold."""
import unittest

from getittaxed import execution


class DecimalCitationPunctuation(unittest.TestCase):
    def ground(self, text, value):
        task = {"kind": "aggregate", "requirement_refs": [{"sheet": "Current instructions", "cell": "A1", "text": text}],
                "operation": {"type": "aggregate", "aggregate": "count", "table_id": "current-source",
                              "filters": [{"field": "Amount", "op": "gt", "value": value}]}}
        execution.validate_task_grounding(task, template_cells={
            ("Current instructions", "A1"): {"value": text, "formula": None}})

    def test_exact_decimal_before_sentence_punctuation_remains_grounded(self):
        for value in ("0.05", "-12.75", "1,234.50", "1.25e2"):
            with self.subTest(value=value):
                self.ground(f"Include Amount greater than {value}. Preserve all records.", value.replace(",", ""))

    def test_dotted_identifiers_and_other_numbers_cannot_authorize_a_threshold(self):
        for text, value in (("Document version 1.2.3", "1.2"), ("file 0.05.csv", "0.05"),
                            ("identifier A0.05", "0.05"), ("Include Amount > 0.05.", "0.5")):
            with self.subTest(text=text, value=value), self.assertRaises(execution.EvidenceError):
                self.ground(text, value)

    def test_scaled_and_worded_bounds_authorize_only_the_complete_exact_number(self):
        cases = (("two hundred and fifty thousand", "250000"),
                 ("minus one lakh", "-100000"), ("1,23,456.50", "123456.50"),
                 ("123456789012345678901234567890.25 million", "123456789012345678901234567890250000"))
        for wording, expected in cases:
            with self.subTest(wording=wording):
                self.ground("Include Amount greater than " + wording + ".", expected)
        for text, value in (("Amount > 2 million.", "2"), ("Amount > one thousand.", "1"),
                            ("Amount > −25.", "25"), ("Amount > 1,23.", "1"),
                            ("Amount > 1,23.", "23"), ("Amount > one thousand million.", "1000")):
            with self.subTest(text=text, value=value), self.assertRaises(execution.EvidenceError):
                self.ground(text, value)

    def test_number_parser_accepts_only_complete_groupings(self):
        from getittaxed.numeric_literals import parse_number_literal
        self.assertEqual("123456.50", parse_number_literal("1,23,456.50"))
        self.assertEqual("1234567.50", parse_number_literal("1,234,567.50"))
        for wording in ("1,23", "1234,567", "12,345,67", "one one", "one thousand million"):
            with self.subTest(wording=wording):
                self.assertIsNone(parse_number_literal(wording))


if __name__ == "__main__":
    unittest.main()
