"""Audit the assistant's declarations against the desktop and actual dispatch code."""
import ast
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from getittaxed import control_catalog
from getittaxed.control_catalog import Operation, OPERATIONS, register
from getittaxed.modes import MODES
from getittaxed.workspace import _FIELDS


ROOT = Path(__file__).resolve().parents[2]


def _strings(node, assignments):
    """Resolve literal methods, named sets and the keys of dispatch tables. Never execute source."""
    if isinstance(node, ast.Name):
        return assignments.get(node.id, set())
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        nodes = node.keys if isinstance(node, ast.Dict) else node.elts
        return {child.value for child in nodes if isinstance(child, ast.Constant) and isinstance(child.value, str)}
    return set()


def _dispatch_methods(source, dispatcher="dispatch"):
    methods = set()
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) or function.name != dispatcher:
            continue
        if not any(arg.arg == "method" for arg in function.args.args):
            continue
        prefixes = {"method": ""}
        assignments = {}
        for node in ast.walk(function):
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                variable, value = node.targets[0].id, node.value
                assignments[variable] = _strings(value, assignments)
                if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
                        and value.func.attr == "removeprefix" and isinstance(value.func.value, ast.Name)
                        and value.func.value.id == "method" and isinstance(value.args[0], ast.Constant)):
                    prefixes[variable] = value.args[0].value
        for node in ast.walk(function):
            if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id in prefixes:
                for target in node.comparators:
                    methods.update(prefixes[node.left.id] + name for name in _strings(target, assignments))
            if isinstance(node, ast.Compare) and isinstance(node.left, ast.Constant):
                for target in node.comparators:
                    if isinstance(target, ast.Name) and target.id in prefixes:
                        methods.update(prefixes[target.id] + name for name in _strings(node.left, assignments))
            if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Name) and node.slice.id in prefixes:
                methods.update(prefixes[node.slice.id] + name for name in _strings(node.value, assignments))
            if isinstance(node, ast.Match) and isinstance(node.subject, ast.Name) and node.subject.id in prefixes:
                for case in node.cases:
                    for part in ast.walk(case.pattern):
                        if isinstance(part, ast.MatchValue):
                            methods.update(prefixes[node.subject.id] + name for name in _strings(part.value, assignments))
    return methods


def _desktop_requests(source):
    # Literal and ternary operation names. Computed suffixes are checked at
    # their destination, where the sub-dispatcher admits the actual actions.
    return set(re.findall(r'\b(?:RequestAsync|StartRunAsync|ChangeRunAsync)\(\s*"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)"', source)) | {
        name for choices in re.findall(r'\b(?:RequestAsync|StartRunAsync|ChangeRunAsync)\([^,;{}\n]*?\?\s*"([a-z0-9_.]+)"\s*:\s*"([a-z0-9_.]+)"', source)
        for name in choices}


