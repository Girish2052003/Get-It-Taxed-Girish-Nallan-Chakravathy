import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from getittaxed.config import DEFAULTS
from getittaxed.modes.controller import (ModeViolation, capture_mode, catalog,
    execution_boundary, mode_of, require_agents, validate_run_mode)
from getittaxed.providers import ProviderGateway


class ExecutionModeBoundaryTests(unittest.TestCase):
    def test_legacy_defaults_and_explicit_modes(self):
        self.assertEqual("agentic", mode_of({}))
        self.assertEqual("agentic", validate_run_mode({"settings": {}}))
        self.assertEqual(3, len(catalog()["modes"]))
        for value in ("", "automatic", True, 1, [], {}):
            with self.subTest(value=value):
                if value == {}:
                    continue
                with self.assertRaises(ValueError):
                    mode_of(value)

    def test_capture_does_not_change_global_provider_settings(self):
        settings = copy.deepcopy(DEFAULTS)
        selected, captured = capture_mode({"execution_mode": "deterministic"}, settings)
        self.assertEqual("deterministic", selected)
        self.assertNotIn("execution_mode", settings)
        record = {"execution_mode": selected, "execution_mode_contract": 1,
                  "settings": captured, "initial_execution_settings": copy.deepcopy(captured)}
        self.assertEqual(selected, validate_run_mode(record))
        record["settings"]["execution_mode"] = "agentic"
        with self.assertRaises(ModeViolation):
            validate_run_mode(record)

    def test_nested_or_recreated_gateway_cannot_escape_determinism(self):
        credentials = Mock()
        transport = Mock()
        with execution_boundary("deterministic"):
            with execution_boundary("agentic"):
                with self.assertRaises(ModeViolation):
                    require_agents({})
                gateway = ProviderGateway(copy.deepcopy(DEFAULTS), credentials, transport=transport)
                with self.assertRaises(ModeViolation):
                    gateway.role_profile("planner")
                with self.assertRaises(ModeViolation):
                    gateway._http("GET", "http://localhost:9999", {"protocol": "ollama"}, ai=False)
        credentials.get.assert_not_called()
        transport.handle_request.assert_not_called()
        require_agents({})

    def test_deterministic_settings_block_even_without_outer_boundary(self):
        gateway = ProviderGateway({**DEFAULTS, "execution_mode": "deterministic"})
        with self.assertRaises(ModeViolation):
            gateway.prepare_json_request("planner", "system", "user", {"type": "object"},
                profile={"protocol": "ollama", "model": "unused", "base_url": "http://localhost"})

    def test_agent_planner_admission_is_blocked_before_checkpoint_io(self):
        from getittaxed.planning import TemplatePlanner
        gateway = Mock(settings={"execution_mode": "deterministic"})
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ModeViolation):
                TemplatePlanner(gateway, Path(directory))
            self.assertEqual([], list(Path(directory).iterdir()))


if __name__ == "__main__":
    unittest.main()
