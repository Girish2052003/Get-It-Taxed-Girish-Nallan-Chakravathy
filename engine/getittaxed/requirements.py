"""Independent, template-bound output inventory and deterministic ownership checks."""

import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .contracts import PlanError, address, fingerprint, query_output_offsets
from .percentages import percentage_literal, percentage_occurrences

AGGREGATES = {"count", "count_nonblank", "count_distinct", "sum", "min", "max", "average", "median"}
METRICS = AGGREGATES | {"table", "lookup", "expression", "observation", "output"}


def instruction_id(note):
    return fingerprint({k: v for k, v in note.items() if k != "instruction_id"})


def evidence_index(template):
    evidence = defaultdict(list)
    for sheet in template["sheets"]:
        for cell in sheet.get("cells", []):
            value = cell.get("formula") or cell.get("value")
            if value is not None:
                evidence[sheet["name"], cell["address"]].append(str(value))
        for note in sheet.get("instructions", []):
            if isinstance(note.get("text"), str):
                evidence[sheet["name"], instruction_id(note)].append(note["text"])
                if note.get("cell"):
                    evidence[sheet["name"], note["cell"]].append(note["text"])
    return evidence


def grounded_refs(refs, evidence):
    if not isinstance(refs, list) or not refs:
        raise PlanError("An independent requirement needs an original worksheet citation.")
    out = []
    for ref in refs:
        if not isinstance(ref, dict):
            raise PlanError("Invalid requirement citation.")
        location = "instruction_id" if "instruction_id" in ref else "cell"
        if location == "instruction_id" and "cell" in ref:
            raise PlanError("A citation must identify one original location.")
        key = (ref.get("sheet"), ref.get(location))
        if not all(isinstance(v, str) for v in key):
            raise PlanError("Invalid requirement citation address.")
        choices = evidence.get(key, [])
        text = ref.get("text")
        if "text" not in ref and len(set(choices)) == 1:
            text = choices[0]
        if text not in choices or not isinstance(text, str) or not text.strip():
            raise PlanError(
                f"Requirement citation differs from the actual template evidence at {key[0]}!{key[1]}."
            )
        item = {"sheet": key[0], location: key[1], "text": text}
        if item not in out:
            out.append(item)
    return out


# A narrow, deterministic backstop for an explicit destination. Ordinary
# prose, adjacent headings and scope language are interpreted by the blind pass.
_EXPLICIT_DESTINATION = re.compile(
    r"(?:^|(?<=[.!?\n]))\s*(?:write|enter|report|record|display|show|put|calculate|compute|find|obtain|retrieve|fetch|extract|get|pull)\s+(?:the\s+)?"
    r"(?P<metric>count|number|sum|total|average|mean|minimum|maximum|median)\s+of\b"
    r"(?P<subject>[^.!?\n]{1,260}?)\s+(?:in|into|at)\s+(?:cell\s+)?(?P<target>\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6})(?=\s*(?:[.!?]\s*|$))",
    re.IGNORECASE,
)
_EXPLICIT_METRICS = {"count": "count", "number": "count", "sum": "sum", "total": "sum",
                     "average": "average", "mean": "average", "minimum": "min", "maximum": "max", "median": "median"}


def _explicit_requirements(sheet, ref):
    text = ref.get("text")
    if not isinstance(text, str):
        return
    yield from _addressed_scalar(sheet, ref)
    for match in _EXPLICIT_DESTINATION.finditer(text):
        target = match.group("target").replace("$", "").upper()
        if address(target):
            metric = _EXPLICIT_METRICS[match.group("metric").casefold()]
            if metric == "count":
                # Row count, nonblank field count and distinct field count are
                # separate financial meanings. This independent backstop must
                # not invent a conflicting row-count requirement for a field.
                subject = re.split(r"\s+(?:where|having|from|group by|sort by|order by)\s+|;",
                                   match.group("subject").strip(), maxsplit=1, flags=re.I)[0].strip()
                if re.match(r"(?:distinct|unique)\s+", subject, re.I):
                    metric = "count_distinct"
                elif not re.fullmatch(r"(?:(?:all|selected|qualifying|eligible|matching|source|physical)\s+)*"
                                      r"(?:rows|records|transactions|entries|items|instances|occurrences|\*)", subject, re.I):
                    metric = "count_nonblank"
            result = {"sheet": sheet, "target": target, "metric": metric,
                      "description": f"Compute the {metric} of the population in the cited instruction.",
                      "refs": [ref]}
            # Independently pin a directly stated simple numeric selection.
            # This backstop is deliberately separate from the local parser:
            # neither a planner nor a repair may drop or invert this boundary.
            selection = re.fullmatch(
                r"[\w \[\]]+?\s+where\s+(?:\[([^\[\]]+)\]|([\w ]+?))\s*(>=|<=|<>|≥|≤|≠|>|<|=)\s*([+-]?\d+)",
                match["subject"].strip(), re.I)
            if selection:
                field = (selection[1] or selection[2]).strip()
                if field and not re.search(r"\b(?:where|not|is|or|and|having)\b", field, re.I):
                    operator = next(k for k, tokens in _COMPARATORS.items() if selection[3] in tokens)
                    result["predicates"] = [{"field": field, "op": operator, "value": selection[4]}]
            yield result


