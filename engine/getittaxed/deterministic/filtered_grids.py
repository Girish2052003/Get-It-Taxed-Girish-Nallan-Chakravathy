"""Reconstruct a blank grid's literal selection before execution and readback."""
from collections import Counter
import re

from openpyxl.utils.cell import coordinate_to_tuple

from ..contracts import PlanError, canonical, query_is_tabular
from .keyed_rows import _external_settings, external_condition, verify_source_scope
from .language import AGG_PATTERN, aggregate, field_key
from .source_binding import plain_first_row


def check_grid_context(task, policy, has_template):
    """Include a retained grid's anchor even after a proposed scalar repair."""
    if (task.get("deterministic") or {}).get("filtered_grid"):
        return True
    sheet = task.get("sheet")
    if not sheet or not task.get("target"):
        return False
    if not query_is_tabular(task["operation"]) and not any(
            b.get("task_id") == task.get("id") for b in (policy or {}).get("table_bands", [])):
        return False
    if has_template:
        return True
    # Low-level standalone arithmetic calls may have no workbook, but a
    # cross-sheet grid citation must never be accepted without its original.
    refs = task.get("requirement_refs", [])
    return (any(ref.get("sheet") == sheet for ref in refs)
            and any(ref.get("sheet") != sheet for ref in refs))


def _headings(cells, sheet):
    """Recover the entire last populated row, including uncited columns."""
    last, row = 0, {}
    for (owner, addr), cell in cells.items():
        if owner != sheet or not cell.get("address") or cell.get("value") is None and not cell.get("formula"):
            continue
        r, c = coordinate_to_tuple(addr)
        if r > last:
            last, row = r, {}
        if r == last:
            row[c] = cell
    if len(row) < 2 or any(c.get("formula") or not isinstance(c.get("value"), str)
                           or "=" in c["value"] or ":" in c["value"] for c in row.values()):
        return None
    return last, sorted(row), [{"sheet": sheet, "cell": row[c]["address"], "text": row[c]["value"]}
                              for c in sorted(row)]


def _check_leaf(leaf, candidates, required, refs, inventory):
    if (leaf.get("type") != "source" or set(leaf) - {"type", "table_id", "fields", "scope_fields", "header"}
            or not isinstance(leaf.get("fields"), dict)):
        raise PlanError("A selected grid requires an unmodified source table.")
    verify_source_scope(leaf, inventory)
    fields = leaf["fields"]
    if set(fields) != required | set(leaf.get("scope_fields", {}).values()) or any(
            field_key(field) != field_key(fields[field]) for field in required):
        raise PlanError("The selection or grid fields differ from the physical source.")
    if inventory is None:
        return  # Final workbook formula review has only the snapshot and input policy.
    if len(candidates) != 1 or candidates[0]["id"] != leaf.get("table_id"):
        raise PlanError("The grid must match a single complete source population.")
    table, = candidates
    counts = Counter(field_key(name) for name in table["columns"])
    if any(counts[field_key(field)] != 1 or fields[field] not in table["columns"] for field in required):
        raise PlanError("The selected source fields must resolve uniquely.")
    if "header" in leaf:
        expected = {"mode": "header", "row": 1, "requirement": refs[0],
                    "cells": [{"column": i, "value": v} for i, v in enumerate(table["columns"], 1)]}
        if not plain_first_row(table) or leaf["header"] != expected:
            raise PlanError("The source header differs from the original grid's physical headings.")


def verify_filtered_grid(task, cells, policy, inventory):
    """Recover the control even if the operation, citations and compiler tag all omit it."""
    from ..execution import static_input_allowed

    sheet, op = task["sheet"], task["operation"]
    marked = (task.get("deterministic") or {}).get("filtered_grid")
    if not marked and not any(owner != sheet for owner, _ in cells):
        return
    headings = _headings(cells, sheet)
    if not headings:
        if marked:
            raise PlanError("The selected output grid is no longer empty.")
        return
    row, positions, refs = headings
    target = coordinate_to_tuple(task["target"])
    if target != (row + 1, positions[0]):
        if marked or any(b.get("task_id") == task.get("id") and (b["row"], b["column"]) == (row+1, positions[0])
                         for b in (policy or {}).get("table_bands", [])):
            raise PlanError("The output must start directly under the selected grid.")
        return
    root = op.get("relation", {})
    leaf = root.get("input", {}) if root.get("type") == "group" else root
    tables = [t for t in (inventory or {}).get("tables", [])
              if t.get("metadata", {}).get("record_type", "table") == "table"]
    schemas = [{field_key(name) for name in t["columns"]} for t in tables]
    available = {name for schema in schemas for name in schema}
    if inventory is None:
        available = {field_key(name) for name in leaf.get("fields", {}).values()}
    labels, measures, columns, required = [], [], [], set()
    for ref in refs:
        title = ref["text"].strip()
        column = {"field": title, "heading": title}
        if field_key(title) in available:
            labels.append(title)
            required.add(title)
        elif re.match(r"(?:" + AGG_PATTERN + r")(?:\s+of\s+|\s*\()", title, re.I):
            spec = aggregate(title)
            if not spec:
                raise PlanError("The selected grid has an uncertain reduction.")
            measures.append({"heading": title, **spec})
            column["value_type"] = "decimal"
            if "field" in spec:
                required.add(spec["field"])
        elif not marked:
            return  # Not a complete plain grid.
        else:
            raise PlanError("A selected grid field no longer exists.")
        columns.append(column)
    names = {field_key(name) for name in required}
    matches = [t for t, schema in zip(tables, schemas) if names <= schema]
    fields = ({field_key(name) for t in matches for name in t["columns"]} if inventory is not None else available)
    settings = _external_settings(cells, sheet, fields)
    if settings == [] and not marked:
        return
    if not settings or len(settings) != 1 or any(
            owner != sheet and not cell.get("formula") and isinstance(cell.get("value"), str)
            and external_condition(cell["value"], fields) for (owner, _), cell in cells.items()):
        raise PlanError("A selected grid needs one unambiguous literal setting.")
    label, value = settings[0]
    originals = [*refs, label, value]
    if (Counter(map(canonical, task.get("requirement_refs", []))) != Counter(map(canonical, originals)) or any(
            not static_input_allowed(ref["sheet"], ref["cell"], policy) or
            cells[ref["sheet"], ref["cell"]].get("instruction_texts") for ref in originals)):
        raise PlanError("The selected grid must cite its original fixed headings, setting and value.")
    field = label["text"].strip()
    _check_leaf(leaf, matches, required | {field}, refs, inventory)
    filters = [{"field": field, "op": "eq", "value": value["text"], "value_type": "exact"}]
    expected = {"type": "table", "include_headers": False, "column_offsets": [c - positions[0] for c in positions],
                "columns": columns, "filters": filters, "partial_output_contract": 1, "relation": leaf}
    if measures:
        if not labels or [c["heading"] for c in columns[:len(labels)]] != labels:
            raise PlanError("Grouping headings must precede all requested measures.")
        expected.update(filters=[], relation={"type": "group", "input": leaf, "group_by": labels,
                                              "measures": measures, "filters": filters, "partial_measure_contract": 1})
    if task["kind"] != "table" or canonical(op) != canonical(expected):
        raise PlanError("The operation does not preserve the selected rows, columns or measures.")
