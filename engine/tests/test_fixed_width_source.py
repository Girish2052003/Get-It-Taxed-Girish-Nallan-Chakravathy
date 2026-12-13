"""Preserve OOXML identifier displays without financially rounding source values."""
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed import sources


class FixedWidthSources(unittest.TestCase):
    def test_pure_zero_masks_preserve_observed_identity_and_unformatted_lexeme(self):
        for native in (False, True):
            with self.subTest(native=native), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source = root / "incoming"
                source.mkdir()
                book = Workbook()
                sheet = book.active
                sheet.append(["Key","Units","Weight","Product"])
                for key in (6, "6", "0006", 0, 123456, -3, 5.25):
                    sheet.append([key, 7, 3.125, "Sample"])
                    sheet.cell(sheet.max_row, 1).number_format = "0000"
                    sheet.cell(sheet.max_row, 2).number_format = "00"
                    sheet.cell(sheet.max_row, 3).number_format = "0000.00"
                if native:
                    sheet.add_table(Table(displayName="Register", ref="A1:D8"))
                    sheet["G1"] = "Key"
                    sheet["H1"] = "More"
                    sheet["G2"] = 9
                    sheet["G2"].number_format = "000"
                    sheet["H2"] = 11
                book.save(source / "nested.xlsx")
                book.close()
                inventory = sources.index_sources(source, root / "cache")
                self.assertEqual([], inventory["errors"])
                table = next(t for t in inventory["tables"] if "Weight" in t["columns"])
                records = [r for r in sources.iter_records(inventory, table["id"]) if r["row"] >= 2]
                self.assertEqual(list(range(2, 9)), [r["row"] for r in records])
                self.assertEqual(["0006","6","0006","0000","123456","-3","5.25"],
                                 [r["values"]["Key"] for r in records])
                self.assertEqual(Decimal(49), sum(Decimal(r["values"]["Units"]) for r in records))
                self.assertEqual({"3.125"}, {r["values"]["Weight"] for r in records})
                self.assertEqual({"A2": {"stored":"6","mask":"0000"}, "B2": {"stored":"7","mask":"00"}},
                                 records[0]["evidence"]["fixed_width_cells"])
                self.assertNotIn("A3", records[1]["evidence"]["fixed_width_cells"])
                if native:
                    other = next(t for t in inventory["tables"] if "Weight" not in t["columns"])
                    extra = next(r for r in sources.iter_records(inventory, other["id"]) if r["row"] == 2)
                    self.assertEqual({"G2":{"stored":"9","mask":"000"}}, extra["evidence"]["fixed_width_cells"])
                sources.verify_inventory_integrity(inventory, require_current_reader=True)

    def test_exact_integral_lexemes_only(self):
        for raw, expected in (("4.000","0004"), ("30E-1","0003"), ("2.00001","2.00001"),
                              ("1e9999","1e9999"), ("-1","-1"), ("NaN","NaN"), ("0","0000")):
            with self.subTest(raw=raw):
                self.assertEqual(expected, sources._padded_integer(raw, 4))
