"""Physical source cases for period and comma interpretations of one amount."""

from pathlib import Path
import tempfile
import unittest

from getittaxed.analytics import analyze


class TextRadix(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def report(self, **kw):
        return analyze({"source": str(self.root), "decimal_separator": "check", **kw})

    def test_same_spelling_requires_a_decision_in_each_direction(self):
        for token, us, eu in (("1,234", "1235", "2.234"), ("(3.750)", "-2.750", "-3749")):
            with self.subTest(token=token):
                (self.root / "fees.csv").write_text(f'Item,Amount\nA,"{token}"\nB,1\n', encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "decimal_separator"):
                    self.report()
                legacy = analyze({"source": str(self.root)})
                self.assertTrue(any("decimal_separator" in w for w in legacy["warnings"]))
                self.assertEqual(legacy["total"], us)
                self.assertEqual(self.report(decimal_separator=".")["total"], us)
                self.assertEqual(self.report(decimal_separator=",")["total"], eu)

    def test_one_export_cannot_set_another_exports_radix(self):
        (self.root / "a.csv").write_text('Item,Amount\nA,"1,331.60"\n', encoding="utf-8")
        (self.root / "b.tsv").write_text('Item\tAmount\nB\t1.234\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "decimal_separator"):
            self.report()
        self.assertEqual(self.report(decimal_separator=".")["total"], "1332.834")

    def test_mixed_and_malformed_grouping_fail_and_native_numbers_keep_radix(self):
        source = self.root / "rates.csv"
        for raw in ('A,"2.000,25"\nB,"1,234.56"', 'A,"2,34,4.52"\nB,8'):
            source.write_text("Item,Amount\n" + raw + "\n", encoding="utf-8")
            for sep in (".", ","):
                with self.assertRaises(ValueError):
                    self.report(decimal_separator=sep)
        source.unlink()
        (self.root / "fees.json").write_text('[{"Item":"A","Amount":1.234}]', encoding="utf-8")
        self.assertEqual(self.report()["total"], "1.234")
        with self.assertRaisesRegex(ValueError, "stored radix"):
            self.report(decimal_separator=",")

    def test_unambiguous_amounts_and_identifiers_do_not_prompt(self):
        (self.root / "fees.csv").write_text('Item,Amount\n"1,234",10.05\n"2,345",1.002\n', encoding="utf-8")
        self.assertEqual(self.report()["total"], "11.052")

    def test_accounting_polarity_cannot_choose_a_separator(self):
        (self.root / "fees.csv").write_text('Item,Amount\nA,"1,250 Cr"\nB,"2 DR"\n', encoding="utf-8")
        options = {"accounting_sign": "debit_positive"}
        with self.assertRaisesRegex(ValueError, "decimal_separator"):
            self.report(**options)
        self.assertEqual(self.report(**options, decimal_separator=",")["total"], "0.750")
        self.assertEqual(self.report(**options, decimal_separator=".")["total"], "-1248")

    def test_two_group_sizes_and_two_radices(self):
        for raw, sep in (("32,10,500.125", "."), ("3,210,500.125", "."), ("3.210.500,125", ",")):
            (self.root / "ledger.csv").write_text(f'Item,Amount\nA,"{raw}"\nB,1\n', encoding="utf-8")
            self.assertEqual(self.report(decimal_separator=sep)["total"], "3210501.125")
