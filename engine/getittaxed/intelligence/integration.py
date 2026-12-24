"""Learning advice from current audit evidence, without changing financial truth.

This module is the boundary between the audit core and replaceable statistical
algorithms. Every output is advice. Original source populations, requirements,
money, verification, routing and attempt budgets remain owned by the core.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing, nullcontext
from decimal import Decimal, InvalidOperation
from datetime import datetime
import json
import math
import time
from pathlib import Path
import re
import sqlite3

from ..config import atomic_json
from ..run_records import read_run_record
from ..contracts import PlanError, canonical, fingerprint


POLICY = (
    "Statistical advice from the current retained evidence. Scores are not financial facts or verified probabilities. "
    "Keep every original source record and document available. Match every proposed mapping to current evidence, "
    "and independently verify every financial result. An unusual value is a review candidate, not an error. "
    "No advice authorizes changed scope, deduplication, historical amounts, relaxed checks, new providers or larger budgets."
)

INVESTIGATION_SCHEMA = {
    "type": "object", "properties": {
        "intelligence": {"type": "object", "properties": {
            "capability": {"type": "string", "enum": ["retrieval_ranking", "semantic_similarity",
                "document_classification", "spreadsheet_structure", "pattern_discovery", "anomaly_detection"]},
            "query": {"type": "string"}, "table_id": {"type": "string"}, "column": {"type": "string"}},
            "required": ["capability", "query"], "additionalProperties": False},
        "notes": {"type": "string"}}, "required": ["intelligence"], "additionalProperties": False,
}
INVESTIGATION_LANGUAGE = (
    ' You may request local statistical advice with {"intelligence":{"capability":"retrieval_ranking",'
    '"query":"current requirement wording","table_id":"optional current table","column":"optional current column"},'
    '"notes":"brief notes"}. Supported capabilities are retrieval_ranking, semantic_similarity, document_classification, '
    'spreadsheet_structure, pattern_discovery and anomaly_detection. Anomaly advice needs one table and column. '
    'Advice is a bounded sample, never proof of absence, complete source coverage or financial correctness. '
    'Continue reading original evidence and preserve every verification requirement.'
)


def agent_contract_enabled(run_dir):
    path = Path(run_dir) / "run.json"
    if not path.is_file():
        return False
    return read_run_record(path).get("agent_intelligence_contract") == 1


def investigate(service, run_dir, template, inventory, scope, request, *, phase="investigation", task_id=""):
    """Current-source, budgeted algorithm request made inside an agent inquiry."""
    from ..providers import _validate_shape
    _validate_shape({"intelligence": request}, INVESTIGATION_SCHEMA)
    if not isinstance(request.get("query"), str) or not 1 <= len(request["query"]) <= 2048:
        raise ValueError("An intelligence query needs current wording of at most 2048 characters.")
    directory = Path(run_dir)
    if service is None or not agent_contract_enabled(directory):
        return {"status": "disabled", "summary": "This retained audit has no on-demand intelligence contract."}
    if not service.config().get("enabled", True):
        return {"status": "disabled", "summary": "Optional intelligence is paused by the current privacy setting."}
    identity = {"version": 1, "run_id": directory.name, "phase": phase, "task_id": task_id,
                "template": template.get("sha256"), "source": inventory.get("sha256"), "scope": scope, "request": request}
    path = directory / "intelligence-investigations" / (fingerprint(identity) + ".json")
    if path.exists():
        envelope = json.loads(path.read_text(encoding="utf-8"))
        value = {key: item for key, item in envelope.items() if key != "sha256"}
        if envelope.get("sha256") != fingerprint(value) or envelope.get("identity") != identity:
            raise PlanError("The retained investigation receipt failed its integrity check.")
        return envelope["result"]
    company = scope.get("company") or ""
    options = {}
    record_path = directory / "run.json"
    if record_path.is_file():
        record = read_run_record(record_path)
        if record.get("execution_mode_contract") == 1 and scope.get("branch"):
            options["branch"] = scope["branch"]
    snapshot = service.pin(directory.name, company=company, **options)
    config = snapshot["config"]
    if not config.get("enabled", True):
        return {"status": "disabled", "summary": "Optional learning is disabled for this audit."}
    maximum, text_limit = config["max_items"], config.get("max_text_chars", 2048)
    selected = inventory
    if request.get("table_id"):
        table = next((item for item in inventory.get("tables", []) if item["id"] == request["table_id"]), None)
        if table is None:
            raise ValueError("Choose a table in this audit's current source catalogue.")
        # A query-specific subpopulation never replaces the complete catalogue.
        selected = {**inventory, "root": str(inventory.get("root", "")) + "#table:" + table["id"],
                    "tables": [table], "files": [item for item in inventory.get("files", []) if table["id"] in item.get("table_ids", [])]}
    evidence = _current_evidence(selected, maximum, config.get("sample_rows_per_table", 32), text_limit,
        config.get("max_numeric_groups", 8), store=getattr(service, "store", None),
        scope=snapshot.get("scope", {}).get("key"), config=config)
    capability = request["capability"]
    payload = {"query": request["query"]}
    if capability in {"retrieval_ranking", "semantic_similarity"}:
        from .source_index import SourceIndex
        indexed = (SourceIndex(service.store).search(selected, request["query"], scope=snapshot["scope"]["key"], maximum=maximum)
                   if getattr(service, "store", None) and snapshot.get("scope", {}).get("key") else [])
        candidates = {item["id"]: item for item in [*indexed, *evidence["tables"]]}
        payload["items"] = list(candidates.values())[:maximum]
    elif capability == "document_classification":
        payload["items"] = evidence["documents"]
    elif capability == "anomaly_detection":
        if not request.get("table_id") or not request.get("column"):
            raise ValueError("Anomaly advice needs one current table and one column so units remain separate.")
        observations = evidence["numeric"].get((request["table_id"], request["column"]), [])
        payload["items"] = [{"id": row["id"], "features": {"observed_value": row["value"]},
                             "evidence": {"table_id": request["table_id"], "row": row["row"]}} for row in observations]
        payload["values"] = [row["value"] for row in observations]
    else:
        payload["items"] = evidence["rows"]
        if capability == "pattern_discovery":
            payload["transactions"] = [row["tokens"] for row in evidence["rows"]]
        elif len({row["table_id"] for row in evidence["rows"]}) > 1:
            raise ValueError("Spreadsheet sequence advice needs one current table; choose its table_id.")
        else:
            segments = []
            for row in evidence["rows"]:
                if not segments or row["row"] != segments[-1][-1]["row"] + 1:
                    segments.append([])
                segments[-1].append(row)
            payload["items"] = max(segments, key=len, default=[])
    result = _optional(service.request, capability, payload, company=company, run_id=directory.name,
        evidence_ids=[str(value) for value in (template.get("sha256"), inventory.get("sha256")) if value],
        request_id=fingerprint(identity), snapshot=snapshot)
    compact = _compact_decision(capability, result, payload.get("items", []),
        context={"task_id": task_id, "phase": phase, "on_demand": True})
    response = {**compact, "sampling": evidence["sampling"], "advisory_only": True,
                "complete_source_catalogue_still_required": True, "financial_authority": False}
    envelope = {"identity": identity, "result": response}
    atomic_json(path, {**envelope, "sha256": fingerprint(envelope)})
    return response


def _bounded_int(config, name, default, minimum=1, maximum=100000):
    value = config.get(name, default)
    if type(value) is not int or not minimum <= value <= maximum:
        return default
    return value


def _optional(call, *args, **kwargs):
    """An optional learner must not take away an otherwise valid audit."""
    try:
        return call(*args, **kwargs)
    except Exception as exc:
        return {"status": "fallback", "reason": "Optional intelligence unavailable: " + type(exc).__name__}


def memory_features(hint, *, template=None, inventory=None, relevance=None):
    """Answer-free features shared by memory training and inference."""
    pattern = hint.get("pattern", hint.get("payload", {}).get("pattern", {}))
    features = {
        "layer": hint.get("layer", ""),
        "trust": hint.get("trust", ""),
        "scope": hint.get("scope", "company"),
        "basis": hint.get("basis", hint.get("payload", {}).get("basis", "")),
        "kind": pattern.get("kind", "") if isinstance(pattern, dict) else "",
        "style": bool(isinstance(pattern, dict) and pattern.get("style")),
        "correction": hint.get("layer") == "corrective",
        "fresh_binding_required": bool(isinstance(pattern, dict) and pattern.get("fresh_binding_required")),
    }
    # Grammar tokens, not arbitrary source/report/correction prose. The memory
    # boundary has already validated this finite, answer-free pattern language.
    def grammar(value):
        if isinstance(value, dict):
            for key, child in value.items():
                features["grammar:" + key] = features.get("grammar:" + key, 0) + 1
                grammar(child)
        elif isinstance(value, list):
            for child in value:
                grammar(child)
        elif isinstance(value, str):
            features["token:" + value] = features.get("token:" + value, 0) + 1
    grammar(pattern)
    if relevance is not None:
        features["relevance"] = str(relevance)
    if template is not None:
        features["current_sheet_count"] = len(template.get("sheets", []))
        features["current_has_formulas"] = any(c.get("formula") for s in template.get("sheets", []) for c in s.get("cells", []))
    if inventory is not None:
        features["current_table_count"] = len(inventory.get("tables", []))
    return features


def rank_memory(service, candidates, template, inventory, scope, run_id=None, *, snapshot=None):
    """Rerank only candidates already admitted by the old memory trust gate."""
    original = list(candidates)
    if service is None or not original:
        return original, None
    company = (scope.get("company") or "") if isinstance(scope, dict) else ""
    items = [{"id": hint["id"], "features": memory_features(hint, template=template, inventory=inventory,
              relevance=hint.get("relevance"))} for _, hint in original]
    if snapshot is None and run_id:
        snapshot = _optional(service.pin, run_id, company=company)
    response = _optional(service.request, "memory_ranking", {"items": items}, company=company,
                         run_id=run_id or "", evidence_ids=[item["id"] for item in items], snapshot=snapshot)
    # An untrained text similarity score cannot silently replace the established
    # fallback. Promotion is the learning service's independently checked gate.
    if response.get("status") != "executed" or not response.get("model_versions"):
        return original, None
    scores = response.get("scores")
    if (not isinstance(scores, list) or len(scores) != len(original)
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in scores)):
        return original, None
    ranked = [item for _, item in sorted(zip(scores, original), key=lambda pair: (pair[0], pair[1][0]), reverse=True)]
    return ranked, {"decision_id": response.get("decision_id"), "algorithms": response.get("algorithms", []),
                    "model_versions": response.get("model_versions"), "purpose": "rank_eligible_historical_hints"}


def approved_memory_feedback(service, entries):
    """Approval teaches a preference, never a new verified financial label."""
    requests = []
    if service is None:
        return []
    for entry in entries:
        if (entry.get("state") != "active" or entry.get("trust") not in {"user_approved", "engine_verified"}
                or entry.get("layer") not in {"procedural", "semantic", "corrective"}):
            continue
        requests.append(("memory_ranking", memory_features(entry), 1,
            {"company": entry.get("company") or "", "evidence_ids": [entry["id"]], "source": "approved_preference",
             "branch": entry.get("provenance", {}).get("branch") or "",
             "run_id": "approval:" + entry["id"] + ":" + str(entry["version"]),
             "feedback_id": "memory-approval:" + entry["id"] + ":" + str(entry["version"]),
             "metadata": {"label_meaning": "user_approved_historical_hint", "financial_correctness_claim": False}}))
    return _feedback_batch(service, requests, defer_training=True)


def _feedback_batch(service, requests, *, defer_training=False):
    """Record every label, considering training once per capability/company."""
    from .store import LearningStore
    last = {(capability, options.get("company", ""), options.get("branch", "")): index
            for index, (capability, features, label, options) in enumerate(requests)}
    store = getattr(service, "store", None)
    with store.feedback_connections() if isinstance(store, LearningStore) else nullcontext():
        return [_optional(service.record_feedback, capability, features, label, **options,
                          **({"defer_training": True} if defer_training else {}),
                          auto_train=index == last[(capability, options.get("company", ""), options.get("branch", ""))])
                for index, (capability, features, label, options) in enumerate(requests)]


def invalidate_memory_feedback(service, evidence_ids):
    if service is None or not evidence_ids:
        return {"status": "disabled"}
    # A deidentified global hint may have been used in several company models.
    # Empty company means all company scopes in this user/organization namespace.
    return _optional(service.invalidate_evidence, list(evidence_ids), company="")


def task_features(task, inventory=None):
    operation = task.get("operation", {})
    features = {"kind": task.get("kind", operation.get("type", "")),
                "dependency_count": len(task.get("depends_on", [])),
                "requirement_count": len(task.get("requirement_refs", [])),
                "filter_count": len(operation.get("filters", [])),
                "group_count": len(operation.get("group_by", [])),
                "column_count": len(operation.get("columns", [])),
                "has_relation": bool(operation.get("relation")),
                "has_expression": bool(operation.get("expression"))}
    if inventory is not None:
        tables = inventory.get("tables", [])
        features["source_table_count"] = len(tables)
        features["source_row_count"] = sum(t.get("row_count", 0) for t in tables if type(t.get("row_count", 0)) is int)
    return features


def _query(template, maximum):
    pieces, size = [], 0
    for sheet in template.get("sheets", []):
        for entries, field in ((sheet.get("instructions", []), "text"), (sheet.get("cells", []), "value")):
            for entry in entries:
                value = entry.get(field)
                if isinstance(value, str) and value.strip():
                    part = value[:max(0, maximum - size)]
                    pieces.append(part)
                    size += len(part) + 1
                    if size >= maximum:
                        return " ".join(pieces)[:maximum]
    return " ".join(pieces)


def _numeric(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite():
            return None
        approximate = float(number)
        return approximate if math.isfinite(approximate) else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _bounded_text(values, maximum):
    pieces, remaining = [], maximum
    for value in values:
        if value is None or remaining <= 0:
            continue
        part = str(value)[:remaining]
        pieces.append(part)
        remaining -= len(part) + 1
        if remaining <= 0:
            break
    return " ".join(pieces)[:maximum]


def _row_features(values, unavailable=()):
    return {"columns": len(values), "missing": sum(v is None or v == "" for v in values.values()),
            "numeric_cells": sum(k not in unavailable and _numeric(v) is not None for k, v in values.items()),
            "unavailable_cells": len(unavailable)}


def _table_features(table):
    return {"column_count": len(table.get("columns", [])), "row_count": table.get("row_count", 0),
            "ambiguous_structure": table.get("metadata", {}).get("ambiguous_structure_count", 0),
            "native_table": bool(table.get("metadata", {}).get("native_name"))}


def _document_features(file):
    return {"extension": Path(str(file.get("path", ""))).suffix.casefold(),
            "table_count": len(file.get("table_ids", [])), "read_error": bool(file.get("error"))}


def _source_row(table, record, text_limit, maximum, numeric_groups=8):
    values = record.get("values", {})
    unavailable = record.get("evidence", {}).get("unavailable_fields", {})
    features = _row_features(values, unavailable)
    numbers = {}
    for key, value in values.items():
        if key not in unavailable and (number := _numeric(value)) is not None:
            numbers[str(key)] = number
        if len(numbers) >= numeric_groups:
            break
    return {"id": fingerprint([table["id"], table.get("sha256"), record.get("row")]),
            "text": _bounded_text(values.values(), text_limit), "features": features,
            "feature_signature": fingerprint(features), "table_id": table["id"], "row": record.get("row"),
            "evidence": {"table_id": table["id"], "row": record.get("row")},
            "role": record.get("evidence", {}).get("row_role", "detail"),
            "numeric_values": numbers,
            "tokens": [str(k) for k, v in list(values.items())[:maximum] if v is not None and v != ""]}


def _current_evidence(inventory, maximum, per_table, text_limit, numeric_groups=8, *, store=None, scope=None, config=None):
    """Representative bounded advice with persistent rotation when a store exists."""
    from .source_index import SourceIndex, reservoir, spread_indices
    config = config or {}
    def file_item(file, index):
        return {"id": "file:" + str(index), "text": str(file.get("path", ""))[:text_limit],
                "evidence": {"source_path": str(file.get("path", ""))[:text_limit]},
                "features": _document_features(file)}
    def table_item(table):
        return {"id": str(table["id"]), "text": _bounded_text([table.get("sheet"), *table.get("columns", [])], text_limit),
                "evidence": {"table_id": str(table["id"])}, "features": _table_features(table)}
    def row_item(table, record):
        return _source_row(table, record, text_limit, maximum, numeric_groups)
    if store is not None and scope:
        try:
            value = SourceIndex(store).sample(inventory, scope=scope, maximum=maximum, per_table=per_table,
                text_limit=text_limit, config=config, row_builder=row_item, table_builder=table_item, file_builder=file_item)
        except Exception as exc:
            value = {"documents": [], "tables": [], "rows": [], "sampling": {
                "method": "unavailable", "row_limit": maximum, "per_table_limit": per_table,
                "rows_examined": 0, "rows_selected": 0, "catalogue_rows": sum(
                    item.get("row_count", 0) for item in inventory.get("tables", []) if type(item.get("row_count", 0)) is int),
                "catalogue_tables": len(inventory.get("tables", [])), "tables_examined": 0,
                "complete": False, "read_errors": [{"reason": type(exc).__name__}], "financial_population_changed": False}}
    else:
        # Lightweight nonpersistent adapters still get whole-catalogue strata.
        from ..sources import iter_records
        import itertools
        files, tables = inventory.get("files", []), inventory.get("tables", [])
        chosen = [tables[i] for i in spread_indices(len(tables), maximum)]
        rows, errors, scanned = [], [], 0
        budget = config.get("source_scan_rows", 4096)
        quota = max(1, min(per_table, maximum // max(1, len(chosen))))
        for table in chosen:
            if scanned >= budget or len(rows) >= maximum:
                break
            try:
                sample, count = reservoir(itertools.islice(iter_records(inventory, table["id"]), budget - scanned),
                                          min(quota, maximum - len(rows)), table["id"])
                scanned += count
                rows.extend(row_item(table, record) for record in sorted(sample, key=lambda x: x.get("row", 0)))
            except Exception as exc:
                errors.append({"table_id": table["id"], "reason": type(exc).__name__})
        available = sum(t.get("row_count", 0) for t in tables if type(t.get("row_count", 0)) is int)
        value = {"documents": [file_item(files[i], i) for i in spread_indices(len(files), maximum)],
                 "tables": [table_item(table) for table in chosen], "rows": rows,
                 "sampling": {"method": "stratified_reservoir", "row_limit": maximum,
                              "per_table_limit": per_table, "rows_examined": scanned, "rows_selected": len(rows),
                              "catalogue_rows": available, "catalogue_tables": len(tables), "tables_examined": len(chosen),
                              "complete": scanned == available and len(chosen) == len(tables) and not errors,
                              "read_errors": errors, "financial_population_changed": False}}
    numeric = defaultdict(list)
    for row in value["rows"]:
        for column, number in row.get("numeric_values", {}).items():
            key = (str(row["table_id"]), column)
            if key in numeric or len(numeric) < numeric_groups:
                numeric[key].append({"id": row["id"], "value": number, "row": row["row"]})
    value["numeric"] = numeric
    value["sampling"]["numeric_group_limit"] = numeric_groups
    return value


def _compact_decision(capability, result, input_items=(), *, context=None):
    value = {"capability": capability, "status": result.get("status", "fallback"),
             "decision_id": result.get("decision_id"), "algorithms": result.get("algorithms", []),
             "model_versions": result.get("model_versions", {}), "summary": str(result.get("summary", result.get("reason", "")))[:400]}
    inputs = {item["id"]: item for item in input_items if isinstance(item, dict) and isinstance(item.get("id"), str)}
    identifiers = set(inputs)
    ranking = result.get("ranking", [])
    if isinstance(ranking, list):
        value["ranked_candidates"] = [ident for ident in ranking if isinstance(ident, str) and ident in identifiers][:12]
        scores = result.get("scores", [])
        score_by_id = dict(zip(inputs, scores)) if isinstance(scores, list) and len(scores) == len(inputs) else {}
        value["score_kind"] = result.get("score_kind", "algorithm_score")
        value["candidate_evidence"] = []
        for ident in value["ranked_candidates"][:6]:
            candidate = {"id": ident}
            if inputs[ident].get("evidence"):
                candidate["reference"] = inputs[ident]["evidence"]
            score = score_by_id.get(ident)
            if type(score) in {int, float} and math.isfinite(score):
                candidate["statistical_score"] = score
            value["candidate_evidence"].append(candidate)
        # A classified spreadsheet row/document needs its proposed label, not
        # only a confidence ordering. Retain aligned labels for investigation.
        predictions = []
        for outcome in result.get("results", []):
            output = outcome.get("output", {})
            labels, ids = output.get("labels"), outcome.get("item_ids", list(inputs))
            if not isinstance(labels, list) or len(labels) != len(ids):
                continue
            selected = [{"id": ident, "label": str(label)[:256]} for ident, label in zip(ids, labels)
                        if ident in value["ranked_candidates"][:6]]
            if selected:
                predictions.append({"algorithm_id": outcome["algorithm_id"], "labels": selected})
        if predictions:
            value["predictions"] = predictions
    if context:
        value["context"] = context
    return value


def retained_audit_intelligence(service, run_dir, template, inventory, scope, settings, *, phase="planning", tasks=None,
                                foreground_deadline=None, progress=None):
    """Run actual current-evidence algorithms and pin bounded advice for resume.

    The retained envelope includes all action receipts; the smaller prompt view
    refers to this evidence and keeps complete original source documents usable.
    """
    if service is None or not service.config().get("enabled", True):
        return None
    directory = Path(run_dir)
    identity = {"schema": 1, "template": template.get("sha256"), "source": inventory.get("sha256"),
                "scope": scope, "phase": phase, "tasks": fingerprint(tasks or [])}
    path = directory / "intelligence-context" / (fingerprint(identity) + ".json")
    if path.exists():
        envelope = json.loads(path.read_text(encoding="utf-8"))
        unsigned = {k: v for k, v in envelope.items() if k != "sha256"}
        if envelope.get("identity") != identity or envelope.get("sha256") != fingerprint(unsigned):
            raise PlanError("The retained intelligence context failed its audit integrity check.")
        return envelope["advice"]
    # Old audits have accepted prompts under the old contract. An upgrade is
    # not permission to inject fresh context into those retained approvals.
    record_path = directory / "run.json"
    branch_options = {}
    if record_path.exists():
        record = read_run_record(record_path)
        if not record.get("intelligence_contract"):
            return None
        if record.get("execution_mode_contract") and scope.get("branch"):
            branch_options["branch"] = scope["branch"]
    if progress is not None:
        progress("Pinning current local intelligence configuration.")
    snapshot = _optional(service.pin, directory.name, company=scope.get("company") or "", **branch_options)
    config = snapshot.get("config")
    if (snapshot.get("status") == "fallback" or not isinstance(config, dict)
            or not config.get("enabled", True)):
        envelope = {"identity": identity, "advice": None}
        atomic_json(path, {**envelope, "sha256": fingerprint(envelope)})
        return None
    maximum = _bounded_int(config, "max_items", 256, maximum=10000)
    per_table = _bounded_int(config, "sample_rows_per_table", 32, maximum=10000)
    text_limit = _bounded_int(config, "max_text_chars", 2048, maximum=100000)
    numeric_groups = _bounded_int(config, "max_numeric_groups", 8, maximum=128)
    if progress is not None:
        progress("Sampling current evidence for advisory learning; all financial records remain in scope.")
    evidence = _current_evidence(inventory, maximum, per_table, text_limit, numeric_groups,
        store=getattr(service, "store", None), scope=snapshot.get("scope", {}).get("key"), config=config)
    query = _query(template, text_limit)
    actions = []
    deferred = defaultdict(int)
    company = scope.get("company") or ""
    base_evidence = [str(x) for x in (template.get("sha256"), inventory.get("sha256")) if x]
    def ask(capability, payload, context=None):
        if progress is not None:
            progress("Checking local advisory capability: " + capability.replace("_", " ") + ".")
        # Advisory algorithms are not a precondition for compiling the complete
        # financial population. Respect both the aggregate foreground budget and
        # each admitted algorithm's own runtime cap. No fabricated ranking.
        if foreground_deadline is not None and time.monotonic() >= foreground_deadline:
            deferred[capability] += 1
            return {"status": "deferred", "ranking": []}
        request_id = fingerprint([directory.name, snapshot.get("scope"), identity, capability, context, payload])
        response = _optional(service.request, capability, payload, company=company, run_id=directory.name,
            evidence_ids=base_evidence, request_id=request_id, snapshot=snapshot)
        action = _compact_decision(capability, response, payload.get("items", []), context=context)
        actions.append(action)
        if progress is not None:
            progress("Local advisory capability completed: " + capability.replace("_", " ") + ".")
        return response
    docs, tables, rows = evidence["documents"], evidence["tables"], evidence["rows"]
    if docs:
        ask("document_classification", {"items": docs, "query": query})
        ask("reliability", {"items": docs, "values": [int(item["features"]["read_error"]) for item in docs]},
            {"observations": "current_source_read_errors", "financial_accuracy": "not_established"})
    if tables:
        payload = {"items": tables, "query": query}
        ask("retrieval_ranking", payload)
        ask("semantic_similarity", payload)
    if rows:
        structural = [{"id": row["id"], "text": row["text"], "features": row["features"],
                       "evidence": {"table_id": row["table_id"], "row": row["row"]}} for row in rows]
        segments = []
        for item in structural:
            reference = item["evidence"]
            previous = segments[-1][-1]["evidence"] if segments else None
            if (previous is None or previous["table_id"] != reference["table_id"]
                    or type(previous["row"]) is not int or type(reference["row"]) is not int
                    or reference["row"] != previous["row"] + 1):
                segments.append([])
            segments[-1].append(item)
        for segment in segments:
            ask("spreadsheet_structure", {"items": segment},
                {"row_roles_are_suggestions": True, "table_id": segment[0]["evidence"]["table_id"],
                 "sequence_order": "contiguous_physical_source_rows"})
        ask("pattern_discovery", {"items": structural, "transactions": [row["tokens"] for row in rows]})
    # Match current wording to current labels; an algorithm may suggest a match
    # but never establishes company aliases or financial join cardinality.
    labels = {}
    sampled_tables = {item["id"] for item in evidence["tables"]}
    for table in inventory.get("tables", []):
        if str(table.get("id")) not in sampled_tables:
            continue
        for column in table.get("columns", []):
            labels.setdefault(str(column), None)
            if len(labels) >= maximum:
                break
        if len(labels) >= maximum:
            break
    words = re.findall(r"\w+", query, flags=re.UNICODE)
    pairs = []
    for label in labels:
        width = max(1, len(re.findall(r"\w+", label, flags=re.UNICODE)))
        for position in range(max(0, len(words) - width + 1)):
            pairs.append([label, " ".join(words[position:position + width])])
            if len(pairs) >= maximum:
                break
        if len(pairs) >= maximum:
            break
    if pairs:
        ask("entity_resolution", {"items": [{"id": "label:" + str(i), "text": left + " " + right,
                                              "evidence": {"left": left, "right": right}}
                                             for i, (left, right) in enumerate(pairs)], "pairs": pairs},
            {"matches_require_current_evidence": True})
    for (table, column), observations in list(evidence["numeric"].items())[:numeric_groups]:
        if len(observations) < 2:
            continue
        payload = {"items": [{"id": row["id"], "features": {"observed_value": row["value"]},
                              "evidence": {"table_id": table, "row": row["row"]}} for row in observations],
                   "values": [row["value"] for row in observations]}
        context = {"table_id": table, "column": column, "sample_count": len(observations),
                   "population": "selected_source_sample", "no_financial_result": True}
        ask("anomaly_detection", payload, context)
        ask("temporal_change", payload, {**context, "sequence_order": "source_record_order_not_calendar_time"})
    task_items = [{"id": task["id"], "features": task_features(task, inventory),
                   "text": " ".join(str(r.get("text", "")) for r in task.get("requirement_refs", []))[:text_limit]}
                  for task in (tasks or [])[:maximum]]
    ordering = []
    if task_items:
        payload = {"items": task_items, "query": query}
        response = ask("task_ordering", {**payload, "goal": "longest_ready_task_first"})
        allowed = {item["id"] for item in task_items}
        ordering = list(dict.fromkeys(x for x in response.get("ranking", []) if isinstance(x, str) and x in allowed))
        ask("repair_ranking", payload)
        ask("online_prediction", payload)
    workers = settings.get("max_workers", 1)
    if type(workers) is int and workers > 0:
        worker_items = [{"id": str(n), "features": {"workers": n, "source_tables": len(tables),
                        "source_rows": evidence["sampling"]["catalogue_rows"], "task_count": len(tasks or [])}}
                        for n in range(1, min(workers, maximum) + 1)]
        ask("workload_prediction", {"items": worker_items}, {"upper_bound": workers, "applied": False})
    profiles = [{"id": p["id"], "text": str(p.get("model", ""))[:text_limit],
                 "features": {"protocol": p.get("protocol", ""), "max_output_tokens": p.get("max_output_tokens", 0)}}
                for p in settings.get("profiles", [])[:maximum] if isinstance(p, dict) and isinstance(p.get("id"), str)]
    if profiles:
        ask("provider_ranking", {"items": profiles, "query": query}, {"configured_profiles_only": True, "routing_changed": False})
    advice = {"schema": 1, "enabled": True, "policy": POLICY, "actions": actions, "sampling": evidence["sampling"],
              "task_ordering": ordering, "snapshot": snapshot, "source_sha256": inventory.get("sha256"),
              "template_sha256": template.get("sha256"), "phase": phase}
    if foreground_deadline is not None:
        advice["foreground_budget"] = {"deferred_actions": sum(deferred.values()), "by_capability": dict(deferred),
                                       "financial_population_changed": False}
    if settings.get("execution_mode_contract") == 1:
        if progress is not None:
            progress("Recording current ALIA context and authorized background preparation.")
        try:
            cognitive = service.cognitive
            captured = cognitive.capture(company=company, branch=scope.get("branch") or "",
                inventory=inventory, template=template, execution_mode=settings["execution_mode"],
                expected_scope=snapshot["scope"]["key"])
            advice["alia"] = {"capture": captured, "snapshot": cognitive.snapshot({"company": company,
                "branch": scope.get("branch") or "", "execution_mode": settings["execution_mode"],
                "expected_scope": snapshot["scope"]["key"]}), "financial_authority": False}
            from .alia.operational_runtime import OperationalRuntime
            advice["alia"]["source_preparation"] = OperationalRuntime(service).register_selected_source(
                run_id=directory.name, company=company, branch=scope.get("branch") or "",
                expected_scope=snapshot["scope"]["key"])
        except Exception as exc:
            advice["alia"] = {"status": "unavailable", "reason": str(exc)[:500], "financial_authority": False}
    envelope = {"identity": identity, "advice": advice}
    atomic_json(path, {**envelope, "sha256": fingerprint(envelope)})
    return advice


def prompt_advice(advice, maximum=4096):
    """Bound a prompt view without treating omitted advice as missing evidence."""
    if not isinstance(advice, dict) or not advice.get("enabled"):
        return None
    sampling = {k: v for k, v in advice.get("sampling", {}).items() if k != "read_errors"}
    sampling["read_error_count"] = len(advice.get("sampling", {}).get("read_errors", []))
    result = {"schema": 1, "policy": POLICY, "actions": [], "sampling": sampling,
              "advisory_only": True, "complete_source_catalogue_still_required": True,
              "omitted_action_count": len(advice.get("actions", []))}
    # Executed, source-linked results take prompt space before abstentions.
    # The retained envelope keeps every complete action and decision receipt.
    actions = advice.get("actions", [])
    for action in sorted(actions, key=lambda item: item.get("status") != "executed"):
        compact = {key: action[key] for key in ("capability", "status", "decision_id", "algorithms", "score_kind", "context") if key in action}
        candidates = action.get("candidate_evidence", [])[:2]
        if candidates:
            compact["candidate_evidence"] = candidates
        if action.get("predictions"):
            compact["predictions"] = [{**item, "labels": item["labels"][:2]} for item in action["predictions"][:2]]
        candidate = {**result, "actions": [*result["actions"], compact],
                     "omitted_action_count": result["omitted_action_count"] - 1}
        if len(canonical(candidate).encode("utf-8")) > maximum:
            continue
        result = candidate
    alia = advice.get("alia", {})
    capture = alia.get("capture", {})
    discovery = capture.get("discovery", {})
    if discovery.get("status") == "available":
        compact = {"financial_authority": False, "snapshot": alia.get("snapshot"),
                   "discovery": {key: discovery[key][:2] for key in ("source_candidates", "requirement_candidates")
                                 if isinstance(discovery.get(key), list)}}
        candidate = {**result, "alia": compact}
        if len(canonical(candidate).encode("utf-8")) <= maximum:
            result = candidate
    return result


def _task_durations(directory, scope):
    """Read recorded wall time; do not time another execution or infer CPU use."""
    database = directory.parent.parent / "audit.db"
    totals, starts = defaultdict(float), {}
    branch = json.dumps([scope.get("company"), scope.get("branch")], ensure_ascii=False)
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT ts,task_id,kind,json_extract(data,'$.attempt') FROM audit_events "
                              "WHERE run=? AND branch=? AND task_id IS NOT NULL ORDER BY seq", (directory.name, branch))
            for timestamp, task, kind, attempt in rows:
                if not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
                    continue
                key = (task, attempt)
                if kind == "attempt.started":
                    starts[key] = timestamp
                elif kind in {"attempt.verified", "attempt.failed"} and key in starts:
                    duration = timestamp - starts.pop(key)
                    if duration >= 0 and math.isfinite(duration):
                        totals[task] += duration
                elif kind in {"attempt.paused", "attempt.interrupted"}:
                    starts.pop(key, None)
    except (OSError, sqlite3.Error, ValueError):
        return {}
    return dict(totals)


def _verified_source_features(task, inventory):
    """Examples from source bindings and physical rows already verified by core.

    A document's label is its observed use in this task, not a universal invoice
    or ledger class. Unused sources are not automatically negative examples.
    """
    from ..sources import iter_records
    from ..relations import schema_family_id
    tables = {table["id"]: table for table in inventory.get("tables", [])}
    file_for_table = {identity: file for file in inventory.get("files", []) for identity in file.get("table_ids", [])}
    seen = set()
    def bindings(node):
        if isinstance(node, dict):
            identities = [node["table_id"]] if node.get("table_id") in tables else []
            if node.get("family_id"):
                identities.extend(ident for ident, table in tables.items() if schema_family_id(table) == node["family_id"])
            for ident in identities:
                key = (ident, fingerprint(node.get("header", {})))
                if key not in seen:
                    seen.add(key)
                    yield tables[ident], node
            for key, child in node.items():
                if key not in {"population_exclusions", "header", "requirement", "requirement_refs"}:
                    yield from bindings(child)
        elif isinstance(node, list):
            for child in node:
                yield from bindings(child)
    for table, binding in bindings(task.get("operation", {})):
        identity = table["id"]
        file = file_for_table.get(identity)
        if file:
            yield "document_classification", _document_features(file), task.get("kind", "unresolved"), \
                  "document:" + identity, {"label_meaning": "source_used_by_verified_task_kind"}
        yield "retrieval_ranking", _table_features(table), 1, "retrieved:" + identity, \
              {"label_meaning": "source_used_in_independently_verified_task"}
        header = binding.get("header", {})
        declarations = [header, *header.get("preamble", [])] if isinstance(header, dict) else []
        wanted = {decl["row"]: decl["mode"] for decl in declarations
                  if isinstance(decl, dict) and type(decl.get("row")) is int and decl.get("mode") in {"header", "record"}}
        if wanted:
            for record in iter_records(inventory, identity):
                row = record.get("row")
                if row in wanted:
                    yield "spreadsheet_structure", _row_features(record.get("values", {}), record.get("evidence", {}).get("unavailable_fields", {})), \
                          wanted.pop(row), "row:" + identity + ":" + str(row), \
                          {"label_meaning": "exact_physical_row_role_from_verified_grounded_declaration",
                           "sequence_id": identity, "sequence_position": row}
                if not wanted:
                    break
        for field_map in (binding.get("fields", {}), binding.get("scope_fields", {})):
            if not isinstance(field_map, dict):
                continue
            for logical, physical in field_map.items():
                if not isinstance(logical, str) or not isinstance(physical, str) or physical not in table.get("columns", []):
                    continue
                left, right = set(re.findall(r"\w+", logical.casefold())), set(re.findall(r"\w+", physical.casefold()))
                features = {"left_length": len(logical), "right_length": len(physical),
                            "same_text": logical.casefold() == physical.casefold(),
                            "word_overlap": len(left & right) / max(1, len(left | right))}
                yield "entity_resolution", features, 1, "mapping:" + fingerprint([identity, logical, physical]), \
                      {"label_meaning": "current_field_binding_used_in_verified_task"}
    for exclusion in task.get("operation", {}).get("population_exclusions", []):
        if not isinstance(exclusion, dict) or exclusion.get("reason") != "different_dataset":
            continue
        identities = [exclusion["table_id"]] if exclusion.get("table_id") in tables else []
        if exclusion.get("family_id"):
            identities.extend(ident for ident, table in tables.items() if schema_family_id(table) == exclusion["family_id"])
        for identity in identities:
            yield "retrieval_ranking", _table_features(tables[identity]), 0, "excluded:" + identity, \
                  {"label_meaning": "different_dataset_exclusion_accepted_by_independent_current_checks"}


def _attribute_verified_sources(service, directory, company, tasks, inventory, evidence_ids, config):
    """Link ranked current candidates to this run's independently checked bindings."""
    if not hasattr(service, "orchestrator") or not hasattr(service, "store"):
        return []
    scope = service.store.scope(company, config)["key"]
    with service.store.db() as db:
        decisions = [{"id": row[0], **json.loads(row[1])} for row in db.execute(
            "SELECT id,payload FROM events WHERE scope=? AND kind='decision' AND json_extract(payload,'$.run_id')=?",
            (scope, directory.name))]
    outcomes = []
    for task in tasks:
        used_tables, excluded_tables = set(), set()
        for capability, _, label, key, _ in _verified_source_features(task, inventory):
            if capability != "retrieval_ranking":
                continue
            if label == 1:
                used_tables.add(key.removeprefix("retrieved:"))
            elif label == 0:
                excluded_tables.add(key.removeprefix("excluded:"))
        for decision in decisions:
            if not decision.get("candidate_evidence"):
                continue
            used, excluded = [], []
            for identity, reference in decision["candidate_evidence"].items():
                # Table selection is the verified event. A high-ranked row in a
                # used table has not thereby been proved relevant or correct.
                if "row" in reference or "table_id" not in reference:
                    continue
                if reference["table_id"] in used_tables:
                    used.append(identity)
                if reference["table_id"] in excluded_tables:
                    excluded.append(identity)
            if used:
                outcomes.append(_optional(service.orchestrator.attribute_outcome, decision["id"],
                    company=company, run_id=directory.name, task_id=task["id"], used_candidate_ids=used,
                    excluded_candidate_ids=excluded, evidence_ids=evidence_ids, config=config))
    return outcomes