class ControlCatalog(unittest.TestCase):
    def test_existing_rpc_dispatchers_have_explicit_permissions(self):
        found = set()
        for path in (ROOT / "engine/getittaxed").rglob("*.py"):
            source = path.read_text(encoding="utf-8-sig")
            if re.search(r"\bdef\s+dispatch\s*\(", source):
                found.update(_dispatch_methods(source))
        self.assertIn("models.local.runtime.install", found)
        self.assertIn("intelligence.alia.source.authorize", found)
        self.assertIn("intelligence.alia.optimize", found)
        self.assertIn("intelligence.provisioning.download", found)
        self.assertIn("memory.import", found)
        self.assertIn("workspace.run", found)
        bridge = ROOT / "engine/getittaxed/control_service.py"
        found.update(_dispatch_methods(bridge.read_text(encoding="utf-8-sig"), "_invoke"))
        self.assertIn("audit.read", found)
        self.assertFalse(found - OPERATIONS.keys(), f"Register new desktop RPC policies: {sorted(found - OPERATIONS.keys())}")
        self.assertFalse(OPERATIONS.keys() - found, f"Missing dispatch handlers: {sorted(OPERATIONS.keys() - found)}")
        self.assertTrue(_FIELDS <= OPERATIONS["workspace.run"].schema["properties"].keys())

    def test_windows_requests_are_registered(self):
        methods = set()
        desktop = ROOT / "desktop/GetItTaxed.Desktop"
        for path in desktop.rglob("*.cs"):
            if {"bin", "obj"}.intersection(path.relative_to(desktop).parts):
                continue
            methods.update(_desktop_requests(path.read_text(encoding="utf-8-sig")))
        self.assertIn("audit.start", methods)
        self.assertTrue({"assistant.pair", "assistant.status", "assistant.disconnect", "assistant.export",
                         "assistant.stop", "assistant.repair"} <= methods)
        self.assertFalse(methods - OPERATIONS.keys(), f"Register new Windows RPC policies: {sorted(methods - OPERATIONS.keys())}")

    def test_new_operation_is_detected_before_registration(self):
        methods = _dispatch_methods('''
def dispatch(method, params):
    action = method.removeprefix("inventory.")
    if action == "forecast":
        return {}
''')
        self.assertEqual({"inventory.forecast"}, methods - OPERATIONS.keys())
        self.assertEqual(methods, _desktop_requests('await client.RequestAsync("inventory.forecast", parameters)'))
        # Registration by trusted engine code should not require plugin changes.
        schema = {"type": "object", "properties": {"days": {"type": "integer"}},
                  "required": ["days"], "additionalProperties": False}
        operation = Operation("inventory.forecast", "Forecast stock levels.", schema, "read")
        with patch.dict(control_catalog._operations):
            register(operation)
            schema["required"].clear()
            self.assertFalse(methods - OPERATIONS.keys())
            chosen = OPERATIONS["inventory.forecast"]
            chosen.validate({"days": 7})
            self.assertTrue(chosen.private)
            with self.assertRaises(ValueError):
                chosen.validate({})
            with self.assertRaises(ValueError):
                register(operation)
            with self.assertRaises(ValueError):
                register(Operation("unreviewed", "Missing boundary.", {}, "read"))

    def test_running_assistant_discovers_and_executes_a_later_service_extension(self):
        from getittaxed.control_service import Control
        from getittaxed.mcp_workspace import ToolError
        from getittaxed.service import Application

        class ExtendedApplication(Application):
            def dispatch(self, method, params):
                if method == "sample.stock_projection":
                    return {"units": params["days"] * 3}
                return super().dispatch(method, params)

        with patch.dict(control_catalog._operations), tempfile.TemporaryDirectory() as temp:
            app = ExtendedApplication(Path(temp) / "state")
            try:
                grant = {"confirmed": True, "full_control": True, "share_results": True}
                client = Control(app, grant, lambda: True)
                limited = Control(app, {**grant, "share_results": False}, lambda: True)
                name = "sample.stock_projection"
                call = {"operation": name, "parameters": {"days": 7}}
                with self.assertRaises(ToolError):
                    client.call("query", call)
                # Registration happens after both clients already exist.
                schema = {"type": "object", "properties": {"days": {"type": "integer"}},
                          "required": ["days"], "additionalProperties": False}
                register(Operation(name, "Check a future inventory forecast.", schema, "read"))
                result = client.call("search", {"query": name})
                self.assertEqual([item["name"] for item in result["operations"]], [name])
                self.assertEqual(client.call("describe", {"operation": name})["inputSchema"], schema)
                self.assertEqual(client.call("query", call), {"units": 21})
                self.assertEqual(limited.call("search", {"query": name})["total"], 0)
                with self.assertRaises(ToolError):
                    limited.call("query", call)
                with self.assertRaises(ToolError):
                    client.call("execute", call)
                with self.assertRaises(ToolError):
                    client.call("query", {"operation": name, "parameters": {"days": False}})
            finally:
                app.shutdown()

    def test_metadata_is_serializable_and_only_describes_reviewed_actions(self):
        for name, operation in OPERATIONS.items():
            with self.subTest(operation=name):
                description = json.loads(json.dumps(operation.describe(), allow_nan=False))
                self.assertEqual(description["name"], name)
                self.assertIn(description["effect"], {"read", "write", "destructive", "local"})
                self.assertEqual(description["inputSchema"]["additionalProperties"], False)
                self.assertTrue(description["description"])
                self.assertIs(type(description["private"]), bool)
                self.assertIs(type(description["network"]), bool)
                description["inputSchema"]["properties"].clear()
                with self.assertRaises(ValueError):
                    operation.validate({"unexpected_extra_parameter": None})
                for field in operation.schema["required"]:
                    with self.assertRaises(ValueError):
                        operation.validate({k: "any" for k in operation.schema["required"] if k != field})
        self.assertNotIn("api_key", OPERATIONS["settings.save"].schema["properties"])
        self.assertEqual({name for name, op in OPERATIONS.items() if op.effect == "local"}, {
            "assistant.connect", "assistant.pair", "assistant.desktop", "intelligence.behavior.activity",
            "assistant.chat.start", "assistant.chat.status", "assistant.chat.stop",
            "assistant.chat.configure", "assistant.chat.pause", "assistant.chat.resume", "assistant.chat.restore",
            "intelligence.provisioning.configure", "updates.automatic.check"})
        for method in ("assistant.disconnect", "assistant.status", "assistant.stop", "assistant.repair",
                       "assistant.export", "credentials.unlock", "updates.automatic.install", "updates.automatic.fetch",
                       "models.local.runtime.import", "models.local.runtime.download", "intelligence.runtime.import",
                       "intelligence.provisioning.download", "intelligence.provisioning.import", "desktop.select"):
            self.assertTrue(OPERATIONS[method].paired_only)
            self.assertTrue(OPERATIONS[method].describe()["paired_only"])
        for method in ("history.delete", "memory.delete", "audit.cancel", "workspace.reset", "updates.rollback"):
            self.assertEqual(OPERATIONS[method].effect, "destructive")
        for method in ("workspace.run", "history.list", "files.list", "run.details", "memory.list", "audit.status"):
            self.assertTrue(OPERATIONS[method].private)
        self.assertEqual(OPERATIONS["workspace.settings"].effect_for({}), "read")
        self.assertEqual(OPERATIONS["workspace.settings"].effect_for({"export_path": "out.json"}), "write")
        self.assertEqual(OPERATIONS["appearance"].effect_for({}), "read")
        self.assertEqual(OPERATIONS["appearance"].effect_for({"values": {"theme": "dark"}}), "write")

    def test_local_grants_and_workbook_transfers_have_separate_policies(self):
        for name in ("audit.workbooks", "audit.read", "audit.status", "control.explain", "workspace.settings"):
            self.assertTrue(OPERATIONS[name].private)
        self.assertFalse(OPERATIONS["desktop.pace"].private)
        self.assertEqual(OPERATIONS["desktop.pace"].effect, "write")
        for value in ("Slow", "Medium", "Fast"):
            OPERATIONS["desktop.pace"].validate({"pace": value})
        with self.assertRaises(ValueError):
            OPERATIONS["desktop.pace"].validate({"pace": "Unsupported"})
        OPERATIONS["audit.workbooks"].validate({"run_id": "selected"})
        OPERATIONS["audit.read"].validate({"run_id": "selected", "artifact_id": 0, "offset": 0})
        with self.assertRaises(ValueError):
            OPERATIONS["audit.read"].validate({"run_id": "selected", "artifact_id": 0, "path": "external.xlsx"})
        with self.assertRaises(ValueError):
            OPERATIONS["intelligence.provisioning.discover"].validate({"url": "https://example.invalid", "consent": True})

    def test_validation_never_coerces_permissions_or_silently_changes_execution_mode(self):
        paths = {"template_path": "workbook.xlsx", "source_path": "data", "output_dir": "results"}
        for mode in MODES:
            OPERATIONS["audit.start"].validate({**paths, "execution_mode": mode})
            OPERATIONS["workspace.run"].validate({"mode": mode, "action": "forecast", "horizon": 6})
        for extra in ({"mode": "hybrid"}, {"execution_mode": "unsupported"}, {"execution_mode": None},
                      {"demonstration": True}, {"guided_output": 1}, {"extra_source_paths": "not-an-array"}):
            with self.assertRaises(ValueError):
                OPERATIONS["audit.start"].validate({**paths, **extra})
        with self.assertRaises(ValueError):
            OPERATIONS["intelligence.events"].validate({"limit": True})
        with self.assertRaises(ValueError):
            OPERATIONS["history.delete"].validate({"run_id": "example", "confirmed": "true"})

    def test_service_accepts_registered_parameters_and_preserves_workspace_settings(self):
        from getittaxed.service import Application
        with tempfile.TemporaryDirectory() as temp:
            app = Application(Path(temp) / "state")
            def dispatch(name, **params):
                OPERATIONS[name].validate(params)
                return app.dispatch(name, params)
            try:
                self.assertEqual(dispatch("hello")["name"], "Get It Taxed")
                for mode in MODES:
                    profile = dispatch("workspace.settings", mode=mode)
                    dispatch("workspace.save", mode=mode, revision=profile["revision"], values={"theme": "dark"})
                    self.assertEqual(dispatch("workspace.settings", mode=mode)["effective"]["theme"], "dark")
                self.assertTrue(dispatch("intelligence.validate", config={"auto_learn": False})["valid"])
                self.assertTrue(dispatch("workspace.capabilities", queries=["SUM"])["operations"])
                self.assertEqual(dispatch("history.list")["runs"], [])
            finally:
                app.shutdown()
