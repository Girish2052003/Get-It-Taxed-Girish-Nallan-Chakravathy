"""Bind a prepared scalar grid to its actual template row, never to row order."""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import dropwhile
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from ..contracts import PlanError
from .language import AGG_PATTERN, aggregate, field_key, normalized, RuleError

_MARKERS = {"[output]", "<output>", "?", "tbd", "to be calculated"}
_UNSAFE = re.compile(r"[;:=!<>\n\r]|\b(?:manual|reserved|leave blank|do not|never|where|exclude|filter|only|except|unless)\b", re.I)
_SUMMARY = re.compile(r"(?:grand |sub[ -]?)?totals?|all(?: rows| records)?", re.I)
_MEASURE = re.compile(r"(?:" + AGG_PATTERN + r")\s*(?:\(|\s+)", re.I)
_LOOKUP = re.compile(r"(?:lookup|look up)\s+(.+)", re.I)


def _literal(cell):
    return (not cell.get("formula") and cell.get("data_type") in {"s", "inlineStr", "str"}
            and isinstance(cell.get("value"), str) and cell["value"].strip())


def _slot(cell, *, explicit):
    if cell.get("formula") or cell.get("instruction_texts"):
        return False
    if _literal(cell) and normalized(cell["value"]) in _MARKERS:
        return True
    # Raw field names alone cannot authorize a lookup into a styled spacer.
    return explicit and cell.get("kind") == "blank" and cell.get("value") is None and bool(cell.get("style"))


def _measure(title):
    """Only direct fields or one scalar reduction. No implicit expressions."""
    if match := _LOOKUP.fullmatch(title):
        return {"kind": "lookup", "field": match[1].strip("[] ")}, True
    if _MEASURE.match(title):
        spec = aggregate(title)
        if not spec or spec["aggregate"] == "single":
            raise RuleError("unsupported", "The current measure needs a single supported operation.")
        return {"kind": "aggregate", **spec}, True
    return {"kind": "lookup", "field": title}, False


