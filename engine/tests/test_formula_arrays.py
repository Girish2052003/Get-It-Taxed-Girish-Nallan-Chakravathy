"""Dynamic formula computation through task planning, workbook checks and publication."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.table import Table

from getittaxed import execution, planning, publication, service, workbooks, requirements, expressions
from getittaxed.formula_arrays import normalize


class SpillTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src, self.dst = self.root / 'input.xlsx', self.root / 'report.xlsx'
        self.book = Workbook()
        self.sheet = self.book.active
        self.sheet.title = 'Test page'

    def plan(self):
        self.book.save(self.src)
        template = self.template = workbooks.inspect_template(self.src)
        plan = self.blueprint = {'version': 1, 'template_sha256': template['sha256'], 'tasks': [], 'scope': {},
                                 'requirement_manifest': requirements.make_manifest(template, []),
                                 'issues': [], 'cells': [
            {'sheet': page['name'], 'cell': c['address'],
             'kind': 'static' if c.get('value') is not None else 'blank', 'reason': 'Preserve template'}
            for page in template['sheets'] for c in page['cells']]}
        planning.attach_formula_dependencies(plan, template)
        planning.structural_plan_check(plan, template, {})
        self.policy = execution.build_cell_input_policy(plan, template)
        self.results = {}
        self.tasks = plan['tasks']
        self.context = {'template_path': str(self.src), 'scope': {}, 'cell_input_policy': self.policy,
                        'upstream': self.results}
        return self.tasks

    def execute(self):
        todo = self.plan().copy()
        while todo:
            task = next(t for t in todo if set(t['depends_on']) <= self.results.keys())
            result = execution.execute_task(task, self.context)
            self.assertEqual('computed', result['status'], result)
            verification = execution.verify_task(task, result, self.context)
            self.assertTrue(verification['passed'], verification)
            self.assertEqual([], publication._geometry_issues(self.template, result['writes'], task['id']))
            self.results[task['id']] = result
            todo.remove(task)

    def publish(self):
        self.execute()
        entries, writes, issues, _ = service.final_accountability(
            self.blueprint, self.template, {'results': self.results, 'issues': []})
        self.assertEqual([], issues)
        self.assertEqual({(w['sheet'],w['cell']) for w in writes},
                         {(e['sheet'],e['cell']) for e in entries if e['status'] == 'verified'})
        workbooks.write_report(self.src, self.dst, writes)
        publication.verify_saved_report(self.src, self.dst, writes, [])
        return load_workbook(self.dst, data_only=True)

    def test_numeric_spill_and_formula_references(self):
        self.sheet['D1'] = '=_xlfn.SEQUENCE(3,2,1.25,0.5)'
        self.sheet['H1'] = '=SUM(D1#)'
        self.sheet['H2'] = '=E3+1'
        summary = self.book.create_sheet('Summary')
        summary['A1'] = "=_xlfn.ANCHORARRAY('Test page'!$D$1)*2"
        summary['D1'] = "=SUM('Test page'!$D$1#)"
        report = self.publish()
        self.assertEqual(3.75, report.active['E3'].value)
        self.assertEqual(15, report.active['H1'].value)
        self.assertEqual(4.75, report.active['H2'].value)
        self.assertEqual(15, report['Summary']['D1'].value)
        self.assertEqual(7.5, report['Summary']['B3'].value)
        formula = load_workbook(self.dst).active['D1'].value
        self.assertEqual('D1:E3', formula.ref)
        self.assertEqual(self.sheet['D1'].value, formula.text)
        self.assertEqual(self.template['sha256'], workbooks.digest_file(self.src))

    def test_filtered_sort_unique(self):
        for i, (name, amount) in enumerate([('Z',12),('a',2),('Z',12),('a',3),('KK',0)], 1):
            self.sheet.cell(i,1,name)
            self.sheet.cell(i,2,amount)
        self.sheet['D1'] = '=_xlfn._xlws.SORT(_xlfn.UNIQUE(_xlfn._xlws.FILTER(A1:B5,B1:B5>2)),2,-1)'
        self.sheet['G1'] = '=TRANSPOSE(D1#)'
        self.sheet['G5'] = '=FILTER(A1:A5,B1:B5<0,"empty")'
        sheet = self.publish().active
        self.assertEqual(['Z',12,'a',3,'Z','a',12,3,'empty'],
                         [sheet[pos].value for pos in ('D1','E1','D2','E2','G1','H1','G2','H2','G5')])

    def test_refresh_cached_array_clears_stale_and_rebinds(self):
        self.sheet['D1'] = ArrayFormula('D1:D3', '=_xlfn.SEQUENCE(2,1,7)')
        self.sheet['D2'], self.sheet['D3'] = 9999, 9999
        self.sheet['H1'] = '=D2+SUM(D1#)'
        report = self.publish()
        self.assertEqual([],self.template['metadata']['unsupported'])
        self.assertEqual([7, 8, None, 23], [report.active[p].value for p in ('D1','D2','D3','H1')])
        self.assertEqual('D1:D2',load_workbook(self.dst).active['D1'].value.ref)
        planning.attach_formula_dependencies(self.blueprint, self.template)
        planning.structural_plan_check(self.blueprint, self.template, {})

    def test_single_cell_matrix_reductions_preserve_declared_formula_and_cache(self):
        for i, (qty, price) in enumerate([(2, 1.25), (3, 0.5), (-1, 0.75)], 1):
            self.sheet.cell(i, 1, qty)
            self.sheet.cell(i, 2, price)
        examples = (
            ('D1', '=SUM(A1:A3*B1:B3)', 3.25),
            ('D2:D2', '=SUMPRODUCT(A1:A3,B1:B3)', 3.25),
            ('D3', '=ROWS(_xlfn._xlws.FILTER(A1:B3,B1:B3>0.5,-1))', 2),
            ('D4:D4', '=COLUMNS(_xlfn._xlws.FILTER(A1:B3,A1:A3<0,-1))', 2),
            ('D5', '=ROWS(_xlfn.UNIQUE(_xlfn.SEQUENCE(3,2)))', 3),
            ('D6', '=COLUMNS(TRANSPOSE(B1:B3))', 3),
        )
        for ref, text, expected in examples:
            self.sheet[ref.split(':')[0]] = ArrayFormula(ref, text)
        self.sheet['F1'] = '=D1+D2'
        report = self.publish()
        stored = load_workbook(self.dst)
        try:
            self.assertEqual([], self.template['metadata']['unsupported'])
            self.assertEqual(6.5, report.active['F1'].value)
            for ref, text, expected in examples:
                pos = ref.split(':')[0]
                value = stored.active[pos].value
                self.assertEqual((text, ref), (value.text, value.ref))
                self.assertEqual(expected, report.active[pos].value)
        finally:
            stored.close()
            report.close()
        task = next(t for t in self.tasks if t['target'] == 'D1')
        result = self.results[task['id']]
        self.assertEqual(1, len(result['writes']))
        result['writes'][0]['spill_range'] = 'D1:D3'
        self.assertFalse(execution.verify_task(task, result, self.context)['passed'])
        self.assertTrue(execution.final_formula_issues(self.src, self.results, self.tasks, cell_policy=self.policy))
        with self.assertRaises(ValueError):
            workbooks.write_report(self.src, self.root / 'forged.xlsx', result['writes'])

    def test_closed_matrix_reduction_does_not_authorize_a_spill_reference(self):
        self.sheet['B1'] = ArrayFormula('B1', '=SUM(_xlfn.SEQUENCE(3))')
        self.sheet['C1'] = '=SUM(B1#)'
        tasks = self.plan()
        task = next(t for t in tasks if t['target'] == 'B1')
        value = execution.execute_task(task, self.context)
        self.assertEqual('6', value['value'])
        self.assertTrue(execution.verify_task(task, value, self.context)['passed'])
        self.results[task['id']] = value
        denied = execution.execute_task(next(t for t in tasks if t['target'] == 'C1'), self.context)
        self.assertEqual([], denied['writes'])
        self.assertIn('#REF!', denied['reason'])

    def test_matrix_shape_mismatch_and_unavailable_inputs_never_publish(self):
        for ref, text in [('D1:D2', '=ROWS(_xlfn.SEQUENCE(2,2))'),
                          ('D1', '=SUM(A1:A3*B1:B2)'),
                          ('D1', '=SUM(A1:A3*B1:B4)'),
                          ('D1', '=SUM(A1:A3*B1:B3)+0')]:
            with self.subTest(ref=ref, text=text):
                self.book = Workbook()
                self.sheet = self.book.active
                self.sheet.append([1, 2])
                self.sheet.append([3, 4])
                self.sheet.append([5, 6])
                self.sheet['D1'] = ArrayFormula(ref, text)
                self.sheet['D2'] = 9999
                task = self.plan()[0]
                result = execution.execute_task(task, self.context)
                self.assertEqual('unresolved', result['status'], result)
                self.assertEqual([], result['writes'])
                self.assertFalse(execution.verify_task(task, result, self.context)['passed'])
                self.assertEqual(9999, load_workbook(self.src).active['D2'].value)

    def test_empty_filter_scalar_shape_cannot_be_guessed_or_masked_by_iferror(self):
        self.sheet.append([99, 2])
        self.sheet.append([66, 4])
        fallback = '_xlfn._xlws.FILTER(A1:B2,B1:B2<0,-99)'
        self.sheet['D1'] = '=' + fallback
        self.sheet['D2'] = ArrayFormula('D2', '=ROWS(' + fallback + ')')
        self.sheet['D3'] = ArrayFormula('D3:D3', '=COLUMNS(' + fallback + ')')
        self.sheet['D4'] = '=IFERROR(ROWS(' + fallback + '),1)'
        for task in self.plan():
            result = execution.execute_task(task, self.context)
            if task['target'] == 'D1':
                self.assertEqual('-99', result['value'])
                self.assertTrue(execution.verify_task(task, result, self.context)['passed'])
            else:
                self.assertEqual('unsupported', result['category'])
                self.assertIn('empty FILTER', result['reason'])
                self.assertEqual([], result['writes'])

    def test_index_ref_error_is_distinct_from_unsupported_or_unavailable_coordinates(self):
        self.sheet.append([5, 8])
        self.sheet.append([7, 9])
        self.sheet['C1'] = '=1/0'
        formulas = ('=INDEX(A1:B2,3,2)', '=INDEX(A1:B2,1,3)', '=INDEX(A1:B1,3)',
                    '=IFERROR(INDEX(A1:B2,3,2),-9)', '=IFNA(INDEX(A1:B2,3,2),-9)',
                    '=IFERROR(INDEX(A1:B2,0,2),-9)', '=IFERROR(INDEX(A1:B2,-1,2),-9)',
                    '=IFERROR(INDEX(A1:B2,1.5,2),-9)', '=IFERROR(INDEX(A1:C2,9,2),-9)')
        for i, expr in enumerate(formulas, 1):
            self.sheet.cell(i, 4, expr)
        for task in self.plan():
            result = execution.execute_task(task, self.context)
            if task['target'] == 'D4':
                self.assertEqual('-9', result['value'])
                self.assertTrue(execution.verify_task(task, result, self.context)['passed'])
            else:
                self.assertEqual([], result['writes'], result)
                self.assertEqual(task['target'] in {'D1', 'D2', 'D3', 'D5'},
                                 result['reason'].startswith('#REF!:'), result)

    def test_final_independent_gate_and_partial_publication(self):
        self.sheet['A1'] = '=SEQUENCE(2,2)'
        self.execute()
        result = self.results[self.tasks[0]['id']]
        with self.assertRaisesRegex(ValueError,'Incomplete'):
            workbooks.write_report(self.src, self.dst, result['writes'][:-1])
        self.assertFalse(self.dst.exists())
        result['writes'][1]['value'] = '999'
        self.assertFalse(execution.verify_task(self.tasks[0], result, self.context)['passed'])
        found = execution.final_formula_issues(self.src, self.results, self.tasks, cell_policy=self.policy)
        self.assertEqual('final_formula_mismatch',found[0]['category'])

    def test_static_or_merged_collision(self):
        for blocker in ('text', 0, False, '=SUM(3)', '', 'merged'):
            with self.subTest(blocker=blocker):
                self.sheet['A1'] = '=SEQUENCE(2,2)'
                self.sheet['B2'] = None if blocker == 'merged' else blocker
                if blocker == 'merged':
                    self.sheet.merge_cells('B2:C2')
                task = self.plan()[0]
                result = execution.execute_task(task, self.context)
                self.assertEqual([],result['writes'])
                self.assertIn('#SPILL!',result['reason'])

    def test_growing_declared_array_cannot_claim_neighbor(self):
        self.sheet['A1'] = ArrayFormula('A1:A2', '=_xlfn.SEQUENCE(3)')
        self.sheet['A2'] = 9999
        self.sheet['A3'] = 'protected'
        task = self.plan()[0]
        result = execution.execute_task(task, self.context)
        self.assertIn('#SPILL!', result['reason'])
        self.assertEqual([], result['writes'])
        self.assertEqual('protected',load_workbook(self.src).active['A3'].value)

    def test_boolean_spill_with_omitted_columns(self):
        self.sheet['D1'] = '=SEQUENCE(3,,0,1)>0'
        self.sheet['F1'] = '=FILTER(SEQUENCE(3),D1#)'
        sheet = self.publish().active
        self.assertIs(sheet['D1'].value, False)
        self.assertIs(sheet['D2'].value, True)
        self.assertEqual([2,3], [sheet[p].value for p in ('F1','F2')])

    def test_table_collision(self):
        self.sheet['A1'] = '=SEQUENCE(2,2)'
        self.sheet['B1'], self.sheet['C1'] = 'left', 'right'
        self.sheet.add_table(Table(displayName='Data', ref='B1:C3'))
        task = self.plan()[0]
        self.assertIn('occupied range',execution.execute_task(task, self.context)['reason'])

    def test_two_intersecting_dynamic_rectangles(self):
        self.sheet['B1'] = '=SEQUENCE(3)'
        self.sheet['A2'] = '=SEQUENCE(1,3)'
        self.execute()
        _, writes, issues, _ = service.final_accountability(
            self.blueprint, self.template, {'results': self.results, 'issues': []})
        self.assertEqual(2, len({i['task_id'] for i in issues if i['category']=='output_conflict'}))
        self.assertFalse(any('cached_value' in w or w['cell']=='B2' for w in writes))

    def test_no_silent_scalar_or_shift(self):
        for pos,expr in [('XFD1','=SEQUENCE(1,2)'),('A1048576','=SEQUENCE(2)'),
                         ('A1','=SEQUENCE(100001)'),('A1','=SUM(D1#)'),
                         ('A1','=FILTER(SEQUENCE(3),SEQUENCE(2))'), ('A1','=DROP(SEQUENCE(2),2)')]:
            with self.subTest(pos=pos,expr=expr):
                self.book = Workbook()
                self.book.active[pos] = expr
                self.book.active['D1'] = 3
                task = self.plan()[0]
                result = execution.execute_task(task, self.context)
                self.assertEqual([],result['writes'],result)
                self.assertEqual('unresolved',result['status'])

    def test_repeated_stacking_and_broadcast(self):
        for formula,expected in [
            ('=-SEQUENCE(2,,10,2)',((-10,),(-12,))),
            ('=SORT(SEQUENCE(2,2),,-1)',((3,4),(1,2))),
            ('=SORTBY(SEQUENCE(2,2),SEQUENCE(2),-1)',((3,4),(1,2))),
            ('=TOROW(SEQUENCE(2,2),0,TRUE)',((1,3,2,4),)),
            ('=TOCOL(SEQUENCE(2,2))',((1,),(2,),(3,),(4,))),
            ('=CHOOSECOLS(SEQUENCE(2,3),-1,1)',((3,1),(6,4))),
            ('=CHOOSEROWS(SEQUENCE(2,3),-1)',((4,5,6),)),
            ('=HSTACK(SEQUENCE(2),SEQUENCE(2)*3)',((1,3),(2,6))),
            ('=VSTACK(TAKE(SEQUENCE(3),-1),DROP(SEQUENCE(3),-1))',((3,),(1,),(2,))),
            ('=SEQUENCE(2)+SEQUENCE(1,2)',((2,3),(3,4))),
            ('=UNIQUE(VSTACK(1,2,1),FALSE,TRUE)',((2,),)),
            ('=SORT(SEQUENCE(1,3),1,-1,TRUE)',((3,2,1),)),
        ]:
            with self.subTest(formula=formula):
                for calculate in (expressions.evaluate, expressions.evaluate_independent):
                    self.assertEqual(expected, calculate(formula,{}).rows)
        self.assertEqual('="A3#"', normalize('="A3#"'))
