"""Known-value BIFF8 evidence and deliberately stale formula caches."""
import tempfile
import unittest
from pathlib import Path

import xlrd

from getittaxed import sources
from engine.tests.xls_fixture import record, workbook_bytes


class BinarySourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = self.root / "SOURCE"
        self.folder.mkdir()

    def index(self):
        result = sources.index_sources(self.folder, self.root / "cache")
        self.assertEqual([], result["errors"])
        sources.verify_inventory_integrity(result)
        return result

    def test_compound_binary_constants_dates_and_hidden_sheet_coordinates(self):
        cells = [("text", 3, 0, "ID"), ("text", 3, 2, "Amount"), ("text", 3, 3, "Day"),
                 ("text", 3, 4, "Enabled"), ("text", 4, 0, "00017"), ("number", 4, 2, 1.25),
                 ("date", 4, 3, 45351), ("boolean", 4, 4, True)]
        path = self.folder / "old-export.xls"
        path.write_bytes(workbook_bytes([{"name": "Entries", "cells": cells, "visibility": 1}]))
        # A separate public library API checks the independently generated file.
        with xlrd.open_workbook(path) as book:
            self.assertEqual("00017", book.sheet_by_index(0).cell_value(4, 0))
        result = self.index()
        table = result["tables"][0]
        rows = list(sources.iter_records(result, table["id"]))
        self.assertEqual(("Entries", None), (table["sheet"], table["metadata"]["header_row"]))
        self.assertEqual(4, table["metadata"]["header_candidate"]["row"])
        self.assertEqual([4, 5], [r["row"] for r in rows])
        self.assertEqual("ambiguous_header", rows[0]["evidence"]["row_role"])
        self.assertEqual((5, "00017", "1.25", "2024-02-29", True),
                         (rows[1]["row"], rows[1]["values"]["ID"], rows[1]["values"]["Amount"],
                          rows[1]["values"]["Day"], rows[1]["values"]["Enabled"]))
        self.assertEqual(1, table["metadata"]["sheet_visibility"])

    def test_numeric_string_boolean_formula_caches_are_unavailable(self):
        cells = [("text", 0, 0, "ID"), ("text", 0, 1, "Amount"),
                 ("text", 1, 0, "a"), ("formula", 1, 1, 999),
                 ("text", 2, 0, "b"), ("formula", 2, 1, "old answer"),
                 ("text", 3, 0, "c"), ("formula", 3, 1, True)]
        path = self.folder / "caches.xls"
        path.write_bytes(workbook_bytes([{"name": "Entries", "cells": cells}]))
        with xlrd.open_workbook(path) as book:
            self.assertEqual([999, "old answer", 1], [book.sheet_by_index(0).cell_value(r, 1) for r in range(1, 4)])
        result = self.index()
        rows = list(sources.iter_records(result, result["tables"][0]["id"]))
        self.assertEqual([1, 2, 3, 4], [r["row"] for r in rows])
        self.assertEqual("ambiguous_header", rows[0]["evidence"]["row_role"])
        for row in rows[1:]:
            self.assertIsNone(row["values"]["Amount"])
            unavailable = row["evidence"]["unavailable_fields"]["Amount"]
            self.assertEqual("unsupported", unavailable["category"])
            self.assertEqual("B" + str(row["row"]), unavailable["cell"])

    def test_formula_only_rows_and_stored_errors_are_retained(self):
        cells = [("text", 0, 0, "Amount"), ("formula", 2, 0, 100), ("error", 3, 0, 7)]
        (self.folder / "unavailable.xls").write_bytes(workbook_bytes([{"name": "Values", "cells": cells}]))
        result = self.index()
        rows = list(sources.iter_records(result, result["tables"][0]["id"]))
        self.assertEqual([1, 3, 4], [r["row"] for r in rows])
        self.assertEqual("Amount", rows[0]["values"]["Amount"])
        self.assertEqual("ambiguous_header", rows[0]["evidence"]["row_role"])
        self.assertEqual(["unsupported", "processing_failure"],
                         [r["evidence"]["unavailable_fields"]["Amount"]["category"] for r in rows[1:]])

    def test_duplicate_cell_cannot_disguise_a_formula_as_a_constant(self):
        cells = [("text", 0, 0, "ID"), ("text", 0, 1, "Amount"),
                 ("text", 1, 0, "a"), ("formula", 1, 1, 999), ("number", 1, 1, 5)]
        (self.folder / "duplicate.xls").write_bytes(workbook_bytes([{"name": "Entries", "cells": cells}]))
        result = sources.index_sources(self.folder, self.root / "cache")
        self.assertEqual("processing_failure", result["files"][0]["status"])
        self.assertEqual([], result["tables"])
        self.assertIn("Repeated", result["errors"][0]["message"])

    def test_unordered_sparse_rows_and_merged_preamble_keep_physical_identity(self):
        cells = [("text", 0, 0, "Branch export"), ("text", 4, 0, "ID"), ("text", 4, 2, "Amount"),
                 ("text", 7, 0, "b"), ("number", 7, 2, 2.5),
                 ("text", 5, 0, "a"), ("number", 5, 2, 1.5)]
        (self.folder / "sparse.xls").write_bytes(workbook_bytes([{"name": "Rows", "cells": cells,
                                                               "merges": [(0, 0, 0, 2)]}]))
        result = self.index()
        table = result["tables"][0]
        rows = list(sources.iter_records(result, table["id"]))
        self.assertEqual([(1, "Branch export", None), (5, "ID", "Amount"), (6, "a", "1.5"), (8, "b", "2.5")],
                         [(r["row"], r["values"]["ID"], r["values"]["Amount"]) for r in rows])
        self.assertEqual(["ambiguous_section", "ambiguous_header"],
                         [r["evidence"]["row_role"] for r in rows[:2]])
        self.assertEqual(["A1:C1"], table["metadata"]["preamble"][0]["horizontal_merges"])

    def test_multiple_sheets_and_1904_epoch_have_separate_formula_coordinates(self):
        header = [("text", 0, 0, "ID"), ("text", 0, 1, "Day")]
        sheets = [{"name": "First", "cells": header + [("text", 1, 0, "a"), ("formula", 1, 1, 42)]},
                  {"name": "Second", "cells": header + [("text", 1, 0, "b"), ("date", 1, 1, 1)]}]
        (self.folder / "two.xls").write_bytes(workbook_bytes(sheets, date_system=1, compound=False))
        result = self.index()
        first, second = result["tables"]
        first_rows, second_rows = (list(sources.iter_records(result, t["id"])) for t in (first, second))
        self.assertEqual([1, 2], [r["row"] for r in first_rows])
        self.assertEqual([1, 2], [r["row"] for r in second_rows])
        self.assertIsNone(first_rows[1]["values"]["Day"])
        self.assertEqual("1904-01-02", second_rows[1]["values"]["Day"])

    def test_truncated_workbook_fails_instead_of_accepting_partial_rows(self):
        cells = [("text", 0, 0, "ID"), ("text", 0, 1, "Amount"),
                 ("text", 1, 0, "a"), ("number", 1, 1, 1.25)]
        raw = workbook_bytes([{"name": "Entries", "cells": cells}], compound=False)
        (self.folder / "truncated.xls").write_bytes(raw[:-6])
        result = sources.index_sources(self.folder, self.root / "cache")
        self.assertEqual("processing_failure", result["files"][0]["status"])
        self.assertEqual([], result["tables"])

    def test_encrypted_workbook_is_explicitly_unsupported(self):
        cells = [("text", 0, 0, "ID"), ("text", 0, 1, "Amount")]
        (self.folder / "protected.xls").write_bytes(workbook_bytes(
            [{"name": "Entries", "cells": cells}], global_records=record(0x002F, b"\x00\x00\x00\x00\x00\x00")))
        result = sources.index_sources(self.folder, self.root / "cache")
        self.assertEqual("unsupported", result["files"][0]["status"])
        self.assertEqual([], result["tables"])
        self.assertIn("Encrypted", result["files"][0]["error"])


if __name__ == "__main__":
    unittest.main()
