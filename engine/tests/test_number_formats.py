"""Generated workbook percentage representation and independent publication checks."""

import copy
import json
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
import zipfile

from lxml import etree as ET
from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import Rule
from openpyxl.styles.differential import DifferentialStyle
from openpyxl.styles.numbers import NumberFormat

from getittaxed import execution, expressions, workbooks
from getittaxed.number_formats import analyze_number_format, SnapshotNumberFormats
from getittaxed.publication import receipt_issues, verify_saved_report
from getittaxed.requirements import make_manifest
from getittaxed.service import final_accountability


def rewrite_part(path, part, change):
    with zipfile.ZipFile(path) as archive:
        parts = {item.filename: archive.read(item) for item in archive.infolist()}
    tree = ET.fromstring(parts[part])
    change(tree)
    parts[part] = ET.tostring(tree)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value)


class NumberFormatTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.template = self.root / "template.xlsx"
        self.report = self.root / "report.xlsx"

    def workbook(self, formats):
        book = Workbook()
        sheet = book.active
        sheet.title = "Current"
        for address, code in formats.items():
            sheet[address].number_format = code
        book.save(self.template)
        return book

    def write(self, cell="B2", value="0.30", unit="fraction"):
        return {"sheet": "Current", "cell": cell, "kind": "value", "value": value,
                "value_type": "decimal", **({"unit": unit} if unit is not None else {})}

    def test_numeric_sections_use_the_final_sign_zero_and_conditions(self):
        for code, value, section, scaled in (
            ('0.00%;0.00;"zero"', "0.3", 0, True),
            ('0.00%;0.00;"zero"', "-0.3", 1, False),
            ('0.00%;0.00;"zero"', "0", 2, False),
            ('[>=1]0.00%;[<0]0.00;0.000', "2", 0, True),
            ('[>=1]0.00%;[<0]0.00;0.000', "-2", 1, False),
            ('[>=1]0.00%;[<0]0.00;0.000', "0.3", 2, False),
            ('[<1]0.00%;0.00', "0.3", 0, True),
            ('[<1]0.00%;0.00', "2", 1, False),
            ('0.00%;0.00', "0", 0, True),
        ):
            with self.subTest(code=code, value=value):
                result = analyze_number_format(code, value)
                self.assertEqual("resolved", result["status"], result)
                self.assertEqual((section, scaled), (result["section"], result["percentage_scaling"]))

    def test_literal_percent_characters_never_become_scaling_instructions(self):
        for code in ('0.00"%"', r'0.00\%', '0.00_%', '0.00*%', '[$%-409]0.00',
                     '0.00"x;y;%";0.00%', '0.00"_x005F_x0025_"'):
            with self.subTest(code=code):
                result = analyze_number_format(code, "30")
                self.assertEqual("resolved", result["status"], result)
                self.assertFalse(result["percentage_scaling"], result)
        self.assertTrue(analyze_number_format('0.00_x0025_', "0.30")["percentage_scaling"])
        # A protected literal escape is not recursively decoded into a percent.
        # Unquoted, its trailing underscore is an incomplete spacing directive.
        self.assertEqual("unsupported", analyze_number_format('0.00_x005F_x0025_', "30")["status"])

    def test_unsupported_format_scaling_and_ambiguous_sections_are_explicit(self):
        for code in ('0.0%%', '0.0,%', '[>1]0.0%', '[>1]0.0%;0.0;0',
                     '0;0;0;@;0', '0"broken', '[>word]0', '0\\'):
            with self.subTest(code=code):
                self.assertEqual("unsupported", analyze_number_format(code, "0.30")["status"])

    def test_inventory_exposes_real_builtin_custom_and_effective_blank_formats(self):
        book = self.workbook({"B2": "0.00%", "C2": r'0.00\%'})
        sheet = book.active
        sheet.column_dimensions["D"].number_format = "0%"
        sheet.row_dimensions[4].number_format = "0.000%"
        sheet["D4"] = "explicit General"
        sheet["F1"] = "=D5"
        book.save(self.template)
        # An explicit General cell style overrides both row and column defaults.
        rewrite_part(self.template, "xl/worksheets/sheet1.xml",
                     lambda tree: tree.find('.//'+workbooks.tag('c')+'[@r="D4"]').set("s", "0"))
        snapshot = workbooks.inspect_template(self.template)
        sh = snapshot["sheets"][0]
        cells = {cell["address"]: cell for cell in sh["cells"]}
        self.assertEqual((10, "0.00%", "cell"),
                         tuple(cells["B2"][key] for key in ("number_format_id", "number_format", "number_format_source")))
        self.assertEqual(r'0.00\%', cells["C2"]["number_format"])
        self.assertEqual("0%", cells["D5"]["number_format"])
        formatter = SnapshotNumberFormats(sh, snapshot["metadata"]["number_formats"])
        self.assertEqual("General", formatter.fields("D4")["number_format"])
        self.assertEqual("0.000%", formatter.fields("F4")["number_format"])
        self.assertEqual("0%", formatter.fields("D6")["number_format"])
        self.assertEqual(64, len(snapshot["metadata"]["number_formats"]["styles_sha256"]))

    def test_cell_number_format_remains_when_named_style_update_flag_is_false(self):
        self.workbook({"B2": "0.00%"})
        def flag(tree):
            styles = tree.find(workbooks.tag("cellXfs"))
            for style in styles:
                style.set("applyNumberFormat", "0")
        rewrite_part(self.template, "xl/styles.xml", flag)
        snapshot = workbooks.inspect_template(self.template)
        self.assertEqual("0.00%", snapshot["sheets"][0]["cells"][0]["number_format"])

    def test_fraction_publication_reopens_exact_value_and_style_and_records_unit(self):
        self.workbook({"B2": "0.00%", "C2": "0.00%", "D2": "General", "E2": r'0.00\%'})
        writes = [self.write(), self.write("C2", "2", "fraction"),
                  self.write("D2", "30", "percent_points"), self.write("E2", "30", "percent_points")]
        self.assertEqual([], workbooks.number_format_issues(workbooks.inspect_template(self.template), writes))
        receipt = workbooks.write_report(self.template, self.report, writes)
        independent = verify_saved_report(self.template, self.report, writes, [])
        self.assertEqual(4, len(receipt["number_format_checks"]))
        self.assertEqual(4, len(independent["number_format_checks"]))
        reopened = load_workbook(self.report, data_only=True)
        self.addCleanup(reopened.close)
        self.assertEqual((0.3, "0.00%"), (reopened["Current"]["B2"].value, reopened["Current"]["B2"].number_format))
        self.assertEqual(2, reopened["Current"]["C2"].value)
        self.assertEqual(30, reopened["Current"]["D2"].value)

    def test_points_or_untyped_values_cannot_silently_display_as_three_thousand_percent(self):
        self.workbook({"B2": "0.00%"})
        snapshot = workbooks.inspect_template(self.template)
        for write in (self.write(value="30", unit="percent_points"), self.write(value="30", unit=None),
                      self.write(unit=None)):
            with self.subTest(write=write):
                issues = workbooks.number_format_issues(snapshot, [write])
                self.assertEqual(["percentage_unit"], [issue["category"] for issue in issues])
                with self.assertRaisesRegex(ValueError, "multiplies"):
                    workbooks.write_report(self.template, self.report, [write])
                self.assertFalse(self.report.exists())
        # Independent verification rejects a forged points receipt for a numeric
        # workbook whose correct fraction receipt and raw stored value agree.
        correct = self.write()
        workbooks.write_report(self.template, self.report, [correct])
        with self.assertRaisesRegex(ValueError, "percentage unit"):
            verify_saved_report(self.template, self.report, [{**correct, "unit": "percent_points"}], [])

    def test_unchanged_user_formula_cache_preserves_its_existing_percentage_contract(self):
        book = self.workbook({"B2": "0.00%"})
        book.active["B2"] = "=3/10"
        book.save(self.template)
        write = {"sheet": "Current", "cell": "B2", "kind": "formula", "value": "=3/10",
                 "cached_value": "0.30", "value_type": "decimal"}
        self.assertEqual([], workbooks.number_format_issues(workbooks.inspect_template(self.template), [write]))
        receipt = workbooks.write_report(self.template, self.report, [write])
        self.assertEqual("preserved_user_authored_formula", receipt["number_format_checks"][0]["unit_basis"])
        verify_saved_report(self.template, self.report, [write], [])
        for wrong in ({**write, "value": "=3*10"}, {**write, "unit": "percent_points"}):
            self.assertTrue(workbooks.number_format_issues(workbooks.inspect_template(self.template), [wrong]))

    def test_conditional_format_overrides_are_not_mistaken_for_the_base_style(self):
        book = self.workbook({"B2": "General"})
        dxf = DifferentialStyle(numFmt=NumberFormat(numFmtId=10, formatCode="0.00%"))
        book.active.conditional_formatting.add("B2:B4", Rule(type="cellIs", operator="greaterThan", formula=["0"], dxf=dxf))
        book.save(self.template)
        snapshot = workbooks.inspect_template(self.template)
        self.assertEqual(1, len(snapshot["sheets"][0]["number_format_overrides"]))
        issue = workbooks.number_format_issues(snapshot, [self.write(value="30", unit="percent_points")])[0]
        self.assertEqual("number_format_unsupported", issue["category"])
        self.assertIn("conditional-formatting", issue["reason"])

    def test_missing_custom_style_is_not_assumed_to_be_general(self):
        self.workbook({"B2": "0.00%"})
        def missing(tree):
            tree.find(workbooks.tag("cellXfs"))[-1].set("numFmtId", "999")
        rewrite_part(self.template, "xl/styles.xml", missing)
        issue = workbooks.number_format_issues(workbooks.inspect_template(self.template), [self.write()])[0]
        self.assertEqual("number_format_unsupported", issue["category"])

    def test_old_snapshot_format_recovery_requires_its_original_input_hash(self):
        book = self.workbook({"B2": "0.00%"})
        snapshot = workbooks.inspect_template(self.template)
        snapshot["metadata"].pop("number_formats")
        for cell in snapshot["sheets"][0]["cells"]:
            for key in list(cell):
                if key.startswith("number_format"):
                    cell.pop(key)
        self.assertEqual([], workbooks.number_format_issues(snapshot, [self.write()]))
        book.active["B2"].number_format = "General"
        book.save(self.template)
        self.assertTrue(workbooks.number_format_issues(snapshot, [self.write()]))

    def test_missing_old_snapshot_is_explicit_only_when_a_write_needs_formats(self):
        book = self.workbook({"B2": "0.00%"})
        book.close()
        snapshot = workbooks.inspect_template(self.template)
        snapshot["metadata"].pop("number_formats")
        for cell in snapshot["sheets"][0]["cells"]:
            for key in list(cell):
                if key.startswith("number_format"):
                    cell.pop(key)
        self.template.unlink()
        self.assertEqual([], workbooks.number_format_issues(snapshot, []))
        issues = workbooks.number_format_issues(snapshot, [self.write()])
        self.assertEqual(1, len(issues))
        self.assertEqual("number_format_unsupported", issues[0]["category"])

    def test_table_projection_and_independent_rebuild_carry_units_and_reject_relabelling(self):
        task = {"sheet": "Current", "target": "B2", "kind": "table"}
        op = {"columns": [{"heading": "Ratio", "field": "Ratio"},
                          {"heading": "Points", "expression": "PERCENT_POINTS([Amount],[Population])"}]}
        row = {"row": 2, "values": {"Ratio": "0.30", "Amount": "30", "Population": "100"},
               "units": {"Ratio": "fraction"}}
        calculated = execution.table_output(task, op, [row], expressions.evaluate)
        independent = execution.rebuild_query_writes(task, op, [row])
        self.assertEqual(calculated, independent)
        self.assertEqual([None, None, "fraction", "percent_points"],
                         [write.get("unit") for write in calculated[1]])
        bad = copy.deepcopy(op)
        bad["columns"][1]["unit"] = "fraction"
        for calculate in (lambda: execution.table_output(task, bad, [row], expressions.evaluate),
                          lambda: execution.rebuild_query_writes(task, bad, [row])):
            with self.assertRaisesRegex(ValueError, "contradicts"):
                calculate()

    def test_reduced_and_selected_dependency_units_cannot_be_erased(self):
        row = {"row": 1, "values": {"Percentage": "30"}, "units": {"Percentage": "percent_points"}}
        task = {"sheet": "Current", "target": "B2", "kind": "aggregate"}
        op = {"aggregate": "sum", "field": "Percentage"}
        calculated = execution.query_output(task, op, [row], execution.aggregate, expressions.evaluate)
        self.assertEqual("percent_points", calculated[1][0]["unit"])
        self.assertEqual(calculated, execution.rebuild_query_writes(task, op, [row]))
        expression = {"operation": {"expression": "ROUND([p],2)", "variables": {"p": "prior"}}}
        context = {"upstream": {"prior": {"status": "computed", "value": "30", "writes": calculated[1]}}}
        self.assertEqual("percent_points", execution.expression_output_unit(expression, context))
        expression["operation"]["unit"] = "fraction"
        with self.assertRaisesRegex(ValueError, "contradicts"):
            execution.expression_output_unit(expression, context)

    def test_numeric_group_keys_retain_units_for_filtering_and_publication(self):
        rows = [{"row": index, "values": {"Rate": rate, "Code": "001"}, "units": {"Rate": "percent_points"}}
                for index, rate in ((2, "30"), (3, "30"), (4, "20"))]
        task = {"sheet": "Current", "target": "B2", "kind": "aggregate"}
        op = {"aggregate": "count", "group_by": ["Rate", "Code"], "include_headers": False,
              "having": [{"field": "Rate", "op": "gt", "value": "25%", "value_type": "percentage"}]}
        calculated = execution.query_output(task, op, rows, execution.aggregate, expressions.evaluate)
        independent = execution.rebuild_query_writes(task, op, rows)
        self.assertEqual(calculated, independent)
        self.assertEqual([["30", "001", "2"]], calculated[0])
        self.assertEqual("percent_points", calculated[1][0]["unit"])
        self.assertEqual("decimal", calculated[1][0]["value_type"])
        self.assertNotIn("unit", calculated[1][1])
        self.assertNotIn("value_type", calculated[1][1])
        self.assertNotIn("unit", calculated[1][2])

    def test_format_failure_belongs_to_its_task_and_retains_independent_work(self):
        book = self.workbook({"B2": "0.00%", "C2": "General"})
        book.active["A1"] = "Return the current source percentage"
        book.active["A2"] = "Return the current source total"
        book.save(self.template)
        snapshot = workbooks.inspect_template(self.template)
        requirements, tasks, cells = [], [], []
        for identity, target, instruction, field in (("rate", "B2", "A1", "Percentage"),
                                                      ("amount", "C2", "A2", "Total")):
            text = book.active[instruction].value
            refs = [{"sheet": "Current", "cell": instruction, "text": text}]
            requirements.append({"sheet": "Current", "target": target, "metric": "lookup",
                                 "description": text, "refs": refs})
            tasks.append({"id": identity, "sheet": "Current", "target": target, "kind": "lookup",
                          "depends_on": [], "requirement_refs": refs,
                          "operation": {"type": "lookup", "field": field, "table_id": "current"}})
            cells.append({"sheet": "Current", "cell": target, "kind": "output", "task_id": identity, "reason": text})
        plan = {"version": 1, "template_sha256": snapshot["sha256"], "tasks": tasks, "cells": cells,
                "scope": {}, "issues": [], "requirement_manifest": make_manifest(snapshot, requirements)}
        wrong_write = self.write(value="30", unit="percent_points")
        independent_write = self.write("C2", "17", unit=None)
        wrong = {"status": "computed", "value": "30", "writes": [wrong_write], "evidence": {}}
        independent = {"status": "computed", "value": "17", "writes": [independent_write], "evidence": {}}
        policy = self.root / "publication-policy.json"
        policy.write_text(json.dumps({"plan": plan, "template": snapshot}), encoding="utf-8")
        context = {"publication_policy": {"path": str(policy), "sha256": workbooks.digest_file(policy)},
                   "available_upstream": {"amount": independent}}
        local_issues = receipt_issues(tasks[0], wrong, context)
        self.assertTrue(local_issues)
        self.assertTrue(all(issue["task_id"] == "rate" for issue in local_issues))
        entries, writes, issues, summary = final_accountability(
            plan, snapshot, {"results": {"rate": wrong, "amount": independent}, "issues": []})
        self.assertEqual({"B2": "unresolved", "C2": "verified"}, {entry["cell"]: entry["status"] for entry in entries})
        self.assertEqual({"B2": None, "C2": "17"}, {write["cell"]: write["value"] for write in writes})
        self.assertEqual(1, summary["unresolved_cells"])
        self.assertTrue(any(issue["category"] == "percentage_unit" and issue["task_id"] == "rate" for issue in issues))
        corrected = {**wrong, "value": "0.30", "writes": [self.write()]}
        self.assertEqual([], receipt_issues(tasks[0], corrected, context))
        _, _, final_issues, final_summary = final_accountability(
            plan, snapshot, {"results": {"rate": corrected, "amount": independent}, "issues": []})
        self.assertEqual([], final_issues)
        self.assertEqual(2, final_summary["verified_cells"])


if __name__ == "__main__":
    unittest.main()
