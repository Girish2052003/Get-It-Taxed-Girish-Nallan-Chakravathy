"""Bind a prepared scalar grid to its actual template row, never to row order."""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import dropwhile
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from ..contracts import PlanError
from .language import AGG_PATTERN, COMPARISON_PATTERN, aggregate, field_key, normalized, RuleError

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
    # A direct measure plus an independently confirmed row identity also
    # covers unformatted blanks. A plain raw heading needs an output marker.
    return explicit and cell.get("value") is None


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


_COMPARISON = re.compile(r"(?:\b(?:" + COMPARISON_PATTERN + r")\b|[=<>≥≤≠]|\b(?:is|only|filter|exclude|include|where)\b|\bin\s*\()", re.I)


def external_condition(text, fields):
    """An unplaced predicate may constrain a field absent from the output."""
    from .template_semantics import SCOPE_LABELS

    left, sep, _ = text.partition(":")
    if sep and normalized(left) in SCOPE_LABELS:
        return False  # Explicit scope settings already bind via the scope engine.
    if not (_COMPARISON.search(text) or sep):
        return False
    name, assign, expression = text.partition("=")
    if assign and field_key(name) not in fields and not _COMPARISON.search(name):
        # A calculated heading on another report is not a predicate.
        if _MEASURE.match(expression.strip()) or re.search(r"\[[^\]]+\]\s*[+*/-]", expression):
            return False
    words = " " + field_key(text) + " "
    return any(" " + name + " " in words for name in fields if name)


def _external_settings(cells, sheet, fields):
    """Recover direct field/value settings. None denotes an unsafe selection.

    Inspect the actual settings block, independent of its location. A value
    beside another report heading is not by itself a selection instruction.
    Built-in dimensions remain the responsibility of the scope engine.
    """
    from .template_semantics import MATERIAL, OUTPUT_MARKERS, SCOPE_LABELS, _scope_layout, _setting_columns

    entries, rows, candidates = [], defaultdict(dict), []
    for (owner, addr), cell in cells.items():
        if owner == sheet or not cell.get("address"):
            continue
        value = cell.get("formula") or cell.get("value")
        if value is None:
            continue
        ref = {"sheet": owner, "cell": addr, "text": str(value)}
        entries.append((ref, cell))
        row, col = coordinate_to_tuple(addr)
        rows[owner, row][col] = ref, cell
        if _literal(cell) and normalized(value) not in SCOPE_LABELS and field_key(value) in fields:
            candidates.append((owner, row, col))
    if not candidates:
        return []
    _, controls, _, editorial = _scope_layout(entries)
    # An unrecognized or competing control layout prevents a default
    # aggregate, even when filler columns separate the headings.
    possible_controls = set()
    for (owner, _), line in rows.items():
        labels = {c: normalized(item[0]["text"]) for c, item in line.items()}
        possible_controls.update((owner, col) for col, value in _setting_columns(labels) if not value)
    pairs, seen = [], set()
    for owner, row, col in sorted(candidates):
        line = rows[owner, row]
        label, key_cell = line[col]
        key = owner, label["cell"]
        before = line.get(col-1)
        if before and normalized(before[0]["text"]) in {"filter", "where", "include", "exclude", "only"}:
            return None
        if (owner, col) in possible_controls:
            return None
        if key not in controls or key in editorial:
            # A lone field next to a literal may be a selection. Never treat
            # it as a rule without a recognized settings header, or silently
            # drop it. Distinguish explicit measures and paired field headings.
            if len(line) == 2 and col == min(line):
                peer = line[max(line)][0]["text"].strip()
                if (field_key(peer) not in fields and not _MEASURE.match(peer)
                        and not _LOOKUP.fullmatch(peer) and "=" not in peer):
                    return None
            continue
        field = field_key(label["text"])
        value_col = controls[key]
        if not value_col or field in seen or set(line) != {col, value_col}:
            return None
        value, cell = line[value_col]
        text = value["text"]
        if (not _literal(cell) or key_cell.get("instruction_texts") or cell.get("instruction_texts")
                or text != text.strip() or len(text) > 180 or normalized(text) in OUTPUT_MARKERS
                or _SUMMARY.fullmatch(text) or _UNSAFE.search(text) or MATERIAL.search(text)
                or _COMPARISON.search(text) or re.search(r"[,|*?]|\b(?:and|or|not)\b", text, re.I)
                or field_key(text) in fields):
            return None
        seen.add(field)
        pairs.append((label, value))
    return pairs


