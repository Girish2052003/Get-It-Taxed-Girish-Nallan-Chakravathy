"""Current-user Windows startup with bounded commands and native Unicode links.

Run entries have a 260-character limit. Longer application commands use the
current user's Startup folder and separate IShellLinkW target/argument fields.
Only the caller's derived ALIA identity is inspected or changed; no link is
resolved or executed here. The installed acceptance probe invokes the resulting
registration separately through the actual operating-system mechanism.
"""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
import ntpath
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from uuid import UUID


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_LIMIT = 260
PROCESS_LIMIT = 32767  # Includes the terminating UTF-16 null.
MAX_PATH = 260
HRESULT = ctypes.c_int32
DWORD = ctypes.c_uint32


class GUID(ctypes.Structure):
    _fields_ = [("Data1", DWORD), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


def _guid(value):
    return GUID.from_buffer_copy(UUID(value).bytes_le)


FOLDERID_STARTUP = _guid("B97D20BB-F46A-4C97-BA10-5E3608430854")
CLSID_SHELL_LINK = _guid("00021401-0000-0000-C000-000000000046")
IID_SHELL_LINK_W = _guid("000214F9-0000-0000-C000-000000000046")
IID_PERSIST_FILE = _guid("0000010B-0000-0000-C000-000000000046")


def utf16_units(value):
    return len(value.encode("utf-16-le")) // 2


def _check_hresult(value):
    if value & 0x80000000:
        raise OSError("Windows startup registration failed (HRESULT 0x%08X)." % (value & 0xFFFFFFFF))


def _ole32():
    library = ctypes.WinDLL("ole32", use_last_error=True)
    library.CoInitializeEx.argtypes = [ctypes.c_void_p, DWORD]
    library.CoInitializeEx.restype = HRESULT
    library.CoUninitialize.argtypes = []
    library.CoUninitialize.restype = None
    library.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, DWORD,
                                        ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    library.CoCreateInstance.restype = HRESULT
    library.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    library.CoTaskMemFree.restype = None
    return library


def startup_folder():
    """Ask Windows for this user's folder, without selecting another token."""
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), DWORD, ctypes.c_void_p,
                                         ctypes.POINTER(ctypes.c_void_p)]
    shell.SHGetKnownFolderPath.restype = HRESULT
    memory = ctypes.c_void_p()
    ole = _ole32()
    try:
        # DONT_VERIFY permits read-only absence checks before the folder exists.
        # Only enabling a long command creates the returned per-user directory.
        _check_hresult(shell.SHGetKnownFolderPath(ctypes.byref(FOLDERID_STARTUP), 0x4000,
                                                  None, ctypes.byref(memory)))
        if not memory.value:
            raise OSError("Windows did not return this user's Startup folder.")
        result = Path(ctypes.wstring_at(memory))
        if not result.is_absolute():
            raise OSError("Windows returned a relative Startup folder.")
        return result
    finally:
        if memory.value:
            ole.CoTaskMemFree(memory)


def _call(interface, index, result_type, argument_types, *arguments):
    table = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    method = ctypes.WINFUNCTYPE(result_type, ctypes.c_void_p, *argument_types)(table[index])
    return method(interface, *arguments)


def _release(interface):
    if interface.value:
        _call(interface, 2, DWORD, [])


@contextmanager
def _shell_link():
    ole = _ole32()
    initialized = ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    owns_apartment = (initialized & 0xFFFFFFFF) in (0, 1)
    if not owns_apartment and (initialized & 0xFFFFFFFF) != 0x80010106:
        _check_hresult(initialized)
    # RPC_E_CHANGED_MODE means this thread already owns another COM apartment;
    # use it without balancing an initialization that did not succeed.
    link, persistent = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        _check_hresult(ole.CoCreateInstance(ctypes.byref(CLSID_SHELL_LINK), None, 1,
                                           ctypes.byref(IID_SHELL_LINK_W), ctypes.byref(link)))
        _check_hresult(_call(link, 0, HRESULT, [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
                             ctypes.byref(IID_PERSIST_FILE), ctypes.byref(persistent)))
        yield link, persistent
    finally:
        try:
            _release(persistent)
        finally:
            try:
                _release(link)
            finally:
                if owns_apartment:
                    ole.CoUninitialize()


def _read_shortcut(path):
    observed = path.lstat()
    if (not stat.S_ISREG(observed.st_mode) or observed.st_size > 1024 * 1024
            or getattr(observed, "st_file_attributes", 0) & 0x400):
        raise ValueError("The owned Startup shortcut is not an ordinary bounded file.")
    with _shell_link() as (link, persistent):
        _check_hresult(_call(persistent, 5, HRESULT, [ctypes.c_wchar_p, DWORD], str(path), 0))
        target = ctypes.create_unicode_buffer(MAX_PATH)
        arguments = ctypes.create_unicode_buffer(PROCESS_LIMIT)
        directory = ctypes.create_unicode_buffer(PROCESS_LIMIT)
        # SLGP_RAWPATH reads the stored path. Never call IShellLink::Resolve.
        _check_hresult(_call(link, 3, HRESULT,
                             [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, DWORD],
                             target, len(target), None, 4))
        _check_hresult(_call(link, 10, HRESULT, [ctypes.c_wchar_p, ctypes.c_int],
                             arguments, len(arguments)))
        _check_hresult(_call(link, 8, HRESULT, [ctypes.c_wchar_p, ctypes.c_int],
                             directory, len(directory)))
        return {"target": target.value, "arguments": arguments.value,
                "working_directory": directory.value}


def _same_link(actual, expected):
    def path(value):
        return ntpath.normcase(ntpath.normpath(value)) if isinstance(value, str) and value else None
    return (path(actual.get("target")) == path(expected["target"])
            and actual.get("arguments") == expected["arguments"]
            and path(actual.get("working_directory")) == path(expected["working_directory"]))


def _write_shortcut(path, expected):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=path.stem + "-", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary)
    try:
        os.close(descriptor)
        with _shell_link() as (link, persistent):
            for index, value in ((20, expected["target"]), (11, expected["arguments"]),
                                  (9, expected["working_directory"]),
                                  (7, "Get It Taxed authorized local intelligence")):
                _check_hresult(_call(link, index, HRESULT, [ctypes.c_wchar_p], value))
            _check_hresult(_call(persistent, 6, HRESULT, [ctypes.c_wchar_p, ctypes.c_int],
                                 str(temporary), 1))
        if not _same_link(_read_shortcut(temporary), expected):
            raise OSError("Windows did not preserve the complete Startup shortcut command.")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _identity(identity):
    if not isinstance(identity, str) or not re.fullmatch(r"getittaxed-alia-[0-9a-f]{12}", identity):
        raise ValueError("Windows startup requires an application-owned intelligence identity.")
    return identity


