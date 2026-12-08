import json
import tempfile
import time
import unittest
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.worksheet.datavalidation import DataValidation

from getittaxed.demo import create_demo
from getittaxed.service import Application
from getittaxed.workbooks import inspect_template
from getittaxed.requirements import make_manifest


class ValidationGateTests(unittest.TestCase):
    def run_constrained_demo(self, root, sheet, cell, entries):
        paths = create_demo(root / 'input')
        book = load_workbook(paths['template_path'])
        rule = DataValidation(type='list', formula1='"'+entries+'"', allow_blank=False)
        book[sheet].add_data_validation(rule)
        rule.add(cell)
        book.save(paths['template_path'])
        book.close()
        plan = json.loads(Path(paths['plan_path']).read_text())
        plan['template_sha256'] = inspect_template(paths['template_path'])['sha256']
        plan['requirement_manifest'] = make_manifest(inspect_template(paths['template_path']), plan['requirement_manifest']['requirements'])
        Path(paths['plan_path']).write_text(json.dumps(plan))
        app = Application(root / 'state')
        try:
            run_id = app.start(paths, authored_requirements=plan['requirement_manifest'])['run_id']
            deadline = time.monotonic() + 40
            while run_id in app.active and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertNotIn(run_id, app.active)
            return app.record(run_id)
        finally:
            app.shutdown()

    def test_published_output_obeys_literal_dropdown_and_blocks_its_dependents(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            valid = self.run_constrained_demo(root/'valid', 'Summary', 'B1', '2,3')
            self.assertEqual(valid['status'], 'verified', valid['issues'])
            invalid = self.run_constrained_demo(root/'invalid', 'Summary', 'B1', '3,4')
            self.assertEqual(invalid['status'], 'partial')
            self.assertIn('template_validation', {issue['category'] for issue in invalid['issues']})
            for report in invalid['reports']:
                book = load_workbook(report, data_only=True)
                self.assertIsNone(book['Summary']['B1'].value)
                self.assertIsNone(book['Summary']['B3'].value)
                self.assertIn(str(book['Summary']['B2'].value), {'300.3', '550.55'})
                book.close()
            for path in Path(invalid['output_dir']).glob('*-accountability.json'):
                details = json.loads(path.read_text())
                states = {c['cell']:c['status'] for c in details['cells'] if c['sheet']=='Summary'}
                self.assertEqual(states['B1'], 'unresolved')
                self.assertEqual(states['B3'], 'unresolved')
                self.assertEqual(states['B2'], 'verified')

    def test_invalid_preserved_selection_cannot_steer_accepted_audit_values(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = self.run_constrained_demo(Path(temporary), 'Scope and instructions', 'B2', 'Different allowed company')
            self.assertEqual(result['status'], 'partial')
            self.assertEqual(result['summary']['verified_cells'], 0)
            self.assertIn('template_validation', {issue['category'] for issue in result['issues']})


if __name__ == '__main__':
    unittest.main()
