"""Read and retain actual Windows process identities for native acceptance gates.

These are test/packaging observations, not a production process supervisor.
An open handle identifies the same process through shutdown; a recycled PID is
not evidence that the earlier inference runner exited.
"""
from __future__ import annotations

import ctypes
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from getittaxed.architecture import architecture_info, binary_identity, windows_process_architecture


SOURCES = {
    "process_inventory": "https://learn.microsoft.com/en-us/windows/win32/api/tlhelp32/nf-tlhelp32-createtoolhelp32snapshot",
    "parent_identity": "https://learn.microsoft.com/en-us/windows/win32/api/tlhelp32/ns-tlhelp32-processentry32w",
    "process_architecture": "https://learn.microsoft.com/en-us/windows/win32/api/wow64apiset/nf-wow64apiset-iswow64process2",
    "explicit_process_machine": "https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/ns-processthreadsapi-process_machine_information",
    "executable_path": "https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-queryfullprocessimagenamew",
    "creation_time": "https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesstimes",
    "snapshot_time_bound": "https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-getsystemtimepreciseasfiletime",
    "process_exit": "https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject",
    "system_directory": "https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-getsystemdirectoryw",
    "console_host": "https://learn.microsoft.com/en-us/windows/console/definitions",
    "authenticode": "https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/get-authenticodesignature",
    "os_signature": "https://learn.microsoft.com/en-us/dotnet/api/system.management.automation.signature.isosbinary",
}
MAX_PROCESSES = 100000
OS_SIGNATURE_TIMEOUT_SECONDS = 120
OS_SIGNATURE_PHASES = {"script_started", "image_locked", "first_hash_complete", "authenticode_started",
                       "authenticode_complete", "stable_hash_complete", "response_ready"}


class ProcessEntry(ctypes.Structure):
    # Windows LONG/DWORD are 32-bit on both native targets. Fixed widths also
    # permit protocol-boundary tests on a non-Windows development host.
    _fields_ = [("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32),
                ("th32ProcessID", ctypes.c_uint32), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", ctypes.c_uint32), ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32), ("pcPriClassBase", ctypes.c_int32),
                ("dwFlags", ctypes.c_uint32), ("szExeFile", ctypes.c_wchar * 260)]


class FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]


def _last_error():
    return ctypes.get_last_error()


def _api_error(operation):
    error = _last_error()
    return OSError(error, operation + " failed (Windows error " + str(error) + ").")


def _kernel32():
    if os.name != "nt":
        raise RuntimeError("Actual Windows process observation requires Windows.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    declarations = {
        "OpenProcess": ([ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32], ctypes.c_void_p),
        "CloseHandle": ([ctypes.c_void_p], ctypes.c_int),
        "QueryFullProcessImageNameW": ([ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)], ctypes.c_int),
        "GetProcessTimes": ([ctypes.c_void_p, *([ctypes.POINTER(FileTime)] * 4)], ctypes.c_int),
        "WaitForSingleObject": ([ctypes.c_void_p, ctypes.c_uint32], ctypes.c_uint32),
        "TerminateProcess": ([ctypes.c_void_p, ctypes.c_uint32], ctypes.c_int),
        "CreateToolhelp32Snapshot": ([ctypes.c_uint32, ctypes.c_uint32], ctypes.c_void_p),
        "Process32FirstW": ([ctypes.c_void_p, ctypes.POINTER(ProcessEntry)], ctypes.c_int),
        "Process32NextW": ([ctypes.c_void_p, ctypes.POINTER(ProcessEntry)], ctypes.c_int),
        "GetSystemDirectoryW": ([ctypes.c_wchar_p, ctypes.c_uint32], ctypes.c_uint32),
        "GetSystemTimePreciseAsFileTime": ([ctypes.POINTER(FileTime)], None),
    }
    for name, (arguments, result) in declarations.items():
        function = getattr(kernel, name)
        function.argtypes, function.restype = arguments, result
    return kernel


