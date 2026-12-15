"""User configuration, explicit network policy, and private credential storage."""
from __future__ import annotations

import copy
import ctypes
import ipaddress
import json
import os
import re
import socket
import tempfile
import time
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlparse

from .update_trust import STABLE_UPDATE_FEED, migrate_builtin_update_settings

PROTOCOLS = {"openai_chat", "openai_responses", "anthropic", "gemini", "ollama", "json_http"}
DEFAULT_PLANNING_PAGE_BYTES = 11000
DEFAULTS = {
    "version": 1, "network_mode": "offline", "allow_remote_ai": False,
    "max_workers": max(1, min(4, os.cpu_count() or 1)),
    # Legacy/programmatic settings retain explicit worker choices. A fresh
    # interactive installation opts into current hardware measurement below.
    "worker_selection": "manual",
    "task_timeout_seconds": 120, "run_timeout_seconds": 7200,
    "max_tool_calls": 100, "max_tokens_per_run": 1000000,
    "max_run_cost_usd": "", "max_usd_per_million_tokens": "",
    "planning_page_bytes": DEFAULT_PLANNING_PAGE_BYTES,
    "planning_page_selection": "manual",
    "profiles": [], "roles": {},
    "model_discovery": {"auto_refresh": True, "auto_capabilities": True, "refresh_minutes": 60},
    "updates": {"manifest_url": STABLE_UPDATE_FEED, "trusted_public_key": "", "auto_check": False, "auto_download": False},
}


class ConfigurationError(ValueError):
    pass


