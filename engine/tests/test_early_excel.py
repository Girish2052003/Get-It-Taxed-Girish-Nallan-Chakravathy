"""Use the real service with a closed local HTTP fixture. Never contact an external service."""
import copy
import json
from pathlib import Path
import tempfile
import time
import unittest

from openpyxl import Workbook, load_workbook

from getittaxed.config import DEFAULTS
from getittaxed.service import Application
from getittaxed.local_preview import configure
if __package__:
    from .test_three_mode_application import fixture_provider
else:
    from test_three_mode_application import fixture_provider


class EarlyExcelTests(unittest.TestCase):
    def wait(self, app, run):
        deadline = time.monotonic() + 70
        while run in app.active and time.monotonic() < deadline:
            time.sleep(.025)
        self.assertNotIn(run, app.active)
        return app.record(run)

    def test_preview_admission(self):
        for args in ({"local_preview": 1}, {"preview_first_row_headings": True},
                     {"local_preview": True, "preview_first_row_headings": "true"}):
            with self.assertRaises(ValueError):
                configure({"execution_mode": "agentic", "guided_output": True}, args)
        for changes in ({"execution_mode":"deterministic"}, {"guided_output":False},
                        {"imported_plan_path":"x"}, {"review_context":{"id":"a"}}):
            with self.assertRaises(ValueError):
                configure({"execution_mode":"agentic", "guided_output":True, **changes}, {"local_preview":True})

    def test_local_cells_survive_unavailable_model_and_resume_without_recapture(self):
        self._local_results(True)

    def test_local_cells_survive_budget_pause_before_first_ai_request(self):
        self._local_results(False)

    def _local_results(self, model_available_to_call):
        with tempfile.TemporaryDirectory() as temp, fixture_provider(unavailable=True) as (port, state):
            root = Path(temp)
            source = root / "input"
            source.mkdir()
            template = root / "new.xlsx"
            workbook = Workbook()
            workbook.active.title = "Totals"
            workbook.active["A1"] = "Write sum of Amount in B5"
            workbook.active["A2"] = "Write count of rows in B6"
            workbook.save(template)
            raw = source / "data.json"
            raw.write_text(json.dumps([{"Amount":"2.25"}, {"Amount":"4.50"}]))
            app = Application(root / "data")
            try:
                app.store.save({**copy.deepcopy(DEFAULTS), "max_workers": 1, "task_timeout_seconds": 25,
                    "max_tokens_per_run": 1000000 if model_available_to_call else 1,
                    "run_timeout_seconds": 100, "profiles": [{"id":"loop", "name":"Test", "protocol":"openai_chat",
                    "base_url": f"http://127.0.0.1:{port}/v1", "model":"offline-fixture", "max_output_tokens":8192,
                    "capabilities":{"structured_output": False,"reasoning_efforts":[]}}],
                    "roles":dict.fromkeys(("planner","verifier","repair"),"loop")})
                run = app.start({"execution_mode":"agentic", "guided_output":True, "local_preview":True,
                    "source_path":str(source),"template_path":str(template),"output_dir":str(root/"reports")})["run_id"]
                parent = self.wait(app, run)
                self.assertEqual(parent["status"],"waiting",parent.get("issues"))
                self.assertEqual(bool(state["requests"]), model_available_to_call)
                if not model_available_to_call:
                    self.assertIn("budget", parent["progress"]["message"].lower())
                    self.assertIn("local Excel", parent["progress"]["message"])
                self.assertEqual(parent["execution_mode"],"agentic")
                self.assertEqual(parent["reports"],[])
                child_id = parent["local_preview_run_id"]
                child = app.record(child_id)
                self.assertEqual(parent["local_preview_status"],"verified",
                                 (parent.get("local_preview_error"),child.get("issues")))
                self.assertEqual(parent["local_preview_cells"],2)
                self.assertEqual(child["settings"]["network_mode"],"offline")
                self.assertEqual(child["settings"]["profiles"],[])
                self.assertEqual(child["source_capture"],parent["source_capture"])
                self.assertEqual(child["execution_mode"],"deterministic")
                self.assertFalse((app._run_path(child_id)/"model-budget.json").exists())
                path = Path(parent["local_preview_workbook"])
                book = load_workbook(path,data_only=True)
                self.assertEqual((book["Totals"]["B5"].value, book["Totals"]["B6"].value),(6.75,2))
                book.close()
                before = path.read_bytes()
                with self.assertRaisesRegex(ValueError, "original audit"):
                    app.resume(child_id)
                self.assertEqual(app.record(child_id)["result_workbook"], str(path))
                raw.unlink()
                app.resume(run)
                again = self.wait(app, run)
                self.assertEqual(again["local_preview_run_id"],child_id)
                self.assertEqual(again["status"],"waiting")
                self.assertEqual(path.read_bytes(),before)
                self.assertEqual(len(app.dispatch("history.list", {})["runs"]),2)
                with self.assertRaisesRegex(ValueError,"linked local"):
                    app.dispatch("history.delete",{"run_id":run,"confirmed":True})
                app.dispatch("history.clear",{"run_ids":[run,child_id],"confirmed":True})
                self.assertEqual(path.read_bytes(),before)
            finally:
                app.shutdown()
