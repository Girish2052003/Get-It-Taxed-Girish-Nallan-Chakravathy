"""Section labels remain source evidence, with no company/report-specific mapping."""

import copy
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from getittaxed import execution, sources
from engine.tests.source_layout_fixture import source_header


class SectionContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "incoming"
        self.source.mkdir()
        book = Workbook()
        page = book.active
        page.title = "Arbitrary export"
        page.append(["Current transaction report"])
        page.append(["Reference", "Units", "Net"])
        page.append(["ACCOUNT = Cove Outlet | AREA = East"])
        page.merge_cells("A3:C3")
        page.append(["first", 2, "10.25"])
        page.append(["second", 3, "20.50"])
        page.append(["ACCOUNT = Orchard Office | AREA = West"])
        page.merge_cells("A6:C6")
        page.append(["third", 4, "40.75"])
        book.save(self.source / "unfixed-name.xlsx")
        template = Workbook()
        template.active.title = "Current report"
        instruction = ("List each transaction with its required net amount, reference, account name and area "
                       "from its source section. A section has no net identifier.")
        template.active["A1"] = instruction
        layout = "The source title and column headings before its account sections are structural rows; exclude only their exactly bound cells."
        template.active["A2"] = layout
        header_ref = {"sheet": "Current report", "cell": "A2", "text": layout}
        self.template = self.root / "master.xlsx"
        template.save(self.template)
        self.inventory = sources.index_sources(self.source, self.root / "cache")
        self.table = self.inventory["tables"][0]
        self.context = {"inventory": self.inventory, "scope": {}, "template_path": str(self.template)}
        self.task = {
            "id": "Current report!A3", "sheet": "Current report", "target": "A3", "kind": "table",
            "depends_on": [], "requirement_refs": [{"sheet": "Current report", "cell": "A1", "text": instruction}, header_ref],
            "operation": {
                "type": "table", "include_headers": False,
                "relation": {
                    "type": "source", "table_id": self.table["id"],
                    "header": source_header(["Reference", "Units", "Net"], header_ref, row=2,
                        preamble=[{"row": 1, "mode": "header", "cells": [{"column": 1, "value": "Current transaction report"}]}]),
                    "fields": {"reference": "Reference", "net": "Net"},
                    "detail_key": {"fields": ["net"], "exclude_roles": ["ambiguous_section"],
                                   "requirement": {"sheet": "Current report", "cell": "A1", "text": instruction}},
                    "context_fields": {
                        "account": {"kind": "section", "column": 1, "prefix": "ACCOUNT = ", "before": " | AREA = "},
                        "area": {"kind": "section", "column": 1, "after": " | AREA = "},
                    },
                },
                "columns": [
                    {"heading": "Reference", "field": "reference", "value_type": "text"},
                    {"heading": "Account", "field": "account", "value_type": "text"},
                    {"heading": "Area", "field": "area", "value_type": "text"},
                    {"heading": "Net", "field": "net", "value_type": "decimal"},
                ],
            },
        }

    def query(self, task=None, context=None):
        task, context = task or self.task, context or self.context
        result = execution.execute_task(task, context)
        self.assertEqual("computed", result["status"], result)
        self.assertTrue(execution.verify_task(task, result, context)["passed"])
        return result

    def test_exact_section_values_follow_each_record_and_keep_physical_provenance(self):
        result = self.query()
        self.assertEqual([
            ["first", "Cove Outlet", "East", "10.25"],
            ["second", "Cove Outlet", "East", "20.50"],
            ["third", "Orchard Office", "West", "40.75"],
        ], result["value"])
        evidence = result["evidence"]["inputs"][0]["context_evidence"]
        self.assertEqual([{"row": 4, "section_row": 3}, {"row": 5, "section_row": 3},
                          {"row": 7, "section_row": 6}], evidence["records"])
        self.assertEqual({"A3", "A6"}, {item["cell"] for item in evidence["sections"]})
        self.assertEqual({"Cove Outlet", "Orchard Office", "East", "West"},
                         {item["value"] for item in evidence["sections"]})
        self.assertEqual([3, 6], result["evidence"]["inputs"][0]["excluded_rows"]["detail_key"])
        self.assertEqual({3, 6}, {item["row"] for item in evidence["section_sources"]})
        self.assertTrue(all(item["basis"] == "detail_key_exclusion" for item in evidence["section_sources"]))
        for field in ("sections", "records", "bindings", "section_sources"):
            forged = copy.deepcopy(result)
            forged["evidence"]["inputs"][0]["context_evidence"][field] = []
            self.assertFalse(execution.verify_task(self.task, forged, self.context)["passed"])

    def test_context_can_supply_scope_without_counting_a_section_as_a_transaction(self):
        task = copy.deepcopy(self.task)
        task["operation"]["relation"]["scope_fields"] = {"branch": "area"}
        result = self.query(task, {**self.context, "scope": {"branch": "East"}})
        self.assertEqual(["first", "second"], [row[0] for row in result["value"]])
        self.assertEqual([4, 5], result["evidence"]["inputs"][0]["selected_rows"])
        self.assertEqual({"branch": [7], "detail_key": [3, 6], "source_header": [1, 2]},
                         result["evidence"]["inputs"][0]["excluded_rows"])

    def test_application_discovers_branches_from_the_same_declared_context(self):
        from getittaxed.service import discover_scopes
        from getittaxed.workbooks import inspect_template

        task = copy.deepcopy(self.task)
        task["operation"]["relation"]["scope_fields"] = {"branch": "area"}
        plan = {"version": 1, "template_sha256": inspect_template(self.template)["sha256"], "scope": {},
                "cells": [{"sheet": "Current report", "cell": "A3", "kind": "output",
                           "task_id": task["id"], "reason": "Current requested table"}],
                "tasks": [task], "issues": []}
        issues = []
        scopes = discover_scopes(plan, self.inventory, issues, context=self.context)
        self.assertEqual(["East", "West"], [scope["branch"] for scope in scopes])
        self.assertEqual([], issues)

    def test_missing_or_changed_delimiters_are_not_empty_verified_names(self):
        for update in ({"column": 2}, {"prefix": "CUSTOMER = "}, {"before": "not present"}):
            with self.subTest(update=update):
                task = copy.deepcopy(self.task)
                task["operation"]["relation"]["context_fields"]["account"].update(update)
                result = execution.execute_task(task, self.context)
                self.assertEqual("unresolved", result["status"], result)

    def test_context_cannot_overwrite_a_physical_field_or_use_untrusted_code(self):
        for fields in (
            {"net": {"kind": "section", "column": 1}},
            {"account": {"kind": "section", "column": True}},
            {"account": {"kind": "section", "column": 1, "expression": "read_file()"}},
        ):
            task = copy.deepcopy(self.task)
            task["operation"]["relation"]["context_fields"] = fields
            result = execution.execute_task(task, self.context)
            self.assertEqual("unresolved", result["status"], result)

    def test_unresolved_new_heading_does_not_inherit_the_previous_account(self):
        from getittaxed.source_context import SectionContext

        book = load_workbook(self.source / "unfixed-name.xlsx")
        book.active.unmerge_cells("A6:C6")
        book.save(self.source / "unfixed-name.xlsx")
        inventory = sources.index_sources(self.source, self.root / "changed-cache")
        table = inventory["tables"][0]
        relation = self.task["operation"]["relation"]
        context = SectionContext(table, relation["context_fields"], mapping=relation["fields"],
                                 detail_key=relation["detail_key"], header=relation["header"])
        records = {record["row"]: record for record in sources.iter_records(inventory, table["id"])}
        self.assertEqual("ambiguous_section", records[6]["evidence"]["row_role"])
        self.assertEqual("Cove Outlet", context.resolve(records[4])[0]["account"])
        values, unavailable = context.resolve(records[7])
        self.assertIsNone(values["account"])
        self.assertEqual("ambiguous", unavailable["account"]["category"])
        self.assertEqual([{"row": 6, "role": "ambiguous_section"}], context.receipt()["unresolved_boundaries"])
        account_proofs = [proof for proof in context.receipt()["sections"] if proof["field"] == "account"]
        self.assertEqual(2, len(account_proofs))
        valid = next(proof for proof in account_proofs if "value" in proof)
        blocked = next(proof for proof in account_proofs if "unavailable" in proof)
        self.assertEqual("Cove Outlet", valid["value"])
        self.assertEqual([4], valid["detail_rows"])
        self.assertEqual([7], blocked["detail_rows"])
        self.assertEqual(6, blocked["unresolved_boundary_row"])

    def test_scope_discovery_reports_unknown_context_instead_of_silently_omitting_it(self):
        from getittaxed.service import discover_scopes
        from getittaxed.workbooks import inspect_template

        task = copy.deepcopy(self.task)
        task["operation"]["relation"]["scope_fields"] = {"branch": "area"}
        task["operation"]["relation"]["context_fields"]["area"]["after"] = " REGION = "
        plan = {"version": 1, "template_sha256": inspect_template(self.template)["sha256"], "scope": {},
                "cells": [{"sheet": "Current report", "cell": "A3", "kind": "output",
                           "task_id": task["id"], "reason": "Current requested table"}],
                "tasks": [task], "issues": []}
        issues = []
        discover_scopes(plan, self.inventory, issues, context=self.context)
        self.assertEqual({4, 5, 7}, {issue["row"] for issue in issues})
        self.assertTrue(all(issue["category"] == "scope_ambiguous" and issue["dimension"] == "branch"
                            for issue in issues))

    def test_repeated_delimiters_and_missing_initial_section_remain_unavailable(self):
        from getittaxed.source_context import SectionContext

        book = load_workbook(self.source / "unfixed-name.xlsx")
        book.active["A3"] = "ACCOUNT = First | AREA = East | AREA = West"
        book.active.insert_rows(3)
        book.active["A3"], book.active["B3"], book.active["C3"] = "unassigned", 1, "1.25"
        # Recreate the actual merged headings after inserting the leading detail.
        for area in list(book.active.merged_cells.ranges):
            book.active.unmerge_cells(str(area))
        book.active.merge_cells("A4:C4")
        book.active.merge_cells("A7:C7")
        book.save(self.source / "unfixed-name.xlsx")
        inventory = sources.index_sources(self.source, self.root / "ambiguous-cache")
        table = inventory["tables"][0]
        relation = self.task["operation"]["relation"]
        context = SectionContext(table, relation["context_fields"], mapping=relation["fields"],
                                 detail_key=relation["detail_key"], header=relation["header"])
        records = {record["row"]: record for record in sources.iter_records(inventory, table["id"])}
        values, unavailable = context.resolve(records[3])
        self.assertIsNone(values["account"])
        self.assertEqual("missing", unavailable["account"]["category"])
        values, unavailable = context.resolve(records[5])
        self.assertIsNone(values["area"])
        self.assertEqual("ambiguous", unavailable["area"]["category"])

    def test_merged_layout_alone_cannot_promote_or_remove_source_records(self):
        rows = list(sources.iter_records(self.inventory, self.table["id"]))
        self.assertEqual([1, 2, 3, 4, 5, 6, 7], [row["row"] for row in rows])
        self.assertTrue(rows[2]["evidence"]["section_candidate"])
        task = copy.deepcopy(self.task)
        del task["operation"]["relation"]["detail_key"]
        result = execution.execute_task(task, self.context)
        self.assertEqual("unresolved", result["status"], result)
        self.assertEqual("ambiguous", result["category"])

    def test_section_context_cannot_classify_its_own_detail_identifier(self):
        task = copy.deepcopy(self.task)
        task["operation"]["relation"]["detail_key"]["fields"] = ["account"]
        result = execution.execute_task(task, self.context)
        self.assertEqual("unresolved", result["status"], result)
        self.assertIn("physical", result["reason"].lower())

    def test_positive_detail_inclusion_does_not_create_a_section(self):
        task = copy.deepcopy(self.task)
        rule = task["operation"]["relation"]["detail_key"]
        rule.update(fields=["reference"], exclude_roles=[], include_roles=["ambiguous_section"])
        task["operation"]["columns"] = [{"heading": "Reference", "field": "reference", "value_type": "text"}]
        result = self.query(task)
        self.assertEqual(5, len(result["value"]))
        context_evidence = result["evidence"]["inputs"][0]["context_evidence"]
        self.assertEqual([], context_evidence["section_sources"])
        self.assertEqual([], context_evidence["unresolved_boundaries"])

    def test_excluded_single_text_summary_candidate_cannot_carry_stale_context(self):
        book = load_workbook(self.source / "unfixed-name.xlsx")
        book.active.unmerge_cells("A6:C6")
        book.active["A6"] = "Total"
        book.save(self.source / "unfixed-name.xlsx")
        inventory = sources.index_sources(self.source, self.root / "single-text-boundary-cache")
        task = copy.deepcopy(self.task)
        relation = task["operation"]["relation"]
        relation["table_id"] = inventory["tables"][0]["id"]
        relation["detail_key"]["exclude_roles"].append("ambiguous_summary")
        result = execution.execute_task(task, {**self.context, "inventory": inventory})
        self.assertEqual("unresolved", result["status"], result)
        self.assertEqual("ambiguous", result["category"])
        context_evidence = result["evidence"]["inputs"][0]["context_evidence"]
        self.assertEqual([{"row": 6, "role": "ambiguous_summary"}], context_evidence["unresolved_boundaries"])


if __name__ == "__main__":
    unittest.main()
