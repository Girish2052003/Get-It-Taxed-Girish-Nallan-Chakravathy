"""Current-catalog field binding; ML ranks candidates but cannot authorize them."""
from __future__ import annotations

from collections import defaultdict
import copy
import re

from ..relation_schema import schema_family_id, source_labels
from ..sources import iter_records
from .language import RuleError, field_key, normalized


SCOPE_HEADINGS = {
    "company": {"company", "company name", "organization", "organisation"},
    "branch": {"branch", "branch name"},
    "date": {"date", "transaction date", "document date", "posting date"},
}
GENERIC_SOURCE = {"source", "sources", "current source", "current sources", "records", "current records", "all records", "all source records", "all source files", "source records"}


def scoped_guidance(guidance, scope):
    if not isinstance(guidance, dict):
        return guidance
    from ..intelligence.store import normalized
    branch = scope.get("branch") or ((scope.get("branches") or [None])[0] if len(scope.get("branches") or []) == 1 else None)
    return {**guidance, "hints": [hint for hint in guidance.get("hints", []) if not hint.get("branch")
                                 or branch and normalized(hint["branch"]) == normalized(branch)]}


def approved_labels(guidance):
    out = []
    if not isinstance(guidance, dict) or not guidance.get("enabled"):
        return out
    for hint in guidance.get("hints", []):
        if hint.get("trust") not in {"user_approved", "engine_verified"}:
            continue
        for label in hint.get("labels", []):
            if label.get("mapping_kind") in {"field", "scope"}:
                out.append({**copy.deepcopy(label), "memory_id": hint.get("id"), "memory_version": hint.get("version")})
    return out


def plain_first_row(table):
    """Eligibility only. Never remove this record without user's authorization."""
    meta = table.get("metadata", {})
    first = meta.get("header_candidate") or {}
    fields = table["columns"]
    return (meta.get("format") in {"csv", "tsv", "xls", "xlsb", "xlsx", "xlsm", "ods", "spreadsheetml"}
            and not meta.get("native_range") and not meta.get("preamble") and not meta.get("generated_headings")
            and not first.get("unavailable_cells") and not first.get("formulas") and first.get("row") == 1
            and meta.get("structural_counts") == {"ambiguous_header": 1}
            and len(fields) > 0 and table.get("row_count", 0) > 1 and first.get("values") == fields
            and all(isinstance(field, str) and field.strip() for field in fields)
            and len({field_key(field) for field in fields}) == len(fields)
            and meta.get("column_positions") == {field: n for n, field in enumerate(fields, 1)})


