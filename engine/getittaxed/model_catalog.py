"""Cached, policy-respecting model catalogues and evidence-labelled capability discovery."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

from .config import ConfigurationError, atomic_json
from .json_adapter import extract_response, validate_adapter
from .providers import ProviderError

_FIELDS = {"vision", "tools", "thinking", "thinking_budget", "temperature", "structured_output",
           "reasoning_efforts", "max_context_tokens", "max_input_tokens", "max_output_tokens",
           "max_temperature", "supported_parameters"}
_BOOL_FIELDS = {"vision", "tools", "thinking", "thinking_budget", "temperature", "structured_output"}


def _timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def validate_discovery(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - {"metadata_path", "capability_fields"}:
        raise ConfigurationError("Model metadata mapping supports metadata_path and capability_fields only.")
    if value.get("metadata_path"):
        path = value["metadata_path"]
        if not isinstance(path, str):
            raise ConfigurationError("The model metadata path must be a relative URL path.")
        parsed = urlparse(path)
        checked = path.replace("{model}", "model")
        if not path.startswith("/") or path.startswith("//") or "\\" in path or parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or "{" in checked or "}" in checked or any(p in {".", ".."} for p in path.split("/")):
            raise ConfigurationError("The model metadata path must stay on the configured endpoint and may contain only the {model} placeholder.")
    fields = value.get("capability_fields", {})
    if not isinstance(fields, dict) or set(fields) - _FIELDS:
        raise ConfigurationError("The metadata mapping contains an unsupported capability field.")
    for key, path in fields.items():
        if not isinstance(path, list) or len(path) > 32 or any(isinstance(p, bool) or not isinstance(p, (str, int)) or isinstance(p, int) and p < 0 for p in path):
            raise ConfigurationError(f"The {key} metadata mapping must be a JSON path array.")
    return copy.deepcopy(value)


def _facts(metadata, protocol, mapping=None):
    known, evidence = {}, {field: {"status": "unknown", "source": "not_provided"} for field in sorted(_FIELDS)}
    def fact(field, value, path):
        if field in _BOOL_FIELDS:
            valid = isinstance(value, bool)
        elif field == "reasoning_efforts":
            # The desktop's advanced editor separates values with commas.
            # Reject an ambiguous list instead of creating new wire values.
            valid = isinstance(value, list) and len(value) <= 64 and all(
                isinstance(v, str) and 0 < len(v) <= 80 and v.isprintable()
                and v == v.strip() and "," not in v for v in value)
            if valid:
                value = list(dict.fromkeys(value))
        elif field == "supported_parameters":
            valid = isinstance(value, list) and all(isinstance(v, str) and v for v in value)
        elif field == "max_temperature":
            valid = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and value >= 0
        else:
            valid = not isinstance(value, bool) and isinstance(value, int) and value > 0
        if valid:
            known[field] = copy.deepcopy(value)
            negative = value is False or (field == "reasoning_efforts" and not value)
            evidence[field] = {"status": "unsupported" if negative else "supported", "source": "provider_metadata", "field": path}
    if not isinstance(metadata, dict):
        return known, evidence
    explicit = metadata.get("capabilities", {})
    if isinstance(explicit, dict):
        for field in _FIELDS:
            if field in explicit:
                fact(field, explicit[field], "capabilities." + field)
    for field in _FIELDS - _BOOL_FIELDS:
        if field in metadata:
            fact(field, metadata[field], field)
    if "reasoning_efforts" not in known:
        # A parameter name, model name or generic "thinking" flag cannot
        # establish an enum. Read only the provider's actual options.
        for owner, prefix in ((metadata, ""), (explicit, "capabilities.")):
            if not isinstance(owner, dict):
                continue
            for key in ("supported_reasoning_efforts", "reasoning_effort_values",
                        "supported_thinking_levels", "supportedThinkingLevels", "thinkingLevels"):
                if key in owner and "reasoning_efforts" not in known:
                    fact("reasoning_efforts", owner[key], prefix + key)
            reasoning = owner.get("reasoning")
            if isinstance(reasoning, dict) and "reasoning_efforts" not in known:
                fact("reasoning_efforts", reasoning.get("efforts"), prefix + "reasoning.efforts")
    if protocol == "anthropic" and isinstance(explicit, dict) and isinstance(explicit.get("effort"), dict):
        effort = explicit["effort"]
        if effort.get("supported") is False:
            fact("reasoning_efforts", [], "capabilities.effort.supported")
        elif effort.get("supported") is True:
            levels = [name for name in ("low", "medium", "high", "xhigh", "max")
                      if isinstance(effort.get(name), dict) and effort[name].get("supported") is True]
            if levels or any(level in effort for level in ("low", "medium", "high", "xhigh", "max")):
                fact("reasoning_efforts", levels, "capabilities.effort")
    if protocol == "gemini":
        for source, target in (("inputTokenLimit", "max_input_tokens"), ("outputTokenLimit", "max_output_tokens"),
                               ("maxTemperature", "max_temperature"), ("thinking", "thinking")):
            if source in metadata:
                fact(target, metadata[source], source)
        if isinstance(metadata.get("temperature"), (int, float)) and not isinstance(metadata.get("temperature"), bool):
            fact("temperature", True, "temperature")
    if protocol == "ollama":
        controls = metadata.get("thinking")
        if isinstance(controls, dict) and isinstance(controls.get("values"), list):
            choices = [str(v).lower() if type(v) is bool else v for v in controls["values"]]
            fact("reasoning_efforts", choices, "thinking.values")
        if isinstance(explicit, list):
            for field in ("vision", "tools", "thinking"):
                if field in explicit:
                    fact(field, True, "capabilities")
        info = metadata.get("model_info", {})
        if isinstance(info, dict):
            contexts = [(key, value) for key, value in info.items() if key.endswith(".context_length") and isinstance(value, int) and not isinstance(value, bool)]
            if len(contexts) == 1:
                fact("max_context_tokens", contexts[0][1], "model_info." + contexts[0][0])
    parameters = metadata.get("supported_parameters")
    if isinstance(parameters, list):
        if "temperature" in parameters:
            fact("temperature", True, "supported_parameters")
        # A reasoning parameter name does not establish its allowed values.
    for field, path in (mapping or {}).items():
        try:
            fact(field, extract_response(metadata, path), json.dumps(path))
        except (KeyError, IndexError, TypeError):
            pass
    return known, evidence


class ModelCatalog:
    def __init__(self, data_dir, gateway_factory):
        self.directory = Path(data_dir).resolve() / "model-catalogue"
        self.gateway_factory = gateway_factory
        self.lock = threading.RLock()

    def _identity(self, kind, profile, gateway):
        secret = profile.get("api_key")
        if secret is None and gateway.credentials:
            secret = gateway.credentials.get(profile.get("id", ""))
        parts = [kind, profile.get("id"), profile.get("base_url"), profile.get("protocol"),
                 profile.get("adapter"), profile.get("discovery"),
                 profile.get("model") if kind == "capabilities" else None,
                 hashlib.sha256((secret or "").encode()).hexdigest()]
        return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()

    def _load(self, identity):
        path = self.directory / (identity + ".json")
        if not path.exists():
            return None
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(result, dict) or not isinstance(result.get("expires_epoch"), (int, float)):
                return None
            return result
        except (OSError, ValueError):
            return None

    def _finish(self, identity, result, ttl):
        now = time.time()
        result.update(cached=False, fetched_at=_timestamp(now), expires_at=_timestamp(now + ttl), expires_epoch=now + ttl, stale=False)
        atomic_json(self.directory / (identity + ".json"), result)
        return result

    @staticmethod
    def _cache_options(gateway):
        options = gateway.settings.get("model_discovery", {})
        return bool(options.get("auto_refresh", True)), max(60, min(604800, int(options.get("refresh_minutes", 60)) * 60))

    def catalog(self, profile, refresh=False):
        profile = copy.deepcopy(profile)
        gateway = self.gateway_factory()
        identity = self._identity("catalog", profile, gateway)
        with self.lock:
            cached = self._load(identity)
        auto, ttl = self._cache_options(gateway)
        if cached and not refresh and (cached["expires_epoch"] > time.time() or not auto):
            return {**cached, "cached": True, "stale": cached["expires_epoch"] <= time.time()}
        if not cached and not refresh and not auto:
            return {"models": [], "complete": False, "cached": False, "stale": False, "status": "refresh_disabled"}
        try:
            if gateway.credentials and "api_key" not in profile:
                profile["api_key"] = gateway.credentials.get(profile.get("id", ""))
            base, protocol = profile["base_url"].rstrip("/"), profile["protocol"]
            models, seen, cursors = [], set(), set()
            deadline = time.monotonic() + float(profile.get("timeout_seconds", 120))
            if protocol == "json_http":
                result = gateway.list_models(profile)
                models = result["models"]
            else:
                url = base + ("/api/tags" if protocol == "ollama" else "/models")
                for page in range(1000):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ProviderError("The complete model catalogue exceeded the profile request timeout; no complete refresh was accepted.")
                    result = gateway._http("GET", url, {**profile, "timeout_seconds": remaining}, ai=False)
                    if not isinstance(result, dict):
                        raise ProviderError("The model catalogue response is not a JSON object.")
                    rows = result.get("data", result.get("models"))
                    if not isinstance(rows, list):
                        raise ProviderError("The model catalogue response does not contain a model list.")
                    for row in rows:
                        if not isinstance(row, dict):
                            raise ProviderError("The model catalogue contains an invalid entry.")
                        model_id = row.get("id", row.get("name"))
                        if not isinstance(model_id, str) or not model_id.strip():
                            raise ProviderError("A model catalogue entry has no usable identifier; no complete refresh was accepted.")
                        if model_id in seen:
                            continue
                        seen.add(model_id)
                        facts, evidence = _facts(row, protocol)
                        models.append({"id": model_id, "name": str(row.get("display_name", row.get("displayName", row.get("name", model_id)))),
                                       "capabilities": facts, "evidence": {key: evidence[key] for key in facts}})
                    if protocol == "gemini" and result.get("nextPageToken"):
                        cursor = result["nextPageToken"]
                        if not isinstance(cursor, str):
                            raise ProviderError("The model catalogue supplied an invalid page cursor.")
                        next_url = base + "/models?pageToken=" + quote(str(cursor), safe="")
                    elif result.get("has_more") is True:
                        cursor = result.get("last_id") or (rows[-1].get("id") if rows else None)
                        if not isinstance(cursor, str) or not cursor:
                            raise ProviderError("The provider reports more models but supplied no page cursor.")
                        next_url = base + "/models?after_id=" + quote(str(cursor), safe="")
                    else:
                        break
                    if cursor in cursors:
                        raise ProviderError("The model catalogue repeated a page cursor; completeness is unresolved.")
                    cursors.add(cursor)
                    url = next_url
                else:
                    raise ProviderError("The catalogue exceeded the 1,000-page request budget; no complete refresh was accepted.")
            with self.lock:
                return self._finish(identity, {"models": models, "complete": True}, ttl)
        except (ProviderError, ConfigurationError) as exc:
            result = copy.deepcopy(cached) if cached else {"models": [], "complete": False}
            result.update(cached=bool(cached), stale=True, refresh_error=str(exc))
            return result

    def capabilities(self, profile, probe=False, refresh=False):
        profile = copy.deepcopy(profile)
        gateway = self.gateway_factory()
        identity = self._identity("capabilities", profile, gateway)
        with self.lock:
            cached = self._load(identity)
        _, ttl = self._cache_options(gateway)
        if cached and not refresh and not probe and cached["expires_epoch"] > time.time():
            return {**cached, "cached": True}
        mapping = validate_discovery(profile.get("discovery"))
        protocol = profile["protocol"]
        metadata_error = None
        try:
            if gateway.credentials and "api_key" not in profile:
                profile["api_key"] = gateway.credentials.get(profile.get("id", ""))
            base = profile["base_url"].rstrip("/")
            if mapping.get("metadata_path"):
                path = mapping["metadata_path"].replace("{model}", quote(profile["model"], safe=""))
                metadata = gateway._http("GET", base + path, profile, ai=False)
            elif protocol == "ollama":
                metadata = gateway._http("POST", base + "/api/show", profile, {"model": profile["model"]}, ai=False)
            elif protocol != "json_http":
                name = profile["model"].removeprefix("models/") if protocol == "gemini" else profile["model"]
                metadata = gateway._http("GET", base + "/models/" + quote(name, safe=""), profile, ai=False)
            else:
                metadata = {}
        except (ProviderError, ConfigurationError) as exc:
            metadata = {}
            metadata_error = str(exc)
        known, evidence = _facts(metadata, protocol, mapping.get("capability_fields"))
        if metadata_error and cached:
            # A temporary outage does not retract previously returned facts.
            # Retain their original timestamp and clearly mark them stale.
            known, evidence = copy.deepcopy(cached["capabilities"]), copy.deepcopy(cached["evidence"])
        result = {"model": profile["model"], "capabilities": known, "evidence": evidence, "probe_calls": 0}
        if metadata_error:
            result["metadata_error"] = metadata_error
        if probe:
            candidate = copy.deepcopy(profile)
            candidate["max_output_tokens"] = min(512, int(candidate.get("max_output_tokens", 512)))
            candidate["capabilities"] = {**candidate.get("capabilities", {}), "structured_output": True}
            # This tests one explicit request, not the strength of the model's reasoning.
            # Other configured settings are preserved rather than guessing vendor levels.
            before = gateway.budget.calls
            try:
                gateway.test(candidate)
                if protocol in {"openai_chat", "openai_responses", "gemini", "ollama"}:
                    known["structured_output"] = True
                    evidence["structured_output"] = {"status": "accepted_by_endpoint", "source": "synthetic_probe",
                        "note": "One synthetic schema request was accepted with valid JSON; no universal enforcement or audit accuracy claim."}
            except (ProviderError, ConfigurationError) as exc:
                result["probe_error"] = str(exc)
                # Transport/auth failures do not prove a feature is unsupported.
            result["probe_calls"] = gateway.budget.calls - before
        if metadata_error:
            result.update(cached=bool(cached), stale=True)
            if cached:
                for field in ("fetched_at", "expires_at", "expires_epoch"):
                    result[field] = cached[field]
            return result
        with self.lock:
            return self._finish(identity, result, ttl)
