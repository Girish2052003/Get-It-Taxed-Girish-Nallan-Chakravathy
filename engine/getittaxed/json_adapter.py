"""Declarative mapping for synchronous JSON inference APIs; no templates or code execution."""
from __future__ import annotations

import copy
import json
import re
from urllib.parse import urlparse

from .config import ConfigurationError

_INPUTS = {"system", "user", "model", "max_output_tokens", "schema", "reasoning_effort", "thinking_budget", "temperature"}
_FORBIDDEN_HEADERS = {"host", "cookie", "content-length", "transfer-encoding", "connection", "proxy-authorization", "proxy-authenticate"}
_SECRET_FIELDS = {"api_key", "apikey", "authorization", "password", "secret", "access_token", "client_secret", "headers"}


def _path(value, label):
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//") or "\\" in value:
        raise ConfigurationError(f"{label} must be a relative API path beginning with one slash.")
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or any(p in {".", ".."} for p in parsed.path.split("/")):
        raise ConfigurationError(f"{label} cannot change the server, contain credentials, or contain a query.")
    return value


def _response_path(value, label):
    if not isinstance(value, list) or len(value) > 32 or any(isinstance(p, bool) or not isinstance(p, (str, int)) or isinstance(p, int) and p < 0 for p in value):
        raise ConfigurationError(f"{label} must be an array of JSON field names or nonnegative array indexes.")


def validate_adapter(adapter):
    if not isinstance(adapter, dict):
        raise ConfigurationError("A custom JSON protocol needs an adapter mapping.")
    allowed = {"path", "request", "response_path", "models_path", "models_response_path", "models_id_path", "api_key_header", "api_key_prefix"}
    if set(adapter) - allowed:
        raise ConfigurationError("The adapter contains unknown fields; only declarative JSON mapping is supported.")
    if len(json.dumps(adapter, allow_nan=False).encode()) > 256 * 1024:
        raise ConfigurationError("The custom JSON adapter exceeds its configuration size budget.")
    _path(adapter.get("path"), "Inference path")
    _response_path(adapter.get("response_path"), "Response path")
    header = adapter.get("api_key_header", "Authorization")
    if not isinstance(header, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,79}", header) or header.lower() in _FORBIDDEN_HEADERS:
        raise ConfigurationError("Choose a safe HTTP header for the securely stored API key.")
    prefix = adapter.get("api_key_prefix", "Bearer ")
    if not isinstance(prefix, str) or len(prefix) > 80 or any(c in prefix for c in "\r\n\x00"):
        raise ConfigurationError("The API key prefix must be a short single-line value.")
    found = []
    def walk(node, depth=0):
        if depth > 24:
            raise ConfigurationError("The adapter request is nested too deeply.")
        if isinstance(node, dict):
            if "$input" in node:
                if set(node) != {"$input"} or not isinstance(node["$input"], str) or node["$input"] not in _INPUTS:
                    raise ConfigurationError("Adapter inputs must be a single $input field naming a supported input.")
                found.append(node["$input"])
            else:
                for key, value in node.items():
                    if key.lower() in _SECRET_FIELDS:
                        raise ConfigurationError("Put credentials in the secure API key field, not in adapter request data.")
                    walk(value, depth + 1)
        elif isinstance(node, list):
            for value in node:
                walk(value, depth + 1)
    if not isinstance(adapter.get("request"), dict):
        raise ConfigurationError("The adapter request must be a JSON object.")
    walk(adapter["request"])
    for key in ("system", "user", "model", "max_output_tokens"):
        if key not in found:
            raise ConfigurationError(f"The adapter must bind the {key} input; instructions and budgets cannot be omitted.")
    if found.count("max_output_tokens") != 1:
        raise ConfigurationError("Bind exactly one enforced output token limit in the custom request.")
    if "models_path" in adapter:
        _path(adapter["models_path"], "Model inventory path")
        _response_path(adapter.get("models_response_path", []), "Model inventory response path")
        _response_path(adapter.get("models_id_path", ["id"]), "Model identifier path")
    return copy.deepcopy(adapter)


def render_request(adapter, inputs):
    adapter = validate_adapter(adapter)
    def render(node):
        if isinstance(node, dict):
            if "$input" in node:
                return copy.deepcopy(inputs.get(node["$input"]))
            return {key: render(value) for key, value in node.items()}
        if isinstance(node, list):
            return [render(value) for value in node]
        return copy.deepcopy(node)
    return render(adapter["request"])


def extract_response(value, path):
    for key in path:
        if isinstance(value, dict) and isinstance(key, str):
            value = value[key]
        elif isinstance(value, list) and isinstance(key, int):
            value = value[key]
        else:
            raise KeyError("Custom JSON response did not match the configured path.")
    return value