def discover_rows(sheets, entries, original, inventory):
    """One header and one literal identifier column in an isolated report.

    Keep a separate set of suspected row headings. If positive recognition
    fails, a single-cell fall-back below one of them must not sum all rows.
    """
    from .template_semantics import MATERIAL, OUTPUT_MARKERS, SCOPE_LABELS, _scope_row

    schemas = [Counter(field_key(name) for name in table["columns"])
               for table in (inventory or {}).get("tables", [])
               if table.get("metadata", {}).get("record_type", "table") == "table"]
    available = {name for schema in schemas for name in schema}
    grids = defaultdict(lambda: defaultdict(dict))
    for ref, cell in entries:
        if "cell" in ref:
            row, col = coordinate_to_tuple(ref["cell"])
            grids[ref["sheet"]][row][col] = ref, cell
    found, suspect = [], set()
    for name, grid in grids.items():
        sheet = sheets[name]
        for row, columns in grid.items():
            if row + 1 not in grid:
                continue
            # A missing key heading or a missing key on the first marked
            # row cannot authorize a whole-column sum. Consider the next
            # repeated output as well as the immediate neighboring evidence.
            adjacent = {c for c, (ref, _) in grid[row+1].items()
                        if normalized(ref["text"]) not in OUTPUT_MARKERS}
            following = grid.get(row+2, {})
            later = {c for c, (ref, _) in following.items()
                     if normalized(ref["text"]) not in OUTPUT_MARKERS}
            for col, (ref, _) in columns.items():
                if len(adjacent) > 1 or adjacent and col not in adjacent:
                    suspect.add((name, ref["cell"]))
                elif later and col in following and col not in later:
                    suspect.add((name, ref["cell"]))
        if (not available or sheet.get("state", "visible") != "visible" or sheet.get("merged_ranges")
                or sheet.get("instructions") or sheet.get("data_validations")):
            continue
        rows = list(dropwhile(lambda n: _scope_row([(c, r, cell) for c, (r, cell) in grid[n].items()]),
                              sorted(grid)))
        if len(rows) < 2 or rows[-1] - rows[0] != len(rows) - 1:
            continue
        top, *body = rows
        headers = grid[top]
        if (len(headers) < 2 or any(grid[r].keys() - headers.keys() for r in body)
                or any(not _literal(c) for _, c in headers.values())):
            continue
        labels = {col: ref["text"].strip() for col, (ref, _) in headers.items()}
        if (len(set(map(field_key, labels.values()))) != len(labels)
                or any(len(label) > 180 or _UNSAFE.search(label) or normalized(label) in SCOPE_LABELS
                       or normalized(label) in OUTPUT_MARKERS or MATERIAL.search(label) and not _LOOKUP.fullmatch(label)
                       for label in labels.values())):
            continue
        try:
            # Existing formula columns have separate, independently verified
            # dependencies. Their displayed values cannot identify records.
            specs = {col: _measure(title) for col, title in labels.items()
                     if field_key(title) in available
                     or not all(col in grid[row] and grid[row][col][1].get("formula") for row in body)}
        except RuleError:
            continue
        fields = {field_key(spec["field"]) for spec, _ in specs.values() if "field" in spec}
        # A directive on another sheet can change both placement and scope.
        # Include the primitive operands, e.g. Amount in "Sum of Amount".
        terms = fields | {field_key(name), *(field_key(label) for label in labels.values())}
        if any(ref["sheet"] != name and not cell.get("formula") and (MATERIAL.search(ref["text"]) or
               _UNSAFE.search(ref["text"])) and any(" " + term + " " in " " + field_key(ref["text"]) + " "
               for term in terms) for ref, cell in entries):
            continue
        keys = []
        targets = []
        for col, (_, explicit) in specs.items():
            slots = []
            for row in body:
                address = f"{get_column_letter(col)}{row}"
                cell = original.get((name, address), {})
                if _slot(cell, explicit=explicit):
                    slots.append((row, address))
            if slots:
                targets.extend((col, row, address) for row, address in slots)
            elif not explicit:
                keys.append(col)
        if len(keys) != 1 or not targets:
            continue
        key = keys[0]
        if not all(key in grid[row] and _literal(grid[row][key][1]) for row in body):
            continue
        identifiers = [grid[row][key][0]["text"] for row in body]
        if any(len(value) > 180 or value != value.strip() or normalized(value) in OUTPUT_MARKERS
               or _UNSAFE.search(value) or _SUMMARY.fullmatch(value) or MATERIAL.search(value)
               or field_key(value) == field_key(labels[key]) for value in identifiers):
            continue
        if any(not cell.get("formula") and normalized(ref["text"]) not in OUTPUT_MARKERS and
               (MATERIAL.search(ref["text"]) or _UNSAFE.search(ref["text"]))
               for row in body for ref, cell in grid[row].values()):
            continue
        if (not fields or "" in fields or any(explicit and field_key(labels[col]) in available
                for col, (_, explicit) in specs.items())
                or not any(all(schema[field] == 1 for field in fields) for schema in schemas)):
            continue
        for col, row, address in targets:
            spec, _ = specs[col]
            header, key_header, key_cell = headers[col][0], headers[key][0], grid[row][key][0]
            refs = [header, key_header, key_cell]
            if col in grid[row]:
                refs.append(grid[row][col][0])
            req = {"sheet": name, "target": address, "metric": spec.get("aggregate", "lookup"),
                   "description": "Use the exact identifier on the same row under its cited heading.", "refs": refs}
            intent = {**spec, "group_by": [], "inferred_layout": True, "keyed_row": True,
                      "filters": [{"field": labels[key], "op": "eq", "value": key_cell["text"], "value_type": "exact"}],
                      "coverage": [{"text": ref["text"], "kind": "row_binding", "status": "inferred"} for ref in refs]}
            found.append((req, intent))
    return found, suspect