def _system_directory_observation():
    """Use the OS API, never a caller-controlled SystemRoot/WINDIR variable."""
    buffer = ctypes.create_unicode_buffer(32768)
    length = _kernel32().GetSystemDirectoryW(buffer, len(buffer))
    if not length:
        raise _api_error("GetSystemDirectoryW")
    if length >= len(buffer) or len(buffer.value) != length:
        raise RuntimeError("The Windows system-directory observation was incomplete.")
    directory = Path(buffer.value)
    if not directory.is_absolute():
        raise RuntimeError("The Windows system-directory observation is invalid.")
    return directory


def _uses_wow64_redirector():
    if os.name != "nt" or ctypes.sizeof(ctypes.c_void_p) != 4:
        return False
    observed = architecture_info()
    return (observed.get("native_arch") == "x64" and observed.get("process_arch") == "x86"
            and observed.get("emulated") is True)


def _native_file_access(path, directory=None):
    """Route exact OS paths through Microsoft's WOW64 native-directory alias.

    Keep the canonical process path separate from this access spelling. Resolving
    Sysnative and then reopening System32 would reintroduce 32-bit redirection.
    https://learn.microsoft.com/windows/win32/winprog64/file-system-redirector
    """
    path = Path(path)
    if not _uses_wow64_redirector():
        return path
    directory = _system_directory_observation() if directory is None else Path(directory)
    try:
        relative = path.relative_to(directory)
    except ValueError:
        return path
    return directory.parent / "Sysnative" / relative


def system_directory():
    directory = _system_directory_observation()
    access = _native_file_access(directory, directory)
    if not access.is_dir():
        raise RuntimeError("The Windows system-directory observation is invalid.")
    return directory if access != directory else directory.resolve(strict=True)


def _signature_phase_diagnostics(result, observation):
    """Keep only fixed verifier phases/lengths, never raw certificate output."""
    stdout = getattr(result, "stdout", None) or b""
    stderr = getattr(result, "stderr", None) or b""
    stdout = stdout.encode("utf-8") if isinstance(stdout, str) else stdout
    stderr = stderr.encode("utf-8") if isinstance(stderr, str) else stderr
    phases = []
    for line in stderr[-8192:].decode("utf-8", errors="replace").splitlines():
        try:
            value = json.loads(line)
            if (isinstance(value, dict) and value.get("phase") in OS_SIGNATURE_PHASES
                    and type(value.get("elapsed_ms")) is int and value["elapsed_ms"] >= 0):
                phases.append({"phase": value["phase"], "elapsed_ms": value["elapsed_ms"]})
        except (ValueError, TypeError):
            continue
    observation.update(stdout_bytes=len(stdout), stderr_bytes=len(stderr), phases=phases[-16:])


def _console_signature(executable, directory, timeout_seconds, *, observation=None):
    """Ask Windows to verify embedded/catalog trust while holding a read lock."""
    canonical_powershell = directory / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    powershell = _native_file_access(canonical_powershell, directory)
    if not powershell.is_file():
        raise RuntimeError("The system Authenticode verification host is unavailable.")
    command = [str(powershell), "-NoProfile", "-NonInteractive", "-File",
               str(Path(__file__).with_name("verify_windows_os_signature.ps1")),
               "-LiteralPath", str(executable)]
    environment = dict(os.environ)
    # Resolve the built-in security module from the authoritative system host,
    # without loading user profiles or user-supplied PowerShell modules.
    # The native child does not recognize Sysnative; its module path remains
    # the canonical system directory even when the 32-bit caller uses the alias.
    environment["PSModulePath"] = str(canonical_powershell.parent / "Modules")
    observation = {} if observation is None else observation
    limit = max(.1, min(float(OS_SIGNATURE_TIMEOUT_SECONDS), timeout_seconds))
    observation.update(timeout_seconds=limit, timed_out=False)
    began = time.monotonic()
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8-sig", errors="strict", env=environment,
                                timeout=limit, check=False)
    except subprocess.TimeoutExpired as exc:
        _signature_phase_diagnostics(exc, observation)
        observation["timed_out"] = True
        last_phase = observation["phases"][-1]["phase"] if observation["phases"] else "no script phase received"
        raise RuntimeError("Windows OS-file signature verification exceeded its " + str(limit) +
                           " second bound; last verifier phase: " + last_phase + ".") from exc
    finally:
        observation["elapsed_seconds"] = round(time.monotonic() - began, 3)
    _signature_phase_diagnostics(result, observation)
    observation["exit_code"] = result.returncode
    if result.returncode:
        # This command reads only the known OS binary and emits no credentials
        # or audit data. Preserve bounded interpreter diagnostics for real CI.
        raise RuntimeError("Windows could not complete OS-file signature verification (exit " +
                           str(result.returncode) + "): " + result.stderr.strip()[:1024])
    if len(result.stdout) > 65536:
        raise RuntimeError("The OS-file signature observation exceeded its output bound.")
    try:
        value = json.loads(result.stdout)
    except (ValueError, TypeError) as exc:
        raise RuntimeError("Windows returned an invalid OS-file signature observation.") from exc
    if not isinstance(value, dict):
        raise RuntimeError("Windows returned an invalid OS-file signature observation.")
    return value


