"""OOXML report boundaries, original physical references and count semantics."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook, load_workbook

from getittaxed.analytics import analyze
from getittaxed.analytics_input import COUNT_METRIC
from scripts.universal_acceptance import configure, host


class ReportBodyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "movements.xlsx"

    def report(self, changes=None, *, first=1, custom=None):
        book = Workbook()
        ws = book.active
        ws.title = "Observed activity Ω"
        for i, caption in enumerate(("Activity records", "All locations"), first):
            ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=7)
            ws.cell(i, 1, caption)
        ws.append(["Customer", "Quantity", "Amount", "Date", None, "Note", "Note"])
        ws.append(["West", 7, 0.125, "2024-02-28", "007", "other", "=1+1"])
        ws["G" + str(first+3)].data_type = "s"
        ws.append(["West", 7, 0.125, "2024-02-28", "007", "other", "=1+1"])
        ws["G" + str(first+4)].data_type = "s"
        ws.append(["East", -2, -0.125, "2024-02-29", "010", "a", "b"])
        ws.append(["Grand total", f"=SUM(B{first+3}:B{first+5})",
                   f"=SUM($C${first+3}:$C${first+5})", "Total no. of rows: 3"])
        for address, value in (changes or {}).items():
            ws[address] = value
        if custom:
            custom(ws)
        book.save(self.source)
        book.close()

    def query(self, **params):
        return analyze({"source": str(self.source), "dimension": "Customer", "metric": "Amount", **params})

    def test_exact_signed_values_physical_rows_and_saved_structural_evidence(self):
        self.report(first=19)
        original = hashlib.sha256(self.source.read_bytes()).hexdigest()
        target = self.root / "check.xlsx"
        with host(self.root / "app") as call:
            configure(call)
            result = call("workspace.run", mode="deterministic", action="analytics", source=str(self.source),
                          metric="Amount", dimension="Customer", export_path=str(target))
        self.assertFalse(result["routing"]["agent_attempted"])
        data = result["analytics"]
        self.assertEqual((data["total"], data["overview"]["quantity"], data["lines"]), ("0.125", "12", 3))
        self.assertEqual(data["overview"]["evidence"], ["S1:22", "S1:23", "S1:24"])
        self.assertEqual(data["sources"][0]["sha256"], original)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), original)
        layout = data["sources"][0]["layout"]
        self.assertEqual((layout["header_row"], layout["first_row"], layout["last_row"], layout["footer_row"]),
                         (21, 22, 24, 25))
        self.assertEqual(layout["unbound_columns"], ["E", "F", "G"])
        self.assertEqual(layout["sum_columns"], ["Quantity", "Amount"])
        roles = {r["cell"]: r["role"] for r in data["structural_evidence"]}
        self.assertEqual([roles[a] for a in ("A19", "E21", "E22", "F24", "G23", "C25")],
                         ["preamble", "heading", "unbound", "unbound", "unbound", "footer"])
        book = load_workbook(target, data_only=False)
        self.addCleanup(book.close)
        saved = list(book["Report structure"].values)
        self.assertEqual(len(saved)-1, len(roles))
        self.assertTrue(any("=SUM($C$22:$C$24)" in row for row in saved))
        self.assertTrue(any("=1+1" in row for row in saved))
        self.assertFalse(any(c.data_type == "f" for row in book["Report structure"] for c in row))

    def test_count_is_one_per_retained_observation_including_exact_repeats(self):
        self.report()
        result = self.query(metric=COUNT_METRIC, frequency="daily")
        self.assertEqual(result["metric_type"], "physical_row_count")
        self.assertEqual(result["series"], [{"date": "2024-02-28", "value": "2"},
                                             {"date": "2024-02-29", "value": "1"}])
        self.assertEqual([s["evidence"] for s in result["series_lineage"]], [["S1:4", "S1:5"], ["S1:6"]])
        window = self.query(metric=COUNT_METRIC, start="2024-02-29", end="2024-02-29")
        self.assertEqual(window["total"], "1")
        self.assertEqual(window["excluded"], ["S1:4", "S1:5"])
        for options in ({"duplicates": "exact"}, {"duplicates": "reject"}, {"currency_to": "USD"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.query(metric=COUNT_METRIC, **options)

    def test_count_alias_cannot_shadow_a_physical_field_or_be_spoofed(self):
        path = self.root / "ordinary.json"
        path.write_text(json.dumps([{"Count of Rows": 600, "Customer": "A", "Amount": 7}]))
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.query(source=str(path), metric=COUNT_METRIC)
        self.assertEqual(self.query(source=str(path), metric_type="physical_row_count")["metric_type"], "field")

    def test_reject_ambiguous_partial_or_nonlocal_boundaries(self):
        self.report()
        variants = ({"C7": "=SUM(C4:C5)"}, {"C7": "=SUM(C3:C6)"}, {"C7": "=SUM(B4:B6)"},
                    {"B7": "=SUM(B4:B6)+0"}, {"B7": "=SUBTOTAL(9,B4:B6)"}, {"C7": 99},
                    {"B7": "=SUM(B4:B6,B4)"}, {"B7": "='Other'!B5"}, {"C5": "=3+4"},
                    {"A7": "Unexplained"}, {"D7": "Total no. of rows: 2"}, {"D7": "New customer"},
                    {"A8": "outside", "B8": 4}, {"B5": 3, "C5": "100"}, {"A4": "Total"},
                    {"F3": "company", "G3": "Company"})
        for changes in variants:
            with self.subTest(changes=changes):
                self.report(changes)
                with self.assertRaises(ValueError):
                    self.query()

    def test_no_invented_business_fields_or_compaction_of_unknown_columns(self):
        self.report()
        for options in ({"dimension": "Note"}, {"metric": "Column E"}, {"duplicates": "exact"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.query(**options)

    def test_banners_and_body_must_be_contiguous_and_unmerged(self):
        for change in (lambda w: w.unmerge_cells("A1:G1"), lambda w: w.delete_rows(5),
                       lambda w: w.merge_cells("F4:F5"), lambda w: w.insert_rows(6),
                       lambda w: w.merge_cells("E5:F5")):
            with self.subTest(operation=change):
                self.report(custom=change)
                with self.assertRaises(ValueError):
                    self.query()

    def test_multiple_reports_cannot_be_combined_even_with_explicit_consolidation(self):
        self.report({"A1": "Company: North", "A2": "Currency: EUR"})
        self.source.rename(self.root / "other.xlsx")
        self.report({"A1": "Company: South", "A2": "Currency: USD"})
        for metric in ("Amount", COUNT_METRIC):
            for permission in (False, True):
                with self.subTest(metric=metric, permission=permission):
                    with self.assertRaisesRegex(ValueError, "one SUM-bounded"):
                        self.query(source=str(self.root), metric=metric, consolidate=permission)

    def test_conflicting_banners_and_subtotals_are_not_detail_records(self):
        for label in ("Subtotal West", "Grand Total West", "West sub-total", "Totals for West"):
            self.report({"A6": label, "B6": 14, "C6": 0.25})
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "[Tt]otal|structur"):
                self.query()
        self.report({"A1": "Company: West", "A2": "Organization: East"})
        with self.assertRaisesRegex(ValueError, "scope declarations"):
            self.query()
        for role in ("Company", "Branch", "Currency", "Unit"):
            self.report({"A1": role + ": West", "A3": role})
            with self.subTest(role=role), self.assertRaisesRegex(ValueError, "banner conflicts"):
                self.query(dimension=role, consolidate=True)
        self.report({"A1": "Company: West", "A3": "Company", "A6": "West"})
        observed = self.query(dimension="Company")
        self.assertEqual(observed["sources"][0]["layout"]["declared_scope"], {"company": "West"})
