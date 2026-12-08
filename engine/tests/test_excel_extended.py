"""Known-answer Excel arithmetic; expected answers never use the evaluator."""
from decimal import Decimal
import unittest

from getittaxed import expressions
from getittaxed.formula_functions import Area, Scalar


class ExtendedFormulaTests(unittest.TestCase):
    def check_answers(self, cases, variables=None):
        for formula, expected in cases:
            for engine in (expressions.evaluate, expressions.evaluate_independent):
                with self.subTest(formula=formula, engine=engine.__name__):
                    self.assertEqual(expected, engine(formula, variables or {}))

    def test_rounding_sign_and_integer_arithmetic(self):
        self.check_answers([
            ('=ROUNDUP(-1.234,2)', Decimal('-1.24')),
            ('=ROUNDDOWN(-1.239,2)', Decimal('-1.23')),
            ('=TRUNC(-9.8)', Decimal('-9')),
            ('=INT(-9.1)', Decimal('-10')),
            ('=MOD(-3,2)', Decimal('1')),
            ('=MOD(3,-2)', Decimal('-1')),
            ('=QUOTIENT(-10,3)', Decimal('-3')),
            ('=MROUND(2.35,0.1)', Decimal('2.4')),
            ('=CEILING.MATH(-7.3,2)', Decimal('-6')),
            ('=CEILING.MATH(-7.3)', Decimal('-7')),
            ('=CEILING.MATH(-7.3,2,1)', Decimal('-8')),
            ('=FLOOR.MATH(-7.3,2)', Decimal('-8')),
            ('=FLOOR.MATH(7.3)', Decimal('7')),
            ('=FLOOR.MATH(-7.3,2,1)', Decimal('-6')),
            ('=SIGN(-0.02)', Decimal('-1')),
            ('=POWER(3,4)', Decimal('81')),
            ('=250*12.5%', Decimal('31.25')),
        ])

    def test_statistics_and_elementwise_product(self):
        variables = {'x': Area((('1',), ('2',), ('3',))),
                     'y': Area((('4',), ('5',), ('6',))),
                     'labels': Area(((Scalar('text', 'A'),), (Scalar('text', 'B'),), (Scalar('text', 'A'),)))}
        self.check_answers([
            ('=SUMPRODUCT(x,y)', Decimal('32')),
            ('=SUMSQ(x)', Decimal('14')),
            ('=MEDIAN(3,1,2,9)', Decimal('2.5')),
            ('=SMALL(x,2)', Decimal('2')),
            ('=LARGE(y,2)', Decimal('5')),
            ('=RANK.EQ(2,x,0)', Decimal('2')),
            ('=AVERAGEIF(labels,"a",y)', Decimal('5')),
            ('=AVERAGEIFS(y,x,">1",labels,"a")', Decimal('6')),
            ('=MINIFS(y,x,">1")', Decimal('5')),
            ('=MAXIFS(y,x,"<3")', Decimal('5')),
            ('=ROWS(x)+COLUMNS(y)', Decimal('4')),
        ], variables)

    def test_loan_and_depreciation_functions(self):
        self.check_answers([
            ('=PMT(0,12,1200)', Decimal('-100')),
            ('=ROUND(PMT(0.01,2,100),2)', Decimal('-50.75')),
            ('=ROUND(PV(0.1,2,-110),2)', Decimal('190.91')),
            ('=FV(0.1,2,-100)', Decimal('210')),
            ('=NPV(0.1,110,121)', Decimal('200')),
            ('=IPMT(0.1,1,2,100)', Decimal('-10')),
            ('=ROUND(PPMT(0.1,1,2,100),2)', Decimal('-47.62')),
            ('=SLN(1000,100,3)', Decimal('300')),
            ('=SYD(1000,100,3,1)', Decimal('450')),
            ('=IPMT(0.1,1,2,100,0,1)', Decimal('0')),
            ('=ROUND(IPMT(0.1,2,2,100,0,1),2)', Decimal('-4.76')),
            ('=ROUND(PPMT(0.1,2,2,100,0,1),2)', Decimal('-47.62')),
        ])

    def test_working_days_weekends_holidays_and_reverse_order(self):
        self.check_answers([
            ('=NETWORKDAYS("2024-01-01","2024-01-07")', Decimal('5')),
            ('=NETWORKDAYS("2024-01-07","2024-01-01")', Decimal('-5')),
            ('=NETWORKDAYS.INTL("2024-01-01","2024-01-07","0000110",DATE(2024,1,1))', Decimal('4')),
            ('=DAY(WORKDAY(DATE(2024,1,5),1))', Decimal('8')),
            ('=DAY(WORKDAY.INTL(DATE(2024,1,5),1,11))', Decimal('6')),
            ('=DAY(WORKDAY(DATE(2024,1,8),-1))', Decimal('5')),
            ('=WEEKDAY(DATE(2024,1,1),2)', Decimal('1')),
            ('=ISOWEEKNUM(DATE(2021,1,1))', Decimal('53')),
        ])

    def test_text_cleaning_search_and_explicit_decimal_format(self):
        self.check_answers([
            ('=SUBSTITUTE("ab-ab","ab","X",2)', 'ab-X'),
            ('=REPLACE("abcdef",3,2,"XY")', 'abXYef'),
            ('=FIND("B","aBc")', Decimal('2')),
            ('=SEARCH("b?","ABCd")', Decimal('2')),
            ('=SEARCH("~?","a?b")', Decimal('2')),
            ('=REPT("ab",3)', 'ababab'),
            ('=CONCAT("one","two")', 'onetwo'),
            ('=TEXTJOIN(" / ",TRUE,"one","","two")', 'one / two'),
            ('=NUMBERVALUE("1.234,50",",",".")', Decimal('1234.50')),
            ('=NUMBERVALUE("12.5%",".",",")', Decimal('0.125')),
            ('=TEXT(1234.5,"#,##0.00")', '1,234.50'),
            ('=TEXT(-0.125,"0.0%")', '-12.5%'),
            ('=TEXT(DATE(2024,2,29),"yyyy-mm-dd")', '2024-02-29'),
            ('=CLEAN("a\tB")', 'aB'),
            ('=PROPER("audit REPORT")', 'Audit Report'),
            ('=VALUE("12.50")', Decimal('12.50')),
        ])

    def test_error_handlers_and_lazy_selection_preserve_unknowns(self):
        self.check_answers([
            ('=IFERROR(1/0,7)', Decimal('7')),
            ('=IFNA(NA(),"absent")', 'absent'),
            ('=ISERROR(1/0)', True),
            ('=ISNA(NA())', True),
            ('=ISNUMBER("7")', False),
            ('=ISTEXT("7")', True),
            ('=ISLOGICAL(TRUE)', True),
            ('=N(TRUE)', Decimal('1')),
            ('=N("not numeric")', Decimal('0')),
            ('=T(12)', ''),
            ('=T("report")', 'report'),
            ('=IFS(FALSE,1,TRUE,2)', Decimal('2')),
            ('=SWITCH("b","a",1,"b",2,3)', Decimal('2')),
            ('=CHOOSE(2,1,2,1/0)', Decimal('2')),
        ])
        for engine in (expressions.evaluate, expressions.evaluate_independent):
            for formula in ('=IFERROR(missing,0)', '=IFERROR(SUM(unsupported),0)',
                            '=IFERROR(UNKNOWN_FUNCTION(1),0)', '=IFNA(1/0,0)'):
                with self.subTest(formula=formula), self.assertRaises(ValueError):
                    engine(formula, {})

    def test_invalid_shapes_types_and_resource_exhaustion_are_not_hidden(self):
        for formula in ('=TEXT(1,"unknown")', '=REPT("x",32768)', '=WORKDAY(1,1000000000)',
                        '=MROUND(2,-1)', '=PMT(0,0,100)', '=SMALL(2,0)',
                        '=NUMBERVALUE("1.2.3",".",",")', '=NETWORKDAYS.INTL(1,10,"1111111")'):
            for engine in (expressions.evaluate, expressions.evaluate_independent):
                with self.subTest(formula=formula), self.assertRaises(ValueError):
                    engine(formula, {})

    def test_only_explicit_verified_blanks_receive_excel_blank_semantics(self):
        inputs = {'blank': Scalar('blank', None), 'cells': Area(((Scalar('blank', None),),
                  (Scalar('text', ''),), (Scalar('text', 'data'),), ('2',)))}
        self.check_answers([
            ('=COUNTBLANK(cells)', Decimal('2')),
            ('=COUNTA(cells)', Decimal('3')),
            ('=COUNT(cells)', Decimal('1')),
            ('=SUM(cells)', Decimal('2')),
            ('=SUM(blank)', Decimal('0')),
            ('=ISBLANK(blank)', True),
            ('=blank', Decimal('0')),
            ('=blank+3', Decimal('3')),
            ('=COUNTIF(cells,"")', Decimal('2')),
        ], inputs)
        for engine in (expressions.evaluate, expressions.evaluate_independent):
            with self.assertRaises(ValueError):
                engine('=IFERROR(unknown,0)', {'unknown': None})

    def test_percentage_literals_keep_original_provenance(self):
        info = expressions.inspect_expression('=amount*12.5%')
        self.assertEqual({'amount'}, info['variables'])
        self.assertEqual(['12.5'], info['numbers'])

    def test_conditional_extrema_include_verified_blanks_as_zero(self):
        values = {'positive': Area(((Scalar('blank', None),), ('5',))),
                  'negative': Area(((Scalar('blank', None),), ('-5',))),
                  'labels': Area(((Scalar('text', 'yes'),), (Scalar('text', 'yes'),))),
                  'empty': Area(((Scalar('blank', None),),))}
        self.check_answers([('=MINIFS(positive,labels,"yes")', Decimal('0')),
                            ('=MAXIFS(negative,labels,"yes")', Decimal('0')),
                            ('=SUMSQ(empty)', Decimal('0'))], values)


if __name__ == '__main__':
    unittest.main()
