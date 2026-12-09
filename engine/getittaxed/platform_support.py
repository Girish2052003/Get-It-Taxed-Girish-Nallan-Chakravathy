"""Bounded OS/ABI observations and native artifact selection.

No distro name implies binary compatibility. Selection uses the caller's
declared artifact constraints and measured facts, with no foreign CPU fallback.
It is a preflight, not a claim that the selected application/model executed.
"""
from __future__ import annotations

import copy
import os
import platform
import re
import shlex
import sys
from pathlib import Path

from .architecture import ArchitectureError, CANDIDATE_PLATFORMS, ESTABLISHED_PACKAGE_TARGETS, architecture_info, elf_metadata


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
        result["executable_abi"] = elf_metadata(sys.executable)
    except (ArchitectureError, OSError) as exc:
        result["warnings"].append("The running interpreter's ELF ABI could not be read: " + str(exc))
    loader = _loader_libc((result["executable_abi"] or {}).get("interpreter"))
    libc = result["libc"]
    try:
        value = os.confstr("CS_GNU_LIBC_VERSION")
    except (AttributeError, OSError, ValueError):
        value = None
    match = re.fullmatch(r"glibc\s+(\d+(?:\.\d+){1,3})", value or "")
    if match:
        libc.update(name="glibc", version=match[1], source="os.confstr(CS_GNU_LIBC_VERSION)")
        if loader == "musl":
            libc.update(name="unknown", version=None)
            result["warnings"].append("The running loader and libc observations disagree; no libc compatibility was assumed.")
    elif loader != "unknown":
        libc.update(name=loader, source="running interpreter ELF PT_INTERP")
    else:
        result["warnings"].append("The current libc family/version is unobserved; a GNU or musl package cannot be selected by distro name alone.")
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
