"""Known-answer text criteria and optional fresh native-office comparison.

The native test generates its workbook from these constant fixtures. It never
opens an original customer workbook or any macros, links or external data.
"""
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest

from getittaxed import expressions
from getittaxed.formula_functions import Area, Scalar


LABELS = ("Alpha", "aXpha", "a*pha", "a?pha", "a~pha", "alphabet", "[ab]",
          "a.pha", "~x", "x", "trail~", "line\nbreak", "other")
AMOUNTS = tuple(str(i) for i in range(1, len(LABELS) + 1))
CRITERIA_CASES = (
    ('=COUNTIF(labels,"a?pha")', Decimal(6)),
    ('=COUNTIF(labels,"a*ha")', Decimal(6)),
    ('=COUNTIF(labels,"a**h*")', Decimal(7)),
    ('=COUNTIF(labels,"a~*pha")', Decimal(1)),
    ('=COUNTIF(labels,"a~~pha")', Decimal(1)),
    ('=COUNTIF(labels,"*[*")', Decimal(1)),
    ('=COUNTIF(labels,"line?break")', Decimal(1)),
    ('=COUNTIF(labels,"~x")', Decimal(1)),
    ('=COUNTIF(labels,"*~")', Decimal(1)),
    ('=COUNTIF(labels,"<>a?pha")', Decimal(7)),
    ('=SUMIF(labels,"a?pha",amounts)', Decimal(23)),
    ('=SUMIF(labels,"a~?pha",amounts)', Decimal(4)),
    ('=SUMIFS(amounts,labels,"a?pha",amounts,">2")', Decimal(20)),
    ('=COUNTIFS(labels,"*?pha",amounts,">3")', Decimal(3)),
    ('=ROUND(AVERAGEIF(labels,"a?pha",amounts),2)', Decimal('3.83')),
    ('=AVERAGEIFS(amounts,labels,"a?pha",amounts,">2")', Decimal(5)),
    ('=MINIFS(amounts,labels,"a?pha")', Decimal(1)),
    ('=MAXIFS(amounts,labels,"a?pha")', Decimal(8)),
)
LOOKUP_CASES = (
    ('=MATCH("a?pha",labels,0)', Decimal(1)),
    ('=MATCH("a~*pha",labels,0)', Decimal(3)),
    ('=VLOOKUP("a~?pha",table,2,FALSE)', Decimal(4)),
    ('=HLOOKUP("a~~pha",horizontal,2,FALSE)', Decimal(5)),
    # XLOOKUP's default remains literal exact matching, including * and ?.
    ('=XLOOKUP("a?pha",labels,amounts)', Decimal(4)),
    ('=XLOOKUP("a?pha",labels,amounts,"absent",2)', Decimal(1)),
    ('=XLOOKUP("a?pha",labels,amounts,"absent",2,-1)', Decimal(8)),
    ('=XLOOKUP("a*pha",labels,amounts,"absent",0,-1)', Decimal(3)),
    ('=XLOOKUP("missing?",labels,amounts,"absent",2)', 'absent'),
    ('=IFNA(MATCH("missing?",labels,0),"absent")', 'absent'),
    ('=SEARCH("a~?","xxa?yy")', Decimal(3)),
    ('=SEARCH("[a]","xx[a]yy")', Decimal(3)),
)
PERCENTAGE_FORMAT_CASES = (
    ('=30/100', Decimal('0.30'), '0.00%', '30.00%'),
    ('=30/100*100', Decimal('30'), 'General', '3000.00%'),
)


def variables():
    labels = tuple(Scalar('text', value) for value in LABELS)
    return {'labels': Area(tuple((value,) for value in labels)),
            'amounts': Area(tuple((value,) for value in AMOUNTS)),
            'table': Area(tuple(zip(labels, AMOUNTS))),
            'horizontal': Area((labels, AMOUNTS))}


