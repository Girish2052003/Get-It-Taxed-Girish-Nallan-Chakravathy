"""A no-op local repair is a durable gap, never evidence for publication."""
import json
from pathlib import Path
import tempfile
import time
import unittest

from openpyxl import Workbook, load_workbook

from getittaxed.deterministic.compiler import COMPILER_CONTRACT
from getittaxed.scheduler import _unchanged_local_rule
from getittaxed.service import Application


class UnchangedRule(unittest.TestCase):
    def wait(self, app, run):
        deadline = time.monotonic() + 90
        while run in app.active and time.monotonic() < deadline:
            time.sleep(.025)
        self.assertNotIn(run, app.active)
        return app.record(run)

    def test_exact_persisted_evidence_needed_and_transient_failures_keep_their_retries(self):
        task = {"kind": "unresolved", "operation": {"category": "missing"},
                "deterministic": {"compiler_contract": COMPILER_CONTRACT}}
        failure = {"category": "missing", "evidence": {"unchanged_local_rule": COMPILER_CONTRACT}}
        local = {"execution_mode_contract": 1, "execution_mode": "deterministic"}
        self.assertTrue(_unchanged_local_rule(task, local, failure, 2))
        for mode in ("agentic", "hybrid"):
            self.assertFalse(_unchanged_local_rule(task, {**local, "execution_mode": mode}, failure, 2))
        self.assertFalse(_unchanged_local_rule(task, local, failure, 1))
        for changes in ({"depends_on": ["parent"]}, {"kind": "table"}, {"deterministic": {"compiler_contract": 0}}):
            self.assertFalse(_unchanged_local_rule({**task, **changes}, local, failure, 2))
        for changes in ({"category": "timeout"}, {"category": "processing_failure"},
                        {"category": "repair_failed"}, {"evidence": {}}, {"category": "ambiguous"}):
            self.assertFalse(_unchanged_local_rule(task, local, {**failure, **changes}, 2))

    def test_one_real_recompile_keeps_the_gap_across_restart_and_preserves_a_valid_total(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            template = root / "layout.xlsx"
            workbook = Workbook()
            workbook.active["A1"] = "Write sum of Amount in B5"
            workbook.active["A2"] = "Write sum of AbsentField in B6"
            workbook.save(template)
            workbook.close()
            source = root / "input"
            source.mkdir()
            (source / "data.json").write_text(json.dumps([{"Amount":"2.25"}, {"Amount":"4.50"}]))
            app = Application(root / "state")
            try:
                run = app.start({"execution_mode": "deterministic", "guided_output": True,
                                "template_path": str(template), "source_path": str(source),
                                "output_dir": str(root / "reports")})["run_id"]
                first = self.wait(app, run)
                self.assertEqual("partial", first["status"], first.get("issues"))
                self.assertEqual(3, sum(e["kind"] == "attempt.started" for e in app.ledger.events(run)))
                self.assertTrue(any("unchanged_local_rule" in str(e) for e in app.ledger.events(run)))
            finally:
                app.shutdown()
            app = Application(root / "state")
            try:
                app.resume(run)
                second = self.wait(app, run)
                self.assertEqual("partial", second["status"], second.get("issues"))
                self.assertEqual(3, sum(e["kind"] == "attempt.started" for e in app.ledger.events(run)))
                report = load_workbook(second["result_workbook"], data_only=True)
                self.assertEqual(6.75, report["Sheet"]["B5"].value)
                self.assertIsNone(report["Sheet"]["B6"].value)
                report.close()
            finally:
                app.shutdown()
