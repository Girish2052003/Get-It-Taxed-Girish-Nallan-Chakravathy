"""Independent regressions against the combined Windows/Linux candidate."""
import unittest
from decimal import Decimal

from getittaxed.calendar_math import parse_period
from getittaxed.source_grid import grid_tables


class PrefixBoundaryTests(unittest.TestCase):
    def read(self, rows):
        _, columns, meta, records = next(grid_tables(iter(rows), "Sheet", "xlsx"))
        return columns, meta, list(records)

    def test_singleton_prefix_does_not_consume_a_potential_transaction(self):
        columns, meta, records = self.read([
            (3, ["Export title"], {}),
            (5, ["T-1", "12.50"], {}),
            (6, ["T-2", "7.50"], {}),
        ])
        self.assertIsNone(meta["header_row"])
        self.assertEqual(["Column A", "Column B"], columns)
        self.assertEqual([3, 5, 6], [r[0] for r in records])
        self.assertEqual(5, meta["header_candidate"]["row"])
        self.assertEqual(["ambiguous_section", "ambiguous_header"],
                         [r[2]["row_role"] for r in records[:2]])
        self.assertEqual(Decimal("20.00"), sum(Decimal(r[1]["Column B"]) for r in records[1:]))
        self.assertEqual(2, meta["ambiguous_structure_count"])

    def test_date_or_percentage_candidate_after_prefix_is_not_a_verified_header(self):
        for first, second in (("2026-03-01", "2026-03-02"), ("12.5%", "20%"), ("001", "002")):
            with self.subTest(first=first):
                columns, meta, records = self.read([
                    (1, ["Export title"], {}),
                    (2, ["Entry A", first], {}),
                    (3, ["Entry B", second], {}),
                ])
                self.assertIsNone(meta["header_row"])
                self.assertEqual(["Column A", "Column B"], columns)
                self.assertEqual([1, 2, 3], [r[0] for r in records])
                self.assertEqual(first, records[1][1]["Column B"])
                self.assertEqual("ambiguous_header", records[1][2]["row_role"])

    def test_ordinary_header_after_prefix_retains_every_physical_candidate(self):
        columns, meta, records = self.read([
            (1, ["Export title"], {}),
            (2, ["Identifier", "Amount"], {}),
            (3, ["Entry A", "10"], {}),
        ])
        self.assertEqual(["Identifier", "Amount"], columns)
        self.assertIsNone(meta["header_row"])
        self.assertEqual(2, meta["header_candidate"]["row"])
        self.assertEqual([1, 2, 3], [r[0] for r in records])
        self.assertEqual(["ambiguous_section", "ambiguous_header", "detail"],
                         [r[2].get("row_role", "detail") for r in records])
        self.assertEqual(2, meta["ambiguous_structure_count"])
        self.assertEqual("Export title", records[0][1]["Identifier"])
        self.assertEqual("Amount", records[1][1]["Amount"])

    def test_first_mixed_row_and_hierarchical_headers_retain_candidate_evidence(self):
        columns, meta, records = self.read([(1, ["Entry A", "10"], {}), (2, ["Entry B", "20"], {})])
        self.assertIsNone(meta["header_row"])
        self.assertEqual("ambiguous_header", records[0][2]["row_role"])
        columns, meta, records = self.read([
            (1, ["Export"], {"horizontal_merges": ["A1:D1"]}),
            (2, ["2025", None, "2026"], {"horizontal_merges": ["A2:B2", "C2:D2"]}),
            (3, ["Transaction", "Rate", "%", None], {"unavailable_cells": {"D3": "=1/0"}}),
            (4, ["Item", "5", "6", "8"], {}),
        ])
        self.assertIsNone(meta["header_row"])
        self.assertEqual(3, meta["header_candidate"]["row"])
        self.assertEqual(["Transaction", "Rate", "%", "Column D"], columns)
        self.assertEqual([1, 2, 3, 4], [r[0] for r in records])
        self.assertEqual(["ambiguous_section", "ambiguous_section", "ambiguous_header", "detail"],
                         [r[2].get("row_role", "detail") for r in records])
        self.assertIn("Column D", records[2][2]["unavailable_fields"])


class CenturyBoundaryTests(unittest.TestCase):
    def assert_period(self, text, start, end):
        result = parse_period(text)
        self.assertEqual(("resolved", start, end, text),
                         (result["status"], result["start"], result["end"], result["evidence"]))

    def test_adjacent_century_rollover_does_not_depend_on_month_order(self):
        for year in range(1600, 2501, 100):
            previous = year - 1
            for text in (f"Jan {previous} to Dec'00", f"Jan'99 to Dec {year}"):
                with self.subTest(text=text):
                    self.assert_period(text, f"{previous}-01-01", f"{year}-12-31")
            for text in (f"Dec {previous} to Dec'00", f"Dec'99 to Dec {year}"):
                with self.subTest(text=text):
                    self.assert_period(text, f"{previous}-12-01", f"{year}-12-31")

    def test_strict_century_evidence_and_explicit_reversed_dates_are_preserved(self):
        for text in ("Apr'26 to Sep'26", "Apr'30 to Sep'30", "30-Sep-30"):
            with self.subTest(text=text):
                self.assertEqual("ambiguous", parse_period(text)["status"])
        for text in ("Dec 2030 to Feb'30", "Jan 2100 to Dec 2099", "2030-01-01 to 31-Feb-30"):
            with self.subTest(text=text):
                self.assertEqual("invalid", parse_period(text)["status"])
        self.assert_period("Nov 2099 to Feb'00", "2099-11-01", "2100-02-28")
        self.assert_period("Apr'30 to Sep 1930", "1930-04-01", "1930-09-30")


if __name__ == "__main__":
    unittest.main()