def verify_console_host(process, host, measurement, *, timeout_seconds=30, observation=None):
    """Admit only Microsoft's OS console host, independently of model runners.

    The process is already a measured descendant of the owned runtime. A system
    pathname alone never establishes trust. The exact conhost path, native PE,
    held process identity, Windows catalog/Authenticode trust, OS-signature bit,
    exact certificate organization and one stable file digest must all agree.
    ``observation`` retains safe public diagnostics when any check fails.
    """
    from cryptography import x509
    from cryptography.x509.oid import NameOID

    observation = {} if observation is None else observation
    observation.update(kind="windows_console_host", admitted=False,
                       path_source="GetSystemDirectoryW", role="OS console helper; not an inference runner")
    directory = system_directory()
    expected = directory / "conhost.exe"
    expected_access = _native_file_access(expected, directory)
    if not expected_access.is_file():
        raise RuntimeError("The Windows console-host binary is unavailable.")
    image = process.image_path()
    if image != expected or not _native_file_access(image, directory).samefile(expected_access):
        raise RuntimeError("An unadmitted child is not the exact Windows system console host.")
    if (host.get("system") != "Windows" or host.get("native_arch") not in {"x64", "arm64"}
            or measurement.get("emulated") is not False or measurement.get("process_arch") != host.get("native_arch")
            or measurement.get("native_arch") != host.get("native_arch")):
        raise RuntimeError("The Windows console helper is not measured native to the actual host.")
    verifier_observation = {}
    observation["signature_verification"] = verifier_observation
    signature = _console_signature(expected, directory, timeout_seconds, observation=verifier_observation)
    observation.update({key: signature.get(key) for key in
                        ("status", "status_message", "signature_type", "is_os_binary", "file_sha256", "file_version")})
    if (signature.get("status") != "Valid" or signature.get("is_os_binary") is not True
            or signature.get("signature_type") not in {"Authenticode", "Catalog"}):
        raise RuntimeError("The Windows console helper lacks a valid Windows operating-system signature.")
    try:
        # A WOW64 caller must retain Sysnative for actual file access. Resolving
        # that access alias can produce a different spelling (or reintroduce
        # System32 redirection), although the native verifier reports the exact
        # canonical OS path. Bind both its canonical identity and actual file.
        reported = Path(signature["path"])
        if reported != expected or not _native_file_access(reported, directory).samefile(expected_access):
            raise ValueError("different image")
        encoded = signature["signer_certificate_der"]
        if not isinstance(encoded, str) or not 1 <= len(encoded) <= 32768:
            raise ValueError("invalid certificate length")
        certificate_bytes = base64.b64decode(encoded, validate=True)
        certificate = x509.load_der_x509_certificate(certificate_bytes)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise RuntimeError("The console-helper signature lacks an exact authenticated publisher identity.") from exc
    organizations = [attribute.value for attribute in certificate.subject.get_attributes_for_oid(NameOID.ORGANIZATION_NAME)]
    common_names = [attribute.value for attribute in certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)]
    observation.update(publisher_organizations=organizations, publisher_common_names=common_names,
                       publisher_subject=certificate.subject.rfc4514_string(),
                       publisher_issuer=certificate.issuer.rfc4514_string(),
                       signer_certificate_sha256=hashlib.sha256(certificate_bytes).hexdigest())
    if (organizations != ["Microsoft Corporation"] or len(common_names) != 1 or not common_names[0]
            or any(len(relative_name) != 1 for relative_name in certificate.subject.rdns)):
        raise RuntimeError("The authenticated OS console-helper publisher is not unambiguously Microsoft Corporation.")
    repeated = process.measure(expected, host)
    if (repeated != measurement or signature.get("file_sha256") != measurement.get("executable_sha256")):
        raise RuntimeError("The console-helper image changed between process measurement and signature validation.")
    observation.update(admitted=True, executable="System32/conhost.exe")
    return observation