class SourceBinder:
    def __init__(self, inventory, scope, *, guidance=None, advice=None, cancel=None):
        self.inventory, self.scope = inventory, scope
        self.labels = approved_labels(scoped_guidance(guidance, scope))
        self.advice = advice or {}
        self.cancel = cancel
        self.receipts = []
        self._receipt_keys = set()
        self._indexed_table = None
        self.rankings = {}
        self.intelligence_decisions = []
        for action in self.advice.get("actions", []):
            if action.get("status") != "executed" or action.get("capability") not in {"retrieval_ranking", "semantic_similarity", "document_classification"}:
                continue
            for position, identifier in enumerate(action.get("ranked_candidates", [])):
                self.rankings[identifier] = min(position, self.rankings.get(identifier, position))
            if action.get("ranked_candidates"):
                self.intelligence_decisions.append({key: copy.deepcopy(action[key]) for key in ("capability", "decision_id", "algorithms", "model_versions") if key in action})

    def _active(self):
        if self.cancel is not None and self.cancel.is_set():
            raise InterruptedError("Deterministic source binding was cancelled; completed task checkpoints are retained.")

    def bind_field(self, logical, table, aliases=None, *, dimension=None):
        self._active()
        original = logical
        aliases = aliases or {}
        canonical = {}
        for key, value in aliases.items():
            if canonical.setdefault(field_key(key), value) != value:
                raise RuleError("contradictory", "Conflicting current field aliases for " + key)
        explicit = field_key(logical) in canonical
        logical = canonical.get(field_key(logical), logical)
        # Index a current physical schema once, preserving all collisions.
        # Keep only the active table so catalog size does not dictate memory.
        if self._indexed_table is not table:
            self._literal, self._keys = defaultdict(list), defaultdict(list)
            for field in table["columns"]:
                self._literal[normalized(field)].append(field)
                self._keys[field_key(field)].append(field)
            self._indexed_table = table
        exact = self._literal.get(normalized(logical))
        if not exact:
            exact = self._keys.get(field_key(logical), [])
        basis, memory = "current_explicit_alias" if explicit else "current_exact_heading", None
        if not exact and not explicit:
            headers = self._keys.keys()
            choices = []
            for label in self.labels:
                matching = (label["mapping_kind"] == "scope" and label["logical"] == dimension if dimension else
                            label["mapping_kind"] == "field" and field_key(label["logical"]) == field_key(original))
                stated = {field_key(field) for field in label.get("schema_headers", [])}
                if matching and (not stated or stated == headers):
                    for field in table["columns"]:
                        if normalized(field) == normalized(label["physical"]):
                            choices.append((field, label))
            exact = sorted({field for field, _ in choices})
            if len(exact) == 1:
                memory = next(label for field, label in choices if field == exact[0])
                basis = "approved_mapping_rebound_to_current_schema"
        if len(exact) != 1:
            raise RuleError("ambiguous" if exact else "missing", f"The current catalog cannot uniquely bind field {original!r}.", candidates=exact)
        receipt = {"logical": original, "physical": exact[0], "table_id": table["id"], "basis": basis}
        if memory:
            receipt.update(memory_id=memory.get("memory_id"), memory_version=memory.get("memory_version"))
        if table["id"] in self.rankings:
            receipt["candidate_rank"] = self.rankings[table["id"]]
            receipt["intelligence_decisions"] = copy.deepcopy(self.intelligence_decisions)
            receipt["candidate_scope"] = "advice ranked inspection only; all compatible current populations checked"
        if not self.receipts:
            self._receipt_keys.clear()
        key = (table["id"], original, exact[0], basis, receipt.get("memory_id"), receipt.get("memory_version"))
        if key not in self._receipt_keys:
            self._receipt_keys.add(key)
            self.receipts.append(receipt)
        return exact[0]

    def _metadata_scope(self, table, dimension, date_basis=None):
        if dimension == "date":
            labels = {"period", "report period", "reporting period", "sample period", "as of", "as at", "snapshot date", "closing date"}
        else:
            labels = SCOPE_HEADINGS[dimension]
        candidates = []
        for row in table.get("metadata", {}).get("preamble", []):
            values = row.get("values", [])
            for index, value in enumerate(values):
                if not isinstance(value, str):
                    continue
                pair = re.fullmatch(r"([^:]+):\s*(.+)", value.strip())
                if pair and field_key(pair[1]) in labels:
                    prefix = value[:value.index(":")+1]
                    locator = {"kind": "preamble", "row": row["row"], "column": index+1, "prefix": prefix}
                elif field_key(value) in labels and index+1 < len(values) and isinstance(values[index+1], str) and values[index+1].strip():
                    locator = {"kind": "preamble", "row": row["row"], "column": index+2}
                else:
                    continue
                if dimension == "date":
                    name = field_key(pair[1] if pair else value)
                    locator["mode"] = "as_of_start" if date_basis == "snapshot_start" else "as_of_end" if date_basis == "snapshot_end" else "interval" if "period" in name else "as_of"
                candidates.append(locator)
        if len(candidates) > 1:
            raise RuleError("ambiguous", "The source has multiple possible metadata declarations for " + dimension)
        return candidates[0] if candidates else None

    def _scope_fields(self, table, requested, mapping, date_basis=None):
        bound, evidence = {}, {}
        for dimension in ("company", "branch", "date"):
            if dimension == "date" and date_basis == "validity":
                if "date" in requested:
                    raise RuleError("contradictory", "A validity interval cannot also bind one master-row date.")
                continue
            if dimension in requested:
                logical = requested[dimension]
                physical = self.bind_field(logical, table, dimension=dimension)
            else:
                special = {"snapshot date", "as of date", "closing date"} if dimension == "date" and date_basis in {"snapshot_start", "snapshot_end"} else set()
                choices = [field for field in table["columns"] if field_key(field) in special]
                if not choices:
                    choices = [field for field in table["columns"] if field_key(field) in SCOPE_HEADINGS[dimension]]
                if not choices:
                    choices = []
                    try:
                        physical = self.bind_field(dimension, table, dimension=dimension)
                        logical = physical
                        choices = [physical]
                    except RuleError:
                        pass
                if len(choices) > 1:
                    raise RuleError("ambiguous", f"Multiple current columns could bind {dimension}; a current mapping is required.", candidates=choices)
                if not choices:
                    locator = self._metadata_scope(table, dimension, date_basis)
                    if locator is not None:
                        evidence[dimension] = locator
                        continue
                    if (dimension == "company" and self.scope.get("company") or
                        dimension == "branch" and (self.scope.get("branch") or self.scope.get("branches")) or
                        dimension == "date" and (self.scope.get("period_start") or self.scope.get("period_end"))):
                        raise RuleError("ambiguous", f"The current source has no uniquely evidenced {dimension} scope binding.")
                    continue
                physical = logical = choices[0]
            # Reuse an existing logical name for the same physical cell.
            logical = next((name for name, value in mapping.items() if value == physical), logical)
            if logical in mapping and mapping[logical] != physical:
                raise RuleError("ambiguous", "A scope mapping collides with a different required financial field.")
            mapping[logical] = physical
            bound[dimension] = logical
        return bound, evidence

    @staticmethod
    def _label(table, title):
        for kind in ("native_name", "sheet", "header", "preamble"):
            for value in source_labels(table, kind):
                if normalized(value) == normalized(title):
                    return {"kind": kind, "value": value}
        return None

    def bind(self, fields, intent, requirement_refs):
        self._active()
        fields = list(dict.fromkeys(fields))
        title = intent.get("source")
        title = None if normalized(title or "") in GENERIC_SOURCE else title
        candidates, failures, labels = [], [], {}
        tables = self.inventory.get("tables", [])
        for table in sorted(tables, key=lambda item: (self.rankings.get(item["id"], len(self.rankings)), item["id"])):
            self._active()
            if table.get("metadata", {}).get("record_type", "table") != "table":
                continue
            label = self._label(table, title) if title else None
            if title and not label:
                continue
            try:
                mapping = {field: self.bind_field(field, table, intent.get("aliases")) for field in fields}
                from ..predicate_tree import filter_fields, filter_leaves
                for population, selection in intent.get("source_selections", {}).items():
                    if self._label(table, population):
                        clauses = [*selection.get("filters", []), *(filter_leaves(selection["where"]) if "where" in selection else [])]
                        for field in {field for clause in clauses for field in filter_fields(clause)} | set(selection.get("deduplicate_by", [])):
                            mapping.setdefault(field, self.bind_field(field, table, intent.get("aliases")))
                date_basis = intent.get("date_basis", "transaction")
                date_population = None
                for population, mode in intent.get("date_basis_by_source", {}).items():
                    if self._label(table, population):
                        if date_population is not None and date_basis != mode:
                            raise RuleError("contradictory", "The source has conflicting current snapshot boundaries.")
                        date_basis, date_population = mode, population
                requested = dict(intent.get("scope_fields", {}))
                for population, dimensions in intent.get("scope_fields_by_source", {}).items():
                    if self._label(table, population):
                        for dimension, field in dimensions.items():
                            if dimension in requested and requested[dimension] != field:
                                raise RuleError("contradictory", "Source-specific scope mapping conflicts with the current general mapping.")
                            requested[dimension] = field
                if intent.get("validity_master"):
                    if date_basis != "transaction":
                        raise RuleError("contradictory", "A validity interval cannot also select one snapshot.")
                    date_basis = "validity"
                scope_fields, scope_evidence = self._scope_fields(table, requested, mapping, date_basis)
                # Row count still retains a real current physical population.
                # An empty field map is invalid and must not invent a dummy key.
                if not mapping:
                    mapping.update({field: field for field in table["columns"]})
                node = {"type": "source", "table_id": table["id"], "fields": mapping, "scope_fields": scope_fields}
                date_format = intent.get("date_format")
                for population, declared_format in intent.get("date_format_by_source", {}).items():
                    if self._label(table, population):
                        if date_format and date_format != declared_format:
                            raise RuleError("contradictory", "The source has conflicting current date formats.")
                        date_format = declared_format
                if date_format:
                    node["date_format"] = date_format
                if scope_evidence:
                    node["scope_evidence"] = scope_evidence
                if date_basis in {"snapshot_start", "snapshot_end"}:
                    declarations = [item for item in intent.get("date_basis_declarations", []) if item["mode"] == date_basis and item.get("source") == date_population]
                    ref = next((ref for ref in requirement_refs if any(item["text"] in ref["text"] for item in declarations)), None)
                    if not ref:
                        raise RuleError("missing", "The snapshot boundary lacks its exact current requirement citation.")
                    node["date_basis"] = {"mode": date_basis, "requirement": ref, **({"source": date_population} if date_population else {})}
                metadata = table.get("metadata", {})
                if metadata.get("unresolved_population_ranges"):
                    raise RuleError("unsupported", "The source population depends on unexecuted calculations or external refreshes.")
                eligible = plain_first_row(table) if metadata.get("ambiguous_structure_count") else False
                confirmed = (intent.get("_first_row_headings") is True and eligible
                             and intent.get("header_row") is None and not intent.get("detail_fields"))
                if confirmed or intent.get("header_row") is not None:
                    header = metadata.get("header_candidate") or {}
                    if header.get("row") != (1 if confirmed else intent["header_row"]):
                        raise RuleError("contradictory", "The stated source header row does not match the retained physical candidate.")
                    record = next((record for record in iter_records(self.inventory, table["id"]) if record["row"] == header["row"]), None)
                    if record is None:
                        raise RuleError("processing_failure", "The current source header record is unavailable.")
                    positions = metadata.get("column_positions", {})
                    cells = [{"column": positions[field], "value": value} for field, value in record["values"].items()
                             if value not in (None, "") and field in positions]
                    if confirmed:
                        # Keep the actual operation citation. The separate run commitment
                        # supplies the row decision, never synthetic workbook text.
                        ref = next(iter(requirement_refs), None)
                    else:
                        citation = r"header row is\s+" + str(intent["header_row"]) + r"\b"
                        ref = next((r for r in requirement_refs if re.search(citation, r["text"], re.I)), None)
                    if not ref or len(cells) != sum(value not in (None, "") for value in record["values"].values()):
                        raise RuleError("ambiguous", "The exact header layout lacks a complete current citation and physical cell map.")
                    node["header"] = {"mode": "header", "row": header["row"], "cells": sorted(cells, key=lambda item: item["column"]), "requirement": ref}
                if intent.get("detail_fields"):
                    detail = intent["detail_fields"]
                    for field in detail:
                        mapping.setdefault(field, self.bind_field(field, table, intent.get("aliases")))
                    ref = next((ref for ref in requirement_refs if "detail records have" in ref["text"].casefold()), None)
                    if not ref:
                        raise RuleError("ambiguous", "The structural detail identifiers lack a current requirement citation.")
                    node["detail_key"] = {"fields": detail, "include_roles": ["ambiguous_summary", "ambiguous_section", "ambiguous_header"],
                                          "exclude_roles": [], "requirement": ref}
                if metadata.get("ambiguous_structure_count") and not (node.get("header") or node.get("detail_key")):
                    if eligible:
                        raise RuleError("ambiguous", "Confirm row 1 as column names only if it contains no transactions. Then start a new audit.")
                    raise RuleError("ambiguous", "The source contains possible titles, repeated headings or totals. Check which rows are records.")
                candidates.append((table, node))
                if label:
                    labels[table["id"]] = label
            except RuleError as exc:
                failures.append((table["id"], exc))
        if not candidates:
            if failures:
                priority = {"processing_failure": 0, "unsupported": 1, "contradictory": 2, "ambiguous": 3, "missing": 4}
                table_id, error = min(failures, key=lambda value: priority.get(value[1].category, 5))
                raise RuleError(error.category, str(error), candidates=[{"table_id": table_id, "reason": str(error)}])
            if self.inventory.get("errors") or any(item.get("status") not in {"indexed", "text_only", "archive", "ok", "cached", "non_source"} for item in self.inventory.get("files", [])):
                raise RuleError("processing_failure", "Source retrieval contains unreadable or unsupported files; absence of the requested evidence is not established.")
            raise RuleError("missing", "No current source population contains the complete named fields and required scope.")
        # Do not silently drop a compatible population whose scope or structure
        # was rejected. The shared whole-catalog coverage check adds another guard.
        related_failures = [entry for entry in failures if entry[1].category != "missing"]
        if related_failures:
            table_id, error = related_failures[0]
            raise RuleError(error.category, "A possible source partition remains unresolved: " + str(error), candidates=[table_id])
        if len(candidates) > 1:
            if intent.get("inferred_layout"):
                pages = defaultdict(set)
                for table, _ in candidates:
                    pages[table.get("path")].add(table.get("sheet"))
                if any(len(sheets) > 1 for sheets in pages.values()):
                    raise RuleError("ambiguous", "Several sheets in the same file match these headings. "
                                    "Name the source sheet or specify a combined population.",
                                    candidates=[table["id"] for table, _ in candidates])
            families = {schema_family_id(table) for table, _ in candidates}
            native_names = {table.get("metadata", {}).get("native_name") for table, _ in candidates}
            if len(families) > 1 and not (title or normalized(intent.get("source", "")) in GENERIC_SOURCE):
                raise RuleError("ambiguous", "Multiple differing source schemas match; their union needs a current population declaration.", candidates=[table["id"] for table, _ in candidates])
            if len({name for name in native_names if name}) > 1 and not title:
                raise RuleError("ambiguous", "Multiple native datasets match; choose their current dataset name or an explicit union.", candidates=[table["id"] for table, _ in candidates])
            hashes = defaultdict(list)
            for table, _ in candidates:
                if table.get("sha256"):
                    hashes[(table["sha256"], table.get("sheet"), table.get("metadata", {}).get("native_name"))].append(table["id"])
            if any(len(ids) > 1 for ids in hashes.values()):
                raise RuleError("ambiguous", "Repeated source exports require an explicit population decision; transaction duplicates are not silently removed.")
            columns = set(candidates[0][1]["fields"])
            if any(set(node["fields"]) != columns for _, node in candidates):
                raise RuleError("ambiguous", "The candidate partitions do not have the same complete logical field and scope population.")
            relation = {"type": "union", "inputs": [node for _, node in candidates]}
        else:
            relation = candidates[0][1]
        exclusions = []
        if title:
            selected_table = candidates[0][0]
            selected = {**labels[selected_table["id"]], "table_id": selected_table["id"], "term": title}
            ref = next((ref for ref in requirement_refs if title.casefold() in ref["text"].casefold()), None)
            if ref:
                selected_ids = {table["id"] for table, _ in candidates}
                for table in tables:
                    if (table["id"] in selected_ids
                            or table.get("metadata", {}).get("record_type", "table") != "table"):
                        continue
                    # A different-dataset exclusion must compare like labels.
                    # Non-tabular text and absent labels cannot supply negative
                    # classification evidence. The catalogue gate still checks
                    # every unaccounted compatible financial population.
                    kind = selected["kind"]
                    alternatives = [value for value in source_labels(table, kind)
                                    if isinstance(value, str) and value.strip()
                                    and normalized(value) != normalized(title)]
                    if alternatives:
                        exclusions.append({"table_id": table["id"], "reason": "different_dataset", "requirement": ref,
                                           "selected": selected, "candidate": {"kind": kind, "value": alternatives[0]}})
        for population, selection in intent.get("source_selections", {}).items():
            matches = [bool(self._label(table, population)) for table, _ in candidates]
            if any(matches):
                if not all(matches):
                    raise RuleError("ambiguous", "A source-specific filter addresses only part of a union; name that complete input explicitly.")
                stage = {"type": "project", "input": relation,
                         "columns": [{"heading": field, "field": field} for field in candidates[0][1]["fields"]],
                         **{key: copy.deepcopy(selection[key]) for key in ("filters", "where", "deduplicate_by") if key in selection}}
                formats = {node.get("date_format") for _, node in candidates}
                if len(formats) == 1 and next(iter(formats)):
                    stage["date_format"] = next(iter(formats))
                relation = stage
        return relation, exclusions
