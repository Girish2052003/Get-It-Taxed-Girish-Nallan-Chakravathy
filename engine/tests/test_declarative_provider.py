"""Arbitrary synchronous JSON API mapping, tested against a real loopback server."""
import copy
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from getittaxed.config import DEFAULTS, ConfigurationError, SettingsStore
from getittaxed.providers import ProviderError, ProviderGateway


class DeclarativeProviderTests(unittest.TestCase):
    def setUp(self):
        self.observed = []
        observed = self.observed
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                observed.append((self.path, body, dict(self.headers)))
                data = json.dumps({'answer': {'payload': '{"ok":true}'}}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.profile = {
            'id': 'new-protocol', 'name': 'Private schema', 'protocol': 'json_http',
            'base_url': f'http://127.0.0.1:{self.server.server_port}', 'model': 'user-model',
            'max_output_tokens': 456, 'api_key': 'test-only-key',
            'adapter': {
                'path': '/custom/infer',
                'request': {'selected': {'$input': 'model'}, 'instructions': {'$input': 'system'},
                            'request': {'$input': 'user'}, 'limits': {'output': {'$input': 'max_output_tokens'}},
                            'schema': {'$input': 'schema'}, 'sampling': {'mode': 'precise'}},
                'response_path': ['answer', 'payload'], 'api_key_header': 'X-Private-Key', 'api_key_prefix': ''
            }
        }

    def test_new_provider_schema_executes_without_python_adapter_or_budget_override(self):
        gateway = ProviderGateway(DEFAULTS)
        result = gateway.test(self.profile)
        self.assertTrue(result['ok'])
        path, body, headers = self.observed[0]
        self.assertEqual(path, '/custom/infer')
        self.assertEqual(body['selected'], 'user-model')
        self.assertEqual(body['limits']['output'], 456)
        self.assertEqual(body['sampling'], {'mode': 'precise'})
        self.assertIn('schema', body['instructions'])
        self.assertEqual(headers['X-Private-Key'], 'test-only-key')
        self.assertEqual(gateway.budget.snapshot()['calls'], 1)

    def test_adapter_cannot_send_to_another_host_or_omit_system_or_budget(self):
        for change in ({'path': '//outside.example/steal'}, {'path': 'https://outside.example'},
                       {'request': {'messages': {'$input': 'user'}}}, {'response_path': '__import__("os")'},
                       {'api_key_header': 'Host'}, {'request': {'$input': 'unknown'}}):
            with self.subTest(change=change):
                profile = copy.deepcopy(self.profile)
                profile['adapter'].update(change)
                with self.assertRaises((ConfigurationError, ProviderError)):
                    ProviderGateway(DEFAULTS).test(profile)
        self.assertEqual(self.observed, [])

    @patch.dict(os.environ, {"GETITTAXED_DEVELOPMENT_CREDENTIALS": "memory"})
    def test_settings_validate_adapter_and_keep_key_out_of_saved_json(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(directory)
            saved = store.save({**DEFAULTS, 'profiles': [self.profile], 'roles': {'planner': self.profile['id']}})
            self.assertEqual(saved['profiles'][0]['adapter']['path'], '/custom/infer')
            self.assertNotIn('test-only-key', store.path.read_text())
            invalid = copy.deepcopy(saved)
            invalid['profiles'][0]['adapter']['path'] = '/infer?token=secret'
            with self.assertRaises(ConfigurationError):
                store.save(invalid)

    @patch.dict(os.environ, {"GETITTAXED_DEVELOPMENT_CREDENTIALS": "memory"})
    def test_validate_only_does_not_change_saved_settings_or_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(directory)
            original = {**DEFAULTS, 'profiles': [copy.deepcopy(self.profile)], 'roles': {'planner': self.profile['id']}}
            store.save(original)
            stored_bytes = store.path.read_bytes()
            candidate = copy.deepcopy(original)
            candidate['profiles'][0]['api_key'] = 'replacement-test-key'
            candidate['profiles'][0]['model'] = 'new-user-model'
            preview = store.save(candidate, validate_only=True)
            self.assertEqual(preview['profiles'][0]['model'], 'new-user-model')
            self.assertNotIn('replacement-test-key', json.dumps(preview))
            self.assertEqual(store.path.read_bytes(), stored_bytes)
            self.assertEqual(store.credentials.get(self.profile['id']), 'test-only-key')


if __name__ == '__main__':
    unittest.main()
