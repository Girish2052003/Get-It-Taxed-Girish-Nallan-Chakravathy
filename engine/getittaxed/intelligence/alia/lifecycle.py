"""OS ownership, audit preemption, login registration, and desktop lifecycle."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from getittaxed.config import atomic_json


def private_root(data_dir):
    from getittaxed.audit_memory import checked_path
    base = Path(data_dir).expanduser().absolute()
    root = checked_path(base / "intelligence" / "alia", directory=True, must_exist=False)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        if root.stat().st_uid != os.getuid():
            raise PermissionError("Persistent intelligence belongs to another OS user.")
        root.chmod(0o700)
    return root


def _ordinary(path):
    from getittaxed.audit_memory import checked_path
    path = checked_path(path, must_exist=False)
    if path.exists() and (not path.is_file() or (os.name != "nt" and path.stat().st_uid != os.getuid())):
        raise PermissionError("The intelligence control file has an invalid owner or type.")
    return path


def read_private_json(path, *, default=None, limit=65536):
    path = _ordinary(Path(path))
    if not path.exists():
        if default is not None:
            return json.loads(json.dumps(default))
        raise FileNotFoundError("The intelligence control record is unavailable.")
    if path.stat().st_size > limit:
        raise ValueError("The intelligence control record exceeds its resource limit.")
    from getittaxed.intelligence.library_packs import strict_json
    value = strict_json(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("The intelligence control record must be an object.")
    return value


def write_private_json(path, value):
    path = _ordinary(Path(path))
    atomic_json(path, value)
    if os.name != "nt":
        path.chmod(0o600)


class OwnershipBusy(RuntimeError):
    pass


class FileLock:
    """Kernel-released ownership; a stale PID/file never establishes liveness."""
    def __init__(self, path, *, timeout=0):
        self.path, self.timeout, self.descriptor = Path(path), timeout, None
        self._release_uncertain = False

    @property
    def released(self):
        return self.descriptor is None and not self._release_uncertain

    def acquire(self):
        if self._release_uncertain:
            raise RuntimeError("Intelligence ownership release is uncertain; restart before acquiring it again.")
        if self.descriptor is not None:
            return self
        if not isinstance(self.timeout, (float, int)) or not 0 <= self.timeout <= 30:
            raise ValueError("Intelligence ownership waits must be bounded by 30 seconds.")
        path = _ordinary(self.path)
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        deadline = time.monotonic() + self.timeout
        try:
            os.set_inheritable(descriptor, False)
            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"0")
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt
                        os.lseek(descriptor, 0, os.SEEK_SET)
                        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.descriptor = descriptor
                    return self
                except (BlockingIOError, PermissionError, OSError) as exc:
                    import errno
                    if getattr(exc, "errno", None) not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                    if time.monotonic() >= deadline:
                        raise OwnershipBusy("Another application operation owns the intelligence resource.") from None
                    time.sleep(min(.05, max(0, deadline - time.monotonic())))
        except BaseException as error:
            self._release_uncertain = True
            try:
                os.close(descriptor)
            except BaseException as cleanup_error:
                error.add_note("Ownership descriptor cleanup also failed: " + type(cleanup_error).__name__)
            else:
                self._release_uncertain = False
            raise

    def close(self):
        if self.descriptor is not None:
            descriptor, self.descriptor = self.descriptor, None
            self._release_uncertain = True
            error = None
            # Explicit unlock plus close is necessary for Windows byte locks.
            try:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            except BaseException as exc:
                error = exc
            try:
                os.close(descriptor)
            except BaseException as exc:
                if error is None:
                    error = exc
                else:
                    error.add_note("Ownership descriptor close also failed: " + type(exc).__name__)
            else:
                self._release_uncertain = False
            if error is not None:
                raise error

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *args):
        self.close()


def locked(path):
    try:
        with FileLock(path):
            return False
    except OwnershipBusy:
        return True


class ForegroundLease:
    def __init__(self, coordinator, kind, timeout):
        if kind not in {"audit", "maintenance", "update"}:
            raise ValueError("Unknown foreground intelligence reservation.")
        if not isinstance(timeout, (float, int)) or not 0 <= timeout <= 30:
            raise ValueError("Intelligence ownership waits must be bounded by 30 seconds.")
        deadline = time.monotonic() + timeout
        self.kind, self.coordinator = kind, coordinator
        # Observers briefly acquire foreground.lock to inspect kernel ownership.
        # A separate writer-only gate preserves immediate rejection of another
        # real operation while an admitted writer waits for an observer to leave.
        self.owner = FileLock(coordinator.root / "foreground-owner.lock")
        self.intent = FileLock(coordinator.root / "foreground.lock")
        self.work = FileLock(coordinator.root / "work.lock")
        self.closed = False
        self.owner.acquire()
        try:
            self.intent.timeout = max(0, deadline - time.monotonic())
            self.intent.acquire()
            # Publishing intent makes optional training cancel before waiting
            # for exclusive access; the audit begins only after acknowledgement.
            coordinator.wake()
            self.work.timeout = max(0, deadline - time.monotonic())
            self.work.acquire()
        except BaseException as error:
            try:
                self.close()
            except BaseException as cleanup_error:
                error.add_note("Foreground ownership cleanup also failed: " + type(cleanup_error).__name__)
            raise

    @property
    def released(self):
        return all(lock.released for lock in (self.work, self.intent, self.owner))

    def close(self):
        if not self.closed:
            self.closed = True
            error = None
            for lock in (self.work, self.intent, self.owner):
                try:
                    lock.close()
                except BaseException as exc:
                    if error is None:
                        error = exc
            try:
                self.coordinator.wake()
            except BaseException as exc:
                if error is None:
                    error = exc
            if error is not None:
                raise error

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class Coordination:
    def __init__(self, data_dir, wake=None):
        self.root = private_root(data_dir)
        self._wake = wake or (lambda: None)

    def wake(self):
        self._wake()

    def foreground_pending(self):
        return locked(self.root / "foreground.lock")

    def foreground(self, kind="audit", *, timeout=10):
        return ForegroundLease(self, kind, timeout)

    def work(self, *, timeout=0):
        return FileLock(self.root / "work.lock", timeout=timeout)


def runtime_command(data_dir, action="supervise"):
    # A direct trusted script path also works with the private Windows runtime
    # when Explorer supplies a different working directory at user login.
    interpreter = Path(sys.executable).absolute()
    if os.name == "nt" and interpreter.with_name("pythonw.exe").is_file():
        interpreter = interpreter.with_name("pythonw.exe")
    return [str(interpreter), "-B", "-X", "utf8", str(Path(__file__).with_name("runtime.py")),
            action, "--data-dir", str(Path(data_dir).absolute())]


class LoginStartup:
    """Current-user registration only; no administrator service or global hook."""
    def __init__(self, data_dir, *, config_home=None):
        from hashlib import sha256
        self.data_dir = Path(data_dir).absolute()
        self.identity = "getittaxed-alia-" + sha256(os.fsencode(self.data_dir)).hexdigest()[:12]
        configured = os.environ.get("XDG_CONFIG_HOME", "")
        self.config_home = Path(config_home) if config_home is not None else (
            Path(configured) if configured and Path(configured).is_absolute() else Path.home() / ".config")

    @staticmethod
    def _systemd_quote(value):
        # Unit files are not shell scripts. Percent specifiers and shell-like
        # quoting must be escaped for systemd's own command parser.
        if any(ord(c) < 32 for c in value):
            raise ValueError("The startup command contains an unsafe control character.")
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'

    def unit(self):
        command = " ".join(self._systemd_quote(value) for value in runtime_command(self.data_dir))
        return ("[Unit]\nDescription=Get It Taxed authorized local intelligence\nAfter=graphical-session.target\n"
                "[Service]\nType=simple\nExecStart=" + command + "\nRestart=on-failure\nRestartSec=5\n"
                "TimeoutStopSec=15\nKillMode=control-group\nUMask=0077\n"
                "StandardOutput=null\nStandardError=null\n[Install]\nWantedBy=default.target\n")

    def configure(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("Choose whether this user may start intelligence at login.")
        if os.name == "nt":
            import winreg
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                    0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    winreg.SetValueEx(key, self.identity, 0, winreg.REG_SZ,
                                     subprocess.list2cmdline(runtime_command(self.data_dir)))
                else:
                    try:
                        winreg.DeleteValue(key, self.identity)
                    except FileNotFoundError:
                        pass
            return {"registered": enabled, "backend": "windows_current_user_run"}
        if not sys.platform.startswith("linux"):
            return {"registered": False, "backend": "unsupported", "reason": "Login startup is supported on Windows and Linux."}
        directory = self.config_home / "systemd" / "user"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = _ordinary(directory / (self.identity + ".service"))
        if enabled:
            with path.open("w", encoding="utf-8") as handle:
                handle.write(self.unit())
            path.chmod(0o600)
        commands = [["systemctl", "--user", "daemon-reload"],
                    ["systemctl", "--user", "enable" if enabled else "disable", self.identity + ".service"]]
        results = []
        for command in commands:
            try:
                results.append(subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL, timeout=5, check=False).returncode == 0)
            except (OSError, subprocess.TimeoutExpired):
                results.append(False)
        if not enabled:
            path.unlink(missing_ok=True)
        return {"registered": bool(enabled and all(results)), "backend": "linux_user_systemd",
                "unit_written": bool(enabled),
                "reason": None if all(results) else "The user service manager is unavailable; the current detached runtime still works."}

    def status(self):
        try:
            if os.name == "nt":
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                    0, winreg.KEY_QUERY_VALUE) as key:
                    value, kind = winreg.QueryValueEx(key, self.identity)
                return {"registered": kind == winreg.REG_SZ and value == subprocess.list2cmdline(runtime_command(self.data_dir)),
                        "backend": "windows_current_user_run"}
            if sys.platform.startswith("linux"):
                directory = self.config_home / "systemd" / "user"
                path = _ordinary(directory / (self.identity + ".service"))
                enabled = directory / "default.target.wants" / path.name
                valid = path.is_file() and path.stat().st_size < 32768 and path.read_text(encoding="utf-8") == self.unit()
                return {"registered": bool(valid and enabled.is_symlink() and enabled.resolve() == path),
                        "unit_written": bool(valid), "backend": "linux_user_systemd"}
        except (OSError, ValueError):
            pass
        return {"registered": False, "backend": "not_registered"}


class RuntimeController:
    """Desktop facade. A successful close never kills an authorized daemon."""
    def __init__(self, data_dir, service, settings_getter, *, active_audit=lambda: False, fresh_install=False):
        from .policy import PolicyStore
        self.data_dir, self.service, self.settings_getter = Path(data_dir).absolute(), service, settings_getter
        self.root = private_root(data_dir)
        self.policy = PolicyStore(data_dir, fresh_install=fresh_install)
        self.active_audit = active_audit
        self.coordination = Coordination(data_dir, self._wake)
        self.local = None
        self._operations = None
        self._lock = threading.RLock()
        self._update_lease = None
        self._closed = False
        self._spawned = None
        self._startup = LoginStartup(self.data_dir).status()
        self._last = {"state": "not_started"}

    def _client(self):
        from .runtime import RuntimeClient
        return RuntimeClient(self.data_dir)

    def _wake(self):
        if self.local is not None:
            self.service.background.wake()
        try:
            self._client().request("wake", timeout=.3)
        except (OSError, ValueError, RuntimeError):
            pass

    def _stop_local(self):
        if self.local is not None:
            self.local.close()
            self.local = None

    def start(self):
        from .runtime import RuntimeUnavailable, VersionMismatch
        from .supervisor import ProactiveSupervisor
        with self._lock:
            if self._closed:
                raise RuntimeError("The desktop intelligence controller is closed.")
            if self._update_lease is not None:
                return {"state": "quiesced", "reason": "application_update_pending"}
            marker = self.root / "update-quiescence.json"
            # Only an explicit desktop launch can leave update quiescence. The
            # login supervisor cannot authorize starting a different version.
            if marker.exists():
                from getittaxed import __version__
                saved = read_private_json(marker)
                if saved.get("protocol") != 1:
                    return {"state": "incompatible", "reason": "update_protocol"}
                marker.unlink()
            if not self.policy.authorized(self.service):
                if self.local is None or not self.local.status()["running"]:
                    self._stop_local()
                    self.local = ProactiveSupervisor(self.service, self.policy, self.coordination,
                        settings_getter=self.settings_getter, active_audit=self.active_audit, persistent=False)
                    self.local.start()
                self._last = {"state": "desktop_only", "authorized": False}
                return self._last
            self._stop_local()
            if self.policy.get()["login_startup"] and not self._startup.get("registered"):
                # The existing login permission follows the current desktop's
                # trusted private interpreter after an approved version update.
                self._startup = LoginStartup(self.data_dir).configure(True)
            try:
                result = self._client().request("hello")
                self._last = {"state": "connected", **result}
                return self._last
            except VersionMismatch:
                # The current desktop can stop an authenticated older
                # control protocol without asking it to interpret new jobs.
                # Keep the existing persistence permission, but replace the
                # old process before this version begins background mutation.
                try:
                    self.quiesce_for_update(timeout=5)
                except (RuntimeError, TimeoutError):
                    self._last = {"state": "incompatible", "reason": "runtime_version_mismatch"}
                    return self._last
                self._update_lease.close()
                self._update_lease = None
                marker.unlink(missing_ok=True)
            except (OSError, RuntimeUnavailable, ValueError):
                pass
            kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                      "stderr": subprocess.DEVNULL, "close_fds": True}
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                kwargs["start_new_session"] = True
            self._spawned = subprocess.Popen(runtime_command(self.data_dir), **kwargs)
            threading.Thread(target=self._spawned.wait, daemon=True,
                             name="GetItTaxed-ALIA-child-reaper").start()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    result = self._client().request("hello", timeout=.5)
                    self._last = {"state": "connected", **result}
                    return self._last
                except (OSError, RuntimeUnavailable, ValueError):
                    time.sleep(.05)
            self._last = {"state": "starting", "authorized": True,
                          "reason": "The authorized runtime has not completed its local handshake yet."}
            return self._last

    def notify_activity(self, idle_ms=None):
        if idle_ms is not None and (type(idle_ms) is not int or not 0 <= idle_ms <= 86400000):
            raise ValueError("App idle time must be from zero to one day in milliseconds.")
        self.service.notify_activity(idle_ms)
        try:
            self._client().request("activity", {"idle_ms": idle_ms}, timeout=.3)
        except (OSError, RuntimeError, ValueError):
            pass

    def foreground(self, kind="audit", *, timeout=10):
        return self.coordination.foreground(kind, timeout=timeout)

    def status(self):
        from getittaxed import __version__
        runtime = dict(self._last)
        try:
            runtime = self._client().request("status", timeout=.5)
        except (OSError, RuntimeError, ValueError) as exc:
            if self.local is not None:
                runtime = {"state": "desktop_only", "scheduler": self.local.status()}
            else:
                runtime = {"state": "unavailable", "reason": type(exc).__name__}
        from .provisioning import catalogue_snapshot
        catalogue = catalogue_snapshot(self.data_dir)
        return {"version": 1, "application_version": __version__, **self.policy.status(self.service),
                "runtime": runtime, "startup": dict(self._startup),
                "catalogue": {"sha256": catalogue["sha256"], "sources": catalogue["count"]},
                "foreground_active": self.coordination.foreground_pending()}

    def configure(self, params, *, onboarding=False):
        if not isinstance(params, dict) or set(params) - {"choices", "consent", "catalogue_sha256"}:
            raise ValueError("Unknown intelligence onboarding request.")
        if not isinstance(params.get("choices", {}), dict):
            raise ValueError("Intelligence onboarding choices must be an object.")
        if onboarding and params.get("consent") is not True:
            raise ValueError("Confirm the disclosed intelligence choices before enabling them.")
        commitment = params.get("catalogue_sha256")
        if params.get("choices", {}).get("autonomous_provisioning") is True:
            from .provisioning import catalogue_snapshot
            catalogue = catalogue_snapshot(self.data_dir)
            if not catalogue["count"] or (commitment is not None and commitment != catalogue["sha256"]):
                raise ValueError("Review the current configured catalogue before authorizing autonomous provisioning.")
            commitment = catalogue["sha256"]
        result = self.policy.configure(params.get("choices", {}), consent=params.get("consent") is True,
            service=self.service, catalogue_sha256=commitment)
        current = self.policy.get()
        self._startup = LoginStartup(self.data_dir).configure(current["login_startup"])
        if not self.policy.authorized(self.service):
            try:
                self._client().request("stop")
            except (OSError, RuntimeError, ValueError):
                pass
        self._last = self.start()
        return {**result, "runtime": self._last, "startup": self._startup}

    def quiesce_for_update(self, *, timeout=10):
        from getittaxed import __version__
        if not isinstance(timeout, (int, float)) or not 0 < timeout <= 30:
            raise ValueError("Update quiescence requires a bounded wait.")
        with self._lock:
            if self._update_lease is not None:
                return {"state": "quiesced", "protocol": 1, "version": __version__}
            write_private_json(self.root / "update-quiescence.json",
                               {"protocol": 1, "version": __version__, "requested_epoch": time.time()})
            self._stop_local()
            try:
                self._client().request("quiesce", timeout=min(timeout, 2), allow_version_mismatch=True)
            except (OSError, RuntimeError, ValueError):
                pass
            deadline = time.monotonic() + timeout
            while locked(self.root / "daemon.lock") or locked(self.root / "supervisor.lock"):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Persistent intelligence has not stopped; no application update may activate yet.")
                time.sleep(.05)
            self._update_lease = self.foreground("update", timeout=max(0, deadline - time.monotonic()))
            self._last = {"state": "quiesced", "protocol": 1, "version": __version__}
            return dict(self._last)

    def resume_after_update_failure(self):
        """Release an abandoned staging barrier without authorizing activation."""
        with self._lock:
            if self._update_lease is not None:
                self._update_lease.close()
                self._update_lease = None
            (self.root / "update-quiescence.json").unlink(missing_ok=True)
            if self.service is None:
                return {"state": "learning_unavailable", "update_barrier_released": True}
            return self.start()

    def dispatch(self, method, params):
        action = method.removeprefix("intelligence.alia.")
        if action.startswith(("source.", "operations.")):
            if self.service is None:
                return {"status": "learning_unavailable"}
            if self._operations is None:
                from .operational_runtime import OperationalRuntime
                self._operations = OperationalRuntime(self.service, policy=self.policy)
            if action == "source.authorize":
                with self.foreground("maintenance"):
                    result = self._operations.dispatch(method, params)
            else:
                # Permission reduction must interrupt the running worker,
                # rather than wait for that worker's lease to finish.
                result = self._operations.dispatch(method, params)
            self._wake()
            return result
        if action in {"policy", "runtime.status"}:
            return self.status()
        if action == "onboard":
            return self.configure(params, onboarding=True)
        if action == "configure":
            return self.configure(params)
        if action == "runtime.start":
            return self.start()
        if action == "runtime.stop":
            return self.configure({"choices": {"persistent_runtime": False}})
        raise ValueError("Unknown persistent intelligence request.")

    def close(self):
        with self._lock:
            self._closed = True
            self._stop_local()
            if self._update_lease is not None:
                self._update_lease.close()
                self._update_lease = None
