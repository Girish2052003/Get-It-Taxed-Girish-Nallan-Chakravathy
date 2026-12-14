"""Known-answer and native spreadsheet oracles for the added audit formulas."""
import copy
from decimal import Decimal
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from getittaxed import execution, expressions, publication, workbooks
from getittaxed.formula_functions import Area, Scalar
from getittaxed.formula_audit_extensions import FUNCTIONS

ENGINES = (expressions.evaluate, expressions.evaluate_independent)

CASES = (
    ("DB(1000,100,3,1)", "536"),
    ("DB(1000,100,3,2)", "248.704"),
    ("DB(1000,125,3,1,6)", "250"),
    ("DB(1000,125,3,4,6)", "46.875"),
    ("VDB(1000,100,4,1,3,2,FALSE)", "375"),
    ("VDB(1000,0,4,0,4,1.5,FALSE)", "1000"),
    ("VDB(1000,0,4,3,4,1.5,FALSE)", "195.3125"),
    ("VDB(1000,0,4,0,4,1.5,TRUE)", "847.412109"),
    ("ISPMT(0.12,2,6,1200)", "-96"),
    ("ISPMT(0.12,0,6,1200)", "-144"),
    ("DAYS360(DATE(2026,1,31),DATE(2026,3,31),TRUE)", "60"),
    ("DAYS360(DATE(2026,1,15),DATE(2026,1,31),FALSE)", "16"),
    ("DAYS360(DATE(2026,1,31),DATE(2026,2,28),TRUE)", "28"),
    ("YEARFRAC(DATE(2024,1,1),DATE(2024,7,1),2)", "0.505556"),
    ("YEARFRAC(DATE(2024,1,1),DATE(2024,7,1),3)", "0.498630"),
    ("YEARFRAC(DATE(2024,1,31),DATE(2024,7,31),4)", "0.5"),
    ("YEARFRAC(DATE(2024,1,31),DATE(2024,7,31),0)", "0.5"),
    ("TRIMMEAN(C1:C4,0.5)", "2.5"),
    ("HARMEAN(E1:E3)", "1.714286"),
    ("MODE.SNGL(D1:D4)", "8"),
    ("MODE(D1:D4)", "8"),
    ("SUMX2MY2(A1:A4,B1:B4)", "-134"),
    ("SUMX2PY2(A1:A4,B1:B4)", "194"),
    ("SUMXMY2(A1:A4,B1:B4)", "54"),
)


def formula(body):
    return "=ROUND(" + ("_xlfn." if body.startswith("MODE.SNGL(") else "") + body + ",6)"


def create_workbook(path):
    book = Workbook()
    sheet = book.active
    for row in ((1, 3, 1, 8, 1), (2, 5, 2, 8, 2), (3, 7, 3, 4, 4), (4, 9, 100, 2, None)):
        sheet.append(row)
    for i, (body, _) in enumerate(CASES, 1):
        sheet.cell(i, 7, formula(body))
    book.save(path)
    book.close()


