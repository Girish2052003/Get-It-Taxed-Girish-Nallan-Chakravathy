"""Financial numbers must not reopen as calendar results or elapsed time."""

from datetime import datetime, time as clock, timedelta
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles.numbers import BUILTIN_FORMATS
from openpyxl.utils.datetime import to_excel

from getittaxed import publication, workbooks
from getittaxed.number_formats import check_write_format
from getittaxed.service import Application


class TemporalOutputs(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.sheet = self.book.active
        self.master = self.root / "master.xlsx"
        self.report = self.root / "report.xlsx"

    def write(self, cell="B2", amount="40.5"):
        return dict(sheet=self.sheet.title, cell=cell, value=amount, kind="value", value_type="decimal")

    def test_numeric_type_boundary_across_all_known_builtin_styles(self):
        temporal = {*range(14, 23), 45, 46, 47}
        self.assertTrue(temporal <= BUILTIN_FORMATS.keys())
        for identity, pattern in BUILTIN_FORMATS.items():
            fields = {"number_format": pattern, "number_format_status": "resolved"}
            for value in ("-40.5", "0", "40.5"):
                with self.subTest(style=identity, value=value):
                    issue, _ = check_write_format(self.write(amount=value), fields)
                    expected = ("number_format_unsupported" if identity in temporal else
                                "percentage_unit" if identity in {9, 10} else None)
                    self.assertEqual(expected, issue and issue["category"], pattern)

    def test_keyed_amount_cannot_publish_as_a_date_or_taint_an_independent_result(self):
        source = self.root / "source"
        source.mkdir()
        (source / "records.json").write_text(json.dumps([
            {"Ref": "007", "Amount": "20.25"}, {"Ref": "007", "Amount": "20.25"},
            {"Ref": "7", "Amount": "6.25"},
        ]))
        self.sheet.append(["Ref", "Sum of Amount"])
        self.sheet.append(["007", "?"])
        self.sheet.append(["7", "?"])
        self.sheet["B2"].number_format = "yyyy-mm-dd"
        self.book.save(self.master)
        original = self.master.read_bytes()
        app = Application(self.root / "state")
        self.addCleanup(app.shutdown)
        for mode in ("deterministic", "hybrid", "agentic"):
            with self.subTest(mode=mode):
                params = dict(template_path=str(self.master), source_path=str(source),
                              output_dir=str(self.root / "reports"), execution_mode=mode, guided_output=True)
                requirements = None
                if mode == "agentic":
                    # Exercise agentic execution and publication with a fixed
                    # synthetic plan, without testing a live model's planning.
                    from getittaxed import sources
                    from getittaxed.deterministic import DeterministicPlanner
                    plan = DeterministicPlanner(self.root / "fixed").build(
                        workbooks.inspect_template(self.master), sources.index_sources(source, self.root / "cache"))
                    requirements = plan["requirement_manifest"]
                    path = self.root / "plan.json"
                    path.write_text(json.dumps(plan), encoding="utf-8")
                    params["plan_path"] = str(path)
                run = app.start(params, authored_requirements=requirements)["run_id"]
                stop = time.monotonic() + 90
                while run in app.active and time.monotonic() < stop:
                    time.sleep(.05)
                self.assertNotIn(run, app.active)
                record = app.record(run)
                self.assertEqual("partial", record["status"], record["issues"])
                self.assertTrue(any(i.get("category") == "number_format_unsupported" and
                                    "date" in i.get("reason", "") for i in record["issues"]), record["issues"])
                self.assertEqual(1, record["summary"]["unresolved_cells"])
                self.assertEqual(1, record["filled_cells"])
                for path in [*record["reports"], record["result_workbook"]]:
                    saved = load_workbook(path, data_only=True)
                    self.addCleanup(saved.close)
                    page = saved[self.sheet.title]
                    self.assertIsNone(page["B2"].value)
                    self.assertEqual("yyyy-mm-dd", page["B2"].number_format)
                    self.assertEqual(6.25, page["B3"].value)
                self.assertEqual(original, self.master.read_bytes())

    def test_temporal_formats_are_detected_in_the_effective_numeric_section(self):
        for code, amount in (("yyyy-mm-dd", "40.5"), ("mm-dd-yy", "0"), ("DD/MM/YYYY", "-2"),
                             ("hh:mm:ss", "12"), ("[hh]", "0.5"), ("[mm]:ss", "3"),
                             ("[s]", "6"), ("[$-409]mmm-yy", "12"), ("[$-F800]", "40"),
                             ("0.00;[Red]dd/mm/yy;0.00", "-12"), ("[>20]0.00;[h]:mm", "9"),
                             ("_x0079_yyy-mm-dd", "12"), (";;;", "40.5"),
                             ("[>=100]yyyy-mm-dd;0.00", "40.5"), ('0.00"M;D"', "40.5")):
            with self.subTest(format=code, amount=amount):
                self.sheet["B2"].number_format = code
                self.book.save(self.master)
                write = self.write(amount=amount)
                issue, = workbooks.number_format_issues(self.master, [write])
                self.assertEqual(("B2", "number_format_unsupported"), (issue["cell"], issue["category"]))
                self.assertIn("format", issue["reason"].lower())
                with self.assertRaisesRegex(ValueError, "Sheet!B2"):
                    workbooks.write_report(self.master, self.report, [write])
                self.assertFalse(self.report.exists())

    def test_literal_units_inactive_formats_and_text_dates_are_preserved(self):
        for code in ('0.00 "days"', r'0.00\m', '[$USD-409]#,##0.00', '0.00;[Red]dd/mm/yy;0.00',
                     '0.00 "elapsed [h]"', '0.00_s', '0.00";M;D"', '0.00E+00'):
            with self.subTest(format=code):
                self.sheet["B2"].number_format = code
                self.sheet["C2"].number_format = "yyyy-mm-dd"
                self.book.save(self.master)
                writes = [self.write(), dict(self.write("C2", "2024-02-29"), value_type="text")]
                self.assertEqual([], workbooks.number_format_issues(self.master, writes))
                workbooks.write_report(self.master, self.report, writes)
                publication.verify_saved_report(self.master, self.report, writes, [])
                saved = load_workbook(self.report, data_only=True)
                self.addCleanup(saved.close)
                self.assertEqual(40.5, saved.active["B2"].value)
                self.assertEqual("2024-02-29", saved.active["C2"].value)

    def test_inherited_formats_and_forged_numeric_cells_are_rechecked_from_disk(self):
        self.sheet.row_dimensions[3].number_format = "hh:mm"
        self.sheet.column_dimensions["D"].number_format = "yyyy-mm-dd"
        self.sheet["B2"].number_format = "yyyy-mm-dd"
        self.book.save(self.master)
        snapshot = workbooks.inspect_template(self.master)
        issues = workbooks.number_format_issues(snapshot, [self.write(cell) for cell in ("B3", "D2")])
        self.assertEqual(["row", "column"], [i["number_format_source"] for i in issues])
        for amount in ("40.5", Decimal("40.5"), 40):
            with self.subTest(amount=amount):
                write = self.write(amount=amount)
                if not isinstance(amount, str):
                    write.pop("value_type")
                with patch.object(workbooks, "check_write_format", return_value=(None, None)):
                    workbooks.write_report(self.master, self.report, [write])
                with self.assertRaisesRegex(ValueError, "Sheet!B2"):
                    publication.verify_saved_report(self.master, self.report, [write], [])

    def test_only_unchanged_matching_temporal_formulas_establish_a_numeric_time_unit(self):
        date = datetime(2024, 2, 29)
        serial = str(int(to_excel(date)))
        for formula, code, cache, expected in (
                ("=DATE(2024,2,29)", "yyyy-mm-dd", serial, date),
                ("=EOMONTH(DATE(2024,2,1),0)", "mm-dd-yy", serial, date),
                ("=TIME(12,0,0)", "hh:mm:ss", "0.5", clock(12)),
                ("=TIME(12,0,0)", "[h]:mm", "0.5", timedelta(hours=12))):
            with self.subTest(formula=formula, code=code):
                self.sheet["B2"] = formula
                self.sheet["B2"].number_format = code
                self.book.save(self.master)
                write = dict(self.write(amount=formula), kind="formula", cached_value=cache)
                self.assertEqual([], workbooks.number_format_issues(self.master, [write]))
                receipt = workbooks.write_report(self.master, self.report, [write])
                verified = publication.verify_saved_report(self.master, self.report, [write], [])
                self.assertEqual(receipt["number_format_checks"], verified["number_format_checks"])
                self.assertEqual(1, len(receipt["number_format_checks"]))
                saved = load_workbook(self.report, data_only=True)
                self.addCleanup(saved.close)
                self.assertEqual(expected, saved.active["B2"].value)
                for wrong in (dict(write, unit="fraction"), dict(write, value="=DATE(2000,1,1)"),
                              dict(write, cached_value="40.5")):
                    self.assertTrue(workbooks.number_format_issues(self.master, [wrong]))
        for formula in ("=SUM(10,30)", "=DATE(2024,1,1)-DATE(2023,1,1)", "=TIME(12,0,0)"):
            self.sheet["B2"] = formula
            self.sheet["B2"].number_format = "yyyy-mm-dd"
            self.book.save(self.master)
            write = dict(self.write(amount=formula), kind="formula", cached_value="40")
            self.assertTrue(workbooks.number_format_issues(self.master, [write]))
