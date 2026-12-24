"""User-operated, managed Ollama provisioning. No audit data leaves this component.

The runtime and weights are optional user-selected resources, never a cloud fallback.
Downloads require online mode; an imported runtime and GGUF work without internet.
Ollama API protocol: https://docs.ollama.com/api and ollama/ollama/docs/api.md.
"""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import math
import os
import platform
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from contextlib import nullcontext
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlparse

import httpx

from .config import ConfigurationError, atomic_json, check_endpoint
from .architecture import ArchitectureError, architecture_info, binary_identity, elf_metadata, pe_architecture, pe_imports
from .runtime_archives import RuntimeArchiveError, extract_runtime


class LocalModelError(RuntimeError):
    pass


class ProvisioningCancelled(LocalModelError):
    pass


_OFFICIAL_RELEASE_URL = "https://api.github.com/repos/ollama/ollama/releases/latest"
_CATALOG_BYTES = 4 * 1024**2
_CATALOG_ATTEMPTS = 3
_CATALOG_SECONDS = 90
DEFAULT_STARTUP_TIMEOUT_SECONDS = 60
MAX_STARTUP_TIMEOUT_SECONDS = 300


def _startup_timeout(value):
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or
            not 1 <= value <= MAX_STARTUP_TIMEOUT_SECONDS or not math.isfinite(value)):
        raise LocalModelError("Local runtime startup timeout must be between 1 and 300 seconds.")
    return value


def _catalog_retry_delay(status, headers, body, attempt):
    """Honor GitHub's retry directives; an unknown long wait is not shortened.

    https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api
    Only idempotent public metadata reads use this policy, never model requests.
    """
    message = ""
    if status == 403:
        try:
            value = json.loads(body)
            message = str(value.get("message", ""))[:2000].casefold() if isinstance(value, dict) else ""
        except (ValueError, UnicodeError):
            pass
    rate_limited = status == 429 or status == 403 and (
        headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers or "rate limit" in message)
    if status not in {408, 500, 502, 503, 504} and not rate_limited:
        return None
    minimums = []
    if "retry-after" in headers:
        raw = headers["retry-after"]
        try:
            if len(raw) > 100:
                return None
            if re.fullmatch(r"\d+(?:\.\d+)?", raw):
                delay = float(raw)
            else:
                retry_time = parsedate_to_datetime(raw)
                if retry_time.tzinfo is None:
                    return None
                delay = retry_time.timestamp() - time.time()
            if not math.isfinite(delay):
                return None
            minimums.append(max(0, math.ceil(delay)))
        except (ValueError, TypeError, OverflowError):
            return None
    if headers.get("x-ratelimit-remaining") == "0":
        raw = headers.get("x-ratelimit-reset", "")
        if not re.fullmatch(r"\d{1,20}", raw):
            return None
        minimums.append(max(0, math.ceil(int(raw) - time.time())))
    if rate_limited and not minimums:
        minimums.append(60 * 2 ** (attempt - 1))
    return max(2 ** (attempt - 1), *minimums) if minimums else 2 ** (attempt - 1)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _model_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", value) or ".." in value:
        raise LocalModelError("Enter a model name using letters, numbers, dots, dashes, slashes, and an optional tag.")
    if value.lower().endswith(":cloud") or value.lower().endswith("-cloud"):
        raise LocalModelError("Managed local models must run on this computer; cloud model names are not accepted.")
    return value


def _model_identity(value):
    # Ollama's untagged name identifies its :latest tag. Registry host ports
    # occur before the final slash and are not model tags.
    value = str(value or "")
    return value if ":" in value.rsplit("/", 1)[-1] else value + ":latest"


def _digest(value, required=False):
    value = str(value or "").lower().removeprefix("sha256:")
    if (required or value) and not re.fullmatch(r"[0-9a-f]{64}", value):
        raise LocalModelError("Enter the publisher's 64-character SHA-256 checksum.")
    return value


def _safe_zip_path(name):
    if "\\" in name or "\x00" in name or ":" in name:
        raise LocalModelError("Runtime archive contains an unsafe filename.")
    path = PurePosixPath(name)
    reserved = {"CON", "PRN", "AUX", "NUL", *("COM" + str(n) for n in range(1, 10)), *("LPT" + str(n) for n in range(1, 10))}
    if path.is_absolute() or any(p in {".", ".."} or p.rstrip(" .") != p or p.split(".")[0].upper() in reserved for p in path.parts):
        raise LocalModelError("Runtime archive contains an unsafe filename.")
    return path


def _native_windows_architecture(info=None):
    info = architecture_info() if info is None else info
    if info.get("system") != "Windows":
        raise LocalModelError("This asset selector requires a measured Windows operating system.")
    native = info.get("native_arch")
    if native not in {"x64", "arm64"}:
        raise LocalModelError("The native Windows architecture could not be established as x64 or ARM64; no substitute runtime was selected.")
    return native


def _official_windows_asset(release, info=None):
    info = architecture_info() if info is None else info
    _native_windows_architecture(info)
    return _official_runtime_asset(release, info)


def _native_runtime_platform(info=None):
    info = architecture_info() if info is None else info
    system = {"Windows": "win", "Linux": "linux", "Darwin": "osx"}.get(info.get("system"))
    native = info.get("native_arch")
    # Imports can use a user's compatible build on an observed Linux CPU even
    # when Ollama does not publish an official binary for that CPU. This never
    # changes the application release target catalogue.
    recognized = {"x64", "arm64"}
    if system == "linux":
        recognized |= {"x86", "arm32", "arm32be", "arm64be", "riscv32", "riscv64", "ppc64", "ppc64le", "s390x", "loongarch64"}
    if not system or native not in recognized:
        raise LocalModelError("The native operating system and processor could not be established for a managed runtime; no substitute runtime was selected.")
    return system + "-" + native


def _official_runtime_asset(release, info=None):
    target = _native_runtime_platform(info)
    native = target.split("-", 1)[1]
    wanted = {"win-x64": "ollama-windows-amd64.zip", "win-arm64": "ollama-windows-arm64.zip",
              "linux-x64": "ollama-linux-amd64.tar.zst", "linux-arm64": "ollama-linux-arm64.tar.zst",
              "osx-x64": "ollama-darwin.tgz", "osx-arm64": "ollama-darwin.tgz"}.get(target)
    if wanted is None:
        raise LocalModelError(f"No official managed runtime asset is configured for native {target}. Import a compatible runtime archive or configure an explicit endpoint; no other processor was selected.")
    if not isinstance(release, dict) or not isinstance(release.get("assets"), list):
        raise LocalModelError("The official runtime release returned an invalid asset catalogue.")
    assets = [asset for asset in release["assets"] if isinstance(asset, dict) and asset.get("name") == wanted]
    if len(assets) != 1:
        raise LocalModelError(f"The official release has no unique native {target} runtime archive. No other platform was selected.")
    asset = assets[0]
    digest = _digest(asset.get("digest"), required=True)
    download = asset.get("browser_download_url", "")
    if not isinstance(download, str) or not download.startswith("https://github.com/ollama/ollama/releases/download/") or not download.endswith("/" + wanted):
        raise LocalModelError("The runtime download is not the matching official Ollama release asset.")
    return {"url": download, "sha256": digest, "architecture": native, "platform": target}


