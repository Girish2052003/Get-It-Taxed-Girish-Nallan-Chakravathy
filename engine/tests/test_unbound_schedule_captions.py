"""Ambiguous table populations must stay visible without authorizing any writes."""
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook, load_workbook

from getittaxed import execution, publication, service, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.deterministic.template_semantics import discover


class UnboundSchedules(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.master = self.root / "master.xlsx"

    def snapshot(self, caption, labels, *, occupied=False, beside=False, instruction=False):
        book = Workbook()
        sheet = book.active
        sheet.title = "Renamed"
        sheet["D12"] = caption
        if beside:
            sheet["E12"] = "Notes"
        for col, label in enumerate(labels, 4):
            sheet.cell(14, col, label)
        if occupied:
            sheet["D15"] = "Original"
        if instruction:
            sheet["B2"] = "Write sum of Units in B3"
        book.save(self.master)
        book.close()
        return workbooks.inspect_template(self.master)

    def test_qualified_caption_is_localized_without_a_speculative_target(self):
        examples = (
            ("Cases of open shipments without receiving location", ["ID", "Subject", None, "Receiving location"]),
            ("Suppliers with opening credit amounts", ["Vendor", "Opening amounts", "Credit", "Region"]),
            ("Exceptions for active projects without cost centre", ["Identifier", "Project", "Cost centre"]),
        )
        for text, labels in examples:
            with self.subTest(text=text):
                result = discover(self.snapshot(text, labels))
                (issue,) = result.issues
                self.assertEqual(("Renamed", "D12", "ambiguous"), (issue["sheet"], issue["cell"], issue["category"]))
                self.assertIn("listing", issue["reason"])
                self.assertFalse(result.manifest["requirements"])
                self.assertFalse(result.intents)

    def test_context_and_populated_input_are_not_treated_as_missing_output(self):
        title = "Vendors with closing debit balances"
        labels = ["ID", "Closing balance", "Debit"]
        for text, headings, flags in (
                ("Examples of vendors with closing debit balances", labels, {}),
                ("Schedules with unit amounts", ["Item", "Unit", "Amounts"], {}),
                ("Instances of sample vendors without credit limit", ["ID", "Credit", "Limit"], {}),
                ("Delivery notes with closing amounts", labels, {}),
                (title, ["ID", "Contact", "City"], {}),
                (title, labels, {"occupied": True}),
                (title, labels, {"beside": True}),
                (title, ["Opening", "Closing debit"], {})):
            with self.subTest(text=text, flags=flags):
                found = discover(self.snapshot(text, headings, **flags))
                self.assertFalse(found.issues)
                self.assertFalse(found.manifest["requirements"])

    def test_partial_publication_keeps_caption_and_computes_unrelated_scalar(self):
        caption = "Cases of products without origin country"
        template = self.snapshot(caption, ["Item", "Quantity", "Origin country"], instruction=True)
        src = self.root / "source"
        src.mkdir()
        (src / "rows.json").write_text('[{"Units":9}]', encoding="utf-8")
        inventory = sources.index_sources(src, self.root / "cache")
        plan = DeterministicPlanner(self.root / "state").build(template, inventory)
        (task,) = plan["tasks"]
        context = {"inventory": inventory, "scope": plan["scope"], "template_path": str(self.master),
                   "cell_input_policy": execution.build_cell_input_policy(plan, template), "upstream": {}}
        result = execution.execute_task(task, context)
        self.assertTrue(execution.verify_task(task, result, context)["passed"], result)
        cells, writes, _, summary = service.final_accountability(
            plan, template, {"status": "partial", "issues": [], "results": {task["id"]: result}})
        entry = next(c for c in cells if c["cell"] == "D12")
        self.assertTrue(entry["classification_unknown"])
        self.assertEqual("unresolved", entry["status"])
        self.assertEqual(1, summary["unresolved_cells"])
        self.assertEqual(["B3"], [w["cell"] for w in writes])
        target = self.root / "report.xlsx"
        workbooks.write_report(self.master, target, writes)
        publication.verify_saved_report(self.master, target, writes, [])
        opened = load_workbook(target)
        self.assertEqual(caption, opened.active["D12"].value)
        self.assertEqual(9, opened.active["B3"].value)
        self.assertIsNone(opened.active["D15"].value)
        opened.close()
