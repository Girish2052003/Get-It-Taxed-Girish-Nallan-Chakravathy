"""Catalogue and model capabilities are facts from endpoints, never model-name guesses."""
import copy
import json
import tempfile
import threading
import unittest
import httpx
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from getittaxed.config import DEFAULTS, SettingsStore
from getittaxed.model_catalog import ModelCatalog, _facts
from getittaxed.providers import ProviderGateway


class ModelCatalogTests(unittest.TestCase):
    def test_only_confirmed_effort_choices_reach_the_picker(self):
        fields = {"supported": True, "medium": {"supported": True}, "low": {"supported": True},
                  "high": {"supported": False}, "max": {"supported": "true"}}
        data = {"capabilities": {"effort": fields}}
        facts, proof = _facts(data, "anthropic")
        self.assertEqual(["low", "medium"], facts["reasoning_efforts"])
        self.assertEqual("capabilities.effort", proof["reasoning_efforts"]["field"])
        fields["supported"] = False
        facts, proof = _facts(data, "anthropic")
        self.assertEqual([], facts["reasoning_efforts"])
        self.assertEqual("unsupported", proof["reasoning_efforts"]["status"])
        self.assertNotIn("reasoning_efforts", _facts(data, "openai_chat")[0])

    def test_ollama_show_preserves_specific_controls_and_boolean_wire_types(self):
        self.profile.update(protocol="ollama")
        for values, expected in ((["low", "medium", "high"], ["low", "medium", "high"]),
                                 ([True, False], ["true", "false"]), ([], [])):
            self.show["thinking"] = {"values": values}
            result = self.manager.capabilities(self.profile, refresh=True)
            self.assertEqual(expected, result["capabilities"]["reasoning_efforts"])
            self.assertEqual("thinking.values", result["evidence"]["reasoning_efforts"]["field"])
            self.assertEqual(0, result["probe_calls"])
            for label, wire in zip(expected, values):
                body = {}
                ProviderGateway({})._reasoning({**self.profile, "reasoning_effort": label,
                                                "capabilities": result["capabilities"]}, body)
                self.assertEqual(wire, body["think"])

    def test_explicit_level_aliases_remain_bound_to_the_actual_values(self):
        for metadata in ({"supported_reasoning_efforts": ["A", "B", "A"]},
                         {"capabilities": {"reasoning": {"efforts": ["A", "B"]}}},
                         {"supportedThinkingLevels": ["A", "B"]}):
            self.assertEqual(["A", "B"], _facts(metadata, "gemini")[0]["reasoning_efforts"])
        for invalid in (["high,low"], ["med\nhigh"], ["x" * 81], [False], "high"):
            self.assertNotIn("reasoning_efforts", _facts({"reasoning_efforts": invalid}, "openai_chat")[0])
        self.assertEqual([], _facts({"reasoning_efforts": [], "supported_reasoning_efforts": ["low"]},
                                    "openai_chat")[0]["reasoning_efforts"])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = SettingsStore(temporary.name)
        self.requests = []
        self.catalogue_rows = [{'id':'unfamiliar-2029','name':'Private current model'}]
        self.metadata = {}
        self.fail_metadata = False
        self.show = {'capabilities':['completion','vision','thinking'],
                     'model_info':{'general.architecture':'custom','custom.context_length':65536}}
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def reply(self, body):
                raw=json.dumps(body).encode();self.send_response(200)
                self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            def do_GET(self):
                owner.requests.append(('GET', self.path))
                if self.path.startswith('/models?'):
                    self.reply({'models':[{'name':'models/second','displayName':'Second'}]})
                elif self.path=='/models' and owner.protocol=='gemini':
                    self.reply({'models':[{'name':'models/first','displayName':'First'}],'nextPageToken':'page 2'})
                elif self.path=='/models': self.reply({'data':owner.catalogue_rows})
                elif self.path=='/api/tags': self.reply({'models':[{'name':'selected:latest','size':2048}]})
                elif owner.fail_metadata:
                    self.send_response(503);self.end_headers()
                else: self.reply(owner.metadata)
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                owner.requests.append(('POST',self.path))
                if self.path=='/api/show': self.reply(owner.show)
                else: self.reply({'choices':[{'message':{'content':'{"ok":true}'}}]})
        self.protocol='openai_chat'
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.profile={'id':'catalogue','protocol':self.protocol,'base_url':f'http://127.0.0.1:{self.server.server_port}',
                      'model':'unfamiliar-2029','max_output_tokens':256}
        self.manager=ModelCatalog(temporary.name, lambda:ProviderGateway(self.store.get(),self.store.credentials))

    def test_refresh_updates_names_while_fresh_cache_avoids_network(self):
        first=self.manager.catalog(self.profile,refresh=True)
        self.assertEqual(first['models'][0]['id'],'unfamiliar-2029')
        self.assertFalse(first['cached'])
        calls=len(self.requests)
        self.catalogue_rows=[{'id':'new-model','name':'New current model'}]
        cached=self.manager.catalog(self.profile)
        self.assertTrue(cached['cached']);self.assertEqual(len(self.requests),calls)
        fresh=self.manager.catalog(self.profile,refresh=True)
        self.assertEqual(fresh['models'][0]['id'],'new-model')

    def test_paginated_gemini_catalogue_keeps_every_page(self):
        self.protocol='gemini';self.profile['protocol']='gemini'
        result=self.manager.catalog(self.profile,refresh=True)
        self.assertEqual([m['id'] for m in result['models']],['models/first','models/second'])
        self.assertTrue(result['complete'])
        self.assertIn(('GET','/models?pageToken=page%202'),self.requests)

    def test_unknown_metadata_does_not_invent_reasoning_or_capabilities_from_name(self):
        self.profile['model']='ultra-thinking-vision-latest'
        result=self.manager.capabilities(self.profile)
        self.assertEqual(result['evidence']['vision']['status'],'unknown')
        self.assertEqual(result['evidence']['reasoning_efforts']['status'],'unknown')
        self.assertNotIn('vision',result['capabilities'])
        self.assertNotIn('reasoning_efforts',result['capabilities'])

    def test_ollama_explicit_metadata_reports_vision_and_context_without_guessing_levels(self):
        self.profile.update(protocol='ollama',model='selected:latest')
        result=self.manager.capabilities(self.profile)
        self.assertTrue(result['capabilities']['vision'])
        self.assertTrue(result['capabilities']['thinking'])
        self.assertEqual(result['capabilities']['max_context_tokens'],65536)
        self.assertNotIn('reasoning_efforts',result['capabilities'])
        self.assertEqual(result['evidence']['vision']['source'],'provider_metadata')

    def test_custom_metadata_paths_discover_new_schema_and_negative_capability(self):
        self.metadata={'limits':{'input':10000},'supports':{'vision':False,'efforts':['low','maximum-custom']}}
        self.profile['discovery']={'metadata_path':'/facts/{model}','capability_fields':{
            'max_input_tokens':['limits','input'],'vision':['supports','vision'],
            'reasoning_efforts':['supports','efforts']}}
        result=self.manager.capabilities(self.profile)
        self.assertEqual(result['capabilities']['reasoning_efforts'],['low','maximum-custom'])
        self.assertFalse(result['capabilities']['vision'])
        self.assertEqual(result['evidence']['vision']['status'],'unsupported')
        self.assertEqual(result['capabilities']['max_input_tokens'],10000)

    def test_optional_probe_records_accepted_request_separately_from_metadata(self):
        result=self.manager.capabilities(self.profile,probe=True)
        self.assertEqual(result['evidence']['structured_output']['source'],'synthetic_probe')
        self.assertEqual(result['evidence']['structured_output']['status'],'accepted_by_endpoint')
        self.assertEqual(result['probe_calls'],1)
        self.assertTrue(result['capabilities']['structured_output'])
        self.assertEqual(result['evidence']['reasoning_efforts']['status'],'unknown')

    def test_remote_discovery_obeys_offline_policy_without_network(self):
        self.profile['base_url']='https://example.com/v1'
        result=self.manager.catalog(self.profile,refresh=True)
        self.assertFalse(result['complete'])
        self.assertEqual(result['models'],[])
        self.assertIn('Offline',result['refresh_error'])
        self.assertEqual(self.requests,[])

    def test_partial_catalogue_cannot_replace_a_complete_cached_inventory(self):
        first=self.manager.catalog(self.profile,refresh=True)
        self.catalogue_rows=[{'id':'valid'},{'display_name':'Missing identifier'}]
        failed=self.manager.catalog(self.profile,refresh=True)
        self.assertEqual(failed['models'],first['models'])
        self.assertTrue(failed['stale']);self.assertTrue(failed['cached'])
        self.assertIn('identifier',failed['refresh_error'])
        self.assertEqual(failed['fetched_at'],first['fetched_at'])

    def test_metadata_outage_retains_prior_facts_with_original_timestamp_and_stale_status(self):
        self.metadata={'capabilities':{'vision':True}}
        first=self.manager.capabilities(self.profile,refresh=True)
        self.fail_metadata=True
        failed=self.manager.capabilities(self.profile,refresh=True)
        self.assertTrue(failed['capabilities']['vision'])
        self.assertEqual(failed['fetched_at'],first['fetched_at'])
        self.assertTrue(failed['stale']);self.assertTrue(failed['cached'])
        self.assertIn('503',failed['metadata_error'])

    def test_online_metadata_does_not_require_audit_transmission_consent_but_probe_does(self):
        requests=[]
        def metadata(request):
            requests.append(request)
            return httpx.Response(200,json={'data':[{'id':'current-model'}],'capabilities':{'vision':True}})
        settings={**DEFAULTS,'network_mode':'online','allow_remote_ai':False}
        self.manager.gateway_factory=lambda:ProviderGateway(settings,transport=httpx.MockTransport(metadata))
        self.profile['base_url']='https://provider.example/v1'
        catalog=self.manager.catalog(self.profile,refresh=True)
        self.assertTrue(catalog['complete'])
        capability=self.manager.capabilities(self.profile,refresh=True,probe=True)
        self.assertTrue(capability['capabilities']['vision'])
        self.assertIn('Enable remote AI',capability['probe_error'])
        self.assertEqual([request.method for request in requests],['GET','GET'])
        self.assertTrue(all(not request.content for request in requests))


if __name__=='__main__': unittest.main()
