"""Scope discovery cannot silently discard a source record that resembles a heading."""
import copy
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from getittaxed import execution, sources
from getittaxed.service import discover_scopes
from getittaxed.workbooks import inspect_template
from engine.tests.source_layout_fixture import source_header


class ScopeDetailCandidateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        incoming = self.root / "incoming"
        incoming.mkdir()
        (incoming / "records.csv").write_text("Company,Branch\nACME,East\nCompany,Branch\n")
        self.inventory = sources.index_sources(incoming, self.root / "cache")
        table = self.inventory["tables"][0]
        self.template = self.root / "template.xlsx"
        text = ("Count every record for every Company and Branch, including Company named Company "
                "and Branch named Branch.")
        book = Workbook()
        book.active.title = "Audit"
        book.active["A1"] = text
        layout = "Exclude the source title and column headings only at their exactly bound locations. Repeated later caption text may be a record."
        book.active["A2"] = layout
        self.header_ref = {"sheet": "Audit", "cell": "A2", "text": layout}
        book.save(self.template)
        ref = {"sheet": "Audit", "cell": "A1", "text": text}
        self.task = {"id": "count", "sheet": "Audit", "target": "B1", "kind": "aggregate",
                     "depends_on": [], "requirement_refs": [ref, self.header_ref],
                     "operation": {"aggregate": "count", "relation": {
                         "type": "source", "table_id": table["id"],
                         "header": source_header(["Company", "Branch"], self.header_ref),
                         "scope_fields": {"company": "Company", "branch": "Branch"},
                         "detail_key": {"fields": ["Company", "Branch"], "exclude_roles": [],
                                        "include_roles": ["ambiguous_header"], "requirement": ref}}}}
        self.plan = {"version": 1, "template_sha256": inspect_template(self.template)["sha256"],
                     "scope": {}, "cells": [{"sheet": "Audit", "cell": "B1", "kind": "output",
                                                "task_id": "count", "reason": "Requested count"}],
                     "tasks": [self.task], "issues": []}
        self.context = {"inventory": self.inventory, "template_path": str(self.template)}

    def test_cited_positive_candidate_contributes_its_actual_company_and_branch(self):
        issues = []
        scopes = discover_scopes(self.plan, self.inventory, issues, context=self.context)
        self.assertEqual({("ACME", "East"), ("Company", "Branch")},
                         {(scope["company"], scope["branch"]) for scope in scopes})
        self.assertEqual([], issues)
        for scope in scopes:
            context = {**self.context, "scope": scope}
            result = execution.execute_task(self.task, context)
            self.assertEqual("computed", result["status"], result)
            self.assertEqual("1", result["value"])
            self.assertTrue(execution.verify_task(self.task, result, context)["passed"])

    def test_unapproved_or_ungrounded_candidate_is_a_visible_scope_issue(self):
        for mutation in ("no_rule", "no_include", "wrong_citation", "missing_template_context"):
            with self.subTest(mutation=mutation):
                plan = copy.deepcopy(self.plan)
                relation = plan["tasks"][0]["operation"]["relation"]
                context = self.context
                if mutation == "no_rule":
                    del relation["detail_key"]
                elif mutation == "no_include":
                    relation["detail_key"].pop("include_roles")
                    relation["detail_key"]["exclude_roles"] = ["ambiguous_header"]
                elif mutation == "wrong_citation":
                    relation["detail_key"]["requirement"]["text"] = "Invented Company and Branch instruction"
                else:
                    context = None
                issues = []
                discover_scopes(plan, self.inventory, issues, context=context)
                self.assertTrue(issues, mutation)
                self.assertTrue(all(issue["category"] == "scope_ambiguous" for issue in issues))

    def test_partial_or_unavailable_candidate_identifiers_remain_scope_issues(self):
        cases = (("partial", ["Company"], True, "ambiguous_section"),
                 ("unavailable", ["Total", "=SUM(B3)"], False, "ambiguous_summary"))
        for name, candidate, merged, role in cases:
            with self.subTest(name=name):
                incoming = self.root / name
                incoming.mkdir()
                book = Workbook()
                page = book.active
                page.append(["Current report"])
                page.merge_cells("A1:C1")
                page.append(["Company", "Branch", "Amount"])
                page.append(["ACME", "East", 5])
                page.append(candidate)
                if merged:
                    page.merge_cells("A4:C4")
                book.save(incoming / "records.xlsx")
                inventory = sources.index_sources(incoming, self.root / (name + "-cache"))
                table = inventory["tables"][0]
                rows = list(sources.iter_records(inventory, table["id"]))
                self.assertEqual(role, rows[-1]["evidence"]["row_role"])
                plan = copy.deepcopy(self.plan)
                relation = plan["tasks"][0]["operation"]["relation"]
                relation["table_id"] = table["id"]
                relation["header"] = source_header(["Company", "Branch", "Amount"], self.header_ref, row=2,
                    preamble=[{"row": 1, "mode": "header", "cells": [{"column": 1, "value": "Current report"}]}])
                relation["detail_key"]["include_roles"] = [role]
                issues = []
                discover_scopes(plan, inventory, issues, context=self.context)
                self.assertTrue(issues, name)
                self.assertTrue(all(issue["category"] == "scope_ambiguous" for issue in issues))

    def test_whitespace_scope_identity_is_unknown_without_broadening_other_companies(self):
        incoming = self.root / "blank-scope"
        incoming.mkdir()
        (incoming / "records.csv").write_text("Company,Branch\nACME,East\n   ,West\n")
        inventory = sources.index_sources(incoming, self.root / "blank-scope-cache")
        plan = copy.deepcopy(self.plan)
        relation = plan["tasks"][0]["operation"]["relation"]
        relation["table_id"] = inventory["tables"][0]["id"]
        del relation["detail_key"]
        issues = []
        scopes = discover_scopes(plan, inventory, issues, context=self.context)
        self.assertEqual([("ACME", "East")], [(scope["company"], scope["branch"]) for scope in scopes])
        self.assertEqual({(3, "company")}, {(issue["row"], issue["dimension"]) for issue in issues})


if __name__ == "__main__":
    unittest.main()
