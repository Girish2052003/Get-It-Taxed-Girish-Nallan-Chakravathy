"""Cross-check source row classification against a rational arithmetic oracle."""
from decimal import Decimal, localcontext
from fractions import Fraction
import random
import unittest

from getittaxed.source_grid import _numeric, grid_tables


class ExactSummaryTests(unittest.TestCase):
    def test_signed_literals_and_all_exponents_under_low_precision(self):
        scale = 10**300
        rng = random.Random(532)
        with localcontext() as ctx:
            ctx.prec = 2
            for exponent in range(-301, 302):
                for literal, places in (("-.5", 1), ("+0.", 0), ("001.290", 3), ("9" * 140, 0),
                                        (str(rng.randint(-10**32, 10**32)), 0)):
                    text = f"{literal}E{exponent+places:+d}"
                    expected = Fraction(Decimal(text)) * scale if abs(exponent) <= 300 else None
                    self.assertEqual(expected, _numeric(text), text)
        for value in (None, True, "", "e2", ".e2", "1_000", " 7 ", "1/2", "9"*161, "12e", "1e+" + "9"*130):
            self.assertIsNone(_numeric(value), value)

    def test_nearly_equal_footer_does_not_erase_a_small_remainder(self):
        def probe(amount):
            def rows():
                yield 1, ["Statement"], {}
                yield 2, ["Ref", "Amount"], {}
                for n, value in enumerate(("1e300", "1e-300", "-1e300", "0.1", "0.2", "-.3"), 3):
                    yield n, [f"A{n}", value], {}
                yield 9, ["Total", amount], {}
            (_, _, _, stream), = grid_tables(rows(), "Page", "xlsx")
            records = list(stream)
            self.assertEqual([r[1]["Amount"] for r in records[-7:]],
                             ["1e300", "1e-300", "-1e300", "0.1", "0.2", "-.3", amount])
            self.assertEqual(records[-1][2]["row_role"], "ambiguous_summary")
            return records[-1][2]["role_reason"]
        self.assertIn("agree exactly", probe("1e-300"))
        self.assertNotIn("agree exactly", probe("0"))