class AuditFormulaExtensions(unittest.TestCase):
    def test_exact_oracles_all_twelve_registered_names(self):
        bindings = {"x": Area((("1",), ("2",), ("3",), ("4",))),
                    "y": Area((("3",), ("5",), ("7",), ("9",))),
                    "z": Area((("1",), ("2",), ("3",), ("100",))),
                    "ranks": Area((("8",), ("8",), ("4",), ("2",))),
                    "harmonic": Area((("1",), ("2",), ("4",)))}
        refs = {"A1:A4": "x", "B1:B4": "y", "C1:C4": "z", "D1:D4": "ranks", "E1:E3": "harmonic"}
        self.assertEqual(FUNCTIONS, {body.split("(")[0] for body, _ in CASES})
        for body, expected in CASES:
            for reference, name in refs.items():
                body = body.replace(reference, name)
            for engine in ENGINES:
                with self.subTest(formula=body, engine=engine.__name__):
                    self.assertEqual(Decimal(expected), engine(formula(body), bindings))

    def test_exact_root_tie_partial_schedule_and_negative_day_count(self):
        for engine in ENGINES:
            for body, expected in (
                ("DB(10000,8765,1,1)", "1240"),  # exact .1235 half-up boundary
                ("DB(10000,8765.001,1,1)", "1230"),
                ("DB(10000,8764.999,1,1)", "1240"),
                ("DB(1000,0,5,2)", "0"),
                ("DB(1000,1000,5,1)", "0"),
                # Charges are 375, 234.375, 195.3125, 195.3125.
                # Straight line wins at the third year (390.625 / 2).
                ("VDB(1000,0,4,3,4,1.5,FALSE)", "195.3125"),
                ("VDB(1000,0,4,2,2,1.5,FALSE)", "0"),
                ("DAYS360(DATE(2026,3,31),DATE(2026,1,31),TRUE)", "-60"),
                ("YEARFRAC(DATE(2026,7,1),DATE(2026,1,1),4)", "0.5")):
                with self.subTest(body=body, engine=engine.__name__):
                    self.assertEqual(Decimal(expected), engine("=" + body, {}))

    def test_domains_missing_evidence_and_unverified_compatibility(self):
        env = {"a": Area((("1",), ("2",), ("3",))),
               "short": Area((("1",), ("2",))),
               "bad": Area((("1",), (Scalar("text", "2"),), ("3",))),
               "ties": Area((("1",), ("1",), ("2",), ("2",)))}
        for engine in ENGINES:
            for body in ("DB(100,0,0,1)", "DB(100,0,2,4)", "DB(100,0,2,1,13)",
                         "VDB(100,0,2,2,1)", "VDB(100,0,2,0,3)", "ISPMT(.1,2,2,100)",
                         "TRIMMEAN(a,1)", "HARMEAN(1,0)", "MODE.SNGL(a)", "SUMXMY2(a,short)",
                         "YEARFRAC(DATE(2024,1,1),DATE(2024,2,1),5)"):
                with self.subTest(body=body, engine=engine.__name__):
                    self.assertEqual(9, engine("=IFERROR(" + body + ",9)", env))
            for body in ("DB(100,0,1001,1)", "DB(100,120,2,1)", "VDB(100,0,2,0.5,1)",
                         "DAYS360(DATE(2024,2,29),DATE(2024,3,31),FALSE)",
                         "YEARFRAC(DATE(2024,1,1),DATE(2024,2,1),1)",
                         "SUMXMY2(a,bad)", "MODE(ties)", "TRIMMEAN(unknown,.5)"):
                with self.subTest(body=body, engine=engine.__name__), self.assertRaises(ValueError):
                    engine("=IFERROR(" + body + ",9)", env)

    def test_saved_workbook_formulas_caches_and_receipt_integrity(self):
        with tempfile.TemporaryDirectory() as work:
            source, out = Path(work) / "before.xlsx", Path(work) / "after.xlsx"
            create_workbook(source)
            original = source.read_bytes()
            context = {"scope": {}, "template_path": str(source), "upstream": {}}
            writes = []
            for n, (body, expected) in enumerate(CASES, 1):
                task = {"id": f"formula-{n}", "kind": "expression", "sheet": "Sheet",
                        "target": f"G{n}", "operation": {"excel_formula": formula(body)}, "depends_on": []}
                result = execution.execute_task(task, context)
                self.assertEqual("computed", result["status"], result)
                self.assertEqual(Decimal(expected), Decimal(result["value"]))
                self.assertTrue(execution.verify_task(task, result, context)["passed"])
                changed = copy.deepcopy(result)
                changed["writes"][0]["cached_value"] = "999999"
                self.assertFalse(execution.verify_task(task, changed, context)["passed"])
                writes.extend(result["writes"])
            workbooks.write_report(source, out, writes)
            self.assertTrue(publication.verify_saved_report(source, out, writes, [])["original_parts_preserved"])
            for data_only in (False, True):
                saved = load_workbook(out, data_only=data_only)
                try:
                    for n, (body, expected) in enumerate(CASES, 1):
                        actual = saved.active.cell(n, 7).value
                        self.assertEqual(Decimal(expected) if data_only else formula(body),
                                         Decimal(str(actual)) if data_only else actual)
                finally:
                    saved.close()
            self.assertEqual(original, source.read_bytes())


class NativeAuditFormulaExtensions(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("GETITTAXED_NATIVE_CALC_ORACLE"), "Set the installed native calculation oracle")
    def test_native_all_twelve_names_and_schedule_boundaries(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            out = root / "recalculated"
            out.mkdir()
            source = root / "audit-formulas.xlsx"
            create_workbook(source)
            subprocess.run([os.environ["GETITTAXED_NATIVE_CALC_ORACLE"],
                            "-env:UserInstallation=" + (root / "profile").as_uri(),
                            "--headless", "--norestore", "--nodefault", "--nofirststartwizard",
                            "--convert-to", "xlsx", "--outdir", str(out), str(source)],
                           capture_output=True, timeout=90, check=True)
            saved = load_workbook(out / source.name, data_only=True)
            try:
                for n, (body, expected) in enumerate(CASES, 1):
                    with self.subTest(formula=body):
                        self.assertEqual(Decimal(expected), Decimal(str(saved.active.cell(n, 7).value)))
            finally:
                saved.close()
