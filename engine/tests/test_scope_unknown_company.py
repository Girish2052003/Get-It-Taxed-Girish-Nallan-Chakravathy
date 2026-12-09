"""Unknown source identities remain visible during explicit-company discovery."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed.execution import execute_task, verify_task
from getittaxed import execution
from getittaxed.service import discover_scopes
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template


class UnknownCompanyScopeTests(unittest.TestCase):
    def discover(self, rows, *, period=False, workbook=False, compute=False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            incoming = root / "incoming"
            incoming.mkdir()
            headers = ["Company", "Branch", "Date"]
            if workbook:
                source = Workbook()
                source.active.append(headers)
                for row in rows:
                    source.active.append(row)
                source.active.add_table(Table(displayName="ScopeRecords", ref=f"A1:C{len(rows)+1}"))
                source.save(incoming / "records.xlsx")
                source.close()
            else:
                # Named records declare their fields independently of a
                # heuristic about the first physical row being a header.
                (incoming / "records.json").write_text(
                    json.dumps([dict(zip(headers, row)) for row in rows]), encoding="utf-8")
            inventory = index_sources(incoming, root / "cache")
            template = root / "current.xlsx"
            book = Workbook()
            book.active.title = "Audit"
            instruction = "Count every source record for company ACME separately for every Branch."
            book.active["A1"] = instruction
            book.save(template)
            book.close()
            ref = {"sheet": "Audit", "cell": "A1", "text": instruction}
            fields = {"company": "Company", "branch": "Branch"}
            if period:
                fields["date"] = "Date"
            task = {"id": "count", "sheet": "Audit", "target": "B1", "kind": "aggregate",
                    "depends_on": [], "requirement_refs": [ref], "operation": {
                        "aggregate": "count", "relation": {"type": "source",
                            "table_id": inventory["tables"][0]["id"], "scope_fields": fields}}}
            scope = {"company": "ACME", "branches": [], "metadata": {"requirement_refs": [ref]}}
            if period:
                scope.update(period_start="2026-01-01", period_end="2026-06-30")
            plan = {"version": 1, "template_sha256": inspect_template(template)["sha256"],
                    "scope": scope, "tasks": [task], "cells": [], "issues": []}
            context = {"inventory": inventory, "template_path": str(template)}
            issues = []
            scopes = discover_scopes(plan, inventory, issues, context=context)
            results = []
            if compute:
                for discovered in scopes:
                    current = {**context, "scope": discovered}
                    result = execute_task(task, current)
                    results.append((result, verify_task(task, result, current)))
            return scopes, issues, results

    def test_blank_company_cannot_silently_disappear_from_requested_all_branches(self):
        for missing in ("", "   "):
            with self.subTest(missing=repr(missing)):
                scopes, issues, results = self.discover([
                    ("ACME", "East", "2026-03-01"), (missing, "West", "2026-03-02")], compute=True)
                self.assertEqual([("ACME", "East")], [(s["company"], s["branch"]) for s in scopes])
                self.assertTrue(any(i.get("category") == "scope_ambiguous"
                                    and i.get("row") == 2 and i.get("dimension") == "company"
                                    for i in issues), issues)
                self.assertEqual("unresolved", results[0][0]["status"])
                self.assertFalse(results[0][1]["passed"])

    def test_known_out_of_period_missing_company_remains_excluded_without_an_issue(self):
        scopes, issues, _ = self.discover([
            ("ACME", "East", "2026-03-01"), ("   ", "West", "2025-03-02")], period=True)
        self.assertEqual(["East"], [s["branch"] for s in scopes])
        self.assertEqual([], issues)

    def test_unknown_period_and_company_cannot_be_classified_outside_scope(self):
        _, issues, _ = self.discover([
            ("ACME", "East", "2026-03-01"), ("   ", "West", "unknown")], period=True)
        self.assertTrue(any(i.get("category") == "scope_ambiguous" and i.get("row") == 2
                            and "period" in i["reason"] for i in issues), issues)

    def test_known_other_company_does_not_require_its_missing_branch_or_date(self):
        scopes, issues, _ = self.discover([
            ("ACME", "East", "2026-03-01"), ("Other Entity", "", "unknown")], period=True)
        self.assertEqual(["East"], [s["branch"] for s in scopes])
        self.assertEqual([], issues)

    def test_unavailable_formula_company_is_reported_without_using_a_cache(self):
        scopes, issues, _ = self.discover([
            ("ACME", "East", "2026-03-01"), ('="ACME"', "West", "2026-03-02")],
            period=True, workbook=True)
        self.assertEqual(["East"], [s["branch"] for s in scopes])
        self.assertTrue(any(i.get("category") == "scope_ambiguous" and i.get("row") == 3
                            and i.get("dimension") == "company" for i in issues), issues)

    def selection_case(self, dimension, *, relational, padded=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        incoming = root / "incoming"
        incoming.mkdir()
        second = ["ACME", "East"]
        second[0 if dimension == "company" else 1] = (
            "  acme  " if dimension == "company" else "  east  ") if padded else " \t\u00a0 "
        (incoming / "records.json").write_text(json.dumps([
            {"Company": "ACME", "Branch": "East"},
            dict(zip(("Company", "Branch"), second))]), encoding="utf-8")
        inventory = index_sources(incoming, root / "cache")
        template = root / "current.xlsx"
        book = Workbook()
        book.active.title = "Audit"
        text = "Count every source record for company ACME at branch East."
        book.active["A1"] = text
        book.save(template)
        book.close()
        source = {"table_id": inventory["tables"][0]["id"],
                  "scope_fields": {"company": "Company", "branch": "Branch"}}
        operation = {"aggregate": "count", **({"relation": {"type": "source", **source}}
                                              if relational else source)}
        task = {"id": "count", "sheet": "Audit", "target": "B1", "kind": "aggregate",
                "depends_on": [], "requirement_refs": [{"sheet": "Audit", "cell": "A1", "text": text}],
                "operation": operation}
        context = {"inventory": inventory, "template_path": str(template),
                   "scope": {"company": "ACME", "branch": "East"}}
        return task, context

    def test_explicit_scope_cannot_exclude_whitespace_as_a_different_identity(self):
        for relational in (False, True):
            for dimension in ("company", "branch"):
                with self.subTest(relational=relational, dimension=dimension):
                    task, context = self.selection_case(dimension, relational=relational)
                    result = execute_task(task, context)
                    self.assertEqual("unresolved", result["status"], result)
                    self.assertEqual("missing", result["category"])
                    self.assertEqual([], result["writes"])
                    self.assertFalse(verify_task(task, result, context)["passed"])

    def test_verifier_rejects_receipt_from_old_whitespace_exclusion(self):
        original_coerce = execution.coerce
        def old_fold(value, mode, fmt=None):
            return str(value).strip().casefold() if mode == "fold" else original_coerce(value, mode, fmt)
        for relational in (False, True):
            for dimension in ("company", "branch"):
                with self.subTest(relational=relational, dimension=dimension):
                    task, context = self.selection_case(dimension, relational=relational)
                    with patch.object(execution, "coerce", old_fold):
                        old_receipt = execute_task(task, context)
                    self.assertEqual("computed", old_receipt["status"], old_receipt)
                    self.assertEqual("1", old_receipt["value"])
                    unchanged = copy.deepcopy(old_receipt)
                    verdict = verify_task(task, old_receipt, context)
                    self.assertFalse(verdict["passed"], verdict)
                    self.assertEqual(old_receipt, unchanged)

    def test_padding_and_case_around_known_identity_remain_supported(self):
        for relational in (False, True):
            for dimension in ("company", "branch"):
                with self.subTest(relational=relational, dimension=dimension):
                    task, context = self.selection_case(dimension, relational=relational, padded=True)
                    result = execute_task(task, context)
                    self.assertEqual("computed", result["status"], result)
                    self.assertEqual("2", result["value"])
                    self.assertTrue(verify_task(task, result, context)["passed"])


if __name__ == "__main__":
    unittest.main()
