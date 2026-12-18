"""One explicitly approved desktop relay can use the live desktop's six tools.

The engine never contacts the relay. The app receives a one-session URL
fragment via the desktop and presents the bearer on authenticated loopback
requests. The listener retains only its digest. No remote application RPC.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler
import json
import re
import secrets
import socket
from socketserver import TCPServer, ThreadingMixIn
import threading
import time
from uuid import UUID

from . import __version__
from .assistant_connection import _authorized, _read_selection, _selection
from .chat_policy import Policy, forget, preferences
from .config import atomic_json, unique_fields
from .control_pipe import MAX_REQUEST, MAX_RESPONSE, revocation_receipt
from .control_service import Control
from .control_tools import PREFIX, tools
from .mcp_workspace import ToolError, _check

ORIGIN = "https://get-it-taxed-chat.opalescentsaffron256.chatgpt.site"
_SITE = re.compile(r"https://get-it-taxed-chat(?:-[0-9]{1,45})?\.[a-z0-9]{1,63}\.chatgpt\.site")
CONNECTED = 90
VERIFIED = 120
ACTION_TIMEOUT = 300
_TOOLS = frozenset(PREFIX + name for name in ("info", "search", "describe", "query", "execute", "fragment"))


def _stamp():
    # Carry the time and display value together across request threads. Use
    # the monotonic clock for expiry even when the PC clock is adjusted.
    return time.monotonic(), datetime.now(timezone.utc).isoformat()


def validate_origin(value):
    """Accept only a complete canonical HTTPS origin, never a URL or wildcard."""
    if not isinstance(value, str) or not _SITE.fullmatch(value):
        raise ValueError("Enter the exact HTTPS origin of your Get It Taxed Chat site without a path or port.")
    return value


def _saved_origin(data_dir):
    """A display preference only. It never authorizes or redirects a restore."""
    from .desktop_plugin import _read_checked, BAD_SOURCE
    try:
        raw = _read_checked(data_dir / "assistant" / "chat-origin.json", 512)
        preference = json.loads(raw, object_pairs_hook=unique_fields)
        if isinstance(preference, dict) and set(preference) == {"site_origin"}:
            return validate_origin(preference["site_origin"])
    except BAD_SOURCE:
        pass
    return ORIGIN


def status(bridge, data_dir, policy):
    # desktop_request already validated the live grant and both deadlines.
    active = bridge is not None and not bridge.stopped.is_set()
    contact = bridge.last_contact if active else None
    success = bridge.last_verified if active else None
    now = time.monotonic()
    return {"active": active, "connected": contact is not None and 0 <= now - contact[0] < CONNECTED,
            "site_origin": policy.origin or _saved_origin(data_dir),
            "last_contact_utc": contact[1] if contact else "",
            "tool_success_recent": success is not None and 0 <= now - success[0] < VERIFIED,
            "last_verified_utc": success[1] if success else "",
            "version": __version__, **policy.status()}


def _digest(data):
    return hashlib.sha256(data).digest()


def _grant(app):
    try:
        raw = _read_selection(_selection(app.data_dir))
        grant = json.loads(raw, object_pairs_hook=unique_fields)
        binding = _digest(raw)
        if (all(grant[k] is True for k in ("full_control", "share_results", "autonomous", "confirmed"))
                and _authorized(grant, app.memory._namespace())
                and app.control_pipe.current is not None and app.control_pipe.binding == binding):
            return grant, binding
    except Exception:
        pass
    raise ValueError("Pair this desktop with full app control and private sharing before opening ChatGPT.")


def close(app, *, revoke=False):
    """Desktop exit drops the endpoint. Explicit revocation also forgets consent."""
    policy = app.chat_policy
    if policy is not None:
        with policy.lock:
            app._stop_chat()
            policy.close_ledger()
            app.chat_policy = None
    if revoke:
        forget(app.data_dir)


def desktop_request(app, method, params):
    """Called under the desktop pairing lock, never exposed as a tool."""
    action = method.removeprefix("assistant.chat.")
    if action == "start":
        if (set(params) - {"confirmed", "site_origin", "remember"} or params.get("confirmed") is not True
                or type(params.get("remember", False)) is not bool):
            raise ValueError("Confirm private sharing with ChatGPT on this desktop.")
        origin = validate_origin(params.get("site_origin", ORIGIN))
    elif action == "configure":
        if params.get("confirmed") is not True:
            raise ValueError("Confirm connection preferences on this desktop.")
        changes = preferences({k: v for k, v in params.items() if k != "confirmed"})
    elif params:
        raise ValueError("This operation takes no parameters.")
    try:
        grant, binding = _grant(app)
    except ValueError:
        if app.chat_policy is not None or action == "stop":
            close(app, revoke=True)
        if action in ("resume", "restore"):
            return {"active": False}
        if action in ("status", "stop", "pause"):
            return status(None, app.data_dir, Policy(app.data_dir, b""))
        raise
    policy = app.chat_policy
    if policy is None or policy.binding != binding or policy.root != app.data_dir:
        if policy is not None:
            close(app, revoke=True)
        policy = app.chat_policy = Policy.load(app.data_dir, binding, validate_origin)
    with policy.lock:
        current = policy.current()
        if not current:
            app._stop_chat()
        if action == "stop":
            app._stop_chat()
            policy.end()
        elif action == "pause" and current:
            app._stop_chat()
            policy.pause()
        elif action == "configure":
            policy.configure(changes)
            if policy.expired:
                app._stop_chat()
        elif action in ("start", "resume", "restore"):
            if action != "start":
                if not current or (action == "restore" and (
                        policy.paused or not policy.remembered or not policy.options["auto_reconnect"])):
                    return {"active": False}
            app._stop_chat()
            try:
                if action == "start":
                    policy.start(origin, params.get("remember", False))
                else:
                    policy.paused = False
                    policy.save()
                app.chat_bridge, result = ChatBridge.open(app, grant, policy)
                if policy.remembered:
                    result["grant_id"] = policy.grant_id
                return result
            except Exception:
                policy.end()
                raise
        return status(app.chat_bridge, app.data_dir, policy)


class ChatBridge(ThreadingMixIn, TCPServer):
    daemon_threads = True
    block_on_close = False
    timeout = .5

    @classmethod
    def open(cls, app, grant, policy):
        origin = policy.origin
        secret = secrets.token_urlsafe(32)
        bridge = cls(app, grant, policy, _digest(("Bearer " + secret).encode()))
        try:
            preference = app.data_dir / "assistant" / "chat-origin.json"
            _check(preference, file=True, missing_ok=True)
            atomic_json(preference, {"site_origin": origin})
            threading.Thread(target=bridge._serve, name="browser-bridge", daemon=True).start()
        except Exception:
            bridge.server_close()
            raise
        return bridge, {"active": True, "url": f"{origin}/#bridge={bridge.server_address[1]}.{secret}"}

    def __init__(self, app, grant, policy, bearer):
        self.app, self.root, self.pipe = app, app.data_dir, app.control_pipe
        self.origin, self.policy, self.bearer = policy.origin, policy, bearer
        self.stopped = threading.Event()
        self.slots = threading.BoundedSemaphore(8)
        self.action = policy.action
        self.last_contact = self.last_verified = None
        # Never pass the local pipe secret or the pairing ID to the tool layer.
        self.control = Control(app, {key: grant[key] for key in (
            "full_control", "share_results", "autonomous", "confirmed", "template_path", "source_path",
            "output_dir", "first_row_headings")}, self.approved)
        super().__init__(("127.0.0.1", 0), _Request)
        self.host = f"127.0.0.1:{self.server_address[1]}"

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def stop(self):
        # Never wait for a consent dialog, a socket read or the application
        # lock. An in-flight operation will recheck this flag before returning.
        self.stopped.set()

    def withdraw(self):
        with self.policy.lock:
            if not self.stopped.is_set():
                self.stop()
                self.policy.end()

    def approved(self):
        if self.stopped.is_set():
            return False
        try:
            _, binding = _grant(self.app)
            with self.policy.lock:
                if (self.app.data_dir == self.root and self.app.control_pipe is self.pipe
                        and hmac.compare_digest(binding, self.policy.binding)):
                    if self.stopped.is_set():
                        return False
                    if self.policy.current() and not self.policy.paused:
                        return True
                    self.stop()
                    return False
        except Exception:
            pass  # Lost or unreadable local state revokes the session.
        self.withdraw()
        return False

    def _serve(self):
        # Invalid requests cannot force an identity database read. Check for
        # out-of-process revocation periodically as well as on every action.
        check_at = time.monotonic() + 5
        try:
            with self:
                while not self.stopped.is_set():
                    if time.monotonic() >= check_at:
                        if not self.approved():
                            break
                        check_at = time.monotonic() + 5
                    self.handle_request()
        finally:
            self.stop()
            # Release private result fragments even if the UI stays closed.
            self.control = None

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Do not log request lines, headers, payloads, private errors or tokens.
        pass

    def call(self, body):
        if (set(body) != {"id", "name", "arguments"} or not isinstance(body["id"], str)
                or not isinstance(body["name"], str) or body["name"] not in _TOOLS
                or body["name"] not in tools() or not isinstance(body["arguments"], dict)):
            raise ValueError()
        uid = UUID(body["id"])
        if str(uid) != body["id"].lower():
            raise ValueError()
        name, args = body["name"].removeprefix(PREFIX), body["arguments"]
        if not self.action.acquire(False):
            return 409, {"ok": False, "error": "An action is in progress. Inspect its outcome before retrying."}
        try:
            if not self.approved():
                return 410, {"ok": False, "error": "Reconnect from Get It Taxed."}
            with self.policy.lock:
                control = self.control
                if self.stopped.is_set() or control is None or not self.policy.current():
                    return 410, {"ok": False, "error": "Reconnect from Get It Taxed."}
                if not self.policy.claim(uid):
                    return 409, {"ok": False, "error": "Repeated action ID. Check desktop activity before retrying."}
                self.last_contact = _stamp()
            # Control.call validates the tool schema, checks authority again
            # after local review and records only ordinary activity metadata.
            try:
                result = control.call(name, args)
            except ToolError as exc:
                if self.approved():
                    return 200, {"ok": False, "error": str(exc)}
                result = None
            if self.approved():
                # This proves execution on this PC. It does not identify a
                # particular ChatGPT client or confirm delivery to the user.
                self.last_verified = _stamp()
            elif not revocation_receipt(name, args, result):
                return 410, {"ok": False, "error": "Connection expired. Inspect activity before repeating a change."}
            if name == "info":
                result.pop("selection", None)
                result.pop("session_selection", None)
            return 200, {"ok": True, "result": result}
        finally:
            self.action.release()


class _Request(BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, *args):
        pass

    def send_error(self, code, *args, **kwargs):
        self._reply(code, {"ok": False, "error": "Unsupported request."})

    def _reply(self, code, data=None, *, cors=False):
        self.close_connection = True
        payload = b"" if data is None else json.dumps(data, allow_nan=False, default=str).encode()
        if len(payload) > MAX_RESPONSE:
            code, payload = 413, b'{"ok":false,"error":"Use a smaller result or an export."}'
        self.send_response_only(code)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        if cors:
            self.send_header("Access-Control-Allow-Origin", self.server.origin)
            self.send_header("Vary", "Origin")
            if code == 204:
                self.send_header("Access-Control-Allow-Methods", "POST")
                self.send_header("Access-Control-Allow-Headers", "authorization,content-type")
                self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def _route(self):
        return (self.path in ("/v1/ping", "/v1/call", "/v1/stop")
                and self.requestline.split()[1] == self.path
                and self.headers.get_all("Host") == [self.server.host]
                and self.headers.get_all("Origin") == [self.server.origin]
                and not any(h in self.headers for h in ("Cookie", "Transfer-Encoding", "Content-Encoding", "Expect")))

    def do_OPTIONS(self):
        if (not self._route() or self.headers.get_all("Access-Control-Request-Method") != ["POST"]
                or any(name.strip().lower() not in ("authorization", "content-type")
                       for value in self.headers.get_all("Access-Control-Request-Headers", [])
                       for name in value.split(","))):
            return self.send_error(403)
        self._reply(204, cors=True)

    def _body(self):
        lengths = self.headers.get_all("Content-Length", [])
        types = self.headers.get_all("Content-Type", [])
        if (len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit()
                or not 1 <= int(lengths[0]) <= MAX_REQUEST or len(types) != 1
                or types[0].lower().replace(" ", "") not in ("application/json", "application/json;charset=utf-8")):
            raise ValueError()
        data = self.rfile.read(int(lengths[0]))
        if len(data) != int(lengths[0]):
            raise ValueError()
        body = json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields)
        if not isinstance(body, dict) or (self.path != "/v1/call" and body):
            raise ValueError()
        json.dumps(body, allow_nan=False)
        return body

    def _expire(self):
        # Bound time spent waiting on the socket, including a slow sender.
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def handle(self):
        timer = threading.Timer(self.timeout, self._expire)
        timer.start()
        self.read_timer = timer
        try:
            super().handle()
        finally:
            timer.cancel()

    def do_POST(self):
        bearer = self.headers.get_all("Authorization", [])
        if (not self._route() or len(bearer) != 1 or not bearer[0].isascii()
                or not hmac.compare_digest(_digest(bearer[0].encode()), self.server.bearer)):
            return self.send_error(403)
        try:
            body = self._body()
            self.read_timer.cancel()
            if not self.server.approved():
                return self._reply(410, {"ok": False, "error": "Reconnect from Get It Taxed."}, cors=True)
            if self.path == "/v1/stop":
                self.server.withdraw()
                return self._reply(200, {"ok": True}, cors=True)
            if self.path == "/v1/ping":
                self.server.last_contact = _stamp()
                return self._reply(200, {"version": __version__}, cors=True)

            # A stalled request can lose its reply, but cannot terminate the
            # user's connection or cause the original action to be replayed.
            timer = threading.Timer(ACTION_TIMEOUT, self._expire)
            timer.start()
            try:
                code, data = self.server.call(body)
            finally:
                timer.cancel()
        except (ValueError, RecursionError):
            code, data = 400, {"ok": False, "error": "Check the request ID, tool name and JSON input."}
        except Exception:
            code, data = 500, {"ok": False, "error": "Check desktop activity before repeating a change."}
        self._reply(code, data, cors=True)
