"""Exact, bounded conversational scope clauses; never an executable expression.

The existing verified row-selection and ranking engines remain authoritative.
A clause that is not completely understood is rejected rather than ignored.
Quoted values are literal text, not instructions, numbers or wildcards.
"""
from datetime import date
import re

from .analytics_input import normalize, resolve

_CLAUSE = re.compile(r"\b(where|from|top|bottom)\b", re.I)
_EQUAL = re.compile(r"(@field\d+@)\s*=\s*(@field\d+@)", re.I)
_LITERAL = re.compile(r"@field(\d+)@", re.I)
_RANGE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+to\s+(\d{4}-\d{2}-\d{2})", re.I)


def _literal(token, literals):
    match = _LITERAL.fullmatch(token)
    if not match or int(match[1]) >= len(literals):
        raise ValueError("Quote the complete field and value in an exact filter.")
    value = literals[int(match[1])]
    if not isinstance(value, str) or not value.strip() or len(value) > 512 or not value.isprintable():
        raise ValueError("Choose a nonempty literal field or value of at most 512 characters.")
    return value


def split_scope(body, literals):
    matches = list(_CLAUSE.finditer(body))
    if not matches:
        return body, {}
    core = body[:matches[0].start()].strip(" ;,")
    if not core:
        raise ValueError("Name the measure before filters, dates or ranks.")
    scope = {}
    seen = set()
    for i, match in enumerate(matches):
        kind = match[1].casefold()
        raw = body[match.end():matches[i+1].start() if i+1<len(matches) else len(body)].strip(" ;,")
        category = "rank" if kind in ("top", "bottom") else kind
        if category in seen:
            raise ValueError("Specify each scope clause only once.")
        seen.add(category)
        if kind == "where":
            filters = {}
            for part in re.split(r"\s+and\s+", raw, flags=re.I):
                pair = _EQUAL.fullmatch(part.strip())
                if not pair:
                    raise ValueError('Use exact filters such as where [Region] = "East" and [Branch] = "A".')
                field, value = (_literal(token, literals) for token in pair.groups())
                if normalize(field) in {normalize(k) for k in filters}:
                    raise ValueError("Choose one exact value per filter field.")
                filters[field] = value
            if len(filters)>16:
                raise ValueError("Use at most 16 question filters.")
            scope["filters"] = filters
        elif kind == "from":
            interval = _RANGE.fullmatch(raw)
            if not interval:
                raise ValueError("Use inclusive dates: from YYYY-MM-DD to YYYY-MM-DD.")
            first, last = map(date.fromisoformat, interval.groups())
            if first > last:
                raise ValueError("Choose ordered inclusive dates.")
            scope.update(start=first.isoformat(), end=last.isoformat())
        else:
            if not re.fullmatch(r"[1-9]\d{0,5}", raw):
                raise ValueError("Place a positive top or bottom rank count after the measure and grouping.")
            scope.update(rank_limit=int(raw), rank_direction=kind, include_ties=True)
    return core, scope


def validate_scope(scope):
    if not isinstance(scope, dict) or set(scope)-{"filters","start","end","rank_limit","rank_direction","include_ties"}:
        raise ValueError("Unknown question scope.")
    if "filters" in scope:
        filters = scope["filters"]
        if (not isinstance(filters, dict) or not 1<=len(filters)<=16 or
                any(not isinstance(k,str) or not isinstance(v,str) or not k.strip() or not v.strip()
                    or max(len(k),len(v))>512 or not k.isprintable() or not v.isprintable()
                    for k,v in filters.items()) or len({normalize(k) for k in filters})!=len(filters)):
            raise ValueError("Question filters must contain distinct literal field/value pairs.")
    if "start" in scope or "end" in scope:
        if not all(isinstance(scope.get(k),str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}",scope[k])
                   for k in ("start","end")) or date.fromisoformat(scope["start"])>date.fromisoformat(scope["end"]):
            raise ValueError("Question dates must be ordered ISO days.")
    if {"rank_limit","rank_direction","include_ties"} & scope.keys():
        if (type(scope.get("rank_limit")) is not int or not 1<=scope["rank_limit"]<=999999
                or scope.get("rank_direction") not in ("top","bottom") or scope.get("include_ties") is not True):
            raise ValueError("Question rankings require a positive count, direction and inclusive ties.")


def bind_scope(params, columns, question):
    """Merge controls and exact clauses without silently replacing a restriction."""
    validate_scope(question)
    result = dict(params)
    existing = params.get("filters", {})
    if not isinstance(existing, dict):
        raise ValueError("Filters must be named values.")
    bound = {resolve(columns, key): value for key,value in existing.items()}
    if len(bound)!=len(existing):
        raise ValueError("Multiple filters resolve to the same field.")
    chosen = {}
    if "filters" in question:
        requested = {resolve(columns, key): value for key,value in question["filters"].items()}
        if len(requested)!=len(question["filters"]):
            raise ValueError("Multiple question filters resolve to the same field.")
        for key,value in requested.items():
            if key in bound and bound[key]!=value:
                raise ValueError("The question conflicts with an existing filter. Review or clear the previous scope first.")
            bound[key] = value
        chosen["filters"] = requested
        result["filters"] = bound
    for key in ("start","end","rank_limit","rank_direction","include_ties"):
        if key in question:
            if key in params and params[key] not in (None,"") and params[key]!=question[key]:
                raise ValueError("The question conflicts with the selected "+key.replace("_"," ")+". Review or clear it first.")
            result[key] = chosen[key] = question[key]
    return result, chosen
