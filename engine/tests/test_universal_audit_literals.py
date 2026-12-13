"""GIT-222 direct Excel literals must never retype a reference or generated instruction."""
import copy
import os
import subprocess
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from getittaxed import execution, expressions, publication, workbooks
from getittaxed.formula_functions import Area, Scalar
from openpyxl import Workbook, load_workbook

EVALUATORS = (expressions.evaluate, expressions.evaluate_independent)

# Microsoft Support, Calculation operators and precedence in Excel,
# https://support.microsoft.com/en-gb/excel/calculation-operators-and-precedence-in-excel
# Microsoft Support, COUNT function,
# https://support.microsoft.com/en-us/excel/functions/count-function
CASES = (
    ("=TRUE+1", 2),
    ('=1+"2"', 3),
    ('=2="2"', False),
    ('=COUNT(1,"2",TRUE)', 3),
    ('=COUNT("0",FALSE,"6",0)', 4),
    ('=COUNT(1,"2",FALSE,A1:B1)', 4),
    ('="2"+A1', 9),
    ('="1"+"2"', 3),
    ('="0"*9', 0),
    ('="2"/4', 0.5),
    ('="2"^3', 8),
    ('="2"*3+4', 10),
    ('=3-FALSE', 3),
    ('="2"+TRUE', 3),
    ('=TRUE+TRUE', 2),
    ('=TRUE/2', 0.5),
    ('="999999999999999"+0', 999999999999999),
    ('="2"=2', False),
    ('=2<>"2"', True),
    ('="2"<>2', True),
    ('=2<"2"', True),
    ('=2>"2"', False),
    ('=2<="2"', True),
    ('=2>="2"', False),
    ('=2="02"', False),
    ('=IF(2="2",1,2)', 2),
)


def create_fixture(path, cases):
    book = Workbook()
    book.active.append([7, "2", True, "007"])
    for formula, _ in cases:
        book.active.append([formula])
    book.save(path)
    book.close()


def task_for(index, formula):
    return {"id": f"literal-{index}", "kind": "expression", "sheet": "Sheet", "target": f"A{index}",
            "operation": {"excel_formula": formula}, "depends_on": []}


