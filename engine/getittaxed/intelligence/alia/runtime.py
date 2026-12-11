"""Independent per-user ALIA process and bounded authenticated loopback IPC.

This process hosts the existing AICL service. It never hosts an audit, creates
providers, accepts executable requests, or observes other applications.
"""
from __future__ import annotations

# Login startup uses this signed application file directly, including when a
# private Windows interpreter has no package installation or inherited cwd.
if __package__ in {None, ""}:
    import sys as _sys
    from pathlib import Path as _Path
    _sys.path.insert(0, str(_Path(__file__).resolve().parents[3]))

import argparse
import base64
from contextlib import closing
import hashlib
import hmac
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time

from getittaxed import __version__
from getittaxed.intelligence.alia.lifecycle import (
    Coordination, FileLock, OwnershipBusy, private_root, read_private_json,
    runtime_command, write_private_json,
)
from getittaxed.intelligence.alia.policy import PolicyStore
from getittaxed.intelligence.library_packs import strict_json


PROTOCOL = 1
MAX_FRAME = 65536
MAX_CLIENTS = 4
CONTROL_METHODS = frozenset({"hello", "status", "wake", "activity", "quiesce", "stop"})


class RuntimeUnavailable(RuntimeError):
    pass


class VersionMismatch(RuntimeUnavailable):
    pass


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("utf-8")


def _proof(key, challenge, kind, value=None):
    data = kind.encode("ascii") + b":" + challenge.encode("ascii")
    if value is not None:
        data += b":" + _encoded(value)
    return hmac.new(key, data, hashlib.sha256).hexdigest()


def _read_exact(connection, count, deadline):
    blocks = bytearray()
    while len(blocks) < count:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("The local intelligence message exceeded its deadline.")
        connection.settimeout(remaining)
        block = connection.recv(count - len(blocks))
        if not block:
            raise RuntimeUnavailable("The local intelligence connection closed.")
        blocks.extend(block)
    return bytes(blocks)


