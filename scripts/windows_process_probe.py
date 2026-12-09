"""Read and retain actual Windows process identities for native acceptance gates.

These are test/packaging observations, not a production process supervisor.
An open handle identifies the same process through shutdown; a recycled PID is
not evidence that the earlier inference runner exited.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path

from getittaxed.architecture import binary_identity, windows_process_architecture


SOURCES = {
    "process_inventory": "https://learn.microsoft.com/en-us/windows/win32/api/tlhelp32/nf-tlhelp32-createtoolhelp32snapshot",
    "parent_identity": "https://learn.microsoft.com/en-us/windows/win32/api/tlhelp32/ns-tlhelp32-processentry32w",
    "process_architecture": "https://learn.microsoft.com/en-us/windows/win32/api/wow64apiset/nf-wow64apiset-iswow64process2",
    "explicit_process_machine": "https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/ns-processthreadsapi-process_machine_information",
    "executable_path": "https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-queryfullprocessimagenamew",
    "creation_time": "https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesstimes",
    "process_exit": "https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject",
}
MAX_PROCESSES = 100000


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
        "IsWow64Process2": ([ctypes.c_void_p, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort)], ctypes.c_int),
        "QueryFullProcessImageNameW": ([ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)], ctypes.c_int),
        "GetProcessTimes": ([ctypes.c_void_p, *([ctypes.POINTER(FileTime)] * 4)], ctypes.c_int),
        "WaitForSingleObject": ([ctypes.c_void_p, ctypes.c_uint32], ctypes.c_uint32),
        "TerminateProcess": ([ctypes.c_void_p, ctypes.c_uint32], ctypes.c_int),
        "CreateToolhelp32Snapshot": ([ctypes.c_uint32, ctypes.c_uint32], ctypes.c_void_p),
        "Process32FirstW": ([ctypes.c_void_p, ctypes.POINTER(ProcessEntry)], ctypes.c_int),
        "Process32NextW": ([ctypes.c_void_p, ctypes.POINTER(ProcessEntry)], ctypes.c_int),
    }
    for name, (arguments, result) in declarations.items():
        function = getattr(kernel, name)
        function.argtypes, function.restype = arguments, result
    return kernel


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
        return Path(buffer.value).resolve(strict=True)

    def measure(self, expected_executable, host):
        if not self.alive():
            raise RuntimeError("The inference process exited before native identity measurement.")
        native_name, actual, source = windows_process_architecture(self.kernel, self.handle)
        if native_name not in {"x64", "arm64"} or host.get("native_arch") != native_name:
            raise RuntimeError("The observed process host architecture is unknown or contradicts the native host.")
        if actual not in {"x64", "arm64", "x86"}:
            raise RuntimeError("The actual Windows process architecture is unknown; native execution is unproven.")
        observed, expected = self.image_path(), Path(expected_executable).resolve(strict=True)
        if not observed.samefile(expected):
            raise RuntimeError("The executed process image differs from the admitted runtime executable.")
        with observed.open("rb") as handle:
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
