"""One physical Excel data scan, compared with independent per-table scans."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.table import Table

from getittaxed import sources


@contextmanager
def separate_scans(sheet_rows, ranges):
    """Previous strategy: restart XML for every native body and the outside grid."""
    def native(first, last):
        for row in sheet_rows():
            if row[0] > last:
                break
            yield sources._outside_native_row(row, ranges) if row[0] < first else row

    yield native, lambda: (sources._outside_native_row(row, ranges) for row in sheet_rows())


class MultiTableScan(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "source"
        self.folder.mkdir()

    def capture(self, cache):
        inventory = sources.index_sources(self.folder, self.root / cache)
        self.assertEqual(inventory["errors"], [])
        sources.verify_inventory_integrity(inventory, require_current_reader=True)
        return [(t["sheet"], t["columns"], t["metadata"], t["row_count"],
                 list(sources.iter_records(inventory, t["id"])),
                 list(sources.iter_structural_records(inventory, t["id"]))) for t in inventory["tables"]]

    def test_adjacent_stacked_and_residual_rows_match_separate_scans(self):
        book = Workbook()
        ws = book.active
        ws["A1"] = "Source heading"
        ws.merge_cells("A1:C1")
        for pos, value in {
            "A3": "ID", "B3": "Net", "A4": 7, "B4": 0, "A5": 8, "B5": -2, "A6": "Total", "B6": "=SUM(B4:B5)",
            "E3": "Item", "F3": "Rate", "E4": "red", "F4": "#DIV/0!", "E5": "blue", "F5": False,
            "K4": "Side record", "K5": "=3+4", "A7": "Notes", "B7": "Unowned",
            "C9": "Reference", "D9": "Amount", "C10": "X", "C11": "Y", "D11": 11,
            "E13": "After", "F13": 0, "A20": "last",
        }.items():
            ws[pos] = value
        ws["D10"] = ArrayFormula("D10:D11", "=ROW(D10:D11)")
        ws["A4"].number_format = "000"
        ws["B18"].number_format = "000"
        # Deliberately use a relationship order unlike the physical positions.
        ws.add_table(Table(displayName="Later", ref="C9:D11"))
        ws.add_table(Table(displayName="LeftSide", ref="A3:B6", totalsRowCount=1))
        ws.add_table(Table(displayName="RightSide", ref="E3:F5"))
        book.save(self.folder / "sample.xlsx")
        book.close()
        with patch.object(sources, "_native_streams", separate_scans):
            expected = self.capture("reference")
        with patch.object(sources, "_worksheet_rows", wraps=sources._worksheet_rows) as scan:
            observed = self.capture("trial")
        self.assertEqual(scan.call_count, 1)
        self.assertEqual(observed, expected)
        later, left, right, outside = observed
        self.assertEqual([x["row"] for x in later[2]["preamble"]], [1, 4, 5, 7])
        self.assertEqual(left[4][0]["values"], {"ID": "007", "Net": "0"})
        self.assertEqual(left[5][0]["evidence"]["row_role"], "declared_total")
        self.assertEqual(right[4][0]["evidence"]["unavailable_fields"]["Rate"]["cell"], "F4")
        self.assertIs(right[4][1]["values"]["Rate"], False)
        self.assertIsNone(later[4][1]["values"]["Amount"])
        self.assertEqual([r["row"] for r in outside[4]], [1, 4, 5, 7, 13, 20])

    def test_scan_count_does_not_increase_with_tables_and_single_does_not_spool(self):
        for count in (1, 32):
            with self.subTest(count=count):
                book = Workbook()
                ws = book.active
                for index in range(count):
                    start = 1 + index * 3
                    ws.append(["Ref", "Amount"])
                    ws.append(["same", index])
                    ws.append(["same", index])
                    ws.add_table(Table(displayName=f"Block{index}", ref=f"A{start}:B{start+2}"))
                book.save(self.folder / "blocks.xlsx")
                book.close()
                with patch.object(sources, "_worksheet_rows", wraps=sources._worksheet_rows) as scan, \
                        patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connections:
                    tables = self.capture(f"cache-{count}")
                self.assertEqual(scan.call_count, 2 if count == 1 else 1)
                self.assertEqual(sum(call.args == ("",) for call in connections.call_args_list), int(count > 1))
                self.assertEqual([int(t[4][0]["values"]["Amount"]) for t in tables], list(range(count)))
                self.assertTrue(all(t[3] == 2 for t in tables))

    def test_trailing_residual_errors_and_formulas_keep_their_physical_columns(self):
        for count in (1, 2):
            with self.subTest(count=count):
                book = Workbook()
                ws = book.active
                ws.append(["Ref", "Amount"])
                ws.append(["X", 12])
                ws.add_table(Table(displayName="LeftSide", ref="A1:B2"))
                if count == 2:
                    ws["D1"], ws["E1"], ws["D2"], ws["E2"] = "SKU", "Rate", "A", 9
                    ws.add_table(Table(displayName="RightSide", ref="D1:E2"))
                ws["G3"] = "=B2+7"
                ws["K4"] = "#DIV/0!"
                book.save(self.folder / "outside.xlsx")
                book.close()
                tables = self.capture(f"residual-{count}")
                self.assertEqual(len(tables), count + 1)
                self.assertEqual(tables[0][4][0]["values"]["Amount"], "12")
                first, second = tables[-1][4]
                for row, key, location, category in ((first, "Column G", "G3", "unsupported"),
                                                      (second, "Column K", "K4", "processing_failure")):
                    evidence = row["evidence"]["unavailable_fields"][key]
                    self.assertEqual((evidence["cell"], evidence["category"]), (location, category))
                    self.assertIsNone(row["values"][key])

    def test_failed_or_interrupted_stream_closes_temporary_database(self):
        ranges = [(2, 1, 3, 1), (6, 1, 7, 1)]
        for failed in (False, True):
            with self.subTest(failed=failed):
                connection = sqlite3.connect("")
                def rows():
                    yield 2, ["A"], {}
                    if failed:
                        raise ValueError("unreadable row")
                with patch.object(sqlite3, "connect", return_value=connection), self.assertRaises(ValueError):
                    with sources._native_streams(rows, ranges) as (native, residual):
                        self.assertFalse(failed)
                        self.assertEqual(next(native(2, 3)), (2, ["A"], {}))
                        raise ValueError("consumer stopped")
                with self.assertRaises(sqlite3.ProgrammingError):
                    connection.execute("SELECT 1")
