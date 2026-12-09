"""Preserve upstream ownership guarantees through the supervised readiness gate.

The merged implementation replaces the dbus-send/status polling loop with a
bounded child. Unique-name/PID RPC checks are exercised in test_keyring_startup_gate.
These checks cover the parent's admission of that child's actual ownership result.
"""
import json
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts import verify_native_credentials as gate


class NativeCredentialReadinessTests(unittest.TestCase):
    def process(self, exits=None):
        return SimpleNamespace(pid=123, poll=Mock(side_effect=exits, return_value=None))

    def receipt(self, **changes):
        return {"owner_pid": 123, "owner_unique_name": ":1.42",
                "registration_observed_without_activation": True,
                "readiness_probed_on_unique_owner_with_deadline": True, **changes}

    def invoke(self, process, receipt):
        reply = subprocess.CompletedProcess([], 0, json.dumps(receipt), "")
        with patch.object(gate.subprocess, "run", return_value=reply) as run:
            result = gate.wait_owned_secret_service(process, timeout=1)
        return result, run

    def test_owner_probe_runs_as_a_bounded_child_with_no_secret_input(self):
        result, run = self.invoke(self.process(), self.receipt())
        self.assertEqual(result["owner_pid"], 123)
        arguments = run.call_args.args[0]
        self.assertEqual(arguments[-4:], ["--probe-keyring-owner", "123", "--probe-timeout", "1"])
        self.assertEqual(run.call_args.kwargs["timeout"], 1)
        self.assertNotIn("input", run.call_args.kwargs)

    def test_absence_or_failed_probe_cannot_be_accepted_as_available(self):
        with patch.object(gate.subprocess, "run", side_effect=subprocess.CalledProcessError(1, [])), \
             self.assertRaisesRegex(RuntimeError, "not ready"):
            gate.wait_owned_secret_service(self.process())

    def test_rival_owner_receipt_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "ownership evidence"):
            self.invoke(self.process(), self.receipt(owner_pid=456))

    def test_ownership_check_cannot_be_omitted_from_successful_child_output(self):
        for field in ("registration_observed_without_activation", "readiness_probed_on_unique_owner_with_deadline"):
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, "ownership evidence"):
                self.invoke(self.process(), self.receipt(**{field: False}))

    def test_daemon_exit_after_child_result_cannot_pass(self):
        with self.assertRaisesRegex(RuntimeError, "exited during"):
            self.invoke(self.process(exits=[None, 0]), self.receipt())

    def test_daemon_exit_rejected_without_query(self):
        with patch.object(gate.subprocess, "run") as query, self.assertRaisesRegex(RuntimeError, "exited"):
            gate.wait_owned_secret_service(self.process(exits=[1]))
        query.assert_not_called()
