"""Lossless JSON prompt encoding; decoder and local contracts stay unchanged."""

from __future__ import annotations

import copy
import json
from collections import Counter


def prompt_json(value):
    """Remove JSON separator whitespace, never whitespace inside evidence."""
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


def _schema_children(schema, visit):
    """Visit schema positions only; examples/defaults/enum values are data."""
    if not isinstance(schema, dict):
        return copy.deepcopy(schema)
    result = copy.deepcopy(schema)
    for key in ("properties", "patternProperties", "dependentSchemas"):
        if isinstance(schema.get(key), dict):
            result[key] = {name: visit(value) for name, value in schema[key].items()}
    for key in ("allOf", "anyOf", "oneOf", "prefixItems"):
        if isinstance(schema.get(key), list):
            result[key] = [visit(value) for value in schema[key]]
    for key in ("items", "additionalItems", "additionalProperties", "contains", "not", "if", "then", "else",
                "propertyNames", "unevaluatedItems", "unevaluatedProperties"):
        if isinstance(schema.get(key), (dict, bool)):
            result[key] = visit(schema[key])
        elif key == "items" and isinstance(schema.get(key), list):
            result[key] = [visit(value) for value in schema[key]]
    return result


def _has_reference_scope(value):
    if isinstance(value, dict):
        # Existing references, anchors or schema dialects can make moving a
        # subtree change its meaning. Such contracts retain their exact tree.
        if any(key.startswith("$") for key in value):
            return True
        return any(_has_reference_scope(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_reference_scope(item) for item in value)
    return False


def prompt_schema(schema):
    """Share identical schema subtrees in the explanatory prompt only.

    The provider's constrained decoder receives the original portable schema,
    and local validation still checks the original contract. This representation
    contains every original constraint and description. Expanding its generated
    local references reproduces the original schema exactly.
    """
    if not isinstance(schema, dict) or _has_reference_scope(schema):
        return copy.deepcopy(schema)
    counts, originals = Counter(), {}

    def identity(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def count(value):
        if isinstance(value, dict):
            key = identity(value)
            counts[key] += 1
            originals[key] = value
        return _schema_children(value, count)

    count(schema)
    shared = {key: "contract" + str(index + 1)
              for index, key in enumerate(sorted(key for key, count in counts.items()
                                                 if count > 1 and len(key) > 160))}
    if not shared:
        return copy.deepcopy(schema)

    def substitute(value):
        if isinstance(value, dict) and (name := shared.get(identity(value))):
            return {"$ref": "#/$defs/" + name}
        return _schema_children(value, substitute)

    result = _schema_children(schema, substitute)
    result["$defs"] = {name: _schema_children(originals[key], substitute) for key, name in shared.items()}
    return result if len(prompt_json(result)) < len(prompt_json(schema)) else copy.deepcopy(schema)
