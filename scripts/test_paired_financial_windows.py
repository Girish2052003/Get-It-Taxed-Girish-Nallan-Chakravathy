"""Offline diagnostic contracts only. No weights, external services or native claims."""
from __future__ import annotations

import copy
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import verify_paired_financial_windows as diagnostic
from scripts import financial_local_model, paired_ollama
from engine.tests import test_service_release as fixtures
from getittaxed.demo import create_demo


class PairedFinancialContracts(unittest.TestCase):
    def test_only_large_trial_run_window_changes(self):
        baseline = financial_local_model.LIMITS
        self.assertEqual(baseline["run_timeout_seconds"], 1500)
        self.assertEqual(diagnostic.LIMITS, {**baseline, "run_timeout_seconds": 7200})
        self.assertEqual(diagnostic.LIMITS["run_timeout_seconds"], diagnostic.DEFAULTS["run_timeout_seconds"])
        self.assertIs(diagnostic.INFERENCE, financial_local_model.INFERENCE)
        self.assertEqual(diagnostic.INFERENCE["timeout_seconds"], 720)
        with tempfile.TemporaryDirectory() as work:
            app = diagnostic.Application(Path(work) / "state", recover=False)
            try:
                receipt = {}
                trial = paired_ollama.Trial(app, Path(work), lambda: 60, receipt)
                for bad in (False, True, 0, -1, 7201, 7200.0, "7200"):
                    with self.assertRaises(ValueError):
                        trial.sample(run_seconds=bad)
                self.assertNotIn("sample", receipt)
                initial = app.store.save(fixtures.model_settings(23456, **diagnostic.LIMITS))
                observed = []
                def stop_before_request(operation):
                    observed.append((operation, app.store.get()["run_timeout_seconds"]))
                    raise RuntimeError("offline settings test")
                with patch.object(trial, "call", side_effect=stop_before_request):
                    trial.sample()
                self.assertEqual(observed, [(diagnostic.SAMPLE, 1500)])
                self.assertEqual(receipt["sample"]["budget_seconds"], 1500)
                self.assertEqual(app.store.get(), initial)
            finally:
                app.shutdown()

    def test_outer_deadline_bounds_without_provisioning(self):
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ), \
                patch.object(diagnostic, "run") as run, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            for value in (None, 120, 3600, 8100, 119, 8101):
                path = Path(work) / f"budget-{value}.json"
                args = ["trial", "--evidence", str(path)]
                if value is not None:
                    args += ["--timeout-seconds", str(value)]
                run.reset_mock()
                with patch("sys.argv", args):
                    if value in (119, 8101):
                        with self.assertRaises(SystemExit):
                            diagnostic.main()
                        run.assert_not_called()
                        self.assertFalse(path.exists())
                    else:
                        diagnostic.main()
                        self.assertEqual(run.call_args.args[1], value or 8100)
                        self.assertEqual(json.loads(path.read_text())["outer_timeout_seconds"], value or 8100)

    def test_vendor_home_and_limits_restored_on_failure(self):
        names = ("HOME", "USERPROFILE", "OLLAMA_NO_CLOUD", "OMP_NUM_THREADS", "OLLAMA_NUM_PARALLEL",
                 "OLLAMA_MAX_LOADED_MODELS", "OLLAMA_CONTEXT_LENGTH")
        before = {name: os.environ.get(name) for name in names}
        with tempfile.TemporaryDirectory() as work, self.assertRaises(RuntimeError):
            with diagnostic.vendor_home(work):
                self.assertEqual(os.environ["HOME"], work)
                self.assertEqual(os.environ["USERPROFILE"], work)
                self.assertEqual(os.environ["OLLAMA_NO_CLOUD"], "1")
                raise RuntimeError("interrupted")
        self.assertEqual({name: os.environ.get(name) for name in names}, before)

    def test_pins_are_independent_and_large_model_is_test_only(self):
        self.assertIs(diagnostic.PIN, diagnostic.MODELS["qwen3-4b"])
        self.assertIs(diagnostic.PIN["test_only"], True)
        self.assertIs(diagnostic.PIN["app_default"], False)
        self.assertNotEqual(diagnostic.PIN["sha256"], paired_ollama.TEST_MODEL["sha256"])
        self.assertNotEqual(diagnostic.MODEL, paired_ollama.MODEL)
        self.assertEqual(paired_ollama.TEST_MODEL, diagnostic.MODELS["qwen3-0.6b"])

    def test_no_provisioning_on_an_unsupported_host(self):
        with patch.object(diagnostic, "architecture_info", return_value={"system": "Linux"}), \
                patch.object(diagnostic, "provision") as provision:
            with self.assertRaises((diagnostic.DiagnosticError, RuntimeError)):
                diagnostic.run({}, 120, None)
            provision.assert_not_called()

    def test_preflight_must_be_only_keyless_4b_loopback_for_every_role(self):
        profile = {"id": "test", "model": diagnostic.MODEL, "base_url": "http://127.0.0.1:23456",
                   "protocol": "ollama", "managed_local": True,
                   "credential_state": "missing", "has_api_key": False}
        settings = {"profiles": [profile], "roles": dict.fromkeys(("planner", "verifier", "repair"), "test"),
                    "network_mode": "offline", "allow_remote_ai": False}
        diagnostic.validate_profile(settings, 23456)
        for override in ({"model": paired_ollama.MODEL}, {"managed_local": False}, {"has_api_key": True},
                         {"credential_state": "locked"}, {"api_key": ""}, {"protocol": "openai_chat"},
                         {"base_url": "http://127.0.0.1:11434"}, {"base_url": "https://example.invalid"}):
            with self.assertRaises(diagnostic.DiagnosticError):
                diagnostic.validate_profile({**settings, "profiles": [{**profile, **override}]}, 23456)
        for override in ({"network_mode": "online"}, {"allow_remote_ai": True}, {"roles": {}}):
            with self.assertRaises((AssertionError, diagnostic.DiagnosticError)):
                diagnostic.validate_profile({**settings, **override}, 23456)

    def test_paired_saved_workbooks_from_protocol_double_are_insufficient(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            source = root / "input"
            source.mkdir()
            app = diagnostic.Application(root / "state", recover=False)
            try:
                grant = {}
                trial = paired_ollama.Trial(app, source, lambda: 60, grant)
                proposal = json.loads(Path(create_demo(root / "oracle")["plan_path"]).read_text())
                result = {"paired_control": grant}
                with fixtures.planner_server(proposal) as (port, state):
                    app.store.save(fixtures.model_settings(port, **financial_local_model.LIMITS))
                    diagnostic.collect_sample(trial, result)
                self.assertEqual(grant["sample"]["budget_seconds"], 7200)
                settings = app.record(result["audit"]["run_id"])["settings"]
                self.assertEqual({key: settings[key] for key in diagnostic.LIMITS}, diagnostic.LIMITS)
                self.assertEqual(app.store.get()["run_timeout_seconds"], 1500)
                self.assertEqual(grant["calls"].count("models.acceptance.start"), 1)
                self.assertIn("run.details", grant["calls"])
                self.assertTrue(result["audit"]["independent_check"]["passed"])
                self.assertEqual(len(result["audit"]["responses"]), len(state["requests"]))
                self.assertFalse(grant["sample"]["passed"])
                self.assertNotIn(str(root), json.dumps(result))
                result.update(owned_runtime_stopped=True, isolated_runtime_removed=True)
                self.assertFalse(diagnostic.claim_supported(result))
                # Even a claimed completion cannot turn another provider into Ollama.
                inconsistent = copy.deepcopy(result)
                inconsistent["paired_control"].update(calls=sorted(diagnostic.REQUIRED),
                                                      completed=sorted(diagnostic.REQUIRED))
                inconsistent["paired_control"]["sample"]["passed"] = True
                self.assertFalse(diagnostic.claim_supported(inconsistent))
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
