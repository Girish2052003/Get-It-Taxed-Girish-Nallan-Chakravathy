"""GIT-228 numeric clock formulas, epoch boundaries and actual XLSX replay."""
import copy
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from getittaxed import execution, expressions, publication, workbooks
from getittaxed.formula_functions import Scalar
from openpyxl import Workbook, load_workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900

EVALUATORS = (expressions.evaluate, expressions.evaluate_independent)
CLOCK = ("HOUR", "MINUTE", "SECOND")


class ClockFormulas(unittest.TestCase):
    def test_exact_fractions_rounding_and_date_components_in_both_epochs(self):
        for evaluate in EVALUATORS:
            for epoch in ("1900", "1904"):
                for h, m, s in ((0, 0, 0), (6, 0, 0), (23, 59, 59), (24, 0, 0), (25, 75, 90),
                                (1, -30, 0), (32767, 32767, 32767)):
                    with self.subTest(epoch=epoch, h=h, m=m, s=s):
                        clock = datetime(2000, 1, 1) + timedelta(hours=h, minutes=m, seconds=s)
                        builder = f"TIME({h},{m},{s})"
                        seconds = (clock.hour * 60 + clock.minute) * 60 + clock.second
                        self.assertEqual(seconds, evaluate(f"={builder}*86400", {}, date_system=epoch))
                        for year in (1926, 2000, 2100, 2126):
                            for fn, want in zip(CLOCK, (clock.hour, clock.minute, clock.second)):
                                formula = f"={fn}(DATE({year},3,1)+{builder})"
                                self.assertEqual(want, evaluate(formula, {}, date_system=epoch))
                self.assertEqual(Decimal(".25"), evaluate("=TIME(6,0,0)", {}, date_system=epoch))
                with self.assertRaisesRegex(ValueError, "explicit rounding"):
                    evaluate("=TIME(0,0,1)", {}, date_system=epoch)
                self.assertEqual(Decimal("0.000011574074"), evaluate("=ROUND(TIME(0,0,1),12)", {}, date_system=epoch))

    def test_numeric_serial_components_boundary_rounding_and_invalid_operands(self):
        cases = {"0.999999": (23, 59, 0), "0.5/86400": (0, 0, 1), "59.49/86400": (0, 0, 59),
                 "3599.90/86400": (0, 59, 0), "40000.125": (3, 0, 0), "0.0416666666666667": (1, 0, 0),
                 "0.0416666666666666": (1, 0, 0), "0.5": (12, 0, 0), "0.03125": (0, 45, 0)}
        for evaluate in EVALUATORS:
            for serial, parts in cases.items():
                for fn, want in zip(CLOCK, parts):
                    with self.subTest(serial=serial, fn=fn):
                        self.assertEqual(want, evaluate(f"={fn}({serial})", {}))
            self.assertEqual(42, evaluate("=IFERROR(TIME(-1,0,0),42)", {}))
            self.assertEqual(42, evaluate("=IFERROR(SECOND(-0.2),42)", {}))
            self.assertEqual(23, evaluate("=HOUR(2958465.99)", {}))
            self.assertEqual(23, evaluate("=HOUR(2957003.99)", {}, date_system="1904"))
            with self.assertRaises(ValueError):
                evaluate("=HOUR(2957004)", {}, date_system="1904")
            for invalid in ("TIME(12,1)", "TIME(1.5,0,0)", "TIME(0,0,32768)", "TIME(0,-1,50)",
                            "HOUR(-1)", "HOUR(2958466)", "MINUTE()", "SECOND(0,0)", "HOUR(TRUE)",
                            'HOUR("07:30:00")', "IFERROR(HOUR(unknown),9)", "IFERROR(MINUTE(unverified),9)"):
                with self.subTest(formula=invalid), self.assertRaises(ValueError):
                    evaluate("="+invalid, {"unverified": Scalar("s", "0.75")})

    def test_current_input_replay_tamper_and_saved_numeric_formula_cache(self):
        with tempfile.TemporaryDirectory() as work:
            source, out = Path(work)/"before.xlsx", Path(work)/"saved.xlsx"
            for epoch in (CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900):
                for raw, expected in ((0.125, 3), (0.25, 6)):
                    wb = Workbook()
                    wb.epoch = epoch
                    ws = wb.active
                    ws["A1"] = raw
                    ws["A1"].number_format = "hh:mm:ss"
                    formulas = ("=HOUR(A1)", "=MINUTE(TIME(25,75,90))", "=SECOND(TIME(25,75,90))", "=TIME(6,0,0)")
                    for n, formula in enumerate(formulas, 1):
                        ws[f"B{n}"] = formula
                    wb.save(source)
                    wb.close()
                    context = {"scope": {}, "template_path": str(source), "upstream": {}}
                    writes = []
                    for n, formula in enumerate(formulas, 1):
                        task = {"id": f"clock-{n}", "kind": "expression", "sheet": "Sheet",
                                "target": f"B{n}", "operation": {"excel_formula": formula}, "depends_on": []}
                        result = execution.execute_task(task, context)
                        self.assertEqual("computed", result["status"], result)
                        self.assertTrue(execution.verify_task(task, result, context)["passed"])
                        mutated = copy.deepcopy(result)
                        mutated["writes"][0]["cached_value"] = "999"
                        self.assertFalse(execution.verify_task(task, mutated, context)["passed"])
                        writes.extend(result["writes"])
                    workbooks.write_report(source, out, writes)
                    publication.verify_saved_report(source, out, writes, [])
                    for data, want in ((True, (expected, 16, 30, 0.25)), (False, formulas)):
                        saved = load_workbook(out, data_only=data)
                        try:
                            self.assertEqual(epoch, saved.epoch)
                            self.assertEqual(want, tuple(saved.active[f"B{n}"].value for n in range(1, 5)))
                        finally:
                            saved.close()

    @unittest.skipUnless(os.environ.get("GETITTAXED_NATIVE_CALC_ORACLE"), "Set the installed native calculation oracle")
    def test_native_clock_recalculation(self):
        values = ("0.999999", "0.5/86400", "59.49/86400", "3599.9/86400", "40000.125",
                  "TIME(25,75,90)", "TIME(1,-10,0)", "TIME(32767,32767,32767)", "TIME(0,0,90)",
                  "DATE(1926,1,1)+TIME(2,7,9)", "DATE(2126,12,31)+TIME(23,59,59)")
        formulas = [f"={fn}({serial})" for serial in values for fn in CLOCK]
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            output = root / "recalculated"
            output.mkdir()
            source = root / "clocks.xlsx"
            book = Workbook()
            for formula in formulas:
                book.active.append([formula])
            book.save(source)
            book.close()
            subprocess.run([os.environ["GETITTAXED_NATIVE_CALC_ORACLE"],
                            "-env:UserInstallation="+(root/"profile").as_uri(), "--headless", "--norestore",
                            "--nodefault", "--nofirststartwizard", "--convert-to", "xlsx", "--outdir",
                            str(output), str(source)], capture_output=True, timeout=90, check=True)
            native = load_workbook(output/source.name, data_only=True)
            try:
                for i, formula in enumerate(formulas, 1):
                    for evaluate in EVALUATORS:
                        with self.subTest(formula=formula):
                            self.assertEqual(native.active.cell(i, 1).value, evaluate(formula, {}))
            finally:
                native.close()
