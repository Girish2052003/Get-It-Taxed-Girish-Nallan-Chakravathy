"""Physical source precision is only evidence when the stored number is identical."""
from copy import deepcopy
from fractions import Fraction
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import load_workbook

from getittaxed import execution, publication, workbooks
from getittaxed.observed_precision import fixed_equivalence

if __package__:
    from . import test_price_reports
else:
    import test_price_reports


class ObservedPrecision(unittest.TestCase):
    def setUp(self):
        self.fixture = test_price_reports.ObservedPrices()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_exact_integer_checks_agree_on_encoding_and_reject_hidden_digits(self):
        for raw, expected in (("100.09999999999999", "100.10"), ("-1.0009999999999999E2", "-100.10"),
                              ("0.10000000000000001", "0.10"), ("1.00000000000000001", "1.00")):
            proof = fixed_equivalence(raw, "0.00")
            self.assertEqual(expected, proof["fixed_decimal"])
            self.assertEqual(Fraction(*float(raw).as_integer_ratio()), Fraction(proof["common_binary64"]))
            with patch("getittaxed.observed_precision._binary64", side_effect=AssertionError):
                self.assertEqual(proof, fixed_equivalence(raw, "0.00", verify=True))
        for raw, fmt in (("100.09999999999998", "0.00"), ("-100.1001", "0.00"), ("100.105", "0.00"),
                         ("100.09999999999999", "General"), ("100.09999999999999", "0.00%"),
                         ("100.09999999999999", "0.00;0.00"), ("100.09999999999999", "@"),
                         ("999999999999999.99", "0.00"), ("1E-308", "0.00"), ("1E1000", "0.00"),
                         ("1.00000000000000001", "0.0000000000000000"), ("NaN", "0.00")):
            for verify in (True, False):
                self.assertIsNone(fixed_equivalence(raw, fmt, verify=verify), (raw, fmt))

    def batch(self, raw="100.09999999999999", source="0.00", target="0.00", *, text=False):
        f = self.fixture
        f.batch(rows=[["Wave", "A", "Gem", "Small", 3, "0001", raw if text else 100.1],
                      ["Wave", "B", "Gem", "Small", 3, "0001", 99]])
        path = f.src / "arbitrary.xlsx"
        for book_path, address, fmt in ((path, "G7", source), (f.template, "I7", target)):
            wb = load_workbook(book_path)
            wb.active[address].number_format = fmt
            wb.save(book_path)
            wb.close()
        if not text:
            self.replace_numeric_literal(path, "100.1", raw)
        return f.plan()

    @staticmethod
    def replace_numeric_literal(path, old, raw):
        with ZipFile(path) as book:
            files = {f: book.read(f) for f in book.namelist()}
        with ZipFile(path, "w") as book:
            for name, payload in files.items():
                book.writestr(name, payload.replace(f"<v>{old}</v>".encode(), f"<v>{raw}</v>".encode()))

    def test_percentage_points_preserve_units_and_original_order_boundary(self):
        f = self.fixture
        for lost, raw, expected in ((5, "25.000000000000001", "computed"), (4, "19.999999999999999", "unresolved")):
            f.orders([f.order("A", lost)])
            path = f.src / "arbitrary.xlsx"
            for book_path, address in ((path, "N7"), (f.template, "N8")):
                wb = load_workbook(book_path)
                wb.active[address].number_format = "0.00"
                wb.save(book_path)
                wb.close()
            self.replace_numeric_literal(path, str(5 * lost), raw)
            result = f.execute(f.plan(), expected)
            if expected == "computed":
                write, = [w for w in result["writes"] if w["cell"] == "N8"]
                self.assertEqual(("percent_points", "25.00"), (write["unit"], write["value"]))
            else:
                # The displayed 20.00 is inside the range but the original operand is outside.
                self.assertEqual("contradictory", result["category"])
                self.assertFalse(result["writes"])

    def test_full_numeric_readback_with_original_accounting_style_and_independent_trace(self):
        fmt = r'_ * #,##0_ ;_ * \-#,##0_ ;_ * "-"??_ ;_ @_ '
        task = self.batch(target=fmt)
        f = self.fixture
        result = f.execute(task)
        proof, = result["evidence"]["observed_decimal_equivalence"]["cells"]
        self.assertEqual(("G7", "I7", "100.09999999999999", "100.10", fmt, 0),
                         tuple(proof[k] for k in ("source_cell", "cell", "raw_xml", "fixed_decimal",
                                                  "destination_format", "display_places")))
        self.assertEqual("100.10", result["value"][0][5])
        self.assertEqual(["J7", "J8"], [c["cell"] for c in result["unresolved_cells"]])
        output = f.root / "output.xlsx"
        workbooks.write_report(f.template, output, result["writes"])
        publication.verify_saved_report(f.template, output, result["writes"], [])
        cell, = [c for c in workbooks.inspect_template(output)["sheets"][0]["cells"] if c["address"] == "I7"]
        self.assertEqual(("n", "100.10", fmt), (cell["data_type"], cell["value"], cell["number_format"]))
        for key in ("raw_xml", "source_cell", "common_binary64", "destination_format", "fixed_decimal"):
            altered = deepcopy(result)
            altered["evidence"]["observed_decimal_equivalence"]["cells"][0][key] = "changed"
            self.assertFalse(execution.verify_task(task, altered, f.context)["passed"])
        next(w for w in result["writes"] if w["cell"] == "I7")["value"] = "100"
        self.assertFalse(execution.verify_task(task, result, f.context)["passed"])

    def test_unproven_origin_and_unsupported_styles_remain_withheld(self):
        for kwargs in ({"raw": "100.09999999999998"}, {"source": "General"}, {"text": True},
                       {"target": "0.00%"}, {"target": "0.00,"}):
            with self.subTest(**kwargs):
                result = self.fixture.execute(self.batch(**kwargs))
                self.assertNotIn("observed_decimal_equivalence", result["evidence"])
                self.assertIn("I7", [c["cell"] for c in result["unresolved_cells"]])
        task = self.batch()
        self.fixture.context["cell_input_policy"]["presentation_tables"] = []
        result = self.fixture.execute(task)
        self.assertIn("I7", [c["cell"] for c in result["unresolved_cells"]])

    def test_standalone_general_text_output_still_uses_original_literal(self):
        result = self.fixture.execute(self.batch(target="General"))
        write, = [w for w in result["writes"] if w["cell"] == "I7"]
        self.assertEqual(("text", "100.09999999999999"), (write["value_type"], write["value"]))
        self.assertNotIn("observed_decimal_equivalence", result["evidence"])
