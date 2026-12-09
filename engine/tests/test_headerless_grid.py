"""Mixed numeric/text heading candidates must never consume source records."""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from getittaxed.source_grid import grid_tables


class HeaderlessGridTests(unittest.TestCase):
    def grid(self, rows):
        _, columns, meta, records = next(grid_tables(iter(rows), "Sheet", "xlsx"))
        return columns, meta, list(records)

    def test_mixed_first_row_remains_accounted_with_physical_columns(self):
        columns, meta, rows = self.grid([
            (1, ["T-1", "12.50"], {}),
            (2, ["T-2", "7.50"], {}),
        ])
        self.assertIsNone(meta["header_row"])
        self.assertEqual(["Column A", "Column B"], columns)
        self.assertEqual([1, 2], [r[0] for r in rows])
        self.assertEqual("T-1", rows[0][1]["Column A"])
        self.assertEqual(Decimal("20.00"), sum(Decimal(r[1]["Column B"]) for r in rows))
        self.assertEqual("ambiguous_header", rows[0][2]["row_role"])
        self.assertEqual(1, meta["ambiguous_structure_count"])
        self.assertNotIn("row_role", rows[1][2])

    def test_singleton_preamble_cannot_hide_a_mixed_first_record(self):
        columns, meta, rows = self.grid([
            (3, ["Export title"], {}),
            (5, ["T-1", "12.50"], {}),
            (6, ["T-2", "7.50"], {}),
        ])
        self.assertIsNone(meta["header_row"])
        self.assertEqual(["Column A", "Column B"], columns)
        self.assertEqual([3, 5, 6], [r[0] for r in rows])
        self.assertEqual(["ambiguous_section", "ambiguous_header"],
                         [r[2]["row_role"] for r in rows[:2]])
        self.assertEqual("12.50", rows[1][1]["Column B"])
        self.assertEqual(2, meta["ambiguous_structure_count"])

    def test_numeric_heading_may_be_real_and_is_not_silently_counted_as_detail(self):
        columns, meta, rows = self.grid([
            (2, ["Product", "2025", "2026"], {}),
            (3, ["P", "15", "16"], {}),
        ])
        self.assertIsNone(meta["header_row"])
        self.assertEqual(["Column A", "Column B", "Column C"], columns)
        self.assertEqual("2025", rows[0][1]["Column B"])
        self.assertEqual("ambiguous_header", rows[0][2]["row_role"])
        self.assertEqual(1, meta["ambiguous_structure_count"])

    def test_ordinary_header_is_preserved(self):
        columns, meta, rows = self.grid([
            (1, ["Export title"], {}),
            (2, ["ID", "Amount"], {}),
            (3, ["T-1", "12.50"], {}),
            (4, ["T-2", "7.50"], {}),
        ])
        self.assertIsNone(meta["header_row"])
        self.assertEqual(2, meta["header_candidate"]["row"])
        self.assertEqual(["ID", "Amount"], columns)
        self.assertEqual([1, 2, 3, 4], [r[0] for r in rows])
        self.assertEqual(["ambiguous_section", "ambiguous_header"], [r[2]["row_role"] for r in rows[:2]])
        self.assertEqual(2, meta["ambiguous_structure_count"])
        self.assertEqual("Export title", meta["preamble"][0]["values"][0])

    def test_hierarchical_numeric_headings_keep_the_textual_leaf(self):
        columns, meta, rows = self.grid([
            (1, ["Export"], {"horizontal_merges": ["A1:D1"]}),
            (2, ["2025", None, "2026"], {"horizontal_merges": ["A2:B2", "C2:D2"]}),
            (3, ["Transaction", "Rate", "%", None], {"unavailable_cells": {"D3": "=1/0"}}),
            (4, ["Item", "5", "6", "8"], {}),
        ])
        self.assertIsNone(meta["header_row"])
        self.assertEqual(3, meta["header_candidate"]["row"])
        self.assertEqual(["Transaction", "Rate", "%", "Column D"], columns)
        self.assertEqual([1, 2, 3, 4], [r[0] for r in rows])
        self.assertEqual("=1/0", meta["header_evidence"]["unavailable_cells"]["D3"])
        self.assertEqual(["ambiguous_section", "ambiguous_section", "ambiguous_header"],
                         [r[2]["row_role"] for r in rows[:3]])
        self.assertEqual(3, meta["ambiguous_structure_count"])

    def test_numeric_only_grid_retains_all_rows(self):
        columns, meta, rows = self.grid([(1, ["1", "2"], {}), (2, ["3", "4"], {})])
        self.assertEqual(["Column A", "Column B"], columns)
        self.assertIsNone(meta["header_row"])
        self.assertEqual([1, 2], [r[0] for r in rows])
        self.assertEqual(0, meta["ambiguous_structure_count"])


class HeaderlessIndexTests(unittest.TestCase):
    def test_real_csv_and_xlsx_index_keep_the_same_record_population(self):
        from openpyxl import Workbook
        from getittaxed import sources

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / "SOURCE"
            folder.mkdir()
            (folder / "export.csv").write_text("T-1,12.50\nT-2,7.50\n", encoding="utf-8")
            book = Workbook()
            book.active.append(["T-1", 12.5])
            book.active.append(["T-2", 7.5])
            book.save(folder / "export.xlsx")
            book.close()
            result = sources.index_sources(folder, root / "cache")
            self.assertEqual([], result["errors"])
            sources.verify_inventory_integrity(result)
            self.assertEqual(2, len(result["tables"]))
            for table in result["tables"]:
                with self.subTest(path=table["path"]):
                    rows = list(sources.iter_records(result, table["id"]))
                    structural = list(sources.iter_structural_records(result, table["id"]))
                    self.assertIsNone(table["metadata"]["header_row"])
                    self.assertEqual(2, table["row_count"])
                    self.assertEqual([1, 2], [r["row"] for r in rows])
                    self.assertEqual("T-1", rows[0]["values"]["Column A"])
                    self.assertEqual(Decimal("20.00"), sum(Decimal(r["values"]["Column B"]) for r in rows))
                    self.assertEqual([(1, "ambiguous_header")],
                                     [(r["row"], r["evidence"]["row_role"]) for r in structural])


if __name__ == "__main__":
    unittest.main()
