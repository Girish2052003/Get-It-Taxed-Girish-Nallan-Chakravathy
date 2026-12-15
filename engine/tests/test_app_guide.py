import json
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

    def test_follow_up_is_explicit_bounded_and_stateless(self):
        self.connection.request_json.return_value = {"answer": "Choose Inspect package."}
        previous = {"topic": "Update the app step 1", "question": "Can I use a saved package?",
                    "answer": "Use Import package."}
        follow_up = {**self.payload, "question": "What comes after that?", "include_previous": True,
                     "previous": previous, "history": [{"user": "private draft"}], "run": "private run"}
        ask({}, None, follow_up)
        args = self.connection.request_json.call_args.args
        self.assertEqual(json.loads(args[2]), {"topic": "Updates", "question": follow_up["question"],
                                               "previous": previous})
        self.assertNotIn("private draft", str(args))
        self.assertNotIn("private run", str(args))
        self.assertNotIn(previous["answer"], args[1])
        ask({}, None, self.payload)
        self.assertNotIn("previous", json.loads(self.connection.request_json.call_args.args[2]))

    def test_no_extra_or_unconfirmed_context_can_be_sent(self):
        turn = {"topic": "Updates", "question": "May I import?", "answer": "Choose Import package."}
        for change in ({"previous": turn}, {"previous": turn, "include_previous": 1}, {"include_previous": True},
                       {"include_previous": True, "previous": [turn]}, {"include_previous": True, "previous": {}},
                       *({"include_previous": True, "previous": {**turn, **extra}} for extra in (
                           {"files": []}, {"answer": "a " * 301}, {"question": "test@example.test"},
                           {"answer": "Visit https://example.test"}, {"topic": "private.xlsx"}))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                ask({}, None, {**self.payload, **change})
        self.connection.request_json.assert_not_called()

    def test_guide_rejects_accidental_pastes_in_every_prompt_field(self):
        for field in ("topic", "question", "instructions"):
            for value in ("My password = example", "API key: example", "/home/example", "C:/users/example", "data.csv",
                          "example@example.test", "abc\x00def"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    ask({}, None, {**self.payload, field: value})
        self.connection.request_json.assert_not_called()

    def test_only_plain_bounded_answer_is_returned(self):
        for response in ("", "Read https://example.test", "Use sample.xlsx", "contact@example.test"):
            self.connection.request_json.return_value = {"answer": response}
            with self.subTest(response=response), self.assertRaises(ValueError):
                ask({}, None, self.payload)
        self.connection.request_json.return_value = {"answer": "word " * 600, "command": "ignored"}
        answer = ask({}, None, self.payload)
        self.assertEqual(list(answer), ["answer"])
        self.assertEqual(len(answer["answer"]), 2400)
