"""Explicit, source-bound interpretations of ordinary inferred heading rows.

Exact citation and cell matching prove the provenance of a declaration. They do
not prove natural-language entailment: the ordinary planner/reviewer remains
responsible for whether the current instruction calls a row a header or record.
No declaration is manufactured from an inferred label or a source filename.
"""

import math

from .contracts import canonical, fingerprint, named, require, valid_citation_location
from .relation_schema import RelationError, demand

MAX_HEADER_LAYOUTS = 64


def _row_shape(row):
    require(isinstance(row, dict) and set(row) == {"row", "cells"}
            and type(row["row"]) is int and row["row"] > 0,
            "A source-header row requires its positive physical row and exact cells")
    cells = row["cells"]
    require(isinstance(cells, list) and bool(cells), "A source-header row needs every occupied physical cell")
    for cell in cells:
        require(isinstance(cell, dict) and set(cell) == {"column", "value"}
                and type(cell["column"]) is int and 1 <= cell["column"] <= 16384,
                "A source-header cell requires its physical column and literal value")
        value = cell["value"]
        require(type(value) in (str, int, float, bool) and value != ""
                and (type(value) is not float or math.isfinite(value)),
                "A source-header binding requires a current literal cell value")
    columns = [cell["column"] for cell in cells]
    require(columns == sorted(set(columns)), "Source-header cells must have unique ordered physical columns")


def _layout_shape(rule):
    require(isinstance(rule, dict) and {"mode", "row", "cells"} <= set(rule)
            and set(rule) <= {"mode", "row", "cells", "preamble"}, "Invalid source-header layout")
    require(rule["mode"] in ("header", "record"), "Source-header mode must be header or record")
    _row_shape({"row": rule["row"], "cells": rule["cells"]})
    earlier = rule.get("preamble", [])
    require(isinstance(earlier, list), "Source-header preamble must list exact physical rows")
    for row in earlier:
        require(isinstance(row, dict) and set(row) == {"row", "cells", "mode"}
                and row["mode"] in ("header", "record"),
                "Each preceding source row requires its own explicit header or record mode")
        _row_shape({"row": row["row"], "cells": row["cells"]})
    numbers = [row["row"] for row in earlier]
    require(numbers == sorted(set(numbers)) and all(row < rule["row"] for row in numbers),
            "Source-header preamble rows must be unique, ordered and before the bound candidate")


def validate_header(rule):
    require(isinstance(rule, dict) and "requirement" in rule, "Invalid source-header decision")
    if "layouts" in rule:
        require(set(rule) == {"layouts", "requirement"} and isinstance(rule["layouts"], list)
                and 1 <= len(rule["layouts"]) <= MAX_HEADER_LAYOUTS,
                f"A source-header decision permits between one and {MAX_HEADER_LAYOUTS} explicit layouts")
        layouts = rule["layouts"]
    else:
        layouts = [{key: value for key, value in rule.items() if key != "requirement"}]
    for layout in layouts:
        _layout_shape(layout)
    require(len({fingerprint(layout) for layout in layouts}) == len(layouts),
            "Duplicate source-header layouts do not establish separate interpretations")
    ref = rule["requirement"]
    require(isinstance(ref, dict) and named(ref.get("sheet")) and named(ref.get("text"))
            and valid_citation_location(ref), "A source-header decision needs an original requirement citation")


def check_header_grounding(rule, context, requirement_refs):
    from . import execution as ev

    validate_header(rule)
    ref = rule["requirement"]
    location = ref.get("instruction_id") or ref["cell"].upper()
    cell = ev._template_cells(context).get((ref["sheet"], location), {})
    policy = ev.load_cell_input_policy(context)
    demand(ref in requirement_refs and (
        ref["text"] in cell.get("instruction_texts", []) or (
            str(cell.get("value")) == ref["text"] and not cell.get("formula")
            and ev.static_input_allowed(ref["sheet"], location, policy))),
        "ungrounded_requirement", "Source-header citation differs from this task's original requirement")


def candidate_cells(table, record):
    """Capture all physical cells, including columns omitted by a logical map."""
    candidate = table.get("metadata", {}).get("header_candidate")
    if not candidate or record["row"] > candidate["row"]:
        return {}
    positions = table["metadata"].get("column_positions", {})
    cells = []
    for field in table["columns"]:
        value = record["values"].get(field)
        if value is not None and value != "":
            position = positions.get(field)
            demand(type(position) is int and position > 0, "input_integrity",
                   "An inferred source-header cell has no physical column")
            cells.append({"column": position, "value": value})
    cells.sort(key=lambda cell: cell["column"])
    demand(len({cell["column"] for cell in cells}) == len(cells), "input_integrity",
           "An inferred source-header row has overlapping physical columns")
    return {"source_header_cells": cells,
            "source_header_unavailable": record["evidence"].get("unavailable_fields", {})}


