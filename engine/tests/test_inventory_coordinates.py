"""Provider-facing locations must express the existing local A1 contract."""
import copy
import json
import re
import unittest

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.contracts import PlanError, address
from getittaxed.planning_schemas import CELL_COORDINATE, INVENTORY_SCHEMA
from getittaxed.providers import ProviderError, ProviderGateway, _portable_schema, _validate_shape
from getittaxed.requirements import make_manifest


class InventoryCoordinateTests(unittest.TestCase):
    def proposal(self):
        return {"requirements": [{"sheet": "Future schedule Ω", "target": "D17", "metric": "count",
                "description": "Compute the requested count", "refs": [{"sheet": "Future schedule Ω", "cell": "A2"}]}],
                "scope": {}, "issues": []}

    def test_field_count_meanings_are_available_to_scalar_and_grouped_provider_inventory(self):
        for metric in ("count_nonblank", "count_distinct"):
            scalar = self.proposal()
            scalar["requirements"][0]["metric"] = metric
            grouped = self.proposal()
            grouped["requirements"][0].update(metric="table", output_columns=[
                {"heading": "Region", "role": "group", "refs": [{"sheet": "Future schedule Ω", "cell": "A2"}]},
                {"heading": "Identifiers", "role": metric, "refs": [{"sheet": "Future schedule Ω", "cell": "A2"}]}])
            for value in (scalar, grouped):
                with self.subTest(metric=metric, table=value is grouped):
                    _validate_shape(value, INVENTORY_SCHEMA)
                    _validate_shape(value, _portable_schema(INVENTORY_SCHEMA))

    def test_wire_coordinate_pattern_matches_existing_local_bounds_and_location_syntax(self):
        target_schema = CELL_COORDINATE
        for variant in INVENTORY_SCHEMA["properties"]["requirements"]["items"]["oneOf"]:
            self.assertEqual(variant["properties"]["target"], target_schema)
        self.assertIn("pattern", target_schema)
        self.assertIn("coordinate", target_schema["description"])
        columns = ("A", "Z", "AA", "ZZ", "AAA", "WZZ", "XAA", "XEZ", "XFA", "XFD", "XFE", "XZZ", "YAA", "ZZZ", "AAAA")
        rows = (0, 1, 9, 10, 999999, 1000000, 1039999, 1040000, 1047999, 1048000, 1048499, 1048500, 1048569, 1048570, 1048576, 1048577, 9999999)
        for column in columns:
            for row in rows:
                value = column + str(row)
                with self.subTest(value=value):
                    self.assertEqual(re.fullmatch(target_schema["pattern"], value) is not None, address(value))
        for value in ("Count of qualifying entries", "Future schedule Ω!D17", "D17:F19", "$D$17", "d17", "D017", " D17"):
            changed = self.proposal()
            changed["requirements"][0]["target"] = value
            for schema in (INVENTORY_SCHEMA, _portable_schema(INVENTORY_SCHEMA)):
                with self.subTest(value=value), self.assertRaisesRegex(ProviderError, r"requirements\[0\]\.target"):
                    _validate_shape(changed, schema)

    def test_actual_gateway_sends_coordinate_contract_and_rejects_heading_prose(self):
        from getittaxed.planning import READ_SCHEMA
        received, answer = [], self.proposal()
        answer["requirements"][0]["target"] = "Count of qualifying entries"
        def responder(request):
            received.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})
        gateway = ProviderGateway(DEFAULTS, transport=httpx.MockTransport(responder))
        profile = {"id": "selected", "protocol": "openai_chat", "base_url": "http://127.0.0.1:11111/v1",
                   "model": "user-choice", "max_output_tokens": 500, "capabilities": {"structured_output": True}}
        contract = {"type": "object", "properties": {**INVENTORY_SCHEMA["properties"], **READ_SCHEMA["properties"]},
                    "anyOf": [INVENTORY_SCHEMA, {**READ_SCHEMA, "required": ["read"], "additionalProperties": False}],
                    "additionalProperties": False}
        with self.assertRaisesRegex(ProviderError, r"requirements\[0\]\.target"):
            gateway.request_json("planner", "Inventory the supplied worksheet.", {}, contract, profile=profile)
        sent = received[0]["response_format"]["json_schema"]["schema"]
        for variant in sent["properties"]["requirements"]["items"]["oneOf"]:
            self.assertEqual(variant["properties"]["target"], CELL_COORDINATE)

    def test_local_errors_identify_the_bad_field_and_grounding_remains_required(self):
        template = {"sha256": "synthetic-template-identity", "sheets": [{"name": "Future schedule Ω", "cells": [
            {"address": "A2", "value": "Write the count of qualifying entries into cell D17."}]}]}
        good = self.proposal()["requirements"]
        self.assertTrue(make_manifest(template, good)["requirements"])
        bad = copy.deepcopy(good)
        bad[0]["target"] = "Count of qualifying entries"
        with self.assertRaisesRegex(PlanError, r"requirement\.target.*uppercase.*coordinate"):
            make_manifest(template, bad)
        bad[0]["target"] = "D17"
        bad[0]["sheet"] = "An absent worksheet"
        with self.assertRaisesRegex(PlanError, r"requirement\.sheet.*worksheet"):
            make_manifest(template, bad)
        bad = copy.deepcopy(good)
        bad[0]["refs"][0]["text"] = "A different unsupported instruction"
        with self.assertRaisesRegex(PlanError, "actual template evidence"):
            make_manifest(template, bad)


if __name__ == "__main__":
    unittest.main()
