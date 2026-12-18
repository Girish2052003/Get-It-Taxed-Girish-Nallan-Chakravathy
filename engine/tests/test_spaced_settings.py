"""A blank spacer in a settings block cannot widen a saved financial result."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter

from getittaxed import execution, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.deterministic.template_semantics import _setting_columns
from scripts import universal_acceptance as protocol


def row_plan(data, _case):
    """Loopback fixture proposes only operations. Values come from the engine."""
    if "proposal" in data:
        return {"accepted": True, "issues": []}
    document = data["input"]
    if document["phase"] == "inventory":
        refs = {(page["name"], item["cell"]["address"]): {"ref_id": item["ref_id"]}
                for page in document["workbook"] for item in page["entries"] if "cell" in item}
        requirements = []
        for row in ("2", "3"):
            labels = [("Lines", key) for key in ["B1", "A1", "A" + row]]
            if row == "2":
                labels.append(("Lines", "B2"))
            labels.extend([("Options", "D6"), ("Options", "G6")])
            requirements.append({"sheet": "Lines", "target": "B" + row, "metric": "sum",
                                 "description": "Sum Amount for this Ref and the selected Region.",
                                 "refs": [refs[label] for label in labels]})
        return {"scope": {}, "issues": [], "requirements": requirements}
    source = next(t for t in document["sources"]["family_index"]["entries"] if "Amount" in t["columns"])
    tasks, cells = [], []
    for req in document["requirements"]:
        sheet, target = req["sheet"], req["target"]
        key = sheet + "!" + target
        operation = {"type": "aggregate", "field": "Amount", "aggregate": "sum",
                     "relation": {"type": "source", "table_id": source["table_id"], "scope_fields": {},
                                  "fields": {n: n for n in ("Ref", "Amount", "Region")}},
                     "filters": [{"field": "Ref", "op": "eq", "value_type": "exact",
                                  "value": {"B2": "007", "B3": "7"}[target]},
                                 {"field": "Region", "op": "eq", "value_type": "exact", "value": "West"}]}
        tasks.append({"id": key, "sheet": sheet, "target": target, "kind": "aggregate", "depends_on": [],
                      "requirement_refs": req["refs"], "operation": operation})
        cells.append({"sheet": sheet, "cell": target, "kind": "output", "task_id": key,
                      "reason": "The original row selects this key."})
    return {"tasks": tasks, "cells": cells, "issues": []}


def grid_plan(data, _case):
    """Propose a raw detail and a grouped report using the same current filter."""
    if "proposal" in data:
        return {"accepted": True, "issues": []}
    document = data["input"]
    labels = {"Lines": "Sum of Amount", "Entries": "Amount"}
    if document["phase"] == "inventory":
        refs = {(page["name"], item["cell"]["address"]): {"ref_id": item["ref_id"]}
                for page in document["workbook"] for item in page["entries"] if "cell" in item}
        requirements = []
        for sheet, heading in labels.items():
            settings = [refs["Options", "D6"], refs["Options", "G6"]]
            columns = [{"heading": title, "role": "value", "refs": [refs[sheet, address]], "column_offset": offset}
                       for title, address, offset in (("Ref", "A1", 0), (heading, "C1", 2))]
            requirements.append({"sheet": sheet, "target": "A2", "metric": "table",
                                 "description": "Use the selected Region.", "output_columns": columns,
                                 "refs": [refs[sheet, "A1"], refs[sheet, "C1"], *settings]})
        return {"scope": {}, "issues": [], "requirements": requirements}
    source = next(t for t in document["sources"]["family_index"]["entries"] if "Amount" in t["columns"])
    tasks, cells = [], []
    for req in document["requirements"]:
        sheet, target = req["sheet"], req["target"]
        key, heading = sheet + "!" + target, labels[sheet]
        relation = {"type": "source", "table_id": source["table_id"], "scope_fields": {},
                    "fields": {n: n for n in ("Ref", "Amount", "Region")}}
        selection = [{"field": "Region", "op": "eq", "value_type": "exact", "value": "West"}]
        columns = [{"heading": name, "field": name} for name in ("Ref", heading)]
        if sheet == "Lines":
            relation = {"type": "group", "input": relation, "group_by": ["Ref"], "filters": selection,
                        "measures": [{"heading": heading, "aggregate": "sum", "field": "Amount"}],
                        "partial_measure_contract": 1}
            columns[1]["value_type"] = "decimal"
            selection = []
        operation = {"type": "table", "relation": relation, "columns": columns, "filters": selection,
                     "column_offsets": [0, 2], "include_headers": False, "partial_output_contract": 1}
        tasks.append({"id": key, "sheet": sheet, "target": target, "kind": "table", "depends_on": [],
                      "requirement_refs": req["refs"], "operation": operation})
        cells.append({"sheet": sheet, "cell": target, "kind": "output", "task_id": key,
                      "reason": "Start under the current headings."})
    return {"tasks": tasks, "cells": cells, "issues": []}


class SpacedSettings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "design.xlsx"
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "ledger.json").write_text(json.dumps([
            {"Ref": "007", "Region": "East", "Amount": "5"},
            {"Ref": "007", "Region": "West", "Amount": "3.50"},
            {"Ref": "007", "Region": "West", "Amount": "3.50"},
            {"Ref": "7", "Region": "West", "Amount": "-1.25"},
        ]))
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.lines = self.book.active
        self.lines.title = "Lines"
        self.lines.append(["Ref", "Sum of Amount"])
        self.lines.append(["007", "?"])
        self.lines.append(["7", None])
        self.options = self.book.create_sheet("Options")
        self.options["D5"], self.options["G5"] = "Setting", "Value"
        self.options["D6"], self.options["G6"] = "Region", "West"
        self.options["E6"].fill = PatternFill("solid", fgColor="E4EEFF")
        self.sequence = 0

    def plan(self):
        self.book.save(self.path)
        self.sequence += 1
        template = workbooks.inspect_template(self.path)
        inventory = sources.index_sources(self.source, self.root / "catalog")
        plan = DeterministicPlanner(self.root / f"plan-{self.sequence}").build(template, inventory)
        self.context = dict(template_path=str(self.path), scope=plan["scope"], inventory=inventory,
                            cell_input_policy=execution.build_cell_input_policy(plan, template))
        return {t["target"]: t for t in plan["tasks"] if t["sheet"] == "Lines"}

    def test_every_excel_spacing_and_competing_value_header(self):
        # Exhaust the legal separations with the physical key at column A.
        # This bounds the header resolver only, not the whole workbook.
        for value_col in range(2, 16385):
            labels = {value_col: "value", 1: "setting"}
            self.assertEqual([(1, value_col)], list(_setting_columns(labels)))
            if value_col > 2:
                labels[2] = "values"
                self.assertEqual([(1, None)], list(_setting_columns(labels)))

    def test_spaced_key_value_headings_still_form_an_empty_report(self):
        self.book.remove(self.options)
        self.lines.delete_rows(1, 3)
        self.lines.append(["Key", None, "Value"])
        (self.source / "ledger.json").write_text(json.dumps([{"Key": "007", "Value": "10"}]))
        task = self.plan()["A2"]
        result = execution.execute_task(task, self.context)
        self.assertEqual([("A2", "007"), ("C2", "10")], [(w["cell"], w["value"]) for w in result["writes"]])
        self.assertTrue(execution.verify_task(task, result, self.context)["passed"])

    def test_exact_value_column_with_empty_spacers(self):
        for column in (5, 6, 7, 42):
            with self.subTest(column=column):
                self.options["G5"], self.options["G6"] = None, None
                self.options.cell(5, column).value = "Value"
                self.options.cell(6, column).value = "West"
                task = self.plan()["B2"]
                result = execution.execute_task(task, self.context)
                self.assertEqual("7", result.get("value"), result)
                self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
                self.assertEqual(["D6", get_column_letter(column) + "6"],
                                 [ref["cell"] for ref in task["requirement_refs"] if ref["sheet"] == "Options"])
                self.options.cell(5, column).value = None
                self.options.cell(6, column).value = None

    def test_model_cannot_remove_the_setting_and_reuse_a_wider_total(self):
        self.options["D6"] = "Unrelated"
        wider = self.plan()["B2"]
        old = execution.execute_task(wider, self.context)
        self.assertEqual("12", old["value"])
        self.options["D6"] = "Region"
        task = self.plan()["B2"]
        proposed = deepcopy(task)
        proposed["operation"] = wider["operation"]
        for unsafe in (wider, proposed):
            unsafe.pop("deterministic", None)
            self.assertFalse(execution.execute_task(unsafe, self.context)["writes"])
            self.assertFalse(execution.verify_task(unsafe, old, self.context)["passed"])

    def test_misalignment_or_uncertain_labels_never_widen_the_total(self):
        for address, value in (("G6", None), ("E6", "East"), ("G6", "=1+2"), ("F5", "Value"),
                               ("D5", "Field"), ("D5", "Filter")):
            with self.subTest(address=address, value=value):
                original = self.options[address].value
                self.options[address] = value
                task = self.plan()["B2"]
                self.assertEqual("unresolved", task["kind"])
                self.assertFalse(execution.execute_task(task, self.context)["writes"])
                self.options[address] = original

    def test_company_control_uses_declared_column_and_rejects_stray_values(self):
        path = self.source / "ledger.json"
        path.write_text(json.dumps([{**entry, "Company": entry["Region"]} for entry in json.loads(path.read_text())]))
        self.options["D6"] = "Company"
        task = self.plan()["B2"]
        self.assertEqual("West", self.context["scope"]["company"])
        self.assertEqual(["D6", "G6"], [r["cell"] for r in self.context["scope"]["metadata"]["requirement_refs"]])
        result = execution.execute_task(task, self.context)
        self.assertEqual("7", result.get("value"), result)
        self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
        self.options["F6"] = "East"
        task = self.plan()["B2"]
        self.assertEqual("scope_ambiguous", task["operation"]["category"])
        self.assertFalse(execution.execute_task(task, self.context)["writes"])

    def test_unheaded_pairs_in_larger_block_are_not_unfiltered_permission(self):
        self.options["D5"], self.options["G5"] = "Priority", "Normal"
        task = self.plan()["B2"]
        self.assertEqual("unresolved", task["kind"])
        self.assertFalse(execution.execute_task(task, self.context)["writes"])

    def test_implicit_empty_report_preserves_the_external_selection(self):
        self.lines.delete_rows(2, 2)
        task = self.plan()["A2"]
        result = execution.execute_task(task, self.context)
        self.assertEqual([["007", "7"], ["7", "-1.25"]], result.get("value"), result)
        self.assertTrue(execution.verify_task(task, result, self.context)["passed"])

    def test_blank_grid_rejects_filter_and_population_changes_without_compiler_metadata(self):
        self.lines.delete_rows(2, 2)
        for label in ("Amount", "Sum of Amount"):
            self.lines["B1"] = label
            self.options["D6"] = "Unrelated"
            wider = self.plan()["A2"]
            wider.pop("deterministic")
            unfiltered = execution.execute_task(wider, self.context)
            self.assertEqual("computed", unfiltered["status"])
            self.options["D6"] = "Region"
            task = self.plan()["A2"]
            task.pop("deterministic")
            valid = execution.execute_task(task, self.context)
            self.assertTrue(execution.verify_task(task, valid, self.context)["passed"], valid)
            self.assertFalse(execution.execute_task(wider, self.context)["writes"])
            self.assertFalse(execution.verify_task(wider, unfiltered, self.context)["passed"])
            for change in ("drop", "uncite", "reverse", "wrong", "rebind", "source", "scope",
                           "coordinates", "deduplicate", "reduce", "scalar", "new_target"):
                forged = deepcopy(task)
                op = forged["operation"]
                group = op["relation"] if label != "Amount" else None
                node = group["input"] if group else op["relation"]
                selection = group if group else op
                if change == "drop":
                    selection["filters"] = []
                    forged["requirement_refs"] = []
                    del node["fields"]["Region"]
                elif change == "uncite":
                    forged["requirement_refs"] = forged["requirement_refs"][:2]
                elif change == "reverse":
                    selection["filters"][0]["op"] = "ne"
                elif change == "wrong":
                    selection["filters"][0]["value"] = "East"
                elif change == "rebind":
                    node["fields"]["Region"] = "Ref"
                elif change == "source":
                    node["table_id"] = "other"
                elif change == "scope":
                    node["scope_fields"]["branch"] = "Region"
                elif change == "coordinates":
                    op["column_offsets"] = [0, 2]
                elif change == "deduplicate":
                    selection["deduplicate"] = True
                elif change == "reduce":
                    if group:
                        group["measures"][0]["aggregate"] = "max"
                    else:
                        op["columns"][0]["value_type"] = "decimal"
                elif change == "scalar":
                    forged.update(kind="aggregate", operation={"type": "aggregate", "relation": node,
                                                               "aggregate": "sum", "field": "Amount"})
                else:
                    forged["target"] = "A3"
                with self.subTest(label=label, change=change):
                    self.assertFalse(execution.execute_task(forged, self.context)["writes"])
                    self.assertFalse(execution.verify_task(forged, valid, self.context)["passed"])
            missing = {key: value for key, value in self.context.items() if key != "template_path"}
            self.assertFalse(execution.execute_task(task, missing)["writes"])
            self.assertFalse(execution.verify_task(task, valid, missing)["passed"])
            self.context["cell_input_policy"]["static_cells"].remove("options!G6")
            self.assertFalse(execution.verify_task(task, valid, self.context)["passed"])

    def test_blank_grid_rejects_competing_controls_and_source_populations(self):
        self.lines.delete_rows(2, 2)
        for address, value in (("G6", "=1+2"), ("F6", "East"), ("D5", "Field"),
                               ("G6", "East, West"), ("D7", "Region = West")):
            with self.subTest(address=address, value=value):
                original = self.options[address].value
                self.options[address] = value
                self.assertEqual("unresolved", self.plan()["A2"]["kind"])
                self.options[address] = original
        self.options["D7"], self.options["G7"] = "Ref", "007"
        self.assertEqual("unresolved", self.plan()["A2"]["kind"])
        self.options["D7"], self.options["G7"] = None, None
        task = self.plan()["A2"]
        valid = execution.execute_task(task, self.context)
        (self.source / "another.json").write_text(json.dumps([{"Ref": "007", "Amount": "42"}]))
        self.assertEqual("unresolved", self.plan()["A2"]["kind"])
        self.assertFalse(execution.execute_task(task, self.context)["writes"])
        self.assertFalse(execution.verify_task(task, valid, self.context)["passed"])

    def test_saved_reports_in_all_three_modes(self):
        self.check_saved(row_plan, {"Lines": [("007", 7), ("7", -1.25)]}, 2)

    def test_saved_blank_grids_share_one_filter_in_all_three_modes(self):
        self.lines.delete_rows(2, 2)
        self.lines["C1"], self.lines["B1"] = self.lines["B1"].value, None
        self.book.create_sheet("Entries").append(["Ref", None, "Amount"])
        self.check_saved(grid_plan, {"Lines": [("007", None, 7), ("7", None, -1.25)],
                                     "Entries": [("007", None, "3.50"), ("007", None, "3.50"),
                                                 ("7", None, "-1.25")]}, 10)

    def check_saved(self, provider, expected, filled):
        self.book.save(self.path)
        before = self.path.read_bytes()
        with patch.object(protocol, "provider_answer", provider), protocol.local_provider({}) as (port, observed), \
                protocol.host(self.root / "state") as call:
            protocol.configure(call, port)
            for mode in ("deterministic", "hybrid", "agentic"):
                with self.subTest(mode=mode):
                    n = observed["requests"]
                    run = call("audit.start", template_path=str(self.path), source_path=str(self.source),
                               output_dir=str(self.root / mode), execution_mode=mode, guided_output=True)
                    deadline = time.monotonic() + 120
                    while (record := call("audit.status", run_id=run["run_id"]))["invocation_active"]:
                        if time.monotonic() > deadline:
                            call("audit.cancel", run_id=run["run_id"])
                            self.fail("Timed out waiting for the saved workbook")
                        time.sleep(.075)
                    self.assertFalse(observed["errors"])
                    self.assertEqual(mode == "agentic", observed["requests"] > n)
                    self.assertEqual("verified", record["status"], record["issues"])
                    self.assertEqual(filled, record["filled_cells"])
                    for path in [*record["reports"], record["result_workbook"]]:
                        report = load_workbook(path, data_only=True)
                        self.addCleanup(report.close)
                        for name, rows in expected.items():
                            self.assertEqual(rows, list(report[name].values)[1:])
                        self.assertEqual("West", report["Options"]["G6"].value)
                        self.assertIsNone(report["Options"]["E6"].value)
                        self.assertEqual("E4EEFF", report["Options"]["E6"].fill.fgColor.rgb[-6:])
                    self.assertEqual(before, self.path.read_bytes())
