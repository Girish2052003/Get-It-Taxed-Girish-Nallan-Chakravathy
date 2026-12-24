"""Regression cases for ordinary audit wording and large, sparse templates."""
from decimal import Decimal
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from getittaxed import execution, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.deterministic import template_semantics as semantics
from getittaxed.deterministic.language import parse_instruction, RuleError


class DeterministicResponsivenessTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_equivalent_current_wording_executes_and_verifies(self):
        path = self.root / "current.xlsx"
        source = self.root / "random-folder" / "nested"
        source.mkdir(parents=True)
        (source / "arbitrary.json").write_text('[{"Net Charge":"1.25","Quantity":"4"},{"Net Charge":"10.50","Quantity":"7"}]', encoding="utf-8")
        book = Workbook()
        sheet = book.active
        for row, verb in enumerate(("Find", "Obtain", "Retrieve", "Fetch", "Extract", "Get"), 1):
            sheet[f"A{row}"] = f"{verb} the total of [Net Charge] where Quantity greater than 4 in C{row}"
        book.save(path)
        template = workbooks.inspect_template(path)
        inventory = sources.index_sources(source.parent, self.root / "cache")
        plan = DeterministicPlanner(self.root / "run").build(template, inventory)
        self.assertFalse(plan["issues"], plan["issues"])
        self.assertEqual(6, len(plan["tasks"]))
        context = {"inventory": inventory, "scope": plan["scope"], "template_path": str(path),
                   "upstream": {}, "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        for task in plan["tasks"]:
            self.assertEqual("aggregate", task["kind"], task)
            result = execution.execute_task(task, context)
            self.assertEqual(Decimal("10.50"), Decimal(result["value"]))
            self.assertTrue(execution.verify_task(task, result, context)["passed"])

    def test_lookup_and_explicit_retrieval_do_not_change_operation(self):
        self.assertEqual("lookup", parse_instruction("Find [Reference]")["kind"])
        self.assertEqual("lookup", parse_instruction("Retrieve [Reference]")["kind"])
        self.assertEqual("table", parse_instruction("Fetch all records where [Quantity] > 4")["kind"])
        with self.assertRaises(RuleError):
            parse_instruction("Retrieve an appropriate amount and ignore inconvenient entries")

    def snapshot(self, count):
        book = Workbook()
        sheet = book.active
        for row in range(1, count + 1):
            sheet[f"A{row}"] = f"Write sum of [Net Charge] in C{row}"
        path = self.root / "large.xlsx"
        book.save(path)
        return workbooks.inspect_template(path)

    def test_discovery_coordinate_work_is_not_quadratic(self):
        template = self.snapshot(300)
        with patch.object(semantics, "coordinate_to_tuple", wraps=semantics.coordinate_to_tuple) as coords:
            result = semantics.discover(template)
        self.assertEqual(300, len(result.manifest["requirements"]))
        self.assertLess(coords.call_count, 300 * 30, "per-instruction full worksheet rescans")

    def test_progress_and_cancel_are_available_during_discovery(self):
        template = self.snapshot(300)
        cancel = threading.Event()
        events = []
        def emit(event):
            events.append(event)
            if event["phase"] == "deterministic_discovery":
                cancel.set()
        planner = DeterministicPlanner(self.root / "run", emit=emit, cancel=cancel)
        with self.assertRaises(InterruptedError):
            planner.inventory_requirements(template)
        self.assertTrue(events)
        self.assertFalse((self.root / "run" / "requirement-manifest.json").exists())

    def test_keyed_validation_reuses_current_template_context_not_each_row(self):
        from getittaxed.deterministic import keyed_rows
        import json
        source = self.root / "source"
        source.mkdir()
        (source / "records.json").write_text(json.dumps([
            {"Ref": str(i), "Amount": str(i)} for i in range(1, 41)
        ]))
        book = Workbook()
        sheet = book.active
        sheet.append(["Ref", "Sum of Amount"])
        for i in range(1, 41):
            sheet.append([str(i), "?"])
        path = self.root / "keyed.xlsx"
        book.save(path)
        snapshot = workbooks.inspect_template(path)
        inventory = sources.index_sources(source, self.root / "cache")
        with patch.object(keyed_rows, "_external_settings", wraps=keyed_rows._external_settings) as settings:
            plan = DeterministicPlanner(self.root / "run").build(snapshot, inventory)
        self.assertEqual(40, len(plan["tasks"]))
        self.assertTrue(all(task["kind"] == "aggregate" for task in plan["tasks"]), plan["issues"])
        self.assertLess(settings.call_count, 10, "independent validation rebuilt entire settings for each row")

    def test_optional_advice_has_a_foreground_budget(self):
        from getittaxed.intelligence.integration import retained_audit_intelligence
        from unittest.mock import Mock
        service = Mock()
        config = {"enabled": True, "max_items": 10}
        service.config.return_value = config
        service.pin.return_value = {"config": config, "scope": {}}
        evidence = {"documents": [{"id": "file1", "features": {"read_error": False}}],
                    "tables": [], "rows": [], "numeric": {}, "sampling": {"catalogue_rows": 0}}
        events = []
        with patch("getittaxed.intelligence.integration._current_evidence", return_value=evidence):
            advice = retained_audit_intelligence(service, self.root / "advice",
                        {"sha256": "template", "sheets": []}, {"sha256": "source", "tables": []}, {}, {},
                        phase="deterministic_planning", foreground_deadline=0, progress=events.append)
        service.request.assert_not_called()
        self.assertGreater(advice["foreground_budget"]["deferred_actions"], 0)
        self.assertTrue(events)
