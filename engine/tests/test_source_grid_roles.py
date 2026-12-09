"""Portable examples of report exports with short bodies, headings and retained rollups."""
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed import sources


class SourceGridTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name, "incoming")
        self.folder.mkdir()
        self.cache = Path(tmp.name, "cache")

    def index(self):
        result = sources.index_sources(self.folder, self.cache)
        sources.verify_inventory_integrity(result)
        return result

    def test_short_and_empty_reports_with_longer_preambles(self):
        for name, body in (("few", True), ("none", False)):
            book = Workbook()
            sheet = book.active
            for i in range(13):
                sheet.append([f"Export label {i}"])
            sheet.append(["Identifier", "Units", "Net amount", "Note"])
            if body:
                sheet.append(["Q", 2, 4, "Sale"])
            book.save(self.folder / (name + ".xlsx"))
        result = self.index()
        self.assertEqual([], result["errors"])
        for t in result["tables"]:
            self.assertIsNone(t["metadata"]["header_row"])
            self.assertEqual(14, t["metadata"]["header_candidate"]["row"])
            self.assertEqual(13, len(t["metadata"]["preamble"]))
            self.assertEqual(["Identifier", "Units", "Net amount", "Note"], t["columns"])
            self.assertEqual(15 if t["path"] == "few.xlsx" else 14, t["row_count"])
            self.assertEqual(14, t["metadata"]["ambiguous_structure_count"])

    def test_grouped_numeric_headings_and_unavailable_caption_keep_actual_anchor(self):
        book = Workbook()
        sheet = book.active
        for row in (["Export"], [2023, None, 2024], ["Transaction", "Rate", "%", "=1/0"],
                    ["Item", 5, 6, 8]):
            sheet.append(row)
        for area in ("A1:D1", "A2:B2", "C2:D2"):
            sheet.merge_cells(area)
        book.save(self.folder / "grouped.xlsx")
        (self.folder / "dupes.csv").write_text("Name,Name\nAlpha,Beta\nGamma,Delta\n")
        result = self.index()
        t = next(t for t in result["tables"] if t["path"] == "grouped.xlsx")
        self.assertIsNone(t["metadata"]["header_row"])
        self.assertEqual(3, t["metadata"]["header_candidate"]["row"])
        self.assertEqual("=1/0", t["metadata"]["header_evidence"]["unavailable_cells"]["D3"])
        self.assertEqual(["Transaction", "Rate", "%", "Column D"], t["columns"])
        self.assertEqual(4, t["row_count"])
        other = next(t for t in result["tables"] if t["path"] == "dupes.csv")
        self.assertIsNone(other["metadata"]["header_row"])
        self.assertEqual(1, other["metadata"]["header_candidate"]["row"])
        self.assertEqual(3, other["row_count"])

    def test_wide_late_column_retained_with_exact_coordinate_and_consistent_shape(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["Ticket", "Sum"])
        for i in range(80):
            sheet.append([f"Item{i}", i])
        sheet["H78"] = "additional evidence"
        sheet["K79"] = "=1+2"
        book.save(self.folder / "long.xlsx")
        result = self.index()
        t = result["tables"][0]
        self.assertEqual(81, t["row_count"])
        self.assertEqual(11, len(t["columns"]))
        self.assertEqual(8, t["metadata"]["column_positions"]["Column H"])
        rows = list(sources.iter_records(result, t["id"]))
        self.assertIsNone(rows[0]["values"]["Column H"])
        self.assertEqual("additional evidence", next(r for r in rows if r["row"] == 78)["values"]["Column H"])
        self.assertEqual("K79", next(r for r in rows if r["row"] == 79)["evidence"]["unavailable_fields"]["Column K"]["cell"])

    def test_structural_labels_merged_sections_and_recurring_headers_keep_provenance(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["Export"])
        header = ["Group", "Entry", "Amount"]
        sheet.append(header)
        sheet.append(["North entries"])
        sheet.merge_cells("A3:C3")
        sheet.append(["A", "first", 10])
        sheet.append(["A", "second", 20])
        sheet.append(header)
        sheet.append(["Total", None, 30])
        sheet.append(["South entries"])
        sheet.merge_cells("A8:C8")
        sheet.append(["B", "Total", 8])  # A legitimate transaction whose description is Total.
        sheet.append(["Grand total", None, "=SUM(C4,C5,C9)"])
        book.save(self.folder / "stages.xlsx")
        result = self.index()
        t = result["tables"][0]
        rows = list(sources.iter_records(result, t["id"]))
        self.assertEqual(list(range(1, 11)), [r["row"] for r in rows])
        ordinary = [r for r in rows if not r["evidence"].get("row_role")]
        self.assertEqual([4, 5, 9], [r["row"] for r in ordinary])
        self.assertEqual(38, sum(int(r["values"]["Amount"]) for r in ordinary))
        self.assertTrue(all("section_row" not in r["evidence"] for r in rows))
        extra = list(sources.iter_structural_records(result, t["id"]))
        self.assertEqual([(1,"ambiguous_section"),(2,"ambiguous_header"),(3,"ambiguous_section"),(6,"ambiguous_header"),(7,"ambiguous_summary"),
                          (8,"ambiguous_section"),(10,"ambiguous_summary")],
                         [(r["row"], r["evidence"]["row_role"]) for r in extra])
        self.assertTrue(all(r["evidence"]["sha256"] == t["sha256"] and r["evidence"]["role_reason"] for r in extra))
        self.assertEqual("30", next(r for r in extra if r["row"] == 7)["values"]["Amount"])
        self.assertEqual("=SUM(C4,C5,C9)", extra[-1]["evidence"]["unavailable_cells"]["C10"])
        self.assertEqual([3, 8], [r["row"] for r in extra if r["evidence"].get("section_candidate")])
        self.assertEqual(7, t["metadata"]["ambiguous_structure_count"])

    def test_unreconciled_total_label_and_unlabelled_continuation_are_explicit(self):
        book = Workbook()
        for row in (["Export"], ["Reference", "Amount"], ["entry", 10], ["Total", 10], [None, 10], ["Total", 20]):
            book.active.append(row)
        book.save(self.folder / "sums.xlsx")
        result = self.index()
        t = result["tables"][0]
        self.assertEqual(5, t["metadata"]["ambiguous_structure_count"])
        self.assertEqual(6, t["row_count"])
        rows = list(sources.iter_records(result, t["id"]))
        self.assertEqual([1,2,3,4,5,6], [r["row"] for r in rows])
        self.assertEqual(["ambiguous_summary"] * 3, [r["evidence"]["row_role"] for r in rows[3:]])

    def test_ordinary_row_matching_total_or_header_and_standalone_sum_never_disappear(self):
        (self.folder / "ambiguous.csv").write_text("Vendor,Amount\nA,100\nTotal,100\nVendor,Amount\n")
        book = Workbook()
        sheet = book.active
        for row in (["Vendor", "Amount"], ["A", 5], [None, "=SUM(2,3)"], ["Total", "=SUM(2,3)"]):
            sheet.append(row)
        book.save(self.folder / "formulas.xlsx")
        result = self.index()
        for t in result["tables"]:
            self.assertEqual(4, t["row_count"])
            self.assertEqual(3, t["metadata"]["ambiguous_structure_count"])
            self.assertEqual([1,2,3,4], [r["row"] for r in sources.iter_records(result, t["id"])])

    def test_declared_native_total_preserves_its_evidence(self):
        book = Workbook()
        sheet = book.active
        for row in (["ID","Value"],["a",4],["b",7],["Total",11]):
            sheet.append(row)
        sheet.add_table(Table(displayName="Rows",ref="A1:B4",totalsRowCount=1))
        book.save(self.folder / "native.xlsx")
        result = self.index()
        t = result["tables"][0]
        self.assertEqual(2, t["row_count"])
        extra = list(sources.iter_structural_records(result, t["id"]))
        self.assertEqual((4, "11", "declared_total"),
                         (extra[0]["row"], extra[0]["values"]["Value"], extra[0]["evidence"]["row_role"]))

    def test_formula_backed_footer_with_additional_metadata_is_not_silent_detail(self):
        book = Workbook()
        for row in (["Export"], ["Transaction", "Description", "Amount", "Adjustment"],
                    ["T1", "Total energy", 10, 2], ["T2", "Ordinary entry", 20, 3],
                    ["Exported: 2026-03-31", "Total :", "=SUM(C3:C4)", "=SUM(D3:D4)"]):
            book.active.append(row)
        book.save(self.folder / "footer.xlsx")
        result = self.index()
        table = result["tables"][0]
        rows = list(sources.iter_records(result, table["id"]))
        self.assertEqual([1, 2, 3, 4, 5], [r["row"] for r in rows])
        self.assertNotIn("row_role", rows[2]["evidence"])
        self.assertEqual("ambiguous_summary", rows[-1]["evidence"].get("row_role"))
        self.assertEqual(3, table["metadata"]["ambiguous_structure_count"])
        self.assertEqual("Exported: 2026-03-31", rows[-1]["values"]["Transaction"])
        self.assertEqual("=SUM(C3:C4)", rows[-1]["evidence"]["unavailable_cells"]["C5"])
        retained = list(sources.iter_structural_records(result, table["id"]))
        self.assertEqual([1, 2, 5], [r["row"] for r in retained])

    def test_qualified_formula_footer_preserves_unreconciled_numeric_evidence(self):
        book = Workbook()
        for row in (["Export"], ["Item", "Quantity", "Amount"], ["A", 2, 10], ["B", 3, 20],
                    ["Total sale:", 999, "=SUM(C3:C4)"]):
            book.active.append(row)
        book.save(self.folder / "qualified.xlsx")
        result = self.index()
        table = result["tables"][0]
        rows = list(sources.iter_records(result, table["id"]))
        self.assertEqual("ambiguous_summary", rows[-1]["evidence"].get("row_role"))
        self.assertEqual("999", rows[-1]["values"]["Quantity"])
        self.assertEqual(5, table["row_count"])

    def test_total_named_transactions_with_partial_or_unrelated_formulas_remain_detail(self):
        book = Workbook()
        for row in (["Export"], ["Transaction", "Description", "Amount"],
                    ["T1", "Total care", 10], ["T2", "Standard", 20],
                    ["T3", "Total expense", "=SUM(C3:C3)"],
                    ["T4", "Total expense", "=SUM(10,20)"],
                    ["T5", "Totalitarian example", "=SUM(C3:C6)"]):
            book.active.append(row)
        book.save(self.folder / "transactions.xlsx")
        result = self.index()
        table = result["tables"][0]
        rows = list(sources.iter_records(result, table["id"]))
        self.assertEqual([1, 2, 3, 4, 5, 6, 7], [r["row"] for r in rows])
        self.assertEqual(["ambiguous_section", "ambiguous_header"],
                         [r["evidence"]["row_role"] for r in rows[:2]])
        self.assertTrue(all("row_role" not in r["evidence"] for r in rows[2:]))

    def test_owner_metadata_has_both_ansi_and_unicode_signature_not_just_name(self):
        display = "Test User"
        padded = display.ljust(54)
        buf = bytes([len(display)]) + padded.encode("cp1252") + len(display).to_bytes(2, "little") + padded.encode("utf-16le")
        (self.folder / "~$owner.xlsx").write_bytes(buf)
        (self.folder / "~$damaged.xlsx").write_bytes(b"not an excel workbook")
        (self.folder / "no_prefix.xlsx").write_bytes(buf)
        book = Workbook()
        book.active.append(["Key","Qty"])
        book.active.append(["item",7])
        book.save(self.folder / "~$genuine.xlsx")
        result = self.index()
        files = {f["path"]:f for f in result["files"]}
        self.assertEqual("non_source", files["~$owner.xlsx"]["status"])
        self.assertTrue(files["~$owner.xlsx"]["sha256"])
        self.assertEqual("indexed", files["~$genuine.xlsx"]["status"])
        self.assertEqual({"no_prefix.xlsx","~$damaged.xlsx"}, {e["path"] for e in result["errors"]})
        self.assertEqual(1, len(result["tables"]))


if __name__ == "__main__":
    unittest.main()