def _expected(command):
    if (not isinstance(command, (list, tuple)) or not command
            or any(not isinstance(value, str) or not value or any(ord(c) < 32 for c in value) for value in command)):
        raise ValueError("Windows startup requires a complete command without control characters.")
    target = ntpath.normpath(command[0])
    if not ntpath.isabs(target) or not ntpath.splitdrive(target)[0] or utf16_units(target) >= MAX_PATH:
        raise ValueError("The Windows startup interpreter must have a supported absolute executable path.")
    serialized = subprocess.list2cmdline(command)
    units = utf16_units(serialized)
    if units + 1 > PROCESS_LIMIT:
        raise ValueError("The Windows startup command exceeds the process command-line limit.")
    representation = "run" if units <= RUN_LIMIT else "shortcut"
    return {"representation": representation, "command": serialized, "command_utf16_units": units,
            "backend": "windows_current_user_run" if representation == "run" else "windows_current_user_startup_folder",
            "target": target, "arguments": subprocess.list2cmdline(command[1:]),
            "working_directory": ntpath.dirname(target)}


def _read_run(identity):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE) as key:
            value, kind = winreg.QueryValueEx(key, identity)
        return {"present": True, "value": value, "kind": kind}
    except FileNotFoundError:
        return {"present": False, "value": None, "kind": None}


def _remove_run(identity):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, identity)
    except FileNotFoundError:
        pass


def inspect_registration(identity, command):
    """Read both owned slots; expose actual startup data for native acceptance."""
    import winreg
    _identity(identity)
    expected = _expected(command)
    shortcut = startup_folder() / (identity + ".lnk")
    run = _read_run(identity)
    try:
        shortcut.lstat()
        shortcut_present = True
    except FileNotFoundError:
        shortcut_present = False
    result = {"registered": False, "matches_expected": False, "backend": expected["backend"],
              "representation": expected["representation"], "present": run["present"] or shortcut_present,
              "representations": {"run": run["present"], "shortcut": shortcut_present},
              "shortcut_path": str(shortcut), "run_value": run["value"] if isinstance(run["value"], str) else None,
              "run_kind": run["kind"], "expected_command_utf16_units": expected["command_utf16_units"]}
    if expected["representation"] == "run":
        result["command"] = result["run_value"]
        result["matches_expected"] = (run["kind"] == winreg.REG_SZ and run["value"] == expected["command"]
                                      and utf16_units(run["value"]) <= RUN_LIMIT)
    elif shortcut_present:
        try:
            actual = _read_shortcut(shortcut)
            result.update(actual)
            result["matches_expected"] = _same_link(actual, expected)
        except (OSError, ValueError):
            result["reason"] = "shortcut_unreadable"
    result["registered"] = result["matches_expected"] and result["representations"] == {
        "run": expected["representation"] == "run", "shortcut": expected["representation"] == "shortcut"}
    return result


def configure_registration(identity, command, enabled):
    """Replace only this identity, then read the persisted representation back."""
    import winreg
    _identity(identity)
    if type(enabled) is not bool:
        raise ValueError("Choose whether this user may start intelligence at login.")
    shortcut = startup_folder() / (identity + ".lnk")
    if not enabled:
        # Revocation must still clean both representations if the current
        # interpreter/command is no longer a valid startup target.
        try:
            _remove_run(identity)
        finally:
            shortcut.unlink(missing_ok=True)
        return {"registered": False, "backend": "not_registered"}
    expected = _expected(command)
    if expected["representation"] == "run":
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, identity, 0, winreg.REG_SZ, expected["command"])
        result = inspect_registration(identity, command)
        if not result["matches_expected"]:
            raise OSError("Windows did not preserve the complete login Run command.")
        shortcut.unlink(missing_ok=True)
    else:
        _write_shortcut(shortcut, expected)
        result = inspect_registration(identity, command)
        if not result["matches_expected"]:
            raise OSError("Windows did not preserve the complete login Startup shortcut.")
        _remove_run(identity)
    if not inspect_registration(identity, command)["registered"]:
        raise OSError("Windows startup registration did not retain exactly one owned entry.")
    return {"registered": True, "backend": expected["backend"]}
