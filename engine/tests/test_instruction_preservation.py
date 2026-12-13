"""Partial output must preserve the user's own instructions, never an old result."""
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook, load_workbook

from getittaxed import workbooks, service, sources, publication
from getittaxed.deterministic import DeterministicPlanner


class UnresolvedText(unittest.TestCase):
    def test_partial_master_retains_instruction_but_clears_owned_stale_values(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            master = root / "master.xlsx"
            inputs = root / "source"
            inputs.mkdir()
            (inputs / "in.csv").write_text("Units\n9\n", encoding="utf-8")
            book = Workbook()
            sheet = book.active
            wording = "Review all historical calculations before completing the report"
            sheet["E5"] = wording
            sheet["B6"] = "Write sum of Units in F12"
            sheet["B7"] = "Write count of rows in F13"
            sheet["F12"] = 1890
            sheet["F13"] = "Previous report"
            book.save(master)
            book.close()
            template = workbooks.inspect_template(master)
            inventory = sources.index_sources(inputs, root / "cache")
            plan = DeterministicPlanner(root / "state").build(template, inventory)
            issues = [{"task_id": task["id"], "category": "missing", "reason": "Evidence unavailable"}
                      for task in plan["tasks"]]
            cells, writes, issues, summary = service.final_accountability(
                plan, template, {"status": "partial", "issues": issues, "results": {}})
            entries = {item["cell"]: item for item in cells}
            self.assertTrue(entries["E5"]["classification_unknown"])
            self.assertEqual(entries["E5"]["status"], "unresolved")
            self.assertGreaterEqual(summary["unresolved_cells"], 3)
            self.assertEqual({w["cell"] for w in writes}, {"F12", "F13"})
            target = root / "current.xlsx"
            workbooks.write_report(master, target, writes)
            publication.verify_saved_report(master, target, writes, [])
            opened = load_workbook(target)
            self.assertEqual(opened.active["E5"].value, wording)
            for cell in ("F12", "F13"):
                self.assertIsNone(opened.active[cell].value)
            opened.close()