def structural_requirements(template):
    for sheet in template["sheets"]:
        for cell in sheet.get("cells", []):
            ref = {
                "sheet": sheet["name"],
                "cell": cell["address"],
                "text": cell.get("formula") or cell.get("value"),
            }
            if cell.get("formula"):
                yield {
                    "sheet": sheet["name"],
                    "target": cell["address"],
                    "metric": "expression",
                    "description": "Evaluate the existing worksheet formula.",
                    "refs": [ref],
                }
            else:
                yield from _explicit_requirements(sheet["name"], ref)
        for note in sheet.get("instructions", []):
            yield from _explicit_requirements(sheet["name"], {
                "sheet": sheet["name"], "instruction_id": instruction_id(note), "text": note.get("text")})


_COMPARATORS = {
    "gt": (">", "greater than", "more than", "above", "after"),
    "ge": (">=", "≥", "at least", "greater than or equal to", "no less than", "on or after"),
    "lt": ("<", "less than", "below", "before"),
    "le": ("<=", "≤", "at most", "less than or equal to", "no more than", "on or before"),
    "eq": ("=", "equal to", "exactly"),
    "ne": ("!=", "<>", "≠", "not equal to"),
}


def _addressed_scalar(sheet, ref):
    """Pin new same-sheet scalar captions independently of the compiler."""
    location = r"(?:cell\s+)?(\$?[A-Za-z]{1,3}\$?[1-9]\d{0,6})"
    payload = ref["text"].strip().removesuffix(".").rstrip()
    prefix = re.fullmatch(r"(?:output|result)\s+" + location + r"\s*:\s*(.+)", payload, re.I)
    if prefix:
        target, operation = prefix.groups()
    else:
        delivered = re.fullmatch(r"(.+?)\s+and\s+(?:put|enter|write|place|display|show|record|report)\s+"
                                 r"(?:the\s+)?(?:result|answer|value|total)\s+(?:in|into|at|to)\s+" + location,
                                 payload, re.I)
        if not delivered:
            delivered = re.fullmatch(r"((?:write|enter|report|record|display|show|put)\s+.+?)\s+to\s+" +
                                     location, payload, re.I)
            if delivered and re.search(r"\swhere\s", delivered[1], re.I):
                return
        if not delivered:
            delivered = re.fullmatch(r"(.+?)\s+(?:at|in|into)\s+" + location, payload, re.I)
        if not delivered:
            return
        operation, target = delivered.groups()
    target = target.upper().replace("$", "")
    op_words = "|".join(re.escape(token) for words in _COMPARATORS.values() for token in words)
    parts = re.fullmatch(
        r"(?:(?:write|enter|report|record|display|show|put|calculate|compute|find|obtain|retrieve|fetch|extract|get|pull)\s+(?:the\s+)?)?"
        r"(count|number|sum|total|average|mean|minimum|maximum|median)\s+(?:of\s+)?"
        r"(\[[^\[\]]+\]|rows|records|transactions|entries|items|instances|occurrences)"
        r"(?:\s+where\s+\[([^\[\]]+)\]\s*(?:is\s+)?(" + op_words + r")\s*([+-]?\d+(?:\.\d+)?))?",
        operation, re.I)
    if not parts or not address(target):
        return
    verb, subject, field, comparator, value = parts.groups()
    metric = _EXPLICIT_METRICS[verb.casefold()]
    if metric == "count" and subject.startswith("["):
        metric = "count_nonblank"
    result = {"sheet": sheet, "target": target, "metric": metric,
              "description": "Evaluate the scalar named by the original output directive.", "refs": [ref]}
    if field:
        operator = next(k for k, words in _COMPARATORS.items() if comparator.casefold() in words)
        result["predicates"] = [{"field": field.strip(), "op": operator, "value": value}]
    yield result


_NUMBER = re.compile(r"(?<![\w.])[+-]?\d+(?:,\d{3})*(?:\.\d+)?(?!\w|\.\d)")


