"""Bounded host prerequisites, separate from a release's execution evidence.

This module observes the current computer. It never installs dependencies,
selects an emulated payload, changes settings, or claims model compatibility.
"""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import platform
import re
import shlex
import sys

from .architecture import SUPPORTED_PLATFORMS, architecture_info
from .hardware_devices import bounded_command


# These stable SONAMEs are the documented Avalonia X11 desktop dependencies.
# Probe their actual loader behavior in an expendable child process.
_DESKTOP_LIBRARIES = (("X11", "libX11.so.6"), ("ICE", "libICE.so.6"),
                      ("SM", "libSM.so.6"), ("fontconfig", "libfontconfig.so.1"))


def _read_text(path, limit):
    try:
        with Path(path).open("r", encoding="utf-8", errors="strict") as stream:
            value = stream.read(limit + 1)
        return value if len(value) <= limit else None
    except (OSError, UnicodeError):
        return None


def parse_os_release(text):
    """Read the specified release fields as data; never source shell syntax."""
    if not isinstance(text, str) or len(text) > 65536:
        raise ValueError("Linux release metadata exceeds its observation budget.")
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, raw = line.partition("=")
        if not separator or key not in {"ID", "ID_LIKE", "PRETTY_NAME", "NAME", "VERSION_ID"}:
            continue
        if key in values:
            raise ValueError("Linux release metadata repeats an identity field.")
        parts = shlex.split(raw, comments=False, posix=True) if raw else [""]
        if len(parts) != 1:
            raise ValueError("Linux release metadata has an invalid identity field.")
        values[key] = parts[0]
    return {"id": values.get("ID"), "id_like": values.get("ID_LIKE", "").split(),
            "version": values.get("VERSION_ID"), "name": values.get("PRETTY_NAME") or values.get("NAME")}


def observe_linux_libc(maps_path=Path("/proc/self/maps")):
    """Read the running libc's own version or its mapped musl loader identity."""
    try:
        value = os.confstr("CS_GNU_LIBC_VERSION")
    except (AttributeError, OSError, ValueError):
        value = None
    match = re.fullmatch(r"glibc\s+(\d+\.\d+(?:\.\d+)*)", value or "")
    if match:
        return {"name": "glibc", "version": match[1], "source": "os.confstr(CS_GNU_LIBC_VERSION)"}
    # A missing GNU confstr alone does not establish musl. The actual mapped
    # loader gives a second, bounded observation; its filename gives no version.
    maps = _read_text(maps_path, 1024 * 1024)
    if maps is not None and re.search(r"\s/[^\n]*\bld-musl-[^/\s]+\.so\.1(?:\s|$)", maps):
        return {"name": "musl", "version": None, "source": "Linux mapped loader in /proc/self/maps"}
    return {"name": "unknown", "version": None, "source": "libc version and mapped loader unavailable"}


def _probe_desktop_libraries():
    values = []
    loaded = []
    for name, soname in _DESKTOP_LIBRARIES:
        try:
            loaded.append(ctypes.CDLL(soname))
            state = "loadable"
        except OSError:
            state = "unavailable"
        values.append({"name": name, "soname": soname, "status": state})
    return {"libraries": values}


def observe_linux_desktop_libraries():
    """Test fixed OS libraries in a five-second, output-bounded child."""
    # Embedders/source tools may import us through sys.path without exporting
    # PYTHONPATH. Bind the child to this already loaded engine package rather
    # than depend on the caller's directory or an ambient package installation.
    program = ("import sys,json; sys.path.insert(0,sys.argv[1]); "
               "from getittaxed.platform_support import _probe_desktop_libraries; "
               "print(json.dumps(_probe_desktop_libraries()))")
    text, error = bounded_command([sys.executable, "-I", "-B", "-c", program,
                                   str(Path(__file__).resolve().parents[1])],
                                  timeout=5, max_bytes=8192)
    if not error:
        try:
            result = json.loads(text)
            rows = result["libraries"]
            expected = dict(_DESKTOP_LIBRARIES)
            if (not isinstance(rows, list) or len(rows) != len(expected)
                    or {row["name"] for row in rows} != set(expected)
                    or any(row["soname"] != expected[row["name"]]
                           or row["status"] not in {"loadable", "unavailable"} for row in rows)):
                raise ValueError()
            return {"status": "observed", "libraries": rows, "warnings": [],
                    "source": "Bounded native loader probe; no desktop or model execution"}
        except (ValueError, TypeError, KeyError):
            error = "The desktop library probe returned incomplete or invalid metadata."
    return {"status": "unknown", "libraries": [], "warnings": [error],
            "source": "Bounded native loader probe unavailable"}


