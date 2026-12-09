"""Bounded OS/ABI observations and native artifact selection.

No distro name implies binary compatibility. Selection uses the caller's
declared artifact constraints and measured facts, with no foreign CPU fallback.
It is a preflight, not a claim that the selected application/model executed.
"""
from __future__ import annotations

import copy
import ctypes
import json
import os
import platform
import re
import shlex
import sys
from pathlib import Path

from .architecture import ArchitectureError, CANDIDATE_PLATFORMS, ESTABLISHED_PACKAGE_TARGETS, architecture_info, elf_metadata
from .hardware_devices import bounded_command


# These stable SONAMEs are the documented Avalonia X11 desktop dependencies.
# Probe their actual loader behavior in an expendable child process.
_DESKTOP_LIBRARIES = (("X11", "libX11.so.6"), ("ICE", "libICE.so.6"),
                      ("SM", "libSM.so.6"), ("fontconfig", "libfontconfig.so.1"))


def _read_text(path, limit=65536):
    try:
        with Path(path).open("r", encoding="utf-8", errors="strict") as handle:
            text = handle.read(limit + 1)
        return text if len(text) <= limit else None
    except (OSError, UnicodeError):
        return None


def parse_os_release(text):
    """Interpret os-release assignments without shell expansion or execution."""
    if not isinstance(text, str) or len(text) > 65536:
        raise ValueError("Operating-system release metadata exceeds its size bound.")
    wanted = {"ID", "ID_LIKE", "NAME", "PRETTY_NAME", "VERSION_ID", "BUILD_ID", "VARIANT_ID"}
    fields = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, raw = line.partition("=")
        if not separator or key not in wanted:
            continue
        if key in fields:
            raise ValueError("Operating-system release metadata repeats an identity field.")
        try:
            values = shlex.split(raw, comments=False, posix=True)
        except ValueError as exc:
            raise ValueError("Operating-system release metadata contains an invalid quoted value.") from exc
        if len(values) > 1 or any(ord(char) < 32 for char in (values[0] if values else "")):
            raise ValueError("Operating-system release metadata contains an invalid identity value.")
        fields[key] = values[0] if values else ""
    identifier = fields.get("ID")
    if identifier and not re.fullmatch(r"[a-z0-9._-]+", identifier):
        raise ValueError("Operating-system release metadata has an invalid ID.")
    relatives = fields.get("ID_LIKE", "").split()
    if any(not re.fullmatch(r"[a-z0-9._-]+", value) for value in relatives):
        raise ValueError("Operating-system release metadata has an invalid ID_LIKE.")
    return {"id": identifier, "id_like": relatives,
            "name": fields.get("PRETTY_NAME", fields.get("NAME")),
            "version_id": fields.get("VERSION_ID"), "build_id": fields.get("BUILD_ID"),
            "variant_id": fields.get("VARIANT_ID")}


def _loader_libc(interpreter):
    name = Path(interpreter).name if interpreter else ""
    if name.startswith("ld-musl-") and name.endswith(".so.1"):
        return "musl"
    if name.startswith("ld-linux") or name in {"ld64.so.1", "ld64.so.2", "ld.so.1"}:
        return "glibc"
    return "unknown"


def observe_linux_libc(maps_path=Path("/proc/self/maps"), *, interpreter=None):
    """Read the running libc's own version or its mapped musl loader identity."""
    try:
        value = os.confstr("CS_GNU_LIBC_VERSION")
    except (AttributeError, OSError, ValueError):
        value = None
    match = re.fullmatch(r"glibc\s+(\d+\.\d+(?:\.\d+)*)", value or "")
    loader = _loader_libc(interpreter)
    if match and loader == "musl":
        return {"name": "unknown", "version": None, "source": "Contradictory GNU libc and ELF loader observations"}
    if match:
        return {"name": "glibc", "version": match[1], "source": "os.confstr(CS_GNU_LIBC_VERSION)"}
    # A missing GNU confstr alone does not establish musl. The actual mapped
    # loader gives a second, bounded observation; its filename gives no version.
    maps = _read_text(maps_path, 1024 * 1024)
    if loader == "glibc" and maps is not None and "ld-musl-" in maps:
        return {"name": "unknown", "version": None, "source": "Contradictory mapped and ELF loader observations"}
    if maps is not None and re.search(r"\s/[^\n]*\bld-musl-[^/\s]+\.so\.1(?:\s|$)", maps):
        return {"name": "musl", "version": None, "source": "Linux mapped loader in /proc/self/maps"}
    if loader != "unknown":
        return {"name": loader, "version": None, "source": "running interpreter ELF PT_INTERP"}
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


