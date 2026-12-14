"""Constrained decoding for a conservative subset of closed JSON contracts."""
from __future__ import annotations

from urllib.parse import urlsplit


def native_openai(protocol, base):
    """Recognize only a directly selected first-party API, never change routing."""
    if protocol not in {"openai_chat", "openai_responses"}:
        return False
    parsed = urlsplit(base)
    return (parsed.scheme == "https" and parsed.netloc.lower() in {"api.openai.com", "api.openai.com:443"}
            and parsed.path.rstrip("/") == "/v1" and not parsed.query and not parsed.fragment)


def closed_contract(schema):
    """Strict decoding must admit the original contract without dropping any rule.

    This subset excludes optional keys, references, unions and model-dependent
    validation keywords. Other requests keep the original prompt + wire schema.
    """
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return False
    fields = options = characters = 0

    def eligible(node, depth):
        nonlocal fields, options, characters
        if not isinstance(node, dict) or depth > 10 or not isinstance(node.get("description", ""), str):
            return False
        kind = node.get("type")
        keys = set(node) - {"type", "description"}
        if kind == "object":
            props, required = node.get("properties"), node.get("required")
            if (keys != {"properties", "required", "additionalProperties"} or node["additionalProperties"] is not False
                    or not isinstance(props, dict) or not props or not all(isinstance(k, str) for k in props)
                    or not isinstance(required, list) or not all(isinstance(k, str) for k in required)
                    or len(props) != len(required) or set(props) != set(required)):
                return False
            fields += len(props)
            characters += sum(map(len, props))
            return fields <= 5000 and all(eligible(child, depth + 1) for child in props.values())
        if kind == "array":
            return keys == {"items"} and eligible(node["items"], depth + 1)
        if kind == "string" and keys == {"enum"}:
            values = node["enum"]
            if not isinstance(values, list) or not values or not all(isinstance(v, str) for v in values):
                return False
            size = sum(map(len, values))
            options += len(values)
            characters += size
            return len(values) == len(set(values)) and (len(values) <= 250 or size <= 15000)
        return not keys and kind in ("string", "boolean", "integer", "number")

    return eligible(schema, 1) and options <= 1000 and characters <= 120000
