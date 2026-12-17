"""Observe installed ALIA startup and process-loss recovery on the actual OS.

This is a synthetic retained-work fixture, not an OS login/reboot experiment or
a learning-speed benchmark. Registration, private Python, engine-owner exit,
authenticated IPC, process termination and recovery are real native operations.
No resource observations, runtime commands or OS registration APIs are replaced.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import math
import ntpath
import os
from pathlib import Path
import queue
import re
import select
import signal
import socket
import subprocess
import sys
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = {"win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64"}
STAGES = ("registered_start", "owner_connected", "owner_exited", "daemon_recovered",
          "all_processes_lost", "registered_restart", "revoked")
COMPANY = "synthetic installed startup acceptance"


def demand(value, reason):
    if not value:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def file_digest(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def text_digest(path):
    return hashlib.sha256(Path(path).read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def engine_sources(directory):
    from plugin_assets import PLUGIN_FILES

    directory = Path(directory)
    paths = sorted(directory.rglob("*.py")) + [directory / "release-public-key.txt"]
    demand(paths and all(path.is_file() and not path.is_symlink() for path in paths),
           "The complete installed engine source population is required.")
    sources = {"engine/getittaxed/" + path.relative_to(directory).as_posix(): text_digest(path) for path in paths}
    plugin = directory / "plugin_source"
    if plugin.exists() or plugin.is_symlink():
        # Preserve earlier receipts when the engine predates plugin templates.
        assets = {}
        demand(plugin.is_dir() and not plugin.is_symlink(), "Invalid plugin source directory.")
        for path in plugin.rglob("*"):
            demand(not path.is_symlink(), "Plugin sources cannot include links.")
            if not path.is_dir():
                demand(path.is_file(), "Plugin sources must be regular files.")
                assets["engine/getittaxed/" + path.relative_to(directory).as_posix()] = file_digest(path)
        demand(assets.keys() == PLUGIN_FILES, "Incomplete or unexpected plugin sources.")
        sources.update(assets)
    return sources


def source_identity(root=ROOT):
    root = Path(root)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True,
                            capture_output=True, text=True, timeout=10).stdout.strip()
    demand(re.fullmatch(r"[a-f0-9]{40}", commit), "Installed acceptance needs the exact candidate commit.")
    return {"source_commit": commit, "source_hash_format": "utf8-lf",
            "engine_sha256": engine_sources(root / "engine/getittaxed"),
            "acceptance_script_sha256": text_digest(root / "scripts/verify_alia_installation.py")}


def positive(value):
    return type(value) is int and value > 0


def sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def validate_result(result, expected_platform, expected_version, *, expected_source):
    """Reject flags-only, stale, unbound, or inconsistent installed observations."""
    from verify_native_distribution import execution_mode, native_execution_verdict
    demand(expected_platform in PLATFORMS and result.get("schema_version") == 1
           and result.get("kind") == "installed_alia_lifecycle" and result.get("passed") is True
           and result.get("platform") == expected_platform
           and result.get("application_version") == expected_version,
           "Installed ALIA acceptance is absent or belongs to another platform/version.")
    demand(result.get("source_identity") == expected_source
           and expected_source.get("source_hash_format") == "utf8-lf"
           and re.fullmatch(r"[a-f0-9]{40}", str(expected_source.get("source_commit", "")))
           and sha256(expected_source.get("acceptance_script_sha256"))
           and expected_source.get("engine_sha256")
           and result.get("installed_engine_sha256") == expected_source["engine_sha256"],
           "Installed ALIA evidence does not bind the actual complete candidate engine and probe.")
    runtime = result.get("runtime_architecture", {})
    try:
        mode = execution_mode(runtime, expected_platform, allow_wow64=expected_platform == "win-x86")
    except RuntimeError as error:
        raise ValueError("Installed process architecture was not actually observed.") from error
    demand(result.get("execution_mode") == mode
           and result.get("native_execution") is native_execution_verdict(mode)
           and result.get("running_executable_verified") is True
           and sha256(result.get("private_runtime_sha256")),
           "Installed ALIA lacks actual private-process architecture and executable identity.")
    demand(result.get("scope") == "installed_command_and_process_loss"
           and result.get("synthetic_workload") is True
           and result.get("resource_observations_overridden") is False
           and result.get("os_login_event_observed") is False
           and result.get("os_reboot_observed") is False
           and result.get("gui_close_observed") is False,
           "Installed component acceptance must not claim an unobserved OS event or GUI exit.")
    workload = result.get("workload", {})
    demand(workload.get("background_idle_seconds") == 86400
           and workload.get("background_max_attempts") == 4
           and workload.get("initial_job_state") == "running" and workload.get("initial_job_attempts") == 1
           and workload.get("post_owner_training_completion_claimed") is False,
           "The synthetic claimed-work fixture and its actual idle policy must be disclosed.")
    registration = result.get("registration", {})
    backends = ({"windows_current_user_run", "windows_current_user_startup_folder"}
                if expected_platform.startswith("win-") else {"linux_user_systemd"})
    demand(registration.get("backend") in backends and registration.get("before_registered") is False
           and registration.get("registered") is True and registration.get("after_registered") is False
           and sha256(registration.get("command_sha256"))
           and sha256(registration.get("registration_sha256"))
           and registration.get("installed_target_verified") is True,
           "Actual isolated startup registration, installed target and removal must be observed.")
    argv = registration.get("target_argv", [])
    demand(isinstance(argv, list) and len(argv) == 8
           and argv[1:4] == ["-B", "-X", "utf8"] and argv[5:7] == ["supervise", "--data-dir"]
           and argv[4].replace("\\", "/").endswith("/app/engine/getittaxed/intelligence/alia/runtime.py")
           and digest(argv) == registration["command_sha256"],
           "The configured startup command does not identify the installed ALIA entry point.")
    if expected_platform.startswith("win-"):
        serialized = subprocess.list2cmdline(argv)
        units = len(serialized.encode("utf-16-le")) // 2
        demand(registration.get("serialized_command_utf16_units") == units,
               "The complete actual Windows startup command length must be recorded.")
        if registration["backend"] == "windows_current_user_run":
            demand(0 < units <= 260 and registration.get("invocation") == "windows_create_process_run_value"
                   and registration.get("registration_sha256") == digest(serialized),
                   "The actual Windows Run value exceeds or differs from the OS startup contract.")
        else:
            actual = {key: registration.get(key) for key in ("shortcut_target", "shortcut_arguments", "shortcut_working_directory")}
            demand(260 < units < 32767 and registration.get("invocation") == "windows_shell_execute_shortcut"
                   and registration.get("shortcut_current_user_folder") is True
                   and sha256(registration.get("shortcut_sha256"))
                   and isinstance(actual["shortcut_target"], str)
                   and isinstance(actual["shortcut_working_directory"], str)
                   and ntpath.normcase(ntpath.normpath(actual["shortcut_target"])) == ntpath.normcase(ntpath.normpath(argv[0]))
                   and actual["shortcut_arguments"] == subprocess.list2cmdline(argv[1:])
                   and ntpath.normcase(ntpath.normpath(actual["shortcut_working_directory"])) == ntpath.normcase(ntpath.dirname(argv[0]))
                   and registration["registration_sha256"] == digest({**actual, "shortcut_sha256": registration["shortcut_sha256"]}),
                   "Long Windows startup commands need actual current-user shortcut readback and shell invocation.")
    else:
        demand(registration.get("manager_observed") is True
               and registration.get("unit_enabled") is True
               and registration.get("fragment_matches") is True,
               "Linux acceptance requires the actual enabled user-manager unit.")
    observations = result.get("observations", [])
    demand(isinstance(observations, list) and [row.get("stage") for row in observations] == list(STAGES),
           "All ordered installed owner/recovery/revocation observations are required.")
    times = [row.get("elapsed_seconds") for row in observations]
    demand(all(type(value) in (float, int) and math.isfinite(value) and value >= 0 for value in times)
           and times == sorted(times), "Installed observation times must be finite and ordered.")
    stages = {row["stage"]: row for row in observations}
    state_identity = None
    for row in observations[:-1]:
        state = row.get("retained_state", {})
        job = state.get("job", {})
        identity = {key: state.get(key) for key in ("scope_key", "feedback_sha256", "model_ids", "models_sha256", "background_max_attempts")}
        identity["job"] = {key: job.get(key) for key in ("id", "scope", "capability", "target_seq")}
        demand(sha256(state.get("scope_key")) and sha256(state.get("feedback_sha256"))
               and state.get("background_max_attempts") == workload["background_max_attempts"]
               and sha256(state.get("models_sha256")) and state.get("model_ids")
               and all(sha256(value) for value in state["model_ids"])
               and sha256(job.get("id")) and job.get("scope") == state["scope_key"]
               and job.get("capability") == "workflow_prediction" and positive(job.get("target_seq"))
               and positive(job.get("attempts"))
               and job.get("state") in {"queued", "running", "deferred", "completed"},
               "Installed recovery lacks a real scoped model, feedback and durable training job.")
        demand(state_identity is None or identity == state_identity,
               "Retained scoped models, feedback or job identity changed across process loss.")
        state_identity = identity
        demand(row.get("startup_command_sha256") == registration["command_sha256"],
               "A recovery observation changed the installed startup target.")
        if row["stage"] == "all_processes_lost":
            demand(row.get("daemon_lock_held") is False and row.get("supervisor_lock_held") is False
                   and row.get("daemon_alive") is False and row.get("supervisor_alive") is False
                   and job.get("state") == "running", "Abrupt full process loss was not observed.")
            continue
        actual = row.get("runtime", {})
        demand(positive(actual.get("pid")) and positive(row.get("supervisor_pid"))
               and isinstance(actual.get("generation"), str)
               and re.fullmatch(r"[a-f0-9]{32}", actual["generation"])
               and actual.get("version") == expected_version and actual.get("protocol") == 1
               and actual.get("authenticated") is True and actual.get("independent_of_desktop") is True
               and actual.get("scheduler_running") is True and actual.get("persistent") is True
               and actual.get("owns_scheduler") is True and positive(actual.get("recovered_jobs")),
               "Authenticated independent installed runtime/scheduler evidence is incomplete.")
    first, connected, exited = (stages[name] for name in STAGES[:3])
    original = first["runtime"]
    demand(all(row["runtime"]["generation"] == original["generation"]
               and row["runtime"]["pid"] == original["pid"]
               and row["supervisor_pid"] == first["supervisor_pid"]
               and row["retained_state"]["job"]["attempts"] == 1
               and row["retained_state"]["job"]["state"] == "queued" for row in (first, connected, exited))
           and first.get("unauthenticated_request_rejected") is True
           and first.get("duplicate_start_preserved_singleton") is True
           and first.get("duplicate_start_returncode") == 0,
           "Startup/owner connection did not preserve an authenticated singleton.")
    demand(positive(connected.get("owner_pid")) and connected.get("owner_entrypoint") == "getittaxed host"
           and exited.get("owner_pid") == connected["owner_pid"]
           and exited.get("owner_returncode") == 0 and exited.get("owner_alive") is False,
           "The actual installed application engine owner must exit before persistence is claimed.")
    recovered, lost, restarted = (stages[name] for name in STAGES[3:6])
    demand(recovered["runtime"]["generation"] != original["generation"]
           and recovered["runtime"]["pid"] != original["pid"]
           and recovered["supervisor_pid"] == first["supervisor_pid"]
           and recovered.get("terminated_daemon_pid") == original["pid"]
           and recovered.get("durable_restart_failures") == 1
           and recovered["retained_state"]["job"]["attempts"] == 2
           and recovered["retained_state"]["job"]["state"] == "queued",
           "The actual supervisor must recover a killed daemon and its claimed scoped work.")
    demand(lost.get("terminated_daemon_pid") == recovered["runtime"]["pid"]
           and lost.get("terminated_supervisor_pid") == recovered["supervisor_pid"]
           and restarted["runtime"]["generation"] not in {original["generation"], recovered["runtime"]["generation"]}
           and restarted["supervisor_pid"] != recovered["supervisor_pid"]
           and restarted.get("registration_invoked_again") is True
           and lost["retained_state"]["job"]["attempts"] == 3
           and restarted["retained_state"]["job"]["attempts"] == 3
           and restarted["retained_state"]["job"]["state"] == "queued",
           "The configured installed startup command must recover retained work after full process loss.")
    cleanup = result.get("cleanup", {})
    revoked = stages["revoked"]
    demand(all(cleanup.get(key) is True for key in ("policy_revoked", "registration_removed", "owned_processes_exited",
                                                    "locks_released", "ipc_unavailable", "authentication_material_removed"))
           and revoked.get("persistent_runtime") is False and revoked.get("login_startup") is False
           and revoked.get("registered") is False and revoked.get("daemon_lock_held") is False
           and revoked.get("supervisor_lock_held") is False,
           "Acceptance did not revoke and clean up its owned processes, startup registration and private authentication material.")
    return result


def wait_until(operation, *, timeout=20, description="installed condition"):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            value = operation()
            if value:
                return value
        except (OSError, RuntimeError, ValueError) as error:
            last = type(error).__name__
        time.sleep(.05)
    raise TimeoutError(description + " was not observed" + (" (last category: " + last + ")" if last else ""))


def clean_environment():
    environment = {key: value for key, value in os.environ.items()
                   if key.upper() not in {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE"}}
    runtime = environment.get("GETITTAXED_ALIA_USER_RUNTIME_DIR")
    if sys.platform.startswith("linux") and runtime:
        demand(Path(runtime).is_absolute() and (Path(runtime) / "bus").exists(),
               "The supplied real user manager has no session bus socket.")
        environment["XDG_RUNTIME_DIR"] = runtime
        environment["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + str(Path(runtime) / "bus")
    return environment


def linux_pidfd_syscalls():
    """Use UAPI numbers only for the two observed supported 64-bit ELF ABIs.

    Linux arch/x86/entry/syscalls/syscall_64.tbl and include/uapi/asm-generic/
    unistd.h assign pidfd_send_signal=424 and pidfd_open=434. Do not select an
    ABI from the host CPU name: the actual running interpreter decides it.
    """
    import ctypes
    demand(sys.platform.startswith("linux") and ctypes.sizeof(ctypes.c_void_p) == 8,
           "Raw pidfd syscalls require a supported observed Linux 64-bit process ABI.")
    with Path("/proc/self/exe").open("rb") as handle:
        header = handle.read(20)
    demand(len(header) == 20 and header[:7] == b"\x7fELF\x02\x01\x01"
           and int.from_bytes(header[18:20], "little") in {62, 183},
           "Raw pidfd syscalls support only the actual Linux x64 and ARM64 interpreter ABIs.")
    return {"open": 434, "send_signal": 424}


class LinuxPidfd:
    """Stable kernel process handles even when bundled CPython omits wrappers."""
    def __init__(self):
        import ctypes
        demand(sys.platform.startswith("linux"), "Pidfd acceptance requires an actual Linux process.")
        self.ctypes, self.libc, self.syscalls = ctypes, None, None
        self.python_open = getattr(os, "pidfd_open", None)
        self.python_send = getattr(signal, "pidfd_send_signal", None)
        self.native_open = self._native("pidfd_open", [ctypes.c_int, ctypes.c_uint]) if not callable(self.python_open) else None
        self.native_send = self._native("pidfd_send_signal", [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]) if not callable(self.python_send) else None

    def _native(self, name, arguments):
        if self.libc is None:
            self.libc = self.ctypes.CDLL(None, use_errno=True)
        function = getattr(self.libc, name, None)
        if function is not None:
            function.argtypes, function.restype = arguments, self.ctypes.c_int
            return function
        # Older glibc versions may omit the public symbols as well. A missing
        # symbol permits the verified-ABI syscall route; an actual syscall
        # error below never permits a bare-PID or weaker termination fallback.
        if self.syscalls is None:
            self.syscalls = linux_pidfd_syscalls()
            syscall = getattr(self.libc, "syscall", None)
            demand(syscall is not None, "The installed Linux runtime exposes no native pidfd syscall interface.")
            syscall.argtypes, syscall.restype = [self.ctypes.c_long], self.ctypes.c_long
        return None

    def _checked(self, result, operation):
        if result < 0:
            code = self.ctypes.get_errno() or errno.EIO
            raise OSError(code, "Native " + operation + " failed: " + os.strerror(code))
        return result

    def open(self, pid):
        demand(type(pid) is int and 0 < pid <= 0x7fffffff,
               "The native pidfd PID must fit its exact signed pid_t without truncation.")
        if callable(self.python_open):
            descriptor = self.python_open(pid, 0)
        elif self.native_open is not None:
            descriptor = self._checked(self.native_open(pid, 0), "pidfd_open")
        else:
            descriptor = self._checked(self.libc.syscall(self.syscalls["open"], self.ctypes.c_int(pid),
                                                        self.ctypes.c_uint(0)), "pidfd_open")
        try:
            os.set_inheritable(descriptor, False)
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    def send_signal(self, descriptor, signum):
        demand(type(descriptor) is int and 0 <= descriptor <= 0x7fffffff
               and isinstance(signum, int) and not isinstance(signum, bool) and 0 <= signum < signal.NSIG,
               "The native pidfd descriptor and signal must retain their exact integer identities.")
        if callable(self.python_send):
            self.python_send(descriptor, signum, None, 0)
        elif self.native_send is not None:
            self._checked(self.native_send(descriptor, signum, None, 0), "pidfd_send_signal")
        else:
            self._checked(self.libc.syscall(self.syscalls["send_signal"], self.ctypes.c_int(descriptor),
                          self.ctypes.c_int(signum), self.ctypes.c_void_p(), self.ctypes.c_uint(0)), "pidfd_send_signal")


class NativeProcess:
    """Hold an OS process identity before terminating exactly this fixture child."""
    def __init__(self, pid, allowed_executables):
        demand(positive(pid) and pid != os.getpid(), "An owned child PID is required.")
        self.pid, self.handle = pid, None
        try:
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes
                self.ctypes, self.kernel = ctypes, ctypes.WinDLL("kernel32", use_last_error=True)
                self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                self.kernel.OpenProcess.restype = wintypes.HANDLE
                self.kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
                self.kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
                self.kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                self.kernel.WaitForSingleObject.restype = wintypes.DWORD
                self.kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
                self.kernel.TerminateProcess.restype = wintypes.BOOL
                self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
                self.kernel.CloseHandle.restype = wintypes.BOOL
                self.handle = self.kernel.OpenProcess(0x1000 | 0x100000 | 0x0001, False, pid)
                if not self.handle:
                    raise ctypes.WinError(ctypes.get_last_error())
                buffer, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
                if not self.kernel.QueryFullProcessImageNameW(self.handle, 0, buffer, ctypes.byref(size)):
                    raise ctypes.WinError(ctypes.get_last_error())
                executable = Path(buffer.value)
            else:
                self.pidfd = LinuxPidfd()
                self.handle = self.pidfd.open(pid)
                executable = Path("/proc") / str(pid) / "exe"
            demand(any(executable.samefile(path) for path in allowed_executables if Path(path).is_file()),
                   "The observed child is not an installed private interpreter.")
            self.executable_sha256 = file_digest(executable)
            demand(self.alive(), "The observed installed process exited before its identity could be held.")
        except BaseException:
            self.close()
            raise

    def alive(self):
        if self.handle is None:
            return False
        if os.name == "nt":
            status = self.kernel.WaitForSingleObject(self.handle, 0)
            demand(status in {0, 258}, "The held process status could not be observed.")
            return status == 258
        return not select.select([self.handle], [], [], 0)[0]

    def kill(self):
        if self.alive():
            if os.name == "nt":
                handle = self.handle
                if not self.kernel.TerminateProcess(handle, 91):
                    error = self.ctypes.get_last_error()
                    observation = {"termination_error": error, "wait_bound_ms": 0}
                    if error == 5 and handle is not None:
                        # Shutdown may still be completing. Only this retained
                        # handle's signal within the existing 10s allowance proves exit.
                        status = self.kernel.WaitForSingleObject(handle, 10_000)
                        wait_error = self.ctypes.get_last_error() if status == 0xFFFFFFFF else None
                        if status == 0:
                            return
                        observation.update(wait_status=status, wait_bound_ms=10_000)
                        if wait_error is not None:
                            observation["wait_error"] = wait_error
                    failure = self.ctypes.WinError(error)
                    failure.native_termination = observation
                    raise failure
            else:
                self.pidfd.send_signal(self.handle, signal.SIGKILL)
            wait_until(lambda: not self.alive(), timeout=10, description="owned process termination")

    def close(self):
        if self.handle is not None:
            if os.name == "nt":
                self.kernel.CloseHandle(self.handle)
            else:
                os.close(self.handle)
            self.handle = None


class EngineOwner:
    """The actual installed stdio sidecar, with bounded receipt collection."""
    def __init__(self, interpreter, data_dir, cwd):
        command = [str(interpreter), *([] if os.name == "nt" else ["-I"]), "-B", "-X", "utf8",
                   "-m", "getittaxed", "host", "--data-dir", str(data_dir)]
        self.process = subprocess.Popen(command, cwd=cwd, env=clean_environment(), stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.messages = queue.Queue()
        def collect():
            for line in self.process.stdout:
                try:
                    self.messages.put(json.loads(line))
                except ValueError:
                    self.messages.put({"malformed": True})
        self.reader = threading.Thread(target=collect, daemon=True)
        self.reader.start()

    def request(self, method, params=None, *, timeout=20):
        identity = str(time.monotonic_ns())
        self.process.stdin.write(json.dumps({"id": identity, "method": method, "params": params or {}}) + "\n")
        self.process.stdin.flush()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                value = self.messages.get(timeout=max(.001, deadline - time.monotonic()))
            except queue.Empty:
                break
            if value.get("id") == identity:
                demand(value.get("ok") is True, "The installed engine rejected " + method + ": " + str(value.get("error")))
                return value["result"]
        raise TimeoutError("The installed engine did not answer " + method)

    def close(self):
        if self.process.stdin and not self.process.stdin.closed:
            self.process.stdin.close()
        code = self.process.wait(timeout=20)
        self.reader.join(timeout=2)
        if self.process.stdout:
            self.process.stdout.close()
        return code

    def terminate(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        for stream in (self.process.stdin, self.process.stdout):
            if stream and not stream.closed:
                stream.close()


class ShellProcess:
    """Launch the actual persisted .lnk through Windows ShellExecuteExW."""
    def __init__(self, path, cwd):
        import ctypes
        from ctypes import wintypes
        class ShellExecuteInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                        ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                        ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                        ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                        ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        ole = ctypes.WinDLL("ole32", use_last_error=True)
        ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole.CoInitializeEx.restype = ctypes.c_long
        ole.CoUninitialize.argtypes = []
        ole.CoUninitialize.restype = None
        shell.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
        shell.ShellExecuteExW.restype = wintypes.BOOL
        kernel.GetProcessId.argtypes = [wintypes.HANDLE]
        kernel.GetProcessId.restype = wintypes.DWORD
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.GetExitCodeProcess.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        value = ShellExecuteInfo()
        value.cbSize, value.fMask = ctypes.sizeof(value), 0x40 | 0x100 | 0x400  # retain process, synchronous shell, no error UI
        value.lpVerb, value.lpFile, value.lpDirectory, value.nShow = "open", str(path), str(cwd), 0
        initialized = ole.CoInitializeEx(None, 0x2 | 0x4)  # STA plus disable obsolete OLE1 DDE
        demand(initialized in {0, 1} or initialized & 0xffffffff == 0x80010106,
               "Windows COM could not initialize the actual Startup shortcut invocation.")
        try:
            if not shell.ShellExecuteExW(ctypes.byref(value)):
                error = ctypes.get_last_error()
                if value.hProcess:
                    kernel.CloseHandle(value.hProcess)
                raise ctypes.WinError(error)
        finally:
            if initialized in {0, 1}:
                ole.CoUninitialize()
        demand(bool(value.hProcess), "The actual Startup shortcut did not return an observable child process.")
        self.ctypes, self.wintypes, self.kernel, self.handle = ctypes, wintypes, kernel, value.hProcess
        self.pid = kernel.GetProcessId(self.handle)
        if not positive(self.pid):
            kernel.CloseHandle(self.handle)
            self.handle = None
            raise OSError("The actual Startup shortcut did not identify its created process.")
        self.returncode = None

    def poll(self):
        if self.handle is None:
            return self.returncode
        observed = self.kernel.WaitForSingleObject(self.handle, 0)
        demand(observed in {0, 258}, "The shortcut-launched process status could not be observed.")
        if observed == 258:
            return None
        code = self.wintypes.DWORD()
        if not self.kernel.GetExitCodeProcess(self.handle, self.ctypes.byref(code)):
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        self.returncode = code.value
        self.kernel.CloseHandle(self.handle)
        self.handle = None
        return self.returncode

    def wait(self, timeout=10):
        wait_until(lambda: self.poll() is not None, timeout=timeout, description="shortcut-launched process exit")
        return self.returncode

    def close(self):
        if self.handle is not None:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def seed_work(data_dir):
    """Fit a tiny real model and retain one deliberately claimed synthetic job.

    The fixture's disclosed long idle threshold keeps this lifecycle experiment
    independent of noisy CI CPU load. It does not claim that training completed
    after the owner exited; that separate contract has its own learning tests.
    """
    from getittaxed.intelligence import IntelligenceService
    service = IntelligenceService(data_dir)
    try:
        service.configure({"behavior_enabled": True, "min_training_samples": 8,
                           "background_idle_seconds": 86400, "background_poll_seconds": 1,
                           "background_max_attempts": 4,
                           "max_algorithms": 1, "disabled_algorithms": [row["id"] for row in
                           service.algorithms()["algorithms"] if row["id"] != "markov_workflow"]})
        scope = service.store.scope(COMPANY)["key"]
        def examples(first, count):
            for group in range(first, first + count):
                for previous, following in (("audit", "history"), ("providers", "runtime")):
                    service.store.add_feedback(scope, "workflow_prediction",
                        {"previous_action": "navigate_" + previous, "page": previous}, "navigate_" + following,
                        group="synthetic-session-" + str(group), source="implicit_preference", evidence_ids=[])
        examples(0, 6)
        trained = service.learner.train(COMPANY, "workflow_prediction", "markov_workflow")
        demand(service.store.models(scope), "The actual installed fixture model did not fit: " + str(trained))
        examples(6, 2)
        queued = service.store.enqueue_training(COMPANY, "workflow_prediction")
        demand(queued.get("queued") is True, "The installed store did not queue the synthetic retained work.")
        job = service.store.claim_training_job([scope])
        demand(job and job["id"] == queued["job_id"] and job["state"] == "running" and job["attempts"] == 1,
               "The installed store did not durably claim the synthetic work.")
        return {"scope_key": scope, "job_id": job["id"], "background_idle_seconds": 86400,
                "background_max_attempts": service.config()["background_max_attempts"],
                "initial_job_state": "running", "initial_job_attempts": 1,
                "description": "Actual small fitted workflow model and synthetic claimed training job; configured one-day idle threshold preserves pending work. A fixture-only four-attempt budget permits the three observed interrupted claims without overriding production exhaustion behavior.",
                "post_owner_training_completion_claimed": False}
    finally:
        service.close()


def retained_state(data_dir, fixture):
    from getittaxed.intelligence.store import LearningStore
    store = LearningStore(data_dir)
    scope = store.scope(COMPANY)["key"]
    demand(scope == fixture["scope_key"], "The installed scope identity was not retained.")
    with store.db() as database:
        feedback = [list(row) for row in database.execute(
            "SELECT id,capability,group_id,source,payload,valid FROM feedback WHERE scope=? ORDER BY id", (scope,))]
    models = store.models(scope, include_state=True)
    jobs = [job for job in store.training_jobs(scope) if job["id"] == fixture["job_id"]]
    demand(len(jobs) == 1, "The durable synthetic training job disappeared after process loss.")
    return {"scope_key": scope, "feedback_sha256": digest(feedback),
            "background_max_attempts": store.config()["background_max_attempts"],
            "model_ids": sorted(model["id"] for model in models),
            "models_sha256": digest(sorted((model["id"], model["state_sha256"], model["training_ids"],
                                             model["holdout_ids"]) for model in models)),
            "job": {key: jobs[0][key] for key in ("id", "scope", "capability", "target_seq", "state", "attempts")}}


def claim_work(data_dir, fixture, attempt):
    from getittaxed.intelligence.store import LearningStore
    store = LearningStore(data_dir)
    job = store.claim_training_job([fixture["scope_key"]])
    demand(job and job["id"] == fixture["job_id"] and job["state"] == "running" and job["attempts"] == attempt,
           "The retained work could not be claimed for the next observed process-loss boundary.")


class StartupRegistration:
    def __init__(self, data_dir, cwd):
        from getittaxed.intelligence.alia.lifecycle import LoginStartup, runtime_command
        self.startup = LoginStartup(data_dir)
        self.argv = runtime_command(data_dir)
        self.cwd, self.processes = Path(cwd), []
        self.owned_registration = False
        self.unit_name = self.startup.identity + ".service"
        self.unit_path = self.startup.config_home / "systemd/user" / self.unit_name

    def systemctl(self, *args, check=True):
        result = subprocess.run(["systemctl", "--user", *args], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=20)
        if check and result.returncode:
            raise RuntimeError("The actual user service manager rejected " + " ".join(args)
                               + ": " + result.stderr.strip()[:400])
        return result

    def properties(self):
        value = self.systemctl("show", self.unit_name, "--property=MainPID", "--property=FragmentPath",
                               "--property=ExecStart", "--property=ActiveState", "--property=UnitFileState")
        return dict(line.split("=", 1) for line in value.stdout.splitlines() if "=" in line)

    def register(self):
        demand(self.startup.status().get("registered") is False,
               "The isolated acceptance registration already exists; no existing registration will be changed.")
        if os.name != "nt":
            demand(not self.unit_path.exists() and not self.unit_path.is_symlink(),
                   "An existing startup unit must not be changed by this acceptance fixture.")
            self.systemctl("show-environment")  # actual manager, not merely a session D-Bus
        else:
            from getittaxed.intelligence.alia.windows_startup import inspect_registration
            demand(inspect_registration(self.startup.identity, self.argv)["present"] is False,
                   "An existing Windows startup identity must not be changed by this acceptance fixture.")
        self.owned_registration = True
        result = self.startup.configure(True)
        demand(result.get("registered") is True and self.startup.status().get("registered") is True,
               "Production login registration did not succeed: " + str(result))
        registration = {"backend": result["backend"], "before_registered": False, "registered": True,
                        "after_registered": None, "command_sha256": digest(self.argv), "target_argv": self.argv,
                        "installed_target_verified": True}
        if os.name == "nt":
            self._read_windows_registration(registration)
        else:
            actual = self.unit_path.read_text(encoding="utf-8")
            properties = self.properties()
            demand(actual == self.startup.unit(), "The actual installed startup unit has different command bytes.")
            demand(Path(properties.get("FragmentPath", "")).samefile(self.unit_path),
                   "The user manager loaded a different startup unit.")
            demand(self.systemctl("is-enabled", self.unit_name).stdout.strip() == "enabled",
                   "The installed user unit was not actually enabled.")
            registration.update(registration_sha256=digest(actual), manager_observed=True, unit_enabled=True,
                                fragment_matches=True, manager_exec_start_sha256=digest(properties.get("ExecStart")))
        self.record = registration
        return registration

    def _read_windows_registration(self, registration):
        from getittaxed.intelligence.alia.windows_startup import inspect_registration
        actual = inspect_registration(self.startup.identity, self.argv)
        demand(actual["registered"] is True and actual["backend"] == registration["backend"],
               "The actual Windows startup readback differs from its production registration.")
        representation = actual["representation"]
        demand(actual["representations"] == {"run": representation == "run", "shortcut": representation == "shortcut"},
               "Both Windows startup representations must not remain active for one identity.")
        self.windows_registration = actual
        registration["serialized_command_utf16_units"] = actual["expected_command_utf16_units"]
        if representation == "run":
            self.windows_command = actual["run_value"]
            registration.update(registration_sha256=digest(self.windows_command), invocation="windows_create_process_run_value")
        else:
            content = {"shortcut_target": actual["target"], "shortcut_arguments": actual["arguments"],
                       "shortcut_working_directory": actual["working_directory"],
                       "shortcut_sha256": file_digest(actual["shortcut_path"])}
            registration.update(content, registration_sha256=digest(content), shortcut_current_user_folder=True,
                                invocation="windows_shell_execute_shortcut")

    def start(self):
        demand(self.startup.status().get("registered") is True, "The actual startup registration changed before invocation.")
        if os.name == "nt":
            from getittaxed.intelligence.alia.windows_startup import inspect_registration
            actual = inspect_registration(self.startup.identity, self.argv)
            demand(actual == self.windows_registration, "The actual Windows registration changed after readback.")
            if actual["representation"] == "shortcut":
                demand(file_digest(actual["shortcut_path"]) == self.record["shortcut_sha256"],
                       "The registered Startup shortcut changed before invocation.")
                process = ShellProcess(actual["shortcut_path"], self.cwd)
            else:
                process = subprocess.Popen(self.windows_command, shell=False, cwd=self.cwd, env=clean_environment(),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
            self.processes.append(process)
            return process.pid
        self.systemctl("start", self.unit_name)
        return wait_until(lambda: int(self.properties().get("MainPID", "0")), description="registered supervisor PID")

    def duplicate(self, supervisor_pid):
        if os.name == "nt":
            self.start()
            return self.processes[-1].wait(timeout=10)
        self.systemctl("start", self.unit_name)
        demand(int(self.properties().get("MainPID", "0")) == supervisor_pid,
               "A duplicate registered start replaced the singleton supervisor.")
        return 0

    def stop(self):
        if self.owned_registration and os.name != "nt":
            self.systemctl("stop", self.unit_name, check=False)

    def remove(self):
        if not self.owned_registration:
            return
        self.startup.configure(False)
        if os.name != "nt":
            self.systemctl("daemon-reload")
            demand(not self.unit_path.exists(), "The acceptance startup unit was not removed.")
        else:
            from getittaxed.intelligence.alia.windows_startup import inspect_registration
            demand(inspect_registration(self.startup.identity, self.argv)["present"] is False,
                   "An owned Windows startup representation remains after revocation.")
        demand(self.startup.status().get("registered") is False, "The acceptance startup registration was not removed.")
        for process in self.processes:
            process.wait(timeout=10)


def rejected_unauthenticated_request(client):
    from getittaxed.intelligence.alia.lifecycle import read_private_json
    from getittaxed.intelligence.alia.runtime import _receive, _send
    endpoint = read_private_json(client.root / "endpoint.json")
    with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=2) as connection:
        connection.settimeout(2)
        challenge = _receive(connection)
        _send(connection, {"body": {"protocol": 1, "version": challenge["version"], "method": "hello", "params": {}},
                           "proof": "0" * 64})
        try:
            response = connection.recv(1)
        except (ConnectionResetError, ConnectionAbortedError):
            return True
        return response == b""  # a timeout is not evidence that the peer rejected authentication


def runtime_observation(client):
    from getittaxed.intelligence.alia.lifecycle import read_private_json
    hello, status = client.request("hello"), client.request("status")
    endpoint = read_private_json(client.root / "endpoint.json")
    demand(hello["generation"] == status["generation"] == endpoint["generation"],
           "The runtime changed during its authenticated process observation.")
    scheduler = status["scheduler"]
    demand(status["authorized"] and scheduler["running"] and scheduler["owns_scheduler"],
           "The actual installed scheduler has not acquired its authorized ownership yet.")
    return {"pid": endpoint["pid"], "generation": hello["generation"], "version": hello["version"],
            "protocol": hello["protocol"], "authenticated": True,
            "independent_of_desktop": hello["independent_of_desktop"],
            "scheduler_running": scheduler["running"], "persistent": scheduler["persistent"],
            "owns_scheduler": scheduler["owns_scheduler"], "recovered_jobs": scheduler["recovered_jobs"],
            "scheduler_last": scheduler["last"]}


def bundled_probe(installed, workspace, expected_platform, expected_version, expected_source, *, allow_wow64=False):
    import getittaxed
    from getittaxed.architecture import architecture_info, installed_platform
    from getittaxed.intelligence.alia.lifecycle import Coordination, locked, read_private_json, private_root
    from getittaxed.intelligence.alia.policy import PolicyStore
    from getittaxed.intelligence.alia.runtime import RuntimeClient
    from verify_native_distribution import (execution_mode, native_execution_verdict, private_interpreter,
                                             linux_running_executable_digest, require_host_family)
    require_host_family(expected_platform)
    installed, workspace = Path(installed).resolve(), Path(workspace).resolve()
    engine = installed / "app/engine/getittaxed"
    demand(Path(getittaxed.__file__).resolve().is_relative_to(engine.resolve()),
           "Lifecycle acceptance imported a development engine instead of the installed engine.")
    interpreter = private_interpreter(installed, expected_platform)
    demand(Path(sys.executable).samefile(interpreter) and getittaxed.__version__ == expected_version
           and installed_platform() == expected_platform, "The installed private version/platform/interpreter differs.")
    actual_sources = engine_sources(engine)
    demand(actual_sources == expected_source["engine_sha256"]
           and text_digest(__file__) == expected_source["acceptance_script_sha256"],
           "Installed engine or acceptance-script source differs from the declared candidate.")
    architecture = architecture_info()
    mode = execution_mode(architecture, expected_platform, allow_wow64)
    executable_digest = (linux_running_executable_digest(interpreter)
                         if expected_platform.startswith("linux-") else file_digest(interpreter))
    result = {"schema_version": 1, "kind": "installed_alia_lifecycle", "passed": False,
              "platform": expected_platform, "application_version": expected_version,
              "source_identity": expected_source, "installed_engine_sha256": actual_sources,
              "runtime_architecture": architecture, "execution_mode": mode,
              "native_execution": native_execution_verdict(mode), "private_runtime_sha256": executable_digest,
              "running_executable_verified": True, "scope": "installed_command_and_process_loss",
              "synthetic_workload": True, "resource_observations_overridden": False,
              "os_login_event_observed": False, "os_reboot_observed": False, "gui_close_observed": False,
              "observations": [], "cleanup": {}}
    data_dir, unrelated_cwd = workspace / "synthetic-owner-data", workspace / "unrelated-working-directory"
    data_dir.mkdir(mode=0o700)
    unrelated_cwd.mkdir(mode=0o700)
    client, policy, coordination = RuntimeClient(data_dir), PolicyStore(data_dir), Coordination(data_dir)
    registration = StartupRegistration(data_dir, unrelated_cwd)
    allowed = [interpreter]
    if os.name == "nt":
        allowed.append(interpreter.with_name("pythonw.exe"))
    demand(Path(registration.argv[0]).resolve() in {path.resolve() for path in allowed if path.is_file()}
           and Path(registration.argv[4]).samefile(engine / "intelligence/alia/runtime.py"),
           "Production startup did not follow the actual installed private engine.")
    processes, owner, started = [], None, time.monotonic()
    def held(pid):
        process = NativeProcess(pid, allowed)
        processes.append(process)
        return process
    def live():
        actual = runtime_observation(client)
        return actual if actual["recovered_jobs"] > 0 else None
    def observe(stage, supervisor_pid, **details):
        actual = wait_until(live, timeout=30, description=stage + " authenticated scheduler")
        state = retained_state(data_dir, fixture)
        observation = {"stage": stage, "elapsed_seconds": time.monotonic() - started,
                       "startup_command_sha256": digest(registration.argv), "runtime": actual,
                       "supervisor_pid": supervisor_pid, "retained_state": state, **details}
        result["observations"].append(observation)
        demand(state["job"]["state"] == "queued", "The recovered claimed job was not returned to its genuine pending queue.")
        return observation
    try:
        fixture = seed_work(data_dir)
        result["workload"] = fixture
        policy.configure({"persistent_runtime": True, "login_startup": True, "proactive": False}, consent=True)
        result["registration"] = registration.register()
        supervisor_pid = registration.start()
        supervisor = held(supervisor_pid)
        first = observe("registered_start", supervisor_pid)
        daemon = held(first["runtime"]["pid"])
        demand(runtime_observation(client)["generation"] == first["runtime"]["generation"],
               "The authenticated worker changed while its OS process handle was opened.")
        first["unauthenticated_request_rejected"] = rejected_unauthenticated_request(client)
        first["duplicate_start_returncode"] = registration.duplicate(supervisor_pid)
        again = runtime_observation(client)
        first["duplicate_start_preserved_singleton"] = (again["generation"] == first["runtime"]["generation"]
                                                        and again["pid"] == daemon.pid and supervisor.alive())
        owner = EngineOwner(interpreter, data_dir, unrelated_cwd)
        connected = owner.request("intelligence.alia.runtime.start")
        demand(connected.get("generation") == first["runtime"]["generation"],
               "The actual engine owner did not attach to the same authenticated installed singleton.")
        observe("owner_connected", supervisor_pid, owner_pid=owner.process.pid, owner_entrypoint="getittaxed host")
        owner_returncode = owner.close()
        demand(client.request("wake").get("state") == "awake", "Installed intelligence stopped with its engine owner.")
        observe("owner_exited", supervisor_pid, owner_pid=owner.process.pid,
                owner_returncode=owner_returncode, owner_alive=owner.process.poll() is None)

        # A real durable claim is left behind at the exact native process-loss
        # boundary. Foreground coordination excludes competing scheduler claims.
        with coordination.foreground("maintenance", timeout=10):
            claim_work(data_dir, fixture, 2)
            daemon.kill()
        wait_until(lambda: (value if (value := client.request("hello"))["generation"] != first["runtime"]["generation"] else None),
                   timeout=30, description="supervised daemon crash recovery")
        recovered = observe("daemon_recovered", supervisor_pid, terminated_daemon_pid=daemon.pid,
                            durable_restart_failures=len(read_private_json(client.root / "restarts.json")["failures"]))
        demand(supervisor.alive(), "The observed worker restart did not retain the actual supervisor process.")
        daemon = held(recovered["runtime"]["pid"])
        with coordination.foreground("maintenance", timeout=10):
            claim_work(data_dir, fixture, 3)
            daemon.kill()
            supervisor.kill()
            wait_until(lambda: not locked(client.root / "daemon.lock") and not locked(client.root / "supervisor.lock"),
                       timeout=3, description="abrupt daemon and supervisor ownership loss")
            result["observations"].append({"stage": "all_processes_lost", "elapsed_seconds": time.monotonic() - started,
                "startup_command_sha256": digest(registration.argv), "retained_state": retained_state(data_dir, fixture),
                "terminated_daemon_pid": daemon.pid, "terminated_supervisor_pid": supervisor.pid,
                "daemon_alive": daemon.alive(), "supervisor_alive": supervisor.alive(),
                "daemon_lock_held": locked(client.root / "daemon.lock"),
                "supervisor_lock_held": locked(client.root / "supervisor.lock")})
        supervisor_pid = registration.start()
        supervisor = held(supervisor_pid)
        restarted = observe("registered_restart", supervisor_pid, registration_invoked_again=True)
        held(restarted["runtime"]["pid"])
    except Exception as error:
        result["failure"] = {"category": type(error).__name__, "message": str(error)[:1500]}
    finally:
        cleanup_errors = []
        # Revoke first: even if an OS cleanup call fails, detached processes
        # cannot retain permission to resume after this synthetic experiment.
        try:
            policy.configure({"persistent_runtime": False})
            result["cleanup"]["policy_revoked"] = not policy.get()["persistent_runtime"] and not policy.get()["login_startup"]
        except Exception as error:
            cleanup_errors.append("policy:" + type(error).__name__)
        try:
            client.request("stop", timeout=2, allow_version_mismatch=True)
        except (OSError, RuntimeError, ValueError):
            pass
        try:
            if owner is not None and owner.process.poll() is None:
                owner.close()
        except Exception as error:
            cleanup_errors.append("owner:" + type(error).__name__)
            try:
                owner.terminate()
            except Exception as shutdown_error:
                cleanup_errors.append("owner_termination:" + type(shutdown_error).__name__)
        try:
            registration.stop()
            wait_until(lambda: not locked(client.root / "daemon.lock") and not locked(client.root / "supervisor.lock"),
                       timeout=20, description="revoked runtime shutdown")
        except Exception as error:
            cleanup_errors.append("shutdown:" + type(error).__name__)
        for process in processes:
            try:
                if process.alive():
                    process.kill()
            except Exception as error:
                cleanup_errors.append("process:" + type(error).__name__)
                if getattr(error, "native_termination", None):
                    result["cleanup"].setdefault("process_termination_failures", []).append(error.native_termination)
        try:
            registration.remove()
            result["cleanup"]["registration_removed"] = not registration.startup.status()["registered"]
            if "registration" in result:
                result["registration"]["after_registered"] = registration.startup.status()["registered"]
        except Exception as error:
            cleanup_errors.append("registration:" + type(error).__name__)
        try:
            result["cleanup"]["owned_processes_exited"] = (all(not process.alive() for process in processes)
                    and (owner is None or owner.process.poll() is not None))
            result["cleanup"]["locks_released"] = (not locked(client.root / "daemon.lock")
                                                    and not locked(client.root / "supervisor.lock"))
            try:
                client.request("hello", timeout=.5)
                result["cleanup"]["ipc_unavailable"] = False
            except (OSError, RuntimeError, ValueError):
                result["cleanup"]["ipc_unavailable"] = True
            if result["cleanup"]["owned_processes_exited"] and result["cleanup"]["locks_released"]:
                (private_root(data_dir) / "ipc-key.json").unlink(missing_ok=True)
            result["cleanup"]["authentication_material_removed"] = not (private_root(data_dir) / "ipc-key.json").exists()
            saved = policy.get()
            result["observations"].append({"stage": "revoked", "elapsed_seconds": time.monotonic() - started,
                "persistent_runtime": saved["persistent_runtime"], "login_startup": saved["login_startup"],
                "registered": registration.startup.status()["registered"],
                "daemon_lock_held": locked(client.root / "daemon.lock"),
                "supervisor_lock_held": locked(client.root / "supervisor.lock")})
        except Exception as error:
            cleanup_errors.append("verification:" + type(error).__name__)
        finally:
            for process in processes:
                process.close()
            for process in registration.processes:
                if isinstance(process, ShellProcess):
                    process.close()
        if cleanup_errors:
            result["cleanup"]["errors"] = cleanup_errors
        result["passed"] = "failure" not in result and not cleanup_errors
    if result["passed"]:
        try:
            validate_result(result, expected_platform, expected_version, expected_source=expected_source)
        except Exception as error:
            result["passed"] = False
            result["failure"] = {"category": type(error).__name__, "message": str(error)[:1500]}
    return result


def verify(installed, workspace, evidence, *, platform, version, allow_wow64=False):
    from verify_native_distribution import private_interpreter, require_host_family
    require_host_family(platform)
    installed, workspace, evidence = Path(installed).resolve(), Path(workspace).absolute(), Path(evidence).absolute()
    demand(platform in PLATFORMS and not workspace.exists() and not evidence.is_relative_to(workspace),
           "Use a new isolated ALIA workspace and an evidence path outside it.")
    expected = source_identity()
    workspace.mkdir(mode=0o700, parents=True)
    source_path = workspace / "expected-source.json"
    source_path.write_text(json.dumps(expected, sort_keys=True), encoding="utf-8")
    command = [str(private_interpreter(installed, platform)), *([] if platform.startswith("win-") else ["-I"]),
               "-B", "-X", "utf8", str(Path(__file__).resolve()), "--bundled-probe", "--installed", str(installed),
               "--workspace", str(workspace), "--evidence", str(evidence), "--platform", platform, "--version", version,
               "--expected-source", str(source_path)]
    if allow_wow64:
        command.append("--allow-wow64")
    completed = subprocess.run(command, cwd=workspace, env=clean_environment(), capture_output=True,
                               text=True, encoding="utf-8", timeout=300)
    if not evidence.is_file():
        raise RuntimeError("The installed ALIA probe did not produce observations: " + completed.stderr[-3000:])
    result = json.loads(evidence.read_text(encoding="utf-8"))
    if completed.returncode:
        raise RuntimeError("Installed ALIA acceptance failed: " + json.dumps({key: result.get(key)
                            for key in ("failure", "cleanup")}, sort_keys=True))
    validate_result(result, platform, version, expected_source=expected)
    demand(source_identity() == expected, "Candidate source changed during installed lifecycle acceptance.")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--platform", choices=sorted(PLATFORMS), required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--allow-wow64", action="store_true")
    parser.add_argument("--bundled-probe", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--expected-source", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.bundled_probe:
        expected = json.loads(args.expected_source.read_text(encoding="utf-8"))
        result = bundled_probe(args.installed, args.workspace, args.platform, args.version, expected,
                               allow_wow64=args.allow_wow64)
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    else:
        result = verify(args.installed, args.workspace, args.evidence, platform=args.platform,
                        version=args.version, allow_wow64=args.allow_wow64)
    print(json.dumps({key: result[key] for key in ("passed", "platform", "scope")}))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    # -I and the Windows embedded interpreter deliberately exclude the source
    # checkout. Add only acceptance helpers, never this checkout's engine.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import multiprocessing
    multiprocessing.freeze_support()
    raise SystemExit(main())
