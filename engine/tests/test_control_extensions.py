"""One already initialized plugin, an authentic desktop pipe and new in-process features."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
from queue import Queue
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from getittaxed.assistant_connection import serve_connection
from getittaxed.control_catalog import Operation, OPERATIONS
from getittaxed.control_extensions import FeatureError
from getittaxed.control_pipe import DesktopPipe
from getittaxed.control_service import Control
from getittaxed.control_tools import PREFIX, tools
from getittaxed.mcp_workspace import ToolError
from getittaxed.providers import _validate_shape
from getittaxed.service import Application


def obj(**fields):
    return {"type": "object", "additionalProperties": False, "required": list(fields),
            "properties": {name: {"type": kind} for name, kind in fields.items()}}


class Session:
    """A duplex stdio client keeping the same MCP session open across registry edits."""
    def __init__(self, data, uid):
        self.data, self.uid = data, uid
        self.requests, self.responses = Queue(), Queue()
        self.sequence = 0

    def __enter__(self):
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.server = self.worker.submit(serve_connection, self.data, self.uid, self, self)
        return self

    def __exit__(self, *exc):
        self.requests.put(b"")
        self.worker.shutdown()
        self.server.result()

    def readline(self, limit):
        return self.requests.get(timeout=30)

    def write(self, data):
        self.responses.put(json.loads(data))

    def flush(self):
        pass

    def send(self, method, **params):
        self.sequence += 1
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not method.startswith("notifications/"):
            request["id"] = self.sequence
        self.requests.put(json.dumps(request).encode() + b"\n")
        if "id" in request:
            reply = self.responses.get(timeout=30)
            if reply.get("id") != request["id"]:
                raise AssertionError("Mismatched MCP response")
            return reply["result"]

    def call(self, tool, *, failed=False, **args):
        reply = self.send("tools/call", name=PREFIX + tool, arguments=args)
        if reply["isError"] != failed:
            raise AssertionError(reply)
        return reply["content"][0]["text"] if failed else reply["structuredContent"]


class TrustedFeatureChecks(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name).resolve()
        home = patch.object(Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)
        self.app = Application(self.home / "state")
        self.addCleanup(self.app.shutdown)
        self.registry = self.app.control_extensions
        self.grant = {"confirmed": True, "share_results": True, "full_control": True,
                      "template_path": "", "source_path": "", "output_dir": "", "first_row_headings": False}
        self.op = Operation("synthetic.compute", "Compute an example.", obj(), "read", result_schema=obj())

    def test_feature_lifecycle_after_plugin_initialization(self):
        self.app.control_pipe = DesktopPipe(self.app)
        self.addCleanup(self.app.control_pipe.close)
        self.app.dispatch("assistant.pair", self.grant)
        root = self.home / ".codex/plugins/get-it-taxed"

        def sources():
            return {f.relative_to(root): f.read_bytes() for f in root.rglob("*") if f.is_file()}

        unchanged = sources()
        launch = json.loads((root / "mcp.json").read_bytes())["mcpServers"]["get-it-taxed"]
        with Session(self.app.data_dir, launch["args"][-1]) as plugin:
            plugin.send("initialize", protocolVersion="2025-11-25", capabilities={},
                        clientInfo={"name": "lifecycle", "version": "1"})
            plugin.send("notifications/initialized")
            before = plugin.send("tools/list")
            initial = plugin.call("info")["operation_count"]
            # Generate both operation names and their implementation only after initialization.
            prefix = "stock_" + uuid4().hex
            make, read = prefix + ".project", prefix + ".result"
            self.assertEqual(plugin.call("search", query=prefix)["total"], 0)
            plugin.call("execute", operation=make, failed=True)
            data = {}

            def project(app, p):
                ref = uuid4().hex
                data[ref] = p["units"] - p["sales"]
                return {"reference": ref}

            def result(app, p):
                if p["reference"] not in data:
                    raise FeatureError("missing")
                return {"projected": data[p["reference"]]}

            first = Operation(make, "Project available stock.", obj(units="integer", sales="integer"),
                              "write", dependencies=("hello",), result_schema=obj(reference="string"))
            lookup = Operation(read, "Read one stock projection.", obj(reference="string"), "read",
                               dependencies=(make,), result_schema=obj(projected="integer"),
                               errors={"missing": "Choose a saved projection."})
            self.registry.register(first, project)
            self.registry.register(lookup, result)
            self.assertEqual(plugin.call("info")["operation_count"], initial + 2)
            listed = plugin.call("search", query=prefix)["operations"]
            self.assertEqual([o["name"] for o in listed], [make, read])
            contract = plugin.call("describe", operation=make)
            self.assertEqual(contract["inputSchema"], first.schema)
            self.assertEqual(contract["parameters"], ["units", "sales"])
            self.assertEqual(contract["resultSchema"], first.result_schema)
            self.assertEqual(contract["dependencies"], ["hello"])
            self.assertEqual(contract["execution"]["methods"], [PREFIX + "execute"])
            self.assertEqual(contract["execution"]["result"], "structuredContent")
            spec = plugin.call("describe", operation=read)
            self.assertEqual(spec["execution"]["methods"], [PREFIX + "query"])
            self.assertEqual(spec["dependencies"], [make])
            self.assertIn(spec["errors"]["missing"], plugin.call("query", operation=read,
                          parameters={"reference": "unknown"}, failed=True))
            inputs = {"units": 20, "sales": 7}
            plugin.call("query", operation=make, parameters=inputs, failed=True)
            plugin.call("execute", operation=make, parameters={**inputs, "units": True}, failed=True)
            self.assertEqual(data, {})
            old = plugin.call("execute", operation=make, parameters=inputs)
            self.assertEqual(plugin.call("query", operation=read, parameters=old), {"projected": 13})
            self.assertEqual(self.app.dispatch(read, old), {"projected": 13})

            def replenished(app, p):
                return project(app, {**p, "units": p["units"] + p["incoming"]})

            updated = replace(first, description="Include incoming stock.",
                              schema=obj(units="integer", sales="integer", incoming="integer"))
            self.registry.replace(updated, replenished)
            new = plugin.call("describe", operation=make)
            self.assertGreater(new["revision"], contract["revision"])
            self.assertEqual(new["description"], updated.description)
            self.assertEqual(new["inputSchema"], updated.schema)
            plugin.call("execute", operation=make, parameters=inputs, failed=True)
            current = plugin.call("execute", operation=make, parameters={**inputs, "incoming": 5})
            self.assertEqual(plugin.call("query", operation=read, parameters=current), {"projected": 18})
            self.assertEqual(plugin.call("query", operation=read, parameters=old), {"projected": 13})
            with self.assertRaises(ValueError):
                self.registry.remove(make)
            self.registry.remove(read)
            self.registry.remove(make)
            self.assertEqual(plugin.call("search", query=prefix)["total"], 0)
            plugin.call("describe", operation=read, failed=True)
            plugin.call("query", operation=read, parameters=current, failed=True)
            plugin.call("execute", operation=make, parameters=inputs, failed=True)
            self.assertEqual(plugin.call("info")["operation_count"], initial)
            self.assertEqual(plugin.send("tools/list"), before)
            self.assertEqual(sources(), unchanged)

    def test_all_discoverable_contracts_have_valid_transport_metadata(self):
        transport = tools()
        for op in OPERATIONS.values():
            if op.effect == "local":
                continue
            with self.subTest(operation=op.name):
                details = json.loads(json.dumps(op.describe(), allow_nan=False))
                self.assertEqual(details["parameters"], list(op.schema["properties"]))
                self.assertTrue(details["errors"])
                self.assertTrue(set(details["dependencies"]) <= OPERATIONS.keys())
                for dependency in details["dependencies"]:
                    service = OPERATIONS[dependency]
                    self.assertNotEqual(service.effect, "local")
                    self.assertFalse(service.private and not op.private)
                    self.assertFalse(service.paired_only and not op.paired_only)
                self.assertEqual(details["resultSchema"]["type"], "object")
                self.assertTrue(details["execution"]["methods"])
                for tool in details["execution"]["methods"]:
                    self.assertIn("operation", transport[tool]["inputSchema"]["required"])
                self.assertIn(details["execution"]["fragment"], transport)

    def test_existing_operations_keep_open_result_contracts(self):
        control = Control(self.app, self.grant, lambda: True)
        for operation, field in (
                ("hello", "version"), ("control.health", "capabilities"), ("control.log", "entries"),
                ("appearance", "options"), ("desktop.status", "pages"), ("audit.modes", "modes"),
                ("history.list", "runs"), ("settings.get", "settings"), ("workspace.settings", "effective"),
                ("memory.status", "enabled"), ("memory.list", "entries")):
            with self.subTest(operation=operation):
                args = {"operation": operation}
                schema = control.call("describe", args)["resultSchema"]
                result = control.call("query", args)
                if "json_text" in result:
                    parts = [result["json_text"]]
                    while result["next_offset"] is not None:
                        result = control.call("fragment", {"receipt": result["receipt"],
                                                           "offset": result["next_offset"]})
                        parts.append(result["json_text"])
                    result = json.loads("".join(parts))
                self.assertIn(field, schema["properties"])
                self.assertIn(field, result)
                _validate_shape(result, schema)

    def test_invalid_bounds_stale_revisions_and_offline_policy(self):
        for rule in ({"type": "boolean", "minimum": 1}, {"type": "integer", "minimum": "1"},
                     {"type": "integer", "enum": [True]}, {"type": "array", "items": {}},
                     {"type": "string", "minLength": 5, "maxLength": 1}):
            schema = obj(value="string")
            schema["properties"]["value"] = rule
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                self.registry.register(replace(self.op, schema=schema), lambda app, p: {})
        invoked = []

        def contacted(app, params):
            invoked.append(True)
            return {}

        registered = self.registry.register(replace(self.op, network=True), contacted)
        updated = self.registry.replace(replace(registered, description="Network feature."), contacted)
        self.assertGreater(updated.revision, registered.revision)
        with self.assertRaises(ValueError):
            self.registry.replace(registered, contacted)
        with self.assertRaisesRegex(ToolError, "online access"):
            self.app.dispatch(self.op.name, {})
        self.assertEqual(invoked, [])

    def test_reject_invalid_contracts_collisions_and_unsafe_dependencies(self):
        handler = lambda app, params: {}
        for op in (replace(self.op, name="settings.save"), replace(self.op, effect="local"),
                   replace(self.op, result_schema=None), replace(self.op, schema=obj(x="unknown")),
                   replace(self.op, dependencies=("absent",)), replace(self.op, dependencies=("assistant.pair",)),
                   replace(self.op, dependencies=("history.list",), private=False),
                   replace(self.op, errors={"failed": "Override"})):
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.registry.register(op, handler)
        for invalid in ("exec", None, lambda: {}):
            with self.assertRaises(ValueError):
                self.registry.register(self.op, invalid)
        self.registry.register(self.op, handler)
        with self.assertRaises(ValueError):
            self.registry.register(self.op, handler)
        with self.assertRaises(ValueError):
            self.registry.replace(replace(self.op, private=False), handler)
        self.registry.register(replace(self.op, name="synthetic.next", dependencies=(self.op.name,)), handler)
        with self.assertRaises(ValueError):
            self.registry.replace(replace(self.op, dependencies=("synthetic.next",)), handler)
        with self.assertRaises(ValueError):
            self.registry.remove("hello")
        self.assertNotIn(self.op.name, OPERATIONS)

    def test_confirmed_revision_cannot_be_substituted_or_removed_during_use(self):
        op = replace(self.op, effect="destructive")
        calls = []

        def handler(app, params):
            calls.append("called")
            with self.assertRaises(ValueError):
                self.registry.remove(op.name)
            return {}

        def swap_during_confirmation(operation, params):
            self.registry.replace(op, handler)
            return True

        self.registry.register(op, handler)
        control = Control(self.app, self.grant, lambda: True, confirm=swap_during_confirmation)
        with self.assertRaisesRegex(ToolError, "changed"):
            control.call("execute", {"operation": op.name})
        self.assertEqual(calls, [])
        control.confirm = lambda *args: True
        self.assertEqual(control.call("execute", {"operation": op.name}), {})
        self.assertEqual(calls, ["called"])
        self.registry.remove(op.name)

    def test_isolation_contract_enforcement_and_error_privacy(self):
        schema = obj(level="integer")
        schema["properties"]["level"]["minimum"] = 1
        op = replace(self.op, schema=schema, result_schema=obj(accepted="boolean"))
        self.registry.register(op, lambda app, p: {"accepted": True})
        schema.clear()
        self.registry.get(op.name).schema.clear()
        self.registry.snapshot()[op.name].result_schema.clear()
        valid = {"operation": op.name, "parameters": {"level": 1}}
        private = Control(self.app, {**self.grant, "share_results": False}, lambda: True)
        self.assertEqual(private.call("search", {"query": op.name})["total"], 0)
        with self.assertRaisesRegex(ToolError, "unavailable"):
            private.call("query", valid)
        control = Control(self.app, self.grant, lambda: True)
        self.assertEqual(control.call("query", valid), {"accepted": True})
        with self.assertRaises(ToolError):
            control.call("query", {**valid, "parameters": {"level": 0}})
        with self.assertRaises(ToolError):
            self.app.dispatch(op.name, {"level": False})
        with self.assertRaises(ToolError):
            control.call("execute", {"operation": "extensions.register"})
        with self.assertRaises(ToolError):
            Control(self.app, self.grant, lambda: False).call("query", valid)

        def fail(app, params):
            raise ToolError("sensitive exception")

        original = replace(op, schema=self.registry.get(op.name).schema)
        for handler in (fail, lambda app, p: {"accepted": 1}, lambda app, p: {"accepted": True, "extra": 1}):
            self.registry.replace(original, handler)
            with self.assertRaisesRegex(ToolError, "result validation failed") as caught:
                control.call("query", valid)
            self.assertNotIn("sensitive", str(caught.exception))
        self.registry.remove(op.name)
        self.assertNotIn("sensitive", control.log.read_text(encoding="utf-8"))
