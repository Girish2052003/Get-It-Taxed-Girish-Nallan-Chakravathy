"""Explicit generation limits pause; malformed answers alone remain semantic failures."""

import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import TemplatePlanner
from getittaxed.prompt_encoding import prompt_json
from getittaxed.providers import ProviderError, ProviderGateway, ProviderUnavailable
from getittaxed.shared_budget import SharedBudget


SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}},
          "required": ["ok"], "additionalProperties": False}


def response(protocol, content, reason):
    if protocol == "openai_chat":
        return {"choices": [{"message": {"content": content}, "finish_reason": reason}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 200, "total_tokens": 230}}
    if protocol == "openai_responses":
        return {"status": "incomplete" if reason == "max_output_tokens" else "completed",
                "incomplete_details": {"reason": reason} if reason == "max_output_tokens" else None,
                "output": [{"content": [{"type": "output_text", "text": content}]}],
                "usage": {"input_tokens": 30, "output_tokens": 200, "total_tokens": 230}}
    if protocol == "anthropic":
        return {"content": [{"type": "text", "text": content}], "stop_reason": reason,
                "usage": {"input_tokens": 30, "output_tokens": 200}}
    if protocol == "gemini":
        return {"candidates": [{"content": {"parts": [{"text": content}]}, "finishReason": reason}],
                "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 200,
                                  "totalTokenCount": 230}}
    return {"message": {"content": content}, "done": True, "done_reason": reason,
            "prompt_eval_count": 30, "eval_count": 200}


