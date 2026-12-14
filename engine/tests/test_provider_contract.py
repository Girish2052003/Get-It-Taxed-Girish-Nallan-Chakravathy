"""Contract tests with in-memory transports and synthetic evidence only."""
import copy
import json
import unittest

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.prompt_encoding import prompt_json
from getittaxed.provider_contract import closed_contract, native_openai
from getittaxed.providers import (Budget, ProviderBudgetExhausted, ProviderError, ProviderGateway,
                                  _response_metadata, _validate_shape, parse_json)


class ConstrainedRequests(unittest.TestCase):
    def setUp(self):
        self.schema = {"type":"object", "properties":{"selection":{"type":"string","enum":["credit","claim","uncertain"]}},
                       "required":["selection"],"additionalProperties":False}
        self.settings = dict(DEFAULTS,network_mode="online",allow_remote_ai=True,execution_mode="agentic")
        self.profile = {"id":"p","protocol":"openai_chat","base_url":"https://api.openai.com/v1",
                        "model":"configured-model","max_output_tokens":400,"capabilities":{"structured_output":True}}
        self.calls = []
        self.evidence = {"source":" A  B\nவரி","amount":"0.005"}
        self.system = "Check every row. Return uncertain when unspecified."
        self.answer = '{"selection":"claim"}'

    def reply(self, request):
        self.calls.append(json.loads(request.content))
        if request.url.path.endswith("/responses"):
            return httpx.Response(200,json={"status":"completed","output":[{"type":"message","content":[
                {"type":"output_text","text":self.answer}]}]})
        return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":self.answer}}]})

    def gateway(self,limit=1000000):
        return ProviderGateway(self.settings,budget=Budget(5,limit),transport=httpx.MockTransport(self.reply))

    def submit(self,client):
        return client.request_json("planner",self.system,self.evidence,self.schema,profile=self.profile)

    def test_one_schema_with_full_evidence_and_reservation_for_both_supported_protocols(self):
        expected = copy.deepcopy(self.schema)
        for protocol in ("openai_chat","openai_responses"):
            self.profile["protocol"] = protocol
            client = self.gateway()
            self.assertEqual(self.submit(client),{"selection":"claim"})
            body = self.calls[-1]
            self.assertFalse(body["store"])
            if protocol == "openai_chat":
                rule = body["response_format"]["json_schema"]
                system, user = [r["content"] for r in body["messages"]]
            else:
                rule = body["text"]["format"]
                system,user = body["instructions"],body["input"]
            self.assertTrue(rule["strict"])
            self.assertEqual(rule["schema"],expected)
            self.assertNotIn("selection",system)
            self.assertTrue(system.startswith(self.system))
            self.assertEqual(json.loads(user),self.evidence)
            cost = len(prompt_json(body).encode()) + 400
            self.assertEqual(client.budget.snapshot()["reserved_tokens"],cost)
            n = len(self.calls)
            with self.assertRaises(ProviderBudgetExhausted):
                self.submit(self.gateway(cost - 1))
            self.assertEqual(n,len(self.calls))
            self.submit(self.gateway(cost))
            self.assertEqual(n + 1,len(self.calls))
        self.assertEqual(self.schema,expected)

    def test_unavailable_structure_or_different_host_preserves_the_original_prompt(self):
        for base in ("https://api.openai.com.example/v1","https://example.org/v1","https://api.openai.com/other"):
            self.profile["base_url"] = base
            self.submit(self.gateway())
            self.assertIn("selection",self.calls[-1]["messages"][0]["content"])
            self.assertFalse(self.calls[-1]["response_format"]["json_schema"]["strict"])
        self.assertFalse(native_openai("openai_chat","https://api.openai.com@elsewhere.example/v1"))
        self.profile["base_url"] = "https://api.openai.com/v1"
        self.schema["required"] = []
        self.submit(self.gateway())
        self.assertFalse(self.calls[-1]["response_format"]["json_schema"]["strict"])
        self.profile["capabilities"]["structured_output"] = False
        self.submit(self.gateway())
        self.assertNotIn("response_format",self.calls[-1])
        self.assertIn("selection",self.calls[-1]["messages"][0]["content"])

    def test_constrained_output_still_requires_exact_local_validation(self):
        for text in ('{"selection":"guess"}','{"selection":"claim","other":1}',
                     '{"selection":"credit","selection":"claim"}','{"selection": 1e500}'):
            self.answer = text
            with self.assertRaises(ProviderError):
                self.submit(self.gateway())
        for data,rule in [(True,{"type":["number","null"]}),(True,{"enum":[1]}),
                          ([1,2],{"type":"array","maxItems":1}),("AB",{"maxLength":1})]:
            with self.assertRaises(ProviderError):
                _validate_shape(data,rule)
        self.assertEqual(parse_json('{"a":1,"b":true}'),{"a":1,"b":True})
        self.profile["extra_body"] = {"n":2}
        with self.assertRaises(ProviderError):
            self.submit(self.gateway())
        self.assertEqual(len(self.calls),4)

    def test_repeated_alternatives_and_large_schemas_are_never_silently_truncated(self):
        self.assertTrue(closed_contract(self.schema))
        for field in ({"type":"integer","minimum":0},{"type":"string","enum":["x","x"]},
                      {"type":"string","enum":[str(i) for i in range(1001)]},{"type":"array"},
                      {"type":"string","enum":[str(i)+"x"*70 for i in range(251)]}):
            self.assertFalse(closed_contract(dict(self.schema,properties={"selection":field})))
        nested = self.schema
        for _ in range(11):
            nested = dict(self.schema,properties={"selection":nested})
        self.assertFalse(closed_contract(nested))

    def test_cache_counts_are_a_subset_of_input_and_cannot_consume_arbitrary_strings(self):
        for protocol,key in (("openai_chat","prompt_tokens"),("openai_responses","input_tokens")):
            for n in (0,40,50,51,-1,True,"private"):
                raw = {"usage":{key:50,key+"_details":{"cached_tokens":n}}}
                usage = _response_metadata(protocol,raw,"planner",200)["usage"]
                expected = {"input_tokens":50}
                if type(n) is int and 0 <= n <= 50:
                    expected["cached_input_tokens"] = n
                self.assertEqual(usage,expected)

    def test_run_cost_denial_precedes_http_and_controls_retries(self):
        from fractions import Fraction
        settings = dict(self.settings,max_run_cost_usd="0",max_usd_per_million_tokens="2.00001")
        client = ProviderGateway(settings,transport=httpx.MockTransport(self.reply))
        with self.assertRaises(ProviderBudgetExhausted):
            self.submit(client)
        self.assertEqual(self.calls,[])
        settings["max_run_cost_usd"] = "0.0040"
        client = ProviderGateway(settings,transport=httpx.MockTransport(self.reply))
        self.submit(client)
        spent = len(prompt_json(self.calls[0]).encode()) + 400 + 512
        snapshot = client.budget.snapshot()
        self.assertEqual(snapshot["reserved_tokens"],spent)
        self.assertEqual(Fraction(snapshot["reserved_cost_usd"]),spent*Fraction("2.00001")/1000000)
        with self.assertRaises(ProviderBudgetExhausted):
            self.submit(client)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(snapshot,client.budget.snapshot())
        self.profile["extra_body"] = {"previous_response_id":"other"}
        with self.assertRaises(ProviderError):
            self.submit(client)
        self.assertEqual(snapshot,client.budget.snapshot())

    def test_chat_does_not_send_an_extra_prompt_to_the_provider_specific_count_extension(self):
        from getittaxed.token_counting import InputTokenCounter, TokenCountUnavailable
        sent = []
        def check(request):
            sent.append((request.method,request.url.path))
            return httpx.Response(200,json={"data":[]})
        gateway=ProviderGateway(self.settings,transport=httpx.MockTransport(check))
        counter=InputTokenCounter(gateway,self.profile)
        prepared=gateway.prepare_json_request("planner",self.system,self.evidence,self.schema,profile=self.profile)
        with self.assertRaises(TokenCountUnavailable):
            counter.count(prepared)
        self.assertEqual(sent,[("GET","/v1/models")])
        self.assertEqual(gateway.budget.snapshot()["calls"],0)