def check_calendar_field_predicate(predicate, refs):
    """Independently ground a forward duration comparison on a current date."""
    from .numeric_literals import parse_number_literal
    from .predicate_tree import valid_filter_leaf
    if not valid_filter_leaf(predicate) or "field_offset" not in predicate:
        raise PlanError("Invalid forward calendar field predicate.")
    cited = [" ".join(ref["text"].casefold().split()) for ref in refs]
    for text in cited:
        # A quoted positive fragment does not override an attached prohibition
        # or a contrary policy. Boolean NOT (...) remains a separate validated
        # selection gate; these are natural-language directions about the rule.
        control = text.replace("not equal to", "equal to")
        if (re.search(r"\b(?:do not|must not|never|don't|mustn't)\b[^;.]*(?:age of|preserv|clamp|month ends?)", control)
                or re.search(r"\bnot\s+(?:preserve|preserving|clamp|clamped|apply|use)\b", control)):
            raise PlanError("A negated calendar instruction cannot authorize this forward duration rule.")
        if (re.search(r"\bpreserv(?:e|ing)\s+month ends?\b", control)
                and re.search(r"\b(?:use\s+clamp|using clamped calendar months)\b", control)):
            raise PlanError("The current calendar instruction contains conflicting month-end policies.")
    field = r"\[?" + re.escape(predicate["field"].casefold()) + r"\]?"
    anchors = r"(?:the\s+)?(?:(?:sample|period|audit)\s+(?:start|end)|\d{4}-\d{2}-\d{2})"
    tokens = sorted({token for values in _COMPARATORS.values() for token in values}, key=len, reverse=True)
    operator = "|".join(re.escape(token) for token in tokens)
    policy = r"(?:\s+(?P<policy>preserving month ends|using clamped calendar months))?(?!\s+(?:preserving|using clamped)\b)"
    patterns = [r"age of\s+" + field + r"\s+as of\s+(?P<anchor>" + anchors + r")\s+(?P<operator>" + operator + r")\s+(?P<number>[^;\n]+?)\s+(?P<unit>months?|years?|days?|weeks?)\b" + policy,
                r"age of\s+" + field + r"\s+(?P<operator>" + operator + r")\s+(?P<number>[^;\n]+?)\s+(?P<unit>months?|years?|days?|weeks?)\s+as of\s+(?P<anchor>" + anchors + r")\b" + policy]
    for text in cited:
        for pattern in patterns:
            for match in re.finditer(pattern, text):
                value = parse_number_literal(match["number"], accounting=False)
                if value is None or Decimal(value) != Decimal(value).to_integral_value():
                    continue
                unit = match["unit"].rstrip("s")
                offset = {"months" if unit in {"month", "year"} else "days": int(value) * (12 if unit == "year" else 7 if unit == "week" else 1)}
                if "months" in offset:
                    offset["month_end"] = "preserve" if match["policy"] == "preserving month ends" else "clamp"
                elif match["policy"]:
                    continue
                original_op = next(key for key, aliases in _COMPARATORS.items() if match["operator"] in aliases)
                reverse = {"gt": "lt", "ge": "le", "lt": "gt", "le": "ge", "eq": "eq", "ne": "ne"}[original_op]
                anchor = match["anchor"].removeprefix("the ")
                bound = anchor if re.fullmatch(r"\d{4}-\d{2}-\d{2}", anchor) else {"base": "period_" + anchor.rsplit(" ", 1)[1], "months": 0}
                if predicate["field_offset"] == offset and predicate["op"] == reverse and predicate.get("value") == bound:
                    return
    raise PlanError("The original current wording does not ground this forward calendar duration, comparator and reporting anchor.")


