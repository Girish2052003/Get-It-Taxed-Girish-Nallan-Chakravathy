"""Stable macOS/Linux launcher; independent of the replaceable audit runtime.

Packaging supplies native_identity.py, the pinned public key, cryptography and
a separate private CPython. No application import is needed for recovery.
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


class RecoveryError(RuntimeError):
    pass


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def read_json(path, budget=16 * 1024**2):
    if not path.is_file() or path.stat().st_size > budget:
        raise RecoveryError("Missing or oversized application metadata.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise RecoveryError("Application metadata is invalid.") from exc
    if not isinstance(value, dict):
        raise RecoveryError("Application metadata must be an object.")
    return value


def atomic_json(path, value):
    descriptor, name = tempfile.mkstemp(prefix=".journal-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as target:
            target.write(canonical(value))
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class RecoveryLauncher:
    def __init__(self, root):
        self.root = Path(root).absolute()
        self.app = self.root / "app"
        self.journal = self.root / "update-transaction.json"
        self._lock_descriptor = None
        self.ordinary(self.root)
        identity = self.ordinary(self.root / "bootstrap/native_identity.py")
        spec = importlib.util.spec_from_file_location("getittaxed_stable_native_identity", identity)
        if spec is None or spec.loader is None:
            raise RecoveryError("The stable native identity component is unavailable.")
        self.identity = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.identity)

    def ordinary(self, path):
        path = Path(path).absolute()
        if not path.is_relative_to(self.root):
            raise RecoveryError("A recovery path escaped the installation.")
        for parent in (path, *path.parents):
            if parent.is_symlink():
                raise RecoveryError("Recovery paths cannot pass through filesystem links.")
            if parent == self.root:
                break
        return path

    @staticmethod
    def member(name):
        if not isinstance(name, str) or any(ord(c) < 32 for c in name):
            raise RecoveryError("An application manifest has an unsafe file path.")
        path = PurePosixPath(name)
        if str(path) != name or path.is_absolute() or len(path.parts) < 2 or path.parts[0] != "app" or ".." in path.parts or "\\" in name or ":" in name:
            raise RecoveryError("An application manifest has an unsafe file path.")
        return path

    @contextmanager
    def lock(self, seconds=150):
        if self._lock_descriptor is not None:
            raise RecoveryError("The application ownership lock is already held by this launcher.")
        path = self.ordinary(self.root / "update.lock")
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            deadline = time.monotonic() + seconds
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise RecoveryError("Get It Taxed is already running. Close its existing window before restarting or updating.")
                    time.sleep(0.15)
            self._lock_descriptor = descriptor
            yield
        finally:
            self._lock_descriptor = None
            # Do not explicitly LOCK_UN: the inherited open-file description
            # keeps ownership while the native desktop survives this launcher.
            os.close(descriptor)

    def verify(self, directory, manifest_hash=None, *, require_signature=False):
        directory = self.ordinary(directory)
        receipt = self.ordinary(directory / "installed-release.json")
        initial = not receipt.exists() and directory == self.app and manifest_hash is None
        if initial:
            receipt = self.ordinary(self.root / "manifest.json")
        if manifest_hash is not None and (not re.fullmatch(r"[0-9a-f]{64}", str(manifest_hash)) or not receipt.is_file() or digest(receipt) != manifest_hash):
            raise RecoveryError("The recorded application manifest changed.")
        manifest = read_json(receipt)
        target = self.identity.validate_platform(manifest.get("platform"))
        if not target.startswith(("linux-", "osx-")) or manifest.get("launcher_protocol", 1) != 1:
            raise RecoveryError("The stable launcher cannot execute this application platform or protocol.")
        signature = self.ordinary(directory / "installed-release.signature")
        if signature.is_file():
            key = self.ordinary(self.root / "bootstrap/release-public-key.txt")
            if signature.stat().st_size > 1024 or not key.is_file() or key.stat().st_size > 1024:
                raise RecoveryError("The publisher signature or pinned key is invalid.")
            try:
                Ed25519PublicKey.from_public_bytes(base64.b64decode(key.read_text().strip(), validate=True)).verify(
                    base64.b64decode(signature.read_text().strip(), validate=True), canonical(manifest))
            except (ValueError, TypeError, InvalidSignature) as exc:
                raise RecoveryError("Publisher verification failed during activation.") from exc
        elif require_signature or (not initial and manifest.get("receipt") != "installed baseline"):
            raise RecoveryError("The selected update is missing its publisher signature.")
        files = manifest.get("files")
        executable = manifest.get("executable_files")
        required = {"app/GetItTaxed.Desktop", "app/GetItTaxed.Desktop.dll", "app/GetItTaxed.Desktop.runtimeconfig.json",
                    "app/engine/runtime/bin/python3.12", "app/engine/getittaxed/__init__.py",
                    "app/engine/getittaxed/__main__.py", "app/engine/getittaxed/service.py",
                    "app/" + self.identity.PLATFORM_MARKER}
        if not isinstance(files, dict) or not required <= files.keys() or {"app/installed-release.json", "app/installed-release.signature"} & files.keys():
            raise RecoveryError("The application manifest is missing required components or includes local metadata.")
        if not isinstance(executable, list) or any(not isinstance(name, str) for name in executable) or len(set(executable)) != len(executable) or not set(executable) <= files.keys():
            raise RecoveryError("The application executable permission declaration is invalid.")
        if not {"app/GetItTaxed.Desktop", "app/engine/runtime/bin/python3.12"} <= set(executable):
            raise RecoveryError("The application or interpreter lacks executable permission.")
        actual = set()
        for path in directory.rglob("*"):
            self.ordinary(path)
            mode = path.lstat().st_mode
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise RecoveryError("The application contains a non-regular file.")
            if path.is_file() and path.name not in ("installed-release.json", "installed-release.signature"):
                actual.add("app/" + path.relative_to(directory).as_posix())
            elif path.is_file() and path.parent != directory:
                actual.add("app/" + path.relative_to(directory).as_posix())
        if actual != set(files):
            raise RecoveryError("The installed file population differs from its recorded release.")
        for name, expected in files.items():
            member = self.member(name)
            path = self.ordinary(directory.joinpath(*member.parts[1:]))
            if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected) or digest(path) != expected:
                raise RecoveryError("An application file differs from its recorded release.")
            if stat.S_IMODE(path.stat().st_mode) != (0o755 if name in executable else 0o644):
                raise RecoveryError("An application executable permission changed.")
        self.identity.validate_payload_platform(target, lambda name: (directory / name).open("rb"), True)
        measured = self.identity.architecture_info()
        if measured.get("process_platform") != target:
            raise RecoveryError("The stable launcher and application must use the same native operating system and process architecture.")
        return target

    def read_journal(self):
        value = read_json(self.ordinary(self.journal), 1024**2)
        operation = value.get("operation")
        expected = {"install": (".update-staging/app", "rollback"), "rollback": ("rollback", "rollback-failed")}
        if value.get("protocol") != 1 or operation not in expected or (value.get("incoming"), value.get("backup")) != expected[operation]:
            raise RecoveryError("The pending update has an invalid protocol or path.")
        if value.get("state") not in ("prepared", "move_old", "move_new", "testing", "committed"):
            raise RecoveryError("The pending update has an invalid recovery state.")
        self.identity.validate_platform(value.get("platform"))
        ids = value.get("wait_pids")
        if not isinstance(ids, list) or len(ids) > 16 or any(type(pid) is not int or not 1 < pid < 2**31 for pid in ids):
            raise RecoveryError("The pending update has invalid process identifiers.")
        for key in ("manifest_sha256", "previous_manifest_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", str(value.get(key))):
                raise RecoveryError("The pending update has an invalid manifest commitment.")
        return value

    def save_state(self, value, state):
        value["state"] = state
        atomic_json(self.journal, value)

    @staticmethod
    def alive(pid):
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def wait_for_owners(self, journal):
        deadline = time.monotonic() + 90
        while any(self.alive(pid) for pid in journal["wait_pids"]):
            if time.monotonic() >= deadline:
                raise RecoveryError("The audit application did not close; activation was cancelled.")
            time.sleep(0.15)

    def remove(self, path):
        path = self.ordinary(path)
        if path == self.root:
            raise RecoveryError("The installation root cannot be removed by recovery.")
        if path.exists():
            shutil.rmtree(path)

    def move(self, source, target):
        self.ordinary(source)
        self.ordinary(target)
        os.replace(source, target)
        sync_directory(self.root)

    def activate(self):
        if not self.journal.exists():
            raise RecoveryError("No prepared update was found.")
        value = self.read_journal()
        if value["state"] != "prepared":
            self.recover()
            raise RecoveryError("An interrupted update was recovered. Prepare the update again.")
        self.wait_for_owners(value)
        incoming, backup = self.root / value["incoming"], self.root / value["backup"]
        selected = self.verify(incoming, value["manifest_sha256"], require_signature=value["operation"] == "install")
        previous = self.verify(self.app, value["previous_manifest_sha256"])
        if selected != previous or selected != value["platform"]:
            raise RecoveryError("An update cannot change the installed operating system or architecture.")
        self.remove(backup)
        self.save_state(value, "move_old")
        self.move(self.app, backup)
        self.save_state(value, "move_new")
        self.move(incoming, self.app)
        self.save_state(value, "testing")
        self.verify(self.app, value["manifest_sha256"])
        if self.start(["--smoke-test"], seconds=90) != 0:
            raise RecoveryError("The updated desktop could not initialize its private audit engine.")
        self.save_state(value, "committed")
        self.journal.unlink()
        sync_directory(self.root)
        self.log("Update committed after desktop/private-engine health verification.")

    def recover(self):
        if not self.journal.exists():
            return
        value = self.read_journal()
        state, backup = value["state"], self.root / value["backup"]
        if state == "committed":
            if self.verify(self.app, value["manifest_sha256"]) != value["platform"]:
                raise RecoveryError("The committed update has an incompatible platform.")
            self.journal.unlink()
            sync_directory(self.root)
            return
        if state != "prepared" and backup.exists():
            if self.verify(backup, value["previous_manifest_sha256"]) != value["platform"]:
                raise RecoveryError("The recovery baseline has an incompatible platform.")
            failed = self.root / ".failed-update"
            self.remove(failed)
            if self.app.exists():
                self.move(self.app, failed)
            self.move(backup, self.app)
            self.log("An interrupted or unsuccessful update was restored to the previous version.")
        if self.verify(self.app, value["previous_manifest_sha256"]) != value["platform"]:
            raise RecoveryError("No complete compatible previous application is available.")
        self.journal.unlink()
        sync_directory(self.root)

    def start(self, arguments, *, seconds=None):
        if self._lock_descriptor is None:
            with self.lock(seconds=3):
                return self.start(arguments, seconds=seconds)
        self.verify(self.app)
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["PYTHONNOUSERSITE"] = "1"
        process = subprocess.Popen([str(self.app / "GetItTaxed.Desktop"), *arguments], cwd=self.app,
                                   env=environment, start_new_session=True,
                                   pass_fds=(self._lock_descriptor,))
        try:
            return process.wait(timeout=seconds)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            raise RecoveryError("The application health check did not finish within its deadline.")

    def log(self, message):
        try:
            with self.ordinary(self.root / "update-recovery.log").open("a", encoding="utf-8") as target:
                target.write(datetime.now(timezone.utc).isoformat() + " " + message + "\n")
        except OSError:
            pass


def main(arguments=None):
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    launcher = None
    try:
        launcher = RecoveryLauncher(Path(__file__).resolve().parents[1])
        if "--architecture" in arguments:
            if len(arguments) != 2 or arguments[0] != "--architecture":
                raise RecoveryError("Use --architecture followed by a JSON output path.")
            result = launcher.identity.architecture_info()
            result["payload_platform"] = launcher.verify(launcher.app)
            atomic_json(Path(arguments[1]).absolute(), result)
            return 0
        activation = "--activate" in arguments
        quiet = "--no-launch" in arguments or "--recover-only" in arguments
        with launcher.lock(150 if activation else 3):
            if activation:
                try:
                    launcher.activate()
                except Exception as exc:
                    launcher.log("Update failed: " + type(exc).__name__ + ": " + str(exc))
                    launcher.recover()
                    if not quiet:
                        launcher.start([])
                    return 1
            else:
                launcher.recover()
            if quiet:
                return 0
            forwarded = [arg for arg in arguments if arg != "--activate"]
            seconds = 300 if "--integration-test" in forwarded else 90 if "--smoke-test" in forwarded else None
            return launcher.start(forwarded, seconds=seconds)
    except Exception as exc:
        message = "Get It Taxed could not start or restore its installation: " + str(exc)
        if launcher is not None:
            launcher.log(message)
        print(message, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
