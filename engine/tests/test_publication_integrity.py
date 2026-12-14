"""Task-local publication, saved-file reconstruction and durable retry boundaries."""

import copy
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.datavalidation import DataValidation

from getittaxed.contracts import PlanError
from getittaxed.ledger import Ledger, LedgerError
from getittaxed.publication import receipt_issues
from getittaxed.requirements import make_manifest
from getittaxed.service import Application, final_accountability
from getittaxed.updates import sha256_file
from getittaxed.workbooks import inspect_template, write_report


class PublicationIntegrity(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "template.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Report"
        sheet["A1"] = "Count items"
        sheet["B1"] = 777
        sheet["A2"] = "Select the applicable response"
        dropdown = DataValidation(type="list", formula1='"Yes,No"', allow_blank=False)
        sheet.add_data_validation(dropdown)
        dropdown.add(sheet["B2"])
        sheet.merge_cells("D2:E2")
        workbook.save(self.path)
        workbook.close()
        self.template = inspect_template(self.path)
        self.requirements = []
        self.tasks = []
        self.cells = []
        for ident, target, instruction, text, metric, operation in [
            (
                "quantity",
                "B1",
                "A1",
                "Count items",
                "count",
                {"type": "aggregate", "aggregate": "count", "table_id": "data"},
            ),
            (
                "response",
                "B2",
                "A2",
                "Select the applicable response",
                "lookup",
                {"type": "lookup", "field": "Response", "table_id": "data"},
            ),
        ]:
            refs = [{"sheet": "Report", "cell": instruction, "text": text}]
            self.requirements.append(
                {"sheet": "Report", "target": target, "metric": metric, "description": text, "refs": refs}
            )
            self.tasks.append(
                {
                    "id": ident,
                    "sheet": "Report",
                    "target": target,
                    "kind": operation["type"],
                    "depends_on": [],
                    "requirement_refs": refs,
                    "operation": operation,
                }
            )
            self.cells.append(
                {"sheet": "Report", "cell": target, "kind": "output", "task_id": ident, "reason": text}
            )
        self.plan = {
            "version": 1,
            "template_sha256": self.template["sha256"],
            "tasks": self.tasks,
            "cells": self.cells,
            "issues": [],
            "scope": {},
            "requirement_manifest": make_manifest(self.template, self.requirements),
        }
        self.count = self.result("B1", "3", "decimal")
        self.answer = self.result("B2", "Yes", "text")
        self.run = "audit"
        self.branch = "branch"

    @staticmethod
    def result(target, value, value_type):
        return {
            "status": "computed",
            "value": value,
            "evidence": {"checked_rows": 3},
            "writes": [
                {"sheet": "Report", "cell": target, "kind": "value", "value": value, "value_type": value_type}
            ],
        }

    def context(self):
        policy = self.root / "policy.json"
        policy.write_text(json.dumps({"plan": self.plan, "template": self.template}), encoding="utf-8")
        return {"publication_policy": {"path": str(policy), "sha256": sha256_file(policy)}}

    def test_final_gate_does_not_duplicate_source_lineage_or_alias_writes(self):
        class Lineage(list):
            def __deepcopy__(self, memo):
                raise AssertionError("Publication duplicated the retained physical population")

        self.count["evidence"]["selected_rows"] = Lineage([[["source", 1]]])
        self.assertEqual(receipt_issues(self.tasks[0], self.count, self.context()), [])
        _, writes, issues, summary = final_accountability(
            self.plan, self.template, {"results": {"quantity": self.count, "response": self.answer}, "issues": []}
        )
        self.assertEqual(issues, [])
        self.assertEqual(summary["verified_cells"], 2)
        original = self.count["writes"][0]["value"]
        next(w for w in writes if w["cell"] == "B1")["value"] = "changed"
        self.assertEqual(self.count["writes"][0]["value"], original)
        self.assertEqual(self.count["evidence"]["selected_rows"], [[["source", 1]]])

    def test_invalid_dropdown_still_blocked_without_copying_lineage(self):
        self.answer["writes"][0]["value"] = self.answer["value"] = "Not in the list"
        before = copy.deepcopy(self.answer)
        entries, _, issues, _ = final_accountability(
            self.plan, self.template, {"results": {"quantity": self.count, "response": self.answer}, "issues": []}
        )
        self.assertEqual(self.answer, before)
        self.assertIn("response", {item.get("task_id") for item in issues})
        self.assertEqual({e["cell"]: e["status"] for e in entries}, {"B1":"verified", "B2":"unresolved"})

    def test_pending_dropdown_does_not_invalidate_independent_receipt(self):
        self.assertEqual(receipt_issues(self.tasks[0], self.count, self.context()), [])
        _, _, final_issues, _ = final_accountability(
            self.plan, self.template, {"results": {"quantity": self.count, "response": self.answer}, "issues": []}
        )
        self.assertEqual(final_issues, [])

    def test_changed_effective_metric_clears_only_the_wrong_result(self):
        wrong = copy.deepcopy(self.tasks[0])
        wrong["operation"].update(aggregate="sum", field="Measure")
        repaired = {**self.count, "effective_task": wrong, "repair_receipt": {"attempt": 2}}
        entries, writes, issues, _ = final_accountability(
            self.plan, self.template, {"results": {"quantity": repaired, "response": self.answer}, "issues": []}
        )
        self.assertEqual({e["cell"]: e["status"] for e in entries}, {"B1": "unresolved", "B2": "verified"})
        self.assertEqual({w["cell"]: w["value"] for w in writes}, {"B1": None, "B2": "Yes"})
        self.assertIn("quantity", {i.get("task_id") for i in issues})

    def test_nonanchor_merged_target_rejected_before_receipt_acceptance(self):
        self.requirements[0]["target"] = self.tasks[0]["target"] = self.cells[0]["cell"] = "E2"
        self.plan["requirement_manifest"] = make_manifest(self.template, self.requirements)
        issues = receipt_issues(self.tasks[0], self.result("E2", "3", "decimal"), self.context())
        self.assertTrue(
            any(i["category"] == "output_geometry" and i["task_id"] == "quantity" for i in issues), issues
        )

    def publish(self, application, value, limit=4):
        destination = self.root / "report.xlsx"
        application._publish_workbook(
            self.run,
            self.branch,
            str(self.path),
            destination,
            self.result("B1", value, "decimal")["writes"],
            [],
            limit,
        )
        return destination

    def test_corrupt_writer_cannot_publish_777_or_reset_budget_with_new_content(self):
        app_dir = self.root / "app"
        app = Application(app_dir)

        def faulty_writer(src, dst, writes, *, annotations):
            shutil.copyfile(src, dst)
            return {"path": str(dst)}

        with patch("getittaxed.service.write_report", side_effect=faulty_writer) as mocked:
            with self.assertRaises(PlanError):
                self.publish(app, "3", limit=2)
            self.assertEqual(mocked.call_count, 2)
            with self.assertRaises(PlanError):
                self.publish(Application(app_dir), "4", limit=4)
            self.assertEqual(mocked.call_count, 4)
            with self.assertRaises(PlanError):
                self.publish(Application(app_dir), "5", limit=4)
            self.assertEqual(mocked.call_count, 4)
        self.assertFalse((self.root / "report.xlsx").exists())
        self.assertEqual(app.ledger.publication_state(self.run, self.branch + ":workbook")["attempts"], 4)

    def test_verified_publication_skips_repairs_and_unchanged_resume(self):
        app_dir = self.root / "app"
        app = Application(app_dir)
        with patch("getittaxed.service.write_report", wraps=write_report) as writer:
            destination = self.publish(app, "3")
            self.publish(Application(app_dir), "3")
            self.assertEqual(writer.call_count, 1)
        state = app.ledger.publication_state(self.run, self.branch + ":workbook")
        self.assertEqual((state["attempts"], state["state"]), (1, "verified"))
        saved = load_workbook(destination, data_only=True)
        self.assertEqual(saved["Report"]["B1"].value, 3)
        saved.close()

    def test_legacy_write_and_note_order_reuses_original_bytes_receipt_and_budget(self):
        app_dir = self.root / "app"
        app = Application(app_dir)
        destination = self.root / "report.xlsx"
        writes = [*self.answer["writes"], *self.count["writes"]]
        notes = [{"sheet": "Report", "cell": "B2", "text": "Checked response"},
                 {"sheet": "Report", "cell": "B1", "text": "Checked count"}]
        app._publish_workbook(self.run, self.branch, str(self.path), destination, writes, notes, 4)
        original = destination.read_bytes()
        state = app.ledger.publication_state(self.run, self.branch + ":workbook")
        events = app.ledger.events(self.run)
        with patch("getittaxed.service.write_report", wraps=write_report) as writer:
            for _ in range(6):
                Application(app_dir)._publish_workbook(self.run, self.branch, str(self.path),
                    destination, list(reversed(writes)), list(reversed(notes)), 4)
            writer.assert_not_called()
        self.assertEqual(original, destination.read_bytes())
        self.assertEqual(state, app.ledger.publication_state(self.run, self.branch + ":workbook"))
        self.assertEqual(events, app.ledger.events(self.run))

    def test_changed_content_cannot_bypass_original_saved_file_commitment(self):
        app = Application(self.root / "app")
        destination = self.publish(app, "3")
        original = destination.read_bytes()
        state = app.ledger.publication_state(self.run, self.branch + ":workbook")
        destination.write_bytes(original + b"changed archive")
        with patch("getittaxed.service.write_report", wraps=write_report) as writer:
            with self.assertRaisesRegex(PlanError, "changed after verification"):
                self.publish(app, "4")
            writer.assert_not_called()
        self.assertEqual(original + b"changed archive", destination.read_bytes())
        self.assertEqual(state, app.ledger.publication_state(self.run, self.branch + ":workbook"))

    def test_unavailable_legacy_saved_check_preserves_publication_for_retry(self):
        app = Application(self.root / "app")
        destination = self.publish(app, "3")
        original = destination.read_bytes()
        state = app.ledger.publication_state(self.run, self.branch + ":workbook")
        with patch("getittaxed.publication.verify_saved_report", side_effect=PermissionError("Temporarily unreadable")), \
             patch("getittaxed.service.write_report", wraps=write_report) as writer:
            with self.assertRaisesRegex(PermissionError, "Temporarily unreadable"):
                self.publish(app, "4")
            writer.assert_not_called()
        self.assertEqual(original, destination.read_bytes())
        self.assertEqual(state, app.ledger.publication_state(self.run, self.branch + ":workbook"))

    def test_genuine_partial_report_changes_keep_original_publication_limit(self):
        app = Application(self.root / "app")
        destination = self.publish(app, "3")
        for value in ("4", "5", "6"):
            self.publish(app, value)
        state = app.ledger.publication_state(self.run, self.branch + ":workbook")
        self.assertEqual((4, "verified"), (state["attempts"], state["state"]))
        saved = load_workbook(destination, data_only=True)
        self.assertEqual(6, saved["Report"]["B1"].value)
        saved.close()
        original = destination.read_bytes()
        with self.assertRaisesRegex(PlanError, "exhausted"):
            self.publish(app, "7")
        self.assertEqual(original, destination.read_bytes())
        self.assertEqual(4, app.ledger.publication_state(self.run, self.branch + ":workbook")["attempts"])

    def test_partial_to_verified_filename_keeps_prior_file_and_original_budget(self):
        app = Application(self.root / "app")
        partial = self.root / "001-Audit-PARTIAL.xlsx"
        verified = self.root / "001-Audit-VERIFIED.xlsx"
        app._publish_workbook(self.run, self.branch, str(self.path), partial,
                             self.result("B1", None, "decimal")["writes"], [], 4)
        prior_bytes = partial.read_bytes()
        prior = app.ledger.publication_state(self.run, self.branch + ":workbook")
        result = app._publish_workbook(self.run, self.branch, str(self.path), verified,
                                      self.count["writes"], [], 4)
        self.assertEqual(str(verified), result["path"])
        self.assertEqual(prior_bytes, partial.read_bytes())
        current = app.ledger.publication_state(self.run, self.branch + ":workbook")
        self.assertEqual((2, "verified"), (current["attempts"], current["state"]))
        saved = load_workbook(verified, data_only=True)
        self.assertEqual(3, saved["Report"]["B1"].value)
        saved.close()
        with closing(sqlite3.connect(app.ledger.path)) as db:
            receipt, = db.execute("SELECT receipt FROM audit_publication_receipts WHERE run=? AND branch=? AND attempt=1",
                                 (self.run, self.branch + ":workbook")).fetchone()
        self.assertEqual(prior["receipt"], receipt)

    def test_revocation_retains_immutable_receipt_and_original_attempt_budget(self):
        path = self.root / "ledger.sqlite"
        ledger = Ledger(path)
        owners = {"quantity": "logical-count", "response": "logical-answer"}
        ledger.begin(self.run, self.branch, "identical-run-inputs", owners)
        for task_id, logical in owners.items():
            n = ledger.claim(self.run, self.branch, logical, 4)
            receipt = self.count if task_id == "quantity" else self.answer
            ledger.complete_attempt(
                self.run,
                self.branch,
                logical,
                n,
                result=receipt,
                verification={"passed": True, "checks": [{"name": "initial evidence", "passed": True}]},
            )
        failure = {
            "task_id": "quantity",
            "category": "publication_mismatch",
            "reason": "Original count cannot be displayed.",
        }
        self.assertEqual(ledger.reject_publication(self.run, self.branch, [failure]), ["quantity"])
        fresh = Ledger(path)
        fresh.begin(self.run, self.branch, "identical-run-inputs", owners)
        with closing(sqlite3.connect(path)) as db:
            row = db.execute(
                "SELECT receipt FROM audit_receipts WHERE logical='logical-count' AND attempt=1"
            ).fetchone()
            self.assertEqual(json.loads(row[0])["result"], self.count)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE audit_receipts SET receipt='{}' WHERE logical='logical-count'")
        for remaining in (2, 3, 4):
            self.assertEqual(fresh.claim(self.run, self.branch, "logical-count", 4), remaining)
            fresh.complete_attempt(
                self.run,
                self.branch,
                "logical-count",
                remaining,
                category="publication_mismatch",
                reason="Rejected.",
            )
        with self.assertRaises(LedgerError):
            fresh.claim(self.run, self.branch, "logical-count", 4)
        healthy = fresh.states(self.run, self.branch)["response"]
        self.assertEqual((healthy["attempts"], healthy["state"]), (1, "verified"))
