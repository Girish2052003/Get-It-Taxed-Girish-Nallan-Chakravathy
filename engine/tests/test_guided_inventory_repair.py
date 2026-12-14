"""Verify physical evidence and independent choices. No model quality is inferred."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.guided_planning import DecisionConflict, OUTPUT_ACTIONS, complete_layout
from getittaxed.planning import REVIEW_SCHEMA, SECURITY, inventory_inputs
from getittaxed.planning_context import PlanningDocuments, wire_size
from getittaxed.workbooks import inspect_template

if __package__:
    from .test_guided_planning import INVENTORY, LimitedModel, inspections
else:
    from test_guided_planning import INVENTORY, LimitedModel, inspections


class InventoryRepair(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.template = inspect_template(inspections(Path(directory.name))["template_path"])
        self.gateway = LimitedModel()
        self.prepare()

    def prepare(self):
        data = next(inventory_inputs(PlanningDocuments(self.template, {})))
        self.form = complete_layout(self.template, data["workbook"]).inventory()
        self.original = data
        self.data = self.form.delivery(data)

    def repair(self, data):
        return self.form.comparison(SECURITY, {"input": data, "attempt": 4},
                                    [{"attempt": 3, "stage": "expansion", "fields": ["output_1", "output_3"]}])

    def test_equal_wording_different_destination_and_no_answer_supplied(self):
        for formula in (True, False):
            with self.subTest(formula=formula):
                if not formula:
                    cell = next(c for c in self.template["sheets"][0]["cells"] if c["address"] == "F17")
                    cell.update(formula=None, value=None)
                    self.prepare()
                self.form.request(self.gateway, "planner", SECURITY, {"input": self.data, "attempt": 2})
                _, body, schema = self.gateway.calls[-1]
                locations = body["decision_context"]["locations"]
                self.assertEqual(locations["output_3"]["label"], "Mean hours")
                self.assertEqual(locations["output_3"]["destination_contents"], "formula" if formula else "blank")
                self.assertEqual(locations["output_5"]["destination_contents"], "blank below headings")
                self.assertEqual(schema, self.form.schema)
                self.assertEqual(body["input"], self.data)
                self.assertTrue(all(not {"metric", "actions"} & row.keys() for row in locations.values()))
                accepted = dict(INVENTORY, output_3="expression" if formula else "average")
                self.form.expand(accepted)
                with self.assertRaises(DecisionConflict):
                    self.form.expand(dict(INVENTORY, output_3="average" if formula else "expression"))

    def test_each_location_shows_every_action_for_its_own_pass_only(self):
        original = copy.deepcopy(self.form.evidence)
        for data in (self.data, dict(self.data, inventory_origin="blind_verifier")):
            comparison = self.repair(data)
            context = comparison.body["decision_context"]
            options = self.form.options(data)
            self.assertEqual(context["alternatives"], options)
            self.assertEqual(comparison.body["input"], data)
            self.assertNotIn("proposal", comparison.body)
            self.assertNotIn("previous_failure", comparison.body)
            for key, row in context["locations"].items():
                self.assertEqual(row["actions"], {letter: OUTPUT_ACTIONS[roles[key]] for letter, roles in options.items()})
                self.assertEqual(list(row["actions"]), list(options))
                self.assertTrue(all(row[k] == v for k, v in original["locations"][key].items()))
            fields = {q: next(word for word, value in choices.items() if value == INVENTORY[k])
                      for q, (k, choices) in comparison.fields.items()}
            for choice in (*options, "uncertain"):
                with patch.object(self.gateway, "request_json", return_value=dict(fields, interpretation=choice)):
                    if choice == "uncertain" or any(INVENTORY[k] != v for k, v in options[choice].items()):
                        with self.assertRaises(DecisionConflict):
                            self.form.expand(comparison.request(self.gateway, "planner"))
                    else:
                        self.assertEqual(comparison.request(self.gateway, "planner"), INVENTORY)
        self.assertEqual(self.form.evidence, original)
        self.form.request(self.gateway, "verifier", SECURITY, {"requirements_and_evidence": self.data},
                          proposal=self.form.expand(INVENTORY), review_schema=REVIEW_SCHEMA)
        review = self.gateway.calls[-1][1]
        self.assertEqual(review["proposal"], self.form.expand(INVENTORY))
        self.assertNotIn("alternatives", review["decision_context"])
        self.assertTrue(all("actions" not in row for row in review["decision_context"]["locations"].values()))

    def test_bounded_fallback_and_repair_contract(self):
        enhanced = self.repair(self.data)
        contract = self.form.contract(self.original)
        with patch("getittaxed.guided_planning.LOCATION_PROMPT", "different wording"):
            self.assertNotEqual(contract, self.form.contract(self.original))
        size = len(enhanced.prompt.encode()) + wire_size(enhanced.body) + wire_size(enhanced.schema) + 70
        with patch("getittaxed.guided_planning.REQUEST_BYTES", size - 1):
            compact = self.repair(self.data)
        self.assertEqual(compact.options, enhanced.options)
        self.assertEqual(compact.body["input"], self.data)
        self.assertEqual(compact.body["decision_context"]["locations"], self.form.evidence["locations"])
        self.assertEqual(compact.schema, enhanced.schema)
