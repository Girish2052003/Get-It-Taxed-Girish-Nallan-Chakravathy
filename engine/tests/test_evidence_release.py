"""Release regressions for numerical provenance and the final workbook boundary."""
import copy
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from getittaxed import execution, sources, workbooks, workers


class ReleaseEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.template = self.root / "template.xlsx"
        self.requirement = "Calculate the invoice total from source records."
        self.book = Workbook()
        self.book.active.title = "Audit"
        self.book.active["A1"] = self.requirement
        self.book.active["B2"] = 777
        self.book.active["B2"].fill = PatternFill("solid", fgColor="FF0000")
        self.book.active["C2"] = 0
        self.book.active["E2"] = "=C2*2"
        self.book.active["A5"] = 3
        self.book.save(self.template)
        self.context = {"template_path": str(self.template), "scope": {}, "upstream": {}}

    def task(self, operation=None, kind="expression"):
        return {
            "id": "Audit!B2", "sheet": "Audit", "target": "B2", "kind": kind,
            "depends_on": [], "requirement_refs": [{"sheet": "Audit", "cell": "A1", "text": self.requirement}],
            "operation": operation or {"expression": "999", "variables": {}},
        }

    def index(self):
        (self.source / "rows.json").write_text(json.dumps([{"X": "2", "Y": "4"}]), encoding="utf-8")
        self.context["inventory"] = sources.index_sources(self.source, self.root / "index")
        return self.context["inventory"]["tables"][0]["id"]

    def test_invented_literal_and_numeric_text_never_become_verified(self):
        self.context["inventory"] = sources.index_sources(self.source, self.root / "index")
        for expression in ("999", '"999"', "IF(TRUE,999,1)"):
            task = self.task({"expression": expression, "variables": {}})
            result = execution.execute_task(task, self.context)
            self.assertEqual("unresolved", result["status"], result)
            self.assertEqual("ungrounded_requirement", result["category"])
            forged = {"status": "computed", "value": "999", "writes": [{"sheet": "Audit", "cell": "B2", "kind": "value", "value": "999", "value_type": "decimal"}], "evidence": {"operation": task["operation"], "variables": {}, "upstream": {}, "scope": {}}}
            self.assertFalse(execution.verify_task(task, forged, self.context)["passed"])

    def test_unused_bindings_and_forged_template_constants_rejected(self):
        op = {"expression": "999", "variables": {"unused": "upstream"}}
        task = self.task(op)
        task["depends_on"] = ["upstream"]
        self.assertIn("bindings", execution.execute_task(task, self.context)["reason"])
        constants = {"expression": "charge", "constants": {"charge": "999"}, "constant_refs": [{"name": "charge", "sheet": "Audit", "cell": "A5", "value": "999"}]}
        self.assertEqual("ungrounded_requirement", execution.execute_task(self.task(constants), self.context)["category"])
        constants["constants"]["charge"] = "3"
        constants["constant_refs"][0]["value"] = "3"
        result = execution.execute_task(self.task(constants), self.context)
        self.assertEqual("3", result["value"])
        self.assertTrue(execution.verify_task(self.task(constants), result, self.context)["passed"])
        constants["expression"] = "3"
        self.assertEqual("unresolved", execution.execute_task(self.task(constants), self.context)["status"])

    def test_projection_multiplier_and_threshold_need_template_grounding(self):
        table_id = self.index()
        op = {"table_id": table_id, "include_headers": False, "columns": [{"heading": "Amount", "expression": "[Y]*2"}]}
        task = self.task(op, "table")
        self.assertEqual("unresolved", execution.execute_task(task, self.context)["status"])
        self.requirement = "Multiply Y by 2, using rows where X is greater than 1."
        self.book.active["A1"] = self.requirement
        self.book.save(self.template)
        task = self.task({**op, "filters": [{"field": "X", "op": "gt", "value": "1"}]}, "table")
        computed = execution.execute_task(task, self.context)
        self.assertEqual([["8"]], computed["value"])
        self.assertTrue(execution.verify_task(task, computed, self.context)["passed"])
        task["operation"]["filters"][0]["value"] = "999"
        self.assertEqual("ungrounded_requirement", execution.execute_task(task, self.context)["category"])
        task["requirement_refs"][0]["text"] += " 999"
        self.assertEqual("unresolved", execution.execute_task(task, self.context)["status"])

    def test_signed_and_grouped_template_literals_keep_their_whole_value(self):
        self.requirement = "Use the adjustment -3, limit 1,000, and ceiling 1,23,456."
        self.book.active["A1"] = self.requirement
        self.book.save(self.template)
        for value in ("-3", "1000", "123456"):
            task = self.task({"expression": value})
            result = execution.execute_task(task, self.context)
            self.assertEqual(value, result["value"], result)
            self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
        # A grouping comma must not turn a quoted 1,000 into permission to invent 1.
        self.assertEqual("unresolved", execution.execute_task(self.task({"expression": "1"}), self.context)["status"])

    def test_final_formula_reconstructs_non_anchor_table_writes(self):
        table_id = self.index()
        table = self.task({"table_id": table_id, "include_headers": False, "columns": [{"heading": key, "field": key, "value_type": "decimal"} for key in ("X", "Y")]}, "table")
        table_result = execution.execute_task(table, self.context)
        self.assertTrue(execution.verify_task(table, table_result, self.context)["passed"])
        formula = {**self.task({"excel_formula": "=C2*2"}), "id": "Audit!E2", "target": "E2"}
        # A missing graph edge evaluates the old placeholder. The final gate must
        # independently see C2=4 even though C2 was not the table's anchor.
        stale = execution.execute_task(formula, self.context)
        self.assertEqual("0", stale["value"])
        results = {table["id"]: table_result, formula["id"]: stale}
        issues = execution.final_formula_issues(self.template, results, [table, formula])
        self.assertEqual(["Audit!E2"], [issue["task_id"] for issue in issues])
        self.assertIn("'8'", issues[0]["reason"])
        self.context["upstream"] = {table["id"]: table_result}
        formula["depends_on"] = [table["id"]]
        fresh = execution.execute_task(formula, self.context)
        self.assertEqual("8", fresh["value"])
        results[formula["id"]] = fresh
        self.assertEqual([], execution.final_formula_issues(self.template, results, [table, formula]))
        target = self.root / "verified.xlsx"
        workbooks.write_report(self.template, target, table_result["writes"] + fresh["writes"])
        reopened = load_workbook(target, data_only=True)
        self.assertEqual((4, 8), (reopened["Audit"]["C2"].value, reopened["Audit"]["E2"].value))
        reopened.close()

    def test_all_retained_evidence_and_indexes_are_rehashed_on_reuse(self):
        self.index()
        inventory = self.context["inventory"]
        sources.verify_inventory_integrity(inventory)
        # Current user sources can change; retained inputs may not.
        (self.source / "rows.json").write_text("new source version")
        sources.verify_inventory_integrity(inventory)
        snapshot = Path(inventory["files"][0]["snapshot_path"])
        original = snapshot.read_bytes()
        snapshot.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "Source snapshot.*integrity"):
            sources.verify_inventory_integrity(inventory)
        snapshot.write_bytes(original)
        index = Path(inventory["tables"][0]["data_path"])
        index.write_bytes(index.read_bytes() + b"corrupt")
        with self.assertRaisesRegex(ValueError, "Source index.*integrity"):
            sources.verify_inventory_integrity(inventory)
        altered = copy.deepcopy(inventory)
        altered["files"][0]["status"] = "empty"
        with self.assertRaisesRegex(ValueError, "commitment"):
            sources.verify_inventory_integrity(altered)

    def test_owned_empty_output_clears_stale_value_preserving_structure(self):
        target = self.root / "empty.xlsx"
        workbooks.write_report(self.template, target, [{"sheet": "Audit", "cell": "B2", "kind": "value", "value": None}])
        reopened = load_workbook(target)
        self.assertIsNone(reopened["Audit"]["B2"].value)
        self.assertEqual("00FF0000", reopened["Audit"]["B2"].fill.fgColor.rgb)
        self.assertEqual(self.requirement, reopened["Audit"]["A1"].value)
        self.assertEqual("=C2*2", reopened["Audit"]["E2"].value)
        reopened.close()
        with self.assertRaisesRegex(ValueError, "existing formula"):
            workbooks.write_report(self.template, target, [{"sheet": "Audit", "cell": "E2", "kind": "value", "value": None}])

    def test_precision_is_checked_before_a_report_is_certified(self):
        writes = [
            {"sheet": "Audit", "cell": "B2", "kind": "value", "value_type": "decimal", "value": "12345678901234567.89"},
            {"sheet": "Audit", "cell": "E2", "kind": "formula", "value_type": "decimal", "value": "=C2*2", "cached_value": "12345678901234567.89"},
            {"sheet": "Audit", "cell": "D2", "kind": "value", "value_type": "decimal", "value": "0.01"},
        ]
        flagged = workbooks.precision_issues(writes)
        self.assertEqual(["B2", "E2"], [issue["cell"] for issue in flagged])
        self.assertEqual(["significant_digits"] * 2, [issue["precision_code"] for issue in flagged])
        other = workbooks.precision_issues([{**writes[0], "value": v} for v in ("1E500", "bad")])
        self.assertEqual(["numeric_range", "invalid_decimal"], [issue["precision_code"] for issue in other])

    def test_repair_gateway_honors_current_offline_or_revoked_consent(self):
        table_id = self.index()
        task = self.task({"table_id": table_id, "field": "Y"}, "lookup")
        settings = {
            "network_mode": "online", "allow_remote_ai": True,
            "roles": {"repair": "remote", "verifier": "remote"},
            "profiles": [{"id": "remote", "protocol": "openai_chat", "base_url": "https://example.com/v1", "model": "test", "max_output_tokens": 200}],
            "max_tool_calls": 10, "max_tokens_per_run": 100000,
        }
        context = {**self.context, "settings": settings, "attempt_number": 2,
                   "data_dir": str(self.root), "run_dir": str(self.root), "max_tool_calls": 10}
        for policy, reason in [({"network_mode": "offline", "allow_remote_ai": False}, "Offline mode"),
                               ({"network_mode": "online", "allow_remote_ai": False}, "Enable remote AI")]:
            with self.subTest(policy=policy), patch("getittaxed.providers.httpx.Client") as http:
                result = workers.execute_task(task, {**context, "network_policy": policy})
                self.assertEqual("unresolved", result["status"])
                self.assertIn(reason, result["reason"])
                http.assert_not_called()
        self.assertEqual("online", settings["network_mode"])
        self.assertTrue(settings["allow_remote_ai"])

    def test_non_cell_instructions_extracted_with_uninterpreted_parts_preserved(self):
        sheet = self.book.active
        sheet["A1"].comment = Comment("Select amounts greater than 30.", "Auditor")
        sheet.oddHeader.center.text = "Audit period follows the supporting register."
        validation = DataValidation(type="decimal", operator="greaterThan", formula1="30")
        validation.prompt = "Use the approved adjustment amount."
        validation.add("B2")
        sheet.add_data_validation(validation)
        chart = BarChart()
        chart.title = "Transactions requiring investigation"
        chart.add_data(Reference(sheet, min_col=3, min_row=2, max_row=2))
        sheet.add_chart(chart, "G2")
        self.book.save(self.template)
        with zipfile.ZipFile(self.template, "a") as package:
            package.writestr("customXml/audit-instructions.xml", b"<instructions>Use the revised threshold.</instructions>")
        before = workbooks.inspect_template(self.template)
        features = before["metadata"]["unsupported"]
        self.assertTrue({"drawing_or_textbox", "chart_content", "validation_instructions_or_constraints", "custom_xml"}
                        <= {entry["feature"] for entry in features})
        self.assertTrue(all(entry.get("sha256") for entry in features))
        target = self.root / "preserved.xlsx"
        workbooks.write_report(self.template, target, [{"sheet": "Audit", "cell": "B2", "kind": "value", "value": "33", "value_type": "decimal"}])
        with zipfile.ZipFile(self.template) as original, zipfile.ZipFile(target) as report:
            for entry in features:
                if entry["part"] != "xl/worksheets/sheet1.xml":
                    self.assertEqual(original.read(entry["part"]), report.read(entry["part"]))
        self.assertEqual(features, workbooks.inspect_template(target)["metadata"]["unsupported"])
        # A comment-only change is observable even when cell values are identical.
        changed = self.root / "changed-comment.xlsx"
        instructions = before["sheets"][0]["instructions"]
        self.assertEqual({"comment", "header_footer", "validation_prompt"}, {i["kind"] for i in instructions})
        old_comment = next(e for e in instructions if e["kind"] == "comment")
        self.assertEqual("Select amounts greater than 30.", old_comment["text"])
        comment_part = old_comment["part"]
        with zipfile.ZipFile(self.template) as original, zipfile.ZipFile(changed, "w") as output:
            for item in original.infolist():
                data = original.read(item)
                output.writestr(item, data.replace(b"30", b"31") if item.filename == comment_part else data)
        after = workbooks.inspect_template(changed)
        self.assertEqual(before["sheets"][0]["cells"], after["sheets"][0]["cells"])
        new_comment = next(e for e in after["sheets"][0]["instructions"] if e["kind"] == "comment")
        self.assertEqual("Select amounts greater than 31.", new_comment["text"])
        self.assertNotEqual(before["sha256"], after["sha256"])

    def test_ordinary_styles_do_not_create_unsupported_instruction_issues(self):
        self.book.active["A1"].font = Font(bold=True, color="123456")
        self.book.active["B2"].number_format = "#,##0.00"
        self.book.save(self.template)
        self.assertEqual([], workbooks.inspect_template(self.template)["metadata"]["unsupported"])

    def test_literal_dropdown_inventory_and_changes_are_visible_to_planning(self):
        self.book.active["B2"] = "Draft"
        validation = DataValidation(type="list", formula1='"Draft,Final"', allow_blank=False)
        validation.add("B2")
        self.book.active.add_data_validation(validation)
        self.book.save(self.template)
        before = workbooks.inspect_template(self.template)
        self.assertEqual([], before["metadata"]["unsupported"])
        rule = before["sheets"][0]["data_validations"][0]
        self.assertEqual(["Draft", "Final"], rule["allowed_values"])
        self.assertEqual(["B2"], rule["ranges"])
        self.assertFalse(rule["allow_blank"])
        self.assertEqual("list", rule["attributes"]["type"])
        output = self.root / "dropdown.xlsx"
        workbooks.write_report(self.template, output, [{"sheet": "Audit", "cell": "B2", "kind": "value", "value": "Final"}])
        self.assertEqual(rule, workbooks.inspect_template(output)["sheets"][0]["data_validations"][0])
        validation.formula1 = '"Draft,Approved"'
        self.book.save(self.template)
        after = workbooks.inspect_template(self.template)
        self.assertEqual(before["sheets"][0]["cells"], after["sheets"][0]["cells"])
        self.assertNotEqual(before["sha256"], after["sha256"])
        self.assertEqual(["Draft", "Approved"], after["sheets"][0]["data_validations"][0]["allowed_values"])

    def test_literal_dropdown_checks_original_and_written_final_values(self):
        self.book.active["B2"] = "Draft"
        validation = DataValidation(type="list", formula1='"Draft,Final"', allow_blank=False)
        validation.add("B2")
        self.book.active.add_data_validation(validation)
        self.book.save(self.template)
        self.assertEqual([], workbooks.validation_issues(self.template, []))
        write = {"sheet": "Audit", "cell": "B2", "kind": "value", "value": "Final"}
        self.assertEqual([], workbooks.validation_issues(self.template, [write]))
        invalid = workbooks.validation_issues(self.template, [{**write, "value": "Invented"}])
        self.assertEqual(("template_validation", "B2", "Invented"), (invalid[0]["category"], invalid[0]["cell"], invalid[0]["actual"]))
        blank = workbooks.validation_issues(self.template, [{**write, "value": None}])
        self.assertEqual(1, blank[0]["blank_cells"])
        self.book.active["B2"] = "Wrong original"
        self.book.save(self.template)
        self.assertEqual("Wrong original", workbooks.validation_issues(self.template, [])[0]["actual"])
        validation.allowBlank = True
        self.book.save(self.template)
        self.assertEqual([], workbooks.validation_issues(self.template, [{**write, "value": None}]))


if __name__ == "__main__":
    unittest.main()
