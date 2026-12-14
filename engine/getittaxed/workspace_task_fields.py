"""Bind supported conversational requests to actual admitted source fields.

An intent is not a financial plan and does not execute generated code. The
local grammar only carries names, separate grouping dimensions, and a view
preference into the existing checked analytics engine. Unknown or ambiguous
fields require review; they never fall back to a convenient amount column.
"""
import re

from .workspace_periods import WINDOW, PERIOD_COUNT, CUSTOM, ROLLING, CADENCE, UNITS
from .analytics_input import _ALIASES, _MEASURES, normalize
from .workspace_scope_intent import split_scope, validate_scope

_LABEL = re.compile(r'"([^"]+)"|\[([^\]]+)\]')
_TOKEN = re.compile(r"@field([0-9]+)@")
_ACTION = re.compile(r"^(?:please\s+)?(?P<verb>analy[sz]e and forecast|compare and forecast|"
                     r"analy[sz]e|compare|summari[sz]e|show|forecast|predict|project)\b", re.I)
_TEMPORAL = re.compile(r"(?:" + "|".join(sorted(map(re.escape, CADENCE), key=len, reverse=True))
                       + r")(?:\s*(?:and|,)\s*(?:" + "|".join(sorted(map(re.escape, CADENCE), key=len, reverse=True)) + r"))*", re.I)
_GENERIC = {"", "the", "all", "everything", "all data", "the data", "my data", "data",
            "this data", "the current measure", "current measure", "the selected measure",
            "selected measure", "the current period", "current period", "the recorded change",
            "recorded change", "total", "totals", "growth", "summary"}
_SCOPE = re.compile(r"\b(?:where|between|after|before|only|above|below|greater than|less than|"
                    r"at least|at most|top|bottom|from|until|through|during)\b|"
                    r"\b(?:in|for)\s+(?:19|20)\d{2}\b", re.I)
_COMPARISON = re.compile(r"\b(?:the\s+)?(?:current|this|last|previous)\s+(day|week|month|quarter|year|period)"
                         r"\s+(?:vs\.?|versus|with|against|and)\s+(?:the\s+)?(?:current|this|last|previous)\s+\1\b", re.I)


def _collapse(value):
    return " ".join(value.split())


def _trim_temporal(value):
    value = _collapse(value.strip(" ,"))
    if _TEMPORAL.fullmatch(value):
        return ""
    # Cadence suffixes can be phrased without a duration, e.g. sales weekly.
    # A quoted heading is never touched. An ambiguous leading word (monthly
    # charges) remains a field name; quote it to disambiguate cadence too.
    return _collapse(re.sub(r"\s+(?:" + _TEMPORAL.pattern + r")$", "", value, flags=re.I))


def _reference(value, literals):
    value = _collapse(value.strip(" ,"))
    token = _TOKEN.fullmatch(value)
    if token:
        index = int(token[1])
        if index >= len(literals):
            raise ValueError("Invalid quoted field.")
        label, exact = literals[index], True
    else:
        if _TOKEN.search(value) or any(c in value for c in '"[]'):
            raise ValueError("Quote each complete field name separately.")
        label, exact = value, False
    if not label.strip() or len(label) > 512 or not label.isprintable():
        raise ValueError("Choose a nonempty field name.")
    return {"label": label, "exact": exact}


