"""Authenticated local-only calls to the single desktop engine.

The desktop owns all state, including active workers and repair budgets. No
pickle, TCP listener, forwarded private RPC, or launch command from the wire.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from multiprocessing.connection import Client, Listener
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from .config import unique_fields
from .mcp_workspace import ToolError, _check

MAX_REQUEST = 1024 * 1024
MAX_RESPONSE = 2 * 1024 * 1024


def _target(grant):
    secret = grant.get("pipe_secret")
    if grant.get("full_control") is not True or not isinstance(secret, str) or not re.fullmatch("[a-f0-9]{64}", secret):
        raise ToolError("Renew full control on this computer.")
    key = bytes.fromhex(secret)
    suffix = hashlib.sha256(key).hexdigest()[:32]
    if os.name == "nt":
        return r"\\.\pipe\GetItTaxed-" + suffix, "AF_PIPE", key
    # Development tests use a private local Unix socket, never a network port.
    return (("\0git-" if sys.platform.startswith("linux") else "/tmp/git-") + suffix, "AF_UNIX", key)


def _launch():
    engine = Path(__file__).resolve().parents[1]
    launcher = engine.parent.parent / "GetItTaxed.Launcher.exe"
    if (os.name != "nt" or engine.name != "engine" or engine.parent.name != "app"
            or Path(sys.executable).resolve() != engine / "python.exe"):
        raise ToolError("Open the linked Get It Taxed desktop before using this development copy.")
    _check(launcher, file=True)
    subprocess.Popen([str(launcher)], cwd=launcher.parent, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


def request(grant, tool, arguments):
    address, family, key = _target(grant)
    data = json.dumps({"tool": tool, "arguments": arguments}, allow_nan=False).encode()
    if len(data) > MAX_REQUEST:
        raise ToolError("Split this action into smaller requests.")
    deadline = time.monotonic() + 40
    started = False
    while True:
        try:
            channel = Client(address, family=family, authkey=key)
            break
        except (FileNotFoundError, ConnectionRefusedError):
            if time.monotonic() >= deadline:
                raise ToolError("The paired desktop did not start. Check its local connection.")
            if not started:
                _launch()
                started = True
            time.sleep(.25)
    # Once sent, never replay a write after an interrupted response.
    with channel:
        channel.send_bytes(data)
        if not channel.poll(300):
            raise ToolError("The desktop is still busy. Check activity before retrying.")
        reply = json.loads(channel.recv_bytes(MAX_RESPONSE))
    if "error" in reply:
        raise ToolError(reply["error"])
    return reply["result"]


def revocation_receipt(tool, arguments, value):
    """The sole reply allowed after a caller withdraws its own grant."""
    return (tool == "execute" and isinstance(arguments, dict)
            and arguments.get("operation") in ("assistant.disconnect", "assistant.stop")
            and arguments.get("parameters") == {"confirmed": True}
            and arguments["parameters"]["confirmed"] is True
            and value == {"connected": False, "state": "disconnected"} and value["connected"] is False)


class DesktopPipe:
    """One listener per approval. A revoked listener cannot use a later grant."""
    def __init__(self, app):
        self.app = app
        self.lock = threading.RLock()
        self.current = None
        self.accept_thread = None
        self.binding = None
        self.slots = threading.BoundedSemaphore(6)

    def close(self):
        with self.lock:
            if self.current is not None:
                self.binding = None
                listener, self.current = self.current, None
                worker, self.accept_thread = self.accept_thread, None
                try:
                    if os.name == "nt" and worker is not None:
                        self._wake_windows_accept(listener, worker)
                finally:
                    listener.close()

    @staticmethod
    def _wake_windows_accept(listener, worker):
        # PipeListener.close only closes queued instances. An instance already
        # waiting in ConnectNamedPipe would retain the name indefinitely and
        # block FILE_FLAG_FIRST_PIPE_INSTANCE on a same-process restart.
        # Wake the pending accept before closing the queue. Open and close
        # anonymously, with no authentication response or application message.
        import _winapi
        security_sqos_anonymous = 0x00100000  # SECURITY_SQOS_PRESENT | SECURITY_ANONYMOUS
        for _ in range(2):  # CPython prepares one spare ahead of each accept.
            if not worker.is_alive():
                return
            try:
                handle = _winapi.CreateFile(
                    listener.address, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
                    0, _winapi.NULL, _winapi.OPEN_EXISTING, security_sqos_anonymous, _winapi.NULL)
            except OSError:
                break
            _winapi.CloseHandle(handle)
        # Withdrawal must still return if another local client stalled during
        # its handshake. The retired listener cannot dispatch new commands.
        worker.join(timeout=1)

    def refresh(self):
        from .assistant_connection import _selection, _read_selection, _owner
        with self.lock:
            try:
                raw = _read_selection(_selection(self.app.data_dir))
            except FileNotFoundError:
                self.close()
                return
            # Repairing the same source must not break an active client or try to
            # bind a second Windows pipe with the same name.
            if self.current is not None and hmac.compare_digest(self.binding, hashlib.sha256(raw).digest()):
                return
            self.close()
            grant = json.loads(raw, object_pairs_hook=unique_fields)
            if grant.get("full_control") is not True:
                return
            if (grant.get("confirmed") is not True or type(grant.get("share_results")) is not bool
                    or type(grant.get("first_row_headings")) is not bool):
                raise ValueError("Invalid assistant grant.")
            from .control_service import Control
            address, family, key = _target(grant)
            def approved():
                try:
                    return (hmac.compare_digest(raw, _read_selection(_selection(self.app.data_dir)))
                            and hmac.compare_digest(grant["owner"], _owner(grant["id"], self.app.memory._namespace())))
                except Exception:
                    return False
            if not approved():
                raise ValueError("Renew the assistant connection for the current user.")
            control = Control(self.app, grant, approved)
            listener = Listener(address, family=family, authkey=key, backlog=6)
            self.current = listener
            self.binding = hashlib.sha256(raw).digest()
            self.accept_thread = threading.Thread(target=self._serve, args=(listener, control), daemon=True)
            self.accept_thread.start()

    def _serve(self, listener, control):
        from multiprocessing import AuthenticationError
        while self.current is listener:
            try:
                conn = listener.accept()
            except (AuthenticationError, EOFError, OSError, ValueError):
                if self.current is not listener:
                    return
                time.sleep(.02)
                continue
            if self.current is not listener or not self.slots.acquire(False):
                conn.close()
                continue
            threading.Thread(target=self._handle, args=(conn, control), daemon=True).start()

    def _handle(self, conn, control):
        try:
            with conn:
                if not conn.poll(10):
                    return
                try:
                    msg = json.loads(conn.recv_bytes(MAX_REQUEST), object_pairs_hook=unique_fields)
                    value = control.call(msg["tool"], msg["arguments"])
                    if (control.grant.get("autonomous") is True
                            and not revocation_receipt(msg["tool"], msg["arguments"], value)):
                        from .desktop_plugin import mark_seen
                        try:
                            mark_seen(control.app.data_dir, control.grant)
                        except (OSError, ValueError, ToolError, KeyError):
                            # Losing a last-seen timestamp must not invite the
                            # caller to replay a successful financial operation.
                            pass
                        control._active()
                    reply = {"result": value}
                except ToolError as exc:
                    reply = {"error": str(exc)}
                except Exception:
                    reply = {"error": "The desktop rejected this action. Check its inputs, permissions and activity."}
                conn.send_bytes(json.dumps(reply, allow_nan=False, default=str).encode())
        except (OSError, EOFError, ValueError):
            pass
        finally:
            self.slots.release()
