"""Incomplete global discovery retains candidates without publishing audit answers."""

import copy
import csv
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed.config import atomic_json
from getittaxed.contracts import PlanError
from getittaxed.execution import execute_task, verify_task
from getittaxed.providers import ProviderGateway
from getittaxed.publication import receipt_issues, verify_saved_report
from getittaxed.requirements import make_manifest
from getittaxed.service import Application, final_accountability
from getittaxed.shared_budget import SharedBudget
from getittaxed.sources import index_sources
from getittaxed.updates import sha256_file
from getittaxed.workbooks import inspect_template, write_report


class PartialInventoryPublication(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_application_quarantines_missing_global_scope_and_retains_paid_candidates_on_resume(self):
        original = self.root / "original.xlsx"
        master = self.root / "template.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Current"
        sheet["A1"] = "Compute total from all source records."
        sheet["B2"] = 777
        sheet["C2"] = "=B2*2"
        global_rule = ("For the whole audit, only company ACME, branch East, and dates "
                       "2026-01-01 through 2026-06-30 are in scope.")
        sheet["A3"] = global_rule
        book.save(original)
        book.close()
        write_report(original, master, [{"sheet": "Current", "cell": "C2", "kind": "formula",
                     "value": "=B2*2", "cached_value": "1554", "value_type": "decimal"}])
        source = self.root / "source"
        source.mkdir()
        (source / "records.json").write_text(json.dumps([
            {"Company": "ACME", "Branch": "East", "Date": "2026-02-01", "Item": "a", "Charge": "1.05"},
            {"Company": "Other", "Branch": "West", "Date": "2026-09-01", "Item": "b", "Charge": "2.25"},
        ]), encoding="utf-8")
        app = Application(self.root / "app")
        self.addCleanup(app.shutdown)
        settings = app.store.get()
        settings.update(planning_page_selection="manual", worker_selection="manual", max_workers=1,
                        repair_limit=3, max_tool_calls=100, max_tokens_per_run=1000000)
        settings["profiles"] = [{"id": "test", "protocol": "openai_chat", "model": "fixture",
                                 "base_url": "http://127.0.0.1:19000"}]
        settings["roles"] = {role: "test" for role in ("planner", "verifier", "repair")}
        app.store.save(settings)
        calls = []

        def response(gateway, role, system, user, schema):
            gateway.budget.reserve("Synthetic controlled response", 0)
            if "proposal" in user:
                calls.append((role, "review"))
                return {"accepted": True, "issues": []}
            data = user["input"]
            calls.append((role, data["phase"]))
            if data["phase"] == "inventory":
                if role == "planner":
                    raise PlanError("Planner could not read this request.")
                return {"scope": {}, "issues": [], "requirements": [{
                    "sheet": "Current", "target": "B2", "metric": "sum", "description": "Complete the current request",
                    "refs": [{"sheet": "Current", "cell": "A1"}]}]}
            family, = data["sources"]["family_index"]["entries"]
            return {"tasks": [{"id": "r", "target": "B2", "sheet": "Current", "kind": "aggregate",
                               "operation": {"type": "aggregate", "aggregate": "sum", "field": "Charge",
                                             "table_id": family["table_id"]},
                               "depends_on": [], "requirement_ids": [data["requirements"][0]["id"]]}],
                    "cells": [{"sheet": "Current", "cell": "B2", "kind": "output", "task_id": "r",
                               "reason": "Current sum"}], "issues": []}

        with patch.object(app, "_launch"), patch.object(ProviderGateway, "request_json", response):
            run = app.start({"execution_mode": "agentic", "template_path": str(master), "source_path": str(source),
                             "output_dir": str(self.root / "reports")})["run_id"]
            app._run(run, threading.Event())
        first = app.record(run)
        self.assertEqual(first["status"], "partial", first)
        report, = first["reports"]
        output = Path(first["output_dir"])
        accountability_path, = output.glob("*-accountability.json")
        accountability = json.loads(accountability_path.read_text(encoding="utf-8"))
        with (output / "Unresolved issues.csv").open(encoding="utf-8-sig", newline="") as stream:
            exported = list(csv.DictReader(stream))
        self.assertEqual(len(exported), len(first["issues"]))
        branch_rows = [row for row in exported if row["scope"] == "branch"]
        self.assertTrue(branch_rows)
        self.assertEqual(len(branch_rows), len(accountability["issues"]))
        self.assertEqual({row["report_file"] for row in branch_rows}, {Path(report).name})
        self.assertTrue(all(not row["report_file"] for row in exported if row["scope"] == "run"))
        candidates = accountability["tasks"]["results"]
        self.assertEqual(candidates["Current!B2"]["value"], "3.3")
        self.assertEqual(candidates["Current!C2"]["value"], "6.6")
        self.assertEqual(accountability["tasks"]["attempts"], {"Current!B2": 1, "Current!C2": 1})
        saved = load_workbook(report, data_only=True)
        try:
            self.assertIsNone(saved["Current"]["B2"].value)
            self.assertIsNone(saved["Current"]["C2"].value)
            self.assertEqual(saved["Current"]["A3"].value, global_rule)
            self.assertTrue(saved["Current"]["B2"].comment.text.startswith("UNRESOLVED:"))
            self.assertTrue(saved["Current"]["C2"].comment.text.startswith("UNRESOLVED:"))
        finally:
            saved.close()
        formulas = load_workbook(report, data_only=False)
        try:
            self.assertEqual(formulas["Current"]["C2"].value, "=B2*2")
        finally:
            formulas.close()
        entries = {entry["cell"]: entry for entry in accountability["cells"]}
        for cell in ("B2", "C2"):
            self.assertEqual(entries[cell]["status"], "unresolved")
            self.assertEqual(entries[cell]["candidate_status"], "provisional")
            self.assertIn(".evidence", entries[cell]["evidence_ref"])
        self.assertEqual(accountability["publication"]["candidate_receipt_status"], "provisional")
        self.assertEqual(accountability["summary"]["verified_cells"], 0)
        self.assertEqual(accountability["summary"]["no_matching_cells"], 0)
        evidence, = output.glob("*-evidence.html")
        self.assertNotIn("<p>VERIFIED</p>", evidence.read_text(encoding="utf-8"))
        directory = app._run_path(run)
        progress = json.loads((directory / "inventory-progress.json").read_text(encoding="utf-8"))
        self.assertFalse(progress["complete"])
        checkpoints = json.loads((directory / "planning-checkpoints.json").read_text(encoding="utf-8"))
        self.assertEqual({key: value["attempts"] for key, value in checkpoints.items()},
                         {"inventory:page:1": 4, "inventory:blind:page:1": 1, "plan:page:1": 1})
        retained = {name: (directory / name).read_bytes() for name in (
            "plan.json", "input-commitment.json", "planning-checkpoints.json",
            "requirement-manifest.json", "inventory-progress.json")}
        budget = SharedBudget(directory / "model-budget.sqlite", 100, 1000000)
        spent = copy.deepcopy(budget.snapshot())
        self.assertEqual(spent["calls"], 7)
        with closing(sqlite3.connect(app.ledger.path)) as db:
            receipts = db.execute("SELECT logical,attempt,receipt FROM audit_receipts ORDER BY logical").fetchall()
            before_states = db.execute("SELECT task_id,attempts,state,receipt FROM audit_tasks ORDER BY task_id").fetchall()
        self.assertEqual(len(receipts), 2)
        report_hash = sha256_file(Path(report))
        with patch.object(app, "_launch"), patch.object(ProviderGateway, "request_json", response):
            app.resume(run)
            app._run(run, threading.Event())
        self.assertEqual(app.record(run)["status"], "partial")
        self.assertEqual(len(calls), 7)
        self.assertEqual(budget.snapshot(), spent)
        self.assertEqual({name: (directory / name).read_bytes() for name in retained}, retained)
        self.assertEqual(sha256_file(Path(report)), report_hash)
        with closing(sqlite3.connect(app.ledger.path)) as db:
            self.assertEqual(db.execute("SELECT logical,attempt,receipt FROM audit_receipts ORDER BY logical").fetchall(), receipts)
            self.assertEqual(db.execute("SELECT task_id,attempts,state,receipt FROM audit_tasks ORDER BY task_id").fetchall(), before_states)

    def table_fixture(self, directory, *, include_headers=False, empty=False):
        directory.mkdir()
        source = directory / "source"
        source.mkdir()
        (source / "records.json").write_text(json.dumps([
            {"X": "2", "Y": "4"}, {"X": "3", "Y": "6"},
        ]), encoding="utf-8")
        path = directory / "template.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Audit"
        wording = ("Write source values X and Y in B2:C2. Select X > 9 when no records are expected. "
                   "Count source records in E2 and describe the count in F2.")
        sheet["A1"] = wording
        sheet["A5"] = "The complete audit scope must follow every controlling instruction."
        for cell in ("B2", "C2", "B5", "C5"):
            sheet[cell] = 777
        sheet["D2"] = "Preserved spacer"
        book.save(path)
        book.close()
        template = inspect_template(path)
        inventory = index_sources(source, directory / "cache")
        refs = [{"sheet": "Audit", "cell": "A1", "text": wording}]
        operation = {"type": "table", "table_id": inventory["tables"][0]["id"],
                     "include_headers": include_headers,
                     "columns": [{"heading": field, "field": field, "value_type": "decimal"} for field in ("X", "Y")]}
        if empty:
            operation["filters"] = [{"field": "X", "op": "gt", "value": "9"}]
        task = {"id": "table", "sheet": "Audit", "target": "B2", "kind": "table",
                "depends_on": [], "operation": operation, "requirement_refs": refs}
        issue = {"category": "inventory_page_unresolved", "reason": "One independent inventory page exhausted its original budget."}
        plan = {"version": 1, "template_sha256": template["sha256"], "scope": {}, "tasks": [task],
                "issues": [issue], "cells": [
                    {"sheet": "Audit", "cell": cell, "kind": "output", "task_id": "table", "reason": "Current table"}
                    for cell in ("B2", "C2", "B5", "C5")],
                "requirement_manifest": make_manifest(template, [{"sheet": "Audit", "target": "B2", "metric": "table",
                    "description": wording, "refs": refs,
                    "output_columns": [{"heading": field, "role": "value", "refs": refs} for field in ("X", "Y")]}], issues=[issue])}
        plan["cells"].extend({"sheet": "Audit", "cell": cell, "kind": "static", "reason": "Preserved instruction or spacer"}
                             for cell in ("A1", "D2"))
        plan["cells"].append({"sheet": "Audit", "cell": "A5", "kind": "unresolved", "classification_unknown": True,
                              "reason": "Ownership unresolved after failed discovery."})
        context = {"inventory": inventory, "template_path": str(path), "scope": {}}
        result = execute_task(task, context)
        self.assertEqual(result["status"], "computed", result)
        self.assertTrue(verify_task(task, result, context)["passed"])
        policy = directory / "publication-policy.json"
        atomic_json(policy, {"plan": plan, "template": template})
        context["publication_policy"] = {"path": str(policy), "sha256": sha256_file(policy)}
        self.assertEqual(receipt_issues(task, result, context), [])
        return path, plan, template, result

    def test_dynamic_table_headers_and_stale_tail_remain_unresolved_without_candidate_mutation(self):
        for headers in (False, True):
            with self.subTest(include_headers=headers):
                directory = self.root / str(headers)
                path, plan, template, result = self.table_fixture(directory, include_headers=headers)
                outcome = {"results": {"table": result}, "issues": []}
                before = copy.deepcopy(outcome)
                entries, writes, issues, summary = final_accountability(plan, template, outcome)
                self.assertEqual(outcome, before)
                self.assertEqual(summary["verified_cells"], 0)
                self.assertEqual(summary["no_matching_cells"], 0)
                self.assertFalse(any(issue.get("task_id") == "table" for issue in issues), issues)
                intended = {(write["sheet"], write["cell"]) for write in result["writes"]} | {
                    ("Audit", "B5"), ("Audit", "C5")}
                self.assertTrue(intended <= {(write["sheet"], write["cell"]) for write in writes})
                self.assertTrue(all(write.get("value") is None for write in writes))
                self.assertTrue(all(entry["status"] == "unresolved" for entry in entries if entry.get("task_id") == "table"))
                target = directory / "report.xlsx"
                write_report(path, target, writes)
                checked = verify_saved_report(path, target, writes, [])
                self.assertTrue(checked["original_parts_preserved"])
                self.assertEqual(checked["writes"], len(writes))
                saved = load_workbook(target, data_only=True)
                try:
                    for sheet, cell in intended:
                        self.assertIsNone(saved[sheet][cell].value)
                    self.assertEqual(saved["Audit"]["D2"].value, "Preserved spacer")
                    self.assertEqual(saved["Audit"]["A5"].value, "The complete audit scope must follow every controlling instruction.")
                finally:
                    saved.close()
                # Ordinary unresolved cells without an inventory failure do not
                # revoke the fully inventoried table's intended outputs.
                complete = copy.deepcopy(plan)
                complete["issues"] = []
                complete["requirement_manifest"] = make_manifest(template, plan["requirement_manifest"]["requirements"])
                _, normal_writes, _, normal_summary = final_accountability(complete, template, outcome)
                self.assertGreater(normal_summary["verified_cells"], 0)
                self.assertTrue(any(write.get("value") is not None for write in normal_writes))

    def test_empty_population_is_not_published_as_a_verified_absence(self):
        path, plan, template, result = self.table_fixture(self.root / "empty", empty=True)
        self.assertEqual(result["outcome"], "no_matching_records")
        entries, writes, issues, summary = final_accountability(plan, template, {"results": {"table": result}, "issues": []})
        self.assertEqual(summary["no_matching_cells"], 0)
        self.assertEqual(summary["verified_cells"], 0)
        self.assertTrue(all(entry["status"] == "unresolved" for entry in entries if entry.get("task_id") == "table"))
        self.assertTrue(all(write.get("value") is None for write in writes))
        self.assertFalse(any(issue.get("task_id") == "table" for issue in issues), issues)

    def test_descendant_observation_remains_a_provisional_candidate(self):
        directory = self.root / "observation"
        path, plan, template, table_result = self.table_fixture(directory)
        inventory = index_sources(directory / "source", directory / "cache")
        refs = plan["tasks"][0]["requirement_refs"]
        count = {"id": "count", "sheet": "Audit", "target": "E2", "kind": "aggregate", "depends_on": [],
                 "requirement_refs": refs, "operation": {"type": "aggregate", "aggregate": "count",
                                                          "table_id": inventory["tables"][0]["id"]}}
        observation = {"id": "observation", "sheet": "Audit", "target": "F2", "kind": "observation",
                       "depends_on": ["count"], "requirement_refs": refs,
                       "operation": {"type": "observation", "text": "Current count: {total}",
                                     "variables": {"total": "count"}}}
        plan["tasks"].extend([count, observation])
        plan["cells"].extend({"sheet": "Audit", "cell": task["target"], "task_id": task["id"],
                              "kind": "observation" if task is observation else "output", "reason": "Current record count"}
                             for task in (count, observation))
        plan["requirement_manifest"] = make_manifest(template, [*plan["requirement_manifest"]["requirements"],
            *({"sheet": "Audit", "target": task["target"], "metric": metric, "description": "Current record count", "refs": refs}
              for task, metric in ((count, "count"), (observation, "observation")))], issues=plan["issues"])
        context = {"inventory": inventory, "template_path": str(path), "scope": {}, "upstream": {}}
        count_result = execute_task(count, context)
        self.assertTrue(verify_task(count, count_result, context)["passed"])
        context["upstream"] = {"count": count_result}
        observed = execute_task(observation, context)
        checked = verify_task(observation, observed, context)
        self.assertTrue(checked["passed"], {"result": observed, "verification": checked})
        self.assertEqual(observed["value"], "Current count: 2")
        outcome = {"results": {"table": table_result, "count": count_result, "observation": observed}, "issues": []}
        retained = copy.deepcopy(outcome)
        entries, writes, issues, summary = final_accountability(plan, template, outcome)
        self.assertEqual(outcome, retained)
        self.assertEqual(summary["verified_cells"], 0)
        entry = next(entry for entry in entries if entry["cell"] == "F2")
        self.assertEqual((entry["status"], entry["candidate_status"]), ("unresolved", "provisional"))
        self.assertIsNone(next(write["value"] for write in writes if write["cell"] == "F2"))
        self.assertFalse(any(issue.get("task_id") in outcome["results"] for issue in issues), issues)


if __name__ == "__main__":
    unittest.main()
