"""Non-streaming requests must validate the entire received byte stream and all parts."""
import json
import unittest
import httpx

from getittaxed.config import DEFAULTS
from getittaxed.providers import (Budget, ModelResponseIncomplete, ModelOutputCapacityExceeded,
                                  ProviderError, ProviderGateway, ProviderUnavailable)

SCHEMA = {"type":"object", "required":["result"], "properties":{"result":{"type":"string"}},
          "additionalProperties":False}
ANSWER = '{"result":"₹"}'
PROTO = ("openai_responses", "anthropic", "gemini")


class Chunks(httpx.SyncByteStream):
    def __init__(self, *chunks):
        self.chunks = chunks

    def __iter__(self):
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


def wrapped(protocol, *parts):
    if protocol == "openai_responses":
        return {"status":"completed", "output":[{"type":"message", "content":list(parts)}]}
    if protocol == "anthropic":
        return {"stop_reason":"end_turn", "content":list(parts)}
    return {"candidates":[{"finishReason":"STOP", "content":{"parts":list(parts)}}]}


def part(protocol, text=ANSWER):
    if protocol == "gemini":
        return {"text":text}
    return {"type":"output_text" if protocol == "openai_responses" else "text", "text":text}


class ResponseBoundaries(unittest.TestCase):
    def ask(self, protocol, payload, media="application/json"):
        profile = {"id":"local", "protocol":protocol, "model":"offline",
                   "base_url":"http://127.0.0.1:12345/v1", "max_output_tokens":400}
        def handler(request):
            self.assertFalse(json.loads(request.content).get("stream"))
            if isinstance(payload, Chunks):
                return httpx.Response(200, stream=payload, headers={"content-type":media})
            return httpx.Response(200,json=payload)
        self.receipts = []
        budget = Budget()
        budget.record_response = self.receipts.append
        model = ProviderGateway(DEFAULTS, budget=budget, transport=httpx.MockTransport(handler))
        try:
            return model.request_json("planner", "Synthetic", "Synthetic", SCHEMA, profile=profile)
        finally:
            self.assertEqual(budget.calls, 1)
            self.assertNotIn("sensitive-example", json.dumps(self.receipts))

    def test_fragmented_utf8_and_multiple_text_blocks_keep_only_answer(self):
        for protocol, extra in zip(PROTO, (None, {"type":"thinking","thinking":"private"},
                                           {"thought":True,"text":"private"})):
            with self.subTest(protocol=protocol):
                parts = [part(protocol, ANSWER[:5]), part(protocol, ANSWER[5:])]
                if extra:
                    parts.insert(0, extra)
                payload = wrapped(protocol,*parts)
                if protocol == "openai_responses":
                    payload["output"].insert(0, {"type":"reasoning","summary":[]})
                body = json.dumps(payload,ensure_ascii=False).encode()
                self.assertEqual(self.ask(protocol,Chunks(*(bytes([c]) for c in body))), {"result":"₹"})
                self.assertEqual(len(self.receipts),1)

    def test_truncation_transport_failure_trailing_event_and_extra_json_never_pass(self):
        valid = json.dumps(wrapped("anthropic", part("anthropic"))).encode()
        for chunks, media in (([valid[:-2]], "application/json"),
                              ([valid, httpx.ReadError("sensitive-example")], "application/json"),
                              ([valid, b'\n{"trailing":true}'], "application/json"),
                              ([valid], "text/event-stream; charset=utf-8"),
                              ([valid,b'\ndata: [DONE]'], "application/json")):
            with self.subTest(media=media,length=len(chunks)):
                with self.assertRaises(ProviderUnavailable) as caught:
                    self.ask("anthropic", Chunks(*chunks), media)
                self.assertNotIn("sensitive-example", str(caught.exception))
                self.assertFalse(self.receipts)

    def test_valid_json_does_not_hide_malformed_or_unknown_parts(self):
        for protocol in PROTO:
            for tail in (None, {}, "sensitive-example", part(protocol, None), {"unknown":"sensitive-example"}):
                with self.subTest(protocol=protocol,tail=tail):
                    with self.assertRaises(ProviderError) as caught:
                        self.ask(protocol, wrapped(protocol,part(protocol),tail))
                    self.assertNotIn("sensitive-example",str(caught.exception))
                    self.assertEqual(len(self.receipts),1)

    def test_refusal_tool_and_unfinished_output_cannot_approve_valid_prefix(self):
        for protocol, tail in zip(PROTO, ({"type":"refusal","refusal":"sensitive-example"},
                                          {"type":"tool_use","id":"sensitive-example"},
                                          {"text":"", "functionCall":{"name":"sensitive-example"}})):
            with self.subTest(protocol=protocol):
                with self.assertRaises(ModelResponseIncomplete):
                    self.ask(protocol, wrapped(protocol,part(protocol),tail))
                self.assertEqual([r["completion_state"] for r in self.receipts],["incomplete"])
        payload = wrapped(PROTO[0], part(PROTO[0]))
        payload["output"][0]["status"] = "incomplete"
        with self.assertRaises(ModelResponseIncomplete):
            self.ask(PROTO[0],payload)
        payload.update(status="incomplete",incomplete_details={"reason":"max_output_tokens"})
        with self.assertRaises(ModelOutputCapacityExceeded):
            self.ask(PROTO[0],payload)

    def test_invalid_reasoning_marker_and_multiple_candidates_are_rejected(self):
        for payload in (wrapped("gemini",part("gemini"),{"thought":"false","text":"ignored"}),
                        {"candidates":wrapped("gemini",part("gemini"))["candidates"]*2}):
            with self.assertRaises(ProviderError):
                self.ask("gemini",payload)
        for protocol in ("openai_chat","ollama"):
            msg = {"content":ANSWER,"tool_calls":[{"id":"sensitive-example"}]}
            wire = {"choices":[{"message":msg}]} if protocol=="openai_chat" else {"message":msg}
            with self.assertRaises(ModelResponseIncomplete):
                self.ask(protocol,wire)
