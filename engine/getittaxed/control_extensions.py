"""Per-desktop application features contributed by reviewed, installed code.

Registration is an in-process Python API. There is deliberately no RPC to
install code, import a module, look up an arbitrary method or change a policy.
Both the desktop and a paired assistant enter through Application.dispatch.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import inspect
import json
import threading
from types import MappingProxyType

from .control_catalog import OPERATIONS, Operation, validate_operation
from .mcp_workspace import ToolError
from .providers import ProviderError, _validate_shape


class FeatureError(Exception):
    """Report one declared domain error without reflecting raw exception text."""


_KEYWORDS = {
    "object": {"properties", "required", "additionalProperties"},
    "array": {"items", "maxItems", "minItems"},
    "string": {"maxLength", "minLength"},
    "integer": {"minimum", "maximum"},
    "number": {"minimum", "maximum"},
    "boolean": set(),
}


def _contract(schema, *, root=True):
    """Require closed objects and use the application's existing schema checker."""
    kind = schema.get("type") if isinstance(schema, dict) else None
    if (not isinstance(kind, str) or kind not in _KEYWORDS or (root and kind != "object")
            or schema.keys() - _KEYWORDS[kind] - {"type", "enum", "description"}
            or not isinstance(schema.get("description", ""), str)):
        raise ValueError("Provide a supported typed input and result schema.")
    if kind == "object":
        fields = schema.get("properties")
        required = schema.get("required")
        if (not isinstance(fields, dict) or schema.get("additionalProperties") is not False
                or not isinstance(required, list) or not all(isinstance(k, str) and k in fields for k in required)
                or len(set(required)) != len(required)
                or not all(isinstance(k, str) and k for k in fields)):
            raise ValueError("Declare the permitted fields of each object.")
        for field in fields.values():
            _contract(field, root=False)
    if kind == "array":
        _contract(schema.get("items"), root=False)
    for lower, upper in (("minimum", "maximum"), ("minLength", "maxLength"), ("minItems", "maxItems")):
        for bound in (lower, upper):
            if bound in schema and (type(schema[bound]) not in (int, float)
                    or (lower != "minimum" and (type(schema[bound]) is not int or schema[bound] < 0))):
                raise ValueError("Provide valid numeric or length bounds.")
        if lower in schema and upper in schema and schema[lower] > schema[upper]:
            raise ValueError("Minimum exceeds maximum.")
    if "enum" in schema:
        if not isinstance(schema["enum"], list) or not schema["enum"]:
            raise ValueError("Provide permitted values.")
        for choice in schema["enum"]:
            _validate_shape(choice, schema)


