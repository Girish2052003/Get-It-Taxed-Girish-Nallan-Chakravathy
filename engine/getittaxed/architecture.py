"""Measured Windows process architecture and immutable application payload identity.

Host architecture is not an update target: an existing x64 installation on an
ARM64 host must keep receiving x64 updates until an explicit native reinstall.
PE inspection validates architecture only; it is not evidence that code ran.
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
import struct
import sys
from contextlib import nullcontext
from pathlib import Path


SUPPORTED_PLATFORMS = frozenset({"win-x64", "win-arm64"})
PLATFORM_MARKER = "engine/getittaxed/release-platform.txt"
NATIVE_PAYLOAD_FILES = ("GetItTaxed.Desktop.exe", "engine/python.exe", "engine/python312.dll")
_PE_ARCHITECTURES = {0x014c: "x86", 0x8664: "x64", 0xaa64: "arm64"}


class ArchitectureError(ValueError):
    pass


def validate_platform(value):
    if not isinstance(value, str) or value not in SUPPORTED_PLATFORMS:
        raise ArchitectureError("Only Windows x64 and Windows ARM64 payloads are supported.")
    return value


def pe_architecture(source):
    """Read bounded DOS/PE headers from a path or an already open binary stream."""
    context = nullcontext(source) if hasattr(source, "read") else open(source, "rb")
    with context as handle:
        header = handle.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise ArchitectureError("A native application component has no valid DOS/PE header.")
        offset = struct.unpack_from("<I", header, 60)[0]
        if not 64 <= offset <= 1024 * 1024:
            raise ArchitectureError("A native application component has an invalid PE header offset.")
        handle.seek(offset)
        coff = handle.read(26)
        if len(coff) != 26 or coff[:4] != b"PE\0\0":
            raise ArchitectureError("A native application component has no valid PE signature.")
        architecture = _PE_ARCHITECTURES.get(struct.unpack_from("<H", coff, 4)[0])
        optional_size = struct.unpack_from("<H", coff, 20)[0]
        optional_magic = struct.unpack_from("<H", coff, 24)[0]
        if architecture is None or optional_size < 2 or optional_magic != (0x10b if architecture == "x86" else 0x20b):
            raise ArchitectureError("A native application component has an unsupported PE architecture.")
        return architecture


class _SystemInfo(ctypes.Structure):
    _fields_ = [("architecture", ctypes.c_ushort), ("reserved", ctypes.c_ushort),
                ("page_size", ctypes.c_uint32), ("minimum_address", ctypes.c_void_p),
                ("maximum_address", ctypes.c_void_p), ("active_mask", ctypes.c_size_t),
                ("processors", ctypes.c_uint32), ("processor_type", ctypes.c_uint32),
                ("allocation_granularity", ctypes.c_uint32), ("processor_level", ctypes.c_ushort),
                ("processor_revision", ctypes.c_ushort)]


def _windows_architecture(kernel32=None, executable=None):
    if kernel32 is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    current = kernel32.GetCurrentProcess
    current.argtypes, current.restype = [], ctypes.c_void_p
    try:
        query = kernel32.IsWow64Process2
        query.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort)]
        query.restype = ctypes.c_int
        process_machine, native_machine = ctypes.c_ushort(), ctypes.c_ushort()
        if query(current(), ctypes.byref(process_machine), ctypes.byref(native_machine)):
            native = _PE_ARCHITECTURES.get(native_machine.value, "unknown")
            process = native if process_machine.value == 0 else _PE_ARCHITECTURES.get(process_machine.value, "unknown")
            return native, process, "IsWow64Process2"
    except (AttributeError, OSError):
        pass
    # GetNativeSystemInfo can itself report an emulated Intel architecture on
    # ARM64. Without IsWow64Process2, only an explicit ARM64 result is conclusive;
    # the running executable's PE header still identifies this process.
    info = _SystemInfo()
    native_query = kernel32.GetNativeSystemInfo
    native_query.argtypes, native_query.restype = [ctypes.POINTER(_SystemInfo)], None
    native_query(ctypes.byref(info))
    native = "arm64" if info.architecture == 12 else "unknown"
    try:
        process = pe_architecture(executable or sys.executable)
    except (ArchitectureError, OSError):
        process = "unknown"
    return native, process, "GetNativeSystemInfo+process_PE"


def architecture_info():
    system = platform.system()
    native = process = "unknown"
    source = "unavailable"
    if os.name == "nt":
        try:
            native, process, source = _windows_architecture()
        except (AttributeError, OSError):
            pass
    else:
        measured = platform.machine().lower()
        native = process = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64",
                            "i386": "x86", "i686": "x86", "x86": "x86"}.get(measured, "unknown")
        source = "platform.machine (non-Windows)"
    known = native != "unknown" and process != "unknown"
    return {"system": system, "native_arch": native, "process_arch": process,
            "emulated": native != process if known and os.name == "nt" else None,
            "native_platform": "win-" + native if os.name == "nt" and "win-" + native in SUPPORTED_PLATFORMS else None,
            "process_platform": "win-" + process if os.name == "nt" and "win-" + process in SUPPORTED_PLATFORMS else None,
            "source": source}


def validate_payload_platform(expected, opener, marker_present=False):
    """Validate already authenticated payload bytes without executing them."""
    expected = validate_platform(expected)
    if marker_present:
        with opener(PLATFORM_MARKER) as handle:
            raw = handle.read(65)
        if len(raw) > 64:
            raise ArchitectureError("The application platform marker is invalid.")
        try:
            marker = raw.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise ArchitectureError("The application platform marker is invalid.") from exc
        if marker != expected:
            raise ArchitectureError("The application platform marker disagrees with its release manifest.")
    for relative in NATIVE_PAYLOAD_FILES:
        with opener(relative) as handle:
            actual = "win-" + pe_architecture(handle)
        if actual != expected:
            raise ArchitectureError("A native application component does not match the release platform: " + relative)
    return expected


def installed_platform(app_dir=None):
    """Pin updates to actual installed binaries, including legacy markerless x64."""
    app = Path(app_dir) if app_dir is not None else Path(__file__).resolve().parents[2]
    if not app.is_dir() or not (app / NATIVE_PAYLOAD_FILES[0]).is_file():
        raise ArchitectureError("The installed application architecture could not be established.")
    actual = validate_platform("win-" + pe_architecture(app / NATIVE_PAYLOAD_FILES[0]))
    receipt = app / "installed-release.json"
    if receipt.exists():
        if receipt.stat().st_size > 16 * 1024 * 1024:
            raise ArchitectureError("The installed application receipt exceeds its resource budget.")
        try:
            manifest = json.loads(receipt.read_text(encoding="utf-8"))
            recorded = validate_platform(manifest.get("platform"))
        except (ValueError, AttributeError) as exc:
            raise ArchitectureError("The installed application has an invalid platform receipt.") from exc
        if recorded != actual:
            raise ArchitectureError("The installed release platform disagrees with its application binaries.")
    return validate_payload_platform(actual, lambda name: (app / name).open("rb"), (app / PLATFORM_MARKER).exists())