def cites_row(task):
    """Retained citations still constrain a proposed operation after repair."""
    metadata = task.get("deterministic")
    if isinstance(metadata, dict) and metadata.get("keyed_row"):
        return True
    refs = task.get("requirement_refs", [])
    if task.get("kind") not in {"aggregate", "lookup"} or len(refs) not in {3, 4}:
        return False
    if not task.get("target") or not all(ref.get("sheet") == task.get("sheet") and ref.get("cell") for ref in refs):
        return False
    row, col = coordinate_to_tuple(task["target"])
    evidence = {coordinate_to_tuple(ref["cell"]): ref["text"] for ref in refs}
    if (row, col) in evidence and normalized(evidence.pop((row, col))) not in _MARKERS:
        return False
    if len(evidence) != 3:
        return False
    for (r, c), title in evidence.items():
        if r < row and c == col and (_MEASURE.match(title.strip()) or _LOOKUP.fullmatch(title.strip()) or len(refs) == 4):
            return any((r, k) in evidence for n, k in evidence if n == row and k != col)
    return False


def verify_row(task, cells, policy, inventory):
    """Derive the required query from the three corners opposite the target.

    The planner's filter, bindings and cached key are not trusted. Checks also
    run for repaired operations on both calculation and independent readback.
    """
    from ..execution import static_input_allowed

    sheet = task["sheet"]
    refs = task["requirement_refs"]
    row, col = coordinate_to_tuple(task["target"])
    cited = {}
    for ref in refs:
        address = ref.get("cell")
        cell = cells.get((sheet, address), {})
        if (ref.get("sheet") != sheet or not _literal(cell) or cell["value"] != ref["text"]
                or cell.get("instruction_texts")
                or address != task["target"] and not static_input_allowed(sheet, address, policy)):
            raise PlanError("The cited row identifier or heading is not a fixed current template input.")
        cited[coordinate_to_tuple(address)] = ref["text"]
    target = cells.get((sheet, task["target"]), {})
    marker = cited.pop((row, col), None)
    others = [(r, c) for r, c in cited if r != row and c != col]
    if len(others) != 1:
        raise PlanError("An output must cite its own column heading and one identifier column.")
    top, key = others[0]
    if top >= row or set(cited) != {(top, key), (row, key), (top, col)}:
        raise PlanError("The identifier, requested value and heading cells are not aligned.")
    label = cited[top, col].strip()
    key_name, literal = cited[top, key].strip(), cited[row, key]
    # Reconstruct a direct measure from the current heading. No additional
    # predicate, duplicate removal, or alternate reduction is authorized.
    measure = aggregate(label) if _MEASURE.match(label) else None
    single = _LOOKUP.fullmatch(label)
    explicit = bool(measure or single)
    if (not _slot(target, explicit=explicit) or target.get("value") != marker
            or normalized(literal) in _MARKERS or _SUMMARY.fullmatch(literal)):
        raise PlanError("The template does not authorize this row destination or identifier.")
    expected = ({"type": "aggregate", **measure} if measure else
                {"type": "lookup", "field": single[1].strip("[] ") if single else label})
    expected["filters"] = [{"field": key_name, "op": "eq", "value": literal, "value_type": "exact"}]
    op = task["operation"]
    if task["kind"] != expected["type"] or {k: v for k, v in op.items() if k != "relation"} != expected:
        raise PlanError("The requested row identity or measure differs from the executable query.")
    leaf = op.get("relation", {})
    if not isinstance(leaf, dict) or leaf.get("type") != "source" or not isinstance(leaf.get("fields"), dict):
        raise PlanError("A keyed row needs one unambiguous source table.")
    fields = {key_name}
    if "field" in expected:
        fields.add(expected["field"])
    if any(field_key(leaf["fields"].get(field, "")) != field_key(field) for field in fields):
        raise PlanError("The physical row heading does not match the cited template field.")
    if inventory is not None:
        candidates = []
        for table in inventory.get("tables", []):
            if table.get("metadata", {}).get("record_type", "table") != "table":
                continue
            schema = Counter(field_key(n) for n in table["columns"])
            if all(field_key(field) in schema for field in fields):
                candidates.append((table["id"], schema))
        if (len(candidates) != 1 or candidates[0][0] != leaf.get("table_id")
                or any(candidates[0][1][field_key(field)] != 1 for field in fields)):
            raise PlanError("The keyed output requires one complete current source population.")