def descendant_processes(parent_pid):
    """Return a complete bounded Toolhelp snapshot of a live parent's children."""
    if type(parent_pid) is not int or parent_pid <= 0:
        raise ValueError("An actual parent process identifier is required.")
    kernel = _kernel32()
    snapshot = kernel.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, 0, -1, ctypes.c_void_p(-1).value):
        raise _api_error("CreateToolhelp32Snapshot")
    rows = {}
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if len(rows) >= MAX_PROCESSES:
                raise RuntimeError("The Windows process snapshot exceeded its observation bound.")
            pid, parent = int(entry.th32ProcessID), int(entry.th32ParentProcessID)
            if pid in rows:
                raise RuntimeError("The Windows process snapshot contained a duplicate identity.")
            rows[pid] = parent
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        if _last_error() != 18:  # ERROR_NO_MORE_FILES is the documented complete enumeration.
            raise _api_error("Windows process snapshot enumeration")
    finally:
        kernel.CloseHandle(snapshot)
    if parent_pid not in rows:
        raise RuntimeError("The expected live parent was absent from the process snapshot.")
    found, frontier = {}, {parent_pid}
    while frontier:
        children = {pid: parent for pid, parent in rows.items() if parent in frontier and pid != parent_pid}
        if any(pid in found for pid in children):
            raise RuntimeError("The process snapshot contained a circular parent relationship.")
        found.update(children)
        if len(found) > 1024:
            raise RuntimeError("The managed child-process inventory exceeded its observation bound.")
        frontier = set(children)
    return [{"pid": pid, "parent_pid": found[pid]} for pid in sorted(found)]