def _linux_environment():
    result = {"distribution": None, "libc": {"name": "unknown", "version": None, "source": None},
              "executable_abi": None, "kernel_release": platform.release(), "environment": {},
              "warnings": []}
    for name in ("/etc/os-release", "/usr/lib/os-release"):
        text = _read_text(name)
        if text is None:
            continue
        try:
            result["distribution"] = {**parse_os_release(text), "source": name}
        except ValueError as exc:
            result["warnings"].append(str(exc))
        break  # /etc takes precedence; invalid metadata is not replaced silently.
    if result["distribution"] is None:
        result["warnings"].append("Linux distribution metadata is unavailable; compatibility is not inferred from the kernel name.")
    try:
        result["executable_abi"] = elf_metadata("/proc/self/exe")
    except (ArchitectureError, OSError):
        result["warnings"].append("The running process ELF ABI could not be measured.")
    interpreter = (result["executable_abi"] or {}).get("interpreter")
    result["libc"] = observe_linux_libc(interpreter=interpreter)
    if result["libc"]["name"] == "unknown":
        result["warnings"].append("Current libc compatibility remains unknown: " + result["libc"]["source"])
    release = result["kernel_release"].lower()
    result["environment"]["wsl_kernel_observed"] = "microsoft" in release or "wsl" in release
    result["environment"]["container_marker_observed"] = any(Path(name).exists() for name in ("/.dockerenv", "/run/.containerenv"))
    result["environment"]["display_configured"] = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    result["environment"]["display_verified"] = False
    result["environment"]["native_chromeos_verified"] = False
    return result


def discover_platform(info=None):
    """Describe the current process environment without downloading or installing."""
    info = architecture_info() if info is None else copy.deepcopy(info)
    result = {"system": info.get("system"), "architecture": info,
              "distribution": None, "version": None, "libc": None,
              "executable_abi": None, "warnings": [], "execution_verified": False}
    if info.get("system") == "Linux":
        result.update(_linux_environment())
        result["version"] = (result.get("distribution") or {}).get("version_id")
    elif info.get("system") == "Windows":
        try:
            value = sys.getwindowsversion()
            native = getattr(value, "platform_version", (value.major, value.minor, value.build))
            result["version"] = ".".join(str(item) for item in native)
            result["windows"] = {"major": native[0], "minor": native[1], "build": native[2],
                                 "product_type": getattr(value, "product_type", None),
                                 "source": "sys.getwindowsversion().platform_version"}
        except (AttributeError, OSError):
            result["warnings"].append("The native Windows build could not be measured.")
    elif info.get("system") == "Darwin":
        result["version"] = platform.mac_ver()[0] or None
    else:
        result["warnings"].append("This operating system has no packaged desktop target.")
    target = info.get("detected_native_platform", info.get("native_platform"))
    configured = target in ESTABLISHED_PACKAGE_TARGETS
    prepared = target in CANDIDATE_PLATFORMS
    result["application_payload"] = {
        "platform": target, "architecture_target_configured": configured or prepared,
        "build_preparation_available": configured or prepared,
        "published_payload_available": None,
        "status": "configured_target" if configured else "preparation_only" if prepared else "unavailable",
        "native_installation_verified": False,
        "reason": ("Packaging recognizes this target. Published availability and native acceptance require release evidence; OS, loader and desktop dependencies still require checking."
                   if configured else
                   "An ARM32 build recipe exists, but no native ARM32 release has passed installation acceptance."
                   if prepared else
                   "The processor may be recognized, but no packaged native application is available for this exact target."),
    }
    return result


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+){0,3}", value):
        return None
    parts = tuple(int(part) for part in value.split("."))
    return parts + (0,) * (4 - len(parts))


