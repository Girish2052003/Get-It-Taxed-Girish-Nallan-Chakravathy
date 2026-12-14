"""Independently checked HTML header paths, source coordinates and complete populations."""
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from getittaxed import sources, source_snapshots
from getittaxed.catalog_proof import verify_catalog
from engine.tests.verified_output_case import VerifiedOutputCase

HEADER = '''<thead>
<tr><th rowspan="3">ID</th><th colspan="2">Opening</th><th colspan="2">Closing</th></tr>
<tr><th rowspan="2">Units</th><th rowspan="2">Value</th><th colspan="2">Amounts</th></tr>
<tr><th>Net</th><th>Tax</th></tr>
</thead>'''
BODY = '''<tbody>
<tr><td>001</td><td>4</td><td>7.25</td><td>8.50</td><td>1.50</td></tr>
<tr><td>002</td><td>9</td><td>10.75</td><td>11.50</td><td>2.50</td></tr>
</tbody>'''
HTML = "<html><body><table>\n" + HEADER + "\n" + BODY + "</table></body></html>"


class HierarchicalHTMLSources(VerifiedOutputCase):
    def index(self):
        inv = sources.index_sources(self.source, self.root / "cache")
        verify_catalog(inv)
        return inv

    def test_three_level_header_paths_and_verified_saved_report(self):
        path = self.source / "ledger.htm"
        path.write_text(HTML, encoding="utf-8")
        inv = self.index()
        self.assertEqual([], inv["errors"])
        table, = inv["tables"]
        names = ["ID", "Opening / Units", "Opening / Value", "Closing / Amounts / Net", "Closing / Amounts / Tax"]
        self.assertEqual(names, table["columns"])
        meta = table["metadata"]
        self.assertEqual([1, 2, 3], meta["html_header_rows"])
        self.assertEqual(dict(zip(names, range(1, 6))), meta["column_positions"])
        self.assertEqual({"labels": ["Closing", "Amounts", "Net"], "anchors": [2, 5, 6], "column": 4},
                         meta["html_header_paths"][names[3]])
        self.assertEqual({"labels": ["ID"], "anchors": [0], "column": 1}, meta["html_header_paths"]["ID"])
        self.assertEqual({"row": 1, "column": 4, "physical_cell": 3, "rowspan": 1, "colspan": 2,
                          "text": "Closing", "line": 3}, meta["html_header_cells"][2])
        rows = list(sources.iter_records(inv, table["id"]))
        self.assertEqual([4, 5], [r["row"] for r in rows])
        self.assertEqual(["001", "002"], [r["values"]["ID"] for r in rows])
        self.assertEqual(["8.50", "11.50"], [r["values"][names[3]] for r in rows])
        self.assertEqual([{"row": 4, "column": col, "line": 8} for col in range(1, 6)],
                         rows[0]["evidence"]["html_cells"])
        self.book.active["A1"] = "Sum of [Closing / Amounts / Net] in C5"
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual(20, saved.active["C5"].value)
        finally:
            saved.close()
        self.assertEqual(inv["sha256"], self.index()["sha256"])

    def test_repeated_leaf_headings_across_two_distinct_tables(self):
        document = ("<table><thead><tr><th colspan='2'>Prior</th><th colspan='2'>Current</th></tr>"
                    "<tr><th>Units</th><th>Amount</th><th>Units</th><th>Amount</th></tr></thead>"
                    "<tr><td>1</td><td>20</td><td>2</td><td>30</td></tr></table>"
                    "<table><tr><th>Code</th><th>Amount</th></tr><tr><td>009</td><td>99</td></tr></table>")
        (self.source / "tables.html").write_text(document)
        inv = self.index()
        self.assertEqual([], inv["errors"])
        one, two = inv["tables"]
        self.assertEqual(["Prior / Units", "Prior / Amount", "Current / Units", "Current / Amount"], one["columns"])
        self.assertEqual(["Code", "Amount"], two["columns"])
        self.assertEqual("30", next(sources.iter_records(inv, one["id"]))["values"]["Current / Amount"])
        self.assertEqual("009", next(sources.iter_records(inv, two["id"]))["values"]["Code"])

    def test_invalid_span_and_late_table_failure_never_admit_partial_source(self):
        path = self.source / "bad.html"
        for variant in (
            HTML.replace('rowspan="3"', 'rowspan="4"', 1),
            HTML.replace('colspan="2"', 'colspan="0"', 1),
            HTML.replace("<th>Tax</th>", ""),
            HTML.replace("<th>Tax</th>", "<th>Net</th>"),
            HTML.replace("<thead>", "").replace("</thead>", ""),
            HTML.replace("<td>11.50</td>", "<td colspan='2'>11.50</td>"),
            HTML.replace("<td>002</td>", "<th>002</th>"),
            HTML.replace("<td>002</td>", "<td><script>1</script>002</td>"),
            HTML.replace("</body>", "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td></tr></table></body>"),
            HTML.replace("<th>Tax</th>", "<th><img src='http://invalid.invalid/a'></th>"),
        ):
            with self.subTest(variant=variant):
                path.write_text(variant)
                inv = self.index()
                self.assertEqual([], inv["tables"])
                self.assertTrue(inv["errors"])

    def test_historical_flat_reader_refusal_requires_new_capture(self):
        path = self.source / "old.html"
        path.write_text(HTML)
        def previous_reader(path):
            raise source_snapshots.UnsupportedSnapshot("Old reader accepts one flat header only")
            yield
        with patch.object(sources, "INDEX_VERSION", "v23"), patch.object(source_snapshots, "_html", previous_reader):
            old = self.index()
        self.assertEqual("unsupported", old["files"][0]["status"])
        sources.verify_inventory_integrity(old)
        with self.assertRaisesRegex(sources.SourceCompatibilityError, "html_header_geometry"):
            sources.verify_inventory_integrity(old, require_current_reader=True)
        current = self.index()
        self.assertEqual([], current["errors"])
        self.assertEqual(2, current["tables"][0]["row_count"])
