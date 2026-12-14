"""Event choice must be independent of which source date is easiest to parse."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook, load_workbook

from getittaxed.analytics import analyze
from scripts.universal_acceptance import configure, host


class EventDateTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.data = self.root / "source"
        self.data.mkdir()
        self.output = self.root / "answer.xlsx"
        self.path = self.data / "facts.csv"

    def report(self, **args):
        return analyze(dict(source=str(self.data), frequency="daily", **args))

    def test_recognized_posting_and_regional_events_require_a_choice_even_with_format(self):
        for heading, spelling in (("Arrival Dt", "16/05/2026"), ("DispatchDate", "05/16/2026"),
                                  ("Booking_DT", "16.05.2026"), ("Delivery day", "16-05-2026"),
                                  ("RECEIPTDT", "2026/05/16"), ("Payout date", "2026-05-16"),
                                  ("Cleared timestamp", "16/05/2026 10:35")):
            for pattern in (None, "%d/%m/%Y"):
                with self.subTest(heading=heading, pattern=pattern):
                    self.path.write_text(f"Posting Date,Amount,{heading}\n2026-03-03,11,{spelling}\n")
                    with self.assertRaisesRegex(ValueError, "Multiple possible dates") as ctx:
                        self.report(date_format=pattern, export_path=str(self.output))
                    self.assertIn(heading, str(ctx.exception))
                    self.assertIn("Posting Date", str(ctx.exception))
                    self.assertIn("Date format", str(ctx.exception))
                    self.assertNotIn(spelling, str(ctx.exception))
                    self.assertFalse(self.output.exists())

    def test_competing_events_block_forecast_and_analytics_then_export_selected_basis(self):
        self.path.write_text("Invoice Dt,Posting Date,Amount\n16/05/2026,2026-03-03,12\n21/06/2026,2026-03-04,8\n")
        params = dict(mode="deterministic", source=str(self.path), frequency="daily", export_path=str(self.output))
        with host(self.root / "app") as call:
            configure(call)
            for action in ("analytics", "forecast"):
                with self.assertRaisesRegex(ValueError, "Multiple possible dates"):
                    call("workspace.run", action=action, **params)
                self.assertFalse(self.output.exists())
            result = call("workspace.run", action="analytics", date_column="Invoice Dt",
                          date_format="%d/%m/%Y", **params)["analytics"]
        self.assertEqual(result["date_basis"], {"column": "Invoice Dt", "format": "%d/%m/%Y", "selection": "date_column"})
        self.assertEqual(result["roles"]["date"], "Invoice Dt")
        self.assertEqual(result["series"], [{"date": "2026-05-16", "value": "12"},
                                            {"date": "2026-06-21", "value": "8"}])
        self.assertEqual(result["series_lineage"][-1]["cumulative"], "20")
        self.assertIsNone(result["series_lineage"][-1]["difference"])
        book = load_workbook(self.output, read_only=True)
        try:
            values = dict(book["Overview"].iter_rows(min_row=2, max_col=2, values_only=True))
            self.assertEqual(values["Date column"], "Invoice Dt")
            self.assertEqual(values["Date selection"], "date_column")
            self.assertEqual(values["Date format"], "%d/%m/%Y")
            self.assertEqual([r[0] for r in book["Time series"].iter_rows(min_row=2, values_only=True)],
                             ["2026-05-16", "2026-06-21"])
        finally:
            book.close()
        alternate = self.report(date_column="Posting Date", start="2026-03-04")
        self.assertEqual(alternate["series"], [{"date": "2026-03-04", "value": "8"}])
        self.assertEqual(alternate["excluded"], ["S1:2"])
        self.assertEqual(alternate["date_basis"]["format"], "auto")

    def test_native_calendar_and_text_date_stay_ambiguous_in_either_order(self):
        for order in (False, True):
            with self.subTest(reversed=order):
                book = Workbook()
                rows = (("BookedDt", "Service Date", "Amount"),
                        ("13/01/2026", date(2026, 3, 5), 14),
                        ("14/01/2026", date(2026, 3, 5), -4))
                for row in rows:
                    book.active.append(list(reversed(row)) if order else row)
                book.save(self.data / "activity.xlsx")
                book.close()
                with self.assertRaisesRegex(ValueError, "Multiple possible dates"):
                    self.report()
                explicit = self.report(roles={"date": "BookedDt"}, date_format="%d/%m/%Y")
                self.assertEqual(explicit["date_basis"]["selection"], "role")
                self.assertEqual([r["date"] for r in explicit["series"]], ["2026-01-13", "2026-01-14"])
                native = self.report(date_column="Service Date")
                self.assertEqual(native["series"], [{"date": "2026-03-05", "value": "10"}])
                self.assertEqual(native["series_lineage"][0]["evidence"], ["S1:2", "S1:3"])

    def test_blank_alternate_event_is_ignored_until_real_calendar_values_arrive(self):
        body = "Date,Warehouse.Entry.Date,Quantity\n18/05/2026,{},-1\n19/05/2026,{},4\n"
        self.path.write_text(body.format("", ""))
        qualified = self.report(date_format="%d/%m/%Y")
        self.assertEqual(qualified["date_basis"]["selection"], "header")
        self.assertEqual([r["date"] for r in qualified["series"]], ["2026-05-18", "2026-05-19"])
        self.path.write_text(body.format("16/04/2026", "16/04/2026"))
        with self.assertRaisesRegex(ValueError, "Multiple possible dates"):
            self.report(date_format="%d/%m/%Y")
        entry = self.report(date_column="Warehouse.Entry.Date", date_format="%d/%m/%Y")
        self.assertEqual(entry["series"], [{"date": "2026-04-16", "value": "3"}])
        self.assertEqual(entry["series_lineage"][0]["evidence"], ["S1:2", "S1:3"])

    def test_incomplete_event_does_not_vanish_and_selected_raw_dates_still_validate(self):
        self.path.write_text("Amount,Date,Collected dt\n1,2024-01-01,\n2,2024-01-02,29/02/2024\n")
        with self.assertRaisesRegex(ValueError, "Multiple possible dates"):
            self.report()
        with self.assertRaisesRegex(ValueError, "Invalid or ambiguous date at S1:2"):
            self.report(date_column="Collected dt", date_format="%d/%m/%Y")
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.report(date_column="Date", roles={"date": "Collected dt"})
        self.assertEqual(self.report(date_column="Date")["total"], "3")
        self.path.write_text("Amount,Date,Collected dt\n1,2024-01-01,31/02/2024\n")
        with self.assertRaisesRegex(ValueError, "Invalid or ambiguous date"):
            self.report(date_column="Collected dt", date_format="%d/%m/%Y")
        with self.assertRaisesRegex(ValueError, "four-digit year"):
            self.report(date_column="Collected dt", date_format="%d/%m/%y")
        with self.assertRaisesRegex(ValueError, "Invalid or ambiguous date"):
            self.report(date_column="Date", date_format="%d/%m/%Y")

    def test_unrelated_fields_and_lookup_dates_do_not_displace_or_block_fact_clock(self):
        self.path.write_text("Product,Date,Amount,Booking date code,Batch,Date format,Note,Review Day\n"
                             "A,2026-01-01,12,05/03/2026,05/03/2026,05/03/2026,2020-12-10,Friday\n")
        (self.data / "master.csv").write_text("Product,Dispatch Dt,Sale date\nA,13/04/2026,2026-08-01\n")
        report = self.report()
        self.assertEqual(report["date_basis"], {"column": "Date", "format": "auto", "selection": "header"})
        self.assertEqual(report["series"], [{"date": "2026-01-01", "value": "12"}])
        manual = self.report(date_column="Dispatch Dt", date_format="%d/%m/%Y")
        self.assertEqual(manual["series"], [{"date": "2026-04-13", "value": "12"}])

    def test_sole_candidate_and_undated_table_keep_their_semantics(self):
        self.path.write_text("Amount,Vehicle\n5,axle\n")
        plain = self.report()
        self.assertIsNone(plain["date_basis"])
        self.assertEqual(plain["series"], [])
        self.path.write_text("Amount,Observed on\n5,2026-01-03\n")
        inferred = self.report()
        self.assertEqual(inferred["date_basis"], {"column": "Observed on", "format": "auto", "selection": "inferred"})
        self.path.write_text("Amount,Service Dt\n5,03/04/2026\n")
        with self.assertRaisesRegex(ValueError, "Invalid or ambiguous date"):
            self.report()
        european = self.report(date_column="Service Dt", date_format="%d/%m/%Y")
        american = self.report(date_column="Service Dt", date_format="%m/%d/%Y")
        self.assertEqual(european["series"][0]["date"], "2026-04-03")
        self.assertEqual(american["series"][0]["date"], "2026-03-04")
