"""A business identifier that resembles a total must not remove physical records."""
import copy
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from getittaxed import execution, sources
from engine.tests.source_layout_fixture import source_header


class TotalNamedDetailTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()
        self.template = self.root / "template.xlsx"
        self.statement = (
            "Sum every transaction Amount with a Customer identifier, including "
            "transactions for the customer named Total."
        )
        book = Workbook()
        book.active.title = "Audit"
        book.active["A1"] = self.statement
        self.layout = "The export begins with its title and column headings; exclude only those exactly bound structural rows."
        book.active["A2"] = self.layout
        book.save(self.template)
        self.reference = {"sheet": "Audit", "cell": "A1", "text": self.statement}
        self.header_ref = {"sheet": "Audit", "cell": "A2", "text": self.layout}
        self.captions = ["Customer", "Amount"]

    def capture(self, value=10):
        book = Workbook()
        sheet = book.active
        sheet.title = "Customer transactions"
        sheet.append(["Customer transactions"])
        sheet.merge_cells("A1:B1")
        sheet.append(["Customer", "Amount"])
        sheet.append(["Alice", 10])
        sheet.append(["Total", value])
        book.save(self.incoming / "transactions.xlsx")
        inventory = sources.index_sources(self.incoming, self.root / "cache")
        self.assertEqual([], inventory["errors"])
        self.table = inventory["tables"][0]
        self.context = {"inventory": inventory, "scope": {}, "template_path": str(self.template)}
        return inventory

    def task(self, relation=False, rule=None):
        operation = {"aggregate": "sum", "field": "Amount"}
        if relation:
            operation["relation"] = {"type": "source", "table_id": self.table["id"],
                "header": source_header(self.captions, self.header_ref, row=2,
                    preamble=[{"row": 1, "mode": "header", "cells": [{"column": 1, "value": "Customer transactions"}]}])}
            if rule is not None:
                operation["relation"]["detail_key"] = rule
        else:
            operation["table_id"] = self.table["id"]
        return {"id": "sum", "sheet": "Audit", "target": "B1", "kind": "aggregate",
                "depends_on": [], "requirement_refs": [self.reference, self.header_ref], "operation": operation}

    def rule(self):
        return {"fields": ["Customer"], "exclude_roles": [],
                "include_roles": ["ambiguous_summary"], "requirement": self.reference}

    def test_numeric_coincidence_cannot_silently_exclude_named_customer(self):
        inventory = self.capture()
        rows = list(sources.iter_records(inventory, self.table["id"]))
        self.assertEqual([1, 2, 3, 4], [row["row"] for row in rows])
        self.assertEqual("ambiguous_summary", rows[-1]["evidence"]["row_role"])
        for relational in (False, True):
            with self.subTest(relational=relational):
                result = execution.execute_task(self.task(relational), self.context)
                self.assertEqual("unresolved", result["status"], result)
                self.assertEqual("ambiguous", result["category"])

    def test_explicit_cited_positive_identifier_includes_named_customer(self):
        self.capture()
        task = self.task(True, self.rule())
        result = execution.execute_task(task, self.context)
        self.assertEqual("computed", result["status"], result)
        self.assertEqual("20", result["value"])
        self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
        selected = result["evidence"]["selected_rows"]
        self.assertEqual(2, len(selected))
        forged = copy.deepcopy(result)
        forged["evidence"]["selected_rows"] = selected[:1]
        self.assertFalse(execution.verify_task(task, forged, self.context)["passed"])

    def test_calculated_named_detail_remains_unavailable_instead_of_disappearing(self):
        inventory = self.capture("=SUM(B3)")
        rows = list(sources.iter_records(inventory, self.table["id"]))
        self.assertEqual([1, 2, 3, 4], [row["row"] for row in rows])
        self.assertEqual("=SUM(B3)", rows[-1]["evidence"]["unavailable_cells"]["B4"])
        task = self.task(True, self.rule())
        result = execution.execute_task(task, self.context)
        self.assertEqual("unresolved", result["status"], result)
        self.assertEqual("unsupported", result["category"])

    def test_exclusion_only_rule_cannot_authorize_inclusion(self):
        self.capture()
        rule = {"fields": ["Customer"], "exclude_roles": ["ambiguous_summary"],
                "requirement": self.reference}
        result = execution.execute_task(self.task(True, rule), self.context)
        self.assertEqual("unresolved", result["status"], result)
        self.assertEqual("ambiguous", result["category"])

    def test_header_preamble_and_merged_customer_records_are_not_lost(self):
        cases = (
            ("header", ["Customer", "Category"], "ambiguous_header"),
            ("preamble", ["Customer transactions"], "ambiguous_section"),
            ("merged", ["Merged customer"], "ambiguous_section"),
        )
        for kind, last, expected_role in cases:
            with self.subTest(kind=kind):
                instruction = (
                    f"Count every Customer record, including the customer named {last[0]}, "
                    "including a blank Category or merged Customer cell."
                )
                master = Workbook()
                master.active.title = "Audit"
                master.active["A1"] = instruction
                master.active["A2"] = self.layout
                master.save(self.template)
                self.reference = {"sheet": "Audit", "cell": "A1", "text": instruction}
                book = Workbook()
                sheet = book.active
                sheet.append(["Customer transactions"])
                sheet.merge_cells("A1:B1")
                sheet.append(["Customer", "Category"])
                self.captions = ["Customer", "Category"]
                sheet.append(["Alice", "Ordinary"])
                sheet.append(last)
                if kind == "merged":
                    sheet.merge_cells("A4:B4")
                book.save(self.incoming / "transactions.xlsx")
                inventory = sources.index_sources(self.incoming, self.root / "cache")
                self.table = inventory["tables"][0]
                self.context = {"inventory": inventory, "scope": {}, "template_path": str(self.template)}
                rows = list(sources.iter_records(inventory, self.table["id"]))
                self.assertEqual([1, 2, 3, 4], [row["row"] for row in rows])
                self.assertEqual(expected_role, rows[-1]["evidence"]["row_role"])
                for relational in (False, True):
                    task = self.task(relational)
                    task["operation"].update(aggregate="count")
                    task["operation"].pop("field")
                    self.assertEqual("unresolved", execution.execute_task(task, self.context)["status"])
                rule = self.rule()
                rule["include_roles"] = [expected_role]
                task = self.task(True, rule)
                task["operation"].update(aggregate="count")
                task["operation"].pop("field")
                result = execution.execute_task(task, self.context)
                self.assertEqual("computed", result["status"], result)
                self.assertEqual("2", result["value"])
                self.assertTrue(execution.verify_task(task, result, self.context)["passed"])


if __name__ == "__main__":
    unittest.main()
