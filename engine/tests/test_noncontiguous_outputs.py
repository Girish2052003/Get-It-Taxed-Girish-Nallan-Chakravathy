"""Physical output columns come from current template coordinates, including gaps."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed import contracts, execution, publication, requirements, sources, workbooks
from getittaxed.workers import _check_effective
from getittaxed.service import final_accountability


class NoncontiguousOutputs(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        source = self.root / "source"
        source.mkdir()
        (source / "rows.json").write_text(json.dumps([
            {"Code": "001", "Units": "2", "Rate": "0.30"},
            {"Code": "002", "Units": "5", "Rate": "0.20"}]))
        self.inventory = sources.index_sources(source, self.root / "cache")
        book = Workbook()
        sheet = book.active
        sheet.title = "Changed layout"
        sheet["B1"] = "List each Code, Units and Rate percentage from the current records."
        for cell, text in (("B3", "Code"), ("C3", "Units"), ("E3", "Rate")):
            sheet[cell] = text
        sheet["D4"] = "Preserve the spacer"
        sheet["D5"] = "Preserve this too"
        sheet["E4"].number_format = "0.00%"
        sheet["E5"].number_format = "0.00%"
        self.path = self.root / "template.xlsx"
        book.save(self.path)
        book.close()
        self.template = workbooks.inspect_template(self.path)
        self.raw_requirement = {
            "sheet": sheet.title, "target": "B4", "metric": "table",
            "description": "Populate the current identified columns.",
            "refs": [{"sheet": sheet.title, "cell": "B1"}],
            "output_columns": [{"heading": heading, "role": "value", "refs": [
                {"sheet": sheet.title, "cell": cell}]} for cell, heading in (
                    ("B3", "Code"), ("C3", "Units"), ("E3", "Rate"))],
        }
        self.manifest = requirements.make_manifest(self.template, [self.raw_requirement])
        self.task = {
            "id": "current-table", "sheet": sheet.title, "target": "B4", "kind": "table",
            "depends_on": [], "requirement_refs": self.manifest["requirements"][0]["refs"],
            "operation": {"type": "table", "table_id": self.inventory["tables"][0]["id"],
                          "include_headers": False, "column_offsets": [0, 1, 3], "columns": [
                              {"heading": "Code", "field": "Code"},
                              {"heading": "Units", "field": "Units", "value_type": "decimal"},
                              {"heading": "Rate", "field": "Rate", "unit": "fraction"}]},
        }
        self.context = {"template_path": str(self.path), "scope": {}, "inventory": self.inventory}

    def test_exact_header_coordinates_publish_into_separated_columns(self):
        result = execution.execute_task(self.task, self.context)
        self.assertEqual("computed", result["status"], result)
        self.assertEqual(["B4", "C4", "E4", "B5", "C5", "E5"],
                         [write["cell"] for write in result["writes"]])
        self.assertTrue(execution.verify_task(self.task, result, self.context)["passed"])
        self.assertEqual([0, 1, 3], [column.get("column_offset", i) for i, column in enumerate(
            self.manifest["requirements"][0]["output_columns"])])
        self.assertTrue(requirements.task_satisfies_requirement(self.task, self.manifest["requirements"][0]))
        output = self.root / "report.xlsx"
        workbooks.write_report(self.path, output, result["writes"])
        publication.verify_saved_report(self.path, output, result["writes"], [])
        saved = load_workbook(output, data_only=True)
        self.addCleanup(saved.close)
        self.assertEqual("Preserve the spacer", saved.active["D4"].value)
        self.assertEqual("Preserve this too", saved.active["D5"].value)
        self.assertEqual("001", saved.active["B4"].value)
        self.assertEqual(0.3, saved.active["E4"].value)
        self.assertEqual("0.00%", saved.active["E4"].number_format)

    def test_independent_rebuild_does_not_call_grid_and_rejects_moved_value(self):
        result = execution.execute_task(self.task, self.context)
        with patch.object(execution, "grid", side_effect=AssertionError("production grid called")), \
             patch.object(execution, "table_output", side_effect=AssertionError("production projection called")):
            self.assertTrue(execution.verify_task(self.task, result, self.context)["passed"])
        changed = copy.deepcopy(result)
        changed["writes"][2]["cell"] = "D4"
        self.assertFalse(execution.verify_task(self.task, changed, self.context)["passed"])

    def test_projection_uses_the_passed_operation_even_if_task_has_an_older_mapping(self):
        from getittaxed.expressions import evaluate

        task = copy.deepcopy(self.task)
        task["operation"].pop("column_offsets")
        row = {"row": 2, "values": {"Code": "001", "Units": "2", "Rate": "0.30"}}
        actual = execution.table_output(task, self.task["operation"], [row], evaluate)
        independent = execution.rebuild_query_writes(task, self.task["operation"], [row])
        self.assertEqual(actual, independent)
        self.assertEqual(["B4", "C4", "E4"], [write["cell"] for write in actual[1]])
        del task["operation"]
        self.assertEqual(actual, execution.table_output(task, self.task["operation"], [row], evaluate))

    def test_independent_inventory_and_repair_reject_compacting_the_layout(self):
        compacted = copy.deepcopy(self.task)
        compacted["operation"].pop("column_offsets")
        self.assertFalse(requirements.task_satisfies_requirement(compacted, self.manifest["requirements"][0]))
        with self.assertRaisesRegex(contracts.PlanError, "output columns|column positions"):
            _check_effective(self.task, compacted["operation"], self.context, self.template)

    def test_numeric_repair_can_declare_a_percentage_unit_without_changing_placement(self):
        original = {**self.task, "target": "E4", "kind": "lookup", "operation": {
            "type": "lookup", "table_id": self.inventory["tables"][0]["id"], "field": "Rate",
            "filters": [{"field": "Code", "op": "eq", "value": "001"}]}}
        repaired = _check_effective(original, {**original["operation"], "unit": "fraction"},
                                    self.context, self.template)
        result = execution.execute_task(repaired, self.context)
        self.assertEqual("computed", result["status"], result)
        self.assertEqual([{"sheet": "Changed layout", "cell": "E4", "kind": "value", "value": "0.30",
                           "value_type": "decimal", "unit": "fraction"}], result["writes"])
        self.assertTrue(execution.verify_task(repaired, result, self.context)["passed"])

    def test_grouped_table_and_header_rows_use_the_same_physical_mapping(self):
        grouped = copy.deepcopy(self.task)
        grouped["kind"] = "aggregate"
        grouped["target"] = "B3"
        grouped["operation"] = {
            "type": "aggregate", "include_headers": True, "column_offsets": [0, 1, 3],
            "group_by": ["Code"], "measures": [
                {"heading": "Units", "aggregate": "count"},
                {"heading": "Rate", "aggregate": "sum", "field": "Rate"}],
            "relation": {"type": "project", "input": {
                "type": "source", "table_id": self.inventory["tables"][0]["id"]}, "columns": [
                    {"heading": "Code", "field": "Code"},
                    {"heading": "Rate", "field": "Rate", "unit": "fraction"}]},
        }
        result = execution.execute_task(grouped, self.context)
        self.assertEqual("computed", result["status"], result)
        self.assertEqual(["B3", "C3", "E3", "B4", "C4", "E4", "B5", "C5", "E5"],
                         [write["cell"] for write in result["writes"]])
        self.assertEqual(["Code", "Units", "Rate"], result["value"][0])
        self.assertEqual("fraction", result["writes"][5]["unit"])
        self.assertTrue(execution.verify_task(grouped, result, self.context)["passed"])

    def test_offsets_need_unique_ordered_bounded_columns_and_actual_header_grounding(self):
        for offsets in ([0, 1], [0, 1, 1], [0, 3, 1], [1, 2, 4], [0, True, 3],
                        [-1, 0, 1], [0, 1.0, 3], [0, 1, 16384], []):
            with self.subTest(offsets=offsets):
                with self.assertRaises(contracts.PlanError):
                    contracts.query_output_offsets({**self.task["operation"], "column_offsets": offsets})
        for offsets in ([0, 1, 2], [0, 2, 3]):
            wrong = copy.deepcopy(self.raw_requirement)
            for column, offset in zip(wrong["output_columns"], offsets):
                column["column_offset"] = offset
            with self.subTest(wrong=offsets):
                with self.assertRaisesRegex(contracts.PlanError, "exact heading citation"):
                    requirements.make_manifest(self.template, [wrong])
        correct = copy.deepcopy(self.raw_requirement)
        for column, offset in zip(correct["output_columns"], (0, 1, 3)):
            column["column_offset"] = offset
        self.assertEqual(self.manifest, requirements.make_manifest(self.template, [correct]))
        contracts.validate_plan({"version": 1, "template_sha256": self.template["sha256"],
                                 "scope": {}, "cells": [], "issues": [], "tasks": [self.task]})
        outside = {**self.task, "target": "XFC4"}
        with self.assertRaisesRegex(contracts.PlanError, "Excel bounds"):
            contracts.validate_plan({"version": 1, "template_sha256": self.template["sha256"],
                                     "scope": {}, "cells": [], "issues": [], "tasks": [outside]})

    def test_explicit_offset_feedback_identifies_target_above_its_own_cited_heading(self):
        proposed = copy.deepcopy(self.raw_requirement)
        for column, offset in zip(proposed["output_columns"], (0, 1, 3)):
            column["column_offset"] = offset
        for target in ("B1", "B2"):
            with self.subTest(target=target):
                proposed["target"] = target
                with self.assertRaisesRegex(contracts.PlanError,
                        rf"target Changed layout!{target} precedes.*Code.*Changed layout!B3"):
                    requirements.make_manifest(self.template, [proposed])
        # A header-inclusive origin on the header itself and a data origin
        # below it remain admissible. No inferred replacement target is chosen.
        for target in ("B3", "B4"):
            with self.subTest(target=target):
                proposed["target"] = target
                manifest = requirements.make_manifest(self.template, [proposed])
                self.assertEqual(target, manifest["requirements"][0]["target"])

    def test_omitting_offsets_cannot_hide_a_target_above_its_complete_header(self):
        proposed = copy.deepcopy(self.raw_requirement)
        proposed["target"] = "B1"
        with self.assertRaisesRegex(contracts.PlanError,
                "target Changed layout!B1 precedes.*Changed layout!B3"):
            requirements.make_manifest(self.template, [proposed])

    def test_partial_exact_heading_citations_cannot_hide_an_output_above_that_heading(self):
        # A narrative-only peer must not erase the first column's explicit
        # physical heading, even when no complete header row can be inferred.
        for anchored_column, location in ((0, "B3"), (2, "E3")):
            proposed = copy.deepcopy(self.raw_requirement)
            proposed["target"] = "B1"
            for index, column in enumerate(proposed["output_columns"]):
                if index != anchored_column:
                    column["refs"] = [{"sheet": "Changed layout", "cell": "B1"}]
            with self.subTest(anchor=location), self.assertRaisesRegex(contracts.PlanError,
                    rf"target Changed layout!B1 precedes.*Changed layout!{location}"):
                requirements.make_manifest(self.template, [proposed])

    def test_narrative_only_headerless_projection_keeps_contiguous_positions(self):
        template = copy.deepcopy(self.template)
        template["sheets"][0]["cells"] = [cell for cell in template["sheets"][0]["cells"]
                                          if cell["address"] not in {"B3", "C3", "E3"}]
        template["sha256"] = contracts.fingerprint(template["sheets"])
        proposed = copy.deepcopy(self.raw_requirement)
        proposed["target"] = "G9"
        for column in proposed["output_columns"]:
            column["refs"] = [{"sheet": "Changed layout", "cell": "B1"}]
        result = requirements.make_manifest(template, [proposed])["requirements"][0]
        self.assertEqual("G9", result["target"])
        self.assertEqual([0, 1, 2], [column.get("column_offset", index)
                                    for index, column in enumerate(result["output_columns"])])
        self.assertTrue(all("column_offset" not in column for column in result["output_columns"]))

    def test_partial_physical_evidence_cannot_be_ignored_by_contiguous_fallback(self):
        proposed = copy.deepcopy(self.raw_requirement)
        for column in proposed["output_columns"][:2]:
            column["refs"] = [{"sheet": "Changed layout", "cell": "B1"}]
        # Rate is physically cited at E3. A contiguous fallback would write it
        # into the preserved spacer at D4, despite the accepted evidence.
        with self.assertRaisesRegex(contracts.PlanError, "physical heading.*contiguous"):
            requirements.make_manifest(self.template, [proposed])

    def test_partial_physical_evidence_consistent_with_default_layout_remains_valid(self):
        proposed = copy.deepcopy(self.raw_requirement)
        for column in proposed["output_columns"][1:]:
            column["refs"] = [{"sheet": "Changed layout", "cell": "B1"}]
        result = requirements.make_manifest(self.template, [proposed])["requirements"][0]
        self.assertEqual("B4", result["target"])
        self.assertEqual([0, 1, 2], [column.get("column_offset", index)
                                    for index, column in enumerate(result["output_columns"])])

    def test_multiple_cited_headings_below_target_cannot_hide_invalid_output_row(self):
        template = copy.deepcopy(self.template)
        template["sheets"][0]["cells"].append({"address": "B8", "value": "Code"})
        template["sha256"] = contracts.fingerprint(template["sheets"])
        proposed = copy.deepcopy(self.raw_requirement)
        proposed["target"] = "B1"
        proposed["output_columns"][0]["refs"].append({"sheet": "Changed layout", "cell": "B8"})
        for column in proposed["output_columns"][1:]:
            column["refs"] = [{"sheet": "Changed layout", "cell": "B1"}]
        with self.assertRaisesRegex(contracts.PlanError, "precedes.*cited heading"):
            requirements.make_manifest(template, [proposed])

    def test_sparse_table_policy_preserves_a_static_spacer_input(self):
        plan = {"tasks": [self.task], "cells": [
            {"sheet": "Changed layout", "cell": "D4", "kind": "static", "reason": "Existing spacer text"},
            {"sheet": "Changed layout", "cell": "B4", "kind": "output", "reason": "Current table"}]}
        policy = execution.build_cell_input_policy(plan, self.template)
        self.assertTrue(execution.static_input_allowed("Changed layout", "D4", policy))
        self.assertFalse(execution.static_input_allowed("Changed layout", "B4", policy))
        self.assertEqual(4, contracts.query_output_width(self.task["operation"]))
        self.assertEqual([0, 1, 3], contracts.query_output_offsets(self.task["operation"]))

    def accountability_plan(self, extra_cells=()):
        cells = []
        for cell in self.template["sheets"][0]["cells"]:
            address = cell["address"]
            output = address in {"B4", "C4", "E4", "B5", "C5", "E5", "B6", "C6", "E6"}
            cells.append({"sheet": "Changed layout", "cell": address,
                          "kind": "output" if output else "static", "reason": "Current template",
                          **({"task_id": self.task["id"]} if output else {})})
        by_address = {cell["cell"]: cell for cell in cells}
        for address in ("B4", "C4", "E4", "B5", "C5", "E5", "B6", "C6", "E6", *extra_cells):
            by_address[address] = {"sheet": "Changed layout", "cell": address, "kind": "output",
                                   "reason": "Current table", "task_id": self.task["id"]}
        return {"version": 1, "template_sha256": self.template["sha256"], "scope": {}, "issues": [],
                "tasks": [self.task], "cells": list(by_address.values()), "requirement_manifest": self.manifest}

    def test_final_accountability_clears_only_declared_output_columns(self):
        result = execution.execute_task(self.task, self.context)
        _, writes, issues, _ = final_accountability(
            self.accountability_plan(), self.template, {"results": {self.task["id"]: result}, "issues": []})
        self.assertEqual([], issues)
        self.assertEqual({"B6", "C6", "E6"}, {w["cell"] for w in writes if w["value"] is None})
        self.assertNotIn("D4", {w["cell"] for w in writes})
        self.assertNotIn("D5", {w["cell"] for w in writes})

    def test_incorrect_stale_spacer_claim_preserves_contents_and_stays_unresolved(self):
        result = execution.execute_task(self.task, self.context)
        entries, writes, issues, _ = final_accountability(
            self.accountability_plan(extra_cells=("D4",)), self.template,
            {"results": {self.task["id"]: result}, "issues": []})
        self.assertTrue(any(i["category"] == "output_ownership" for i in issues), issues)
        self.assertNotIn("D4", {w["cell"] for w in writes})
        spacer = next(e for e in entries if e["cell"] == "D4")
        self.assertEqual("unresolved", spacer["status"])
        self.assertIn("preserved", spacer["reason"])

    def test_final_gate_rejects_a_write_in_a_static_spacer(self):
        result = execution.execute_task(self.task, self.context)
        result["writes"][2]["cell"] = "D4"
        _, writes, issues, _ = final_accountability(
            self.accountability_plan(), self.template, {"results": {self.task["id"]: result}, "issues": []})
        self.assertTrue(any(i["category"] == "output_ownership" for i in issues), issues)
        self.assertNotIn("D4", {w["cell"] for w in writes})

    def test_unknown_or_ambiguous_header_locations_cannot_justify_an_offset(self):
        ambiguous = copy.deepcopy(self.template)
        ambiguous["sheets"][0]["cells"].append({"address": "F3", "value": "Rate"})
        raw = copy.deepcopy(self.raw_requirement)
        raw["output_columns"][2]["refs"].append({"sheet": "Changed layout", "cell": "F3"})
        raw["output_columns"][2]["column_offset"] = 3
        with self.assertRaisesRegex(contracts.PlanError, "unambiguous exact heading"):
            requirements.make_manifest(ambiguous, [raw])
        narrative = copy.deepcopy(self.raw_requirement)
        for column in narrative["output_columns"]:
            column["refs"] = [{"sheet": "Changed layout", "cell": "B1"}]
        manifest = requirements.make_manifest(self.template, [narrative])
        self.assertTrue(all("column_offset" not in column for column in manifest["requirements"][0]["output_columns"]))
        narrative["output_columns"][2]["column_offset"] = 3
        with self.assertRaisesRegex(contracts.PlanError, "exact heading citation"):
            requirements.make_manifest(self.template, [narrative])


if __name__ == "__main__":
    unittest.main()
