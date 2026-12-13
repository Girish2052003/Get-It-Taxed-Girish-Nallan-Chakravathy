import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from getittaxed.forecast import forecast
from getittaxed.forecast_evidence import export_workbook, receipt
from openpyxl import load_workbook


class ForecastSigns(unittest.TestCase):
    def test_receipt_and_saved_polarity_for_single_and_multiple_resolutions(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "input.csv"
            rows = [
                f"{date(2023, 1, 2) + timedelta(days=i)},10.25 DR" for i in range(182)
            ]
            data.write_text("Date,Amount\n" + "\n".join(rows) + "\n", encoding="utf-8")
            args = {
                "source": str(data),
                "frequency": "daily",
                "horizon": 3,
                "metric": "Amount",
                "date_column": "Date",
            }
            for opt in ({}, {"frequencies": ["daily", "weekly"]}):
                with self.subTest(opt=opt):
                    out = root / ("many.xlsx" if opt else "one.xlsx")
                    result = forecast(
                        {
                            **args,
                            **opt,
                            "accounting_sign": "credit_positive",
                            "export_path": str(out),
                        }
                    )
                    self.assertEqual(result["status"], "ok", result["summary"])
                    self.assertEqual(receipt(result), result["receipt_sha256"])
                    for item in result.get("multiresolution", {}).get("results", []):
                        self.assertEqual(receipt(item), item["receipt_sha256"])
                    book = load_workbook(out, read_only=True)
                    try:
                        evidence = list(book["Accounting signs"].values)
                        self.assertEqual(len(evidence), 183)
                        for row in evidence[1:]:
                            self.assertEqual((row[2], row[-1]), ("10.25 DR", "-10.25"))
                    finally:
                        book.close()
                    with self.assertRaises(ArithmeticError):
                        export_workbook(
                            result, root / "wrong.xlsx", data, accounting=[{}]
                        )
                    self.assertFalse((root / "wrong.xlsx").exists())
                    positive = forecast(
                        {**args, **opt, "accounting_sign": "debit_positive"}
                    )
                    self.assertNotEqual(
                        positive["scope_sha256"], result["scope_sha256"]
                    )
                    self.assertNotEqual(
                        positive["verification"]["accounting_evidence_sha256"],
                        result["verification"]["accounting_evidence_sha256"],
                    )

    def test_explicit_series_cannot_fabricate_source_markers(self):
        report = forecast(
            {
                "series": [],
                "accounting_sign": "credit_positive",
                "accounting_evidence": [{}],
            }
        )
        self.assertEqual(report["status"], "invalid")
        self.assertFalse(report["predictions"])
