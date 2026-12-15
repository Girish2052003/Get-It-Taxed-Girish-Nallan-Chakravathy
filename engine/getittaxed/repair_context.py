"""Lossless bounded model retrieval over trusted local repair inputs."""

import hashlib
import json

from .config import planning_page_bytes
from .contracts import PlanError, fingerprint
from .planning_context import (
    PAGE_BYTES,
    PlanningDocuments,
    fragments,
    pack,
    request_bytes,
    wire_size,
)
from .providers import _validate_shape


def value_digest(value):
    """Fingerprint a selected receipt without materializing another complete JSON copy."""
    digest = hashlib.sha256()
    encoder = json.JSONEncoder(sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    for chunk in encoder.iterencode(value):
        digest.update(chunk.encode("utf-8"))
    return digest.hexdigest()


def json_records(value, path=(), *, limit=PAGE_BYTES):
    """Lossless locations use typed JSON paths (integer array indexes or object keys)."""
    if isinstance(value, dict):
        yield {"path": path, "type": "object", "size": len(value)}
        for key, child in value.items():
            yield from json_records(child, (*path, key), limit=limit)
    elif isinstance(value, list):
        yield {"path": path, "type": "array", "size": len(value)}
        for index, child in enumerate(value):
            yield from json_records(child, (*path, index), limit=limit)
    else:
        yield from fragments({"path": path, "value": value}, limit)


class RepairDocuments:
    def __init__(self, task, context):
        self.limit = planning_page_bytes(context.get("settings", {}))
        self.catalog = PlanningDocuments({"sheets": []}, context["inventory"], self.limit, lazy_table_details=True)
        self.values = {}
        self.page_streams = {}
        self.upstream = {**context.get("available_upstream", {}), **context.get("upstream", {})}
        index = []
        self.upstream_ids = {}
        for ident, result in self.upstream.items():
            doc = "upstream:" + fingerprint(ident)
            for key in ("value", "writes", "evidence"):
                name = doc + ":" + key
                self.values[name] = result.get(key)
                self.upstream_ids[name] = ident
            index.append(
                {
                    "task_id": ident,
                    "write_count": len(result.get("writes", [])),
                    "values": doc + ":value",
                    "targets": doc + ":writes",
                    "evidence": doc + ":evidence",
                }
            )
        self.catalog.add("verified-targets", index)
        self.required = []
        self.input = {
            "target": [task["sheet"], task["target"]],
            "sources": self.catalog.sources(),
            "verified_dependencies": self.catalog.directory("verified-targets"),
        }
        for key, value in (
            ("requirement_refs", task["requirement_refs"]),
            ("scope", context["scope"]),
            ("dependencies", task["depends_on"]),
            ("original_operation", task["operation"]),
            ("previous_failure", context.get("previous_failure")),
        ):
            doc = "repair:" + key
            # References, scope and operation are binding instructions. A large
            # previous-failure object remains optional diagnostic evidence.
            if _fits_inline(value, min(1600, self.limit // 2)):
                self.input[key] = value
            else:
                self.values[doc] = value
                self.input[key] = {"document": doc, "first_page": 1}
                if key != "previous_failure":
                    self.required.append(doc)

    def read(self, document, page):
        if not isinstance(document, str) or type(page) is not int or page < 1:
            raise PlanError("Invalid repair document or page.")
        if document not in self.values:
            return self.catalog.read(document, page)
        # Pages of a big table or evidence payload are generated on demand. Page
        # one never requires serialization of all following source records.
        position, iterator, following = self.page_streams.get(document, (0, None, None))
        if position >= page or iterator is None:
            position = 0
            iterator = iter(pack(json_records(self.values[document], limit=self.limit), self.limit))
            following = next(iterator, None)
        while position < page:
            if following is None:
                raise PlanError("Unknown repair document page.")
            current, following = following, next(iterator, None)
            position += 1
        self.page_streams[document] = (position, iterator, following)
        return {"document": document, "page": page, "has_more": following is not None, "entries": current}


def _fits_inline(value, limit=1600):
    n = 0
    encoder = json.JSONEncoder(ensure_ascii=False)
    for chunk in encoder.iterencode(value):
        n += len(chunk.encode("utf-8"))
        if n > limit:
            return False
    return True


READ = """To consult local evidence return only {read_documents:[{document,page}], notes?:short working notes}; pages are one-based. Returned entries use JSON paths and object/array sizes; oversized values use ordered JSON fragments. A page reports pages or has_more. Read source-families, family:<id>, table:<id>, source-structure:<table_id>, source-files, source-errors, verified-targets and the exact document IDs in the request or returned indexes. Source-structure links expose original heading cells and explicitly uncertain rows before section binding. Target lists, verified values and evidence are paged individually. Never treat a page as the complete audit population. For a required document, read all of its pages. Return the final requested schema when evidenced."""
READ_PROPS = {
    "read_documents": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"document": {"type": "string"}, "page": {"type": "integer"}},
            "required": ["document", "page"],
            "additionalProperties": False,
        },
    },
    "notes": {"type": "string"},
}


