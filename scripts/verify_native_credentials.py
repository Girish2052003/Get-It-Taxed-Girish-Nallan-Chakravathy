#!/usr/bin/env python3
"""Exercise real OS secret storage in an isolated CI/test keyring.

Linux: requires dbus-run-session and gnome-keyring-daemon. The script starts a
private D-Bus session and a password-protected keyring under its temporary XDG
directory. macOS: creates a temporary native Keychain and restores the original
default in finally. No operating-system password or provider key is requested.
Only random synthetic test secrets are stored; none is printed or retained.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import platform
import secrets
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed.config import DEFAULTS, SettingsStore
from getittaxed.credential_backends import CredentialError, LinuxSecretService, MacOSKeychain


def phase(message):
    # Fixed stage labels only. Never print a password, key or keyring contents.
    print(json.dumps({"credential_fixture_phase": message}), flush=True)


@contextmanager
def macos_fixture_without_optional_ui(backend):
    """Disable optional Security.framework dialogs in this test process only.

    This does not grant consent or unlock anything. Calls that require user
    interaction must fail visibly; the real application keeps its OS prompts.
    https://github.com/apple-oss-distributions/Security/blob/main/OSX/libsecurity_keychain/lib/SecKeychain.h
    """
    backend._load()
    security = backend._security
    security.SecKeychainGetUserInteractionAllowed.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
    security.SecKeychainGetUserInteractionAllowed.restype = ctypes.c_int32
    security.SecKeychainSetUserInteractionAllowed.argtypes = [ctypes.c_ubyte]
    security.SecKeychainSetUserInteractionAllowed.restype = ctypes.c_int32
    previous = ctypes.c_ubyte()
    backend._check(security.SecKeychainGetUserInteractionAllowed(ctypes.byref(previous)))
    try:
        backend._check(security.SecKeychainSetUserInteractionAllowed(False))
        yield
    finally:
        backend._check(security.SecKeychainSetUserInteractionAllowed(previous.value))


def unlock_owned_gnome_keyring(control, password, daemon_pid):
    """Unlock only this gate's owned daemon, with its generated fixture password.

    A second ``gnome-keyring-daemon --unlock`` is not a client of an existing
    daemon. Use GNOME's own control protocol, as its PAM/client tests do:
    https://github.com/GNOME/gnome-keyring/blob/main/daemon/control/gkd-control-client.c
    https://github.com/GNOME/gnome-keyring/blob/main/daemon/control/gkd-control-codes.h
    Production UI unlock continues to use Secret Service's OS-owned prompt.
    """
    if not isinstance(password, bytes) or not 1 <= len(password) <= 4096 or b"\x00" in password:
        raise ValueError("The isolated keyring requires a bounded nonempty fixture password.")
    if type(daemon_pid) is not int or daemon_pid <= 0:
        raise ValueError("The owned fixture daemon process is required.")
    path = Path(control) / "control"
    identity = path.lstat()
    uid = os.geteuid()
    if not stat.S_ISSOCK(identity.st_mode) or identity.st_uid != uid:
        raise RuntimeError("The isolated keyring control socket is not an owned ordinary socket.")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
        channel.settimeout(15)
        channel.connect(str(path))
        peer = channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("=iII"))
        if len(peer) != struct.calcsize("=iII"):
            raise RuntimeError("The isolated keyring peer could not be authenticated.")
        peer_pid, peer_uid, _ = struct.unpack("=iII", peer)
        if peer_pid != daemon_pid or peer_uid != uid:
            raise RuntimeError("The keyring control peer is not this gate's owned daemon.")
        # egg_unix_credentials_write sends one zero byte on Linux. All packet
        # integers are big-endian: total length, UNLOCK=1, password byte length.
        channel.sendall(b"\x00" + struct.pack(">III", 12 + len(password), 1, len(password)) + password)

        def exact(count):
            data = bytearray()
            while len(data) < count:
                part = channel.recv(count - len(data))
                if not part:
                    raise RuntimeError("The isolated keyring returned an incomplete unlock response.")
                data.extend(part)
            return bytes(data)

        if struct.unpack(">I", exact(4))[0] != 8:
            raise RuntimeError("The isolated keyring returned an invalid unlock response size.")
        if struct.unpack(">I", exact(4))[0] != 0:
            raise RuntimeError("The isolated keyring rejected its fixture password.")


@contextmanager
def native_fixture(root, daemon):
    password = secrets.token_bytes(32).hex().encode()
    if sys.platform.startswith("linux"):
        if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            raise RuntimeError("The native Linux check needs its isolated D-Bus session.")
        target = shutil.which(daemon) or (str(Path(daemon).resolve()) if Path(daemon).is_file() else None)
        if not target:
            raise RuntimeError("Install gnome-keyring-daemon before the native storage gate.")
        control = root / "control"
        control.mkdir(mode=0o700)
        log = (root / "keyring.log").open("wb")
        process = subprocess.Popen([target, "--foreground", "--components=secrets", "--control-directory", str(control), "--unlock"],
                                   stdin=subprocess.PIPE, stdout=log, stderr=log)
        process.stdin.write(password)
        process.stdin.close()
        backend = LinuxSecretService("native-storage-gate")
        try:
            phase("Linux: wait for the owned keyring service without D-Bus activation")
            wait_for_owned_secret_service(process, backend)
            def lock():
                with backend._collection() as collection:
                    collection.lock()
            def unlock():
                unlock_owned_gnome_keyring(control, password, process.pid)
                if backend.status().get("locked") is not False:
                    raise RuntimeError("The actual keyring remained locked after its authenticated unlock response.")
            yield lock, unlock, {"service": "GNOME Keyring", "private_dbus_session": True,
                                 "password_protected_test_collection": True,
                                 "startup_ownership_verified": True,
                                 "unlock_method": "Owned daemon control protocol, peer PID/UID verified; generated test password only"}
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            log.close()
    elif sys.platform == "darwin":
        backend = MacOSKeychain("native-storage-gate")
        backend._load()
        security, cf = backend._security, backend._foundation
        pointer = ctypes.c_void_p
        security.SecKeychainCreate.argtypes = [ctypes.c_char_p, ctypes.c_uint32, pointer, ctypes.c_ubyte, pointer, ctypes.POINTER(pointer)]
        security.SecKeychainCreate.restype = ctypes.c_int32
        for name in ("SecKeychainSetDefault", "SecKeychainLock", "SecKeychainDelete"):
            getattr(security, name).argtypes = [pointer]
            getattr(security, name).restype = ctypes.c_int32
        phase("macOS: disable optional dialogs for isolated test")
        with macos_fixture_without_optional_ui(backend):
            previous, created = pointer(), pointer()
            phase("macOS: read original default keychain")
            previous_status = security.SecKeychainCopyDefault(ctypes.byref(previous))
            if previous_status not in (0, -25307):
                backend._check(previous_status)
            keychain_path = os.fsencode(root / "native-test.keychain-db")
            password_buffer = ctypes.create_string_buffer(password)
            try:
                phase("macOS: create isolated password-protected keychain")
                backend._check(security.SecKeychainCreate(keychain_path, len(password), password_buffer, False, None, ctypes.byref(created)))
                phase("macOS: set isolated default keychain")
                backend._check(security.SecKeychainSetDefault(created))
                def lock():
                    phase("macOS: lock isolated keychain")
                    backend._check(security.SecKeychainLock(created))
                def unlock():
                    phase("macOS: explicitly unlock with generated fixture password")
                    backend._check(security.SecKeychainUnlock(created, len(password), password_buffer, True))
                yield lock, unlock, {"service": "macOS Security.framework Keychain", "temporary_keychain": True,
                                     "password_protected_test_collection": True, "optional_interaction_disabled_in_test_process": True}
            finally:
                try:
                    if previous.value:
                        phase("macOS: restore original default keychain")
                        try:
                            backend._check(security.SecKeychainSetDefault(previous))
                        finally:
                            cf.CFRelease(previous)
                finally:
                    if created.value:
                        phase("macOS: delete isolated keychain")
                        try:
                            backend._check(security.SecKeychainDelete(created))
                        finally:
                            cf.CFRelease(created)
        phase("macOS: optional-interaction policy restored")
    else:
        raise RuntimeError("Use the native Windows DPAPI test on Windows; this isolated gate covers Linux/macOS.")


def wait_for_owned_secret_service(process, backend, *, timeout=15):
    """Wait without activating a second GNOME daemon against the same keyring.

    SecretStorage's availability check includes services *available to start*.
    Calling backend.status() before our process registers can therefore launch
    a competing daemon, corrupting this isolated fixture's initial keyring.
    The bus daemon's ownership calls never activate the queried service.
    """
    import secretstorage
    from jeepney.bus_messages import message_bus
    from jeepney.io.blocking import Proxy

    deadline = time.monotonic() + timeout
    with closing(secretstorage.dbus_init()) as connection:
        bus = Proxy(message_bus, connection, timeout=min(timeout, 1))
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("The isolated keyring daemon exited before readiness.")
            if bus.NameHasOwner("org.freedesktop.secrets")[0]:
                owner = bus.GetNameOwner("org.freedesktop.secrets")[0]
                if (bus.GetConnectionUnixProcessID(owner)[0] != process.pid or
                        bus.GetConnectionUnixUser(owner)[0] != os.geteuid()):
                    raise RuntimeError("The Secret Service bus owner is not this gate's owned daemon.")
                if backend.status()["available"]:
                    return
            time.sleep(.025)
    raise RuntimeError("The isolated keyring did not become ready.")


def perform(root, daemon):
    os.environ.pop("GETITTAXED_DEVELOPMENT_CREDENTIALS", None)
    secret = "native-credential-fixture-" + secrets.token_hex(32)
    start = time.monotonic()
    with native_fixture(root, daemon) as (lock, unlock, service):
        data = root / "app-data"
        store = SettingsStore(data)
        profile = {"id": "isolated-gate", "protocol": "openai_chat", "model": "synthetic-test", "base_url": "https://example.invalid/v1", "api_key": secret}
        phase("save synthetic credential through SettingsStore")
        saved = store.save({**DEFAULTS, "profiles": [profile]})
        assert saved["profiles"][0]["credential_state"] == "present"
        assert saved["credential_storage"]["persistent"]
        phase("read synthetic credential from a fresh store")
        assert SettingsStore(data).credentials.get("isolated-gate") == secret
        phase("read synthetic credential in a separate process")
        child = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--read-hash", str(data)],
                               check=True, capture_output=True, text=True, timeout=15)
        assert child.stdout.strip() == hashlib.sha256(secret.encode()).hexdigest()
        other = SettingsStore(root / "other-app-data")
        assert other.credentials.get("isolated-gate") == ""
        lock()
        phase("verify locked status and rejected secret access")
        locked = store.get()
        assert locked["credential_storage"]["locked"] is True
        assert locked["profiles"][0]["credential_state"] == "locked"
        assert locked["profiles"][0]["has_api_key"] is True
        try:
            store.credentials.get("isolated-gate")
        except CredentialError as error:
            assert error.state == "locked"
        else:
            raise AssertionError("A locked OS keyring must not yield the credential.")
        unlock()
        phase("verify unlocked retrieval")
        assert SettingsStore(data).credentials.get("isolated-gate") == secret
        for path in root.rglob("*"):
            if path.is_file() and not path.is_symlink():
                assert secret.encode() not in path.read_bytes(), "A test secret was found in a regular file."
        phase("delete synthetic credential in native store")
        store.credentials.set("isolated-gate", None)
        assert SettingsStore(data).credentials.get("isolated-gate") == ""
        assert not store.credentials.backend.contains("isolated-gate"), "Deletion must reach the native store."
        return {"schema": 1, "passed": True, "platform": platform.system(), "machine": platform.machine(),
                "backend": saved["credential_storage"]["backend"], **service,
                "checks": {"fresh_store_retrieval": True, "separate_process_retrieval": True,
                           "application_data_scope_isolation": True, "locked_state_visible": True,
                           "locked_secret_read_rejected": True, "unlocked_retrieval": True,
                           "no_plaintext_secret_in_files": True, "native_deletion_verified": True},
                "elapsed_seconds": round(time.monotonic() - start, 3),
                "finished_at": datetime.now(timezone.utc).isoformat()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--daemon", default="gnome-keyring-daemon")
    parser.add_argument("--inside-session", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--read-hash", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.report:
        args.report = args.report.resolve()
        args.report.parent.mkdir(parents=True, exist_ok=True)
    if args.read_hash:
        os.environ.pop("GETITTAXED_DEVELOPMENT_CREDENTIALS", None)
        store = SettingsStore(args.read_hash)
        if sys.platform == "darwin":
            with macos_fixture_without_optional_ui(store.credentials.backend):
                secret = store.credentials.get("isolated-gate")
        else:
            secret = store.credentials.get("isolated-gate")
        print(hashlib.sha256(secret.encode()).hexdigest())
        return
    if args.inside_session:
        receipt = perform(args.inside_session, args.daemon)
        if args.report:
            args.report.write_text(json.dumps(receipt, indent=2) + "\n")
        print(json.dumps(receipt))
        return
    with tempfile.TemporaryDirectory(prefix="getittaxed-native-credentials-") as temporary:
        root = Path(temporary)
        if sys.platform.startswith("linux"):
            environment = dict(os.environ)
            environment.pop("GETITTAXED_DEVELOPMENT_CREDENTIALS", None)
            for name in ("XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME"):
                path = root / name.lower()
                path.mkdir(mode=0o700)
                environment[name] = str(path)
            command = ["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), "--inside-session", str(root), "--daemon", args.daemon]
            if args.report:
                command += ["--report", str(args.report.resolve())]
            subprocess.run(command, env=environment, check=True, timeout=90)
        else:
            receipt = perform(root, args.daemon)
            if args.report:
                args.report.write_text(json.dumps(receipt, indent=2) + "\n")
            print(json.dumps(receipt))


if __name__ == "__main__":
    main()
