"""Count the actual configured request; never estimate from a model name."""
import copy
import json
import unittest

import httpx

from getittaxed.config import DEFAULTS, ConfigurationError
from getittaxed.providers import ProviderError, ProviderGateway


SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}},
          "required": ["ok"], "additionalProperties": False}


class TokenCountingTests(unittest.TestCase):
    def profile(self, protocol="openai_chat"):
        return {"id": "selected", "protocol": protocol, "base_url": "http://127.0.0.1:11111/v1",
                "model": "Anna-selected-alias", "max_output_tokens": 701,
                "capabilities": {"structured_output": True, "max_context_tokens": 8192}}

    def test_prepared_request_is_exact_generation_request_and_has_no_side_effects(self):
        replies = {
            "openai_chat": {"choices": [{"message": {"content": '{"ok":true}'}}]},
            "openai_responses": {"output": [{"content": [{"type": "output_text", "text": '{"ok":true}'}]}]},
            "anthropic": {"content": [{"type": "text", "text": '{"ok":true}'}]},
            "gemini": {"candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}]},
            "ollama": {"message": {"content": '{"ok":true}'}},
        }
        for protocol, reply in replies.items():
            with self.subTest(protocol=protocol):
                captured = []
                def endpoint(request):
                    captured.append((str(request.url), json.loads(request.content)))
                    return httpx.Response(200, json=reply)
                gateway = ProviderGateway(copy.deepcopy(DEFAULTS), transport=httpx.MockTransport(endpoint))
                profile = self.profile(protocol)
                if protocol == "openai_chat":
                    profile["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
                before = copy.deepcopy(profile)
                prepared = gateway.prepare_json_request("planner", "Literal  instruction", {"evidence": "வரி\n0"}, SCHEMA, profile=profile)
                self.assertEqual(gateway.budget.snapshot()["calls"], 0)
                self.assertEqual(captured, [])
                gateway.request_json("planner", "Literal  instruction", {"evidence": "வரி\n0"}, SCHEMA, profile=profile)
                self.assertEqual(captured, [(prepared["url"], prepared["body"])])
                self.assertEqual(profile, before)

    def test_llamacpp_live_capacity_and_full_body_count_preserve_template_parameters(self):
        from getittaxed.token_counting import InputTokenCounter
        calls = []
        def endpoint(request):
            body = json.loads(request.content) if request.content else None
            calls.append((request.url.path, body))
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": "native-file", "aliases": ["Anna-selected-alias"],
                    "owned_by": "llamacpp", "meta": {"n_ctx": 4096, "n_ctx_train": 131072}}]})
            if request.url.path == "/v1/chat/completions/input_tokens":
                return httpx.Response(200, json={"input_tokens": 1234, "object": "response.input_tokens"})
            self.fail("Unexpected route: " + str(request.url))
        gateway = ProviderGateway(copy.deepcopy(DEFAULTS), transport=httpx.MockTransport(endpoint))
        profile = self.profile()
        profile["extra_body"] = {"chat_template_kwargs": {"enable_thinking": True}, "reasoning_format": "deepseek"}
        request = gateway.prepare_json_request("planner", "Original instruction", {"current": "evidence"}, SCHEMA, profile=profile)
        counter = InputTokenCounter(gateway, profile)
        self.assertEqual(counter.input_capacity, 4096 - 701)
        result = counter.count(request)
        self.assertEqual(result["input_tokens"], 1234)
        self.assertEqual(calls[-1][1], request["body"])
        self.assertEqual(gateway.budget.snapshot()["calls"], 1)
        self.assertEqual(gateway.budget.snapshot()["reserved_tokens"], len(json.dumps(request["body"], ensure_ascii=False, separators=(",", ":")).encode()))

    def test_wrong_model_metadata_and_unknown_tokenizer_are_not_guessed(self):
        from getittaxed.token_counting import InputTokenCounter, TokenCountUnavailable
        def endpoint(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"id": "another-model", "owned_by": "llamacpp", "meta": {"n_ctx": 999999}}]})
            return httpx.Response(404, json={"error": "no counting API"})
        profile = self.profile()
        profile["capabilities"].pop("max_context_tokens")
        gateway = ProviderGateway(copy.deepcopy(DEFAULTS), transport=httpx.MockTransport(endpoint))
        counter = InputTokenCounter(gateway, profile)
        self.assertIsNone(counter.input_capacity)
        request = gateway.prepare_json_request("planner", "Keep", {}, SCHEMA, profile=profile)
        with self.assertRaises(TokenCountUnavailable):
            counter.count(request)
        self.assertEqual(gateway.budget.snapshot()["calls"], 1)

    def test_provider_count_routes_include_actual_system_schema_and_reasoning(self):
        from getittaxed.token_counting import InputTokenCounter
        for protocol, suffix, field in [("openai_responses", "/responses/input_tokens", "input_tokens"),
                                         ("anthropic", "/messages/count_tokens", "input_tokens"),
                                         ("gemini", "/models/Anna-selected-alias:countTokens", "totalTokens")]:
            with self.subTest(protocol=protocol):
                sent = []
                def endpoint(request):
                    if request.method == "GET":
                        return httpx.Response(200, json={"capabilities": {"max_context_tokens": 8192}})
                    sent.append((request.url.path, json.loads(request.content)))
                    return httpx.Response(200, json={field: 222})
                gateway = ProviderGateway(copy.deepcopy(DEFAULTS), transport=httpx.MockTransport(endpoint))
                profile = self.profile(protocol)
                prepared = gateway.prepare_json_request("planner", "Exact source", {"amount": "0.00"}, SCHEMA, profile=profile)
                counter = InputTokenCounter(gateway, profile)
                self.assertEqual(counter.count(prepared)["input_tokens"], 222)
                self.assertTrue(sent[-1][0].endswith(suffix))
                if protocol == "gemini":
                    expected = {**prepared["body"], "model": "models/Anna-selected-alias"}
                    self.assertEqual(sent[-1][1], {"generateContentRequest": expected})
                elif protocol == "anthropic":
                    self.assertEqual(sent[-1][1], {k: v for k, v in prepared["body"].items() if k != "max_tokens"})
                else:
                    self.assertEqual(sent[-1][1], {k: v for k, v in prepared["body"].items() if k not in {"max_output_tokens", "store"}})

    def test_counting_respects_remote_consent_and_cannot_refund_failed_or_invalid_requests(self):
        from getittaxed.token_counting import InputTokenCounter, TokenCountUnavailable
        def endpoint(request):
            if request.method == "GET":
                return httpx.Response(200, json={"capabilities": {"max_context_tokens": 8192}})
            return httpx.Response(200, json={"input_tokens": True})
        settings = {**copy.deepcopy(DEFAULTS), "network_mode": "online", "allow_remote_ai": False}
        profile = self.profile("openai_responses"); profile["base_url"] = "https://example.com/v1"
        gateway = ProviderGateway(settings, transport=httpx.MockTransport(endpoint))
        counter = InputTokenCounter(gateway, profile)
        request = gateway.prepare_json_request("planner", "Private audit", {}, SCHEMA, profile=profile)
        with self.assertRaises(ConfigurationError):
            counter.count(request)
        self.assertEqual(gateway.budget.snapshot()["calls"], 0)
        settings["allow_remote_ai"] = True
        with self.assertRaises(TokenCountUnavailable):
            counter.count(request)
        self.assertEqual(gateway.budget.snapshot()["calls"], 1)
        gateway.budget.max_calls = 1
        with self.assertRaisesRegex(ProviderError, "budget is exhausted"):
            counter.count(request)


if __name__ == "__main__":
    unittest.main()
