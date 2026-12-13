"""GIT-110 only. Accounting markers require a declared field-local convention."""
from __future__ import annotations

import csv
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed import analytics_accounting
from getittaxed.analytics import analyze
from getittaxed.analytics_input import COUNT_METRIC, decimal_value
from scripts.universal_acceptance import configure, host


class AccountingSignTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "source"
        self.data.mkdir()

    def dump(self, names, records, name="source.csv"):
        with (self.data / name).open("w", newline="", encoding="utf-8") as file:
            csv.writer(file).writerows([names, *records])

    def analyze(self, sign="debit_positive", **options):
        return analyze(dict(source=str(self.data), accounting_sign=sign, **options))

    def test_explicit_context_scopes_the_marker_and_preserves_all_identifiers(self):
        self.dump(["Invoice", "Account code", "Amount"],
                  [("DR001", "001", "Cr 1,000.90"), ("CR002", "001", "10.40 Dr."),
                   ("003", "002", "debit 0.02"), ("004", "002", "10CREDIT")])
        self.assertIsNone(decimal_value("Cr 1,000.90"))
        self.assertRaises(ValueError, analyze, {"source": str(self.data)})
        for choice, expected in (("debit_positive", "-1000.48"), ("credit_positive", "1000.48")):
            reply = self.analyze(choice, dimension="Account code")
            self.assertEqual(reply["total"], expected)
            self.assertEqual(reply["overview"]["invoices"], 4)
            self.assertEqual({r["group"] for r in reply["rows"]}, {"001", "002"})
            self.assertEqual(reply["policy"]["accounting_sign"], choice)
            self.assertEqual([x["direction"] for x in reply["accounting_evidence"]],
                             ["credit", "debit", "debit", "credit"])
            self.assertEqual([x["ref"] for x in reply["accounting_evidence"]],
                             ["S1:2", "S1:3", "S1:4", "S1:5"])
            self.assertEqual(Fraction(expected),
                             sum(Fraction(x["signed_value"]) for x in reply["accounting_evidence"]))

    def test_agreeing_signs_parentheses_and_exponents_are_applied_exactly_once(self):
        self.dump(["Amount"], [[x] for x in ("-10.00 CR", "CR −11.50", "(Cr 1.50)", "(9.00) Credit",
                                             "DR +2E+2", "Debit +0.125", "CR -0")])
        result = self.analyze()
        self.assertEqual(result["total"], "168.125")
        self.assertEqual(result["accounting_evidence"][0]["signed_value"], "-10.00")
        self.assertEqual(result["accounting_evidence"][-1]["signed_value"], "-0")
        with self.assertRaisesRegex(ValueError, "polarity conflicts"):
            self.analyze("credit_positive")
        for value in ("-1 Dr", "(1) Dr", "Dr −0", "+1 CR", "Credit +0"):
            with self.subTest(value=value):
                self.dump(["Amount"], [[value]])
                with self.assertRaisesRegex(ValueError, "polarity conflicts"):
                    self.analyze()

    def test_unknown_ambiguous_malformed_and_unmarked_values_fail_closed(self):
        for value in ("DR 10 CR", "DR10Dr", "12", "+9", "(23)", "(−1) Cr", "(+1) DR", "−−2 CR",
                      "CR", "D 20", "9 EUR", "1.2.3Cr", "1,23 CR", "CR.90", "=2+2DR", "CR NaN", "1e800 DR"):
            with self.subTest(value=value):
                self.dump(["Amount"], [["1 CR"], [value]])
                self.assertRaises(ValueError, self.analyze)
        self.dump(["Amount"], [["1 DR"]])
        for option in ("infer", None, True, 1, []):
            self.assertRaisesRegex(ValueError, "accounting_sign", self.analyze, option)
        self.assertRaises(ValueError, self.analyze, metric=COUNT_METRIC)
        self.assertRaises(ValueError, self.analyze, unpivot=["Amount"])

    def test_direction_column_xlsx_numeric_amounts_literal_export_and_source_references(self):
        source = self.data / "facts.xlsx"
        out = self.root / "checked.xlsx"
        workbook = Workbook()
        workbook.active.append(["Date", "Gross amount", "Dr/Cr", "Account"])
        workbook.active.append(["2025-01-01", 100.25, "Debit", "DR01"])
        workbook.active.append(["2025-01-02", 15.125, "CR", "CR01"])
        workbook.save(source)
        self.assertRaisesRegex(ValueError, "accounting_sign", self.analyze, "reject", metric="Gross amount")
        reply = self.analyze(metric="Gross amount", dimension="Account", export_path=str(out))
        self.assertEqual(reply["total"], "85.125")
        second = reply["accounting_evidence"][1]
        self.assertEqual((second["indicator_field"], second["indicator_original"]), ("Dr/Cr", "CR"))
        self.assertEqual((second["ref"], second["field"], second["original"]), ("S1:3", "Gross amount", "15.125"))
        book = load_workbook(out, read_only=True, data_only=False)
        try:
            header, _, last = list(book["Accounting signs"].values)
            row = dict(zip(header, last, strict=True))
            self.assertEqual(row["Signed value"], "-15.125")
            self.assertEqual(row["Original"], "15.125")
            self.assertEqual(row["Indicator original"], "CR")
        finally:
            book.close()

    def test_companion_conflict_coverage_and_no_coercion_of_code_or_counts(self):
        for raw, side in (("12 DR", "DR"), ("9 DR", "CR"), ("1", "unknown"), ("2", ""), ("3", "CR DR")):
            self.dump(["Amount", "Debit/Credit"], [(raw, side)])
            self.assertRaises(ValueError, self.analyze)
        self.dump(["Amount", "Dr/Cr", "Debit/Credit"], [("50", "Dr", "Credit")])
        self.assertRaisesRegex(ValueError, "Multiple", self.analyze)
        self.dump(["Amount", "D/C", "Customer ID"], [("99", "C", "0001"), ("10", "D", "0002")])
        self.assertEqual(self.analyze()["total"], "-89")
        self.assertRaisesRegex(ValueError, "Identifiers", self.analyze, metric="Customer ID")
        self.assertEqual(self.analyze("reject", metric=COUNT_METRIC)["total"], "2")

    def test_sum_report_cannot_hide_duplicate_indicator_headings(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.merge_cells("A1:D1")
        sheet["A1"] = "Example"
        sheet.append(["Name", "Amount", "Dr/Cr", "Dr/Cr"])
        sheet.append(["A", 10, "Dr", "Cr"])
        sheet.append(["B", 20, "Cr", "Cr"])
        sheet.append(["Total", "=SUM(B3:B4)"])
        workbook.save(self.data / "ambiguous.xlsx")
        for choice in ("reject", "debit_positive"):
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                self.analyze(choice)

    def test_locale_fraction_identity_and_signed_exchange_conversion(self):
        self.dump(["Date", "Currency", "Amount"], [
            ("2025-01-01", "EUR", "1.234,25 Cr"), ("2025-01-01", "USD", "1,20 DR")])
        reply = self.analyze(decimal_separator=",", currency_to="USD",
                             exchange_rates=[{"date":"2025-01-01", "from":"EUR", "to":"USD", "rate":"1.75"}])
        self.assertEqual(Fraction(reply["total"]), -Fraction(123425 * 175, 10000) + Fraction(120, 100))
        self.assertEqual(reply["accounting_evidence"][0]["original"], "1.234,25 Cr")
        self.assertEqual(reply["currency_conversions"][0]["original"], "-1234.25")
        self.assertEqual(reply["time_evidence"][0]["value"], "-2159.9375")

    def test_tampered_signed_evidence_prevents_publication(self):
        self.dump(["Amount"], [["DR 4.00"]])
        actual = analytics_accounting.bind
        def corrupt(base, *args):
            actual(base, *args)
            base.records[0].accounting["signed_value"] = "-4.00"
        out = self.root / "rejected.xlsx"
        with patch.object(analytics_accounting, "bind", corrupt):
            self.assertRaises(ArithmeticError, self.analyze, export_path=str(out))
        self.assertFalse(out.exists())

    def test_worker_uses_checked_signed_facts_for_forecasting(self):
        values = [i + 1 if i % 2 else -i - 1 for i in range(40)]
        self.dump(["Date", "Amount"], [
            ((date(2024, 1, 1) + timedelta(days=i)).isoformat(), f"{abs(v)} {'Dr' if v > 0 else 'Cr'}")
            for i, v in enumerate(values)])
        out = self.root / "forecast.xlsx"
        with host(self.root / "state") as call:
            configure(call)
            result = call("workspace.run", mode="deterministic", action="forecast",
                          source=str(self.data), metric="Amount", accounting_sign="debit_positive",
                          frequency="daily", horizon=2, model="naive", export_path=str(out))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["analytics"]["total"], str(sum(values)))
        self.assertEqual(len(result["analytics"]["accounting_evidence"]), len(values))
        self.assertEqual([int(x["value"]) for x in result["forecast"]["observed"]], values)
        self.assertEqual(result["forecast"]["settings"]["accounting_sign"], "debit_positive")
        self.assertEqual(len(result["forecast"]["verification"]["accounting_evidence_sha256"]), 64)
        book = load_workbook(out, read_only=True, data_only=False)
        try:
            rows = list(book["Accounting signs"].values)
            self.assertEqual(len(rows), len(values) + 1)
            self.assertEqual(rows[1][2], "1 Cr")
            self.assertEqual(rows[1][-1], "-1")
        finally:
            book.close()


if __name__ == "__main__":
    unittest.main()
