"""Finite natural-language grammar for current, cited audit instructions.

This module only produces declarative syntax. It never evaluates money, chooses
source rows, invokes an agent or rewrites trusted code. Unconsumed material text
is an error rather than a decorative comment.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import re
import unicodedata

from ..contracts import PlanError
from ..expressions import inspect_expression

VERSION = 1


class RuleError(PlanError):
    def __init__(self, category, reason, *, clause=None, candidates=None):
        super().__init__(reason)
        self.category = category
        self.clause = clause
        self.candidates = list(candidates or [])


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


# Spelling abbreviations, not business synonyms. A similarity score is never
# permission to equate distinct financial measures.
ABBREVIATIONS = {"qty": "quantity", "qnt": "quantity", "amt": "amount", "dt": "date",
                 "inv": "invoice", "num": "number", "no": "number", "trn": "transaction"}


def field_key(value):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(value))
    return " ".join(ABBREVIATIONS.get(word, word) for word in re.findall(r"\w+|[%$€£₹]", normalized(text)))


def clean_field(value):
    text = str(value).strip().rstrip(".").strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    if not text or any(char in text for char in "[]\r\n"):
        raise RuleError("unsupported", "A field needs one complete, nonempty heading.", clause=str(value))
    return text


def split_outside(text, separator=r";|\n"):
    """Split grammar delimiters outside quotes, fields and parentheses."""
    masked, depth, bracket, quote = list(text), 0, False, None
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            masked[index] = "\0"
            if char == quote:
                if index + 1 < len(text) and text[index + 1] == quote:
                    masked[index + 1] = "\0"
                    index += 1
                else:
                    quote = None
        elif bracket:
            masked[index] = "\0"
            if char == "]":
                bracket = False
        elif char in ('"', "'"):
            quote = char
            masked[index] = "\0"
        elif char == "[":
            bracket = True
            masked[index] = "\0"
        elif char == "(":
            depth += 1
            masked[index] = "\0"
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise RuleError("unsupported", "Unbalanced parentheses in the instruction.", clause=text)
            masked[index] = "\0"
        elif depth:
            masked[index] = "\0"
        index += 1
    if quote or bracket or depth:
        raise RuleError("unsupported", "Unclosed quoted value, field or parentheses.", clause=text)
    positions = list(re.finditer(separator, "".join(masked), re.I))
    result, start = [], 0
    for match in positions:
        result.append(text[start:match.start()].strip())
        start = match.end()
    result.append(text[start:].strip())
    return result


def fields_list(text):
    return [clean_field(part) for part in split_outside(text, r",|\band\b") if part]


def heading_definition(text):
    parts = split_outside(str(text).strip(), r":=|(?<![<>=!])=(?!=)")
    if len(parts) == 1:
        return clean_field(parts[0]), None
    if len(parts) != 2 or not all(parts):
        raise RuleError("unsupported", "A calculated heading needs exactly one complete label and expression.", clause=str(text))
    return clean_field(parts[0]), parts[1]


NUMBER = r"[+-]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)"
def number_literal(text):
    from ..numeric_literals import parse_number_literal
    try:
        return parse_number_literal(text)
    except ValueError as exc:
        raise RuleError("unsupported", str(exc), clause=str(text)) from exc


COMPARISONS = {
    "greater than or equal to": "ge", "less than or equal to": "le", "not equal to": "ne",
    "on or before": "le", "on or after": "ge", "no less than": "ge", "no more than": "le",
    "more than": "gt", "greater than": "gt", "less than": "lt", "fewer than": "lt",
    "at least": "ge", "at most": "le", "equal to": "eq", "exactly": "eq",
    "above": "gt", "below": "lt", "before": "lt", "after": "gt",
    ">=": "ge", "<=": "le", "!=": "ne", "<>": "ne", "≥": "ge", "≤": "le", "≠": "ne", ">": "gt", "<": "lt", "=": "eq",
}
COMPARISON_PATTERN = "|".join(re.escape(token) for token in sorted(COMPARISONS, key=len, reverse=True))
AGGREGATES = {"sum": "sum", "total": "sum", "count": "count", "number": "count", "average": "average", "mean": "average", "avg": "average",
              "minimum": "min", "min": "min", "maximum": "max", "max": "max", "distinct count": "count_distinct", "count distinct": "count_distinct",
              "count_distinct": "count_distinct", "number of distinct": "count_distinct", "count of distinct": "count_distinct",
              "number of unique": "count_distinct", "count of unique": "count_distinct"}
AGG_PATTERN = "|".join(re.escape(key) for key in sorted(AGGREGATES, key=len, reverse=True))


def date_bound(text, scope):
    raw = normalized(text).removeprefix("the ")
    aliases = {"period start": "period_start", "sample start": "period_start", "audit start": "period_start",
               "period end": "period_end", "sample end": "period_end", "audit end": "period_end"}
    if raw in aliases:
        if not scope.get(aliases[raw]):
            raise RuleError("missing", "A relative date needs a cited current reporting period.", clause=text)
        return {"base": aliases[raw], "months": 0}
    shift = re.fullmatch(r"(\d+)\s+(months?|years?|days?|weeks?)\s+(before|after)\s+(.+)", raw)
    if shift:
        base = date_bound(shift[4], scope)
        if not isinstance(base, dict) or base.get("months") != 0:
            raise RuleError("unsupported", "A relative calendar shift needs one current period anchor.", clause=text)
        amount = int(shift[1]) * (-1 if shift[3] == "before" else 1)
        unit = shift[2].rstrip("s")
        return {"base": base["base"], **({"months": amount * (12 if unit == "year" else 1)} if unit in {"month", "year"}
                                       else {"days": amount * (7 if unit == "week" else 1)})}
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError as exc:
            raise RuleError("contradictory", "The instruction contains an invalid calendar date.", clause=text) from exc
    if re.search(r"\d{1,2}/\d{1,2}/\d{4}", raw):
        raise RuleError("ambiguous", "A numeric slash date needs an explicit date order or ISO date.", clause=text)
    return None


def literal(text, field, scope):
    raw = text.strip().rstrip(".").strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        return raw[1:-1].replace(raw[0]*2, raw[0]), "text"
    bound = date_bound(raw, scope)
    if bound is not None:
        return bound, "date"
    match = re.fullmatch(r"(.+?)\s*(%|percent|percentage points?|per cent|units?|quantit(?:y|ies)|days?|months?|years?|kg|grams?|g)?", raw, re.I)
    if match:
        value = number_literal(match[1])
        if value is not None:
            unit = normalized(match[2] or "")
            if unit in {"%", "percent", "per cent"}:
                return value + "%", "percentage"
            if unit.startswith("percentage point"):
                return value, "percent_points"
            if unit:
                words = set(field_key(field).split())
                expected = {"unit": {"quantity", "unit", "units", "difference"}, "quantity": {"quantity"},
                            "day": {"day", "days", "age"}, "month": {"month", "months"}, "year": {"year", "years"},
                            "kg": {"kg", "kilograms"}, "g": {"g", "grams"}, "gram": {"g", "grams"}}
                if not words.intersection(expected.get(unit.rstrip("s"), {unit, unit.rstrip("s")})):
                    raise RuleError("ambiguous", "The requested unit is not established by the named field; no conversion is assumed.", clause=text)
            return value, "decimal"
    if normalized(raw) in {"blank", "empty", "null", "missing"}:
        raise RuleError("unsupported", "Blank-value predicates need an explicit shared nullable-selection contract.", clause=text)
    if raw and not re.search(r"[0-9<>!=;]|\b(?:and|or|where|exclude|include|except|unless)\b", raw, re.I):
        return raw, "text"
    raise RuleError("unsupported", "The complete comparison value was not understood.", clause=text)


def condition(text, scope):
    raw = text.strip().rstrip(".").strip()
    blank = re.fullmatch(r"(.+?)\s+is\s+(not\s+)?(?:blank|empty|null)", raw, re.I)
    if blank:
        return [{"field": clean_field(blank[1]), "op": "is_not_blank" if blank[2] else "is_blank"}]
    # BETWEEN owns its internal conjunction; all other conjunctions split only
    # outside bracketed field names and quoted identities.
    between = re.fullmatch(r"(.+?)\s+(?:is\s+)?between\s+(.+?)\s+and\s+(.+)", raw, re.I)
    if between and len(split_outside(between[3], r"\band\b|\bor\b")) == 1:
        field = clean_field(between[1])
        low, low_type = literal(between[2], field, scope)
        high, high_type = literal(between[3], field, scope)
        if high_type == "percentage" and low_type == "decimal":
            low, low_type = low + "%", high_type
        if low_type != high_type:
            raise RuleError("ambiguous", "Range endpoints use different units.", clause=raw)
        if low_type == "decimal" and Decimal(low) > Decimal(high):
            raise RuleError("contradictory", "The lower range bound exceeds the upper bound.", clause=raw)
        return [{"field": field, "op": "ge", "value": low, "value_type": low_type},
                {"field": field, "op": "le", "value": high, "value_type": high_type}]
    parts = split_outside(raw, r"\band\b")
    if len(parts) > 1:
        return [clause for part in parts for clause in condition(part, scope)]
    if len(split_outside(raw, r"\bor\b(?!\s+(?:more|less|fewer|above|below|equal to|before|after)\b)")) > 1:
        raise RuleError("unsupported", "OR predicates require a shared disjunctive selection contract.", clause=raw)
    membership = re.fullmatch(r"(.+?)\s+(?:is\s+)?(?:one of|in)\s*\((.+)\)", raw, re.I)
    if membership:
        field = clean_field(membership[1])
        values = [literal(part, field, scope) for part in split_outside(membership[2], r",")]
        if len({item[1] for item in values}) != 1:
            raise RuleError("ambiguous", "Membership values use different types.", clause=raw)
        return [{"field": field, "op": "in", "value": [item[0] for item in values], "value_type": values[0][1]}]
    contains = re.fullmatch(r"(.+?)\s+contains\s+(.+)", raw, re.I)
    if contains:
        field = clean_field(contains[1])
        value, value_type = literal(contains[2], field, scope)
        if value_type != "text":
            raise RuleError("unsupported", "Contains requires a text literal.", clause=raw)
        return [{"field": field, "op": "contains", "value": value, "value_type": "text"}]
    match = re.fullmatch(r"(.+?)\s*(?:is\s+|having\s+)?(" + COMPARISON_PATTERN + r")\s*(.+)", raw, re.I)
    if match:
        field = clean_field(re.sub(r"\s+(?:is|having)$", "", match[1], flags=re.I))
        operand = re.fullmatch(r"\[([^\[\]\r\n]+)\](?:\s+as\s+(exact|text|decimal|date))?", match[3].strip(), re.I)
        if operand:
            operator = COMPARISONS[normalized(match[2])]
            mode = (normalized(operand[2]) if operand[2] else "date" if re.search(r"\b(?:before|after)\b", match[2], re.I)
                    else "decimal" if operator in {"gt", "ge", "lt", "le"} else "exact")
            return [{"field": field, "op": operator, "value_field": clean_field(operand[1]), "value_type": mode}]
        value, value_type = literal(match[3], field, scope)
        if COMPARISONS[normalized(match[2])] in {"gt", "ge", "lt", "le"} and value_type == "text":
            raise RuleError("ambiguous", "An ordered comparison needs a proven numeric or date bound; lexical text ordering must be stated explicitly.", clause=raw)
        return [{"field": field, "op": COMPARISONS[normalized(match[2])], "value": value, "value_type": value_type}]
    suffix = re.fullmatch(r"(.+?)\s+(" + NUMBER + r"\s*(?:units?|%|percent|days?)?)\s+or\s+(more|above|less|below|fewer)", raw, re.I)
    if suffix:
        field = clean_field(re.sub(r"\s+(?:is|having)$", "", suffix[1], flags=re.I))
        value, value_type = literal(suffix[2], field, scope)
        return [{"field": field, "op": "ge" if normalized(suffix[3]) in {"more", "above"} else "le", "value": value, "value_type": value_type}]
    raise RuleError("unsupported", "A condition must state a complete supported field comparison.", clause=raw)


def boolean_condition(text, scope):
    raw = text.strip().rstrip(".").strip()
    if raw.startswith("(") and raw.endswith(")"):
        try:
            split_outside(raw[1:-1])
        except RuleError:
            pass
        else:
            return boolean_condition(raw[1:-1], scope)
    parts = split_outside(raw, r"\bor\b(?!\s+(?:more|less|fewer|above|below|equal to|before|after)\b)")
    if len(parts) > 1:
        return {"any": [boolean_condition(part, scope) for part in parts]}
    if re.match(r"not\s+", raw, re.I):
        return {"not": boolean_condition(raw[4:], scope)}
    # BETWEEN owns its internal conjunction.
    if not re.search(r"\bbetween\b", raw, re.I):
        parts = split_outside(raw, r"\band\b")
        if len(parts) > 1:
            return {"all": [boolean_condition(part, scope) for part in parts]}
    leaves = condition(raw, scope)
    return leaves[0] if len(leaves) == 1 else {"all": leaves}


def append_condition(result, key, text, scope):
    tree = boolean_condition(text, scope)
    def flat(node):
        if "field" in node:
            return [node]
        if "all" in node:
            values = [flat(child) for child in node["all"]]
            return [item for value in values for item in value] if all(value is not None for value in values) else None
        return None
    clauses = flat(tree)
    if clauses is not None:
        result[key].extend(clauses)
    else:
        tree_key = "where" if key == "filters" else "having_where"
        prior = result.get(tree_key)
        result[tree_key] = {"all": [prior, tree]} if prior else tree


def aggregate(text):
    raw = text.strip().rstrip(".").strip()
    call = re.fullmatch(r"(" + AGG_PATTERN + r")\s*\((.*?)\)", raw, re.I)
    phrase = re.fullmatch(r"(" + AGG_PATTERN + r")\s+(?:of\s+)?(.+)", raw, re.I)
    tail = re.fullmatch(r"(.+?)\s+(total|sum|average|mean|minimum|maximum|count)", raw, re.I)
    if call or phrase:
        match = call or phrase
        metric, field = AGGREGATES[normalized(match[1])], match[2].strip()
    elif tail:
        metric, field = AGGREGATES[normalized(tail[2])], tail[1].strip()
    else:
        return None
    if metric == "count" and normalized(field) in {"", "rows", "records", "transactions", "entries", "items", "instances", "occurrences", "*"}:
        field = None
    elif metric == "count":
        metric = "count_nonblank"
    elif not field:
        raise RuleError("unsupported", "A numeric aggregate needs its current source field.", clause=text)
    return {"aggregate": metric, **({"field": field.strip("[] ") if field.startswith("[") and field.endswith("]") and field.count("[") == 1 else field} if field else {})}


def expression(text, fields):
    """Translate bounded arithmetic phrases and exact headings to shared syntax."""
    raw = text.strip().rstrip(".").strip()
    for prefix, separator, operator in (("difference between", r"\band\b", "-"), ("product of", r"\band\b", "*"),
                                        ("sum of", r"\band\b", "+"), ("ratio of", r"\bto\b", "/")):
        if normalized(raw).startswith(prefix + " "):
            parts = split_outside(raw[len(prefix):].strip(), separator)
            if len(parts) != 2:
                raise RuleError("unsupported", "The arithmetic phrase needs exactly two operands.", clause=text)
            return "(" + expression(parts[0], fields) + operator + expression(parts[1], fields) + ")"
    replacements = {"multiplied by": "*", "divided by": "/", "minus": "-", "plus": "+", "times": "*"}
    for phrase, token in replacements.items():
        raw = re.sub(r"\b" + phrase + r"\b", token, raw, flags=re.I)
    # Existing bracketed fields remain literal, and functions retain their names.
    parts = re.split(r'(\[[^\[\]\r\n]+\]|"(?:[^"]|"")*")', raw)
    names = sorted(set(fields), key=lambda value: (-len(value), value.casefold()))
    for index in range(0, len(parts), 2):
        value = parts[index]
        if names:
            pattern = r"(?<!\w)(?:" + "|".join(re.escape(name) for name in names) + r")(?!\w)"
            value = re.sub(pattern, lambda match: match[0] if re.match(r"\s*\(", match.string[match.end():]) else "[" + match[0] + "]", value, flags=re.I)
        parts[index] = value
    compiled = "".join(parts)
    try:
        inspect_expression(compiled)
    except ValueError as exc:
        raise RuleError("unsupported", "The arithmetic expression is outside the shared bounded language: " + str(exc), clause=text) from exc
    return compiled


def parse_instruction(text, *, scope=None):
    """Compile complete clauses without consulting source values or a model."""
    scope = scope or {}
    clauses = [part.strip().rstrip(".").strip() for part in split_outside(text) if part.strip()]
    if not clauses:
        raise RuleError("unsupported", "The output has no current instruction.")
    result = {"version": VERSION, "filters": [], "having": [], "group_by": [], "order_by": [],
              "definitions": {}, "aliases": {}, "scope_fields": {}, "scope_fields_by_source": {}, "date_basis_by_source": {}, "date_basis_declarations": [], "units": {}, "joins": [], "coverage": []}
    for original in clauses:
        clause = re.sub(r"^\s*(?:[-•]\s+|\d+[.)]\s+)", "", original).strip()
        cover = {"text": original, "status": "parsed"}
        source = re.fullmatch(r"(?:source|from|source type)\s*:\s*(.+)", clause, re.I)
        if source:
            if "source" in result and result["source"] != source[1].strip():
                raise RuleError("ambiguous", "Conflicting source populations need an explicit join or union.", clause=clause)
            result["source"] = source[1].strip(' []"')
            cover["kind"] = "source"
        elif match := re.fullmatch(r"(?:(inner|left|full|semi|anti)\s+)?join\s+(.+?)\s+on\s+(.+?)\s*=\s*(.+?)\s+(?:as|using)\s+(exact|text|decimal|date)(?:\s+keys?)?\s+(?:cardinality\s+)?(one to one|one to many|many to one|many to many)", clause, re.I):
            result["joins"].append({"source": match[2].strip(' []"'), "how": normalized(match[1] or "inner"),
                                    "on": [{"left": clean_field(match[3]), "right": clean_field(match[4]), "type": normalized(match[5])}],
                                    "cardinality": normalized(match[6]).replace(" ", "_")})
            cover["kind"] = "join"
        elif match := re.fullmatch(r"(?:unit of\s+)?(.+?)\s+(?:unit\s*:?|is(?: stored as)?(?: a)?|:)\s+(fraction|percent(?:age)?[ _-]points?)", clause, re.I):
            result["units"][clean_field(match[1])] = "fraction" if normalized(match[2]) == "fraction" else "percent_points"
            cover["kind"] = "unit"
        elif match := re.fullmatch(r"(?:group(?:ed)? by|per)\s*:?\s+(.+)", clause, re.I):
            result["group_by"].extend(fields_list(match[1])); cover["kind"] = "group"
        elif match := re.fullmatch(r"(?:sort|order)(?:ed)? by\s*:?\s+(.+)", clause, re.I):
            for part in split_outside(match[1], r","):
                order = re.fullmatch(r"(.+?)(?:\s+(ascending|descending|asc|desc))?", part, re.I)
                result["order_by"].append({"field": clean_field(order[1]), "direction": "desc" if normalized(order[2] or "").startswith("desc") else "asc"})
            cover["kind"] = "sort"
        elif match := re.fullmatch(r"(?:calculate|compute|define)\s+(.+?)\s*(?:=|\s+as\s+)\s*(.+)", clause, re.I):
            name = clean_field(match[1])
            if name in result["definitions"]:
                raise RuleError("contradictory", "A calculated output is defined twice.", clause=clause)
            result["definitions"][name] = match[2]; cover["kind"] = "calculation"
        elif match := re.fullmatch(r"(?:field alias|alias|map field)\s+(.+?)\s+(?:means|to|=)\s+(.+)", clause, re.I):
            result["aliases"][clean_field(match[1])] = clean_field(match[2]); cover["kind"] = "alias"
        elif match := re.fullmatch(r"date basis(?: for\s+(.+?))?(?:\s*:\s*|\s+)(transaction|snapshot(?: start| end)?)", clause, re.I):
            basis = "transaction" if normalized(match[2]) == "transaction" else "snapshot_start" if normalized(match[2]).endswith("start") else "snapshot_end"
            if basis != "transaction" and not scope.get("period_start" if basis.endswith("start") else "period_end"):
                raise RuleError("missing", "A snapshot date basis needs the cited current reporting boundary.", clause=clause)
            owner, key = (result["date_basis_by_source"], match[1].strip(' []"')) if match[1] else (result, "date_basis")
            if key in owner and owner[key] != basis:
                raise RuleError("contradictory", "The same current source has conflicting date basis declarations.", clause=clause)
            owner[key] = basis; cover["kind"] = "date_basis"
            result["date_basis_declarations"].append({"mode": basis, "text": original, **({"source": key} if match[1] else {})})
        elif match := re.fullmatch(r"as (?:of|at) (?:the )?(?:sample|period|audit) (start|end)", clause, re.I):
            basis = "snapshot_" + normalized(match[1])
            if not scope.get("period_" + normalized(match[1])):
                raise RuleError("missing", "A snapshot date basis needs the cited current reporting boundary.", clause=clause)
            if result.get("date_basis") not in (None, basis):
                raise RuleError("contradictory", "The current snapshot boundary conflicts with another date basis.", clause=clause)
            result["date_basis"] = basis; cover["kind"] = "date_basis"
            result["date_basis_declarations"].append({"mode": basis, "text": original})
        elif match := re.fullmatch(r"(company|branch|date) field for\s+(.+?)\s*:\s*(.+)", clause, re.I):
            population = match[2].strip(' []"')
            mappings = result["scope_fields_by_source"].setdefault(population, {})
            dimension, field = normalized(match[1]), clean_field(match[3])
            if dimension in mappings and mappings[dimension] != field:
                raise RuleError("contradictory", "The same current source has conflicting scope field declarations.", clause=clause)
            mappings[dimension] = field; cover["kind"] = "scope_mapping"
        elif match := re.fullmatch(r"(company|branch|date) field\s*:?\s+(.+)", clause, re.I):
            result["scope_fields"][normalized(match[1])] = clean_field(match[2]); cover["kind"] = "scope_mapping"
        elif match := re.fullmatch(r"(?:round|rounding)(?: results)?(?: to)?\s+(\d+)\s+(?:decimal places|places)(?:\s+(half even|half up|down))?", clause, re.I):
            if match[2] is None:
                raise RuleError("ambiguous", "The rounding mode must be explicit (half even, half up or down).", clause=clause)
            result["rounding"] = {"places": int(match[1]), "mode": normalized(match[2]).replace(" ", "_")}; cover["kind"] = "rounding"
        elif match := re.fullmatch(r"(?:deduplicate|remove duplicates)(?: by)\s+(.+)", clause, re.I):
            result["deduplicate_by"] = fields_list(match[1]); cover["kind"] = "deduplication"
        elif match := re.fullmatch(r"(?:where|with|filter(?: by)?|include(?: rows| records)? where|having)\s+(.+)", clause, re.I):
            key = "having" if normalized(clause).startswith("having ") else "filters"
            append_condition(result, key, match[1], scope); cover["kind"] = key
        elif match := re.fullmatch(r"(?:source )?header row is (\d+)", clause, re.I):
            result["header_row"] = int(match[1]); cover["kind"] = "source_header"
        elif match := re.fullmatch(r"detail records have (.+?) populated(?:;? exclude (?:summary|structural) rows with (?:these|the same) fields blank)?", clause, re.I):
            result["detail_fields"] = fields_list(match[1]); cover["kind"] = "source_detail"
        elif re.fullmatch(r"(?:title|report title|display title)\s*:.+", clause, re.I):
            cover["kind"] = "presentation"
        else:
            # A primary output verb is optional for familiar metric headings.
            primary = re.sub(r"^(?:write|enter|report|record|display|show|put|calculate|compute)\s+(?:the\s+)?", "", clause, flags=re.I)
            if re.match(r"^(?:show|display|report)\s+(?:all|each|rows|records|transactions)\b", clause, re.I):
                primary = "list " + primary
            # Split the selection from later semantics at the original words.
            segments = split_outside(primary, r"\s+(?=(?:where|having|group by|sort by|order by)\s)")
            primary, extras = segments[0], segments[1:]
            source_match = re.fullmatch(r"(.+?)\s+from\s+(.+)", primary, re.I)
            if source_match:
                primary = source_match[1].strip()
                if "source" in result and result["source"] != source_match[2].strip(' []"'):
                    raise RuleError("ambiguous", "The instruction names conflicting source populations.", clause=clause)
                result["source"] = source_match[2].strip(' []"')
            primary = re.sub(r"^the\s+", "", primary, flags=re.I)
            metric = aggregate(primary)
            if metric:
                if "kind" in result:
                    raise RuleError("ambiguous", "One output instruction contains multiple primary operations.", clause=clause)
                result.update(kind="aggregate", **metric)
            elif match := re.fullmatch(r"(?:list|select|table of|details of|all|each)\s+(.+)", primary, re.I):
                if "kind" in result:
                    raise RuleError("ambiguous", "One output instruction contains multiple primary operations.", clause=clause)
                field_text = re.sub(r"^(?:each|all)\s+", "", match[1], flags=re.I)
                result.update(kind="table", requested_fields=[] if normalized(field_text) in {"records", "rows", "transactions", "details"} else fields_list(field_text))
            elif match := re.fullmatch(r"(?:lookup|look up|find)\s+(.+)", primary, re.I):
                result.update(kind="lookup", field=clean_field(match[1]))
            elif match := re.fullmatch(r"(?:apply|use) approved method\s+([A-Za-z0-9_:\-]+)\s+(?:to|for)\s+(.+)", primary, re.I):
                result.update(kind="approved_method", method_id=match[1], field=clean_field(match[2]))
            elif match := re.fullmatch(r"(?:expression|value)\s*:\s*(.+)", primary, re.I):
                result.update(kind="expression", expression=match[1])
            elif result["definitions"] and not result.get("kind"):
                raise RuleError("unsupported", "A calculation definition needs a destination or output heading.", clause=clause)
            else:
                raise RuleError("unsupported", "The material instruction was not fully compiled.", clause=clause)
            cover["kind"] = "selection"
            for extra in extras:
                key, value = re.split(r"\s+", extra, maxsplit=1)
                if normalized(key) in {"where", "having"}:
                    append_condition(result, "filters" if normalized(key) == "where" else "having", value, scope)
                elif normalized(key) == "group" and value.lower().startswith("by "):
                    result["group_by"].extend(fields_list(value[3:]))
                else:
                    raise RuleError("unsupported", "Use a complete sort clause with an explicitly named output.", clause=extra)
        result["coverage"].append(cover)
    if not result.get("kind"):
        if len(result["definitions"]) == 1:
            result.update(kind="expression", expression=next(iter(result["definitions"].values())))
        else:
            raise RuleError("unsupported", "No primary output operation is stated in the current instruction.", clause=text)
    return result