def checked_predicates(raw, refs):
    if not isinstance(raw, list):
        raise PlanError("Requirement predicates must be a list.")
    checked = []
    for predicate in raw:
        if isinstance(predicate, dict) and "field_offset" in predicate:
            check_calendar_field_predicate(predicate, refs)
            checked.append({**predicate, "field_offset": dict(predicate["field_offset"]),
                            "value": dict(predicate["value"]) if isinstance(predicate["value"], dict) else predicate["value"]})
            continue
        if isinstance(predicate, dict) and "value_field" in predicate:
            from .predicate_tree import valid_filter_leaf
            if not valid_filter_leaf(predicate):
                raise PlanError("Invalid independent typed field predicate.")
            op = predicate["op"]
            mode = predicate.get("value_type", "decimal" if op in {"gt", "ge", "lt", "le"} else "exact")
            left = r"(?<!\w)\[?" + re.escape(predicate["field"].casefold()) + r"\]?\s*(?:is\s+)?"
            right = r"\s*\[?" + re.escape(predicate["value_field"].casefold()) + r"\]?(?!\w)"
            tokens = []
            for token in _COMPARATORS[op]:
                inferred = "date" if "before" in token or "after" in token else "decimal" if op in {"gt", "ge", "lt", "le"} else "exact"
                suffix = r"\s+as\s+" + mode + r"(?!\w)"
                if mode == inferred:
                    suffix = "(?:" + suffix + ")?"
                suffix += r"(?!\s+as\s+(?:exact|text|decimal|date)\b)"
                tokens.append(left + r"(?<![<>=!])" + re.escape(token) + right + suffix)
            protected = [re.sub(r"\[([^\[\]\r\n]+)\]", lambda match:
                         match[0] if match[1] in {predicate["field"].casefold(), predicate["value_field"].casefold()}
                         else "[unrelated_field]", ref["text"].casefold()) for ref in refs]
            if not any(re.search(pattern, text) for text in protected for pattern in tokens):
                raise PlanError("The cited original wording does not ground both field operands, comparator and comparison type.")
            checked.append({"field": predicate["field"], "op": op, "value_field": predicate["value_field"], "value_type": mode})
            continue
        if (
            not isinstance(predicate, dict)
            or not {"op", "value"} <= set(predicate) <= {"op", "value", "field", "value_type"}
            or predicate.get("op") not in _COMPARATORS
            or predicate.get("value_type", "decimal") not in {"decimal", "percentage"}
        ):
            raise PlanError("Invalid independent numeric predicate.")
        try:
            mode = predicate.get("value_type", "decimal")
            number = percentage_literal(predicate["value"]) if mode == "percentage" else Decimal(str(predicate["value"]))
            if not number.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            raise PlanError("Invalid independent predicate number.") from None
        field = predicate.get("field")
        if "field" in predicate and (not isinstance(field, str) or not field.strip()):
            raise PlanError("An explicit numeric predicate field must name the original logical field.")
        field_pattern = ""
        if field:
            field_pattern = r"(?<!\w)\[?" + re.escape(field.casefold()) + r"\]?\s*(?:is\s+)?"
        tokens = [
            field_pattern + r"(?<![<>=!])" + re.escape(token) + r"\s*$" for token in _COMPARATORS[predicate["op"]]
        ]
        for ref in refs:
            text = ref["text"].casefold()
            from .numeric_literals import numeric_occurrences
            positions = ([start for start, _, value in percentage_occurrences(text) if value == number]
                         if mode == "percentage" else
                         [start for start, _, value in numeric_occurrences(text) if value == number])
            if any(any(re.search(pattern, text[:start]) for pattern in tokens) for start in positions):
                break
        else:
            raise PlanError("The cited original wording does not ground the numeric predicate and comparator.")
        checked.append(
            {"op": predicate["op"], "value": str(predicate["value"]), **({"field": field} if field else {}),
             **({"value_type": mode} if "value_type" in predicate else {})}
        )
    return checked


def _population_signature(predicates):
    """Compare grounded numeric predicates independently of spelling and order."""
    clauses = set()
    for clause in predicates:
        if "field_offset" in clause:
            clauses.add((clause["field"].casefold(), clause["op"], "date", fingerprint(clause["field_offset"]), fingerprint(clause["value"])))
            continue
        if "value_field" in clause:
            clauses.add((clause["field"].casefold(), clause["op"], clause["value_type"], "field", clause["value_field"].casefold()))
            continue
        mode = clause.get("value_type", "decimal")
        value = percentage_literal(clause["value"]) if mode == "percentage" else Decimal(clause["value"])
        clauses.add((clause.get("field", "").casefold(), clause["op"], mode, value))
    return frozenset(clauses)


def _table_contract(entry, evidence):
    columns = entry.get("output_columns")
    unresolved = entry.get("columns_unresolved")
    if unresolved is not None:
        if columns is not None or not isinstance(unresolved, str) or not unresolved.strip():
            raise PlanError("An ambiguous table requires one explicit unresolved layout reason.")
        return {"columns_unresolved": unresolved}
    if not isinstance(columns, list) or not columns:
        raise PlanError(
            "Independently enumerate the requested table output_columns, or explain its unresolved layout."
        )
    checked = []
    for column in columns:
        if (not isinstance(column, dict) or not {"heading", "role", "refs"} <= set(column)
                or set(column) - {"heading", "role", "refs", "column_offset"}):
            raise PlanError("Each requested table column needs its heading, role and original citations.")
        role, heading = column["role"], column["heading"]
        if (
            not isinstance(role, str)
            or role not in AGGREGATES | {"group", "value"}
            or not isinstance(heading, str)
            or not heading.strip()
        ):
            raise PlanError("Invalid requested table heading or output role.")
        refs = grounded_refs(column["refs"], evidence)
        pattern = r"(?<!\w)" + re.escape(heading) + r"(?!\w)"
        if not any(re.search(pattern, ref["text"]) for ref in refs):
            raise PlanError("A requested table heading must be present in its own cited original wording.")
        checked.append({"heading": heading, "role": role, "refs": refs,
                        **({"column_offset": column["column_offset"]} if "column_offset" in column else {})})
    roles = [c["role"] for c in checked]
    if roles != ["value"] * len(roles):
        group_count = roles.count("group")
        if not (
            0 < group_count < len(roles)
            and roles[:group_count] == ["group"] * group_count
            and all(role in AGGREGATES for role in roles[group_count:])
        ):
            raise PlanError("Grouped requirements need ordered grouping columns followed by named measures.")
    _bind_column_positions(entry, checked)
    return {"output_columns": checked}


