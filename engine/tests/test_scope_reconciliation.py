"""Independent citations to the same company must not duplicate audit branches."""

import copy
import tempfile
import unittest
from pathlib import Path

from getittaxed.execution import execute_task, verify_task
from getittaxed.planning import merge_scopes, normalize_scope
from getittaxed.service import discover_scopes
from getittaxed.sources import index_sources


class ScopeReconciliation(unittest.TestCase):
    def inherited_scope(self):
        evidence = {
            ("Current settings", "A1"): ["Expected branch HQ, also named Head office."],
            ("Current settings", "A2"): ["2027-01-01 to 2027-03-31"],
            ("Current settings", "A3"): ["Copper Supply"],
            ("Current settings", "A4"): ["Willow Works"],
            ("Current settings", "A5"): ["2027-04-01 to 2027-06-30"],
            ("Current settings", "A6"): ["Copper Supply branch Laboratory, also named Lab."],
            ("Current settings", "A7"): ["Copper Supply branch Laboratory, also named Head office."],
        }
        ref = lambda cell: [{"sheet": "Current settings", "cell": cell}]
        scope = {"branches": ["HQ"], "metadata": {"requirement_refs": ref("A1"),
                 "period_refs": ref("A2"), "branch_aliases": {"HQ": ["Head office"]}},
                 "companies": [{"company": name, "metadata": {"requirement_refs": ref(cell)}}
                               for name, cell in (("Copper Supply", "A3"), ("Willow Works", "A4"))]}
        return scope, evidence

    def compute_inherited(self, scope, rows):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "current-source"
            source.mkdir()
            (source / "records.csv").write_text("Company,Office,Day\n" + "\n".join(rows) + "\n")
            inventory = index_sources(source, root / "cache")
            task = {"id": "count", "kind": "aggregate", "sheet": "Current output", "target": "D9",
                    "depends_on": [], "requirement_refs": [], "operation": {"type": "aggregate", "aggregate": "count",
                    "table_id": inventory["tables"][0]["id"],
                    "scope_fields": {"company": "Company", "branch": "Office", "date": "Day"}}}
            plan = {"version": 1, "template_sha256": "0" * 64, "scope": scope,
                    "tasks": [task], "cells": [], "issues": []}
            outputs = []
            for expanded in discover_scopes(plan, inventory):
                context = {"scope": expanded, "inventory": inventory}
                result = execute_task(task, context)
                outputs.append((expanded, result, verify_task(task, result, context)))
            return outputs

    def test_company_scopes_inherit_global_branch_aliases_periods_and_citations(self):
        scope, evidence = self.inherited_scope()
        scope = normalize_scope(scope, evidence)
        before = copy.deepcopy(scope)
        results = self.compute_inherited(scope, [
            "Copper Supply,Head office,2027-02-02", "Willow Works,Head office,2027-02-02",
            "Copper Supply,Head office,2027-05-02", "Foreign company,Head office,2027-02-02"])
        self.assertEqual(scope, before, "Discovery must not rewrite normalized inventory scope.")
        for expanded, result, verdict in results:
            self.assertEqual("HQ", expanded["branch"])
            self.assertEqual(["Head office"], expanded["branch_aliases"])
            self.assertEqual(["A2"], [ref["cell"] for ref in expanded["metadata"]["period_refs"]])
            self.assertIn("A1", [ref["cell"] for ref in expanded["metadata"]["requirement_refs"]])
            self.assertEqual("computed", result["status"], result)
            self.assertEqual("1", result["value"])
            self.assertTrue(verdict["passed"], verdict)

    def test_child_specific_period_branch_and_alias_overrides_preserve_other_company_defaults(self):
        scope, evidence = self.inherited_scope()
        child = scope["companies"][0]
        child["branches"] = ["Laboratory"]
        child["metadata"].update(period_refs=[{"sheet": "Current settings", "cell": "A5"}],
                                  branch_aliases={"Laboratory": ["Lab"]})
        child["metadata"]["requirement_refs"].append({"sheet": "Current settings", "cell": "A6"})
        results = self.compute_inherited(normalize_scope(scope, evidence), [
            "Copper Supply,Lab,2027-05-02", "Copper Supply,Lab,2027-02-02",
            "Copper Supply,Head office,2027-05-02", "Willow Works,Head office,2027-02-02"])
        for expanded, result, verdict in results:
            self.assertEqual("computed", result["status"], result)
            self.assertEqual("1", result["value"])
            self.assertTrue(verdict["passed"], verdict)
            expected = ("Laboratory", "A5") if expanded["company"] == "Copper Supply" else ("HQ", "A2")
            self.assertEqual(expected[0], expanded["branch"])
            self.assertEqual([expected[1]], [ref["cell"] for ref in expanded["metadata"]["period_refs"]])
            self.assertEqual({expected[0]}, set(expanded["metadata"]["branch_aliases"]))

    def test_child_cannot_silently_reassign_a_global_branch_alias(self):
        scope, evidence = self.inherited_scope()
        child = scope["companies"][0]
        child["branches"] = ["Laboratory"]
        child["metadata"]["branch_aliases"] = {"Laboratory": ["Head office"]}
        child["metadata"]["requirement_refs"].append({"sheet": "Current settings", "cell": "A7"})
        plan = {"version": 1, "template_sha256": "0" * 64, "scope": normalize_scope(scope, evidence),
                "tasks": [], "cells": [], "issues": []}
        with self.assertRaisesRegex(ValueError, "branch alias.*more than one branch"):
            discover_scopes(plan, {"tables": []})

    def test_empty_inventory_scopes_do_not_create_scope_facts(self):
        empty = normalize_scope({}, {})
        self.assertEqual(({}, []), merge_scopes([empty, empty]))
        # A real declaration and its original citations remain present even
        # when independently empty pages are interleaved.
        values, _ = self.declarations()
        self.assertEqual(merge_scopes(values), merge_scopes([empty, *values, empty]))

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

    def test_distinct_companies_and_alias_overlap_are_never_silently_unified(self):
        values, _ = self.declarations()
        values[1]["companies"][0]["company"] = "Different Legal Entity"
        values[1]["companies"][0]["aliases"] = ["Copper Supply"]
        merged, _ = merge_scopes(values)
        self.assertEqual(3, len(merged["companies"]))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            discover_scopes({"version": 1, "template_sha256": "0" * 64, "scope": merged,
                             "cells": [], "tasks": [], "issues": []}, {"tables": []})


if __name__ == "__main__":
    unittest.main()
