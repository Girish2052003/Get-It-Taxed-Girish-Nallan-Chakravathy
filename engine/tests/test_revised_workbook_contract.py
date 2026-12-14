"""Cross-sheet ownership, actual saved caches and fresh versus resumed input revisions."""
from decimal import Decimal
import hashlib
import itertools
import json
from pathlib import Path
import subprocess
import sys
import time

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.workbook.defined_name import DefinedName

from engine.tests.verified_output_case import VerifiedOutputCase
from getittaxed.service import Application


class RevisedWorkbook(VerifiedOutputCase):
    def setUp(self):
        super().setUp()
        self.rows = self.records([{"Amount": "2.55"}, {"Amount": "-0.12"}], "new site/évidence 20+7.json")
        self.base = self.book.active
        self.base.title = "Issue 1.8"
        self.base["F3"] = "Sum of Amount in C7"

    def extend(self):
        self.intermediate = self.book.create_sheet("Balance 2.4")
        self.intermediate.sheet_state = "hidden"
        self.summary = self.book.create_sheet("Notes 3.8")
        self.summary.sheet_state = "veryHidden"
        self.bind("netresult")

    def bind(self, name):
        self.intermediate["B10"] = f"='{self.base.title}'!C7*2"
        self.book.defined_names.clear()
        self.book.defined_names.add(DefinedName(name, attr_text=f"'{self.intermediate.title}'!$B$10"))
        self.summary["D12"] = "=" + name + "-1"

    def assert_chain(self, name):
        path = self.checked_report()
        sequence = [(self.base.title, "C7"), (self.intermediate.title, "B10"), (self.summary.title, "D12")]
        expected = [s + "!" + c for s, c in sequence]
        edges = {t["id"]: t["depends_on"] for t in self.plan["tasks"]}
        self.assertEqual(edges, {expected[0]: [], expected[1]: [expected[0]], expected[2]: [expected[1]]})
        self.assertCountEqual(sequence, [(r["sheet"], r["target"])
                                         for r in self.plan["requirement_manifest"]["requirements"]])
        self.assertEqual([(s.title, s.sheet_state) for s in self.book],
                         [(s["name"], s["state"]) for s in self.manifest["sheets"]])
        for data_only in (True, False):
            saved = load_workbook(path, data_only=data_only)
            try:
                self.assertEqual([(s.title, s.sheet_state) for s in self.book],
                                 [(s.title, s.sheet_state) for s in saved])
                self.assertEqual([name], list(saved.defined_names))
                self.assertEqual(list(saved.defined_names[name].destinations), [(self.intermediate.title, "$B$10")])
                values = [saved[s][c].value for s, c in sequence]
                if data_only:
                    self.assertEqual([Decimal(str(x)) for x in values], list(map(Decimal, ("2.43", "4.86", "3.86"))))
                else:
                    self.assertEqual(values[1:], [f"='{self.base.title}'!C7*2", "=" + name + "-1"])
            finally:
                saved.close()
        return path

    def test_insert_two_dependent_roles_then_permute_all_visibility_states(self):
        first = self.checked_report()
        self.assertEqual([t["id"] for t in self.plan["tasks"]], ["Issue 1.8!C7"])
        original = first.read_bytes()
        self.extend()
        for order in itertools.permutations(self.book.sheetnames):
            with self.subTest(order=order):
                for i, title in enumerate(order):
                    self.book.move_sheet(title, offset=i - self.book.index(self.book[title]))
                self.book.active = self.base
                self.assertEqual(self.book.sheetnames, list(order))
                self.assert_chain("netresult")
        self.assertEqual(first.read_bytes(), original)

    def test_renamed_numbered_sheets_and_name_rebind_to_new_references(self):
        self.extend()
        initial = self.assert_chain("netresult").read_bytes()
        before = self.plan["template_sha256"]
        self.base.title = "Annexure 71.4"
        self.intermediate.title = "Total 102.6"
        self.summary.title = "Variance 2.5"
        self.bind("current_balance")
        self.master = self.root / "moved" / "updated 42-β.xlsx"
        self.master.parent.mkdir()
        self.assertNotEqual(initial, self.assert_chain("current_balance").read_bytes())
        self.assertNotEqual(before, self.plan["template_sha256"])

    def test_cosmetic_edits_rebind_without_changing_verified_financial_results(self):
        self.extend()
        self.assert_chain("netresult")
        previous = self.plan["template_sha256"]
        for sheet, cell in [(self.base, "F3"), (self.intermediate, "B10"), (self.summary, "D12")]:
            sheet[cell].font = Font(name="Arial", italic=True, color="002D48")
            sheet[cell].alignment = Alignment(horizontal="center")
            sheet[cell].border = Border(bottom=Side(style="dashed", color="B06428"))
            sheet[cell].fill = PatternFill("solid", fgColor="E7F5FF")
            sheet.column_dimensions[cell[0]].width = 45
            sheet.row_dimensions[sheet[cell].row].height = 23
            self.assert_chain("netresult")
            self.assertNotEqual(previous, self.plan["template_sha256"])
            previous = self.plan["template_sha256"]

    def test_deleting_a_dependent_sheet_does_not_change_retained_evidence_on_resume(self):
        self.extend()
        app = Application(self.root / "state")
        self.addCleanup(app.shutdown)

        def finish(run):
            deadline = time.monotonic() + 120
            while run in app.active and time.monotonic() < deadline:
                time.sleep(.04)
            record = app.record(run)
            self.assertEqual("verified", record["status"], record["issues"])
            folder = app._run_path(run)
            plan = json.loads((folder / "plan.json").read_bytes())
            saved = load_workbook(record["reports"][0], data_only=True)
            try:
                self.assertEqual(4.86, saved[self.intermediate.title]["B10"].value)
                self.assertEqual(2.43, saved[self.base.title]["C7"].value)
                if self.summary.title in saved.sheetnames:
                    self.assertEqual(3.86, saved[self.summary.title]["D12"].value)
                self.assertEqual(set(saved.sheetnames), {t["sheet"] for t in plan["tasks"]})
            finally:
                saved.close()
            return record, plan

        def start():
            self.book.save(self.master)
            return app.start(dict(template_path=str(self.master), source_path=str(self.source),
                                  output_dir=str(self.root / "out"), execution_mode="deterministic"))["run_id"]

        first = start()
        record, original = finish(first)
        self.assertEqual(3, len(original["tasks"]))
        archived = [Path(record["reports"][0]), Path(record["snapshot_path"]), app._run_path(first) / "plan.json"]
        frozen = {f: hashlib.sha256(f.read_bytes()).digest() for f in archived}
        self.book.remove(self.summary)
        second = start()
        _, revised = finish(second)
        self.assertEqual(2, len(revised["tasks"]))
        self.assertNotIn(self.summary.title, json.dumps(revised["requirement_manifest"]))
        self.assertNotEqual(original["template_sha256"], revised["template_sha256"])
        self.assertEqual({f: hashlib.sha256(f.read_bytes()).digest() for f in archived}, frozen)
        app.resume(first)
        self.assertEqual(original, finish(first)[1])
        self.assertEqual(revised, json.loads((app._run_path(second) / "plan.json").read_bytes()))

    def test_read_only_source_directory_and_file_unchanged_after_repeated_execution(self):
        def snap():
            return {p.relative_to(self.source): (p.stat().st_mode, p.stat().st_mtime_ns,
                    hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None)
                    for p in (self.source, self.rows.parent, self.rows)}
        for path in (self.rows, self.rows.parent, self.source):
            mode = path.stat().st_mode
            self.addCleanup(path.chmod, mode)
            path.chmod(0o555 if path.is_dir() else 0o444)
        previous = snap()
        for _ in range(2):
            saved = load_workbook(self.checked_report(), data_only=True)
            try:
                self.assertEqual(saved.active["C7"].value, 2.43)
            finally:
                saved.close()
            self.assertEqual(self.inventory["files"][0]["sha256"], previous[self.rows.relative_to(self.source)][2].hex())
            self.assertEqual({p for p in self.source.rglob("*")}, {self.rows.parent, self.rows})
            self.assertEqual(previous, snap())

        # A failed attempt can leave identical bytes. Observe the actual open
        # flags during a fresh capture. Isolate the observer in a child because
        # audit hooks remain installed for the life of their interpreter.
        observe = """
import json, os, sys
from pathlib import Path
from getittaxed.sources import index_sources

root, cache = map(Path, sys.argv[1:])
events = []
def inspect(event, args):
    if event == 'open':
        changed = args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        paths = args[:1]
    elif event in ('os.mkdir', 'os.rename', 'os.rmdir', 'os.remove', 'os.chmod', 'os.truncate'):
        changed = True
        paths = args[:2] if event == 'os.rename' else args[:1]
    else:
        return
    for arg in paths:
        if isinstance(arg, (str, bytes)) and Path(os.fsdecode(arg)).absolute().is_relative_to(root):
            events.append('write' if changed else 'read')
sys.addaudithook(inspect)
snapshot = index_sources(root, cache)
print(json.dumps([len(snapshot['errors']), len(snapshot['tables']), events]))
"""
        child = subprocess.run([sys.executable, "-B", "-c", observe, str(self.source.resolve()),
                                str(self.root / "isolated")], cwd=Path(__file__).resolve().parents[1],
                               check=True, capture_output=True, timeout=60)
        errors, count, events = json.loads(child.stdout)
        self.assertEqual((0, 1, {"read"}), (errors, count, set(events)))

    def test_unsupported_workbook_calls_cannot_trigger_external_actions(self):
        from unittest.mock import patch
        from getittaxed import execution, expressions

        # No macro, executable, live endpoint or external workbook is supplied.
        formulas = ['=RUN("NeverDefined")', '=EXEC("NoSuchAction")',
                    '=WEBSERVICE("https://example.invalid/blocked")', '=UnknownRoutine(1)']
        for row, formula in enumerate(formulas, 1):
            self.base[f"J{row}"] = formula
        self.book.save(self.master)
        ctx = {"template_path": str(self.master), "scope": {}, "upstream": {}}
        with patch("subprocess.Popen", side_effect=AssertionError) as proc, \
                patch("os.system", side_effect=AssertionError) as shell, \
                patch("socket.getaddrinfo", side_effect=AssertionError) as lookup, \
                patch("socket.socket.connect", side_effect=AssertionError) as connect:
            for row, formula in enumerate(formulas, 1):
                task = {"id": f"f{row}", "sheet": self.base.title, "target": f"J{row}",
                        "kind": "expression", "depends_on": [], "requirement_refs": [],
                        "operation": {"type": "expression", "excel_formula": formula}}
                result = execution.execute_task(task, ctx)
                self.assertEqual(("unresolved", "unsupported", []),
                                 (result["status"], result["category"], result["writes"]))
                for evaluator in (expressions.evaluate, expressions.evaluate_independent):
                    with self.assertRaises(ValueError):
                        evaluator(formula, {})
            for operation in (proc, shell, lookup, connect):
                operation.assert_not_called()