class ExcelLiteralTests(unittest.TestCase):
    def test_literal_arithmetic_counts_and_comparisons(self):
        bindings = {"A1": Scalar("n", "7"), "pair": Area(((Scalar("n", "7"), Scalar("text", "2")),))}
        for evaluate in EVALUATORS:
            for formula, expected in CASES:
                with self.subTest(evaluator=evaluate.__name__, formula=formula):
                    value = evaluate(formula.replace("A1:B1", "pair"), bindings)
                    self.assertIs(type(value), bool if type(expected) is bool else Decimal)
                    self.assertEqual(value, expected)
            self.assertEqual("2", evaluate('="2"', {}))
            self.assertEqual("2TRUE", evaluate('="2"&TRUE', {}))
            self.assertIs(evaluate('=ISNUMBER("2")', {}), False)
            self.assertEqual(0, evaluate('=IFERROR(1/"0",0)', {}))

    def test_only_direct_formula_operands_can_be_coerced(self):
        bindings = {"code": Scalar("text", "007"), "label": Scalar("s", "2"), "flag": Scalar("b", True)}
        for evaluate in EVALUATORS:
            for expression in (
                "TRUE+1", '1+"2"', '2="2"', 'COUNT(1,"2",TRUE)',
                '=code+1', '=label+1', '=label+"2"', '=flag+1', '=COUNT(code)', '=COUNT(label,TRUE)',
                '=1+LEFT("007",2)', '=IF(TRUE,"2","3")+1', '=1+(2=2)', '=2=label',
                '=IFERROR(1+label,0)', '=IFERROR(1+unknown,0)', '=IFERROR(1+"broken",0)',
                '=IFERROR(1+"2+3",0)', '=1+"007"', '=1+"1234567890123456"', '=1+"2.5"', '=1+"1,000"',
                '=1+"2e2"', '=1+" 2"', '=1+"$2"', '=1+"2%"', '=1+"٢"', '=1+""', '=1+"TRUE"',
                '=1/"0"', '=2^"101"', '=SUM(1,2)+LEFT("007",2)', '=AVERAGE("three")',
            ):
                with self.subTest(evaluator=evaluate.__name__, expression=expression), self.assertRaises(ValueError):
                    evaluate(expression, bindings)
            self.assertEqual("007", evaluate("=code", bindings))
            self.assertIs(evaluate('=code="007"', bindings), True)

    def test_generated_scalar_and_table_cannot_smuggle_uncited_constants_in_excel_mode(self):
        for expression in ("=amount+TRUE", '=amount+"2"', '=COUNT(amount,TRUE)', '=IF(FALSE,amount+TRUE,amount)',
                           '=IF(2="2",amount,amount)'):
            for kind, operation in (
                ("expression", {"expression": expression, "variables": {"amount": {"task": "upstream"}}}),
                ("table", {"columns": [{"heading": "New", "expression": expression}]}),
                ("table", {"columns": [], "relation": {"type": "project", "input": {"type": "source"},
                                                       "columns": [{"heading": "New", "expression": expression}]}}),
            ):
                task = {"id": "test", "sheet": "Sheet", "target": "C3", "kind": kind, "operation": operation}
                with self.subTest(expression=expression, kind=kind), self.assertRaisesRegex(
                    expressions.ExpressionError, "stored worksheet formula"
                ):
                    execution.validate_task_grounding(task, {}, template_cells={})

    def test_actual_xlsx_roundtrip_mutation_and_typed_reference_distinction(self):
        # Excel excludes both numeric text and Boolean references from COUNT.
        # This is deliberately separate from Calc, which counts referenced Booleans.
        cases = CASES + (('=COUNT(1,"2",TRUE,A1:D1)', 4),)
        blocked = (('=B1+1', None), ('=C1+"2"', None), ('=D1+1', None))
        with tempfile.TemporaryDirectory() as work:
            source, out = Path(work)/"input.xlsx", Path(work)/"saved.xlsx"
            create_fixture(source, cases + blocked)
            context = {"scope": {}, "template_path": str(source), "upstream": {}}
            writes = []
            for n, (formula, expected) in enumerate(cases + blocked, 2):
                task = task_for(n, formula)
                result = execution.execute_task(task, context)
                if expected is None:
                    self.assertEqual("unresolved", result["status"], result)
                    self.assertEqual([], result["writes"])
                    continue
                self.assertEqual("computed", result["status"], result)
                self.assertTrue(execution.verify_task(task, result, context)["passed"])
                forged = copy.deepcopy(result)
                forged["writes"][0]["cached_value"] = "987"
                self.assertFalse(execution.verify_task(task, forged, context)["passed"])
                writes.extend(result["writes"])
            changed = execution.execute_task(task_for(2, "=TRUE+2"), context)
            self.assertEqual("contradictory", changed["category"])
            workbooks.write_report(source, out, writes)
            publication.verify_saved_report(source, out, writes, [])
            for data_only in (True, False):
                saved = load_workbook(out, data_only=data_only)
                try:
                    for n, (formula, expected) in enumerate(cases + blocked, 2):
                        value = saved.active.cell(n, 1).value
                        self.assertEqual(expected if data_only else formula, value, formula)
                        if data_only and type(expected) is bool:
                            self.assertIs(type(value), bool)
                    self.assertEqual("007", saved.active["D1"].value)
                finally:
                    saved.close()

    @unittest.skipUnless(os.environ.get("GETITTAXED_NATIVE_CALC_ORACLE"), "Set the installed native calculation oracle")
    def test_recalculated_native_literal_cases(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            output = root / "recalculated"
            output.mkdir()
            source = root / "literals.xlsx"
            create_fixture(source, CASES)
            subprocess.run([os.environ["GETITTAXED_NATIVE_CALC_ORACLE"],
                            "-env:UserInstallation="+(root/"profile").as_uri(), "--headless", "--norestore",
                            "--nodefault", "--nofirststartwizard", "--convert-to", "xlsx", "--outdir",
                            str(output), str(source)], capture_output=True, timeout=90, check=True)
            native = load_workbook(output/source.name, data_only=True)
            try:
                for n, (formula, expected) in enumerate(CASES, 2):
                    with self.subTest(formula=formula):
                        observed = native.active.cell(n, 1).value
                        self.assertEqual(expected, observed)
                        self.assertEqual(type(observed) is bool, type(expected) is bool)
            finally:
                native.close()
