"""Lossless workbook delivery and independent choices. No model quality assertions."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.contracts import PlanError, canonical
from getittaxed.guided_planning import compact_workbook, complete_layout, unpack_workbook
from getittaxed.planning import (
    INVENTORY_SCHEMA, SECURITY, PlanningContractIncompatible, TemplatePlanner, inventory_inputs,
)
from getittaxed.prompt_encoding import prompt_json
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template

if __package__:
    from .test_guided_planning import INVENTORY, LimitedModel, inspections
else:
    from test_guided_planning import INVENTORY, LimitedModel, inspections


class GuidedEvidence(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        params = inspections(root)
        self.template = inspect_template(params["template_path"])
        self.inventory = index_sources(params["source_path"], root / "cache")
        self.gateway = LimitedModel()
        self.run = root / "run"
        self.run.mkdir()
        self.planner = TemplatePlanner(self.gateway, self.run)
        self.planner._prepare(self.template, self.inventory)
        self.data = next(inventory_inputs(self.planner.documents))
        self.pages = self.data["workbook"]
        self.form = complete_layout(self.template, self.pages).inventory()

    def test_entire_original_reaches_both_inventories_source_and_reviews(self):
        self.planner.build(self.template, self.inventory)
        guided = []
        for role, body, _ in self.gateway.calls:
            if "decision_context" not in body:
                self.assertEqual(body["input"]["workbook"], self.pages)
                continue
            guided.append(role)
            context = body["decision_context"]
            data = body.get("input") or body["requirements_and_evidence"]
            pages = data.get("workbook") or context["original_workbook"]
            wire = prompt_json(pages)
            self.assertLess(len(wire.encode()), len(prompt_json(self.pages).encode()))
            self.assertEqual(canonical(unpack_workbook(json.loads(wire))), canonical(self.pages))
        self.assertEqual(guided, ["planner", "verifier", "verifier", "planner", "verifier"])

    def test_adjacent_original_cells_preserve_wording_and_do_not_supply_decisions(self):
        evidence = self.form.evidence
        pairs = {s["label_cell"]: s["value_cell"] for s in evidence["settings"]}
        self.assertEqual(pairs["Control!D14"], "Control!E14")
        locations = evidence["locations"]
        self.assertEqual(locations["output_3"], {
            "sheet": "Totals", "label": "Mean hours", "label_cell": "E17",
            "location": "F17", "formula": "=F10/F14",
        })
        self.assertEqual(locations["output_5"], {
            "sheet": "Visits", "label_cell": "G5", "label": "Inspections where Delay >= 17",
            "location": "G7", "heading_cells": ["G6", "H6", "I6"], "headings": ["Hours", "Delay", "Ticket"],
        })
        for key, row in locations.items():
            self.assertNotIn("metric", row)
            self.assertEqual(self.form.schema["properties"][key], self.form.schema["properties"]["output_1"])
            self.assertIn("uncertain", self.form.schema["properties"][key]["enum"])

    def test_modified_handle_value_and_shared_style_fail_original_page_check(self):
        for field in ("ref_id", "cell.value", "cell.number_format"):
            with self.subTest(field=field):
                delivery = copy.deepcopy(self.form.delivery(self.data))
                table = next(e for e in delivery["workbook"][0]["entries"] if "rows" in e)
                if field in table["fields"]:
                    table["rows"][0][table["fields"].index(field)] = "altered"
                else:
                    table["shared"][field] = "altered"
                with self.assertRaisesRegex(PlanError, "differs from"):
                    self.planner._expand_decisions(self.form, INVENTORY, delivery, INVENTORY_SCHEMA)

    def test_lossy_encoder_is_rejected_and_native_tables_keep_general_protocol(self):
        self.assertIsNone(complete_layout(self.template, compact_workbook(self.pages)))
        with patch("getittaxed.guided_planning.compact_sheet_records", return_value=[]):
            with self.assertRaisesRegex(PlanError, "did not reproduce"):
                compact_workbook(self.pages)
        self.assertFalse(self.gateway.calls)

    def test_all_alternatives_use_one_common_location_index_and_a_separate_decoder(self):
        comparison = self.form.comparison(
            SECURITY, {"input": self.form.delivery(self.data), "attempt": 4},
            [{"attempt": 3, "stage": "expansion", "fields": ["output_1"]}])
        context = comparison.body["decision_context"]
        self.assertEqual(context["alternatives"], self.form.options(self.data))
        for letter, assignment in context["alternatives"].items():
            self.assertEqual(set(assignment), set(context["locations"]))
            self.assertIsNot(assignment, comparison.options[letter])
        self.assertEqual(prompt_json(context).count("=F10/F14"), 1)
        self.assertIn("uncertain", comparison.schema["properties"]["interpretation"]["enum"])

    def test_different_record_contract_cannot_reuse_completed_inventory(self):
        self.planner.build(self.template, self.inventory)
        calls = len(self.gateway.calls)
        with patch("getittaxed.guided_planning.RECORDS", "changed representation"):
            with self.assertRaises(PlanningContractIncompatible):
                TemplatePlanner(self.gateway, self.run).build(self.template, self.inventory)
        self.assertEqual(len(self.gateway.calls), calls)
