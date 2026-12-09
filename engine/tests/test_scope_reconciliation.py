"""Independent citations to the same company must not duplicate audit branches."""

import copy
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from getittaxed.execution import execute_task, verify_task
from getittaxed.planning import merge_scopes, normalize_scope
from getittaxed.requirements import evidence_index
from getittaxed.service import discover_scopes
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template


class ScopeReconciliation(unittest.TestCase):
    def declarations(self):
        evidence = {
            ("Current settings", "C4"): ["Copper Supply: Harbor, Upland"],
            ("Current settings", "C7"): ["Willow Works: Coast"],
            ("Current settings", "D4"): ["Copper Supply applies to Harbor and Upland."],
            ("Current settings", "D7"): ["Willow Works applies to Coast."],
            ("Period", "F9"): ["2027-01-01 to 2027-03-31"],
            ("Period", "F10"): ["2027-01-01 to 2027-06-30"],
        }
        values = []
        for column in ("C", "D"):
            companies = []
            for row, name, branches in ((4, "Copper Supply", ["Harbor", "Upland"]),
                                        (7, "Willow Works", ["Coast"])):
                companies.append({"company": name, "branches": branches, "metadata": {
                    "requirement_refs": [{"sheet": "Current settings", "cell": f"{column}{row}"}],
                    "period_refs": [{"sheet": "Period", "cell": "F9"}]}})
            values.append(normalize_scope({"companies": companies}, evidence))
        return values, evidence

    def test_blind_inventory_citations_coalesce_same_company_without_duplicate_reports(self):
        values, _ = self.declarations()
        original = copy.deepcopy(values)
        merged, issues = merge_scopes(values)
        self.assertEqual([], issues)
        self.assertEqual(2, len(merged["companies"]))
        self.assertEqual(values, original, "Reconciliation must not mutate accepted page evidence.")
        for company in merged["companies"]:
            self.assertEqual(2, len(company["metadata"]["requirement_refs"]))
            self.assertEqual("2027-03-31", company["period_end"])
        scopes = discover_scopes({"version": 1, "template_sha256": "0" * 64, "scope": merged,
                                  "cells": [], "tasks": [], "issues": []}, {"tables": []})
        self.assertEqual({("Copper Supply", "Harbor"), ("Copper Supply", "Upland"),
                          ("Willow Works", "Coast")}, {(s["company"], s["branch"]) for s in scopes})

    def test_conflicting_periods_remain_issues_instead_of_duplicate_companies(self):
        values, evidence = self.declarations()
        second = values[1]["companies"][0]
        second.pop("period_start")
        second.pop("period_end")
        second["metadata"]["period_refs"] = [{"sheet": "Period", "cell": "F10"}]
        values[1] = normalize_scope(values[1], evidence)
        merged, issues = merge_scopes(values)
        self.assertEqual(2, len(merged["companies"]))
        self.assertTrue(any(i["category"] == "scope_ambiguous" and "period_end" in i["reason"]
                            for i in issues), issues)
        self.assertEqual(2, len(merged["companies"][0]["metadata"]["period_refs"]))

    def test_whitespace_and_case_variants_keep_all_original_branches_aliases_and_metadata(self):
        values, evidence = self.declarations()
        evidence["Current settings", "D4"] = ["copper   supply: Lowland. Alias Copper Trading."]
        changed = values[1]["companies"][0]
        changed.update(company="copper   supply", branches=["Lowland"], aliases=["Copper Trading"])
        changed["metadata"]["review_context"] = "Current instruction applies."
        changed["metadata"]["requirement_refs"] = [{"sheet": "Current settings", "cell": "D4"}]
        values[1] = normalize_scope(values[1], evidence)
        original = copy.deepcopy(values)
        merged, issues = merge_scopes(values)
        self.assertEqual([], issues)
        self.assertEqual(2, len(merged["companies"]))
        self.assertEqual(values, original)
        first = merged["companies"][0]
        self.assertEqual(first["company"], "Copper Supply")
        self.assertEqual(first["branches"], ["Harbor", "Upland", "Lowland"])
        self.assertEqual(first["aliases"], ["copper   supply", "Copper Trading"])
        self.assertEqual(first["metadata"]["review_context"], "Current instruction applies.")
        self.assertEqual({"C4", "D4"}, {ref["cell"] for ref in first["metadata"]["requirement_refs"]})

    def test_distinct_companies_and_alias_overlap_are_never_silently_unified(self):
        values, _ = self.declarations()
        values[1]["companies"][0]["company"] = "Different Legal Entity"
        values[1]["companies"][0]["aliases"] = ["Copper Supply"]
        merged, _ = merge_scopes(values)
        self.assertEqual(3, len(merged["companies"]))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            discover_scopes({"version": 1, "template_sha256": "0" * 64, "scope": merged,
                             "cells": [], "tasks": [], "issues": []}, {"tables": []})

    def test_coalesced_original_spellings_keep_both_actual_source_populations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = root / "sources"
            sources.mkdir()
            (sources / "current.csv").write_text(
                "Company,Amount\nCopper Supply,10.00\ncopper   supply,20.00\nOther Company,90.00\n",
                encoding="utf-8")
            inventory = index_sources(str(sources), str(root / "index"))
            book = Workbook()
            book.active.title = "Summary"
            instruction = "Sum Amount for the requested company."
            book.active["A1"] = instruction
            names = ("Copper Supply", "copper   supply")
            for row, name in enumerate(names, 2):
                book.active[f"A{row}"] = "Company " + name
            path = root / "current.xlsx"
            book.save(path)
            template = inspect_template(str(path))
            evidence = evidence_index(template)
            declarations = [normalize_scope({"companies": [{"company": name, "metadata": {
                "requirement_refs": [{"sheet": "Summary", "cell": f"A{row}"}]}}]}, evidence)
                for row, name in enumerate(names, 2)]
            for ordered in (declarations, list(reversed(declarations))):
                with self.subTest(first=ordered[0]["companies"][0]["company"]):
                    merged, issues = merge_scopes(ordered)
                    self.assertEqual([], issues)
                    # The additional alias must still be justified by the
                    # retained current template citations after reconciliation.
                    normalize_scope(merged, evidence)
                    task = {"id": "Summary!B1", "sheet": "Summary", "target": "B1",
                            "kind": "aggregate", "depends_on": [], "operation": {
                                "type": "aggregate", "aggregate": "sum", "field": "Amount",
                                "table_id": inventory["tables"][0]["id"],
                                "scope_fields": {"company": "Company"}},
                            "requirement_refs": [{"sheet": "Summary", "cell": "A1", "text": instruction}]}
                    plan = {"version": 1, "template_sha256": template["sha256"], "scope": merged,
                            "cells": [], "tasks": [task], "issues": []}
                    scopes = discover_scopes(plan, inventory)
                    self.assertEqual(len(scopes), 1)
                    context = {"scope": scopes[0], "inventory": inventory, "template_path": str(path),
                               "run_dir": str(root), "settings": {}, "upstream": {}}
                    result = execute_task(task, context)
                    self.assertEqual(result["status"], "computed", result)
                    self.assertEqual(result["value"], "30")
                    self.assertTrue(verify_task(task, result, context)["passed"])


if __name__ == "__main__":
    unittest.main()
