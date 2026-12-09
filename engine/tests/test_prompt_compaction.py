"""Lossless model prompts retain the complete contract and literal evidence."""

import copy
import json
import unittest

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.planning import READ_SCHEMA
from getittaxed.planning_schemas import inventory_request_schema
from getittaxed.providers import ProviderError, ProviderGateway


def expand_prompt_schema(document):
    """Independent expansion of generated local definitions for comparison."""
    definitions = document.get("$defs", {})

    def expand(value, ancestors=()):
        if isinstance(value, dict):
            if set(value) == {"$ref"} and value["$ref"].startswith("#/$defs/"):
                name = value["$ref"].removeprefix("#/$defs/")
                if name in ancestors:
                    raise AssertionError("Prompt contract unexpectedly contains a cycle")
                return expand(definitions[name], (*ancestors, name))
            return {key: expand(item, ancestors) for key, item in value.items()}
        if isinstance(value, list):
            return [expand(item, ancestors) for item in value]
        return value

    return expand({key: value for key, value in document.items() if key != "$defs"})


class PromptCompactionTests(unittest.TestCase):
    def capture(self, schema, user, answer=None):
        received = []

        def endpoint(request):
            received.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {
                "content": json.dumps(answer if answer is not None else {"requirements": [], "scope": {}, "issues": []})}}]})

        gateway = ProviderGateway(DEFAULTS, transport=httpx.MockTransport(endpoint))
        profile = {"id": "selected", "protocol": "openai_chat", "base_url": "http://127.0.0.1:11111/v1",
                   "model": "user-selected-model", "max_output_tokens": 701,
                   "capabilities": {"structured_output": True}}
        result = gateway.request_json("planner", "Retain every original instruction.", user, schema, profile=profile)
        return received[0], gateway.budget.snapshot(), result

    def test_inventory_prompt_shares_repeated_schema_without_changing_decoder_contract(self):
        # A duplicated recursive contract spends most of a small model's
        # context on repeated citation shapes before any workbook is read.
        schema = inventory_request_schema(READ_SCHEMA)
        original = copy.deepcopy(schema)
        body, _, result = self.capture(schema, {"current": "evidence"})
        text = body["messages"][0]["content"].split("conforming to this schema:\n", 1)[1]
        prompt = json.loads(text)
        self.assertIn("$defs", prompt)
        self.assertEqual(expand_prompt_schema(prompt), original)
        self.assertLess(len(text.encode()), len(json.dumps(original).encode()) * 0.65)
        self.assertEqual(body["response_format"]["json_schema"]["schema"], original)
        self.assertEqual(schema, original)
        self.assertEqual(result, {"requirements": [], "scope": {}, "issues": []})

    def test_literal_unicode_and_whitespace_survive_compaction_and_actual_budget_is_charged(self):
        schema = {"type": "object", "properties": {"answer": {"type": "string"}},
                  "required": ["answer"], "additionalProperties": False}
        user = {"company": "Société Ω", "instructions": "Keep  two spaces\nand a tab\tinside values.",
                "nested": [{"heading": "வரி விவரம்", "value": "0.00"}, None, True, 27]}
        body, budget, result = self.capture(schema, user, {"answer": "கணக்கு"})
        system, encoded_user = [message["content"] for message in body["messages"]]
        self.assertEqual(json.loads(encoded_user), user)
        self.assertIn("வரி விவரம்", encoded_user)
        self.assertLess(len(encoded_user.encode()), len(json.dumps(user, ensure_ascii=False).encode()))
        self.assertEqual(budget["reserved_tokens"], len((system + encoded_user).encode()) + 701)
        self.assertEqual(budget["calls"], 1)
        self.assertEqual(result, {"answer": "கணக்கு"})

    def test_compacted_prompt_cannot_weaken_rejection_of_an_extra_response_field(self):
        schema = inventory_request_schema(READ_SCHEMA)
        with self.assertRaises(ProviderError):
            self.capture(schema, {}, {"requirements": [], "scope": {}, "issues": [], "invented": 3})

    def test_annotated_examples_and_existing_schema_references_are_not_rewritten(self):
        literal = {"type": "object", "properties": {"quoted": {"type": "string"}}, "required": ["quoted"]}
        schema = {"type": "object", "properties": {
            "one": {"type": "string", "examples": [literal]},
            "two": {"type": "string", "examples": [literal]}}, "additionalProperties": False}
        body, _, _ = self.capture(schema, {}, {})
        prompt = json.loads(body["messages"][0]["content"].split("conforming to this schema:\n", 1)[1])
        self.assertEqual(expand_prompt_schema(prompt), schema)
        reference_schema = {"type": "object", "$defs": {"record": literal},
                            "properties": {"one": {"$ref": "#/$defs/record"}}, "additionalProperties": False}
        body, _, _ = self.capture(reference_schema, {}, {})
        prompt = json.loads(body["messages"][0]["content"].split("conforming to this schema:\n", 1)[1])
        self.assertEqual(prompt, reference_schema)


if __name__ == "__main__":
    unittest.main()