def paged_request(gateway, role, system, prompt, schema, documents, cursor, save, name, *, intelligence=None, deterministic=None):
    byte_limit = request_bytes(getattr(documents, "limit", PAGE_BYTES))
    contract = {
        "type": "object",
        "properties": {**schema["properties"], **READ_PROPS},
        "additionalProperties": False,
        "anyOf": [schema, {"type": "object", "properties": READ_PROPS,
                            "required": ["read_documents"], "additionalProperties": False}],
    }
    if intelligence is not None:
        from .intelligence.integration import INVESTIGATION_SCHEMA
        contract["properties"].update(INVESTIGATION_SCHEMA["properties"])
        contract["anyOf"].append(INVESTIGATION_SCHEMA)
    if deterministic is not None:
        from .modes.tools import DETERMINISTIC_TOOL_SCHEMA
        contract["properties"].update(DETERMINISTIC_TOOL_SCHEMA["properties"])
        contract["anyOf"].append(DETERMINISTIC_TOOL_SCHEMA)
    required = cursor.setdefault("required_next", {doc: 1 for doc in documents.required})
    while True:
        reads = cursor.get("reads")
        if not reads and required:
            first = next(iter(required))
            reads = [{"document": first, "page": required[first]}]
        body = dict(prompt)
        pages = []
        for request in reads or ():
            page = documents.read(request["document"], request["page"])
            pages.append(page)
            if wire_size(pages) > byte_limit // 2:
                raise PlanError("Too many repair pages in one request. Select fewer pages.")
        if pages:
            body.update(retrieved_documents=pages, working_notes=cursor.get("notes", ""))
        if required:
            body["required_pages_pending"] = required.copy()
        instruction = system + "\n" + READ
        if deterministic is not None:
            from .modes.tools import DETERMINISTIC_TOOL_LANGUAGE
            instruction += DETERMINISTIC_TOOL_LANGUAGE
            if cursor.get("deterministic_result"):
                body["requested_deterministic"] = cursor["deterministic_result"]
                body["working_notes"] = cursor.get("notes", "")
        if intelligence is not None:
            from .intelligence.integration import INVESTIGATION_LANGUAGE
            instruction += INVESTIGATION_LANGUAGE
            if cursor.get("intelligence_result"):
                body["requested_intelligence"] = cursor["intelligence_result"]
                body["working_notes"] = cursor.get("notes", "")
        total = len(instruction.encode("utf-8")) + wire_size(body) + wire_size(contract) + 70
        if total > byte_limit:
            raise PlanError("Repair request exceeds the explicit UTF-8 prompt budget.")
        response = gateway.request_json(role, instruction, body, contract, name=name)
        for page in pages:
            doc, n = page["document"], page["page"]
            if required.get(doc) == n:
                if page.get("has_more", n < page.get("pages", n)):
                    required[doc] = n + 1
                else:
                    required.pop(doc)
            if doc in documents.upstream_ids:
                ident = documents.upstream_ids[doc]
                seen = cursor.setdefault("upstream_inputs", {})
                if ident not in seen:
                    seen[ident] = value_digest(documents.upstream[ident])
        if "deterministic" in response and deterministic is not None:
            from .modes.tools import DETERMINISTIC_TOOL_SCHEMA
            _validate_shape(response, DETERMINISTIC_TOOL_SCHEMA)
            notes = response.get("notes", "")
            if wire_size(notes) > documents.limit // 2:
                raise PlanError("Deterministic tool notes exceed the context budget.")
            query_key = fingerprint(response["deterministic"])
            if cursor.get("deterministic_query") == query_key and notes == cursor.get("notes", ""):
                raise PlanError("Repeated deterministic tool request without a decision.")
            cursor.update(deterministic_query=query_key, deterministic_result=deterministic(response["deterministic"]), notes=notes)
            cursor.pop("reads", None)
            save()
            continue
        if "intelligence" in response and intelligence is not None:
            from .intelligence.integration import INVESTIGATION_SCHEMA
            _validate_shape(response, INVESTIGATION_SCHEMA)
            notes = response.get("notes", "")
            if wire_size(notes) > documents.limit // 2:
                raise PlanError("Investigation notes exceed the context budget.")
            query_key = fingerprint(response["intelligence"])
            if cursor.get("intelligence_query") == query_key and notes == cursor.get("notes", ""):
                raise PlanError("Repeated intelligence request without new evidence or a decision.")
            cursor.update(intelligence_query=query_key, intelligence_result=intelligence(response["intelligence"]), notes=notes)
            cursor.pop("reads", None)
            save()
            continue
        if "read_documents" not in response:
            if required:
                cursor.pop("reads", None)
                save()
                continue
            if role == "verifier":
                _validate_shape(response, schema)
            return response
        _validate_shape(
            response,
            {
                "type": "object",
                "required": ["read_documents"],
                "properties": READ_PROPS,
                "additionalProperties": False,
            },
        )
        next_reads = response["read_documents"]
        if not next_reads or any(type(r["page"]) is not int or r["page"] <= 0 for r in next_reads):
            raise PlanError("Select nonempty, valid one-based repair document pages.")
        notes = response.get("notes", "")
        if wire_size(notes) > documents.limit // 2:
            raise PlanError("Repair working notes exceed the context budget.")
        if reads == next_reads and cursor.get("notes", "") == notes:
            raise PlanError("Repeated repair retrieval without new evidence.")
        cursor.update(reads=next_reads, notes=notes)
        save()
