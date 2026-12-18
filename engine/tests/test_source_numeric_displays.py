"""Stored Excel identifiers and calendar dates must not collapse into other keys."""
from inspect import GEN_CLOSED, getgeneratorstate
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.table import Table

from getittaxed import execution, sources


class NumericDisplays(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()
        self.path = self.incoming / "source.xlsx"

    def write(self, cases, *, native=True, epoch=CALENDAR_WINDOWS_1900):
        book = Workbook()
        book.epoch = epoch
        sheet = book.active
        sheet.append(["Ref", "Amount"])
        for i, (value, code) in enumerate(cases, 2):
            sheet.append([value, i])
            sheet.cell(i, 1).number_format = code
        if native:
            sheet.add_table(Table(displayName="Rows", ref=f"A1:B{sheet.max_row}"))
        book.save(self.path)
        book.close()

    def index(self):
        inventory = sources.index_sources(self.incoming, self.root / "cache")
        self.assertEqual([], inventory["errors"])
        table, = inventory["tables"]
        rows = [r for r in sources.iter_records(inventory, table["id"]) if r["row"] >= 2]
        return inventory, rows

    def amount_for(self, inventory, key):
        task = {"id": "Report!B2", "sheet": "Report", "target": "B2", "kind": "aggregate",
                "operation": {"type": "aggregate", "table_id": inventory["tables"][0]["id"],
                              "aggregate": "sum", "field": "Amount", "filters": [
                                  {"field": "Ref", "op": "eq", "value": key, "value_type": "exact"}]}}
        context = {"inventory": inventory, "scope": {}}
        result = execution.execute_task(task, context)
        return result, execution.verify_task(task, result, context)

    def test_exact_positive_and_zero_sections_for_ordinary_and_native_tables(self):
        cases = [
            (7, "000;-000", "007"),
            (7, "000;[Red](000)", "007"),
            (7, "[Blue]000;[Red](000);0000;@", "007"),
            (0, "000;[Red](000)", "000"),
            (0, "000;[Red](000);0000;@", "0000"),
            (0, '000;[Red](000);"-";@', "0"),
            (0, '000;"negative;amount";0000;@', "0000"),
            (7, "[>=10]000;[Blue]0000", "0007"),
            (12, "[>=10]000;[Blue]0000", "012"),
            (7, '000";";-000', "7"),
            (-7, "000;[Red](000)", "-7"),
            (7.5, "000;[Red](000)", "7.5"),
            (7, "000.00;[Red](000.00)", "7"),
            ("7", "000;-000", "7"),
            ("007", "000;-000", "007"),
        ]
        for native in (True, False):
            with self.subTest(native=native):
                self.write([(value, code) for value, code, _ in cases], native=native)
                inventory, rows = self.index()
                self.assertEqual([want for _, _, want in cases], [r["values"]["Ref"] for r in rows])
                self.assertEqual({"stored": "7", "mask": "000"},
                                 rows[0]["evidence"]["fixed_width_cells"]["A2"])
                self.assertEqual({"stored": "0", "mask": "0000"},
                                 rows[4]["evidence"]["fixed_width_cells"]["A6"])
                sources.verify_inventory_integrity(inventory, require_current_reader=True)

    def test_keyed_amounts_separate_padded_numeric_and_unpadded_text_identities(self):
        self.write([(7, "000;-000"), ("007", "General"), ("7", "General")])
        inventory, _ = self.index()
        for key, expected in (("007", "5"), ("7", "4")):
            result, check = self.amount_for(inventory, key)
            self.assertEqual(expected, result["value"], result)
            self.assertTrue(check["passed"], check)

    def test_fictitious_day_and_fraction_unavailable_with_original_coordinates(self):
        for native in (True, False):
            with self.subTest(native=native):
                self.write([(v, "yyyy-mm-dd") for v in (59, 60, 60.5, 61)] + [(60, "General")], native=native)
                inventory, rows = self.index()
                self.assertEqual(["1900-02-28", None, None, "1900-03-01", "60"],
                                 [r["values"]["Ref"] for r in rows])
                for row in rows[1:3]:
                    evidence = row["evidence"]["unavailable_fields"]["Ref"]
                    self.assertEqual("A" + str(row["row"]), evidence["cell"])
                    self.assertIn("1900-02-29", evidence["detail"])
                    with self.assertRaisesRegex(execution.EvidenceError, "1900-02-29"):
                        execution.require_value(row, "Ref")
                    self.assertEqual(str(row["row"]), execution.require_value(row, "Amount"))
                sources.verify_inventory_integrity(inventory, require_current_reader=True)

    def test_invalid_calendar_ref_does_not_contribute_to_the_previous_day(self):
        self.write([(59, "yyyy-mm-dd"), (60, "yyyy-mm-dd")])
        inventory, _ = self.index()
        # Hold both real readers to expose a leaked Windows handle on every
        # platform, independent of when the traceback is garbage collected.
        table, = inventory["tables"]
        records = sources.iter_records(inventory, table["id"])
        rows = sources.iter_rows(table, "records")
        self.addCleanup(rows.close)
        self.addCleanup(records.close)
        with patch.object(execution, "iter_records", return_value=records), \
                patch.object(sources, "iter_rows", return_value=rows):
            result, check = self.amount_for(inventory, "1900-02-28")
        self.assertEqual("unresolved", result["status"])
        self.assertEqual([], result["writes"])
        self.assertIn("1900-02-29", result["reason"])
        self.assertFalse(check["passed"])
        self.assertEqual(GEN_CLOSED, getgeneratorstate(records))
        self.assertEqual(GEN_CLOSED, getgeneratorstate(rows))
        self.write([(59, "yyyy-mm-dd"), (61, "yyyy-mm-dd")])
        inventory, _ = self.index()
        result, check = self.amount_for(inventory, "1900-02-28")
        self.assertEqual("2", result["value"])
        self.assertTrue(check["passed"], check)

    def test_1904_date_system_has_no_fictitious_day(self):
        self.write([(60, "yyyy-mm-dd"), (60.5, "yyyy-mm-dd hh:mm")], epoch=CALENDAR_MAC_1904)
        _, rows = self.index()
        self.assertEqual(["1904-03-01", "1904-03-01T12:00:00"], [r["values"]["Ref"] for r in rows])
        with patch.object(sources, "INDEX_VERSION", "v24"):
            prior, _ = self.index()
        sources.verify_inventory_integrity(prior, require_current_reader=True)

    def test_numeric_array_followers_do_not_invalidate_an_unaffected_v24_audit(self):
        self.write([(ArrayFormula("A2:A4", "=ROW(A2:A4)"), "General"),
                    (7, "000;-000"), (60, "yyyy-mm-dd")])
        with patch.object(sources, "INDEX_VERSION", "v24"):
            prior, rows = self.index()
        self.assertTrue(all(r["values"]["Ref"] is None for r in rows))
        sources.verify_inventory_integrity(prior, require_current_reader=True)

    def test_fictitious_day_compared_as_stored_before_float_conversion(self):
        self.assertTrue(sources._fictitious_date("60.99999999999999999999", CALENDAR_WINDOWS_1900))
        self.assertFalse(sources._fictitious_date("59.99999999999999999999", CALENDAR_WINDOWS_1900))

    def test_v24_readback_and_reuse_depend_on_actual_changed_cells(self):
        for value, code, feature in [
                (7, "000;-000", "fixed_width_numeric_display"),
                (60.5, "yyyy-mm-dd hh:mm", "fictitious_excel_date"),
                (7, "000", None), (1234, "000;-000", None), (7.5, "000;-000", None),
                (59, "yyyy-mm-dd", None), ("7", "000;-000", None),
                ("=3+4", "000;-000", None), (None, "000;-000", None)]:
            with self.subTest(value=value, code=code):
                self.write([(value, code)])
                # Reproduce the prior row interpretation as well as its cache identity.
                with patch.object(sources, "INDEX_VERSION", "v24"), \
                        patch.object(sources, "_zero_masks", return_value={1: 3} if code == "000" else {}), \
                        patch.object(sources, "_fictitious_date", return_value=False):
                    prior, rows = self.index()
                sources.verify_inventory_integrity(prior)
                if feature is None:
                    sources.verify_inventory_integrity(prior, require_current_reader=True)
                    continue
                with self.assertRaisesRegex(sources.SourceCompatibilityError, feature) as error:
                    sources.verify_inventory_integrity(prior, require_current_reader=True)
                self.assertEqual("A2", error.exception.details["dependency"]["cell"])
                fresh, current_rows = self.index()
                self.assertNotEqual(prior["sha256"], fresh["sha256"])
                self.assertNotEqual(rows[0]["values"]["Ref"], current_rows[0]["values"]["Ref"])
                sources.verify_inventory_integrity(fresh, require_current_reader=True)
                sources.verify_inventory_integrity(prior)
