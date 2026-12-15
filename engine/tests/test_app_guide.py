import unittest
from unittest.mock import patch
from getittaxed.app_guide import ask


class GuideTests(unittest.TestCase):
    def setUp(self):
        self.payload = dict(question="How do I check an update?", instructions="Check online then inspect.",
                            topic="Updates", profile="p", endpoint="https://example.test/v1", model="example")
        gateway = patch("getittaxed.app_guide.ProviderGateway")
        self.addCleanup(gateway.stop)
        self.connection = gateway.start().return_value
        self.connection.role_profile.return_value = {"id": "p", "base_url": self.payload["endpoint"], "model": "example"}

    def test_only_confirmed_question_and_guide_are_in_prompt(self):
        self.connection.request_json.return_value = {"answer": "Check online.", "command": "ignored"}
        self.assertEqual(ask({"private": "never"}, None, {**self.payload, "files": ["never"]}), {"answer": "Check online."})
        args = self.connection.request_json.call_args.args
        self.assertNotIn("never", str(args))
        self.assertIn(self.payload["question"], args[2])

    def test_changed_service_and_private_looking_content_are_rejected(self):
        for change in ({"endpoint": "https://other.invalid"}, {"model": "different"}, {"question": "sk-test"},
                       {"question": "a@b.c"}, {"question": r"C:\accounts"}, {"question": "a " * 202}):
            with self.assertRaises(ValueError):
                ask({}, None, {**self.payload, **change})
        self.connection.request_json.assert_not_called()