def _bind_column_positions(entry, columns):
    """Use actual header coordinates, never a heading's ordinal in model prose.

    A complete, uniquely cited header row aligned to the declared table origin
    gives the physical positions even if the proposal omitted their offsets.
    Narrative-only and relocated legacy declarations retain their old layout.
    An explicit new offset always needs its own exact physical header citation.
    """
    row, origin = coordinate_to_tuple(entry["target"])
    anchors, all_anchors = [], []
    for column in columns:
        cited = {coordinate_to_tuple(ref["cell"]) for ref in column["refs"]
                 if ref["sheet"] == entry["sheet"] and address(ref.get("cell"))
                 and ref["text"].strip() == column["heading"].strip()}
        all_anchors.append(cited)
        anchors.append({position for position in cited if position[0] <= row})

    def position_error(index, offset, fallback):
        later = sorted(position for position in all_anchors[index]
                       if position[0] > row and position[1] == origin + offset)
        if not anchors[index] and later:
            locations = ", ".join(f"{entry['sheet']}!{get_column_letter(col)}{r}" for r, col in later)
            return (f"The output target {entry['sheet']}!{entry['target']} precedes its own cited heading "
                    f"{columns[index]['heading']!r} at {locations}. Select the actual output location at or below "
                    "the cited header according to the current workbook; a title or instruction is not automatically a destination.")
        return fallback

    # A missing peer citation or optional offset cannot erase a resolved
    # physical heading. Even a partial header establishes that its own output
    # cannot begin above it. This rejects the proposed row without guessing
    # missing column positions or changing narrative-only projection layouts.
    for index, choices in enumerate(all_anchors):
        if choices and all(position[0] > row for position in choices):
            position = min(choices)
            raise PlanError(position_error(index, position[1] - origin,
                "The output target precedes its own cited heading."))
    unique = [next(iter(choices)) if len(choices) == 1 else None for choices in anchors]
    inferred = None
    if (all(position is not None for position in unique) and unique[0][1] == origin
            and len({position[0] for position in unique}) == 1):
        inferred = [position[1] - origin for position in unique]
    offsets = []
    explicit = False
    for index, (column, choices) in enumerate(zip(columns, anchors)):
        if "column_offset" in column:
            explicit = True
            offset = column["column_offset"]
            if type(offset) is not int or not 0 <= offset < 16384 or origin + offset > 16384:
                raise PlanError("A requested output column offset must identify an Excel column from its table origin.")
            if {position[1] for position in choices} != {origin + offset}:
                raise PlanError(position_error(index, offset,
                    "A requested output column offset needs an unambiguous exact heading citation at that physical column."))
        else:
            offset = inferred[index] if inferred is not None else index
            if choices and {position[1] for position in choices} != {origin + offset}:
                raise PlanError(
                    "A cited physical heading contradicts the default contiguous output layout. "
                    "Provide the remaining exact column citations or a grounded explicit layout; "
                    "a known column position cannot be silently replaced by the default.")
        offsets.append(offset)
    query_output_offsets({"type": "table", "columns": columns, "column_offsets": offsets})
    if origin + offsets[-1] > 16384:
        raise PlanError("Requested output column positions exceed Excel bounds.")
    if explicit or offsets != list(range(len(columns))):
        for index, (column, offset, choices) in enumerate(zip(columns, offsets, anchors)):
            if {position[1] for position in choices} != {origin + offset}:
                raise PlanError(position_error(index, offset,
                    "Every explicitly positioned output column needs its own exact heading citation."))
            column["column_offset"] = offset