def record_verified_audit_feedback(service, validated, entries):
    """Bridge only MemoryStore's authenticated execution/publication result."""
    if service is None or validated is None:
        return {"recorded": 0, "reason": "intelligence_unavailable"}
    current = service.config()
    if not current.get("enabled", True) or not current.get("auto_learn", True):
        return {"recorded": 0, "reason": "paused_by_current_privacy_setting"}
    directory, record, template, inventory, manifest, branches, verified_hashes = validated
    requests, attributions = [], []
    by_company = defaultdict(list)
    for entry in entries:
        if entry.get("trust") == "engine_verified" and entry.get("state") == "active":
            by_company[entry.get("company") or ""].append(entry)
    for scope, tasks, repairs, report, digest in branches:
        company = scope.get("company") or ""
        request_start = len(requests)
        from .store import normalized
        owned = [entry for entry in by_company.get(company, []) if not entry.get("provenance", {}).get("branch")
                 or normalized(entry["provenance"]["branch"]) == normalized(scope.get("branch") or "")]
        evidence_ids = [entry["id"] for entry in owned] + ["run:" + directory.name]
        for entry in owned:
            if entry.get("layer") not in {"procedural", "semantic", "corrective"}:
                continue
            requests.append(("memory_ranking", memory_features(entry, template=template, inventory=inventory), 1,
                {"company": company, "run_id": directory.name, "evidence_ids": evidence_ids, "source": "verified_outcome",
                 "feedback_id": "verified-memory:" + directory.name + ":" + entry["id"],
                 "metadata": {"label_meaning": "method_from_independently_verified_current_audit", "historical_values_are_not_inputs": True}}))
        repair_ids = {task["id"] for task in repairs}
        durations = _task_durations(directory, scope)
        for task in tasks:
            features = task_features(task, inventory)
            for capability, label, meaning in (("online_prediction", 1, "independent_execution_and_publication_verified"),
                                               ("repair_ranking", int(task["id"] in repair_ids), "verified_after_repair"),
                                               ("reliability", 1, "independent_checks_passed")):
                requests.append((capability, features, label,
                    {"company": company, "run_id": directory.name, "evidence_ids": evidence_ids, "source": "verified_outcome",
                     "feedback_id": f"verified-task:{directory.name}:{fingerprint(scope)}:{task['id']}:{capability}",
                     "metadata": {"label_meaning": meaning, "current_source_sha256": inventory.get("sha256")}}))
            if durations.get(task["id"], 0) > 0:
                requests.append(("task_ordering", features, durations[task["id"]],
                    {"company": company, "run_id": directory.name, "evidence_ids": evidence_ids, "source": "observed_operation",
                     "feedback_id": f"task-duration:{directory.name}:{fingerprint(scope)}:{task['id']}",
                     "metadata": {"label_meaning": "completed_attempts_wall_seconds", "not_cpu_seconds": True}}))
            for capability, source_features, label, key, metadata in _verified_source_features(task, inventory):
                requests.append((capability, source_features, label,
                    {"company": company, "run_id": directory.name, "evidence_ids": evidence_ids, "source": "verified_outcome",
                     "feedback_id": f"verified-source:{directory.name}:{fingerprint(scope)}:{task['id']}:{key}",
                     "metadata": {**metadata, "query_id": task["id"]}}))
        attribution_config = record.get("intelligence_config") or service.config()
        if record.get("execution_mode_contract") and scope.get("branch"):
            attribution_config = {**attribution_config, "_scope_branch": scope["branch"]}
        attributions.extend(_attribute_verified_sources(service, directory, company, tasks, inventory, evidence_ids, attribution_config))
        elapsed = record.get("elapsed_seconds")
        if manifest.get("finished_at") and record.get("invocation_started_at"):
            try:
                elapsed = float(elapsed or 0) + (datetime.fromisoformat(manifest["finished_at"]) -
                          datetime.fromisoformat(record["invocation_started_at"])).total_seconds()
            except (TypeError, ValueError):
                elapsed = None
        if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) and math.isfinite(elapsed) and elapsed > 0:
            features = {"workers": record.get("settings", {}).get("max_workers", 1), "task_count": len(tasks),
                        "source_tables": len(inventory.get("tables", [])),
                        "source_rows": sum(t.get("row_count", 0) for t in inventory.get("tables", []) if type(t.get("row_count", 0)) is int)}
            requests.append(("workload_prediction", features, elapsed,
                {"company": company, "run_id": directory.name, "evidence_ids": evidence_ids, "source": "observed_operation",
                 "feedback_id": "verified-duration:" + directory.name + ":" + fingerprint(scope),
                 "metadata": {"label_meaning": "whole_run_observed_seconds", "not_per_task_or_branch_time": True}}))
        if record.get("execution_mode_contract") and scope.get("branch"):
            for _, _, _, options in requests[request_start:]:
                options["branch"] = scope["branch"]
                options["feedback_id"] += ":branch:" + fingerprint(scope["branch"])
    results = _feedback_batch(service, requests, defer_training=True)
    recorded = sum(result.get("status") == "recorded" for result in results)
    return {"recorded": recorded, "observations": len(results), "reason": "validated_local_outcomes_only",
            "attributed_decisions": sum(item.get("status") == "recorded" for item in attributions),
            "attribution": "verified_candidate_use_or_explicit_verified_exclusion_only",
            "causal_improvement_claim": False}