# Reviewed publisher packaging anomaly, bound to the entire immutable archive
# and exact foreign file. Unknown archives never inherit this exception.
_REVIEWED_WINDOWS_RUNTIME_EXTRAS = {
    "6cd6e85c7a18a6d18bd16e0396bb920c8edadbdeda35b8cb021b8c4eb05a5d66": {
        "architecture": "arm64",
        "source": "https://github.com/ollama/ollama/releases/download/v0.40.21/ollama-windows-arm64.zip",
        "path": "lib/ollama/cuda_v13/vcruntime140_1.dll",
        "sha256": "f54b66a5729a9e74e3f4a79dabcd399418d341774d0e0c7c2e07b0f07901ca29",
        "foreign_architecture": "x64",
    },
    "5365065ba4c90299453726ad209fbe018afca1f135e120ba0b2a3461e11797b7": {
        "architecture": "arm64",
        "source": "https://github.com/ollama/ollama/releases/download/v0.40.22/ollama-windows-arm64.zip",
        "path": "lib/ollama/cuda_v13/vcruntime140_1.dll",
        "sha256": "a57c64b0dcd481155ea8ad7f45a369295a7a3bda121e417169ee05ba26df303d",
        "foreign_architecture": "x64",
    },
    # Upstream archive inspection 49968021062. Repeat all checks on the actual download.
    "274c63f91e61f598dd20fd5f406e2e7ffccc02359315f4148b95fa736f57effd": {
        "architecture": "arm64",
        "source": "https://github.com/ollama/ollama/releases/download/v0.40.23/ollama-windows-arm64.zip",
        "path": "lib/ollama/cuda_v13/vcruntime140_1.dll",
        "sha256": "6eb05d3990e95ce45f48e9e93651b064686c28d96a3fa1d3c466389994d3b9ce",
        "foreign_architecture": "x64",
    },
    # Inspection 49968021062, attempt 2. All 26 ARM64 images and the
    # single x64 image must be checked again on the installed download.
    "e10e01b07c6d50cd744e3e4c8d0cd9e03ffc0b5e4c3c0ef810d82c6f072b7e6e": {
        "architecture": "arm64",
        "source": "https://github.com/ollama/ollama/releases/download/v0.40.24/ollama-windows-arm64.zip",
        "path": "lib/ollama/cuda_v13/vcruntime140_1.dll",
        "sha256": "c49c161e65d46edfbe63eb04f77440f7fff0737bc0858365b2b4495f9ab4f6e1",
        "foreign_architecture": "x64",
    },
    # Official upstream inspection 49968021062, attempt 3: 26 native ARM64
    # PE images and one unreferenced x64 PE image. Recheck the real download.
    "52b7b14809a96b14f982600a73dac4d23b9d53bdda49ead6018ea0fdb8570d3a": {
        "architecture": "arm64",
        "source": "https://github.com/ollama/ollama/releases/download/v0.40.25/ollama-windows-arm64.zip",
        "path": "lib/ollama/cuda_v13/vcruntime140_1.dll",
        "sha256": "ab2c1fe3c8666c0a9aabd68a9f924164ad93fc3f0d9067e90d193c893bfd8dce",
        "foreign_architecture": "x64",
    },
}

# The official macOS archive intentionally carries x64 CPU plugins and two
# optional MLX variants. Keep every authenticated byte. Its ARM64 llama helper
# links GGML statically; the vendor dynamically selects a loadable MLX variant.
_REVIEWED_DARWIN_ARCHIVE = "f6eb3742fafa6ed9bfe337ddcb8047a4fc369bb75f4eb4097761624e19c012ac"
_DARWIN_LAYOUT_SOURCES = [
    "https://github.com/ollama/ollama/blob/v0.40.21/scripts/build_darwin.sh",
    "https://github.com/ollama/ollama/blob/v0.40.21/cmake/local.cmake",
    "https://github.com/ollama/ollama/blob/v0.40.21/mlx/dynamic.go",
]


def _prepare_windows_runtime(directory, records, archive_sha256, info=None, check_cancel=None):
    info = architecture_info() if info is None else info
    reviewed = _REVIEWED_WINDOWS_RUNTIME_EXTRAS.get(archive_sha256)
    result = {"removed_unused_foreign_files": []}
    if info.get("system") != "Windows" or not reviewed or info.get("native_arch") != reviewed["architecture"]:
        return result
    directory = Path(directory)
    target = directory.joinpath(*PurePosixPath(reviewed["path"]).parts)
    matches = [record for record in records if record["path"] == reviewed["path"]]
    if len(matches) != 1 or matches[0]["sha256"] != reviewed["sha256"]:
        raise LocalModelError("The reviewed upstream runtime extra does not match its exact file receipt.")
    with target.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if digest != reviewed["sha256"] or pe_architecture(target) != reviewed["foreign_architecture"]:
        raise LocalModelError("The reviewed upstream runtime extra has changed; nothing was removed.")
    checked = 0
    for record in records:
        if check_cancel:
            check_cancel()
        relative = PurePosixPath(record["path"])
        if relative.suffix.lower() not in {".exe", ".dll", ".pyd"}:
            continue
        try:
            imports = pe_imports(directory.joinpath(*relative.parts))
        except (ArchitectureError, OSError) as exc:
            raise LocalModelError("Cannot establish complete direct and delayed runtime imports: " + relative.as_posix()) from exc
        if relative.as_posix() != reviewed["path"] and target.name.lower() in imports:
            raise LocalModelError("The reviewed foreign runtime extra is still imported; nothing was removed.")
        checked += 1
    target.unlink()
    records.remove(matches[0])
    result["removed_unused_foreign_files"].append({
        **reviewed, "archive_sha256": archive_sha256, "native_import_tables_checked": checked,
        "reason": "Exact reviewed upstream extra with x64 PE header; no bundled executable or library references it through direct or delayed imports."
    })
    return result


def _validate_windows_runtime(directory, executable, records, info=None):
    info = architecture_info() if info is None else info
    if info.get("system") != "Windows":
        return {"validation": "not_a_windows_payload", "architecture": None}
    native = _native_windows_architecture(info)
    directory = Path(directory)
    checked, main_checked = 0, False
    for item in records:
        relative = _safe_zip_path(item["path"])
        if relative.as_posix() != executable and relative.suffix.lower() not in {".exe", ".dll", ".pyd"}:
            continue
        try:
            actual = pe_architecture(directory.joinpath(*relative.parts))
        except (ArchitectureError, OSError) as exc:
            raise LocalModelError("The runtime contains an invalid Windows executable or library: " + relative.as_posix()) from exc
        if actual != native:
            raise LocalModelError(f"Runtime component {relative.as_posix()} is {actual}, but this computer requires native {native}. Import the matching runtime; no emulated fallback was used.")
        checked += 1
        main_checked |= relative.as_posix() == executable
    if not checked or not main_checked:
        raise LocalModelError("The Windows runtime contains no checked native executable.")
    return {"validation": "native_PE_headers", "architecture": native,
            "native_files_checked": checked, "host_measurement": info.get("source", "unknown")}


def _validate_native_runtime(directory, executable, records, info=None, archive_sha256=None, *, environment=None):
    info = architecture_info() if info is None else info
    target = _native_runtime_platform(info)
    if info.get("system") == "Windows":
        return {**_validate_windows_runtime(directory, executable, records, info), "platform": target}
    native = target.split("-", 1)[1]
    expected_format = "ELF" if info.get("system") == "Linux" else "Mach-O"
    if expected_format == "ELF":
        from .platform_support import discover_platform, _loader_libc
        environment = discover_platform(info) if environment is None else environment
    population = []
    for record in records:
        relative = PurePosixPath(record["path"])
        candidate = (relative.as_posix() == executable or record.get("executable") is True
                     or relative.suffix.lower() in {".so", ".dylib", ".dll", ".exe", ".pyd"}
                     or ".so." in relative.name)
        if not candidate:
            continue
        try:
            component = Path(directory).joinpath(*relative.parts)
            if expected_format == "ELF":
                abi = elf_metadata(component)
                kind, architectures = "ELF", {abi["architecture"]}
            else:
                kind, architectures = binary_identity(component)
        except (ArchitectureError, OSError) as exc:
            raise LocalModelError("The runtime contains an invalid native executable or library: " + relative.as_posix()) from exc
        optional_vendor_asset = (expected_format == "Mach-O" and archive_sha256 == _REVIEWED_DARWIN_ARCHIVE
            and ((native == "arm64" and architectures == {"x64"} and len(relative.parts) == 1 and relative.suffix in {".so", ".dylib"})
                 or (native == "x64" and architectures == {"arm64"} and relative.parts[0] == "mlx_metal_v4" and relative.suffix == ".dylib")))
        if kind != expected_format or native not in architectures and not optional_vendor_asset:
            raise LocalModelError(f"Runtime component {relative.as_posix()} does not support native {target}; no emulated fallback was used.")
        observed = {"path": relative.as_posix(), "format": kind, "architectures": sorted(architectures),
                    "native_slice_available": native in architectures, "retained_optional_vendor_asset": optional_vendor_asset}
        if expected_format == "ELF":
            observed["elf_abi"] = abi
            loader = _loader_libc(abi["interpreter"])
            host_libc = (environment.get("libc") or {}).get("name", "unknown")
            if abi["interpreter"] and (loader == "unknown" or host_libc != loader):
                raise LocalModelError("The runtime ELF loader requires a different or unobserved libc family: " + relative.as_posix())
            host_abi = environment.get("executable_abi") or {}
            if native in {"arm32", "arm32be", "riscv32", "riscv64"}:
                if (host_abi.get("architecture") != native or abi["float_abi"] in {None, "unknown"}
                        or abi["float_abi"] != host_abi.get("float_abi")):
                    raise LocalModelError("The runtime floating-point ABI differs from, or cannot be established against, the running Linux userland: " + relative.as_posix())
            observed["loader_dependencies_executed"] = False
        population.append(observed)
    if not any(item["path"] == executable and item["native_slice_available"] for item in population):
        raise LocalModelError("The runtime has no checked native executable.")
    validation = {"validation": "native_executable_headers", "architecture": native, "platform": target,
            "native_files_checked": sum(item["native_slice_available"] for item in population),
            "image_files_checked": len(population), "files": population,
            "host_measurement": info.get("source", "unknown"), "execution_verified": False}
    if expected_format == "Mach-O":
        from .runtime_macho import validate_macho_dependencies
        try:
            validation["loader_validation"] = validate_macho_dependencies(directory, executable, population, native)
        except (ArchitectureError, OSError) as exc:
            raise LocalModelError(str(exc)) from exc
        if any(item["retained_optional_vendor_asset"] for item in population):
            validation.update(validation="authenticated_universal_vendor_layout", archive_sha256=archive_sha256,
                              upstream_layout_sources=_DARWIN_LAYOUT_SOURCES,
                              note="Foreign optional libraries remain exactly publisher-shipped. The native entrypoint and declared native loader references were checked; native inference acceptance is separate.")
    return validation


