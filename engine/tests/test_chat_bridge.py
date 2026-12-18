"""Real IPv4 loopback, synthetic desktop state and no Internet dependency."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from getittaxed import __version__, chat_bridge
from getittaxed.assistant_connection import _selection
from getittaxed.control_catalog import Operation
from getittaxed.service import Application


class _UnusedPipe:
    """Stand in for Windows named pipes on non-Windows test hosts.

    The bridge under test always binds and handles real IPv4 TCP requests.
    """
    def __init__(self, *args, **kwargs):
        self.closed = threading.Event()

    def accept(self):
        self.closed.wait()
        raise EOFError()

    def close(self):
        self.closed.set()


class ChatBridgeTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        home = Path(work.name).resolve()
        replacement = patch.object(Path, "home", return_value=home)
        replacement.start()
        self.addCleanup(replacement.stop)
        if os.name != "nt":
            self.enterContext(patch("getittaxed.control_pipe.Listener", _UnusedPipe))
        self.app = Application(home / "state")
        self.addCleanup(self.app.shutdown)
        self.pairing = dict(full_control=True, share_results=True, confirmed=True,
                            first_row_headings=False, template_path="", source_path="", output_dir="")
        self.selection = _selection(self.app.data_dir)

    def start(self, **options):
        result = self.app.dispatch("assistant.chat.start", {"confirmed": True, **options})
        self.assertEqual(set(result), {"active", "url"})
        self.assertTrue(result["active"])
        origin, fragment = result["url"].split("/#bridge=")
        self.assertEqual(origin, options.get("site_origin", "https://get-it-taxed-chat.opalescentsaffron256.chatgpt.site"))
        port, self.secret = fragment.split(".")
        self.port = int(port)
        self.assertEqual(("127.0.0.1", self.port), self.app.chat_bridge.server_address)
        self.assertRegex(self.secret, r"^[A-Za-z0-9_-]{43}$")

    def connect(self):
        self.app.start_desktop_assistant()
        self.app.dispatch("assistant.pair", self.pairing)
        self.start()

    def status(self):
        return self.app.dispatch("assistant.chat.status", {})

    def unverified(self, active):
        return {"version": __version__, "active": active, "connected": False, "site_origin": chat_bridge.ORIGIN,
                "last_contact_utc": "", "tool_success_recent": False, "last_verified_utc": ""}

    def fetch(self, path="/v1/ping", body=None, *, method="POST", changes=None, extra=()):
        client = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            if not isinstance(body, bytes):
                body = json.dumps({} if body is None else body).encode()
            headers = {"Host": f"127.0.0.1:{self.port}", "Origin": chat_bridge.ORIGIN}
            if method == "POST":
                headers.update({"Authorization": "Bearer " + self.secret, "Content-Type": "application/json",
                                "Content-Length": str(len(body))})
            headers.update(changes or {})
            client.putrequest(method, path, skip_host=True)
            for key, value in [*headers.items(), *extra]:
                if value is not None:
                    client.putheader(key, value)
            client.endheaders(body if method == "POST" else None)
            response = client.getresponse()
            data = response.read()
            return response.status, response.headers, json.loads(data) if data else None
        finally:
            client.close()

    def call(self, tool, args=None, uid=None):
        status, _, reply = self.fetch("/v1/call", {"name": "get_it_taxed_" + tool, "arguments": args or {},
                                                   "id": uid or str(uuid4())})
        return status, reply

    def test_requires_fresh_local_consent_and_an_active_paired_desktop(self):
        self.assertEqual(self.status(), self.unverified(False))
        self.app.dispatch("assistant.pair", self.pairing)
        with self.assertRaises(ValueError):
            self.start()  # A background application instance cannot open a port.
        self.app.start_desktop_assistant()
        for params in ({}, {"confirmed": False}, {"confirmed": 1}, {"confirmed": True, "port": 8000}):
            with self.assertRaises(ValueError):
                self.app.dispatch("assistant.chat.start", params)
        self.app.dispatch("assistant.connect", self.pairing)
        with self.assertRaises(ValueError):
            self.start()  # Legacy ZIP grant does not include autonomous access.
        self.app.dispatch("assistant.disconnect", {"confirmed": True})
        with self.assertRaises(ValueError):
            self.start()

    def test_browser_preflight_and_ping_never_expose_private_fields(self):
        self.connect()
        self.assertEqual(self.status(), self.unverified(True))
        preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Private-Network": "true",
                     "Access-Control-Request-Headers": "authorization, content-type"}
        status, headers, body = self.fetch(method="OPTIONS", changes=preflight)
        self.assertEqual((status, body), (204, None))
        self.assertEqual(headers["Access-Control-Allow-Origin"], chat_bridge.ORIGIN)
        self.assertEqual(headers["Access-Control-Allow-Private-Network"], "true")
        self.assertEqual(headers["Access-Control-Allow-Headers"], "authorization,content-type")
        self.assertNotIn("Access-Control-Allow-Credentials", headers)
        self.assertFalse(self.status()["connected"])
        status, headers, body = self.fetch()
        self.assertEqual((status, body), (200, {"version": __version__}))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Access-Control-Allow-Origin"], chat_bridge.ORIGIN)
        contact = self.status()
        self.assertIsNotNone(datetime.fromisoformat(contact["last_contact_utc"]).tzinfo)
        self.assertEqual(contact, {**self.unverified(True), "connected": True,
                                   "last_contact_utc": contact["last_contact_utc"]})
        status, info = self.call("info")
        self.assertEqual(status, 200)
        self.assertTrue(info["result"]["autonomous"])
        self.assertNotIn("selection", info["result"])
        self.assertNotIn(self.secret, json.dumps(info))
        grant = json.loads(self.selection.read_bytes())
        for key in ("owner", "pipe_secret", "id"):
            self.assertNotIn(grant[key], json.dumps(info))
        for path in self.selection.parent.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.secret.encode(), path.read_bytes())

    def test_confirmed_origin_is_pinned_for_both_preflight_and_calls_and_saved_only_for_display(self):
        self.connect()
        custom = "https://get-it-taxed-chat-12.owner7.chatgpt.site"
        other = "https://get-it-taxed-chat.other9.chatgpt.site"
        preference = self.selection.parent / "chat-origin.json"
        self.start(site_origin=custom)
        self.assertEqual(json.loads(preference.read_bytes()), {"site_origin": custom})
        self.assertEqual(self.status()["site_origin"], custom)
        preflight = {"Access-Control-Request-Method": "POST"}
        for origin in (chat_bridge.ORIGIN, other):
            for method, headers in (("OPTIONS", preflight), ("POST", {})):
                code, received, _ = self.fetch(method=method, changes={**headers, "Origin": origin})
                self.assertEqual(code, 403)
                self.assertNotIn("Access-Control-Allow-Origin", received)
        self.assertFalse(self.status()["connected"])
        for method, headers, expected in (("OPTIONS", preflight, 204), ("POST", {}, 200)):
            code, received, _ = self.fetch(method=method, changes={**headers, "Origin": custom})
            self.assertEqual(code, expected)
            self.assertEqual(received["Access-Control-Allow-Origin"], custom)
        preference.write_text(json.dumps({"site_origin": other}))
        self.assertEqual(self.status()["site_origin"], custom)
        self.assertEqual(self.fetch(changes={"Origin": other})[0], 403)
        self.assertEqual(self.fetch(changes={"Origin": custom})[0], 200)
        self.start(site_origin=other)
        self.assertEqual(self.app.dispatch("assistant.chat.stop", {})["site_origin"], other)
        self.assertFalse(self.status()["active"])
        self.assertEqual(self.status()["site_origin"], other)
        with self.assertRaises(ValueError):
            self.app.dispatch("assistant.chat.start", {"site_origin": other})
        self.assertFalse(self.status()["active"])
        self.start()  # A saved choice cannot silently change default authority.
        self.assertEqual(self.status()["site_origin"], chat_bridge.ORIGIN)
        self.assertEqual(self.fetch(changes={"Origin": other})[0], 403)
        self.assertEqual(self.fetch()[0], 200)

    def test_reject_ambiguous_origins_and_ignore_damaged_preferences(self):
        self.connect()
        default = chat_bridge.ORIGIN
        prefix = "https://get-it-taxed-chat"
        for value in (None, True, 1, [], {}, "", " " + default, default + "\n", default + "/",
                      default + ":443", default + "/path", default + "?q=1", default + "#bridge=1",
                      default.replace("https:", "http:"), default.upper(), default + ".example.org",
                      default.replace("https://", "https://user@"), prefix + ".two.labels.chatgpt.site",
                      prefix + ".INVALID.chatgpt.site", prefix + ".tést.chatgpt.site",
                      prefix + "-1a.test.chatgpt.site", prefix + "-.test.chatgpt.site",
                      prefix + ".a-b.chatgpt.site", prefix + "." + "a" * 64 + ".chatgpt.site",
                      prefix + "-" + "1" * 46 + ".test.chatgpt.site"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.app.dispatch("assistant.chat.start", {"confirmed": True, "site_origin": value})
        self.assertTrue(self.status()["active"])
        self.app.dispatch("assistant.chat.stop", {})
        preference = self.selection.parent / "chat-origin.json"
        for contents in ("bad", "{}", "[]", '{"site_origin":"http://invalid"}',
                         '{"site_origin":"https://get-it-taxed-chat.mine.chatgpt.site","extra":0}'):
            preference.write_text(contents)
            self.assertEqual(self.status(), self.unverified(False))

    def test_browser_contact_and_success_expire_independently_and_never_report_local_activity(self):
        self.connect()
        self.assertFalse(self.call("info", {"invalid": True})[1]["ok"])
        self.assertTrue(self.status()["connected"])
        self.assertFalse(self.status()["tool_success_recent"])
        self.assertFalse(self.status()["last_verified_utc"])
        self.assertTrue(self.call("query", {"operation": "audit.modes"})[1]["ok"])
        state = self.status()
        self.assertTrue(state["tool_success_recent"])
        self.assertIsNotNone(datetime.fromisoformat(state["last_verified_utc"]).tzinfo)
        self.assertNotIn(self.secret, json.dumps(state))
        local = self.app.dispatch("assistant.status", {})
        self.assertFalse(local["plugin_contact_recent"])
        self.assertFalse(local["tool_success_recent"])
        bridge = self.app.chat_bridge
        bridge.last_contact = (time.monotonic() - 91, state["last_contact_utc"])
        self.assertFalse(self.status()["connected"])
        self.assertTrue(self.status()["tool_success_recent"])
        bridge.last_verified = (time.monotonic() - 121, state["last_verified_utc"])
        self.assertEqual(self.fetch()[0], 200)
        self.assertTrue(self.status()["connected"])
        self.assertFalse(self.status()["tool_success_recent"])
        self.assertEqual(self.status()["last_verified_utc"], state["last_verified_utc"])
        self.start()
        self.assertEqual(self.status(), self.unverified(True))
        self.assertTrue(self.call("info")[1]["ok"])
        self.assertTrue(self.status()["tool_success_recent"])
        self.assertEqual(self.app.dispatch("assistant.chat.stop", {}), self.unverified(False))

    def test_denies_foreign_origins_credentials_nonlocal_hosts_and_bad_inputs(self):
        self.connect()
        for change in ({"Origin": None}, {"Origin": "null"}, {"Origin": chat_bridge.ORIGIN + ".example.org"},
                       {"Host": "localhost:" + str(self.port)}, {"Host": "127.0.0.1"}, {"Host": None},
                       {"Authorization": None}, {"Authorization": "Bearer invalid"}, {"Cookie": "x=1"},
                       {"Transfer-Encoding": "chunked"}):
            code, headers, _ = self.fetch(changes=change)
            self.assertEqual(code, 403)
            self.assertNotIn("Access-Control-Allow-Origin", headers)
        for key in ("Host", "Origin", "Authorization"):
            self.assertEqual(self.fetch(extra=[(key, "duplicate")])[0], 403)
        for path in ("/", "/v1/ping?token=untrusted", "//v1/ping", "/v1/unknown"):
            self.assertEqual(self.fetch(path)[0], 403)
        for header in ({"Content-Type": "text/plain"}, {"Content-Length": "1048577"}):
            self.assertEqual(self.fetch(changes=header)[0], 400)
        for value in (b'{"id":"x","id":"y"}', b'[]', b'{"value":NaN}', b'null', b'not-json',
                      {"name":"get_it_taxed_info","id":"x","arguments":{}}):
            self.assertEqual(self.fetch("/v1/call", value)[0], 400)
        self.assertEqual(self.call("unknown")[0], 400)
        self.assertFalse(self.status()["connected"])
        self.assertFalse(self.call("info", {"unexpected": True})[1]["ok"])
        self.assertEqual(self.call("search", {"query": "assistant.chat."})[1]["result"]["total"], 0)
        for action in ("start", "status", "stop"):
            self.assertFalse(self.call("execute", {"operation": "assistant.chat." + action})[1]["ok"])

    def test_discovery_reads_writes_and_live_additions_use_the_same_desktop(self):
        self.connect()
        self.assertTrue(self.call("search", {"query": "audit.modes"})[1]["result"]["total"])
        self.assertEqual(self.call("describe", {"operation": "audit.modes"})[1]["result"]["effect"], "read")
        self.assertEqual(self.call("query", {"operation": "audit.modes"})[1]["result"],
                         self.app.dispatch("audit.modes", {}))
        uid = str(uuid4())
        args = {"operation": "appearance", "parameters": {"values": {"font_size": 21}}}
        self.assertTrue(self.call("execute", args, uid)[1]["ok"])
        self.assertEqual(self.app.dispatch("workspace.settings", {"scope": "global"})["effective"]["font_size"], 21)
        args["parameters"]["values"]["font_size"] = 20
        self.assertEqual(self.call("execute", args, uid.upper())[0], 409)
        self.assertEqual(self.app.dispatch("workspace.settings", {"scope": "global"})["effective"]["font_size"], 21)
        empty = dict(type="object", required=[], properties={}, additionalProperties=False)
        op = Operation("synthetic.detail", "Return a large test response.", empty, "read",
                       result_schema={**empty, "properties":{"example":{"type":"string"}}, "required":["example"]})
        self.app.control_extensions.register(op, lambda app, arguments: {"example":"x" * 51000})
        self.assertEqual(self.call("search", {"query": op.name})[1]["result"]["total"], 1)
        first = self.call("query", {"operation": op.name})[1]["result"]
        args = {"receipt": first["receipt"], "offset": first["next_offset"]}
        last = self.call("fragment", args)[1]["result"]
        self.assertEqual(json.loads(first["json_text"] + last["json_text"]), {"example":"x" * 51000})
        self.start()
        self.assertFalse(self.call("fragment", args)[1]["ok"])

    def test_revocation_suppresses_late_results_and_concurrent_actions(self):
        self.connect()
        started, release = threading.Event(), threading.Event()

        def wait(tool, args):
            started.set()
            release.wait(5)
            return {"private": "do not send this"}

        with patch.object(self.app.chat_bridge.control, "call", side_effect=wait), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.call, "info")
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(self.call("info")[0], 409)
                self.app.dispatch("assistant.chat.stop", {})
            finally:
                release.set()
            code, reply = pending.result(5)
            self.assertEqual(code, 410)
            self.assertNotIn("do not send this", json.dumps(reply))
        self.assertFalse(self.status()["active"])
        self.assertTrue(self.app.dispatch("assistant.status", {})["connected"])

    def test_idle_deadline_absolute_deadline_and_grant_replacement(self):
        self.connect()
        self.app.chat_bridge.last_action -= chat_bridge.IDLE + 1
        self.assertFalse(self.status()["active"])
        self.start()
        self.app.chat_bridge.started -= chat_bridge.LIFETIME + 1
        self.assertFalse(self.status()["active"])
        self.start()
        self.app.dispatch("assistant.pair", {**self.pairing, "source_path": "incomplete-selection"})
        self.assertFalse(self.status()["active"])
        self.start()
        with patch.object(self.app.memory, "_namespace", return_value=("new", "identity")):
            self.assertFalse(self.status()["active"])
        self.assertFalse(self.status()["active"])
        self.start()
        self.selection.unlink()
        self.assertFalse(self.status()["active"])

    def test_close_revoke_and_emergency_stop(self):
        self.connect()
        old = self.app.chat_bridge
        old_secret = self.secret
        self.start()
        self.assertTrue(old.stopped.is_set())
        self.assertNotEqual(self.secret, old_secret)
        self.assertEqual(self.fetch("/v1/stop")[2], {"ok": True})
        self.assertFalse(self.status()["active"])
        for method in ("assistant.disconnect", "assistant.stop"):
            self.app.dispatch("assistant.pair", self.pairing)
            self.start()
            self.app.dispatch(method, {"confirmed": True})
            self.assertFalse(self.status()["active"])
        self.app.dispatch("assistant.pair", self.pairing)
        self.start()
        server = self.app.chat_bridge
        self.app.shutdown()
        self.assertTrue(server.stopped.is_set())
        deadline = time.monotonic() + 3
        while server.fileno() != -1 and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertEqual(server.fileno(), -1)

    def test_self_revocation_replies_only_with_the_disconnection_receipt(self):
        self.connect()
        code, reply = self.call("execute", {"operation": "assistant.disconnect",
                                            "parameters": {"confirmed": True}})
        self.assertEqual((code, reply), (200, {"ok": True, "result": {"connected": False, "state": "disconnected"}}))
        self.assertFalse(self.status()["active"])
        self.assertFalse(self.selection.exists())
