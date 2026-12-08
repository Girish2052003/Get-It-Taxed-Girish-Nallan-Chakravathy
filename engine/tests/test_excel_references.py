"""Named/table/shared formulas execute and retain their original workbook definitions."""
import copy
from pathlib import Path
import tempfile
import unittest
import zipfile

from lxml import etree as ET
from openpyxl import Workbook, load_workbook
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.table import Table

from getittaxed import execution, planning, publication, workbooks


class WorkbookReferenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.path = self.folder / 'original.xlsx'
        self.output = self.folder / 'report.xlsx'

    def task(self, sheet, cell, formula, depends=()):
        return {'id': sheet+'!'+cell, 'sheet': sheet, 'target': cell, 'kind': 'expression',
                'operation': {'type': 'expression', 'excel_formula': formula}, 'depends_on': list(depends),
                'requirement_refs': [{'sheet': sheet, 'cell': cell, 'text': formula}]}

    def test_scoped_named_ranges_constants_and_table_columns_execute(self):
        book = Workbook()
        report = book.active
        report.title = 'Report'
        source = book.create_sheet("O'Brien")
        for row in [('Product', 'Amount'), ('A', 10), ('B', 20), ('C', 30)]:
            source.append(row)
        source.add_table(Table(displayName='Transactions', ref='A1:B4'))
        book.defined_names.add(DefinedName('Values', attr_text="'O''Brien'!$B$2:$B$4"))
        book.defined_names.add(DefinedName('Records', attr_text='Values'))
        book.defined_names.add(DefinedName('Rate', attr_text='0.1'))
        source.defined_names.add(DefinedName('Rate', attr_text='0.2', localSheetId=1))
        report['A1'] = '=SUM(Records)*Rate'
        report['A2'] = '=SUM(Transactions[Amount])'
        source['D2'] = '=SUM(Values)*Rate'
        source['C2'] = '=Transactions[@Amount]*2'
        book.save(self.path)
        original = self.path.read_bytes()
        snapshot = workbooks.inspect_template(self.path)
        self.assertEqual([], snapshot['metadata']['unsupported'])
        calculations = [('Report', 'A1', '6'), ('Report', 'A2', '60'), ("O'Brien", 'D2', '12'), ("O'Brien", 'C2', '20')]
        writes = []
        for sheet, cell, expected in calculations:
            task = self.task(sheet, cell, book[sheet][cell].value)
            context = {'template_path': str(self.path), 'scope': {}, 'upstream': {}}
            result = execution.execute_task(task, context)
            self.assertEqual(expected, result.get('value'), result)
            self.assertTrue(execution.verify_task(task, result, context)['passed'])
            forged = copy.deepcopy(result)
            forged['value'] = '999'
            self.assertFalse(execution.verify_task(task, forged, context)['passed'])
            writes.extend(result['writes'])
        workbooks.write_report(self.path, self.output, writes)
        publication.verify_saved_report(self.path, self.output, writes, [])
        self.assertEqual(original, self.path.read_bytes())
        with zipfile.ZipFile(self.path) as before, zipfile.ZipFile(self.output) as after:
            for name in ['xl/workbook.xml', 'xl/tables/table1.xml']:
                self.assertEqual(before.read(name), after.read(name))
        saved = load_workbook(self.output, data_only=True)
        self.assertEqual(60, saved['Report']['A2'].value)

    def test_named_dependency_uses_verified_output_and_rejects_stale_placeholder(self):
        book = Workbook()
        sheet = book.active
        sheet.title = 'Report'
        sheet['A1'], sheet['B1'], sheet['C1'] = 'Requested total', 777, '=Amount*2'
        book.defined_names.add(DefinedName('Amount', attr_text="'Report'!$B$1"))
        book.save(self.path)
        snapshot = workbooks.inspect_template(self.path)
        upstream = {'id': 'total', 'sheet': 'Report', 'target': 'B1', 'kind': 'aggregate', 'depends_on': [],
                    'operation': {'type': 'aggregate', 'aggregate': 'sum', 'table_id': 'records', 'field': 'Amount'},
                    'requirement_refs': [{'sheet': 'Report', 'cell': 'A1', 'text': 'Requested total'}]}
        plan = {'tasks': [upstream], 'cells': [{'sheet': 'Report', 'cell': c['address'],
                'kind': 'output' if c['address'] == 'B1' else 'formula' if c['formula'] else 'static',
                'task_id': 'total' if c['address'] == 'B1' else None} for c in snapshot['sheets'][0]['cells']]}
        planning.attach_formula_dependencies(plan, snapshot)
        formula = next(t for t in plan['tasks'] if t['target'] == 'C1')
        self.assertEqual(['total'], formula['depends_on'])
        self.assertEqual('expression', formula['kind'])
        policy = execution.build_cell_input_policy(plan, snapshot)
        context = {'template_path': str(self.path), 'scope': {}, 'cell_input_policy': policy, 'upstream': {}}
        self.assertEqual('dependency_blocked', execution.execute_task(formula, context)['category'])
        context['upstream']['total'] = {'status': 'computed', 'value': '12', 'writes': [
            {'sheet': 'Report', 'cell': 'B1', 'kind': 'value', 'value': '12', 'value_type': 'decimal'}]}
        result = execution.execute_task(formula, context)
        self.assertEqual('24', result['value'])
        self.assertTrue(execution.verify_task(formula, result, context)['passed'])

    def test_shared_formula_translation_and_cache_publication_preserve_definition(self):
        book = Workbook()
        sheet = book.active
        sheet.title = 'Report'
        sheet['D1'] = 2
        for i, amount in enumerate((2, 4, 6), 1):
            sheet.cell(i, 1, amount)
            sheet.cell(i, 2, '=$D$1*A'+str(i))
        source = self.folder / 'before.xlsx'
        book.save(source)
        with zipfile.ZipFile(source) as before, zipfile.ZipFile(self.path, 'w') as after:
            for info in before.infolist():
                raw = before.read(info)
                if info.filename == 'xl/worksheets/sheet1.xml':
                    tree = ET.fromstring(raw)
                    for i in range(1, 4):
                        node = tree.find('.//'+workbooks.tag('c')+f'[@r="B{i}"]/'+workbooks.tag('f'))
                        node.attrib.update({'t': 'shared', 'si': '0'})
                        if i == 1:
                            node.set('ref', 'B1:B3')
                        else:
                            node.text = None
                    raw = ET.tostring(tree)
                after.writestr(info, raw)
        snapshot = workbooks.inspect_template(self.path)
        plan = {'tasks': [], 'cells': [{'sheet': 'Report', 'cell': c['address'], 'kind': 'formula' if c['formula'] else 'static'}
                                      for c in snapshot['sheets'][0]['cells']]}
        planning.attach_formula_dependencies(plan, snapshot)
        writes = []
        for task, expected in zip(plan['tasks'], ('4', '8', '12')):
            self.assertEqual('expression', task['kind'], task)
            context = {'template_path': str(self.path), 'scope': {}, 'upstream': {}}
            result = execution.execute_task(task, context)
            self.assertEqual(expected, result.get('value'), result)
            self.assertTrue(execution.verify_task(task, result, context)['passed'])
            self.assertEqual([], publication._geometry_issues(snapshot, result['writes'], task['id']))
            writes.extend(result['writes'])
        workbooks.write_report(self.path, self.output, writes)
        publication.verify_saved_report(self.path, self.output, writes, [])
        saved = load_workbook(self.output, data_only=True)
        self.assertEqual([4, 8, 12], [saved['Report'].cell(i, 2).value for i in range(1, 4)])
        forbidden = [{'sheet': 'Report', 'cell': 'B2', 'kind': 'value', 'value': 999}]
        self.assertTrue(publication._geometry_issues(snapshot, forbidden, 'bad'))
        with self.assertRaises(ValueError):
            workbooks.write_report(self.path, self.output, forbidden)

    def test_recursive_names_and_external_references_are_not_fabricated(self):
        book = Workbook()
        book.active['A1'] = '=SUM(CycleA)'
        book.defined_names.add(DefinedName('CycleA', attr_text='CycleB'))
        book.defined_names.add(DefinedName('CycleB', attr_text='CycleA'))
        book.defined_names.add(DefinedName('Outside', attr_text="'[remote.xlsx]Sheet1'!$A$1"))
        book.save(self.path)
        snapshot = workbooks.inspect_template(self.path)
        unresolved = [c.get('unresolved_references') for c in snapshot['sheets'][0]['cells'] if c['address'] == 'A1']
        self.assertEqual([['CycleA']], unresolved)
        self.assertTrue(snapshot['metadata']['unsupported'])

    def test_structured_sections_and_spans_follow_table_geometry(self):
        book = Workbook()
        sheet = book.active
        sheet.title = 'Report'
        for row in [('Category', 'Debit', 'Credit'), ('x', 1, 2), ('y', 3, 4), ('z', 5, 6), ('Total', 9, 12)]:
            sheet.append(row)
        sheet.add_table(Table(displayName='Amounts', ref='A1:C5', totalsRowCount=1))
        cases = [('=SUM(Amounts[[#Data],[Debit]:[Credit]])', '21'),
                 ('=SUM(Amounts[[#Totals],[Debit]])', '9'),
                 ('=INDEX(Amounts[#Headers],1,2)', 'Debit'),
                 ('=SUM(Amounts[#All])', '42'),
                 ('=SUM(Amounts[[Debit]:[Credit]])', '21')]
        for i, (formula, _) in enumerate(cases, 1):
            sheet.cell(i, 6, formula)
        book.save(self.path)
        context = {'template_path': str(self.path), 'scope': {}, 'upstream': {}}
        for i, (formula, expected) in enumerate(cases, 1):
            task = self.task('Report', 'F'+str(i), formula)
            result = execution.execute_task(task, context)
            self.assertEqual(expected, result.get('value'), result)
            self.assertTrue(execution.verify_task(task, result, context)['passed'])
        snapshot = workbooks.inspect_template(self.path)
        for value in ('Amounts[[Debit],[Credit]]', 'Amounts[[Credit]:[Debit]]', 'Amounts[Unknown]', 'Unknown[Debit]'):
            with self.subTest(reference=value), self.assertRaises(ValueError):
                workbooks.resolve_formula_reference(snapshot, value, 'Report', 'F1')

    def test_preserved_blank_is_distinct_from_unresolved_or_table_owned_output(self):
        book = Workbook()
        sheet = book.active
        sheet.title = 'Report'
        sheet['A1'], sheet['B1'], sheet['D1'] = 'Data', 3, '=SUM(B1:B3)+COUNTBLANK(B1:B3)'
        sheet['B3'].number_format = '0.00'
        book.save(self.path)
        snapshot = workbooks.inspect_template(self.path)
        plan = {'tasks': [], 'cells': [{'sheet': 'Report', 'cell': c['address'],
                'kind': 'formula' if c['formula'] else 'blank' if c['value'] is None else 'static'}
                for c in snapshot['sheets'][0]['cells']]}
        planning.attach_formula_dependencies(plan, snapshot)
        task = plan['tasks'][0]
        context = {'template_path': str(self.path), 'scope': {}, 'upstream': {},
                   'cell_input_policy': execution.build_cell_input_policy(plan, snapshot)}
        result = execution.execute_task(task, context)
        self.assertEqual('5', result.get('value'), result)
        self.assertTrue(execution.verify_task(task, result, context)['passed'])
        changed = copy.deepcopy(plan)
        next(c for c in changed['cells'] if c['cell'] == 'B2')['kind'] = 'unresolved'
        context['cell_input_policy'] = execution.build_cell_input_policy(changed, snapshot)
        self.assertEqual('dependency_blocked', execution.execute_task(task, context)['category'])
        changed = copy.deepcopy(plan)
        changed['tasks'].append({'id': 'table', 'sheet': 'Report', 'target': 'B2', 'kind': 'table',
                                'operation': {'type': 'table', 'columns': [{'heading': 'New', 'field': 'New'}]}})
        context['cell_input_policy'] = execution.build_cell_input_policy(changed, snapshot)
        self.assertEqual('dependency_blocked', execution.execute_task(task, context)['category'])


if __name__ == '__main__':
    unittest.main()
