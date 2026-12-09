"""An undeclared mixed-value first row must not vanish from a source population."""
import csv
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution, sources


class SourceHeaderBoundaryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()
        template = Workbook()
        template.active.title = "Report"
        template.active["A1"] = "Count the source transactions."
        self.template = self.root / "template.xlsx"
        template.save(self.template)

    def save(self, suffix, rows, *, native_table=False):
        path = self.incoming / ("export" + suffix)
        if suffix == ".csv":
            with path.open("w", encoding="utf-8", newline="") as handle:
                csv.writer(handle).writerows(rows)
        else:
            book = Workbook()
            for row in rows:
                book.active.append(row)
            if native_table:
                book.active.add_table(Table(displayName="DeclaredRows", ref=f"A1:B{len(rows)}"))
            book.save(path)
        inventory = sources.index_sources(self.incoming, self.root / "cache")
        self.assertEqual([], inventory["errors"])
        sources.verify_inventory_integrity(inventory)
        return inventory, inventory["tables"][0]

    def test_first_mixed_transaction_is_retained_and_its_role_is_unresolved(self):
        for suffix in (".csv", ".xlsx"):
            with self.subTest(suffix=suffix):
                # Each run has exactly one source file and fresh content.
                for path in self.incoming.iterdir():
                    path.unlink()
                inventory, table = self.save(suffix, [["Widget A", "10"], ["Widget B", "20"]])
                rows = list(sources.iter_records(inventory, table["id"]))
                self.assertEqual([1, 2], [row["row"] for row in rows])
                self.assertIsNone(table["metadata"]["header_row"])
                self.assertEqual(2, table["row_count"])
                amount = next(name for name, position in table["metadata"]["column_positions"].items() if position == 2)
                self.assertEqual(30, sum(int(row["values"][amount]) for row in rows))
                self.assertEqual("ambiguous_header", rows[0]["evidence"].get("row_role"))
                self.assertEqual(1, table["metadata"]["ambiguous_structure_count"])
                retained = list(sources.iter_structural_records(inventory, table["id"]))
                self.assertEqual([1], [row["row"] for row in retained])

    def test_uncertain_first_row_cannot_yield_a_verified_partial_count(self):
        inventory, table = self.save(".xlsx", [["Widget A", "10"], ["Widget B", "20"]])
        task = {"id": "Report!B1", "sheet": "Report", "target": "B1", "kind": "aggregate",
                "depends_on": [], "requirement_refs": [{"sheet": "Report", "cell": "A1",
                    "text": "Count the source transactions."}],
                "operation": {"table_id": table["id"], "aggregate": "count"}}
        result = execution.execute_task(task, {"inventory": inventory, "scope": {}, "template_path": str(self.template)})
        self.assertEqual("unresolved", result["status"], result)
        self.assertEqual("ambiguous", result["category"])
        self.assertEqual([], result["writes"])

    def test_declared_native_header_with_numeric_caption_is_preserved(self):
        inventory, table = self.save(".xlsx", [["Identifier", "2030"], ["A", "10"], ["B", "20"]], native_table=True)
        self.assertEqual(["Identifier", "2030"], table["columns"])
        self.assertEqual(2, table["row_count"])
        self.assertEqual([2, 3], [row["row"] for row in sources.iter_records(inventory, table["id"])])

    def test_ordinary_text_headings_are_recognized_without_excluding_their_rows(self):
        inventory, table = self.save(".xlsx", [["Identifier", "Amount"], ["A", "10"], ["B", "20"]])
        self.assertEqual(["Identifier", "Amount"], table["columns"])
        self.assertIsNone(table["metadata"]["header_row"])
        self.assertEqual(1, table["metadata"]["header_candidate"]["row"])
        self.assertEqual(1, table["metadata"]["ambiguous_structure_count"])
        records = list(sources.iter_records(inventory, table["id"]))
        self.assertEqual([1, 2, 3], [row["row"] for row in records])
        self.assertEqual({"Identifier": "Identifier", "Amount": "Amount"}, records[0]["values"])
        self.assertEqual("ambiguous_header", records[0]["evidence"]["row_role"])


if __name__ == "__main__":
    unittest.main()