def _bindings(table, mapped, rule):
    _layout_shape(rule)
    metadata = table.get("metadata", {})
    candidate = metadata.get("header_candidate", {})
    demand(not metadata.get("native_range") and candidate.get("row") == rule["row"],
           "contradictory", "The source-header decision does not bind this captured ordinary-grid candidate")
    preceding = {item["row"] for item in metadata.get("preamble", [])}
    if metadata.get("preamble_storage") == "records":
        # Long prefixes are kept in the original row stream. Like shorter
        # prefixes, require physical membership, role and exact cell evidence.
        preceding = {r["row"] for r in mapped if r["row"] < rule["row"]
                     and r["evidence"].get("row_role") == "ambiguous_section"}
        demand(len(preceding) == metadata.get("preamble_count"),
               "input_integrity", "The retained preamble is incomplete")
    demand(all(item["row"] in preceding for item in rule.get("preamble", [])),
           "contradictory", "A source-header preamble declaration names an uncaptured or unrelated row")
    declarations = [*rule.get("preamble", []), {"row": rule["row"], "cells": rule["cells"], "mode": rule["mode"]}]
    records = {record["row"]: record for record in mapped}
    for declaration in declarations:
        record = records.get(declaration["row"])
        demand(record is not None, "input_integrity", "A declared source-header row is absent from the complete population")
        evidence = record["evidence"]
        demand(not evidence.get("source_header_unavailable"), "unsupported",
               "An unavailable source-header cell cannot establish an exact literal layout")
        expected = "ambiguous_header" if declaration["row"] == rule["row"] else "ambiguous_section"
        demand(evidence.get("row_role") == expected and "source_header_cells" in evidence,
               "input_integrity", "The declared source-header row differs from its retained candidate role")
    return declarations, records


def _decisions(declarations, records, rule, layout):
    return [{"row": item["row"], "mode": item["mode"],
             "original_role": records[item["row"]]["evidence"]["row_role"],
             "cells": item["cells"], "requirement_sha256": fingerprint(rule["requirement"]),
             "layout_sha256": fingerprint(layout)}
            for item in declarations]


def interpret_header(table, mapped, rule, *, verify=False):
    if rule is None:
        return mapped, []
    validate_header(rule)
    layouts = rule.get("layouts", [{key: value for key, value in rule.items() if key != "requirement"}])
    matching = []
    for layout in layouts:
        try:
            declarations, records = _bindings(table, mapped, layout)
            _match_cells(declarations, records, verify=verify)
        except RelationError as exc:
            if exc.category != "contradictory":
                raise
            continue
        matching.append((layout, declarations, records))
    demand(len(matching) == 1, "ambiguous" if matching else "contradictory",
           "Exactly one complete declared source-header layout must match this physical population")
    layout, declarations, records = matching[0]
    if verify:
        omitted = frozenset(item["row"] for item in declarations if item["mode"] == "header")
        included = frozenset(item["row"] for item in declarations if item["mode"] == "record")
        result = [_as_record(record) if record["row"] in included else record
                  for record in mapped if record["row"] not in omitted]
    else:
        selected = {item["row"]: item["mode"] for item in declarations}
        result = []
        for record in mapped:
            if record["row"] not in selected:
                result.append(record)
            elif selected[record["row"]] == "record":
                result.append(_as_record(record))
    return result, _decisions(declarations, records, rule, layout)


def _match_cells(declarations, records, *, verify):
    if verify:
        # Reconstruct a physical-cell map independently of the executor's
        # canonical ordered-row comparison, including exact scalar types.
        for item in declarations:
            captured = records[item["row"]]["evidence"]["source_header_cells"]
            actual = {cell["column"]: (type(cell["value"]), cell["value"]) for cell in captured}
            proposed = {cell["column"]: (type(cell["value"]), cell["value"]) for cell in item["cells"]}
            demand(len(actual) == len(captured) == len(proposed) and actual == proposed,
                   "contradictory", "Source-header verifier could not reconstruct every declared physical cell")
    else:
        for item in declarations:
            demand(canonical(records[item["row"]]["evidence"]["source_header_cells"]) == canonical(item["cells"]),
                   "contradictory", "Source-header cells differ from the complete captured physical row")


def _as_record(record):
    return {**record, "evidence": {**record["evidence"], "row_role": "detail",
            "source_header_original_role": record["evidence"]["row_role"]}}
