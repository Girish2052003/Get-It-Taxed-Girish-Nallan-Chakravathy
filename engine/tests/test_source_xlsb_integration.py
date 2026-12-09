"""Exercise the normal recursive catalog, provenance and atomic failure path."""
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from getittaxed import sources
from engine.tests.test_source_xlsb import package, sheet, row, text, real, formula, rec


class Binary12CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "SOURCE"
        self.folder.mkdir()
        self.cache = self.root / "cache"

    def test_recursive_catalog_preserves_file_identity_and_unavailable_formula(self):
        nested = self.folder / "nested" / "more"
        nested.mkdir(parents=True)
        body = row(0, 0, 2) + text(0, "ID") + text(1, "Amount") + text(2, "Calculated")
        body += row(4, 0, 2) + text(0, "00017") + real(1, 2.5) + formula(9, 2, struct.pack("<d", 777))
        first = package(self.folder / "export.XLSB", [sheet(body)])
        shutil.copyfile(first, nested / "duplicate.xlsb")
        inv = sources.index_sources(self.folder, self.cache)
        self.assertEqual([], inv["errors"])
        sources.verify_inventory_integrity(inv)
        self.assertEqual(2, len(inv["tables"]))
        self.assertEqual(2, len({t["id"] for t in inv["tables"]}))
        self.assertEqual(1, len({t["sha256"] for t in inv["tables"]}))
        self.assertEqual({"export.XLSB", "nested/more/duplicate.xlsb"}, {t["path"] for t in inv["tables"]})
        for table in inv["tables"]:
            self.assertEqual("BIFF12", table["metadata"]["binary_format"])
            records = list(sources.iter_records(inv, table["id"]))
            self.assertEqual([1, 5], [record["row"] for record in records])
            self.assertEqual("ambiguous_header", records[0]["evidence"]["row_role"])
            self.assertEqual({"ID": "ID", "Amount": "Amount", "Calculated": "Calculated"}, records[0]["values"])
            record = records[1]
            self.assertEqual(5, record["row"])
            self.assertEqual({"ID": "00017", "Amount": "2.5", "Calculated": None}, record["values"])
            issue = record["evidence"]["unavailable_fields"]["Calculated"]
            self.assertEqual(("C5", "unsupported"), (issue["cell"], issue["category"]))
        # A cached parse is reused without removing either physical source.
        again = sources.index_sources(self.folder, self.cache)
        self.assertEqual(inv["sha256"], again["sha256"])
        self.assertEqual({t["id"] for t in inv["tables"]}, {t["id"] for t in again["tables"]})

    def test_bad_second_sheet_cannot_leave_first_sheet_verified(self):
        valid = row(0, 0, 1) + text(0, "ID") + text(1, "Amount") + row(1, 0, 1) + text(0, "A") + real(1, 1)
        package(self.folder / "bad.xlsb", [sheet(valid), sheet(valid + rec(426))])
        inv = sources.index_sources(self.folder, self.cache)
        self.assertEqual([], inv["tables"])
        self.assertEqual("unsupported", inv["files"][0]["status"])
        self.assertIn("sheet-data record", inv["errors"][0]["message"])
        package(self.folder / "bad.xlsb", [sheet(valid), sheet(valid)[:-1]])
        inv = sources.index_sources(self.folder, self.cache)
        self.assertEqual([], inv["tables"])
        self.assertEqual("processing_failure", inv["files"][0]["status"])


if __name__ == "__main__":
    unittest.main()
