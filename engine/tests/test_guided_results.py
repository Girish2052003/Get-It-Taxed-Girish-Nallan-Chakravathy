import json
from pathlib import Path
import tempfile
import time
import unittest

from openpyxl import Workbook, load_workbook

from getittaxed.demo import create_demo
from getittaxed.service import Application
from getittaxed.guided_results import folder_name, delivery_rows, _overview


class GuidedDelivery(unittest.TestCase):
    def test_numeric_and_repair_failures_have_distinct_review_actions(self):
        from getittaxed.guided_results import _outcome
        for category, label, action in (("excel_precision", "Excel number limit", "exact source"),
                                        ("repair_failed", "Repair failed", "earlier attempt")):
            title, instruction = _outcome("unresolved", None, "", category, False)
            self.assertEqual(label, title)
            self.assertIn(action, instruction)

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
                    self.assertEqual("Audit status", book.active.title)
                    link = next(row[1] for row in book.active if row[0].value == "Summary")
                    self.assertEqual("'Summary'!" + link.value, link.hyperlink.location)
                    self.assertIsNotNone(book["Summary"][link.value].value)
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

    def test_confirmed_ordinary_headings_calculate_across_folders_without_carrying_over(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            source = path / "Inputs" / "Nested"
            source.mkdir(parents=True)
            data = Workbook()
            data.active.append(["Amount", "Code"])
            cents = [n * 17 - 425 for n in range(129)]
            for n, value in enumerate(cents):
                data.active.append([value / 100, f"line{n}"])
            data.save(source / "changed-name.xlsx")
            template = Workbook()
            template.active.title = "Totals"
            template.active["A1"] = "Write sum of Amount; round to 2 decimal places half up in D8"
            template.active["A2"] = "Write count of rows in E9"
            template.create_sheet("Audit status")["A1"] = "Original note"
            template.save(path / "New template.xlsx")
            original = (path / "New template.xlsx").read_bytes()
            app = Application(path / "private")
            params = {"template_path": str(path / "New template.xlsx"), "source_path": str(source.parent),
                      "output_dir": str(path / "Output"), "guided_output": True}
            try:
                for mode in ("deterministic", "hybrid"):
                    run = app.start({**params, "execution_mode": mode, "first_row_headings": True})["run_id"]
                    result = self.wait(app, run)
                    self.assertEqual("verified", result["status"], str(result.get("issues"))[:400])
                    delivered = load_workbook(result["result_workbook"], data_only=True)
                    self.assertEqual([sum(cents) / 100, len(cents)], [delivered["Totals"][c].value for c in ("D8", "E9")])
                    self.assertEqual("Original note", delivered["Audit status"]["A1"].value)
                    self.assertEqual("Verified", delivered["Audit status 2"]["B1"].value)
                    self.assertEqual("Row 1 has column names", delivered["Audit status 2"]["B8"].value)
                    delivered.close()
                    proof = json.loads((app._run_path(run) / "input-commitment.json").read_text())
                    self.assertIs(proof["first_row_headings"], True)
                run = app.start({**params, "execution_mode": "deterministic"})["run_id"]
                undecided = self.wait(app, run)
                self.assertEqual("partial", undecided["status"])
                self.assertIn("Row 1 has column names", undecided["progress"]["message"])
                self.assertEqual(0, undecided["summary"]["verified_cells"])
                self.assertIn("No verified values", Path(undecided["result_workbook"]).name)
                self.assertEqual(original, (path / "New template.xlsx").read_bytes())
            finally:
                app.shutdown()

    def test_heading_choice_excludes_no_mixed_or_repeated_header_population(self):
        from getittaxed.deterministic.source_binding import plain_first_row
        from getittaxed.sources import index_sources
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            src = path / "source"
            src.mkdir()
            for fixture, contents in enumerate(("Count,Price\n1,4\nCount,Price\n2,7\n",
                                                 "Count,Count\n1,4\n2,7\n",
                                                 "Title\nItem,Price\nx,4\n",
                                                 "Item,Price\nx,4\ny,8\nTotal,12\n",
                                                 "1,4\n2,7\n")):
                (src / f"case{fixture}.csv").write_text(contents)
            inventory = index_sources(str(src), str(path / "cache"))
            self.assertEqual(5, len(inventory["tables"]))
            for table in inventory["tables"]:
                self.assertFalse(plain_first_row(table), str(table.get("metadata"))[:500])
