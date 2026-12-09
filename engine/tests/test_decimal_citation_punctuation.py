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


if __name__ == "__main__":
    unittest.main()