class ControlExtensions:
    """Atomic operation and handler lifecycle scoped to one application."""

    def __init__(self, app):
        self._app = app
        self._lock = threading.RLock()
        self._entries = {}
        self._busy = Counter()
        self._revision = 0

    def snapshot(self):
        with self._lock:
            if not self._entries:
                return OPERATIONS
            additions = {name: deepcopy(entry[0]) for name, entry in self._entries.items()}
            return MappingProxyType({**additions, **OPERATIONS})

    def get(self, name):
        with self._lock:
            entry = self._entries.get(name)
            return deepcopy(entry[0]) if entry and name not in OPERATIONS else None

    def register(self, operation: Operation, handler):
        """Install a synchronous handler accepting (application, validated_inputs)."""
        return self._publish(operation, handler, replacing=False)

    def replace(self, operation: Operation, handler):
        """Revise the contract and implementation without changing access policy."""
        return self._publish(operation, handler, replacing=True)

    def _publish(self, operation, handler, *, replacing):
        if (type(operation) is not Operation or not callable(handler) or inspect.iscoroutinefunction(handler)
                or inspect.iscoroutinefunction(handler.__call__) or inspect.isasyncgenfunction(handler)):
            raise ValueError("Register a reviewed operation with a synchronous handler.")
        try:
            inspect.signature(handler).bind(self._app, {})
        except (ValueError, TypeError):
            raise ValueError("A feature handler must accept the application and its parameters.") from None
        try:
            operation = deepcopy(operation)
            _contract(operation.schema)
            _contract(operation.result_schema)
            validate_operation(replace(operation, revision=0) if replacing else operation)
        except (ProviderError, TypeError, RecursionError):
            raise ValueError("Provide a serializable and valid operation contract.") from None
        name = operation.name
        with self._lock:
            if name in OPERATIONS or operation.effect == "local" or "." not in name:
                raise ValueError("Choose a new, qualified application feature name.")
            if replacing != (name in self._entries):
                raise ValueError("Choose register for new features or replace for existing extensions.")
            if self._busy[name]:
                raise ValueError("Wait for active feature calls to finish.")
            if replacing:
                old = self._entries[name][0]
                if type(operation.revision) is not int or operation.revision not in (0, old.revision):
                    raise ValueError("Refresh the feature before replacing this revision.")
                policy = ("effect", "private", "network", "reversible", "paired_only")
                if any(getattr(old, key) != getattr(operation, key) for key in policy):
                    raise ValueError("An existing feature cannot change its access policy.")
            available = self.snapshot()
            pending = list(operation.dependencies)
            visited = set()
            while pending:
                dependency = pending.pop()
                if dependency == name:
                    raise ValueError("Circular feature dependencies are not supported.")
                if dependency in visited:
                    continue
                visited.add(dependency)
                related = available.get(dependency)
                if (related is None or related.effect == "local" or (related.private and not operation.private)
                        or (related.paired_only and not operation.paired_only) or (related.network and not operation.network)):
                    raise ValueError("A dependency is unavailable or needs a stronger access policy.")
                pending.extend(related.dependencies)
            self._revision += 1
            published = replace(operation, revision=self._revision)
            self._entries[name] = (published, handler)
            return deepcopy(published)

    def remove(self, name):
        with self._lock:
            if name not in self._entries or name in OPERATIONS:
                raise ValueError("Choose an installed extension.")
            if self._busy[name] or any(name in op.dependencies for op, _ in self._entries.values()):
                raise ValueError("The feature is active or required by another operation.")
            del self._entries[name]

    @contextmanager
    def _admit(self, operation):
        # Permission prompts may have taken place while the feature changed.
        # Pin the reviewed revision only during use. Never run code under the
        # registry lock or hold it while waiting for the application lock.
        name = operation.name
        with self._lock:
            entry = self._entries.get(name)
            if name in OPERATIONS or not entry or entry[0] != operation:
                raise ToolError("The operation changed. Discover its current contract before continuing.")
            self._busy[name] += 1
        try:
            yield entry
        finally:
            with self._lock:
                self._busy[name] -= 1
                if not self._busy[name]:
                    del self._busy[name]

    def dispatch_reviewed(self, operation, params):
        """Bind the permission-checked revision to ordinary application dispatch."""
        with self._admit(operation):
            return self._app.dispatch(operation.name, params)

    def invoke(self, operation, params):
        """Entry for application dispatch, including desktop-originated requests."""
        with self._admit(operation) as (current, handler):
            if current.network and self._app.store.get().get("network_mode") != "online":
                raise ToolError("This feature requires online access in your saved settings.")
            try:
                _validate_shape(params, current.schema)
                json.dumps(params, allow_nan=False)
            except (ProviderError, TypeError, ValueError):
                raise ToolError("Invalid feature parameters. Check the current input schema.") from None
            try:
                result = handler(self._app, deepcopy(params))
                _validate_shape(result, current.result_schema)
                json.dumps(result, allow_nan=False)
                return result
            except FeatureError as error:
                if error.args and isinstance(error.args[0], str) and error.args[0] in current.errors:
                    code = error.args[0]
                    raise ToolError(code + " — " + current.errors[code]) from None
            except Exception:
                pass
            raise ToolError("Feature execution or result validation failed. Check activity before retrying.")
