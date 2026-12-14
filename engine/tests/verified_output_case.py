"""Generate disposable inputs and independently reopen the deterministic planner's writes."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook

from getittaxed import execution, publication, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner


class VerifiedOutputCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "incoming"
        self.source.mkdir()
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.master = self.root / "rules.xlsx"
        self.sequence = 0

    def records(self, rows, name="entries.json"):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return path

    def compile_plan(self):
        self.sequence += 1
        self.book.save(self.master)
        self.manifest = workbooks.inspect_template(self.master)
        self.inventory = sources.index_sources(self.source, self.root / "cache")
        self.assertEqual(self.inventory["errors"], [])
        self.plan = DeterministicPlanner(self.root / f"run{self.sequence}").build(self.manifest, self.inventory)
        self.assertEqual(self.plan["template_sha256"], hashlib.sha256(self.master.read_bytes()).hexdigest())
        self.assertEqual(self.plan["issues"], [])
        self.context = {
            "inventory": self.inventory, "scope": self.plan["scope"], "upstream": {},
            "template_path": str(self.master),
            "cell_input_policy": execution.build_cell_input_policy(self.plan, self.manifest),
        }
        return self.plan["tasks"]

    def checked_report(self):
        pending = list(self.compile_plan())
        self.assertTrue(pending)
        accepted, writes = self.context["upstream"], []
        while pending:
            ready = [t for t in pending if set(t["depends_on"]) <= accepted.keys()]
            self.assertTrue(ready, [t["id"] for t in pending])
            for task in ready:
                result = execution.execute_task(task, self.context)
                self.assertEqual(result["status"], "computed", result)
                checked = execution.verify_task(task, result, self.context)
                self.assertTrue(checked["passed"], checked)
                accepted[task["id"]] = result
                writes.extend(result["writes"])
                pending.remove(task)
        target = self.root / f"report{self.sequence}.xlsx"
        workbooks.write_report(self.master, target, writes)
        self.assertTrue(publication.verify_saved_report(self.master, target, writes, [])["original_parts_preserved"])
        return target