def operation_output_columns(kind, operation):
    """Published column identities. Physical field bindings can change independently."""
    if kind == "aggregate" and operation.get("group_by"):
        measures = operation.get("measures")
        if measures is None:
            aggregate = operation.get("aggregate")
            measures = [{"heading": operation.get("heading", aggregate), "aggregate": aggregate}]
        return [("group", key) for key in operation["group_by"]] + [
            (m.get("aggregate"), m.get("heading")) for m in measures
        ]
    if kind == "table":
        return [("value", c.get("heading")) for c in operation.get("columns", [])]
    return []


def _merge_table_layout(prior, current, entry, evidence):
    """Merge evidence for an agreed layout, never different financial columns.

    Blind and primary inventories need not choose identical original citations
    or spell out an already implied contiguous offset. Compare the actual
    headings, aggregation roles and physical positions; keep every grounded
    citation and recheck the combined layout before accepting it.
    """
    message = "Conflicting output column inventories at the same requested table target."
    if set(prior) != {"output_columns"} or set(current) != {"output_columns"}:
        raise PlanError(message)
    old, new = prior["output_columns"], current["output_columns"]
    signature = lambda columns: [(column["heading"], column["role"], column.get("column_offset", index))
                                 for index, column in enumerate(columns)]
    if signature(old) != signature(new):
        raise PlanError(message)
    columns = []
    for left, right in zip(old, new):
        column = {**left, "refs": list(left["refs"])}
        column["refs"].extend(ref for ref in right["refs"] if ref not in column["refs"])
        if "column_offset" in right:
            column["column_offset"] = right["column_offset"]
        columns.append(column)
    return _table_contract({**entry, "output_columns": columns}, evidence)


def _normalized(entries, template, evidence):
    names = {s["name"] for s in template["sheets"]}
    by_key = {}
    if not isinstance(entries, list):
        raise PlanError("Independent requirements must be a list.")
    for entry in entries:
        if not isinstance(entry, dict):
            raise PlanError("Invalid independent requirement.")
        sheet, target, metric = entry.get("sheet"), entry.get("target"), entry.get("metric")
        if not isinstance(sheet, str) or sheet not in names:
            raise PlanError(f"Invalid requirement.sheet {str(sheet)[:120]!r}: use an exact worksheet name from the current workbook index.")
        if not address(target) or target.upper() != target:
            raise PlanError(f"Invalid requirement.target {str(target)[:120]!r}: use a bare uppercase A1-style cell coordinate within Excel bounds. "
                            "Keep the worksheet name in sheet and cite the instruction or heading in refs; the target is its requested output location.")
        if (
            not isinstance(metric, str)
            or metric not in METRICS
            or not isinstance(entry.get("description"), str)
            or not entry["description"].strip()
        ):
            raise PlanError("An independent requirement lacks a supported metric or description.")
        key = (sheet, target, metric)
        item = by_key.setdefault(
            key,
            {
                "id": fingerprint(key),
                "sheet": sheet,
                "target": target,
                "metric": metric,
                "description": entry["description"],
                "refs": [],
            },
        )
        refs = grounded_refs(entry.get("refs"), evidence)
        if metric == "table":
            layout = _table_contract(entry, evidence)
            prior = {k: v for k, v in item.items() if k in {"output_columns", "columns_unresolved"}}
            for column in layout.get("output_columns", []):
                refs.extend(ref for ref in column["refs"] if ref not in refs)
            predicates = checked_predicates(entry.get("predicates", []), refs)
            if prior and _population_signature(item.get("predicates", [])) != _population_signature(predicates):
                raise PlanError("Conflicting table population predicates at the same requested table target.")
            if prior and prior != layout:
                layout = _merge_table_layout(prior, layout, entry, evidence)
            item.update(layout)
            if predicates and not prior:
                item["predicates"] = predicates
        else:
            if "output_columns" in entry or "columns_unresolved" in entry:
                raise PlanError("Only a tabular output requirement can declare a table layout.")
            predicates = checked_predicates(entry.get("predicates", []), refs)
            if predicates:
                dest = item.setdefault("predicates", [])
                dest.extend(p for p in predicates if p not in dest)
        for ref in refs:
            if ref not in item["refs"]:
                item["refs"].append(ref)
    return list(by_key.values())


def make_manifest(template, requirements, *, issues=None):
    """Compile authored or independently extracted requirements. Does not confer provenance/trust on imports."""
    entries = _normalized([*structural_requirements(template), *requirements], template, evidence_index(template))
    body = {
        "version": 1,
        "template_sha256": template["sha256"],
        "requirements": entries,
        "issues": list(issues or []),
    }
    return {**body, "sha256": fingerprint(body)}


