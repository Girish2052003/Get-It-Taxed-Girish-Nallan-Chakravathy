import json
import unittest

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.providers import ProviderError, ProviderGateway, ProviderUnavailable


class ProviderReleaseTests(unittest.TestCase):
    def profile(self, **kw):
        return {'id': 'test', 'protocol': 'openai_chat', 'base_url': 'http://127.0.0.1:12345/v1',
                'model': 'user-model', 'max_output_tokens': 1234, **kw}

    def test_explicit_chat_token_field_preserves_one_enforced_limit(self):
        bodies = []
        def handle(request):
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={'choices': [{'message': {'content': '{"ok":true}'}}]})
        gateway = ProviderGateway(DEFAULTS, transport=httpx.MockTransport(handle))
        for field in ('max_completion_tokens', 'max_tokens'):
            gateway.test(self.profile(token_limit_parameter=field))
            self.assertEqual(bodies[-1][field], 1234)
            self.assertEqual(set(bodies[-1]) & {'max_tokens', 'max_completion_tokens'}, {field})
        with self.assertRaises(ProviderError):
            gateway.test(self.profile(token_limit_parameter='unbounded'))
        with self.assertRaises(ProviderError):
            gateway.test(self.profile(token_limit_parameter='max_tokens', extra_body={'max_tokens': 999999}))
        self.assertEqual(len(bodies), 2)

    def test_unavailable_transport_distinct_from_invalid_model_proposal(self):
        offline = ProviderGateway(DEFAULTS, transport=httpx.MockTransport(lambda request: httpx.Response(503)))
        with self.assertRaises(ProviderUnavailable):
            offline.test(self.profile())
        malformed = ProviderGateway(DEFAULTS, transport=httpx.MockTransport(lambda request:
            httpx.Response(200, json={'choices': [{'message': {'content': 'This is not JSON'}}]})))
        with self.assertRaises(ProviderError) as caught:
            malformed.test(self.profile())
        self.assertNotIsInstance(caught.exception, ProviderUnavailable)


if __name__ == '__main__':
    unittest.main()