def plan_fields(text, action):
    """Return a bounded source-binding plan for supported imperative questions.

    Calendar and scenario semantics remain owned by the earlier parser.
    A named filter or unsupported scope qualifier must not disappear.
    """
    if action not in ("analytics", "forecast") or not text:
        return {}
    if _TOKEN.search(text):
        raise ValueError("Use ordinary quoted field names.")
    literals = []
    def mask(match):
        literals.append(match[1] or match[2])
        return "@field" + str(len(literals) - 1) + "@"
    masked = _LABEL.sub(mask, text.strip().rstrip("?.!"))
    leading = _ACTION.match(masked)
    if not leading:
        return {}
    body = masked[leading.end():].strip()
    if any(c in body for c in '"[]'):
        raise ValueError("Close the quoted field name.")
    # A single combined operation is supported; separate measures or goals
    # must be submitted separately rather than collapsing one of them.
    if re.search(r"\b(?:and|then)\s+(?:analy[sz]e|compare|forecast|predict|show)\b", body, re.I):
        raise ValueError("Ask one measure at a time, or use 'Analyze and forecast' for the same measure.")
    body, scope = split_scope(body, literals)
    if _SCOPE.search(body):
        raise ValueError("Use the date, rank and filter controls for this scope. No requested restriction was dropped.")
    focus = "comparison" if leading["verb"].casefold().startswith("compare") else "default"
    if _COMPARISON.search(body):
        focus = "comparison"
        body = _COMPARISON.sub("", body)
    if action == "forecast":
        for pattern in (WINDOW, PERIOD_COUNT, CUSTOM, ROLLING):
            body = re.sub(pattern.pattern, " ", body, flags=re.I)
        body = re.sub(r"\b(?:increase|rise|grow|drop|fall|decrease|decline)\w*\s+(?:by\s+)?"
                      r"\d+(?:\.\d+)?\s*%", "", body, flags=re.I)
    # A terminal field list can use ordinary language or exact quoted headings.
    pieces = re.split(r"(?:^|\s+)(?:grouped\s+)?by\s+", body.strip(), flags=re.I)
    if len(pieces) > 2:
        raise ValueError("Use one grouping list with fields separated by 'and' or commas.")
    measure = _trim_temporal(pieces[0])
    if measure.casefold().startswith("metric "):
        measure = measure[7:].strip()
    result = {"focus": focus}
    if scope:
        result["scope"] = scope
    if measure.casefold() not in _GENERIC:
        # Simple descriptions such as "sales growth" retain the actual
        # measure name. More complex calculations need the explicit controls.
        if focus == "comparison" and measure.casefold().endswith(" growth"):
            measure = measure[:-7].strip()
        measures = re.split(r"\s+and\s+|,\s*", measure, flags=re.I)
        if len(measures)>1 and action!="analytics":
            raise ValueError("Choose one forecast measure at a time; compare multiple observed measures separately.")
        if len(measures)>9:
            raise ValueError("Choose one primary and at most eight additional measures.")
        result["metric"] = _reference(measures[0], literals)
        if len(measures)>1:
            result["measures"] = [_reference(name, literals) for name in measures[1:]]
    if len(pieces) == 2:
        group_text = _trim_temporal(pieces[1])
        if not group_text:
            raise ValueError("Choose a grouping field after 'by'.")
        fields = []
        for value in re.split(r"\s+and\s+|,\s*", group_text, flags=re.I):
            value = value.strip()
            if value.casefold() in UNITS or value.casefold() in CADENCE:
                # The calendar parser already controls period aggregation.
                continue
            fields.append(_reference(value, literals))
        if fields:
            if len(fields) > 16:
                raise ValueError("Choose at most 16 grouping dimensions in one question.")
            result["dimensions"] = fields
    return result


def _role(label, allowed):
    name = normalize(label)
    singular = name[:-1] if name.endswith("s") else name
    matches = [role for role, aliases in _ALIASES.items() if role in allowed and
               (name == normalize(role) or name in aliases or singular in aliases)]
    return matches[0] if len(matches) == 1 else None


def _check(reference):
    if (not isinstance(reference, dict) or set(reference) != {"label", "exact"}
            or type(reference["exact"]) is not bool or not isinstance(reference["label"], str)
            or not reference["label"].strip() or len(reference["label"]) > 512):
        raise ValueError("Malformed source field reference.")


def validate(plan):
    if not isinstance(plan, dict) or set(plan) - {"focus", "metric", "dimensions", "scope", "measures"}:
        raise ValueError("Unknown source binding request.")
    if plan.get("focus", "default") not in ("default", "comparison"):
        raise ValueError("Unknown analytical presentation focus.")
    if "scope" in plan:
        validate_scope(plan["scope"])
    if "metric" in plan:
        _check(plan["metric"])
    if "measures" in plan:
        if "metric" not in plan or not isinstance(plan["measures"],list) or not 1<=len(plan["measures"])<=8:
            raise ValueError("Choose a primary and up to eight additional named measures.")
        for item in plan["measures"]:
            _check(item)
    if "dimensions" in plan:
        if not isinstance(plan["dimensions"], list) or not 1 <= len(plan["dimensions"]) <= 16:
            raise ValueError("Choose between one and 16 grouping dimensions.")
        for item in plan["dimensions"]:
            _check(item)


def bind_measure(tables, reference):
    """Resolve before fact combination, without dropping differently named candidates."""
    _check(reference)
    label = reference["label"]
    role = None if reference["exact"] else _role(label, _MEASURES - {"target"})
    candidates = {}
    for table in tables:
        exact = [c for c in table.columns if normalize(c) == normalize(label)]
        named = exact + ([table.roles[role]] if role in table.roles else [])
        for name in named:
            candidates.setdefault(normalize(name), name)
    if len(candidates) != 1:
        raise ValueError(f"Measure {label!r} is unavailable or ambiguous. Select its exact source heading "
                         "and compatible source files.")
    return next(iter(candidates.values()))


def bind_dimensions(columns, roles, references):
    result = []
    for reference in references:
        _check(reference)
        label = reference["label"]
        exact = [c for c in columns if normalize(c) == normalize(label)]
        role = None if reference["exact"] else _role(label, _ALIASES.keys())
        possible = list(dict.fromkeys(exact + ([roles[role]] if role in roles else [])))
        if len(possible) != 1:
            raise ValueError(f"Grouping field {label!r} is unavailable or ambiguous. Select its exact source heading.")
        if possible[0] in result:
            raise ValueError("Two grouping names refer to the same physical field.")
        result.append(possible[0])
    return result