class ProviderOutputCapacity(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.profile = {"id": "selected", "protocol": "openai_chat", "model": "user-selected",
                        "base_url": "http://127.0.0.1:12345/v1", "max_output_tokens": 200}
        self.settings = {**copy.deepcopy(DEFAULTS), "profiles": [self.profile],
                         "roles": {"planner": "selected", "verifier": "selected"}}

    def gateway(self, wire, *, name="budget", settings=None):
        settings = settings or self.settings
        calls = []

        def endpoint(request):
            body = json.loads(request.content)
            calls.append(body)
            value = wire(body) if callable(wire) else copy.deepcopy(wire)
            return httpx.Response(200, json=value)

        budget = SharedBudget(self.root / f"{name}.sqlite", 30, 2000000)
        return ProviderGateway(settings, budget=budget, transport=httpx.MockTransport(endpoint)), calls, budget

    def test_native_and_compatible_explicit_capacity_stops_pause_even_a_valid_json_prefix(self):
        cases = [("openai_chat", "length"), ("openai_responses", "max_output_tokens"),
                 ("anthropic", "max_tokens"), ("anthropic", "model_context_window_exceeded"),
                 ("gemini", "MAX_TOKENS"), ("gemini", "CONTINUATION"), ("ollama", "length")]
        for protocol, reason in cases:
            for content in ('{"ok":', '{"ok":true}'):
                for parameter in (("max_tokens", "max_completion_tokens") if protocol == "openai_chat" else (None,)):
                    with self.subTest(protocol=protocol, reason=reason, content=content, parameter=parameter):
                        profile = {**self.profile, "protocol": protocol}
                        if parameter:
                            profile["token_limit_parameter"] = parameter
                        wire = response(protocol, content, reason)
                        gateway, calls, budget = self.gateway(wire, name=f"{protocol}-{reason}-{parameter}-{len(content)}")
                        with self.assertRaises(ProviderUnavailable) as caught:
                            gateway.request_json("planner", "Return a complete answer.", "Current source", SCHEMA,
                                                 profile=profile)
                        self.assertEqual(getattr(caught.exception, "category", None), "model_output_capacity")
                        self.assertEqual(caught.exception.details["stop_reason"], reason)
                        self.assertEqual(caught.exception.details["max_output_tokens"], 200)
                        self.assertEqual(len(calls), 1)
                        self.assertEqual(budget.snapshot()["calls"], 1)
                        self.assertGreater(budget.snapshot()["reserved_tokens"], 200)
                        self.assertEqual(profile["max_output_tokens"], 200)
                        with closing(sqlite3.connect(budget.path)) as database:
                            events = [json.loads(row[0]) for row in database.execute(
                                "SELECT metadata FROM model_response_events ORDER BY id")]
                        self.assertEqual(len(events), 1)
                        self.assertTrue(events[0]["capacity_limited"])
                        self.assertEqual(events[0]["stop_reason"], reason)

    def test_normal_stop_or_missing_marker_does_not_infer_truncation_from_usage(self):
        cases = [("openai_chat", "stop"), ("openai_chat", None), ("openai_responses", "completed"),
                 ("anthropic", "end_turn"), ("gemini", "STOP"), ("ollama", "stop")]
        for protocol, reason in cases:
            with self.subTest(protocol=protocol, reason=reason):
                profile = {**self.profile, "protocol": protocol}
                gateway, calls, budget = self.gateway(response(protocol, '{"ok":', reason), name=f"invalid-{protocol}-{reason}")
                with self.assertRaises(ProviderError) as caught:
                    gateway.request_json("planner", "Return JSON.", "Synthetic source", SCHEMA, profile=profile)
                self.assertNotIsInstance(caught.exception, ProviderUnavailable)
                self.assertEqual(len(calls), 1)
                self.assertEqual(budget.snapshot()["calls"], 1)
                gateway, _, _ = self.gateway(response(protocol, '{"ok":true}', reason), name=f"valid-{protocol}-{reason}")
                self.assertEqual(gateway.request_json("planner", "Return JSON.", "Synthetic source", SCHEMA,
                                                     profile=profile), {"ok": True})

    def test_priced_request_reserves_framing_without_inflating_the_model_output_limit(self):
        profile = {**self.profile, "protocol": "openai_responses", "max_output_tokens": 16384}
        settings = {**self.settings, "profiles": [profile],
                    "max_run_cost_usd": "1", "max_usd_per_million_tokens": "1"}
        wire = response("openai_responses", '{"ok":', "max_output_tokens")
        gateway, calls, budget = self.gateway(wire, settings=settings)
        with self.assertRaises(ProviderUnavailable) as caught:
            gateway.request_json("planner", "Return JSON.", "Synthetic source", SCHEMA)
        self.assertEqual(calls[0]["max_output_tokens"], 16384)
        self.assertEqual(caught.exception.details["max_output_tokens"], 16384)
        self.assertEqual(budget.snapshot()["reserved_tokens"],
                         len(prompt_json(calls[0]).encode("utf-8")) + 16384 + 512)
        with closing(sqlite3.connect(budget.path)) as db:
            receipt = json.loads(db.execute("SELECT metadata FROM model_response_events").fetchone()[0])
        self.assertEqual(receipt["max_output_tokens"], 16384)

    def test_response_diagnostics_drop_arbitrary_strings_nested_content_and_invalid_usage(self):
        wire = response("openai_chat", '{"ok":true}', "private-secret-marker")
        wire.update(id="private-response-id", model="private-model", url="https://private.example",
                    private_prompt="private-source", stop_reason="private-top-level")
        wire["usage"] = {"prompt_tokens": "private-value", "completion_tokens": True,
                         "total_tokens": -1, "completion_tokens_details": {"reasoning_tokens": 12,
                         "private": "private-reasoning"}}
        gateway, _, budget = self.gateway(wire)
        with self.assertRaises(ProviderUnavailable) as caught:
            gateway.request_json("planner", "private instructions", "private source values", SCHEMA)
        self.assertEqual(getattr(caught.exception, "category", None), "model_response_incomplete")
        with closing(sqlite3.connect(budget.path)) as database:
            saved = database.execute("SELECT metadata FROM model_response_events").fetchone()[0]
        self.assertNotIn("private", saved)
        self.assertEqual(json.loads(saved)["stop_reason"], "other")
        self.assertEqual(json.loads(saved)["usage"], {"reasoning_tokens": 12})

    def test_custom_json_mapping_does_not_inherit_native_stop_semantics_from_arbitrary_fields(self):
        profile = {**self.profile, "protocol": "json_http", "adapter": {
            "path": "/infer", "response_path": ["payload"],
            "request": {key: {"$input": key} for key in ("system", "user", "model", "max_output_tokens")}}}
        gateway, _, budget = self.gateway({"payload": {"ok": True}, "finish_reason": "length",
                                          "usage": {"completion_tokens": 200}})
        self.assertEqual(gateway.request_json("planner", "Current instructions", "Current source", SCHEMA,
                                             profile=profile), {"ok": True})
        with closing(sqlite3.connect(budget.path)) as database:
            saved = json.loads(database.execute("SELECT metadata FROM model_response_events").fetchone()[0])
        self.assertEqual(saved["stop_reason"], "not_reported")
        self.assertFalse(saved["capacity_limited"])
        self.assertEqual(saved["usage"], {})

    def planner(self, gateway):
        sheets = [{"name": "Current instructions", "cells": [{"address": "A1", "value": "Read current records."}]}]
        planner = TemplatePlanner(gateway, self.root)
        planner._prepare({"sha256": fingerprint(sheets), "sheets": sheets}, {})
        return planner

    def test_planner_keeps_attempt_and_spent_budget_then_resumes_with_explicitly_changed_profile(self):
        gateway, first_calls, budget = self.gateway(response("openai_chat", '{"ok":', "length"))
        with self.assertRaises(ProviderUnavailable) as caught:
            self.planner(gateway)._checked_request("synthetic", "Complete the current instruction.", {}, SCHEMA)
        self.assertEqual(getattr(caught.exception, "category", None), "model_output_capacity")
        state = json.loads((self.root / "planning-checkpoints.json").read_text())["synthetic"]
        self.assertEqual(state["attempts"], 1)
        self.assertTrue(state["in_flight"])
        self.assertNotIn("failure", state)
        self.assertEqual(state["waiting_details"]["stop_reason"], "length")
        self.assertEqual(len(first_calls), 1)
        spent = budget.snapshot()
        settings = copy.deepcopy(self.settings)
        settings["profiles"][0]["max_output_tokens"] = 400

        def complete(body):
            result = {"accepted": True, "issues": []} if "Independently verify" in body["messages"][0]["content"] else {"ok": True}
            return response("openai_chat", json.dumps(result), "stop")

        gateway, resumed_calls, resumed_budget = self.gateway(complete, settings=settings)
        result = self.planner(gateway)._checked_request("synthetic", "Complete the current instruction.", {}, SCHEMA)
        self.assertEqual(result, {"ok": True})
        final = json.loads((self.root / "planning-checkpoints.json").read_text())["synthetic"]
        self.assertEqual(final["attempts"], 1)
        self.assertEqual(final["fingerprint"], state["fingerprint"])
        self.assertTrue(final["accepted"])
        self.assertNotIn("waiting_details", final)
        self.assertEqual([body["max_completion_tokens"] for body in resumed_calls], [400, 400])
        self.assertEqual(resumed_budget.snapshot()["calls"], spent["calls"] + 2)
        self.assertGreater(resumed_budget.snapshot()["reserved_tokens"], spent["reserved_tokens"])

    def test_normal_stop_invalid_json_still_exhausts_four_semantic_attempts(self):
        gateway, calls, budget = self.gateway(response("openai_chat", '{"ok":', "stop"))
        with self.assertRaises(PlanError):
            self.planner(gateway)._checked_request("synthetic", "Complete the current instruction.", {}, SCHEMA)
        state = json.loads((self.root / "planning-checkpoints.json").read_text())["synthetic"]
        self.assertEqual(state["attempts"], 4)
        self.assertFalse(state["in_flight"])
        self.assertEqual(len(calls), 4)
        self.assertEqual(budget.snapshot()["calls"], 4)


if __name__ == "__main__":
    unittest.main()
