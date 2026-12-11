"""Finite partial-table receipts, independent reconstruction and saved publication."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile

from lxml import etree as ET
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table

from getittaxed.config import atomic_json
from getittaxed.contracts import PlanError, canonical, valid_partial_result, valid_result, validate_plan
from getittaxed.execution import execute_task, verify_task, build_cell_input_policy
from getittaxed.ledger import Ledger, LedgerError
from getittaxed.publication import receipt_issues, verify_saved_report
from getittaxed.requirements import make_manifest
from getittaxed.scheduler import run_tasks
from getittaxed.service import Application, final_accountability
from getittaxed.sources import index_sources
from getittaxed.updates import sha256_file
from getittaxed.workbooks import inspect_template


def forbidden_execution(task, context):
    raise AssertionError("A retained partial receipt must be checked without another execution.")


class PartialTableFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="partial-table-synthetic-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.path = self.root / "template.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Current review"
        self.caption = "List Item, Sales, Returns, Return percentage and Stock. Calculate Return percentage = -[Returns] / [Sales]."
        sheet["A1"] = self.caption
        headings = [("B3", "Item"), ("C3", "Sales"), ("E3", "Returns"), ("F3", "Return percentage"), ("H3", "Stock")]
        for cell, heading in headings:
            sheet[cell] = heading
        for row in (4, 5, 6):
            for column in ("B", "C", "E", "F", "H"):
                sheet[f"{column}{row}"] = "prior" if column == "B" else 777
            sheet[f"F{row}"].number_format = "0.00%"
        sheet["D4"] = "Preserve the spacer"
        sheet["A2"] = "Use the Stock output in the dependent calculation."
        sheet["J4"] = "=H4+1"
        workbook.save(self.path)
        workbook.close()
        self.template = inspect_template(self.path)
        self.write_source()
        self.inventory = index_sources(self.source, self.root / "evidence")
        self.refs = [{"sheet": "Current review", "cell": "A1", "text": self.caption},
                     *({"sheet": "Current review", "cell": cell, "text": heading} for cell, heading in headings)]
        self.task = {"id": "rows", "sheet": "Current review", "target": "B4", "kind": "table", "depends_on": [],
            "requirement_refs": self.refs, "operation": {"type": "table", "table_id": self.inventory["tables"][0]["id"],
                "include_headers": False, "partial_output_contract": 1, "column_offsets": [0, 1, 3, 4, 6], "columns": [
                    {"heading": "Item", "field": "Item"}, {"heading": "Sales", "field": "Sales", "value_type": "decimal"},
                    {"heading": "Returns", "field": "Returns", "value_type": "decimal"},
                    {"heading": "Return percentage", "expression": "-[Returns] / [Sales]", "unit": "fraction"},
                    {"heading": "Stock", "unresolved": {"category": "missing", "reason": "Requested Stock has no admitted source binding.",
                        "requested_expression": "Stock", "required_fields": ["Stock"]}}]}}
        dependency = {"id": "dependent", "sheet": "Current review", "target": "J4", "kind": "expression", "depends_on": ["rows"],
            "operation": {"type": "expression", "excel_formula": "=H4+1"},
            "requirement_refs": [{"sheet": "Current review", "cell": "A2", "text": sheet["A2"].value}]}
        output_keys = {(f"{column}{row}", "rows") for row in (4, 5, 6) for column in ("B", "C", "E", "F", "H")}
        owners = dict(output_keys)
        owners["J4"] = "dependent"
        cells = [{"sheet": s["name"], "cell": c["address"],
                  "kind": "formula" if c.get("formula") else "output" if c["address"] in owners else "static",
                  "reason": "Current requested output" if c["address"] in owners else "Preserved original template",
                  **({"task_id": owners[c["address"]]} if c["address"] in owners else {})}
                 for s in self.template["sheets"] for c in s["cells"]]
        requirements = [{"sheet": self.task["sheet"], "target": self.task["target"], "metric": "table", "description": self.caption,
            "refs": self.refs, "output_columns": [{"heading": heading, "role": "value", "column_offset": offset,
                "refs": [{"sheet": self.task["sheet"], "cell": cell, "text": heading}]} for (cell, heading), offset in zip(headings, [0, 1, 3, 4, 6])]},
            {"sheet": dependency["sheet"], "target": dependency["target"], "metric": "expression", "description": "Use current stock",
             "refs": dependency["requirement_refs"]}]
        self.plan = {"version": 1, "template_sha256": self.template["sha256"], "scope": {}, "tasks": [self.task, dependency],
            "cells": cells, "issues": [], "requirement_manifest": make_manifest(self.template, requirements)}
        self.policy_path = self.root / "publication-policy.json"
        self.context = {"inventory": self.inventory, "scope": {}, "template_path": str(self.path), "run_dir": str(self.root),
            "upstream": {}, "settings": {"max_workers": 2, "task_timeout_seconds": 10, "run_timeout_seconds": 30,
                                       "max_tool_calls": 0, "repair_limit": 3}, "max_tool_calls": 0}
        self.refresh_policy()

    def write_source(self, stock=None):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Transactions"
        headers = ["Item", "Sales", "Returns"] + (["Stock"] if stock is not None else [])
        sheet.append(headers)
        for i, row in enumerate((("Alpha", 100, -30), ("Beta", 200, -20))):
            sheet.append([*row, *([stock[i]] if stock is not None else [])])
        sheet.add_table(Table(displayName="ActualPopulation", ref=f"A1:{'D' if stock is not None else 'C'}3"))
        workbook.save(self.source / "source.xlsx")
        workbook.close()

    def refresh_policy(self):
        atomic_json(self.policy_path, {"plan": self.plan, "template": self.template})
        self.context["publication_policy"] = {"path": str(self.policy_path), "sha256": sha256_file(self.policy_path)}
        self.context["cell_input_policy"] = build_cell_input_policy(self.plan, self.template)

    def result(self):
        value = execute_task(self.task, self.context)
        self.assertEqual("partial", value["status"], value)
        self.assertTrue(valid_partial_result(value))
        self.assertFalse(valid_result(value))
        self.assertTrue(verify_task(self.task, value, self.context)["passed"])
        return value

    def schedule(self, ledger, *, executor=execute_task):
        return run_tasks(ledger, "synthetic-run", self.plan, self.context,
                         execute_task=executor, verify_task=verify_task)


class PartialProjectionChecks(PartialTableFixture):
    def test_explicit_unknown_preserves_reconstructed_values_positions_and_lineage(self):
        validate_plan(self.plan)
        result = self.result()
        self.assertEqual({"H4", "H5"}, {cell["cell"] for cell in result["unresolved_cells"]})
        self.assertTrue(all(cell["required_fields"] == ["Stock"] and len(cell["lineage_sha256"]) == 64 for cell in result["unresolved_cells"]))
        actual = {write["cell"]: write["value"] for write in result["writes"]}
        self.assertEqual({"B4": "Alpha", "C4": "100", "E4": "-30", "F4": "0.3", "B5": "Beta", "C5": "200", "E5": "-20", "F5": "0.1"}, actual)
        self.assertTrue(all(isinstance(row[-1], dict) and "unresolved" in row[-1] for row in result["value"]))
        self.assertEqual([], receipt_issues(self.task, result, self.context))

    def test_absent_flag_retains_atomic_failure_and_invalid_unknown_declarations_fail_closed(self):
        self.task["operation"].pop("partial_output_contract")
        with self.assertRaises(PlanError):
            validate_plan(self.plan)
        result = execute_task(self.task, self.context)
        self.assertEqual("unresolved", result["status"])
        self.assertEqual([], result["writes"])
        self.task["operation"]["partial_output_contract"] = 1
        self.task["operation"]["columns"][-1]["unresolved"]["requested_expression"] = "An invented request"
        self.assertEqual("unresolved", execute_task(self.task, self.context)["status"])

    def test_bound_per_row_missing_operand_is_unknown_but_known_rows_remain_exact(self):
        self.write_source(stock=[None, 42])
        self.inventory = index_sources(self.source, self.root / "with-stock")
        self.context["inventory"] = self.inventory
        self.task["operation"]["table_id"] = self.inventory["tables"][0]["id"]
        self.task["operation"]["columns"][-1] = {"heading": "Stock", "expression": "[Stock]", "value_type": "decimal"}
        self.refresh_policy()
        result = self.result()
        self.assertEqual(["H4"], [cell["cell"] for cell in result["unresolved_cells"]])
        self.assertEqual("42", next(write["value"] for write in result["writes"] if write["cell"] == "H5"))
        self.task["operation"].pop("partial_output_contract")
        atomic = execute_task(self.task, self.context)
        self.assertEqual("unresolved", atomic["status"])
        self.assertEqual([], atomic["writes"])

    def test_selection_group_and_unknown_order_failures_withhold_all_values(self):
        original = copy.deepcopy(self.task)
        self.task["operation"]["filters"] = [{"field": "Stock", "op": "is_not_blank"}]
        result = execute_task(self.task, self.context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))
        self.task = copy.deepcopy(original)
        self.task["operation"]["order_by"] = [{"field": "Stock", "direction": "asc", "value_type": "decimal"}]
        result = execute_task(self.task, self.context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))
        self.task = copy.deepcopy(original)
        table_id = self.task["operation"].pop("table_id")
        self.task["operation"]["relation"] = {"type": "group", "input": {"type": "source", "table_id": table_id},
            "group_by": ["Item"], "measures": [{"heading": "Stock", "aggregate": "sum", "field": "Stock"}]}
        result = execute_task(self.task, self.context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))

    def test_unknown_reason_position_known_write_and_lineage_tampering_are_rejected(self):
        original = self.result()
        variants = []
        changed = copy.deepcopy(original)
        changed["writes"].append({"sheet": self.task["sheet"], "cell": "H4", "kind": "value", "value": "0", "value_type": "decimal"})
        variants.append(changed)
        for field, altered in (("reason", "It was proved to be zero"), ("lineage_sha256", "0" * 64), ("required_fields", ["Sales"])):
            changed = copy.deepcopy(original)
            changed["unresolved_cells"][0][field] = altered
            changed["evidence"]["partial_projection"]["unresolved_cells"][0][field] = altered
            changed["value"][0][-1]["unresolved"][field] = altered
            variants.append(changed)
        changed = copy.deepcopy(original)
        changed["unresolved_cells"][0]["cell"] = "G4"
        variants.append(changed)
        changed = copy.deepcopy(original)
        changed["writes"][1]["value"] = "1000"
        changed["value"][0][1] = "1000"
        variants.append(changed)
        changed = copy.deepcopy(original)
        changed["evidence"]["selected_rows"] = []
        variants.append(changed)
        changed = copy.deepcopy(original)
        changed["reason"] = "All requested values were verified."
        variants.append(changed)
        for changed in variants:
            with self.subTest(changed=changed):
                self.assertFalse(verify_task(self.task, changed, self.context)["passed"])

    def test_incomplete_source_inventory_withholds_all_projected_values(self):
        self.context["inventory"] = copy.deepcopy(self.inventory)
        self.context["inventory"]["errors"].append({"path": "unreadable-source", "category": "processing_failure", "message": "Synthetic source read failure"})
        result = execute_task(self.task, self.context)
        self.assertEqual("unresolved", result["status"])
        self.assertEqual([], result["writes"])

    def test_completely_admitted_archive_and_text_source_preserve_known_projection(self):
        source = self.source / "source.xlsx"
        with zipfile.ZipFile(self.source / "current.zip", "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.write(source, "current/source.xlsx")
            bundle.writestr("current/notes.txt", "Current source notes.\n")
        source.unlink()
        self.inventory = index_sources(self.source, self.root / "archive-evidence")
        self.assertEqual([], self.inventory["errors"])
        self.assertEqual({"archive", "indexed", "text_only"}, {file["status"] for file in self.inventory["files"]})
        table = next(table for table in self.inventory["tables"] if "Sales" in table["columns"])
        self.context["inventory"] = self.inventory
        self.task["operation"]["table_id"] = table["id"]
        self.refresh_policy()
        result = self.result()
        self.assertEqual("100", next(write["value"] for write in result["writes"] if write["cell"] == "C4"))

    def test_known_order_moves_unknown_lineage_with_its_source_row(self):
        original = self.result()
        self.task["operation"]["order_by"] = [{"field": "Sales", "direction": "desc", "value_type": "decimal"}]
        self.refresh_policy()
        ordered = self.result()
        self.assertEqual("Beta", next(write["value"] for write in ordered["writes"] if write["cell"] == "B4"))
        self.assertEqual(original["unresolved_cells"][1]["row_identity"], ordered["unresolved_cells"][0]["row_identity"])
        self.assertEqual(original["unresolved_cells"][1]["lineage_sha256"], ordered["unresolved_cells"][0]["lineage_sha256"])
        self.assertEqual("H4", ordered["unresolved_cells"][0]["cell"])

    def test_only_final_zero_denominator_is_preserved_as_explicit_unknown(self):
        workbook = load_workbook(self.source / "source.xlsx")
        workbook.active["B2"] = 0
        workbook.save(self.source / "source.xlsx")
        workbook.close()
        self.inventory = index_sources(self.source, self.root / "zero-denominator")
        self.context["inventory"] = self.inventory
        self.task["operation"]["table_id"] = self.inventory["tables"][0]["id"]
        self.refresh_policy()
        result = self.result()  # Executes both independent arithmetic paths.
        values = {write["cell"]: write["value"] for write in result["writes"]}
        self.assertEqual(("0", "-30", "0.1"), (values["C4"], values["E4"], values["F5"]))
        self.assertNotIn("F4", values)
        undefined = next(cell for cell in result["unresolved_cells"] if cell["cell"] == "F4")
        self.assertEqual("contradictory", undefined["category"])
        self.assertIn("denominator is zero", undefined["reason"])
        atomic = copy.deepcopy(self.task)
        atomic["operation"].pop("partial_output_contract")
        atomic["operation"]["columns"] = atomic["operation"]["columns"][:-1]
        atomic["operation"]["column_offsets"] = atomic["operation"]["column_offsets"][:-1]
        self.assertEqual("unresolved", execute_task(atomic, self.context)["status"])
        self.task["operation"]["order_by"] = [{"field": "Return percentage", "direction": "desc", "value_type": "decimal"}]
        failed = execute_task(self.task, self.context)
        self.assertEqual(("unresolved", []), (failed["status"], failed["writes"]))

    def test_general_arithmetic_errors_remain_whole_table_failures(self):
        workbook = load_workbook(self.source / "source.xlsx")
        workbook.active["B2"] = 3
        workbook.active["C2"] = -1
        workbook.save(self.source / "source.xlsx")
        workbook.close()
        self.inventory = index_sources(self.source, self.root / "nonterminating-ratio")
        self.context["inventory"] = self.inventory
        self.task["operation"]["table_id"] = self.inventory["tables"][0]["id"]
        self.refresh_policy()
        failed = execute_task(self.task, self.context)
        self.assertEqual(("unresolved", []), (failed["status"], failed["writes"]))
        self.assertIn("explicit rounding", failed["reason"])

    def test_explicit_cited_na_availability_rule_preserves_only_known_final_cells(self):
        expression = "IF([Sales]>100,[Returns],NA())"
        workbook = load_workbook(self.path)
        caption = self.caption + " Calculate Stock = " + expression + "."
        workbook["Current review"]["A1"] = caption
        workbook.save(self.path)
        workbook.close()
        self.template = inspect_template(self.path)
        self.task["requirement_refs"][0]["text"] = caption
        self.task["operation"]["columns"][-1] = {"heading": "Stock", "expression": expression, "value_type": "decimal"}
        self.context.pop("publication_policy")
        result = self.result()
        self.assertEqual(["H4"], [cell["cell"] for cell in result["unresolved_cells"]])
        self.assertEqual("missing", result["unresolved_cells"][0]["category"])
        self.assertIn("NA()", result["unresolved_cells"][0]["reason"])
        self.assertEqual("-20", next(write["value"] for write in result["writes"] if write["cell"] == "H5"))
        atomic = copy.deepcopy(self.task)
        atomic["operation"].pop("partial_output_contract")
        self.assertEqual("unresolved", execute_task(atomic, self.context)["status"])
        self.task["requirement_refs"] = self.task["requirement_refs"][1:]
        uncited = execute_task(self.task, self.context)
        self.assertEqual("ungrounded_requirement", uncited["category"])

    def test_explicit_na_before_final_projection_still_withholds_complete_table(self):
        expression = "IF([Sales]>100,[Returns],NA())"
        workbook = load_workbook(self.path)
        caption = self.caption + " Calculate Stock = " + expression + "."
        workbook["Current review"]["A1"] = caption
        workbook.save(self.path)
        workbook.close()
        self.task["requirement_refs"][0]["text"] = caption
        table_id = self.task["operation"].pop("table_id")
        self.task["operation"]["relation"] = {"type": "project", "input": {"type": "source", "table_id": table_id},
            "columns": [{"heading": field, "field": field} for field in ("Item", "Sales", "Returns")]
                       + [{"heading": "Stock", "expression": expression}]}
        self.task["operation"]["columns"][-1] = {"heading": "Stock", "field": "Stock"}
        failed = execute_task(self.task, self.context)
        self.assertEqual(("unresolved", []), (failed["status"], failed["writes"]))

    def test_unknown_required_dropdown_preserves_independent_verified_columns(self):
        workbook = load_workbook(self.path)
        sheet = workbook["Current review"]
        rule = DataValidation(type="list", formula1='"Available,Unavailable"', allow_blank=False)
        sheet.add_data_validation(rule)
        rule.add("H4:H5")
        workbook.save(self.path)
        workbook.close()
        self.template = inspect_template(self.path)
        self.plan["template_sha256"] = self.template["sha256"]
        requirements = self.plan["requirement_manifest"]["requirements"]
        self.plan["requirement_manifest"] = make_manifest(self.template, requirements)
        self.refresh_policy()
        result = self.result()
        self.assertEqual([], receipt_issues(self.task, result, self.context))
        outcome = self.schedule(Ledger(self.root / "dropdown-audit.db"))
        entries, _, _, _ = final_accountability(self.plan, self.template, outcome)
        states = {entry["cell"]: entry["status"] for entry in entries}
        self.assertEqual("verified", states["C4"])
        self.assertEqual("unresolved", states["H4"])


class PartialPersistenceAndPublication(PartialTableFixture):
    def test_entirely_unavailable_projection_is_terminal_without_claimed_known_writes(self):
        for column in self.task["operation"]["columns"]:
            heading = column["heading"]
            column.clear()
            column.update({"heading": heading, "unresolved": {"category": "missing",
                "reason": "This requested output has no admitted source binding.",
                "requested_expression": heading, "required_fields": ["Unbound " + heading]}})
        self.refresh_policy()
        result = self.result()
        self.assertEqual([], result["writes"])
        self.assertEqual(10, len(result["unresolved_cells"]))
        outcome = self.schedule(Ledger(self.root / "all-unavailable.db"))
        self.assertEqual({"rows": 1, "dependent": 0}, outcome["attempts"])
        self.assertEqual({"rows"}, set(outcome["partial_results"]))
        entries, writes, _, _ = final_accountability(self.plan, self.template, outcome)
        states = {entry["cell"]: entry["status"] for entry in entries}
        self.assertEqual("unresolved", states["B4"])
        self.assertEqual("unresolved", states["H5"])
        self.assertTrue(all(write["value"] is None or write["kind"] == "formula" for write in writes))

    def test_partial_receipt_is_terminal_immutable_and_never_supplies_downstream_zero(self):
        ledger = Ledger(self.root / "audit.db")
        outcome = self.schedule(ledger)
        self.assertEqual("partial", outcome["status"])
        self.assertEqual({}, outcome["results"])
        self.assertEqual({"rows"}, set(outcome["partial_results"]))
        self.assertEqual({"rows": 1, "dependent": 0}, outcome["attempts"])
        self.assertEqual("dependency_blocked", next(issue["category"] for issue in outcome["issues"] if issue["task_id"] == "dependent"))
        state = ledger.states("synthetic-run", "")["rows"]
        self.assertEqual("partial", state["state"])
        with ledger._connection() as database:
            self.assertEqual(0, database.execute("SELECT count(*) FROM audit_receipts").fetchone()[0])
            self.assertEqual(1, database.execute("SELECT count(*) FROM audit_partial_receipts").fetchone()[0])
            with self.assertRaises(sqlite3.IntegrityError):
                database.execute("UPDATE audit_partial_receipts SET receipt='{}'")
            with self.assertRaises(sqlite3.IntegrityError):
                database.execute("UPDATE audit_tasks SET state='verified' WHERE task_id='rows'")
        replay = self.schedule(Ledger(ledger.path), executor=forbidden_execution)
        self.assertEqual(outcome["partial_results"], replay["partial_results"])
        self.assertEqual(outcome["attempts"], replay["attempts"])
        self.assertEqual(state["receipt"], ledger.states("synthetic-run", "")["rows"]["receipt"])

    def test_actual_saved_report_keeps_known_values_and_clears_only_unknown_current_cells(self):
        application = Application(self.root / "application-data")
        self.addCleanup(application.shutdown)
        outcome = self.schedule(application.ledger)
        entries, writes, issues, summary = final_accountability(self.plan, self.template, outcome)
        states = {entry["cell"]: entry for entry in entries}
        self.assertEqual("verified", states["C4"]["status"])
        self.assertEqual("unresolved", states["H4"]["status"])
        self.assertEqual("unresolved", states["J4"]["status"])
        self.assertTrue(states["H4"]["evidence_ref"].startswith("tasks.partial_results."))
        self.assertGreater(summary["verified_cells"], 0)
        self.assertGreater(summary["unresolved_cells"], 0)
        destination = self.root / "Current-review-PARTIAL.xlsx"
        annotations = [{"sheet": entry["sheet"], "cell": entry["cell"], "text": entry["status"].upper() + ": " + entry.get("reason", "Checked")}
                       for entry in entries if entry["status"] in {"verified", "unresolved"}]
        application._publish_workbook("synthetic-run", "", str(self.path), destination, writes, annotations, 4)
        verify_saved_report(self.path, destination, writes, annotations)
        book = load_workbook(destination, data_only=True)
        self.addCleanup(book.close)
        sheet = book["Current review"]
        self.assertEqual((100, -30, .3, None, None), (sheet["C4"].value, sheet["E4"].value, sheet["F4"].value, sheet["H4"].value, sheet["J4"].value))
        self.assertEqual((200, -20, .1, None), (sheet["C5"].value, sheet["E5"].value, sheet["F5"].value, sheet["H5"].value))
        self.assertEqual("Preserve the spacer", sheet["D4"].value)
        self.assertEqual("0.00%", sheet["F4"].number_format)
        self.assertEqual("Stock", sheet["H3"].value)
        self.assertTrue(sheet["H4"].comment.text.startswith("UNRESOLVED"))
        self.assertIsNone(sheet["H6"].value)
        self.assertFalse(any(row["kind"] == "evidence.verified" for row in application.ledger.events("synthetic-run")))
        evidence_index = self.root / "Evidence.html"
        application._write_evidence_index(evidence_index, "Accountability.json", self.plan, outcome, entries, self.inventory)
        page = evidence_index.read_text(encoding="utf-8")
        self.assertIn("PARTIAL", page)
        self.assertIn(Path(self.inventory["files"][0]["snapshot_path"]).as_uri(), page)
        self.assertIn(self.inventory["files"][0]["sha256"], page)
        # Edit only the relevant saved XML cell, retaining all unrelated package
        # parts. Neither an invented zero nor a changed known amount is accepted.
        for cell, value in (("H4", "0"), ("C4", "1000")):
            altered = self.root / ("tampered-" + cell + ".xlsx")
            with zipfile.ZipFile(destination) as original, zipfile.ZipFile(altered, "w") as changed:
                for member in original.infolist():
                    payload = original.read(member.filename)
                    if member.filename == "xl/worksheets/sheet1.xml":
                        document = ET.fromstring(payload)
                        namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                        node = next(node for node in document.iter(namespace + "c") if node.get("r") == cell)
                        node.attrib.pop("t", None)
                        for child in list(node):
                            if child.tag in {namespace + "v", namespace + "is"}:
                                node.remove(child)
                        ET.SubElement(node, namespace + "v").text = value
                        payload = ET.tostring(document)
                    changed.writestr(member, payload)
            with self.subTest(cell=cell), self.assertRaises(PlanError):
                verify_saved_report(self.path, altered, writes, annotations)

    def test_incomplete_requirement_inventory_still_withholds_every_known_output(self):
        result = self.result()
        self.plan["issues"].append({"category": "inventory_page_unresolved", "reason": "A current instruction page has not been resolved."})
        outcome = {"results": {}, "partial_results": {"rows": result}, "issues": [], "status": "partial"}
        entries, writes, issues, summary = final_accountability(self.plan, self.template, outcome)
        self.assertEqual(0, summary["verified_cells"])
        self.assertTrue(all(write["value"] is None or write["kind"] == "formula" for write in writes))
        self.assertTrue(any(issue["category"] == "inventory_publication_blocked" for issue in issues))

    def test_changed_retained_evidence_rejects_partial_readmission_without_refunding_attempt(self):
        ledger = Ledger(self.root / "audit.db")
        self.schedule(ledger)
        before = ledger.states("synthetic-run", "")["rows"]["receipt"]
        snapshot = Path(self.inventory["files"][0]["snapshot_path"])
        snapshot.write_bytes(snapshot.read_bytes() + b"tampered")
        reopened = self.schedule(Ledger(ledger.path), executor=forbidden_execution)
        self.assertEqual({}, reopened["partial_results"])
        self.assertEqual(1, reopened["attempts"]["rows"])
        self.assertEqual("failed", ledger.states("synthetic-run", "")["rows"]["state"])
        with ledger._connection() as database:
            self.assertEqual(before, database.execute("SELECT receipt FROM audit_partial_receipts").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
