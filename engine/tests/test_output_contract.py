"""Reconcile independently requested table projections and grouped measures."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from getittaxed.config import atomic_json
from getittaxed.contracts import PlanError
from getittaxed.execution import execute_task, verify_task
from getittaxed.planning import TemplatePlanner
from getittaxed.requirements import make_manifest, requirement_gate_issues, validate_requirement_mapping
from getittaxed.sources import index_sources
from getittaxed.updates import sha256_file
from getittaxed.workbooks import inspect_template
from getittaxed.workers import _check_effective


class OutputContract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        sources = self.root / "source"
        sources.mkdir()
        (sources / "rows.json").write_text(json.dumps([
            {"Location": "North", "Units": "2", "Net": "5.50"},
            {"Location": "North", "Units": "3", "Net": "7.25"},
            {"Location": "South", "Units": "1", "Net": "9.00"}]))
        self.catalog = index_sources(sources, self.root / "cache")
        book = Workbook()
        sheet = book.active
        sheet.title = "Totals"
        sheet["A1"] = "Group by Region. Publish record count and sum of Net for each region."
        sheet.append(["Region", "Entries", "Gross"])
        self.path = self.root / "template.xlsx"
        book.save(self.path)
        book.close()
        self.template = inspect_template(self.path)
        self.req = {
            "sheet": "Totals",
            "target": "A3",
            "metric": "table",
            "description": "Group records and report count and total.",
            "refs": [{"sheet": "Totals", "cell": "A1"}],
            "output_columns": [
                {"heading": heading, "role": role, "refs": [{"sheet": "Totals", "cell": cell}]}
                for heading, role, cell in (
                    ("Region", "group", "A2"),
                    ("Entries", "count", "B2"),
                    ("Gross", "sum", "C2"),
                )
            ],
        }
        self.manifest = make_manifest(self.template, [self.req])
        self.original = {
            "id": "Totals!A3",
            "target": "A3",
            "sheet": "Totals",
            "kind": "aggregate",
            "depends_on": [],
            "requirement_refs": self.manifest["requirements"][0]["refs"],
            "operation": {
                "type": "aggregate",
                "include_headers": False,
                "group_by": ["Region"],
                "relation": {
                    "type": "source",
                    "table_id": self.catalog["tables"][0]["id"],
                    "fields": {"Region": "Location", "Amount": "Units"},
                },
                "measures": [
                    {"heading": "Entries", "aggregate": "count"},
                    {"heading": "Gross", "aggregate": "sum", "field": "Amount"},
                ],
            },
        }
        self.cell = {
            "sheet": "Totals",
            "cell": "A3",
            "kind": "output",
            "task_id": "Totals!A3",
            "reason": "Grouped count and sum.",
        }
        self.plan = {
            "version": 1,
            "template_sha256": self.template["sha256"],
            "tasks": [self.original],
            "cells": [self.cell],
            "issues": [],
            "scope": {},
            "requirement_manifest": self.manifest,
        }
        policy = self.root / "policy.json"
        atomic_json(policy, {"plan": self.plan, "template": self.template})
        self.context = {
            "template_path": str(self.path),
            "publication_policy": {"path": str(policy), "sha256": sha256_file(policy)},
            "scope": {},
            "inventory": self.catalog,
            "upstream": {},
        }

    def shortened(self):
        operation = copy.deepcopy(self.original["operation"])
        operation.pop("measures")
        operation.update(aggregate="count", heading="Entries")
        return operation

    def test_initial_shortened_plan_repaired_against_blind_inventory_before_execution(self):
        class Gateway:
            def __init__(gateway):
                gateway.proposed = []

            def request_json(gateway, role, system, body, schema):
                if "proposal" in body:
                    return {"accepted": True, "issues": []}
                data = body["input"]
                if data["phase"] == "inventory":
                    return {"scope": {}, "requirements": [self.req], "issues": []}
                task = copy.deepcopy(self.original)
                gateway.proposed.append(body)
                if len(gateway.proposed) == 1:
                    task["operation"] = self.shortened()
                else:
                    task["operation"]["relation"]["fields"]["Amount"] = "Net"
                return {"cells": [self.cell], "tasks": [task], "issues": []}

        gateway = Gateway()
        result = TemplatePlanner(gateway, self.root).build(self.template, self.catalog)
        self.assertEqual(len(gateway.proposed), 2)
        self.assertIn("Gross", gateway.proposed[1]["previous_failure"])
        task = result["tasks"][0]
        computed = execute_task(task, self.context)
        self.assertEqual(computed["value"], [["North", "2", "12.75"], ["South", "1", "9"]])
        self.assertTrue(verify_task(task, computed, self.context)["passed"])

    def test_repair_cannot_shorten_reorder_relabel_or_replace_measures(self):
        invalids = [self.shortened()]
        for mutation in ("reverse", "heading", "sum_to_count", "group_to_value"):
            wrong = copy.deepcopy(self.original["operation"])
            if mutation == "reverse":
                wrong["measures"].reverse()
            elif mutation == "heading":
                wrong["measures"][1]["heading"] = "Amount"
            elif mutation == "sum_to_count":
                wrong["measures"][1]["aggregate"] = "count"
            else:
                wrong["group_by"] = ["Amount"]
            invalids.append(wrong)
        for op in invalids:
            with self.subTest(op=op):
                with self.assertRaisesRegex(PlanError, "output columns"):
                    _check_effective(self.original, op, self.context, self.template)
                effective = {**self.original, "operation": op}
                self.assertTrue(requirement_gate_issues({**self.plan, "tasks": [effective]}, self.template))
        corrected = copy.deepcopy(self.original["operation"])
        corrected["relation"]["fields"]["Amount"] = "Net"
        effective = _check_effective(self.original, corrected, self.context, self.template)
        result = execute_task(effective, self.context)
        self.assertEqual(result["value"], [["North", "2", "12.75"], ["South", "1", "9"]])
        self.assertTrue(verify_task(effective, result, self.context)["passed"])

    def test_plain_table_cannot_drop_a_projected_column(self):
        required = copy.deepcopy(self.req)
        required["output_columns"] = [
            {**column, "role": "value"}
            for column in required["output_columns"]
            if column["heading"] in ("Region", "Gross")
        ]
        manifest = make_manifest(self.template, [required])
        task = {
            **self.original,
            "kind": "table",
            "requirement_refs": manifest["requirements"][0]["refs"],
            "operation": {
                "type": "table",
                "include_headers": False,
                "table_id": self.catalog["tables"][0]["id"],
                # The original Gross heading is in C, with Entries left intact in B.
                "column_offsets": [0, 2],
                "columns": [
                    {"heading": "Region", "field": "Location"},
                    {"heading": "Gross", "field": "Net", "value_type": "decimal"},
                ],
            },
        }
        plan = {**self.plan, "requirement_manifest": manifest, "tasks": [task]}
        validate_requirement_mapping(plan, manifest, self.template)
        wrong = copy.deepcopy(task)
        wrong["operation"]["columns"].pop()
        self.assertTrue(requirement_gate_issues({**plan, "tasks": [wrong]}, self.template))
        with self.assertRaisesRegex(PlanError, "output columns"):
            _check_effective(task, wrong["operation"], self.context, self.template)

    def test_ungrounded_or_unknown_layout_cannot_certify_arbitrary_table(self):
        raw = copy.deepcopy(self.req)
        raw["output_columns"][2]["heading"] = "Other total"
        with self.assertRaisesRegex(PlanError, "cited original wording"):
            make_manifest(self.template, [raw])
        raw.pop("output_columns")
        with self.assertRaisesRegex(PlanError, "output_columns"):
            make_manifest(self.template, [raw])
        raw["columns_unresolved"] = "The requested table shape is ambiguous."
        manifest = make_manifest(self.template, [raw])
        with self.assertRaisesRegex(PlanError, "Required output columns"):
            validate_requirement_mapping(self.plan, manifest, self.template)
        raw.pop("columns_unresolved")
        raw["metric"] = "output"
        generic = make_manifest(self.template, [raw])
        with self.assertRaises(PlanError):
            validate_requirement_mapping(self.plan, generic, self.template)