class ObservedProcess:
    """Keep one measured process handle until its actual exit is established."""

    def __init__(self, pid, *, allow_cleanup_termination=False):
        if type(pid) is not int or pid <= 0:
            raise ValueError("An actual live process identifier is required.")
        self.kernel, self.pid = _kernel32(), pid
        self.allow_cleanup_termination = allow_cleanup_termination
        rights = 0x1000 | 0x00100000  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        if allow_cleanup_termination:
            rights |= 1  # Only retained, positively admitted test children may be emergency-cleaned.
        self.handle = self.kernel.OpenProcess(rights, False, pid)
        if not self.handle:
            raise _api_error("OpenProcess")
        try:
            created, exited, kernel_time, user_time = FileTime(), FileTime(), FileTime(), FileTime()
            if not self.kernel.GetProcessTimes(self.handle, ctypes.byref(created), ctypes.byref(exited),
                                               ctypes.byref(kernel_time), ctypes.byref(user_time)):
                raise _api_error("GetProcessTimes")
            self.created = (int(created.high) << 32) | int(created.low)
            if not self.alive():
                raise RuntimeError("The observed inference process had already exited.")
        except Exception:
            self.close()
            raise

    def alive(self):
        if self.handle is None:
            raise RuntimeError("The process observation handle has already been closed.")
        result = self.kernel.WaitForSingleObject(self.handle, 0)
        if result == 0:  # WAIT_OBJECT_0: this exact process has exited.
            return False
        if result == 258:  # WAIT_TIMEOUT: still running.
            return True
        raise _api_error("WaitForSingleObject")

    def image_path(self):
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.c_uint32(len(buffer))
        if not self.kernel.QueryFullProcessImageNameW(self.handle, 0, buffer, ctypes.byref(length)):
            raise _api_error("QueryFullProcessImageNameW")
        if not 0 < length.value < len(buffer) or len(buffer.value) != length.value:
            raise RuntimeError("The executed Windows image path was incomplete.")
        path = Path(buffer.value)
        access = _native_file_access(path)
        if access != path:
            if not access.is_file():
                raise RuntimeError("The actual native process image is unavailable through the WOW64 native-directory alias.")
            return path
        return path.resolve(strict=True)

    def measure(self, expected_executable, host):
        if not self.alive():
            raise RuntimeError("The inference process exited before native identity measurement.")
        # The process handle identifies the executable independently of the
        # expected path. Older Windows 10 may require its PE machine field.
        observed, expected = self.image_path(), Path(expected_executable)
        observed_access, expected_access = _native_file_access(observed), _native_file_access(expected)
        native_name, actual, source = windows_process_architecture(
            self.kernel, self.handle, executable=observed_access)
        if native_name not in {"x64", "arm64"} or host.get("native_arch") != native_name:
            raise RuntimeError("The observed process host architecture is unknown or contradicts the native host.")
        if actual not in {"x64", "arm64", "x86"}:
            raise RuntimeError("The actual Windows process architecture is unknown; native execution is unproven.")
        if not observed_access.samefile(expected_access):
            raise RuntimeError("The executed process image differs from the admitted runtime executable.")
        with observed_access.open("rb") as handle:
            kind, architectures = binary_identity(handle)
            if kind != "PE" or architectures != {actual}:
                raise RuntimeError("The actual process architecture differs from its admitted native PE image.")
            handle.seek(0)
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if not self.alive():
            raise RuntimeError("The inference process exited during native identity measurement.")
        return {"native_arch": native_name, "process_arch": actual,
                "emulated": actual != native_name, "executable_sha256": digest,
                "source": source + " and QueryFullProcessImageNameW on one retained process handle; PE and SHA-256"}

    def emergency_terminate(self):
        """Cleanup a previously admitted test child; never changes acceptance to pass."""
        if not self.allow_cleanup_termination:
            raise RuntimeError("This process handle does not authorize emergency cleanup.")
        if self.alive() and not self.kernel.TerminateProcess(self.handle, 1):
            raise _api_error("TerminateProcess")

    def close(self):
        if self.handle is not None:
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def observe_descendant_processes(parent):
    """Retain children only when each lifetime is bound to the snapshot tree.

    A PID can recycle after Toolhelp enumerates it and before OpenProcess. Read
    native FILETIME *before* taking the snapshot and reject any opened process
    created at/after that mark. Validate every child against its retained direct
    parent's creation time as well, so an older orphan with a recycled parent
    PID cannot be mistaken for part of the current owned tree. No child is
    admitted for cleanup until the whole lifetime/parent graph passes.
    """
    if not parent.alive():
        raise RuntimeError("The owned parent exited before its child snapshot.")
    stamp = FileTime()
    parent.kernel.GetSystemTimePreciseAsFileTime(ctypes.byref(stamp))
    bound = (int(stamp.high) << 32) | int(stamp.low)
    if not bound or not parent.created or parent.created >= bound:
        raise RuntimeError("The native process-snapshot time bound is invalid.")
    rows = descendant_processes(parent.pid)
    observations, success = [], False
    try:
        for row in rows:
            try:
                process = ObservedProcess(row["pid"], allow_cleanup_termination=True)
            except OSError as error:
                error.add_note(
                    "Windows descendant observation context: "
                    f"owned_parent_pid={parent.pid:d}; "
                    f"owned_parent_created_filetime={parent.created:d}; "
                    f"candidate_pid={row['pid']:d}; "
                    f"candidate_parent_pid={row['parent_pid']:d}; "
                    "requested_access_mask=0x101001; "
                    f"snapshot_before_filetime={bound:d}"
                )
                raise
            observations.append({**row, "process": process, "snapshot_before_filetime": bound})
            if process.created >= bound:
                raise RuntimeError("A child process was not present before the snapshot; PID reuse cannot prove ownership.")
        handles = {parent.pid: parent, **{row["pid"]: row["process"] for row in observations}}
        for row in observations:
            direct_parent = handles.get(row["parent_pid"])
            if direct_parent is None or row["process"].created < direct_parent.created:
                raise RuntimeError("The retained child predates its current parent; a recycled parent PID cannot prove ownership.")
            row["parent_created_filetime"] = direct_parent.created
        if not all(process.alive() for process in handles.values()):
            raise RuntimeError("An observed parent or child exited during lifetime verification.")
        success = True
        return observations
    finally:
        if not success:
            for row in observations:
                row["process"].close()
