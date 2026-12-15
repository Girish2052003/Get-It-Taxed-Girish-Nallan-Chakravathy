import json
from pathlib import Path
import tempfile
import time
import unittest

from openpyxl import load_workbook

from getittaxed.demo import create_demo
from getittaxed.service import Application
from getittaxed.guided_results import folder_name, delivery_rows, _overview


class GuidedDelivery(unittest.TestCase):
    def wait(self, app, run):
        deadline = time.monotonic() + 90
        while run in app.active and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertNotIn(run, app.active)
        return app.dispatch("audit.status", {"run_id": run})

    def test_verified_results_keep_branches_formulas_and_evidence_separate_on_recheck(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = create_demo(Path(temp) / "work")
            template = Path(paths["template_path"]).read_bytes()
            requirements = json.loads(Path(paths["plan_path"]).read_text())["requirement_manifest"]
            app = Application(temp)
            try:
                run = app.start({**paths, "guided_output": True, "execution_mode": "deterministic"},
                                authored_requirements=requirements)["run_id"]
                record = self.wait(app, run)
                self.assertEqual("verified", record["status"], str(record["issues"])[:500])
                root = Path(record["result_dir"])
                self.assertIn("Deterministic - Example Trading", root.parent.name)
                self.assertEqual({"Results", "Details"}, {x.name for x in root.parent.iterdir()})
                self.assertEqual(3, len(list(root.iterdir())))
                self.assertTrue(all(f.suffix == ".xlsx" for f in root.iterdir()))
                overview = load_workbook(record["result_workbook"], data_only=True)
                self.assertEqual("Verified", overview.active["B1"].value)
                self.assertEqual({Path(f).name for f in record["filled_templates"]},
                                 {overview.active[f"G{r}"].hyperlink.target for r in (5, 6)})
                self.assertEqual({"300.3", "550.55"}, {str(r[5]) for r in overview["Results 1"].values
                                                      if r[2:4] == ("Summary", "B2")})
                totals = []
                for item in record["filled_templates"]:
                    book = load_workbook(item)
                    self.assertEqual("=B2/B1", book["Summary"]["B3"].value)
                    self.assertTrue(book["Summary"]["B1"].comment)
                    self.assertIn("../Details/", book["Summary"]["B1"].hyperlink.target)
                    self.assertEqual("Verified", book["Audit status"]["B1"].value)
                    totals.append(str(load_workbook(item, data_only=True)["Summary"]["B2"].value))
                self.assertEqual({"300.3", "550.55"}, set(totals))
                app.resume(run)
                again = self.wait(app, run)
                self.assertEqual("verified", again["status"], str(again["issues"])[:500])
                self.assertEqual(1, len(list(root.parent.glob("Previous results *"))))
                self.assertEqual(template, Path(paths["template_path"]).read_bytes())
            finally:
                app.shutdown()

    def test_unresolved_values_stay_blank_and_formula_like_company_is_only_text(self):
        entry = {"sheet": "A", "cell": "B7", "status": "unresolved", "reason": "No proof"}
        projection = delivery_rows([entry], [{**entry, "value": 500, "kind": "value"}])
        self.assertIsNone(projection[0][3])
        for mode, name in (("agentic", "AI led"), ("hybrid", "AI assisted"), ("deterministic", "Deterministic")):
            self.assertIn(name, folder_name({"created_at": "2026-01-02T13:00:00+00:00", "execution_mode": mode,
                "run_id": "123456789"}, [{"company": "Test"}], str))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "partial.xlsx"
            _overview(path, {"branches": [{"scope": {"company": "=1+2"}, "index": 0, "status": "partial",
                "summary": {}}], "finished_at": "2026", "execution_mode": "hybrid", "status": "partial",
                "summary": {"source_files": 0}}, {}, {0: projection})
            book = load_workbook(path)
            self.assertEqual("s", book.active["A5"].data_type)
            self.assertIsNone(book["Results 1"]["F2"].value)