def _receive(connection):
    deadline = time.monotonic() + min(connection.gettimeout() or 1.5, 10)
    size = struct.unpack("!I", _read_exact(connection, 4, deadline))[0]
    if not 1 <= size <= MAX_FRAME:
        raise ValueError("The local intelligence message exceeds its resource limit.")
    value = strict_json(_read_exact(connection, size, deadline).decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("The local intelligence message must be an object.")
    return value


def _send(connection, value):
    payload = _encoded(value)
    if not 1 <= len(payload) <= MAX_FRAME:
        raise ValueError("The local intelligence response exceeds its resource limit.")
    connection.sendall(struct.pack("!I", len(payload)) + payload)


def authentication_key(root, *, create=False):
    path = root / "ipc-key.json"
    with FileLock(root / "ipc-key.lock", timeout=2):
        if not path.exists():
            if not create:
                raise RuntimeUnavailable("The intelligence runtime has not started.")
            key = secrets.token_bytes(32)
            if os.name == "nt":
                from getittaxed.config import _dpapi
                protected, backend = _dpapi(key), "windows_dpapi_user"
            else:
                protected, backend = key, "private_user_file"
            write_private_json(path, {"version": 1, "backend": backend,
                                      "value": base64.b64encode(protected).decode("ascii")})
        record = read_private_json(path, limit=4096)
        if record.get("version") != 1:
            raise RuntimeUnavailable("The local authentication contract is incompatible.")
        protected = base64.b64decode(record.get("value", ""), validate=True)
        if os.name == "nt":
            if record.get("backend") != "windows_dpapi_user":
                raise RuntimeUnavailable("The local runtime key lacks this user's native protection.")
            from getittaxed.config import _dpapi
            key = _dpapi(protected, decrypt=True)
        else:
            if record.get("backend") != "private_user_file" or path.stat().st_mode & 0o077:
                raise RuntimeUnavailable("The local runtime key is not private to this OS user.")
            key = protected
        if len(key) != 32:
            raise RuntimeUnavailable("The local runtime authentication key is invalid.")
        return key


class RuntimeClient:
    def __init__(self, data_dir, *, expected_version=__version__):
        self.root = private_root(data_dir)
        self.expected_version = expected_version

    def request(self, method, params=None, *, timeout=2, allow_version_mismatch=False):
        if method not in CONTROL_METHODS or (params is not None and not isinstance(params, dict)):
            raise ValueError("Unknown local intelligence control operation.")
        if not isinstance(timeout, (float, int)) or not 0 < timeout <= 10:
            raise ValueError("Local intelligence IPC requires a bounded timeout.")
        endpoint = read_private_json(self.root / "endpoint.json", limit=4096)
        if endpoint.get("protocol") != PROTOCOL:
            raise VersionMismatch("The local intelligence protocol is incompatible.")
        port = endpoint.get("port")
        if type(port) is not int or not 1024 <= port <= 65535:
            raise RuntimeUnavailable("The local intelligence endpoint is invalid.")
        key = authentication_key(self.root)
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as connection:
            connection.settimeout(timeout)
            challenge = _receive(connection)
            nonce = challenge.get("challenge", "")
            if not isinstance(nonce, str) or len(nonce) != 64 or not hmac.compare_digest(
                    str(challenge.get("proof", "")), _proof(key, nonce, "server")):
                raise RuntimeUnavailable("The local intelligence server did not authenticate.")
            if challenge.get("protocol") != PROTOCOL:
                raise VersionMismatch("The local intelligence protocol is incompatible.")
            mismatch = challenge.get("version") != self.expected_version
            if mismatch and not (allow_version_mismatch and method in {"quiesce", "stop"}):
                raise VersionMismatch("The desktop and intelligence runtime use different application versions.")
            body = {"protocol": PROTOCOL, "version": challenge["version"] if mismatch else self.expected_version,
                    "method": method, "params": params or {}}
            _send(connection, {"body": body, "proof": _proof(key, nonce, "request", body)})
            response = _receive(connection)
            value = response.get("body")
            if not isinstance(value, dict) or not hmac.compare_digest(
                    str(response.get("proof", "")), _proof(key, nonce, "response", value)):
                raise RuntimeUnavailable("The local intelligence response did not authenticate.")
            if not value.get("ok"):
                code = value.get("error", {}).get("code", "RuntimeUnavailable")
                if code == "VersionMismatch":
                    raise VersionMismatch("The desktop and intelligence runtime use different application versions.")
                raise RuntimeUnavailable("The local intelligence operation was rejected: " + str(code)[:64])
            return value["result"]


def network_settings(data_dir):
    # No CredentialStore is constructed by the daemon; it needs network policy,
    # never provider endpoints, passwords, OS unlock, or generative AI settings.
    path = Path(data_dir) / "settings.json"
    saved = read_private_json(path, default={}, limit=4 * 1024**2)
    mode = saved.get("network_mode", "offline")
    if mode not in {"offline", "local", "online"}:
        mode = "offline"
    return {"network_mode": mode, "allow_remote_ai": False}


def persistent_authorized(data_dir):
    try:
        if not PolicyStore(data_dir).authorized():
            return False
        path = Path(data_dir) / "intelligence" / "learning.sqlite3"
        if not path.is_file() or path.is_symlink():
            return False
        # A sqlite Connection context only completes a transaction. Close this
        # polling handle before releasing process ownership, including errors.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.5)) as database:
            row = database.execute("SELECT value FROM meta WHERE key='config'").fetchone()
        return bool(row and json.loads(row[0]).get("enabled", True))
    except (OSError, ValueError, sqlite3.Error):
        return False


class PersistentRuntime:
    def __init__(self, data_dir, *, service=None, settings_getter=None):
        self.data_dir = Path(data_dir).absolute()
        self.root = private_root(data_dir)
        self.policy = PolicyStore(data_dir)
        self.service = service
        self.settings_getter = settings_getter or (lambda: network_settings(data_dir))
        self.stop_event = threading.Event()
        self.workers = threading.BoundedSemaphore(MAX_CLIENTS)
        self.threads = set()
        self.thread_lock = threading.Lock()
        self.scheduler = None
        self.socket = None
        self.generation = secrets.token_hex(16)
        self.started_epoch = time.time()
        self.coordination = Coordination(data_dir, self._wake)

    def _wake(self):
        if self.service is not None:
            self.service.background.wake()

    def _status(self):
        return {"state": "quiescing" if self.stop_event.is_set() else "running",
                "version": __version__, "protocol": PROTOCOL, "generation": self.generation,
                "started_epoch": self.started_epoch, "independent_of_desktop": True,
                "scheduler": self.scheduler.status() if self.scheduler else {"state": "starting"},
                "authorized": self.policy.authorized(self.service)}

    def _dispatch(self, body):
        if set(body) != {"protocol", "version", "method", "params"} or body.get("protocol") != PROTOCOL:
            raise ValueError("Unknown local intelligence request contract.")
        if body.get("version") != __version__:
            raise VersionMismatch("Runtime application version mismatch.")
        method, params = body.get("method"), body.get("params")
        if method not in CONTROL_METHODS or not isinstance(params, dict):
            raise ValueError("Unknown local intelligence operation.")
        allowed = {"idle_ms"} if method == "activity" else set()
        if set(params) - allowed:
            raise ValueError("Unexpected local intelligence control parameters.")
        if method == "hello":
            return {"version": __version__, "protocol": PROTOCOL,
                    "generation": self.generation, "independent_of_desktop": True}
        if method == "status":
            return self._status()
        if method == "activity":
            self.service.notify_activity(params.get("idle_ms"))
            return {"state": "observed", "stored": False}
        if method in {"quiesce", "stop"}:
            if method == "quiesce":
                write_private_json(self.root / "update-quiescence.json",
                                   {"protocol": PROTOCOL, "version": __version__, "requested_epoch": time.time()})
            self.stop_event.set()
            self.service.background._stop.set()
        self._wake()
        return {"state": "stopping" if self.stop_event.is_set() else "awake"}

    def _connection(self, connection, key):
        try:
            with connection:
                connection.settimeout(1.5)
                nonce = secrets.token_hex(32)
                _send(connection, {"challenge": nonce, "proof": _proof(key, nonce, "server"),
                                   "protocol": PROTOCOL, "version": __version__})
                request = _receive(connection)
                body = request.get("body")
                if set(request) != {"body", "proof"} or not isinstance(body, dict) or not hmac.compare_digest(
                        str(request.get("proof", "")), _proof(key, nonce, "request", body)):
                    return
                try:
                    result = {"ok": True, "result": self._dispatch(body)}
                except Exception as exc:
                    # Exception strings can contain local paths; only a closed
                    # error-class identifier crosses this control channel.
                    result = {"ok": False, "error": {"code": type(exc).__name__}}
                _send(connection, {"body": result, "proof": _proof(key, nonce, "response", result)})
        except (OSError, ValueError, RuntimeError, UnicodeError):
            pass
        finally:
            self.workers.release()
            with self.thread_lock:
                self.threads.discard(threading.current_thread())

    def run(self):
        from getittaxed.intelligence import IntelligenceService
        from getittaxed.intelligence.alia.supervisor import ProactiveSupervisor
        if not self.policy.authorized():
            return 0
        try:
            owner = FileLock(self.root / "daemon.lock").acquire()
        except OwnershipBusy:
            return 0
        try:
            if self.service is None:
                self.service = IntelligenceService(self.data_dir)
            if not self.policy.authorized(self.service):
                return 0
            key = authentication_key(self.root, create=True)
            self.scheduler = ProactiveSupervisor(self.service, self.policy, self.coordination,
                settings_getter=self.settings_getter, active_audit=lambda: False, persistent=True)
            self.scheduler.start()
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket = listener
            with listener:
                # Never bind an externally reachable address or accept an
                # endpoint selected by workbook/model/user-supplied JSON.
                listener.bind(("127.0.0.1", 0))
                listener.listen(MAX_CLIENTS)
                listener.settimeout(.25)
                write_private_json(self.root / "endpoint.json", {"protocol": PROTOCOL, "version": __version__,
                    "port": listener.getsockname()[1], "generation": self.generation, "pid": os.getpid()})
                while not self.stop_event.is_set():
                    if not self.policy.authorized(self.service) or (self.root / "update-quiescence.json").exists():
                        break
                    try:
                        connection, address = listener.accept()
                    except socket.timeout:
                        continue
                    if address[0] != "127.0.0.1" or not self.workers.acquire(blocking=False):
                        connection.close()
                        continue
                    thread = threading.Thread(target=self._connection, args=(connection, key), daemon=True,
                                              name="alia-local-control")
                    with self.thread_lock:
                        self.threads.add(thread)
                    thread.start()
            return 0
        finally:
            self.stop_event.set()
            if self.scheduler is not None:
                self.scheduler.close()
            if self.service is not None:
                self.service.close()
            with self.thread_lock:
                threads = list(self.threads)
            for thread in threads:
                thread.join(timeout=2)
            endpoint = self.root / "endpoint.json"
            try:
                if read_private_json(endpoint).get("generation") == self.generation:
                    endpoint.unlink()
            except (OSError, ValueError):
                pass
            owner.close()


def supervise(data_dir, stop_event=None):
    """Restart crashed children with a durable bounded backoff, across login."""
    root = private_root(data_dir)
    stop_event = stop_event or threading.Event()
    try:
        owner = FileLock(root / "supervisor.lock").acquire()
    except OwnershipBusy:
        return 0
    child = None
    try:
        while not stop_event.is_set() and persistent_authorized(data_dir):
            if (root / "update-quiescence.json").exists():
                return 0
            saved = read_private_json(root / "restarts.json", default={"version": 1, "failures": []})
            failures = [value for value in saved.get("failures", []) if isinstance(value, (int, float)) and time.time() - value < 3600]
            if len(failures) >= 5:
                write_private_json(root / "supervisor-status.json", {"state": "deferred", "reason": "restart_budget", "version": __version__})
                # A crash loop never burns CPU. Short interruptible waits permit
                # immediate privacy withdrawal and update quiescence.
                stop_event.wait(5)
                continue
            child = subprocess.Popen(runtime_command(data_dir, "serve"), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
            write_private_json(root / "supervisor-status.json", {"state": "running", "version": __version__})
            while child.poll() is None:
                if stop_event.wait(.25) or not persistent_authorized(data_dir) or (root / "update-quiescence.json").exists():
                    try:
                        RuntimeClient(data_dir).request("stop", timeout=.5, allow_version_mismatch=True)
                    except (OSError, ValueError, RuntimeError):
                        pass
                    try:
                        child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        child.terminate()
                        try:
                            child.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait(timeout=2)
                    return 0
            if child.returncode == 0:
                return 0
            failures.append(time.time())
            write_private_json(root / "restarts.json", {"version": 1, "failures": failures})
            write_private_json(root / "supervisor-status.json", {"state": "recovering", "reason": "worker_exit", "version": __version__})
            if stop_event.wait(min(30, 2 ** (len(failures) - 1))):
                return 0
        return 0
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
        owner.close()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="GetItTaxed-ALIA")
    parser.add_argument("action", choices=["serve", "supervise"])
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args(argv)
    stop = threading.Event()
    runtime = PersistentRuntime(args.data_dir) if args.action == "serve" else None
    def stopping(*unused):
        stop.set()
        if runtime is not None:
            runtime.stop_event.set()
            if runtime.service is not None:
                runtime.service.background._stop.set()
                runtime._wake()
    for name in ("SIGTERM", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stopping)
    try:
        return runtime.run() if runtime is not None else supervise(args.data_dir, stop)
    except Exception as exc:
        # Public streams stay empty; only a redacted category is persisted.
        try:
            write_private_json(private_root(args.data_dir) / "runtime-failure.json",
                {"state": "failed", "reason": type(exc).__name__, "version": __version__, "epoch": time.time()})
        except Exception:
            pass
        return 2


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