class _OperationLock:
    """Separate real writers from brief operation-status observers."""
    def __init__(self, path):
        from .intelligence.alia.lifecycle import FileLock
        self.owner = FileLock(path.with_name("operation-owner.lock"))
        self.operation = FileLock(path, timeout=10)

    @property
    def released(self):
        return self.owner.released and self.operation.released

    def acquire(self):
        self.owner.acquire()
        try:
            self.operation.acquire()
        except BaseException as error:
            try:
                self.close()
            except BaseException as cleanup_error:
                error.add_note("Operation admission cleanup also failed: " + type(cleanup_error).__name__)
            raise
        return self

    def close(self):
        error = None
        try:
            self.owner.close()
        except BaseException as exc:
            error = exc
        # Keep the observed operation guard if writer ownership is uncertain.
        # A foreign reader must not report completion while admission is held.
        if self.owner.released:
            try:
                self.operation.close()
            except BaseException as exc:
                if error is None:
                    error = exc
        if error is not None:
            raise error

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *args):
        self.close()


class LocalModelManager:
    """One managed runtime, isolated model storage, and a durable provisioning job.

    Long operations run in one owned daemon thread and expose progress through status.
    Reopening marks an interrupted job as interrupted; it never invents success.
    A process is stopped only when its Popen handle belongs to this manager.
    """
    def __init__(self, data_dir, settings_getter, emit=None, settings_saver=None, *, release_metadata_token=None, ownership_factory=None):
        # Optional ephemeral credential for CI's shared-IP public API quota.
        # Never read from app settings/environment or attach it to any archive,
        # model, loopback request, redirect, registry or progress receipt.
        if release_metadata_token is not None and (not isinstance(release_metadata_token, str)
                or not re.fullmatch(r"[!-~]{1,4096}", release_metadata_token)):
            raise LocalModelError("Release metadata authentication requires a valid single-line token.")
        self._release_metadata_token = release_metadata_token
        self.directory = Path(data_dir).resolve() / "local-models"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "registry.json"
        self.job_lock_path = self.directory / "operation.lock"
        self.cancel_path = self.directory / "cancel.json"
        self.settings_getter, self.settings_saver = settings_getter, settings_saver
        self.ownership_factory, self._ownership, self._job_lock = ownership_factory, None, None
        self.emit = emit or (lambda value: None)
        self.lock = threading.RLock()
        self.cancelled = threading.Event()
        self.thread = None
        self._active_operation = None
        self._completion_error_type = None
        self._completion_error_job_id = None
        self.process = None
        self.runtime_log = None
        self.closed = False
        self._starting = False
        self._audit_cancel = None
        self._startup_deadline = None
        self.state = {"version": 1, "endpoint": "http://127.0.0.1:11435", "runtime": None, "imports": [], "job": None,
                      "startup_timeout_seconds": DEFAULT_STARTUP_TIMEOUT_SECONDS}
        if self.path.exists():
            previous = json.loads(self.path.read_text(encoding="utf-8"))
            if previous.get("version") != 1:
                raise LocalModelError("This local-model registry belongs to an unsupported version.")
            self.state.update(previous)
        self._validate_endpoint(self.state["endpoint"])
        _startup_timeout(self.state["startup_timeout_seconds"])
        self._recover_interrupted_job()

    @property
    def is_busy(self):
        with self.lock:
            return self._starting or self._active_operation is not None

    def _save(self):
        atomic_json(self.path, self.state)

    def _operation_lock(self):
        from .intelligence.alia.lifecycle import OwnershipBusy
        try:
            return _OperationLock(self.job_lock_path).acquire()
        except OwnershipBusy:
            raise LocalModelError("Another application process owns the local-model operation.") from None

    def _operation_observer(self):
        from .intelligence.alia.lifecycle import FileLock
        return FileLock(self.job_lock_path)

    def _operation_pending(self):
        from .intelligence.alia.lifecycle import OwnershipBusy
        try:
            with self._operation_observer():
                return False
        except OwnershipBusy:
            return True

    def _recover_interrupted_job(self):
        from .intelligence.alia.lifecycle import OwnershipBusy
        # A persisted 'running' flag is not proof of a live worker. Conversely,
        # reopening the desktop must not interrupt an independent live owner.
        if self.is_busy or self._job_lock is not None or (self.state.get("job") or {}).get("state") != "running":
            return
        try:
            owner = self._operation_observer().acquire()
        except OwnershipBusy:
            return
        with owner:
            if self.path.exists():
                previous = json.loads(self.path.read_text(encoding="utf-8"))
                if previous.get("version") != 1:
                    raise LocalModelError("This local-model registry belongs to an unsupported version.")
                self.state.update(previous)
            if (self.state.get("job") or {}).get("state") == "running":
                self.state["job"].update(state="interrupted", error="The application stopped before this operation completed. Retry the selected operation.", finished_at=_now())
                self._save()

    def _reload(self):
        if not self.is_busy and self.path.exists():
            previous = json.loads(self.path.read_text(encoding="utf-8"))
            if previous.get("version") != 1:
                raise LocalModelError("This local-model registry belongs to an unsupported version.")
            self._validate_endpoint(previous["endpoint"])
            _startup_timeout(previous.get("startup_timeout_seconds", DEFAULT_STARTUP_TIMEOUT_SECONDS))
            self.state.update(previous)
            self._recover_interrupted_job()

    @staticmethod
    def _validate_endpoint(endpoint):
        parsed = urlparse(endpoint)
        try:
            address = ipaddress.ip_address(parsed.hostname or "")
            port = parsed.port
        except ValueError as exc:
            raise LocalModelError("Managed inference requires a numeric loopback address and port.") from exc
        if not address.is_loopback or parsed.scheme != "http" or not port or parsed.path not in {"", "/"} or parsed.query or parsed.fragment or parsed.username or parsed.password:
            raise LocalModelError("Managed inference requires an HTTP loopback endpoint with a port and no path or credentials.")
        return parsed

    def configure_endpoint(self, endpoint):
        self._validate_endpoint(endpoint)
        with self.lock:
            if self.process and self.process.poll() is None:
                raise LocalModelError("Stop the managed runtime before changing its endpoint.")
            self.state["endpoint"] = endpoint.rstrip("/")
            self._save()
        return self.state["endpoint"]

    def _configure_runtime(self, params):
        endpoint = params.get("endpoint", self.state["endpoint"])
        self._validate_endpoint(endpoint)
        timeout = _startup_timeout(params.get("startup_timeout_seconds", self.state["startup_timeout_seconds"]))
        with self.lock:
            if self.process and self.process.poll() is None and endpoint.rstrip("/") != self.state["endpoint"]:
                raise LocalModelError("Stop the managed runtime before changing its endpoint.")
            self.state.update(endpoint=endpoint.rstrip("/"), startup_timeout_seconds=timeout)
            self._save()
        return {"endpoint": self.state["endpoint"], "startup_timeout_seconds": timeout}

    def _startup_budget(self, remaining=None):
        budget = _startup_timeout(self.state["startup_timeout_seconds"])
        if remaining is not None:
            if (isinstance(remaining, bool) or not isinstance(remaining, (int, float)) or
                    remaining <= 0 or isinstance(remaining, float) and not math.isfinite(remaining)):
                raise LocalModelError("Local inference startup has no valid remaining time budget.")
            budget = min(budget, remaining)
        return budget

    def _check_cancel(self):
        if self.cancelled.is_set() or self.closed or (self._audit_cancel is not None and self._audit_cancel.is_set()):
            raise ProvisioningCancelled("Local-model operation cancelled.")
        if self._job_lock is not None and self.cancel_path.exists():
            try:
                request = json.loads(self.cancel_path.read_text(encoding="utf-8")) if self.cancel_path.stat().st_size <= 4096 else {}
            except (OSError, ValueError):
                request = {}
            if request.get("job_id") == (self.state.get("job") or {}).get("id"):
                raise ProvisioningCancelled("Local-model operation cancelled.")
        if self._startup_deadline is not None and time.monotonic() >= self._startup_deadline:
            raise LocalModelError("Local inference startup exceeded its time budget.")

    def _progress(self, message, **details):
        with self.lock:
            job = self.state.get("job")
            if job and job["state"] == "running":
                job["progress"] = {"message": message, **details}
                # The durable checkpoint contains only management metadata, no prompts.
                self._save()
                self.emit({"event": "models.local.progress", "data": copy.deepcopy(job)})

    def _hash_file(self, path):
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                self._check_cancel()
                digest.update(block)
        return digest.hexdigest()

    def _online(self):
        if self.settings_getter().get("network_mode", "offline") != "online":
            raise LocalModelError("Online mode is required to download runtimes or models. Offline mode supports importing local files.")

    def _http(self, method, suffix, *, body=None, content=None, headers=None, stream=False, timeout=30, cancellable=True):
        """Fixed local endpoint, no redirects and no ambient proxy credentials."""
        if cancellable:
            self._check_cancel()
            if self._startup_deadline is not None:
                timeout = max(.01, min(timeout, self._startup_deadline - time.monotonic()))
        url = self.state["endpoint"] + suffix
        check_endpoint(url, self.settings_getter(), ai=False)
        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=min(3, timeout)), trust_env=False, follow_redirects=False) as client:
                with client.stream(method, url, json=body, content=content, headers=headers) as response:
                    if method == "HEAD" and response.status_code in {200, 404}:
                        return {"exists": response.status_code == 200}
                    if response.status_code >= 300:
                        raise LocalModelError(f"Local model server returned HTTP {response.status_code}.")
                    if stream:
                        last = None
                        for line in response.iter_lines():
                            self._check_cancel()
                            if not line:
                                continue
                            if len(line) > 1024 * 1024:
                                raise LocalModelError("The local model progress response is too large.")
                            last = json.loads(line)
                            if not isinstance(last, dict):
                                raise LocalModelError("The local model server returned invalid progress data.")
                            if last.get("error"):
                                raise LocalModelError("Local model provisioning failed: " + str(last["error"])[:500])
                            self._progress(str(last.get("status", "Working"))[:200], completed=last.get("completed"), total=last.get("total"))
                        if not last or last.get("status") != "success":
                            raise LocalModelError("The local model server did not confirm successful completion.")
                        return last
                    parts, total = [], 0
                    for block in response.iter_bytes():
                        if cancellable:
                            self._check_cancel()
                        total += len(block)
                        if total > 8 * 1024 * 1024:
                            raise LocalModelError("The local model response is too large.")
                        parts.append(block)
                    data = json.loads(b"".join(parts)) if total else {}
                    if not isinstance(data, dict):
                        raise LocalModelError("The local model server returned a non-object response.")
                    if data.get("error"):
                        raise LocalModelError("Local model server error: " + str(data["error"])[:500])
                    return data
        except (httpx.HTTPError, OSError, ValueError) as exc:
            if isinstance(exc, LocalModelError):
                raise
            raise LocalModelError("The local model server is unavailable or returned invalid data. Start the runtime and retry.") from exc

    def status(self, *, probe=True):
        with self.lock:
            self._reload()
            result = copy.deepcopy(self.state)
            job = result.get("job")
            if job and job.get("id") == self._completion_error_job_id and self._completion_error_type:
                job.update(cleanup_error_type=self._completion_error_type,
                           cleanup_error="Local-model ownership cleanup reported an error. Recheck the operation status before continuing.")
            if job and job.get("state") != "running" and (self.is_busy or self._operation_pending()):
                # The durable outcome is written under operation ownership.
                # Its public completion waits for every owned guard to close,
                # including when this is a different attached manager.
                job["state"] = "running"
                for key in ("result", "error", "error_type", "finished_at"):
                    job.pop(key, None)
                job["progress"] = {**job.get("progress", {}), "message": "Finishing local-model operation", "completion_pending": True}
                if job.get("cleanup_error_type"):
                    job["progress"].update(message="Local-model ownership release is uncertain. Restart the application before another operation.",
                                           cleanup_error_type=job["cleanup_error_type"])
            result["managed_running"] = bool(self.process and self.process.poll() is None)
        host = architecture_info()
        result["host_architecture"] = host
        try:
            result["recommended_runtime_platform"] = _native_runtime_platform(host)
            result["recommended_runtime_architecture"] = host["native_arch"]
        except LocalModelError:
            result["recommended_runtime_platform"] = result["recommended_runtime_architecture"] = None
        result["reachable"], result["models"] = False, []
        if probe and not self.closed:
            try:
                result["server_version"] = self._http("GET", "/api/version", timeout=2, cancellable=False).get("version", "unknown")
                result["models"] = self._http("GET", "/api/tags", timeout=2, cancellable=False).get("models", [])
                result["reachable"] = True
            except (LocalModelError, ConfigurationError):
                pass
        return result

    def recommendations(self):
        from .hardware import discover_hardware, recommend_local_models
        hardware = discover_hardware(self.directory)
        models, running, errors = [], [], []
        try:
            models = self._http("GET", "/api/tags", timeout=5, cancellable=False).get("models")
            if not isinstance(models, list):
                raise LocalModelError("The local server did not return a model catalogue.")
            models = [{**item, "installed": True} if isinstance(item, dict) else item for item in models]
        except (LocalModelError, ConfigurationError) as exc:
            models = []
            errors.append(str(exc))
        try:
            running = self._http("GET", "/api/ps", timeout=5, cancellable=False).get("models")
            if not isinstance(running, list):
                raise LocalModelError("The local server did not return loaded-model metadata.")
        except (LocalModelError, ConfigurationError) as exc:
            running = []
            errors.append(str(exc))
        result = recommend_local_models(models, hardware, running_models=running)
        result.update(source="configured loopback Ollama /api/tags and /api/ps", endpoint=self.state["endpoint"], errors=errors)
        if errors:
            result["complete"] = False
        return result

    def _download(self, url, path, expected, max_bytes=4 * 1024**3):
        self._online()
        expected = _digest(expected, required=True)
        settings = self.settings_getter()
        digest, total = hashlib.sha256(), 0
        with httpx.Client(timeout=httpx.Timeout(30, connect=10), trust_env=False, follow_redirects=False) as client:
            for _ in range(6):
                self._check_cancel()
                check_endpoint(url, settings, ai=False)
                with client.stream("GET", url, headers={"Accept": "application/octet-stream", "User-Agent": "GetItTaxed-local-models"}) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        target = urljoin(url, response.headers.get("location", ""))
                        if urlparse(target).scheme != "https" and urlparse(url).scheme == "https":
                            raise LocalModelError("Runtime download refused an insecure redirect.")
                        if target == url:
                            raise LocalModelError("Runtime download returned an invalid redirect.")
                        url = target
                        continue
                    if response.status_code != 200:
                        raise LocalModelError(f"Runtime download returned HTTP {response.status_code}.")
                    length = int(response.headers.get("content-length", "0"))
                    if length > max_bytes:
                        raise LocalModelError("The runtime archive exceeds the download size limit.")
                    if shutil.disk_usage(path.parent).free < max(length, 256 * 1024**2):
                        raise LocalModelError("There is insufficient free disk space for the runtime download.")
                    last_notice = 0
                    with path.open("xb") as handle:
                        for block in response.iter_bytes(1024 * 1024):
                            self._check_cancel()
                            total += len(block)
                            if total > max_bytes:
                                raise LocalModelError("The runtime archive exceeds the download size limit.")
                            digest.update(block)
                            handle.write(block)
                            if time.monotonic() - last_notice > .25:
                                self._progress("Downloading inference runtime", completed=total, total=length or None)
                                last_notice = time.monotonic()
                    if digest.hexdigest() != expected:
                        raise LocalModelError("Runtime SHA-256 does not match the publisher checksum; nothing was installed.")
                    return
            raise LocalModelError("Runtime download exceeded the redirect limit.")

    def _install_archive(self, path, expected=None, origin="user import"):
        self._check_cancel()
        path = Path(path).resolve()
        if not path.is_file():
            raise LocalModelError("Select a standalone Ollama runtime ZIP or TAR archive.")
        expected = _digest(expected)
        self._progress("Creating and verifying the owned runtime archive snapshot")
        # A user-selected path may be replaced or edited while it is being
        # imported. Hash the bytes copied to an owned temporary handle, then
        # extract from that same handle; never reopen the external path after
        # checking its digest. TemporaryFile is private and unlinked/deleted on
        # close, so a later pathname replacement cannot swap the admitted archive.
        with tempfile.TemporaryFile(mode="w+b", prefix="runtime-snapshot-", dir=self.directory) as snapshot:
            checksum, size = hashlib.sha256(), 0
            with path.open("rb") as source:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    self._check_cancel()
                    size += len(block)
                    if size > 16 * 1024**3:
                        raise LocalModelError("Runtime archive exceeds the 16 GiB import size limit.")
                    if shutil.disk_usage(self.directory).free < len(block) + 64 * 1024**2:
                        raise LocalModelError("There is insufficient disk space to snapshot this runtime safely.")
                    snapshot.write(block)
                    checksum.update(block)
            digest = checksum.hexdigest()
            if expected and digest != expected:
                raise LocalModelError("Runtime SHA-256 does not match the publisher checksum; nothing was installed.")
            snapshot.seek(0)
            return self._install_snapshot(snapshot, digest, expected, origin)

    def _install_snapshot(self, snapshot, digest, expected, origin):
        with self.lock:
            if self.process and self.process.poll() is None:
                raise LocalModelError("Stop the managed runtime before replacing it.")
        runtime_root = self.directory / "runtimes"
        runtime_root.mkdir(exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=runtime_root))
        try:
            try:
                self._progress("Extracting the verified runtime archive")
                receipt = extract_runtime(snapshot, staging, _safe_zip_path, self._check_cancel)
            except RuntimeArchiveError as exc:
                raise LocalModelError(str(exc)) from exc
            host = architecture_info()
            executable_name = "ollama.exe" if host.get("system") == "Windows" else "ollama"
            executables = [item["path"] for item in receipt if PurePosixPath(item["path"]).name == executable_name]
            if len(executables) != 1:
                raise LocalModelError(f"The archive must contain exactly one {executable_name} runtime.")
            self._progress("Checking native runtime files and loader dependencies")
            preparation = _prepare_windows_runtime(staging, receipt, digest, host, self._check_cancel)
            architecture = _validate_native_runtime(staging, executables[0], receipt, host, digest)
            destination = runtime_root / (digest[:16] + "-" + uuid.uuid4().hex[:8])
            os.replace(staging, destination)
            runtime = {"kind": "ollama", "directory": str(destination), "executable": executables[0],
                       "archive_sha256": digest, "publisher_checksum_supplied": bool(expected),
                       "origin": origin, "installed_at": _now(), "files": receipt,
                       "architecture": architecture["architecture"], "platform": architecture["platform"], "architecture_validation": architecture,
                       "preparation": preparation}
            with self.lock:
                # Keep the publisher proof across a verified, byte-identical
                # reinstall. Otherwise the next approved repair loses its URL
                # and requires a redundant online installation. Always use
                # the newly measured files, platform and extraction results.
                prior = self.state.get("runtime") or {}
                if (expected == digest == prior.get("archive_sha256")
                        and prior.get("origin") == "official Ollama release"
                        and prior.get("publisher_checksum_supplied") is True
                        and prior.get("platform") == runtime["platform"]
                        and str(prior.get("archive_url", "")).startswith(
                            "https://github.com/ollama/ollama/releases/download/")):
                    for key in ("origin", "archive_url", "release_tag", "release_lookup"):
                        if key in prior:
                            runtime[key] = copy.deepcopy(prior[key])
                self.state["runtime"] = runtime
                self._save()
            return {"runtime": runtime}
        finally:
            if staging.exists():
                shutil.rmtree(staging)

    def _download_runtime(self, params):
        self._online()
        with tempfile.TemporaryDirectory(prefix="download-", dir=self.directory) as temporary:
            path = Path(temporary) / "runtime.archive"
            self._download(params["url"], path, params.get("sha256"))
            return self._install_archive(path, params["sha256"], origin="checksum-verified download")

    def _official_runtime(self, params):
        self._online()
        host = architecture_info()
        _native_runtime_platform(host)
        if host.get("system") == "Darwin":
            version = platform.mac_ver()[0]
            if not version or not version.split(".")[0].isdigit() or int(version.split(".")[0]) < 14:
                raise LocalModelError("The current official macOS Ollama runtime requires macOS 14 or newer. Import a verified compatible standalone version or configure another local endpoint.")
        release, lookup = self._official_catalog()
        asset = _official_runtime_asset(release, host)
        # Selection is public provenance, not proof of installation. Preserve
        # only these fields before admission so a rejected archive is traceable
        # without retaining response bodies, headers or the metadata token.
        selection = {"release_tag": str(release.get("tag_name", ""))[:200],
                     "archive_url": asset["url"], "archive_sha256": asset["sha256"],
                     "architecture": asset["architecture"], "platform": asset["platform"]}
        selected = next(item for item in release["assets"] if isinstance(item, dict)
                        and item.get("name") == asset["url"].rsplit("/", 1)[-1])
        for key, value in (("release_id", release.get("id")), ("asset_id", selected.get("id"))):
            if type(value) is int and value > 0:
                selection[key] = value
        with self.lock:
            job = self.state.get("job")
            if job and job.get("state") == "running":
                job["runtime_selection"] = selection
                self._save()
        result = self._download_runtime(asset)
        with self.lock:
            self.state["runtime"].update(origin="official Ollama release", archive_url=asset["url"],
                                         release_tag=str(release.get("tag_name", ""))[:200], release_lookup=lookup)
            self._save()
            result["runtime"] = copy.deepcopy(self.state["runtime"])
        return result

    def _official_catalog(self):
        """Bounded, cancellable public release lookup with no alternate trust source."""
        started = time.monotonic()
        deadline = started + _CATALOG_SECONDS
        attempts = []
        for attempt in range(1, _CATALOG_ATTEMPTS + 1):
            self._check_cancel()
            self._online()
            check_endpoint(_OFFICIAL_RELEASE_URL, self.settings_getter(), ai=False)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LocalModelError("The official runtime release lookup reached its 90-second limit; no archive was installed.")
            record = {"attempt": attempt}
            attempts.append(record)
            self._progress("Checking official runtime release metadata", release_lookup_attempts=copy.deepcopy(attempts))
            timeout = min(30, remaining)
            delay = None
            headers = {"Accept": "application/vnd.github+json", "User-Agent": "GetItTaxed-local-models"}
            if self._release_metadata_token:
                if _OFFICIAL_RELEASE_URL != "https://api.github.com/repos/ollama/ollama/releases/latest":
                    raise LocalModelError("Release metadata authentication refuses a different origin or request path.")
                headers["Authorization"] = "Bearer " + self._release_metadata_token
            try:
                with httpx.Client(timeout=httpx.Timeout(timeout, connect=min(10, timeout)), trust_env=False, follow_redirects=False) as client:
                    with client.stream("GET", _OFFICIAL_RELEASE_URL, headers=headers) as response:
                        record["http_status"] = response.status_code
                        self._progress("Official runtime release response received", release_lookup_attempts=copy.deepcopy(attempts))
                        length = response.headers.get("content-length")
                        if length is not None and (not re.fullmatch(r"\d{1,20}", length) or int(length) > _CATALOG_BYTES):
                            record["outcome"] = "invalid_or_excessive_declared_size"
                            self._progress("Official release metadata size was rejected", release_lookup_attempts=copy.deepcopy(attempts))
                            raise LocalModelError(f"Official runtime release HTTP {response.status_code} declared invalid metadata size or exceeded the 4 MiB limit; no archive was installed.")
                        parts, total = [], 0
                        # Do not request chunk aggregation: a slowly delivered
                        # small response must expose each transport chunk to
                        # cancellation/deadline checks before reaching 64 KiB.
                        for block in response.iter_bytes():
                            self._check_cancel()
                            if time.monotonic() >= deadline:
                                raise LocalModelError("The official runtime metadata read exceeded its 90-second budget.")
                            total += len(block)
                            if total > _CATALOG_BYTES:
                                record.update(outcome="body_limit", received_bytes=total)
                                self._progress("Official release metadata body was rejected", release_lookup_attempts=copy.deepcopy(attempts))
                                raise LocalModelError(f"Official runtime release HTTP {response.status_code} exceeded the 4 MiB metadata limit; no archive was installed.")
                            parts.append(block)
                        body = b"".join(parts)
                        record["received_bytes"] = total
                        if response.status_code == 200:
                            try:
                                release = json.loads(body)
                                if not isinstance(release, dict):
                                    raise ValueError()
                            except (ValueError, UnicodeError) as exc:
                                record["outcome"] = "invalid_json_object"
                                self._progress("Official release metadata was invalid", release_lookup_attempts=copy.deepcopy(attempts))
                                raise LocalModelError("Official runtime release HTTP 200 returned invalid JSON metadata; no archive was installed.") from exc
                            record["outcome"] = "accepted"
                            self._progress("Official runtime release metadata checked", release_lookup_attempts=copy.deepcopy(attempts))
                            return release, {"url": _OFFICIAL_RELEASE_URL, "attempts": attempts,
                                             "authentication": "explicit scoped metadata token" if self._release_metadata_token else "anonymous",
                                             "fetched_at": _now(), "elapsed_seconds": round(time.monotonic() - started, 3)}
                        record["outcome"] = "http_error"
                        delay = _catalog_retry_delay(response.status_code, response.headers, body, attempt)
                        failure = f"The official runtime release returned HTTP {response.status_code} on attempt {attempt}; no archive was installed."
            except httpx.TransportError as exc:
                # Do not place URLs, response bodies, headers or proxy/credential
                # values in durable progress. The error class is sufficient.
                record.update(outcome="transport_error", error_type=type(exc).__name__)
                delay = 2 ** (attempt - 1)
                failure = f"The official runtime release lookup failed with {type(exc).__name__} on attempt {attempt}; no archive was installed."
            if delay is not None:
                record["retry_after_seconds"] = delay
            self._progress("Official runtime release lookup did not complete", release_lookup_attempts=copy.deepcopy(attempts))
            if delay is None or attempt == _CATALOG_ATTEMPTS:
                raise LocalModelError(failure)
            if delay + 1 >= deadline - time.monotonic():
                raise LocalModelError(failure + " The required retry delay exceeds this operation's time budget; retry later.")
            self._progress("Waiting before retrying official release metadata", retry_seconds=delay,
                           release_lookup_attempts=copy.deepcopy(attempts))
            # The event wait returns promptly on cancellation. Online mode and
            # endpoint policy are checked again before the next network call.
            if self.cancelled.wait(delay):
                self._check_cancel()
        raise LocalModelError("The official runtime release lookup exhausted its request budget.")

    def _start(self, params):
        started = time.monotonic()
        if "endpoint" in params or "startup_timeout_seconds" in params:
            self._configure_runtime(params)
        proposed_deadline = started + self._startup_budget(params.get("deadline_seconds"))
        self._startup_deadline = min(self._startup_deadline, proposed_deadline) if self._startup_deadline is not None else proposed_deadline
        measurements = {"startup_budget_seconds": round(self._startup_deadline - started, 3),
                        "configured_startup_timeout_seconds": self.state["startup_timeout_seconds"]}
        def progress(phase, message, **details):
            measurements.update(details)
            self._progress(message, startup_phase=phase,
                           startup_elapsed_seconds=round(time.monotonic() - started, 3), **measurements)
        with self.lock:
            if self.process and self.process.poll() is None:
                return self.status()
            runtime = copy.deepcopy(self.state.get("runtime"))
        if not runtime:
            raise LocalModelError("Install or import an inference runtime first.")
        directory = Path(runtime["directory"]).resolve()
        if not directory.is_relative_to((self.directory / "runtimes").resolve()):
            raise LocalModelError("The runtime registry points outside managed storage.")
        progress("integrity", "Checking installed runtime integrity", runtime_files_expected=len(runtime["files"]))
        for item in runtime["files"]:
            path = directory.joinpath(*_safe_zip_path(item["path"]).parts)
            if path.is_symlink() or not path.resolve().is_relative_to(directory) or not path.is_file() or self._hash_file(path) != item["sha256"]:
                raise LocalModelError("Installed runtime integrity check failed; import or install it again.")
        executable = _safe_zip_path(runtime["executable"])
        if executable.as_posix() not in {item["path"] for item in runtime["files"]}:
            raise LocalModelError("The runtime executable is absent from its integrity receipt.")
        progress("native_validation", "Checking installed native runtime compatibility",
                 integrity_completed_seconds=round(time.monotonic() - started, 3), runtime_files_verified=len(runtime["files"]))
        host = architecture_info()
        architecture = _validate_native_runtime(directory, executable.as_posix(), runtime["files"], host, runtime.get("archive_sha256"))
        with self.lock:
            self.state["runtime"]["architecture"] = architecture["architecture"]
            self.state["runtime"]["platform"] = architecture["platform"]
            self.state["runtime"]["architecture_validation"] = architecture
            self._save()
        parsed = self._validate_endpoint(self.state["endpoint"])
        with socket.socket(socket.AF_INET6 if ":" in parsed.hostname else socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(.5)
            if probe.connect_ex((parsed.hostname, parsed.port)) == 0:
                raise LocalModelError("The managed model port is already in use. Choose another loopback port or stop that server.")
        environment = os.environ.copy()
        # Never pass cloud credentials or proxy settings to the managed inference child.
        for key in list(environment):
            if any(word in key.upper() for word in ("TOKEN", "API_KEY", "SECRET", "PASSWORD", "PROXY")) or key in {"LD_PRELOAD", "DYLD_INSERT_LIBRARIES"}:
                environment.pop(key, None)
        model_dir = self.directory / "models"
        model_dir.mkdir(exist_ok=True)
        environment.update(OLLAMA_HOST=parsed.netloc, OLLAMA_MODELS=str(model_dir), OLLAMA_NO_CLOUD="1",
                           OLLAMA_ORIGINS="", OLLAMA_DEBUG="0")
        command = [str(directory / runtime["executable"]), "serve"]
        if host.get("system") == "Darwin":
            # A universal executable launched by a translated parent can inherit
            # its architecture preference. Request the measured native slice.
            command = ["/usr/bin/arch", "-arm64" if host["native_arch"] == "arm64" else "-x86_64", *command]
        progress("launching", "Launching the authenticated local inference runtime",
                 native_validation_completed_seconds=round(time.monotonic() - started, 3))
        try:
            self.runtime_log = (self.directory / "runtime.log").open("wb")
            self.process = subprocess.Popen(command, cwd=directory,
                env=environment, stdin=subprocess.DEVNULL, stdout=self.runtime_log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0, start_new_session=os.name != "nt")
        except OSError as exc:
            if self.runtime_log:
                self.runtime_log.close()
            self.runtime_log = None
            raise LocalModelError("The imported runtime could not start on this computer.") from exc
        deadline = self._startup_deadline
        attempts, last_notice = 0, 0.0
        try:
            progress("readiness", "Waiting for the local runtime health response",
                     process_launched_seconds=round(time.monotonic() - started, 3), readiness_attempts=attempts,
                     process_exit_code=self.process.poll())
            while time.monotonic() < deadline:
                self._check_cancel()
                if self.process.poll() is not None:
                    raise LocalModelError("The inference runtime exited before becoming ready. Check runtime compatibility and available memory.")
                try:
                    attempts += 1
                    self._http("GET", "/api/version", timeout=1)
                except LocalModelError as exc:
                    # Preserve bounded classifications, never response bodies,
                    # prompts, endpoints with credentials or exception payloads.
                    readiness_error = {"error_type": type(exc).__name__}
                    if exc.__cause__ is not None:
                        readiness_error["cause_type"] = type(exc.__cause__).__name__
                    status = re.fullmatch(r"Local model server returned HTTP (\d{3})\.", str(exc))
                    if status:
                        readiness_error["http_status"] = int(status.group(1))
                    measurements.update(last_readiness_error=readiness_error, readiness_attempts=attempts)
                    if attempts == 1 or time.monotonic() - last_notice >= 1:
                        progress("readiness", "Waiting for the local runtime health response", process_exit_code=self.process.poll())
                        last_notice = time.monotonic()
                    self.cancelled.wait(.1)
                else:
                    progress("ready", "Local inference runtime ready", readiness_attempts=attempts,
                             process_exit_code=self.process.poll(), startup_outcome="ready")
                    return {"endpoint": self.state["endpoint"], "managed_running": True}
            raise LocalModelError(f"The inference runtime did not become ready within its {measurements['startup_budget_seconds']:g}-second startup budget.")
        except Exception as exc:
            try:
                progress("readiness", "Local inference runtime startup did not complete", readiness_attempts=attempts,
                         process_exit_code=self.process.poll(), startup_outcome="failed", startup_error_type=type(exc).__name__)
            except Exception:
                # A diagnostic write/emit failure must not mask the original
                # startup error or prevent termination of our actual child.
                pass
            self.stop()
            raise

    def stop(self):
        process = self.process
        if process and process.poll() is None:
            if os.name == "nt":
                system_root = os.environ.get("SystemRoot", r"C:\Windows")
                subprocess.run([str(Path(system_root) / "System32" / "taskkill.exe"), "/PID", str(process.pid), "/T", "/F"],
                               capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if os.name != "nt":
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.kill()
                process.wait(timeout=5)
        self.process = None
        if self.runtime_log:
            self.runtime_log.close()
            self.runtime_log = None
        return self.status(probe=False)

    def ensure_for_settings(self, settings, *, cancel=None, deadline_seconds=None):
        """Parent-process startup before an audit, so the killable worker never owns inference."""
        role_ids = set(settings.get("roles", {}).values())
        profiles = [p for p in settings.get("profiles", []) if p.get("id") in role_ids and p.get("managed_local")]
        if not profiles:
            return {"required": False}
        if any(p.get("base_url", "").rstrip("/") != self.state["endpoint"] or p.get("protocol") != "ollama" for p in profiles):
            raise LocalModelError("A managed local profile no longer matches the managed inference endpoint.")
        with self.lock:
            if self.is_busy:
                raise LocalModelError("Finish local model provisioning before starting an audit.")
            budget = self._startup_budget(deadline_seconds)
            self._starting = True
            self._audit_cancel = cancel
            self._startup_deadline = time.monotonic() + budget
            self.cancelled.clear()
        try:
            if not self.process or self.process.poll() is not None:
                self._start({"deadline_seconds": deadline_seconds})
            models = self._http("GET", "/api/tags").get("models", [])
            names = {_model_identity(m.get("name")) for m in models}
            if any(_model_identity(p.get("model")) not in names for p in profiles):
                raise LocalModelError("A configured local model is no longer installed. Import or download it again.")
            return {"required": True, "ready": True, "endpoint": self.state["endpoint"]}
        finally:
            with self.lock:
                self._starting = False
                self._audit_cancel = None
                self._startup_deadline = None

    def _import_model(self, params):
        model = _model_name(params.get("model"))
        paths = params.get("paths") or [params.get("path")]
        if not isinstance(paths, list) or not paths or any(not p for p in paths):
            raise LocalModelError("Select one GGUF model or every shard of a split GGUF model.")
        files, records = {}, []
        for value in paths:
            self._check_cancel()
            path = Path(value).resolve()
            if not path.is_file() or path.suffix.lower() != ".gguf":
                raise LocalModelError("Local model import requires GGUF files.")
            with path.open("rb") as source:
                header = source.read(24)
            if len(header) < 24 or header[:4] != b"GGUF" or struct.unpack("<I", header[4:8])[0] not in {2, 3}:
                raise LocalModelError("The selected file is not a supported GGUF model container.")
            if path.name in files:
                raise LocalModelError("Split model files must have distinct filenames.")
            digest = self._hash_file(path)
            files[path.name] = "sha256:" + digest
            records.append({"name": path.name, "sha256": digest, "bytes": path.stat().st_size})
        # Validate all inputs before beginning the first upload.
        for value, record in zip(paths, records):
            suffix = "/api/blobs/sha256:" + record["sha256"]
            if not self._http("HEAD", suffix)["exists"]:
                self._progress("Importing local model", file=record["name"], total=record["bytes"])
                with Path(value).resolve().open("rb") as source:
                    def blocks():
                        for block in iter(lambda: source.read(1024 * 1024), b""):
                            self._check_cancel()
                            yield block
                    self._http("POST", suffix, content=blocks(), headers={"Content-Type": "application/octet-stream", "Content-Length": str(record["bytes"])}, timeout=120)
        self._http("POST", "/api/create", body={"model": model, "files": files, "stream": True}, stream=True, timeout=120)
        names = {m.get("name") for m in self._http("GET", "/api/tags").get("models", [])}
        if model not in names and model + ":latest" not in names:
            raise LocalModelError("The model server reported success but the imported model is not installed.")
        receipt = {"model": model, "method": "gguf_import", "files": records, "installed_at": _now()}
        with self.lock:
            self.state["imports"] = [r for r in self.state["imports"] if r["model"] != model] + [receipt]
            self._save()
        return receipt

    def _pull(self, params):
        self._online()
        model = _model_name(params.get("model"))
        self._http("POST", "/api/pull", body={"model": model, "stream": True}, stream=True, timeout=60)
        models = self._http("GET", "/api/tags").get("models", [])
        matching = [m for m in models if m.get("name") in {model, model + ":latest"}]
        if not matching:
            raise LocalModelError("The model download did not appear in the installed model inventory.")
        receipt = {"model": matching[0]["name"], "method": "ollama_pull", "digest": matching[0].get("digest"), "installed_at": _now()}
        with self.lock:
            self.state["imports"] = [r for r in self.state["imports"] if r["model"] != receipt["model"]] + [receipt]
            self._save()
        return receipt

    def _delete(self, params):
        model = _model_name(params.get("model"))
        settings = self.settings_getter()
        managed_port = urlparse(self.state["endpoint"]).port
        def references_model(profile):
            try:
                endpoint = urlparse(profile.get("base_url", ""))
                local = endpoint.hostname == "localhost" or ipaddress.ip_address(endpoint.hostname or "").is_loopback
                return endpoint.scheme == "http" and endpoint.port == managed_port and local and _model_identity(profile.get("model")) == _model_identity(model)
            except ValueError:
                return False
        if any(references_model(p) for p in settings.get("profiles", [])):
            raise LocalModelError("Remove or change the model's provider profile before deleting its weights.")
        self._http("DELETE", "/api/delete", body={"model": model})
        if any(m.get("name") == model for m in self._http("GET", "/api/tags").get("models", [])):
            raise LocalModelError("The model remains installed after the deletion request.")
        with self.lock:
            self.state["imports"] = [r for r in self.state["imports"] if r["model"] != model]
            self._save()
        return {"deleted": model}

    def _use(self, params):
        if self.settings_saver is None:
            raise LocalModelError("This host cannot save model profiles.")
        model = _model_name(params.get("model"))
        installed = self._http("GET", "/api/tags").get("models", [])
        if not any(m.get("name") == model for m in installed):
            raise LocalModelError("Select an installed model before assigning audit roles.")
        profile_id = "managed-" + hashlib.sha256((self.state["endpoint"] + "/" + model).encode()).hexdigest()[:16]
        settings = self.settings_getter()
        owned = bool(self.process and self.process.poll() is None)
        profile = {"id": profile_id, "name": "Local · " + model, "protocol": "ollama", "model": model,
                   "base_url": self.state["endpoint"], "managed_local": owned, "max_output_tokens": 8192, "timeout_seconds": 120,
                   "capabilities": {"structured_output": True, "reasoning_efforts": []}, "extra_body": {}}
        profiles = settings.get("profiles", [])
        existing = next((p for p in profiles if p["id"] == profile_id), None)
        if existing and all(existing.get(key) == profile.get(key) for key in ("protocol", "base_url", "model")):
            # Keep deliberate tuning for the exact same model. A different endpoint,
            # protocol, or model is not the selected installed model, even if its ID survived UI edits.
            profile = {**existing, "managed_local": owned, "api_key": ""}
        else:
            profile["api_key"] = ""
        settings["profiles"] = [profile if p["id"] == profile_id else p for p in profiles]
        if existing is None:
            settings["profiles"].append(profile)
        settings["roles"] = {**settings.get("roles", {}), **{role: profile_id for role in ("planner", "verifier", "repair")}}
        return {"settings": self.settings_saver(settings)}

    def _run_job(self, action, params):
        with self.lock:
            token, job_lock, ownership = self._active_operation, self._job_lock, self._ownership
            job_id = (self.state.get("job") or {}).get("id")

        def current():
            return self._active_operation is token and self._job_lock is job_lock and self._ownership is ownership

        def record_cleanup(error):
            with self.lock:
                if not current():
                    return
                self._completion_error_type = type(error).__name__[:80]
                self._completion_error_job_id = job_id
                operation = getattr(job_lock, "operation", job_lock)
                # Persist only while the original operation guard is still
                # definitely held. After close, keep a job-bound status record;
                # never overwrite a newer manager's registry without ownership.
                if operation is not None and operation.descriptor is not None:
                    self.state["job"].update(cleanup_error_type=self._completion_error_type,
                        cleanup_error="Local-model ownership cleanup reported an error. Recheck the operation status before continuing.")
                    try:
                        self._save()
                    except Exception:
                        pass

        try:
            operations = {"runtime.import": lambda p: self._install_archive(p["path"], p.get("sha256")),
                          "runtime.download": self._download_runtime, "runtime.install": self._official_runtime,
                          "start": self._start, "import": self._import_model, "pull": self._pull, "delete": self._delete}
            result = operations[action](params)
            self._check_cancel()
            with self.lock:
                if current():
                    self.state["job"].update(state="completed", result=result, finished_at=_now())
                    self._save()
        except Exception as exc:
            with self.lock:
                if current():
                    self.state["job"].update(state="cancelled" if isinstance(exc, ProvisioningCancelled) else "failed",
                                         error=str(exc) if isinstance(exc, (LocalModelError, ConfigurationError)) else "Local-model operation failed. Check the selected file, network and available disk space.",
                                         error_type=type(exc).__name__[:80],
                                         finished_at=_now())
                    self._save()
        finally:
            with self.lock:
                if current():
                    self._startup_deadline = None
            error = None
            # Keep operation.lock observable until foreground ownership is
            # proven released. An uncertain release remains fail closed.
            if ownership is not None:
                try:
                    ownership.close()
                except BaseException as exc:
                    error = exc
                    record_cleanup(error)
            ownership_released = ownership is None or getattr(ownership, "released", error is None)
            if ownership_released and job_lock is not None:
                try:
                    job_lock.close()
                except BaseException as exc:
                    if error is None:
                        error = exc
                    record_cleanup(error)
            released = ownership_released and (job_lock is None or job_lock.released)
            with self.lock:
                if current():
                    self._completion_error_type = type(error).__name__[:80] if error is not None else None
                    self._completion_error_job_id = job_id if error is not None else None
                    if released:
                        self._job_lock = self._ownership = self._active_operation = None

    def dispatch(self, method, params):
        if not method.startswith("models.local."):
            raise LocalModelError("Unknown local-model operation.")
        action = method.removeprefix("models.local.")
        if action == "snapshot":
            # App-wide refresh only reads managed state. An unprobed server
            # has unknown reachability and inventory, even when it is running.
            result = self.status(probe=False)
            result.pop("reachable", None)
            result.pop("models", None)
            return result
        if action == "status":
            return self.status()
        if action == "recommendations":
            return self.recommendations()
        if action in {"configure", "use", "stop"}:
            lease = self.ownership_factory() if self.ownership_factory is not None else nullcontext()
            with lease, self.lock, self._operation_lock():
                if self.closed or self.is_busy:
                    raise LocalModelError("Finish local model provisioning before changing runtime options or roles.")
                self._reload()
                if action == "configure":
                    return self._configure_runtime(params)
                if action == "use":
                    return self._use(params)
                self.cancelled.set()
                return self.stop()
        if action == "cancel":
            with self.lock:
                self._reload()
                pending = (self.state.get("job") or {}).get("state") == "running"
                if pending:
                    atomic_json(self.cancel_path, {"job_id": self.state["job"]["id"]})
                    self.cancelled.set()
            return {"cancel_requested": pending}
        if action not in {"runtime.import", "runtime.download", "runtime.install", "start", "import", "pull", "delete"}:
            raise LocalModelError("Unknown local-model operation.")
        with self.lock:
            if self.closed:
                raise LocalModelError("Local model manager is closed.")
            if self.is_busy:
                raise LocalModelError("Wait for the current local-model operation or cancel it first.")
            self._ownership = self.ownership_factory() if self.ownership_factory is not None else None
            try:
                self._job_lock = self._operation_lock()
                self._reload()
                self.cancelled.clear()
                self.cancel_path.unlink(missing_ok=True)
                self._active_operation = object()
                self._completion_error_type = None
                self._completion_error_job_id = None
                job_id = uuid.uuid4().hex
                self.state["job"] = {"id": job_id, "action": action, "state": "running", "started_at": _now(), "progress": {"message": "Starting"}}
                self._save()
                self.thread = threading.Thread(target=self._run_job, args=(action, copy.deepcopy(params)), daemon=True, name="local-model-provisioning")
                self.thread.start()
            except BaseException:
                cleanup_error = None
                if self._ownership is not None:
                    try:
                        self._ownership.close()
                    except BaseException as exc:
                        cleanup_error = exc
                ownership_released = self._ownership is None or getattr(self._ownership, "released", cleanup_error is None)
                if ownership_released and self._job_lock is not None:
                    try:
                        self._job_lock.close()
                    except BaseException as exc:
                        if cleanup_error is None:
                            cleanup_error = exc
                if ownership_released and (self._job_lock is None or self._job_lock.released):
                    self._job_lock = self._ownership = self._active_operation = None
                else:
                    self._active_operation = self._active_operation or object()
                self._completion_error_type = type(cleanup_error).__name__[:80] if cleanup_error is not None else None
                self._completion_error_job_id = (self.state.get("job") or {}).get("id") if cleanup_error is not None else None
                raise
        return {"job_id": job_id, "state": "running"}

    def close(self):
        self.cancelled.set()
        self.closed = True
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=3)
        self.stop()
