"""Fresh work follows the selected mode. Historical records retain their own commitments."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.__main__ import main
from getittaxed.modes.controller import MODES, ModeViolation, capture_mode, validate_run_mode
from getittaxed.report_review import ReportReviews
from getittaxed.service import Application, _serve_transport
from getittaxed.workspace_settings import Profiles


class NewRequestModes(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / "state"
        self.app = Application(self.state)
        self.addCleanup(self.app.shutdown)
        self.call = self.app.dispatch
        self.paths = dict(source_path=str(self.root / "source"), output_dir=str(self.root / "output"),
                          template_path=str(self.root / "master.xlsx"))

    def audit(self, **params):
        # Exercise admission and the durable settings snapshot. Execution itself
        # is checked by test_three_mode_application with a local protocol double.
        with patch.object(self.app, "_launch") as launch:
            run = self.call("audit.start", {**self.paths, **params})["run_id"]
            launch.assert_called_once_with(run)
        return self.app.record(run)

    def test_missing_mode_fresh_install_never_enters_provider_or_credential_path(self):
        with patch.object(self.app.store.credentials, "status", side_effect=AssertionError), \
                patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError), \
                patch("getittaxed.service.ProviderGateway", side_effect=AssertionError):
            self.assertEqual("deterministic", self.call("workspace.settings", {})["mode"])
            self.assertEqual("deterministic", self.call("workspace.capabilities", {})["mode"])
            self.assertEqual("deterministic", self.call("workspace.run", {"prompt": "help"})["mode"])
            with self.assertRaisesRegex(ValueError, "Choose the file"):
                self.call("workspace.run", {"action": "forecast", "prompt": "Forecast sales"})
            self.assertEqual("deterministic", validate_run_mode(self.audit()))

    def test_saved_default_explicit_overrides_and_restoration(self):
        for i, mode in enumerate(MODES):
            self.call("workspace.save", {"mode": mode, "values": {"run_timeout_seconds": 2000 + i}})
        with patch("getittaxed.service.ProviderGateway") as gateway:
            for default in MODES:
                self.call("workspace.save", {"values": {"default_mode": default}})
                for method in ("workspace.run", "workspace.settings", "workspace.capabilities"):
                    self.assertEqual(default, self.call(method, {})["mode"])
                self.assertEqual(default, validate_run_mode(self.audit()))
                for i, mode in enumerate(MODES):
                    gateway.reset_mock()
                    record = self.audit(execution_mode=mode)
                    self.assertEqual(mode, validate_run_mode(record))
                    self.assertEqual(2000 + i, record["settings"]["run_timeout_seconds"])
                    self.assertEqual(1 if mode == "agentic" else 0, gateway.call_count)
                    self.assertEqual(mode, self.call("workspace.run", {"mode": mode})["mode"])
                self.assertEqual(default, self.call("workspace.settings", {})["effective"]["default_mode"])
            token = self.call("workspace.reset", {"all_modes": True, "preview": True})["preview"]["token"]
            self.call("workspace.reset", {"all_modes": True, "confirmation": token})
            self.assertEqual("deterministic", validate_run_mode(self.audit()))
            self.assertEqual("deterministic", self.call("workspace.run", {})["mode"])

    def test_malformed_requests_never_route_or_create_a_run(self):
        self.call("workspace.save", {"values": {"default_mode": "agentic"}})
        with patch.object(self.app.store.credentials, "status", side_effect=AssertionError), \
                patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError), \
                patch("getittaxed.service.ProviderGateway", side_effect=AssertionError):
            for value in (None, {}, {"execution_mode": "agentic"}, [], 1, True, "", " ", "AUTO", "agentic "):
                with self.subTest(value=value):
                    with self.assertRaises(ValueError):
                        self.audit(execution_mode=value)
                    for method in ("workspace.capabilities", "workspace.run", "workspace.settings",
                                   "workspace.reset", "workspace.save"):
                        with self.assertRaises(ValueError):
                            self.call(method, {"mode": value})
                    with self.assertRaises(ValueError):
                        self.call("workspace.save", {"mode": "hybrid", "copy_from_mode": value, "preview": True})
            for name in ("execution_mode", "mode ", "Mode", "executionMode", "execution-mode"):
                with self.assertRaises(ValueError):
                    self.call("workspace.run", {"mode": "agentic", name: "deterministic"})
            for name in ("mode", "executionMode", "Execution_Mode", "execution-mode"):
                with self.assertRaises(ValueError):
                    self.audit(**{name: "deterministic"})
            for method in ("models.acceptance.start", "demo.start"):
                with self.assertRaises(ValueError):
                    self.call(method, {"execution_mode": "deterministic"})
        self.assertEqual([], self.call("history.list", {})["runs"])

    def test_corrupt_default_and_duplicate_wire_values_fail_closed(self):
        self.call("workspace.save", {"values": {"default_mode": "deterministic"}})
        path = Profiles(self.app).path
        original = json.loads(path.read_text(encoding="utf-8"))
        for raw in ('null', '{}', '"deterministic","default_mode":"agentic"'):
            damaged = json.dumps(original).replace('"default_mode": "deterministic"', '"default_mode": ' + raw)
            path.write_text(damaged, encoding="utf-8")
            with self.assertRaises(ValueError):
                self.audit()
        wire = '{"id":"a","method":"workspace.run","params":{"mode":"deterministic","mode":"agentic"}}'
        output = io.StringIO()
        with patch("getittaxed.service.Application") as app, redirect_stdout(output):
            app.return_value.intelligence = None
            _serve_transport(self.state, [wire])
            app.return_value.dispatch.assert_not_called()
        self.assertIn("Duplicate", json.loads(output.getvalue())["error"]["message"])

    def test_cli_uses_saved_profile_after_restart_and_rejects_repeated_flags(self):
        self.call("workspace.save", {"values": {"default_mode": "hybrid"}})
        self.app.shutdown()
        argv = ["run", "--data-dir", str(self.state), "--template", self.paths["template_path"],
                "--source", self.paths["source_path"], "--output", self.paths["output_dir"]]
        captured = []

        def capture(app, run):
            captured.append(validate_run_mode(app.record(run)))

        with patch.object(Application, "_launch", capture), redirect_stdout(io.StringIO()):
            main(argv)
            main(argv + ["--mode", "deterministic"])
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(argv + ["--mode", "deterministic", "--mode", "agentic"])
        self.assertEqual(["hybrid", "deterministic"], captured)

    def test_correction_inherits_the_original_mode_and_samples_have_fixed_modes(self):
        self.call("workspace.save", {"values": {"default_mode": "agentic"}})
        reviews = ReportReviews(self.app)
        original = self.audit(execution_mode="deterministic")
        review = dict(status="pending", run_id=original["run_id"], report_path="synthetic.xlsx",
                      scope={}, guidance="Reread evidence", category="population",
                      template_sha256="template", source_sha256="source")
        branch = original, None, None, {"template_sha256": "template"}, {"sha256": "source"}
        with patch.object(reviews, "get", return_value=review), patch.object(reviews, "save"), \
                patch.object(reviews, "_branch", return_value=branch), patch.object(self.app, "_launch"), \
                patch("getittaxed.service.ProviderGateway", side_effect=AssertionError):
            followup = reviews.investigate("synthetic")
            self.assertEqual("deterministic", validate_run_mode(self.app.record(followup["run_id"])))
            demo = self.call("demo.start", {})
            self.assertEqual("deterministic", validate_run_mode(self.app.record(demo["run_id"])))
        self.call("workspace.save", {"values": {"default_mode": "deterministic"}})
        with patch.object(self.app, "_launch"), patch("getittaxed.service.ProviderGateway") as gateway:
            sample = self.call("models.acceptance.start", {})
            self.assertEqual("agentic", validate_run_mode(self.app.record(sample["run_id"])))
            gateway.assert_called_once()

    def test_only_unversioned_history_may_use_historical_agentic_fallback(self):
        self.assertEqual("deterministic", capture_mode({}, {})[0])
        self.assertEqual("agentic", validate_run_mode({"settings": {}, "initial_execution_settings": {}}))
        settings = {"execution_mode": "agentic", "execution_mode_contract": 1}
        for field in ("execution_mode", "execution_mode_contract"):
            for value in (None, {}, True, 1.0, ""):
                for layer in ("settings", "initial_execution_settings", "record"):
                    record = {**settings, "settings": dict(settings), "initial_execution_settings": dict(settings)}
                    (record if layer == "record" else record[layer])[field] = value
                    with self.assertRaises(ModeViolation):
                        validate_run_mode(record)
        with self.assertRaises(ModeViolation):
            validate_run_mode({"settings": {}, "initial_execution_settings": settings})