def has_external_settings(cells, sheet, fields):
    """A heading-only report cannot silently drop any settings selection."""
    return _external_settings(cells, sheet, fields) != []


def _setting_filters(pairs):
    return [{"field": label["text"].strip(), "op": "eq", "value": value["text"], "value_type": "exact"}
            for label, value in pairs]


def verify_source_scope(node, inventory):
    """Recover physical dimensions independently of the model's field map."""
    from .source_binding import SCOPE_HEADINGS

    if inventory is None:
        return
    table = next((t for t in inventory.get("tables", []) if t["id"] == node.get("table_id")), None)
    if table is None:
        raise PlanError("The cited source does not exist in this inventory.")
    expected = {}
    for dimension, labels in SCOPE_HEADINGS.items():
        matches = [name for name in table["columns"] if field_key(name) in labels]
        if len(matches) > 1:
            raise PlanError("The current source has competing scope headings.")
        if matches:
            expected[dimension] = matches[0]
    actual = {dim: node.get("fields", {}).get(field) for dim, field in node.get("scope_fields", {}).items()}
    if expected != actual:
        raise PlanError("The query does not preserve the current physical scope headings.")


def discover_rows(sheets, entries, original, inventory):
    """One header and one literal identifier column in an isolated report.

    Keep suspected row headings even when the layout cannot be resolved.
    A companion key heading also rules out writing a total to the right.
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
    found, suspect = [], {}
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
            identifiers = {c for c, (ref, header) in columns.items() if _literal(header)
                           and not _MEASURE.match(ref["text"].strip()) and not _LOOKUP.fullmatch(ref["text"].strip())
                           and normalized(ref["text"]) not in OUTPUT_MARKERS}
            for col, (ref, _) in columns.items():
                has_key_header = bool(identifiers and col not in identifiers)
                if (has_key_header or len(adjacent) > 1 or adjacent and col not in adjacent
                        or later and col in following and col not in later):
                    suspect[name, ref["cell"]] = has_key_header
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
        compatible = [schema for schema in schemas if all(schema[field] == 1 for field in fields)]
        if (not fields or "" in fields or any(explicit and field_key(labels[col]) in available
                for col, (_, explicit) in specs.items()) or not compatible):
            continue
        # A directive on another sheet can change both placement and scope.
        # Include all fields in a compatible population, not just displayed fields.
        source_fields = {field for schema in compatible for field in schema}
        settings = _external_settings(original, name, source_fields)
        terms = fields | {field_key(name), *(field_key(label) for label in labels.values())}
        conflict = settings is None or any(ref["sheet"] != name and not cell.get("formula") and (
            external_condition(ref["text"], source_fields) or
            (MATERIAL.search(ref["text"]) or _UNSAFE.search(ref["text"])) and
            any(" " + term + " " in " " + field_key(ref["text"]) + " " for term in terms))
            for ref, cell in entries)
        keys, targets = [], []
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
        if any(not cell.get("formula") and normalized(ref["text"]) not in OUTPUT_MARKERS and
               (MATERIAL.search(ref["text"]) or _UNSAFE.search(ref["text"]))
               for row in body for ref, cell in grid[row].values()):
            continue
        # Existing values in partly filled lookup columns are additional
        # predicates on this row. An existing *aggregate* is not a predicate.
        identities = sorted(c for c, (spec, _) in specs.items() if spec["kind"] == "lookup")
        for col, row, address in targets:
            spec, _ = specs[col]
            refs, filters = [headers[col][0]], []
            reason = "A condition on another worksheet could restrict this output." if conflict else None
            for peer in identities:
                if peer == col:
                    continue
                item = grid[row].get(peer)
                if peer != key and (not item or normalized(item[0]["text"]) in OUTPUT_MARKERS):
                    continue
                refs.append(headers[peer][0])
                if item:
                    refs.append(item[0])
                value = item[0]["text"] if item else ""
                if (not item or not _literal(item[1]) or len(value) > 180 or value != value.strip()
                        or normalized(value) in OUTPUT_MARKERS or _SUMMARY.fullmatch(value)
                        or field_key(value) == field_key(labels[peer])):
                    reason = "The row has a missing or ambiguous identifier under its heading."
                    continue
                filters.append({"field": specs[peer][0]["field"], "op": "eq", "value": value, "value_type": "exact"})
            if col in grid[row]:
                refs.append(grid[row][col][0])
            if settings:
                refs.extend(ref for pair in settings for ref in pair)
                filters.extend(_setting_filters(settings))
            req = {"sheet": name, "target": address, "metric": spec.get("aggregate", "lookup"),
                   "description": "Use every exact identifier on the same row under its cited heading.", "refs": refs}
            intent = {**spec, "group_by": [], "inferred_layout": True, "keyed_row": True,
                      "filters": filters,
                      "coverage": [{"text": ref["text"], "kind": "row_binding", "status": "inferred"} for ref in refs]}
            if reason:
                intent["error"] = {"category": "ambiguous", "reason": reason}
            found.append((req, intent))
    return found, suspect


def cites_row(task):
    """Retained citations still constrain a proposed operation after repair."""
    metadata = task.get("deterministic")
    if isinstance(metadata, dict) and metadata.get("keyed_row"):
        return True
    refs = task.get("requirement_refs", [])
    if task.get("kind") not in {"aggregate", "lookup"} or len(refs) < 2 or not task.get("target"):
        return False
    row, col = coordinate_to_tuple(task["target"])
    # Additional valid citations must not turn off row grounding.
    evidence = {coordinate_to_tuple(ref["cell"]): ref["text"] for ref in refs
                if ref.get("sheet") == task.get("sheet") and ref.get("cell")}
    marked = normalized(evidence.get((row, col), "")) in _MARKERS
    for (r, c), title in evidence.items():
        if r >= row or c != col:
            continue
        direct = _MEASURE.match(title.strip()) or _LOOKUP.fullmatch(title.strip())
        # A missing row key leaves only the two heading citations. A repair
        # must not turn that absence of evidence into an unfiltered query.
        if direct and any(n == r and k != col for n, k in evidence):
            return True
        if marked and any((r, k) in evidence for n, k in evidence if n == row and k != col):
            return True
    return False


class KeyedRowEvidence:
    """Index unchanged snapshot evidence once per independent validation pass.

    Never reused across audits, edits, calculation or verification requests.
    Nothing in the candidate plan is cached as evidence.
    """
    def __init__(self, cells, inventory):
        self.cells, self.inventory = cells, inventory
        self.settings = {}
        self.foreign_conditions = {}
        self.headings = defaultdict(dict)
        for (owner, addr), cell in cells.items():
            if _literal(cell) and re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]*", addr):
                row, col = coordinate_to_tuple(addr)
                self.headings[owner, row][col] = cell["value"].strip()
        self.schemas = [(table["id"], Counter(field_key(n) for n in table["columns"]))
                        for table in (inventory or {}).get("tables", [])
                        if table.get("metadata", {}).get("record_type", "table") == "table"]
        self.populations = {}

    def external(self, sheet, fields):
        key = sheet, frozenset(fields)
        if key not in self.settings:
            self.settings[key] = _external_settings(self.cells, sheet, fields)
        if key not in self.foreign_conditions:
            self.foreign_conditions[key] = any(owner != sheet and _literal(cell) and external_condition(cell["value"], fields)
                                                for (owner, _), cell in self.cells.items())
        return self.settings[key], self.foreign_conditions[key]

    def matching(self, fields):
        key = frozenset(field_key(field) for field in fields)
        if key not in self.populations:
            self.populations[key] = [(identifier, schema) for identifier, schema in self.schemas
                                     if key <= schema.keys()]
        return self.populations[key]


def verify_row(task, cells, policy, inventory, *, evidence=None):
    """Derive the required query from the actual row and its header cells.

    The planner's filter, bindings and cached key are not trusted. Checks also
    run for repaired operations on both calculation and independent readback.
    """
    from ..execution import static_input_allowed

    sheet = task["sheet"]
    refs = task["requirement_refs"]
    row, col = coordinate_to_tuple(task["target"])
    cited, other = {}, []
    for ref in refs:
        address = ref.get("cell")
        owner = ref.get("sheet")
        cell = cells.get((owner, address), {})
        if (not _literal(cell) or cell["value"] != ref["text"]
                or cell.get("instruction_texts")
                or (owner, address) != (sheet, task["target"]) and not static_input_allowed(owner, address, policy)):
            raise PlanError("The cited row identifier or heading is not a fixed current template input.")
        if owner == sheet:
            cited[coordinate_to_tuple(address)] = ref["text"]
        else:
            other.append(ref)
    target = cells.get((sheet, task["target"]), {})
    marker = cited.pop((row, col), None)
    tops = [r for r, c in cited if c == col and r < row]
    if len(tops) != 1:
        raise PlanError("An output must cite its own column heading.")
    top = tops[0]
    label = cited[top, col].strip()
    measure = aggregate(label) if _MEASURE.match(label) else None
    single = _LOOKUP.fullmatch(label)
    explicit = bool(measure or single)
    # Reconstruct the physical row independently, including prefilled values
    # a proposed repair might have removed from both filters and citations.
    columns = {}
    leaf = task["operation"].get("relation", {})
    if not isinstance(leaf, dict) or leaf.get("type") != "source" or not isinstance(leaf.get("fields"), dict):
        raise PlanError("A keyed row needs one unambiguous source table.")
    if evidence is not None and (evidence.cells is not cells or evidence.inventory is not inventory):
        raise PlanError("Row evidence must belong to this exact current validation snapshot.")
    verify_source_scope(leaf, inventory)
    fields = {field_key(name) for table in (inventory or {}).get("tables", [])
              if table["id"] == leaf.get("table_id") for name in table["columns"]}
    if inventory is None:
        fields = {field_key(name) for name in leaf["fields"].values()}
    if evidence is None:
        settings = _external_settings(cells, sheet, fields)
        conflict = any(owner != sheet and _literal(cell) and external_condition(cell["value"], fields)
                       for (owner, _), cell in cells.items())
        for (owner, addr), cell in cells.items():
            if owner == sheet and re.fullmatch(r"[A-Z]{1,3}" + str(top), addr) and _literal(cell):
                columns[coordinate_to_tuple(addr)[1]] = cell["value"].strip()
    else:
        settings, conflict = evidence.external(sheet, fields)
        columns = evidence.headings.get((sheet, top), {})
    if settings is None or other != [ref for pair in settings for ref in pair]:
        raise PlanError("The row must preserve all applicable field/value settings.")
    if conflict:
        raise PlanError("A condition on another worksheet could restrict this output.")
    if target.get("value") != marker or not _slot(target, explicit=explicit):
        raise PlanError("The template does not authorize this row destination.")
    filters, required = [], {(top, col)}
    for peer, title in sorted(columns.items()):
        if peer == col or _MEASURE.match(title):
            continue
        item = cells.get((sheet, f"{get_column_letter(peer)}{row}"), {})
        literal = item.get("value")
        if item.get("formula") or literal is None or normalized(literal) in _MARKERS:
            continue
        if not _literal(item) or _SUMMARY.fullmatch(literal):
            raise PlanError("A row constraint must be a fixed literal identifier.")
        required.update({(top, peer), (row, peer)})
        lookup = _LOOKUP.fullmatch(title)
        field = lookup[1].strip("[] ") if lookup else title
        filters.append({"field": field, "op": "eq", "value": literal, "value_type": "exact"})
    if not filters or required != set(cited):
        raise PlanError("The row must cite all and only its actual fixed identifiers and headings.")
    filters.extend(_setting_filters(settings))
    expected = ({"type": "aggregate", **measure} if measure else
                {"type": "lookup", "field": single[1].strip("[] ") if single else label})
    expected["filters"] = filters
    op = task["operation"]
    if task["kind"] != expected["type"] or {k: v for k, v in op.items() if k != "relation"} != expected:
        raise PlanError("The requested row identity or measure differs from the executable query.")
    fields = {item["field"] for item in filters}
    if "field" in expected:
        fields.add(expected["field"])
    if any(field_key(leaf["fields"].get(field, "")) != field_key(field) for field in fields):
        raise PlanError("The physical row heading does not match the cited template field.")
    if inventory is not None:
        if evidence is not None:
            candidates = evidence.matching(fields)
        else:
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