def effective_token_limit(settings):
    """Apply the captured maximum price for both input and output reservations."""
    limit = settings.get("max_tokens_per_run", DEFAULTS["max_tokens_per_run"])
    if type(limit) is not int or limit < 0:
        raise ConfigurationError("Invalid run token limit.")
    cost = settings.get("max_run_cost_usd", "")
    rate = settings.get("max_usd_per_million_tokens", "")
    if cost == rate == "":
        return limit
    for value in (cost, rate):
        if (type(value) is not str or len(value) > 64
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value)):
            raise ConfigurationError("Set both the USD run ceiling and maximum USD per million tokens "
                                     "as ASCII decimals of up to 64 characters, or leave both blank.")
    price = Fraction(rate)
    if price == 0:
        raise ConfigurationError("The maximum USD per million tokens must be positive.")
    # Never round a fractional allowance up, even under a reduced decimal precision.
    return min(limit, (Fraction(cost) * 1_000_000) // price)


def cost_budget_receipt(settings, reserved_tokens):
    """Maximum cost of the reserved units at the supplied rate, not an invoice."""
    limit = effective_token_limit(settings)
    if not settings.get("max_run_cost_usd"):
        return {}
    rate = settings["max_usd_per_million_tokens"]
    whole, _, fraction = rate.partition(".")
    places = 6 + len(fraction)
    digits = str(int(whole + fraction) * reserved_tokens).zfill(places + 1)
    amount = (digits[:-places] + "." + digits[-places:]).rstrip("0").rstrip(".")
    return {"max_run_cost_usd": settings["max_run_cost_usd"],
            "max_usd_per_million_tokens": rate, "effective_max_tokens_per_run": limit,
            "reserved_cost_usd": amount}


def unique_fields(pairs):
    """Stop ambiguous mode or consent fields from silently replacing an earlier value."""
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate application or settings field.")
    return fields


def _reject_embedded_credentials(value):
    """Only the input-only profile key may carry a credential into Settings."""
    if isinstance(value, dict):
        for key, item in value.items():
            name = re.sub(r"[^a-z0-9]", "", str(key).casefold())
            if name in {"apikey", "xapikey", "authorization", "password", "passphrase", "secret",
                        "accesstoken", "refreshtoken", "clientsecret", "headers"}:
                raise ConfigurationError("Put credentials in the secure API key field in Settings.")
            _reject_embedded_credentials(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_embedded_credentials(item)


def _validate_permissions(settings):
    """Apply the same consent rules to persisted preferences and incoming edits."""
    if type(settings.get("version")) is not int or settings["version"] != 1:
        raise ConfigurationError("Unsupported settings version.")
    if settings.get("network_mode") not in ("offline", "local", "online"):
        raise ConfigurationError("Network mode must be offline, local, or online.")
    if type(settings.get("allow_remote_ai")) is not bool:
        raise ConfigurationError("Remote AI consent must be true or false.")
    for group, keys in (("updates", ("auto_check", "auto_download")),
                        ("model_discovery", ("auto_refresh", "auto_capabilities"))):
        controls = settings.get(group)
        if not isinstance(controls, dict):
            raise ConfigurationError(f"{group} settings must be a JSON object.")
        if any(key in controls and type(controls[key]) is not bool for key in keys):
            raise ConfigurationError(f"Automatic {group} settings must be true or false.")


def planning_page_bytes(settings):
    """A captured evidence-page resource limit, not a model token estimate."""
    value = settings.get("planning_page_bytes", DEFAULT_PLANNING_PAGE_BYTES)
    if type(value) is not int or not 2048 <= value <= 65536:
        raise ConfigurationError("Evidence page size must be a whole number between 2048 and 65536 bytes.")
    return value


def _replace_with_retry(source, destination, *, seconds=1.0):
    """Keep atomic replacement when a Windows reader briefly denies deletion."""
    deadline = time.monotonic() + seconds
    delay = .01
    while True:
        try:
            os.replace(source, destination)
            return
        except PermissionError as error:
            remaining = deadline - time.monotonic()
            if getattr(error, "winerror", None) not in {5, 32, 33} or remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(.1, delay * 2)


def atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _dpapi(data: bytes, decrypt: bool = False) -> bytes:
    if os.name != "nt":
        raise ConfigurationError("Persistent credentials require Windows secure storage.")
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, target = Blob(len(data), buffer), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ConfigurationError("Windows could not access the encrypted credential.")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel.LocalFree(target.pbData)


class CredentialStore:
    """Per-user native secrets; only non-secret presence metadata lives here."""
    def __init__(self, path: Path):
        self.path = path
        self.index_path = path.with_name("credentials-index.json")
        self.backend = None
        if os.name != "nt":
            from .credential_backends import native_backend
            self.backend = native_backend(path.parent)

    def _known(self):
        if self.backend and self.backend.name == "development_session":
            return set(self.backend.values)
        if not self.index_path.exists():
            return set()
        if self.index_path.stat().st_size > 1024 * 1024:
            raise ConfigurationError("The secure credential index is invalid.")
        data = json.loads(self.index_path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("schema") != 1 or
                not isinstance(data.get("profiles"), list) or
                any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", value)
                    for value in data["profiles"])):
            raise ConfigurationError("The secure credential index is invalid.")
        return set(data["profiles"])

    def _write_known(self, identities):
        if self.backend and self.backend.name != "development_session":
            atomic_json(self.index_path, {"schema": 1, "profiles": sorted(identities)})

    def status(self):
        if self.backend:
            return self.backend.status()
        from .credential_backends import status_value
        return status_value("windows_dpapi", available=True, locked=False,
                            message="Keys are encrypted for this Windows user with DPAPI.")

    def unlock(self):
        return self.backend.unlock() if self.backend else self.status()

    def contains(self, identity):
        if not self.backend:
            return bool(self._read().get(identity))
        if identity not in self._known():
            return False
        from .credential_backends import CredentialError
        try:
            return self.backend.contains(identity)
        except CredentialError:
            return None

    def state(self, identity, status=None):
        if self.backend and identity not in self._known():
            return "missing"
        status = status or self.status()
        if status["locked"]:
            return "locked"
        if not status["available"]:
            return "unavailable"
        present = self.contains(identity)
        return "unknown" if present is None else "present" if present else "missing"

    def _read(self):
        if not self.path.exists():
            return {}
        return json.loads(_dpapi(self.path.read_bytes(), decrypt=True))

    def set(self, identity: str, secret: str | None):
        if not isinstance(identity, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", identity):
            raise ConfigurationError("The credential profile identifier is invalid.")
        if secret is not None and (not isinstance(secret, str) or len(secret.encode("utf-8")) > 1024 * 1024):
            raise ConfigurationError("An API credential must be text of at most 1 MiB.")
        if self.backend:
            known = self._known()
            if not secret and identity not in known:
                return
            if secret:
                # Persist the non-secret intent before the secure-store write.
                # A crash can leave a missing entry, never an untracked secret
                # which a later read silently treats as an unauthenticated key.
                self._write_known(known | {identity})
            self.backend.set(identity, secret)
            self._write_known((known | {identity}) if secret else known - {identity})
            return
        data = self._read()
        if secret:
            data[identity] = secret
        else:
            data.pop(identity, None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(_dpapi(json.dumps(data).encode("utf-8")))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def get(self, identity: str) -> str:
        if self.backend:
            if identity not in self._known():
                return ""
            return self.backend.get(identity)
        return self._read().get(identity, "")


class SettingsStore:
    def __init__(self, data_dir: str | Path):
        self.directory = Path(data_dir).resolve()
        self.path = self.directory / "settings.json"
        self.credentials = CredentialStore(self.directory / "credentials.dpapi")

    def public_config(self) -> dict:
        """Read preferences without touching the platform credential service."""
        settings = copy.deepcopy(DEFAULTS)
        if self.path.exists():
            saved = json.loads(self.path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
            if not isinstance(saved, dict):
                raise ConfigurationError("Application settings must be a JSON object.")
            settings.update(saved)
        else:
            settings["worker_selection"] = "automatic"
            settings["planning_page_selection"] = "automatic"
        _validate_permissions(settings)
        settings["model_discovery"] = {**DEFAULTS["model_discovery"], **settings["model_discovery"]}
        updates = {**DEFAULTS["updates"], **settings["updates"]}
        if not updates.get("manifest_url") and not updates.get("feed_configured"):
            updates["manifest_url"] = STABLE_UPDATE_FEED
        settings["updates"] = migrate_builtin_update_settings(updates)
        for profile in settings["profiles"]:
            profile.pop("api_key", None)
        _reject_embedded_credentials(settings)
        return settings

    def get(self) -> dict:
        return self.with_credential_status(self.public_config())

    def with_credential_status(self, settings: dict) -> dict:
        """Annotate an already captured settings snapshot without rereading preferences."""
        credential_status = self.credentials.status()
        settings["credential_storage"] = credential_status
        for profile in settings["profiles"]:
            profile.pop("api_key", None)
            profile["credential_state"] = self.credentials.state(profile["id"], credential_status)
            profile["has_api_key"] = profile["credential_state"] != "missing"
        return settings

    def save(self, data: dict, *, validate_only: bool = False) -> dict:
        previous = self.get()
        previous_ids = {profile["id"] for profile in previous.get("profiles", [])}
        settings = copy.deepcopy(DEFAULTS)
        settings.update(copy.deepcopy(data))
        # Older clients saving unrelated preferences must not remove a ceiling.
        if "max_run_cost_usd" not in data and "max_usd_per_million_tokens" not in data:
            for key in ("max_run_cost_usd", "max_usd_per_million_tokens"):
                settings[key] = previous.get(key, "")
        elif "max_run_cost_usd" not in data or "max_usd_per_million_tokens" not in data:
            raise ConfigurationError("Set or clear both run cost fields together.")
        settings.pop("credential_storage", None)
        _validate_permissions(settings)
        settings["updates"] = {**DEFAULTS["updates"], **settings.get("updates", {}), "feed_configured": True}
        if settings.get("worker_selection") not in {"automatic", "manual"}:
            raise ConfigurationError("Worker selection must be automatic or manual.")
        for field in ("max_workers", "max_tool_calls", "max_tokens_per_run"):
            value = settings[field]
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ConfigurationError(f"{field} must be a positive whole number.")
        effective_token_limit(settings)
        settings["planning_page_bytes"] = planning_page_bytes(settings)
        if settings.get("planning_page_selection") not in {"automatic", "manual"}:
            raise ConfigurationError("Evidence page selection must be automatic or manual.")
        for field in ("task_timeout_seconds", "run_timeout_seconds"):
            value = settings[field]
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not 1 <= value <= 604800:
                raise ConfigurationError(f"{field} must be between 1 second and 7 days.")
        discovery = {**DEFAULTS["model_discovery"], **settings.get("model_discovery", {})}
        minutes = discovery.get("refresh_minutes")
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 10080:
            raise ConfigurationError("Model refresh interval must be between 1 minute and 7 days.")
        settings["model_discovery"] = discovery
        profiles, ids, secrets = [], set(), {}
        for profile in settings.get("profiles", []):
            identity = profile.get("id", "")
            if not isinstance(identity, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", identity):
                raise ConfigurationError("Give every model profile a simple unique identifier.")
            if identity in ids:
                raise ConfigurationError("Model profile identifiers must be unique.")
            ids.add(identity)
            if profile.get("protocol") not in PROTOCOLS:
                raise ConfigurationError("This API protocol is not installed. Choose a compatible protocol.")
            if profile.get("discovery") is not None:
                from .model_catalog import validate_discovery
                validate_discovery(profile["discovery"])
            if profile.get("protocol") == "json_http":
                from .json_adapter import validate_adapter
                validate_adapter(profile.get("adapter"))
            if profile.get("token_limit_parameter", "max_completion_tokens") not in {"max_completion_tokens", "max_tokens"}:
                raise ConfigurationError("Choose max_completion_tokens or max_tokens for the Chat Completions output limit field.")
            if not profile.get("model") or not profile.get("base_url"):
                raise ConfigurationError("Each profile needs an endpoint and model identifier.")
            url = urlparse(profile["base_url"])
            if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ConfigurationError("Use a plain HTTP(S) endpoint without credentials or query parameters.")
            if "api_key" in profile:
                secret = profile.pop("api_key")
                if secret is not None and (not isinstance(secret, str) or len(secret.encode("utf-8")) > 1024 * 1024):
                    raise ConfigurationError("An API credential must be text of at most 1 MiB.")
                secrets[identity] = secret
            profile.pop("has_api_key", None)
            profile.pop("credential_state", None)
            if not isinstance(profile.get("extra_body", {}), dict):
                raise ConfigurationError("Advanced provider options must be a JSON object.")
            if profile.get("max_output_tokens", 8192) < 1 or profile.get("timeout_seconds", 120) <= 0:
                raise ConfigurationError("Output and timeout budgets must be positive.")
            profiles.append(profile)
        for role, identity in settings.get("roles", {}).items():
            if identity and identity not in ids:
                raise ConfigurationError(f"The {role} role refers to a missing model profile.")
        settings["profiles"] = profiles
        _reject_embedded_credentials(settings)
        json.dumps(settings, allow_nan=False)
        if validate_only:
            credential_status = self.credentials.status()
            settings["credential_storage"] = credential_status
            for profile in profiles:
                identity = profile["id"]
                profile["credential_state"] = (("present" if secrets[identity] else "missing") if identity in secrets
                                               else self.credentials.state(identity, credential_status))
                profile["has_api_key"] = profile["credential_state"] != "missing"
            return settings
        secrets.update(dict.fromkeys(sorted(previous_ids - ids)))
        self._commit(settings, secrets)
        return self.get()

    def _commit(self, settings, changes):
        """Compensate failed writes while the application owns the settings lock.

        Snapshot only the affected keys in memory. A keyring and a file cannot
        share an atomic commit across a process crash. Never persist a second
        copy of a key to bridge that gap.
        """
        if not changes:
            atomic_json(self.path, settings)
            return
        from .credential_backends import CredentialError

        def contents():
            try:
                return self.path.read_bytes()
            except FileNotFoundError:
                return None

        original = contents()
        previous = {identity: self.credentials.get(identity) for identity in changes}
        attempted = []
        replacing = False
        try:
            for identity, secret in changes.items():
                # A backend may fail after modifying the entry or its index.
                attempted.append(identity)
                self.credentials.set(identity, secret)
            replacing = True
            atomic_json(self.path, settings)
        except Exception as error:
            if replacing:
                try:
                    changed = contents() != original
                except OSError:
                    raise CredentialError("Cannot verify the saved settings. Check the provider credentials before retrying.") from None
                # Never attach a previous key to a newly committed endpoint.
                if changed:
                    raise
            failed = False
            for identity in reversed(attempted):
                try:
                    self.credentials.set(identity, previous[identity] or None)
                except Exception:
                    failed = True
            if failed:
                raise CredentialError(
                    "Could not restore all provider credentials. Check secure storage and reapply the affected keys.",
                    state=error.state if isinstance(error, CredentialError) else "unavailable",
                ) from None
            raise
        finally:
            previous.clear()

    def profile(self, identity: str, settings: dict | None = None):
        for profile in (settings or self.get())["profiles"]:
            if profile["id"] == identity:
                result = copy.deepcopy(profile)
                result["api_key"] = self.credentials.get(identity)
                return result
        raise ConfigurationError("Select and test a model profile in Settings first.")


def check_endpoint(url: str, settings: dict, *, ai: bool = True) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ConfigurationError("Invalid network endpoint.")
    host = parsed.hostname.lower()
    mode = settings.get("network_mode", "offline")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    loopback = host == "localhost" or (literal is not None and literal.is_loopback)
    if mode == "offline":
        if not loopback:
            raise ConfigurationError("Offline mode permits only a model running on this computer.")
        return
    if loopback:
        return
    if mode == "local":
        try:
            addresses = {ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, parsed.port or 443)}
        except OSError as exc:
            raise ConfigurationError("The local model server cannot be resolved.") from exc
        if not addresses or any(not (a.is_private and not a.is_unspecified and not a.is_multicast and not a.is_link_local) for a in addresses):
            raise ConfigurationError("Local network mode permits only private network model addresses.")
        return
    if mode != "online":
        raise ConfigurationError("Invalid network mode.")
    if ai and settings.get("allow_remote_ai") is not True:
        raise ConfigurationError("Enable remote AI processing in Settings before sending audit information.")
    if parsed.scheme != "https":
        raise ConfigurationError("Remote connections require HTTPS.")


def redact(value):
    """Diagnostics use an allowlist; this additional filter is defense in depth."""
    if isinstance(value, dict):
        return {key: "[redacted]" if any(word in key.lower() for word in ("key", "secret", "token", "authorization", "password")) else redact(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value