def discover_platform_support(identity=None, *, os_release_path=Path("/etc/os-release")):
    """Describe implemented payloads and observed prerequisites on this host.

    A readable distribution name is informational, never a compatibility rule.
    Passing the limited loader probe does not establish the package's complete
    ABI/minimum-version requirements, a working display, or native acceptance.
    """
    identity = architecture_info() if identity is None else identity
    system, native = identity.get("system"), identity.get("native_arch", "unknown")
    prefix = {"Windows": "win", "Linux": "linux", "Darwin": "osx"}.get(system)
    target = f"{prefix}-{native}" if prefix and native != "unknown" else None
    implemented = target in SUPPORTED_PLATFORMS
    result = {"version": 1, "system": system, "native_arch": native,
              "native_payload": target if implemented else None,
              "process_payload": identity.get("process_platform"), "emulated": identity.get("emulated"),
              "status": "payload_implemented" if implemented else "unknown" if native == "unknown" else "not_implemented",
              "execution_verified": False, "warnings": [],
              "os_version": {"release": platform.release(), "version": platform.version(), "source": "Python platform OS observations"}}
    if not implemented:
        result["summary"] = (f"No native Get It Taxed package is implemented for {system or 'unknown OS'} / {native}."
                             if native != "unknown" else "The native processor could not be established; no package was selected.")
        result["warnings"].append(result["summary"])
        return result
    result["summary"] = f"A {target} package is implemented. Native application and model execution are separate checks."
    if system != "Linux":
        return result

    distribution = {"id": None, "id_like": [], "version": None, "name": None,
                    "source": str(os_release_path), "status": "unknown"}
    text = _read_text(os_release_path, 65536)
    if text is not None:
        try:
            distribution.update(parse_os_release(text), status="observed")
        except ValueError:
            result["warnings"].append("Linux distribution metadata is malformed; no distribution name was assumed.")
    libc = observe_linux_libc()
    desktop = observe_linux_desktop_libraries()
    result["warnings"].extend(desktop["warnings"])
    result["linux"] = {"distribution": distribution, "libc": libc, "desktop_libraries": desktop,
                       "display": {"x11_configured": bool(os.environ.get("DISPLAY")),
                                   "wayland_configured": bool(os.environ.get("WAYLAND_DISPLAY")),
                                   "connection_verified": False, "source": "Desktop session environment"},
                       "package_minimum_versions": "not_established_by_this_probe"}
    missing = [row["soname"] for row in desktop["libraries"] if row["status"] == "unavailable"]
    if libc["name"] == "musl":
        result["status"] = "incompatible"
        result["summary"] = "This Linux environment uses musl; current native Linux packages require glibc."
        result["warnings"].append(result["summary"])
    elif libc["name"] != "glibc" or desktop["status"] != "observed":
        result["status"] = "incomplete"
        result["summary"] = "Some Linux runtime prerequisites could not be measured; compatibility remains unknown."
        result["warnings"].append(result["summary"])
    elif missing:
        result["status"] = "prerequisites_missing"
        result["summary"] = "Required Linux desktop libraries could not be loaded: " + ", ".join(missing) + "."
        result["warnings"].append(result["summary"])
    else:
        result["status"] = "prerequisites_observed"
        result["summary"] = f"Linux {native}, glibc {libc['version']}, and the X11 desktop libraries were observed. Package version requirements and actual launch still need verification."
    return result


if __name__ == "__main__":
    if sys.argv[1:] != ["--probe-desktop-libraries"] or not sys.platform.startswith("linux"):
        raise SystemExit(2)
    print(json.dumps(_probe_desktop_libraries(), sort_keys=True))