def uncertain_output_cells(template, issues):
    """Unclassified cells cannot become verified inputs inside a disputed table."""
    if any(issue.get("category") == "inventory_page_unresolved" for issue in issues):
        return {(sheet["name"], cell["address"]) for sheet in template["sheets"] for cell in sheet["cells"]}
    disputed = defaultdict(list)
    for issue in issues:
        if issue.get("category") != "inventory_conflict" or not issue.get("declarations"):
            continue
        row, start = coordinate_to_tuple(issue["cell"])
        columns = set()
        for declaration in issue["declarations"]:
            if declaration.get("columns_unresolved"):
                columns = None
                break
            columns.update(start + column.get("column_offset", i)
                           for i, column in enumerate(declaration["output_columns"]))
        disputed[issue["sheet"]].append((row, start, columns))
    unknown = set()
    for sheet in template["sheets"]:
        bands = disputed.get(sheet["name"])
        if not bands:
            continue
        for cell in sheet["cells"]:
            row, col = coordinate_to_tuple(cell["address"])
            if any(row >= top and col >= start and (columns is None or col in columns)
                   for top, start, columns in bands):
                unknown.add((sheet["name"], cell["address"]))
    return unknown


def reconciled_inventory(template, declarations, issues):
    """Preserve incompatible reviewed layouts without choosing either output."""
    grouped = defaultdict(list)
    for declaration in declarations:
        if declaration["metric"] == "table":
            grouped[declaration["sheet"], declaration["target"]].append(declaration)
    comparisons = [(target, entries) for target, entries in grouped.items()
                   if any(entry != entries[0] for entry in entries[1:])]
    if not comparisons:
        return make_manifest(template, declarations, issues=issues)
    evidence = evidence_index(template)
    replacements = {}
    issues = list(issues)
    for (sheet, target), entries in comparisons:
        candidates = []
        layouts = set()
        for entry in entries:
            candidate, = _normalized([entry], template, evidence)
            layout = {key: candidate[key] for key in ("output_columns", "columns_unresolved") if key in candidate}
            layouts.add(fingerprint(layout))
            if candidate not in candidates:
                candidates.append(candidate)
        populations = {_population_signature(candidate.get("predicates", [])) for candidate in candidates}
        if len(layouts) == 1 and len(populations) == 1:
            continue
        reason = ("Independent inventories disagree on the requested table population."
                  if len(populations) > 1 else "Independent inventories disagree on the requested table layout.")
        refs = []
        for candidate in candidates:
            refs.extend(ref for ref in candidate["refs"] if ref not in refs)
        merged = {"sheet": sheet, "target": target, "metric": "table",
                  "description": candidates[0]["description"], "refs": refs}
        if len(populations) == 1 and all(c.get("output_columns") for c in candidates):
            layout = {"output_columns": candidates[0]["output_columns"]}
            try:
                for candidate in candidates[1:]:
                    layout = _merge_table_layout(layout, {"output_columns": candidate["output_columns"]},
                                                 merged, evidence)
            except PlanError:
                pass
            else:
                replacements[sheet, target] = {**merged, **layout, "predicates": candidates[0].get("predicates", [])}
                continue
        replacements[sheet, target] = {**merged, "description": reason, "columns_unresolved": reason}
        issues.append({"category": "inventory_conflict", "sheet": sheet, "cell": target,
                       "reason": reason, "declarations": candidates})
    retained = []
    for declaration in declarations:
        key = declaration["sheet"], declaration["target"]
        if declaration["metric"] == "table" and key in replacements:
            replacement = replacements[key]
            if replacement is not None:
                retained.append(replacement)
                replacements[key] = None
        else:
            retained.append(declaration)
    return make_manifest(template, retained, issues=issues)


def validate_requirement_manifest(manifest, template):
    if (
        not isinstance(manifest, dict)
        or manifest.get("version") != 1
        or manifest.get("template_sha256") != template["sha256"]
    ):
        raise PlanError("An independent requirement manifest for this exact template is required.")
    body = {k: v for k, v in manifest.items() if k != "sha256"}
    if manifest.get("sha256") != fingerprint(body):
        raise PlanError("Independent requirement manifest integrity check failed.")
    if not isinstance(manifest.get("issues"), list) or not all(
        isinstance(i, dict) and i.get("reason") for i in manifest["issues"]
    ):
        raise PlanError("Invalid unresolved independent requirements.")
    checked = make_manifest(template, manifest["requirements"], issues=manifest["issues"])
    if manifest != checked:
        raise PlanError("An independent requirement or original citation was changed or omitted.")


