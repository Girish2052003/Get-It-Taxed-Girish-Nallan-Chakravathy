"""Read-only bindings of audit dimensions to immutable source metadata locations."""

import re
from datetime import date
from pathlib import PurePosixPath

from .calendar_math import parse_period
from .contracts import named, require
from .relation_schema import demand


def validate_scope_evidence(evidence):
    require(
        isinstance(evidence, dict) and set(evidence) <= {"company", "branch", "date"},
        "Invalid metadata scope dimensions",
    )
    for dim, locator in evidence.items():
        require(isinstance(locator, dict), "Source metadata locator must be an object")
        fields = {"kind", "prefix", "suffix"}
        if locator.get("kind") == "preamble":
            fields.update({"row", "column"})
            require(
                all(type(locator.get(k)) is int and locator[k] >= 1 for k in ("row", "column")),
                "Preamble coordinates must be positive source row and column numbers",
            )
        else:
            fields.add("index")
            require(
                locator.get("kind") == "path_component"
                and type(locator.get("index")) is int
                and locator["index"] >= 0,
                "Invalid source path component",
            )
        require(
            all(named(locator[k]) for k in ("prefix", "suffix") if k in locator),
            "Invalid metadata label delimiter",
        )
        if dim == "date":
            fields.update(("mode", "window_start"))
            require("window_start" not in locator or type(locator["window_start"]) is int and
                    1 <= locator["window_start"] <= 9900, "Invalid source reporting calendar anchor")
            require(
                locator.get("mode") in ("interval", "as_of", "as_of_start", "as_of_end"),
                "Invalid source date coverage mode",
            )
        else:
            fields.add("identity")
            require("identity" not in locator or named(locator["identity"]), "Invalid source identity")
        require(set(locator) <= fields, "Unknown source metadata locator member")


def normalized(text):
    return " ".join(str(text).casefold().split())


def contains_identity(text, identity):
    return bool(re.search(r"(?<!\w)" + re.escape(normalized(identity)) + r"(?!\w)", normalized(text)))


def metadata_scope(table, evidence):
    dimensions, trace = {}, {}
    for dim, loc in evidence.items():
        if loc["kind"] == "path_component":
            parts = PurePosixPath(table["path"]).parts
            demand(loc["index"] < len(parts), "missing", "Source path scope component is unavailable")
            raw = parts[loc["index"]]
        else:
            row = next((r for r in table["metadata"].get("preamble", []) if r["row"] == loc["row"]), {})
            cells = row.get("values", [])
            demand(len(cells) >= loc["column"], "missing", "Source scope preamble cell is unavailable")
            raw = cells[loc["column"] - 1]
        demand(isinstance(raw, str) and raw.strip(), "missing", "Source metadata scope location has no text")
        text = raw.strip()
        for key in ("prefix", "suffix"):
            if key in loc:
                value = loc[key]
                valid = text.startswith(value) if key == "prefix" else text.endswith(value)
                demand(valid, "contradictory", "Metadata delimiter differs from the actual source label")
                text = (text[len(value) :] if key == "prefix" else text[: -len(value)]).strip()
        demand(text, "missing", "Source metadata yields an empty scope identity")
        if dim == "date":
            period = parse_period(
                re.sub(r"\b(from|to|through|until)\s*:\s*", r"\1 ", text, flags=re.IGNORECASE),
                window_start=loc.get("window_start")
            )
            demand(
                period["status"] == "resolved",
                "ambiguous",
                "Source period label has no single resolved calendar interval",
            )
            if loc["mode"] != "interval":
                demand(
                    period["start"] == period["end"],
                    "ambiguous",
                    "An as-of source requires a single calendar day",
                )
            value = {"start": period["start"], "end": period["end"], "mode": loc["mode"]}
        else:
            value = loc.get("identity", text)
            demand(
                contains_identity(text, value),
                "contradictory",
                "Declared source identity does not occur in its scope label",
            )
        dimensions[dim] = value
        trace[dim] = {"locator": loc, "source_text": raw, "value": value}
    return dimensions, trace


def metadata_period_matches(period, scope):
    if not period or not (scope.get("period_start") or scope.get("period_end")):
        return True
    lower, upper = scope.get("period_start"), scope.get("period_end")
    start, end = period["start"], period["end"]
    if period["mode"] in ("as_of_start", "as_of_end"):
        boundary = lower if period["mode"] == "as_of_start" else upper
        demand(boundary, "ambiguous", "The requested as-of period boundary is absent")
        return start == boundary
    if (lower and end < lower) or (upper and start > upper):
        return False
    demand(
        (not lower or start >= lower) and (not upper or end <= upper),
        "ambiguous",
        "Source interval overlaps the audit boundary; an evidence row date is required",
    )
    return True


def remaining_scope(scope, dimensions):
    """Remove only dimensions independently decided by source metadata."""
    scope = dict(scope)
    rejected = None
    if "company" in dimensions and scope.get("company"):
        allowed = [scope["company"], *scope.get("aliases", [])]
        if normalized(dimensions["company"]) not in {normalized(v) for v in allowed}:
            rejected = "company"
        scope.pop("company")
    if "branch" in dimensions:
        supplied = scope.get("branches") or []
        demand(
            scope.get("branch") or len(supplied) <= 1,
            "ambiguous",
            "A single branch is required for each report",
        )
        branch = scope.get("branch") or next(iter(supplied), None)
        aliases = scope.get("branch_aliases") or scope.get("metadata", {}).get("branch_aliases", {}).get(
            branch, []
        )
        if branch and normalized(dimensions["branch"]) not in {normalized(v) for v in [branch, *aliases]}:
            rejected = rejected or "branch"
        scope.pop("branch", None)
        scope.pop("branches", None)
    if "date" in dimensions:
        if not rejected and not metadata_period_matches(dimensions["date"], scope):
            rejected = "period"
        scope.pop("period_start", None)
        scope.pop("period_end", None)
    return scope, rejected


def require_interval_coverage(periods, scope):
    """Prove that interval-only sources collectively cover the requested date span."""
    if periods is None or not scope.get("period_start") or not scope.get("period_end"):
        return
    cursor = date.fromisoformat(scope["period_start"]).toordinal()
    stop = date.fromisoformat(scope["period_end"]).toordinal()
    for start, end in sorted(periods):
        first, last = date.fromisoformat(start).toordinal(), date.fromisoformat(end).toordinal()
        if first > cursor:
            break
        cursor = max(cursor, last + 1)
    demand(
        cursor > stop,
        "missing",
        "Source interval evidence leaves part of the requested audit period uncovered",
    )