def select_compatible_payload(candidates, info=None, environment=None):
    """Select one exact native artifact satisfying its declared constraints.

    Callers provide authenticated/controlled artifact metadata; this function
    neither trusts a URL nor changes the released platform allowlist. Missing
    required observations, contradictory identities and ambiguity return no
    selection. A match still needs hash/signature and installed execution gates.
    """
    info = architecture_info() if info is None else info
    environment = discover_platform(info) if environment is None else environment
    if not isinstance(candidates, list) or len(candidates) > 4096:
        raise ValueError("A finite native artifact catalogue is required.")
    matches, rejected = [], []
    for candidate in candidates:
        reasons = []
        if not isinstance(candidate, dict) or not isinstance(candidate.get("platform"), str):
            rejected.append({"platform": None, "reasons": ["Invalid artifact identity."]})
            continue
        identity = candidate["platform"].split("-")
        system = {"win": "Windows", "linux": "Linux", "osx": "Darwin"}.get(identity[0])
        architecture = identity[-1]
        if (system is None or len(identity) not in (2, 3) or
                len(identity) == 3 and identity[1] != "musl" or
                candidate.get("architecture", architecture) != architecture or
                candidate.get("system", system) != system):
            reasons.append("Contradictory or invalid artifact platform metadata.")
        if info.get("native_arch") in (None, "unknown") or architecture != info.get("native_arch"):
            reasons.append("The artifact does not match an observed native processor.")
        if system != info.get("system"):
            reasons.append("The artifact targets another operating system.")
        libc = environment.get("libc") or {}
        required_libc = candidate.get("libc", "musl" if len(identity) == 3 else None)
        if required_libc is not None and (required_libc not in {"glibc", "musl"} or libc.get("name") != required_libc):
            reasons.append("The artifact's libc family is missing or incompatible.")
        for field, measured in (("minimum_libc", libc.get("version")), ("minimum_os_version", environment.get("version"))):
            if field in candidate:
                required, actual = _version(candidate[field]), _version(measured)
                if required is None or actual is None or actual < required:
                    reasons.append("The observed " + field.removeprefix("minimum_") + " does not establish the required minimum.")
        required_abi = candidate.get("float_abi")
        if required_abi is not None and required_abi != (environment.get("executable_abi") or {}).get("float_abi"):
            reasons.append("The artifact requires a different or unobserved floating-point ABI.")
        required_features = candidate.get("required_cpu_features", [])
        features = (environment.get("cpu") or {}).get("instruction_features", [])
        if (not isinstance(required_features, list) or any(not isinstance(value, str) for value in required_features)
                or not set(required_features).issubset(features)):
            reasons.append("Required CPU instruction features were not observed on every measured processor.")
        if reasons:
            rejected.append({"platform": candidate["platform"], "reasons": reasons})
        else:
            matches.append(copy.deepcopy(candidate))
    selected = matches[0] if len(matches) == 1 else None
    return {"selected": selected, "status": "matched_declared_constraints" if selected else "ambiguous" if matches else "unavailable",
            "candidates": matches, "rejected": rejected, "execution_verified": False,
            "settings_changed": False,
            "reason": "One exact native candidate satisfies its declared constraints." if selected else
                      "Multiple matching artifacts require an explicit choice." if matches else
                      "No artifact satisfies the observed native platform and declared requirements."}


def discover_platform_support(identity=None, *, os_release_path=Path("/etc/os-release"), environment=None):
    """Describe implemented payloads and observed prerequisites on this host.

    A readable distribution name is informational, never a compatibility rule.
    Passing the limited loader probe does not establish the package's complete
    ABI/minimum-version requirements, a working display, or native acceptance.
    """
    identity = architecture_info() if identity is None else identity
    system, native = identity.get("system"), identity.get("native_arch", "unknown")
    prefix = {"Windows": "win", "Linux": "linux", "Darwin": "osx"}.get(system)
    target = f"{prefix}-{native}" if prefix and native != "unknown" else None
    implemented = target in ESTABLISHED_PACKAGE_TARGETS
    result = {"version": 1, "system": system, "native_arch": native,
              "native_payload": target if implemented else None,
              "process_payload": identity.get("process_platform"), "emulated": identity.get("emulated"),
              "status": "payload_implemented" if implemented else "unknown" if native == "unknown" else "not_implemented",
              "execution_verified": False, "warnings": [],
              "os_version": {"release": platform.release(), "version": platform.version(), "source": "Python platform OS observations"}}
    if target in CANDIDATE_PLATFORMS:
        result["status"] = "preparation_only"
        result["summary"] = "An ARM32 preparation recipe is available. Native release installation remains unverified."
        return result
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
    if environment is None:
        text = _read_text(os_release_path, 65536)
        if text is not None:
            try:
                fields = parse_os_release(text)
                distribution.update(fields, version=fields["version_id"], status="observed")
            except ValueError:
                result["warnings"].append("Linux distribution metadata is malformed; no distribution name was assumed.")
        libc = observe_linux_libc()
    else:
        fields = environment.get("distribution")
        if fields:
            distribution.update(fields, version=fields.get("version_id"), status="observed")
        libc = environment["libc"]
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