class WildcardFormulaTests(unittest.TestCase):
    def check_answers(self, cases, values=None):
        for expression, expected in cases:
            for evaluator in (expressions.evaluate, expressions.evaluate_independent):
                with self.subTest(expression=expression, evaluator=evaluator.__name__):
                    self.assertEqual(expected, evaluator(expression, values or variables()))

    def test_complete_text_criteria_patterns_have_known_financial_answers(self):
        self.check_answers(CRITERIA_CASES)

    def test_lookup_wildcards_preserve_explicit_modes_and_first_last_identity(self):
        self.check_answers(LOOKUP_CASES)

    def test_numeric_boolean_and_unknown_evidence_are_not_text_wildcard_matches(self):
        values = {'mixed': Area(((Scalar('text', 'a'),), ('7',), (True,),
                                (Scalar('blank', None),), (Scalar('text', ''),)))}
        self.check_answers((('=COUNTIF(mixed,"*")', Decimal(2)),
                            ('=COUNTIF(mixed,"?")', Decimal(1))), values)
        for evaluator in (expressions.evaluate, expressions.evaluate_independent):
            for expression in ('=COUNTIF(mixed,"<>a?")', '=COUNTIF(mixed,">a?")',
                               '=IFERROR(COUNTIF(unknown,"a?"),0)'):
                with self.subTest(expression=expression), self.assertRaises(ValueError):
                    evaluator(expression, {**values, 'unknown': None})

    def test_approximate_and_binary_search_remain_explicitly_unsupported(self):
        for evaluator in (expressions.evaluate, expressions.evaluate_independent):
            for expression in ('=VLOOKUP("a?pha",table,2,TRUE)', '=MATCH("a?pha",labels,1)',
                               '=XLOOKUP("a?pha",labels,amounts,"absent",-1)',
                               '=XLOOKUP("a?pha",labels,amounts,"absent",2,2)',
                               '=XLOOKUP(7,amounts,labels,"absent",2)'):
                with self.subTest(expression=expression), self.assertRaises(ValueError):
                    evaluator(expression, variables())

    def test_many_wildcards_do_not_create_exponential_regex_backtracking(self):
        pattern = '*a' * 64 + 'b'
        values = {'labels': Area(((Scalar('text', 'a' * 2000),),)), 'pattern': Scalar('text', pattern)}
        self.check_answers((('=COUNTIF(labels,pattern)', Decimal(0)),), values)

    def test_wildcard_resource_limit_cannot_be_hidden_as_a_zero(self):
        values = {'labels': Area(((Scalar('text', 'a'),),)),
                  'pattern': Scalar('text', '*' + 'a' * 32767)}
        for evaluator in (expressions.evaluate, expressions.evaluate_independent):
            with self.subTest(evaluator=evaluator.__name__), self.assertRaises(ValueError):
                evaluator('=IFERROR(COUNTIF(labels,pattern),0)', values)

    @unittest.skipUnless(os.environ.get('GETITTAXED_NATIVE_CALC_ORACLE'),
                         'Set GETITTAXED_NATIVE_CALC_ORACLE to an installed soffice executable')
    def test_generated_macro_free_workbook_matches_fresh_native_calculations(self):
        from openpyxl import Workbook, load_workbook
        from openpyxl.utils.cell import get_column_letter
        from openpyxl.workbook.defined_name import DefinedName
        from openpyxl.workbook.properties import CalcProperties

        executable = Path(os.environ['GETITTAXED_NATIVE_CALC_ORACLE']).resolve()
        self.assertTrue(executable.is_file(), 'The selected native oracle is not an executable file')
        version = subprocess.run([str(executable), '--version'], capture_output=True, text=True, timeout=15, check=True).stdout.strip()
        ordinary = CRITERIA_CASES + LOOKUP_CASES
        cases = ordinary + tuple((expression, expected) for expression, expected, _, _ in PERCENTAGE_FORMAT_CASES)
        with tempfile.TemporaryDirectory(prefix='getittaxed-native-formula-') as temporary:
            root = Path(temporary)
            output = root / 'calculated'
            output.mkdir()
            workbook = Workbook()
            data = workbook.active
            data.title = 'Data'
            horizontal = workbook.create_sheet('Horizontal')
            answers = workbook.create_sheet('Answers')
            for row, (label, amount) in enumerate(zip(LABELS, AMOUNTS), 1):
                data.cell(row, 1, label)
                data.cell(row, 2, int(amount))
                horizontal.cell(1, row, label)
                horizontal.cell(2, row, int(amount))
            for name, reference in {'labels': f"'Data'!$A$1:$A${len(LABELS)}",
                                    'amounts': f"'Data'!$B$1:$B${len(LABELS)}",
                                    'table': f"'Data'!$A$1:$B${len(LABELS)}",
                                    'horizontal': f"'Horizontal'!$A$1:${get_column_letter(len(LABELS))}$2"}.items():
                workbook.defined_names.add(DefinedName(name, attr_text=reference))
            for row, (expression, _) in enumerate(cases, 1):
                native_expression = expression
                for future_function in ('XLOOKUP', 'MINIFS', 'MAXIFS', 'IFNA'):
                    native_expression = native_expression.replace(future_function + '(', '_xlfn.' + future_function + '(')
                answers.cell(row, 1, native_expression)
            for row, (_, _, number_format, _) in enumerate(PERCENTAGE_FORMAT_CASES, len(ordinary) + 1):
                answers.cell(row, 1).number_format = number_format
                # The second value is deliberately in points: this independent
                # display oracle demonstrates why applying % scaling to30 would
                # show3000%, and why the publication unit guard must reject it.
                answers.cell(row, 2, '=TEXT(A' + str(row) + ',"0.00%")')
            workbook.calculation = CalcProperties(calcMode='auto', fullCalcOnLoad=True, forceFullCalc=True)
            source = root / 'generated-criteria.xlsx'
            workbook.save(source)
            arguments = [str(executable), '-env:UserInstallation=' + (root / 'profile').as_uri(),
                         '--headless', '--norestore', '--nodefault', '--nofirststartwizard',
                         '--convert-to', 'xlsx', '--outdir', str(output), str(source)]
            process = subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, start_new_session=os.name != 'nt')
            try:
                stdout, stderr = process.communicate(timeout=45)
            except subprocess.TimeoutExpired:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                   capture_output=True, timeout=10, check=False)
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=10)
                self.fail('Owned native calculation process exceeded its 45-second deadline')
            self.assertEqual(0, process.returncode, stdout + stderr)
            result_path = output / source.name
            self.assertTrue(result_path.is_file(), stdout + stderr)
            results = load_workbook(result_path, data_only=True)['Answers']
            receipt = {'engine': version, 'scope': 'generated macro-free criteria, lookups and percentage formats',
                       'input_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                       'output_sha256': hashlib.sha256(result_path.read_bytes()).hexdigest(), 'cases': []}
            for row, (expression, expected) in enumerate(cases, 1):
                actual = results.cell(row, 1).value
                if isinstance(expected, Decimal):
                    try:
                        actual = Decimal(str(actual))
                    except InvalidOperation:
                        # Keep a native Excel error visible in the per-case receipt;
                        # it is a failed comparison, never a zero or an omitted case.
                        pass
                with self.subTest(native_formula=expression):
                    self.assertEqual(expected, actual)
                receipt['cases'].append({'expression': expression, 'expected': str(expected),
                                         'actual': str(actual), 'matched': expected == actual})
            receipt['percentage_formats'] = []
            for row, (expression, _, expected_format, expected_display) in enumerate(PERCENTAGE_FORMAT_CASES, len(ordinary) + 1):
                actual_format, actual_display = results.cell(row, 1).number_format, results.cell(row, 2).value
                matched = expected_format == actual_format and expected_display == actual_display
                with self.subTest(native_percentage=expression):
                    self.assertEqual(expected_format, actual_format)
                    self.assertEqual(expected_display, actual_display)
                receipt['percentage_formats'].append({'expression': expression, 'expected_number_format': expected_format,
                    'actual_number_format': actual_format, 'expected_text_under_percentage_format': expected_display,
                    'actual_text_under_percentage_format': actual_display, 'matched': matched})
            self.check_answers(cases)
            receipt['passed'] = all(case['matched'] for case in [*receipt['cases'], *receipt['percentage_formats']])
            receipt['native_comparisons'] = len(receipt['cases'])
            receipt_path = os.environ.get('GETITTAXED_NATIVE_CALC_RECEIPT')
            if receipt_path:
                Path(receipt_path).write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    unittest.main()