def _matches_predicate(clause, expected):
    if clause.get("op") != expected["op"]:
        return False
    if "field" in expected and str(clause.get("field", "")).casefold() != expected["field"].casefold():
        return False
    if "field_offset" in clause or "field_offset" in expected:
        return ("field_offset" in clause and "field_offset" in expected
                and clause["field_offset"] == expected["field_offset"] and clause.get("value_type") == "date"
                and clause.get("value") == expected["value"])
    if "value_field" in clause or "value_field" in expected:
        return ("value_field" in clause and "value_field" in expected and "value" not in clause
                and clause["value_field"].casefold() == expected["value_field"].casefold()
                and clause.get("value_type", "decimal" if clause["op"] in {"gt", "ge", "lt", "le"} else "exact") == expected["value_type"])
    try:
        if expected.get("value_type") == "percentage":
            return (clause.get("value_type") == "percentage"
                    and percentage_literal(clause.get("value")) == percentage_literal(expected["value"]))
        if clause.get("value_type") == "percentage":
            return False
        return Decimal(str(clause.get("value"))) == Decimal(expected["value"])
    except (InvalidOperation, ValueError):
        return False


def task_satisfies_requirement(task, req):
    if not task or (task.get("sheet"), task.get("target")) != (req["sheet"], req["target"]):
        return False
    if not all(ref in task.get("requirement_refs", []) for ref in req["refs"]):
        return False
    kind, metric = task.get("kind"), req["metric"]
    if kind == "unresolved":
        return bool(task.get("operation", {}).get("reason") and task["operation"].get("category"))
    for expected in req.get("predicates", []):
        from .predicate_tree import entails
        mandatory = any(_matches_predicate(clause, expected) for clause in task["operation"].get("filters", []))
        if not mandatory and "where" in task["operation"]:
            mandatory = entails(task["operation"]["where"], lambda clause: _matches_predicate(clause, expected))
        if not mandatory:
            return False
    columns = operation_output_columns(kind, task["operation"])
    if metric == "table":
        required = [(column["role"], column["heading"]) for column in req.get("output_columns", [])]
        try:
            positions = query_output_offsets(task["operation"])
        except PlanError:
            return False
        return (bool(required) and columns == required
                and positions == [column.get("column_offset", i)
                                  for i, column in enumerate(req.get("output_columns", []))])
    if columns:
        return False
    if metric in AGGREGATES:
        return (
            kind == "aggregate"
            and not task["operation"].get("group_by")
            and task["operation"].get("aggregate") == metric
        )
    return metric == "output" or kind == metric


def check_mappings(cells, tasks, requirements):
    classified = {(c["sheet"], c["cell"]): c for c in cells}
    owners = {(t["sheet"], t["target"]): t for t in tasks}
    for req in requirements:
        key = req["sheet"], req["target"]
        entry, task = classified.get(key, {}), owners.get(key)
        if req["metric"] == "table" and task and task.get("kind") != "unresolved":
            columns = [(c["role"], c["heading"]) for c in req.get("output_columns", [])]
            actual = operation_output_columns(task["kind"], task["operation"])
            if not columns or actual != columns:
                raise PlanError(
                    f"Required output columns at {key[0]}!{key[1]} differ. Expected {columns}, received {actual}."
                )
            expected_offsets = [column.get("column_offset", i) for i, column in enumerate(req["output_columns"])]
            if query_output_offsets(task["operation"]) != expected_offsets:
                raise PlanError(
                    f"Required output column positions at {key[0]}!{key[1]} differ. "
                    f"Expected offsets {expected_offsets}, received {query_output_offsets(task['operation'])}."
                )
        if (
            entry.get("kind") not in {"output", "observation", "formula", "unresolved"}
            or not task
            or entry.get("task_id") != task.get("id")
            or not task_satisfies_requirement(task, req)
            or (entry.get("kind") == "unresolved" and task["kind"] != "unresolved")
        ):
            raise PlanError(
                f"Required {req['metric']} at {key[0]}!{key[1]} needs a matching owner, classification and original citations."
            )


def validate_requirement_mapping(plan, manifest, template):
    validate_requirement_manifest(manifest, template)
    check_mappings(plan["cells"], plan["tasks"], manifest["requirements"])
    anchors = {(r["sheet"], r["target"]) for r in manifest["requirements"]}
    if any((t["sheet"], t["target"]) not in anchors for t in plan["tasks"]):
        raise PlanError("An output task lacks an independently inventoried requirement at its target.")
    if any(issue not in plan["issues"] for issue in manifest["issues"]):
        raise PlanError("An unresolved independent requirement disappeared from the audit plan.")


def requirement_gate_issues(plan, template):
    try:
        validate_requirement_mapping(plan, plan.get("requirement_manifest"), template)
        return []
    except (ValueError, KeyError, TypeError) as exc:
        return [{"category": "requirement_unresolved", "reason": str(exc)}]
