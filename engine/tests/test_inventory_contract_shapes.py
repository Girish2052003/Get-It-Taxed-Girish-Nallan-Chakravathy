"""Constrained inventory answers must obey the existing local output contract."""

import copy
import json
import unittest

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning_schemas import INVENTORY_SCHEMA
from getittaxed.providers import ProviderError, ProviderGateway, _portable_schema, _validate_shape
from getittaxed.requirements import make_manifest


class InventoryContractShapes(unittest.TestCase):
    def setUp(self):
        self.sheet = "Changed schedule Ω"
        cells = [{"address": "A1", "value": "Requested current output"},
                 {"address": "B1", "value": "Item identifier"},
                 {"address": "C1", "value": "Current units"},
                 {"address": "D1", "value": "Current net amount"}]
        self.template = {"sheets": [{"name": self.sheet, "cells": cells}], "sha256": fingerprint(cells)}
        self.base = {"sheet": self.sheet, "target": "K19", "metric": "count",
                     "description": "Compute the currently requested result",
                     "refs": [{"sheet": self.sheet, "cell": "A1"}]}
        self.columns = [{"heading": text, "role": "value", "refs": [{"sheet": self.sheet, "cell": cell}]}
                        for cell, text in (("B1", "Item identifier"), ("C1", "Current units"), ("D1", "Current net amount"))]

    def proposal(self, requirement):
        return {"requirements": [requirement], "scope": {}, "issues": []}

    def rejects_shape(self, proposal):
        for schema in (INVENTORY_SCHEMA, _portable_schema(INVENTORY_SCHEMA)):
            with self.assertRaises(ProviderError):
                _validate_shape(proposal, schema)

    def test_actual_scalar_with_table_columns_failure_is_rejected_by_the_wire_contract(self):
        for metric in ("count", "sum", "min", "max", "average", "lookup", "expression", "observation", "output"):
            for layout in ({"output_columns": self.columns}, {"columns_unresolved": "The current layout is unclear"}):
                requirement = {**self.base, "metric": metric, **layout}
                with self.subTest(metric=metric, layout=next(iter(layout))):
                    with self.assertRaisesRegex(PlanError, "Only a tabular"):
                        make_manifest(self.template, [requirement])
                    self.rejects_shape(self.proposal(requirement))

    def test_a_table_requires_exactly_one_resolved_or_unresolved_layout(self):
        for layout in ({}, {"output_columns": self.columns, "columns_unresolved": "Uncertain"},
                       {"output_columns": []}, {"columns_unresolved": ""}):
            requirement = {**self.base, "metric": "table", **layout}
            with self.subTest(layout=layout):
                with self.assertRaises(PlanError):
                    make_manifest(self.template, [requirement])
                self.rejects_shape(self.proposal(requirement))

    def test_plain_rows_cannot_mix_grouping_keys_with_unaggregated_output_roles(self):
        columns = copy.deepcopy(self.columns)
        columns[0]["role"] = "group"
        requirement = {**self.base, "metric": "table", "output_columns": columns}
        with self.assertRaisesRegex(PlanError, "Grouped requirements"):
            make_manifest(self.template, [requirement])
        self.rejects_shape(self.proposal(requirement))

    def test_valid_scalar_plain_grouped_and_unresolved_tables_still_pass(self):
        grouped = copy.deepcopy(self.columns)
        for column, role in zip(grouped, ("group", "sum", "sum")):
            column["role"] = role
        # This test exercises wire shapes. Its resolved table fixtures must
        # also honor their exact current-template headings at B/C/D, rather
        # than relying on a relocation that contradicts those citations.
        requirements = [self.base, {**self.base, "target": "B19", "metric": "table", "output_columns": self.columns},
                        {**self.base, "target": "B19", "metric": "table", "output_columns": grouped},
                        {**self.base, "metric": "table", "columns_unresolved": "Current wording does not locate the columns"}]
        for requirement in requirements:
            with self.subTest(requirement=requirement):
                make_manifest(self.template, [requirement])
                for schema in (INVENTORY_SCHEMA, _portable_schema(INVENTORY_SCHEMA)):
                    _validate_shape(self.proposal(requirement), schema)

    def test_wire_valid_shape_cannot_override_contradictory_physical_positions(self):
        requirement = {**self.base, "metric": "table", "output_columns": self.columns}
        for schema in (INVENTORY_SCHEMA, _portable_schema(INVENTORY_SCHEMA)):
            _validate_shape(self.proposal(requirement), schema)
        with self.assertRaisesRegex(PlanError, "physical heading.*contiguous"):
            make_manifest(self.template, [requirement])

    def test_required_text_cannot_be_empty_and_typed_alias_values_are_checked(self):
        blank_description = {**self.base, "description": ""}
        with self.assertRaises(PlanError):
            make_manifest(self.template, [blank_description])
        self.rejects_shape(self.proposal(blank_description))
        invalid = {"requirements": [], "scope": {"metadata": {"branch_aliases": {"Current place": "an array is required"}}}, "issues": []}
        self.rejects_shape(invalid)
        invalid["scope"]["metadata"]["branch_aliases"]["Current place"] = [""]
        self.rejects_shape(invalid)
        invalid["scope"]["metadata"]["branch_aliases"]["Current place"] = ["Current alias Ñ"]
        _validate_shape(invalid, INVENTORY_SCHEMA)

    def test_inventory_preserves_explicit_percentage_predicate_unit_for_local_grounding(self):
        for value, value_type in (("7.5%", "percentage"), ("7.5", "decimal")):
            proposal = self.proposal({**self.base, "predicates": [
                {"field": "Current margin", "op": "gt", "value": value, "value_type": value_type}]})
            for schema in (INVENTORY_SCHEMA, _portable_schema(INVENTORY_SCHEMA)):
                _validate_shape(proposal, schema)
            proposal["requirements"][0]["predicates"][0]["value_type"] = "guess_the_unit"
            self.rejects_shape(proposal)
        # Old untyped numeric declarations retain their admitted shape.
        _validate_shape(self.proposal({**self.base, "predicates": [{"op": "gt", "value": "7.5"}]}), INVENTORY_SCHEMA)

    def test_inventory_column_offsets_are_bounded_coordinates_not_prose_or_booleans(self):
        columns = copy.deepcopy(self.columns)
        for column, offset in zip(columns, (0, 1, 3)):
            column["column_offset"] = offset
        proposal = self.proposal({**self.base, "metric": "table", "output_columns": columns})
        for schema in (INVENTORY_SCHEMA, _portable_schema(INVENTORY_SCHEMA)):
            _validate_shape(proposal, schema)
            columns[-1]["column_offset"] = 16383
            _validate_shape(proposal, schema)
            columns[-1]["column_offset"] = 3
        for invalid in (-1, 16384, True, 1.5, "3", None):
            columns[-1]["column_offset"] = invalid
            with self.subTest(offset=invalid):
                self.rejects_shape(proposal)

    def test_gateway_sends_complete_disjoint_variants_and_rejects_an_invalid_reply(self):
        received = []
        answer = self.proposal({**self.base, "output_columns": self.columns})

        def responder(request):
            received.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})

        gateway = ProviderGateway(DEFAULTS, transport=httpx.MockTransport(responder))
        profile = {"id": "selected", "protocol": "openai_chat", "base_url": "http://127.0.0.1:11111/v1",
                   "model": "user-selected", "max_output_tokens": 701, "capabilities": {"structured_output": True}}
        with self.assertRaises(ProviderError):
            gateway.request_json("planner", "Read the current workbook.", {}, INVENTORY_SCHEMA, profile=profile)
        sent = received[0]["response_format"]["json_schema"]["schema"]
        variants = sent["properties"]["requirements"]["items"]["oneOf"]
        self.assertEqual(len(variants), 3)
        for variant in variants:
            self.assertEqual(variant["type"], "object")
            self.assertFalse(variant["additionalProperties"])
            self.assertTrue({"sheet", "target", "metric", "description", "refs"}.issubset(variant["required"]))


if __name__ == "__main__":
    unittest.main()
