"""Position-independent inventory of supported template meaning and outputs."""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
import copy
from dataclasses import dataclass
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries

from ..calendar_math import PERIOD_OPTIONS, parse_period, period_options
from ..contracts import PlanError, address
from ..requirements import instruction_id, make_manifest
from .language import AGG_PATTERN, RuleError, aggregate, field_key, fields_list, heading_definition, normalized, parse_instruction, split_outside


@dataclass
class Discovery:
    manifest: dict
    scope: dict
    issues: list
    intents: dict
    consumed: set


SCOPE_LABELS = {
    **{label: label for label in PERIOD_OPTIONS},
    "company": "company", "company name": "company", "organization": "company", "organisation": "company", "companies": "companies",
    "branch": "branches", "branches": "branches", "branch names": "branches", "expected branches": "branches",
    "company aliases": "aliases", "company alias": "aliases",
    "audit period": "period", "report period": "period", "reporting period": "period", "sample period": "period", "period": "period",
    "period start": "period_start", "sample start": "period_start", "audit start": "period_start",
    "period end": "period_end", "sample end": "period_end", "audit end": "period_end",
    "repeated source rows": "source_row_policy", "source duplicate policy": "source_row_policy",
    "duplicate source rows": "source_row_policy",
}
OUTPUT_MARKERS = {"?", "tbd", "[output]", "<output>", "output", "result", "to be calculated"}
MATERIAL = re.compile(r"\b(?:write|enter|report|record|display|show|put|list|select|lookup|calculate|compute|where|include|exclude|must|should|having|threshold|group by|sort by|deduplicate|closing stock basis|source header|detail records|apply|use approved|review|reassess|reconcile|identify|assess|investigate|verify|ensure|check|prepare|populate|provide|obtain|derive|normalize|find|retrieve|fetch|extract|get|pull)\b", re.I)
_ADDRESS = (r"(?:cell\s+)?(?:(?:'(?P<quoted>(?:[^']|'')+)'|(?P<plain>[A-Za-z_][\w .-]*))!)?"
            r"(?P<cell>\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})")
DESTINATION = re.compile(r"\s+(?:(?:starting|beginning)\s+)?(?:in|into|at)\s+" + _ADDRESS + r"\s*\.?$", re.I)
_PREFIX = re.compile(r"(?:output|result)\s+" + _ADDRESS + r"\s*:\s*", re.I)
_PROHIBITED = re.compile(r"(?:do\s+not|don['’]t|never|avoid)\s+(?:output|populate|fill|write\s+(?:to|in))\s+"
                         + _ADDRESS + r"(?=\s|[:.!?]|$)", re.I)
_TO = re.compile(r"\s+to\s+" + _ADDRESS + r"\s*\.?$", re.I)
_DELIVERY = re.compile(r"\s+and\s+(?:put|enter|write|place|display|show|record|report)\s+"
                       r"(?:the\s+)?(?:result|answer|value|total)\s*$", re.I)
_SCALAR = re.compile(r"(?:(?:write|enter|report|record|display|show|put|calculate|compute|find|obtain|retrieve|fetch|extract|get|pull)\s+(?:the\s+)?)?"
                     r"(?:" + AGG_PATTERN + r")\s+(?:of\s+)?"
                     r"(?:\[[^\[\]\r\n]+\]|rows|records|transactions|entries|items|instances|occurrences)"
                     r"(?:\s+where\s+.+)?\.?$", re.I)


def directed_caption(text):
    """Resolve the destination before interpreting the original operation.

    A trailing 'to' may be part of a comparison or expression. Only accept
    the shorthand immediately after an unambiguous scalar subject, or after
    an explicit delivery clause. Keep the unmodified citation separately.
    """
    if negative := _PROHIBITED.match(text):
        # Keep a prohibition attached to its address. It must conflict with
        # any positive claim on that cell, regardless of inventory order.
        return negative, text
    prefix = _PREFIX.match(text)
    suffix = DESTINATION.search(text)
    to = _TO.search(text)
    if prefix:
        body = text[prefix.end():].strip()
        if suffix or to or _PREFIX.match(body) or not _SCALAR.fullmatch(body):
            raise RuleError("ambiguous", "A prefixed output needs one scalar operation and one destination.", clause=text)
        return prefix, body
    if re.match(r"(?:output|result)\s+(?:cell\s+)?\$?[A-Z]{1,3}\$?\d+\b", text, re.I):
        raise RuleError("ambiguous", "Use one explicit output address followed by a colon and a scalar operation.", clause=text)
    matched = suffix or to
    if not matched:
        return None, text
    body = text[:matched.start()].strip()
    if DESTINATION.search(body) or _TO.search(body):
        raise RuleError("ambiguous", "A caption cannot place one value at two destinations.", clause=text)
    delivery = _DELIVERY.search(body)
    if delivery:
        primary = body[:delivery.start()].strip()
        if not _SCALAR.fullmatch(primary) or DESTINATION.search(primary) or _TO.search(primary):
            raise RuleError("ambiguous", "The result must refer to one complete scalar operation.", clause=text)
        return matched, primary
    if to and (not _SCALAR.fullmatch(body) or re.search(r"\swhere\s", body, re.I)
               or not re.match(r"(?:write|enter|report|record|display|show|put)\s+", body, re.I)):
        return None, text
    return matched, body


def records(template):
    for sheet in template["sheets"]:
        for cell in sheet.get("cells", []):
            value = cell.get("formula") or cell.get("value")
            if value is not None:
                yield {"sheet": sheet["name"], "cell": cell["address"], "text": str(value)}, cell
        for note in sheet.get("instructions", []):
            text = note.get("text")
            if isinstance(text, str) and text.strip():
                yield {"sheet": sheet["name"], "instruction_id": instruction_id(note), "text": text}, note


def _reference(sheet, cell):
    return {"sheet": sheet, "cell": cell["address"], "text": str(cell.get("formula") or cell.get("value"))}


def _setting_columns(labels):
    """Return possible key columns with an exact value column or None if ambiguous."""
    values = {c for c, value in labels.items() if value in {"value", "values", "setting value"}}
    if not values:
        return
    last = max(values)
    for col, label in labels.items():
        if col >= last:
            continue
        if label.endswith(("settings", "parameters")) or label in {"setting", "parameter", "key"}:
            # Empty columns are safe in a two-heading block. Never infer the
            # value column from the next populated cell on a data row.
            unambiguous = len(values) == 1 and (len(labels) == 2 or col+1 == last)
            yield col, last if unambiguous else None
        elif label in {"field", "field name", "filter", "criterion"}:
            yield col, None


def _pair_value(ref, original, value_col):
    if "cell" not in ref:
        return None
    row, col = coordinate_to_tuple(ref["cell"])
    cell = original.get((ref["sheet"], f"{get_column_letter(value_col or col+1)}{row}"))
    if cell and cell.get("value") not in (None, "") and not cell.get("formula"):
        return cell
    return None


def _scope_layout(entries):
    """Distinguish report headings, tabular fields, settings and their explanatory columns."""
    rows = defaultdict(lambda: defaultdict(dict))
    for ref, cell in entries:
        if "cell" in ref:
            row, col = coordinate_to_tuple(ref["cell"])
            rows[ref["sheet"]][row][col] = (ref, cell)
    mastheads, controls, headings, editorial = [], {}, set(), set()
    for sheet, body in rows.items():
        settings, value_col, guide = None, None, None
        bottom = max(body)
        previous = {}
        for row in sorted(body):
            cells = body[row]
            labels = {c: normalized(ref["text"]) for c, (ref, _) in cells.items()}
            for col, candidate in _setting_columns(labels):
                # A final spaced heading row may be an empty report grid.
                # Require a following row before treating it as a new control.
                if candidate is not None and (candidate == col+1 or row < bottom):
                    settings, value_col = col, candidate
                    editorial.add((sheet, cells[settings][0]["cell"]))
                    guide = next((c for c, title in labels.items() if c > value_col and
                                  re.match(r"(?:fill in\b|guide\b|help\b|instructions?\b|guidance\b|example\b)", title)), None)
            if settings and re.fullmatch(r"\[?end (?:.* )?(?:settings|parameters)\]?", labels.get(settings, "")):
                editorial.add((sheet, cells[settings][0]["cell"]))
                settings = value_col = guide = None
            if settings and settings in cells:
                conflict = any(settings < c < value_col for c in cells)
                controls[sheet, cells[settings][0]["cell"]] = None if conflict else value_col
                if guide and guide in cells and guide + 1 in cells:
                    headings.add((sheet, cells[guide][0]["cell"]))
                    help_text = labels[guide + 1]
                    if (labels[guide] in SCOPE_LABELS and re.match(r"(?:enter|use)\b", help_text)
                            and not DESTINATION.search(help_text) and not re.search(
                                r"\b(?:calculate|compute|write|where|except|filter|include|exclude|greater|less)\b", help_text)):
                        editorial.add((sheet, cells[guide + 1][0]["cell"]))
            # A field header in a contiguous table does not assign the following
            # field name as a scope identity. A two-cell key/value pair still does.
            if any(value == "[branch aliases]" for value in labels.values()):
                headings.update((sheet, cells[col][0]["cell"]) for col, label in labels.items() if label == "branch names")
            for col, label in labels.items():
                if label not in SCOPE_LABELS or settings == col:
                    continue
                nearby = [c for c in range(col-2, col+3) if c in labels]
                if any(all(c in labels and not cells[c][1].get("formula") and
                           isinstance(cells[c][1].get("value"), str) and ":" not in labels[c] and
                           len(labels[c]) <= 64 for c in range(start, start+3)) and
                       any(re.search(r"\b(?:aliases|file|sheet|date|code|quantity|batch|product|item|amount|price|rate|description|as of)\b",
                                     labels[c]) for c in range(start, start+3))
                       for start in nearby if start <= col <= start+2):
                    headings.add((sheet, cells[col][0]["cell"]))
            # Accept an unlabelled company only when multiple separate sheets
            # corroborate the same two-line, dated report heading. Every copy is
            # cited so a changed heading forces reconciliation.
            if len(cells) == len(previous) == 1 and cells.keys() == previous.keys():
                col = next(iter(cells))
                candidate, prior = previous[col]
                report, current = cells[col]
                if (re.match(r"^(?:(?:annual|internal|external|statutory|financial|management)\s+)*(?:audit |financial )?report\b",
                             labels[col]) and parse_period(report["text"])["status"] != "unrecognized"
                        and isinstance(prior.get("value"), str) and not prior.get("formula") and not current.get("formula")
                        and not MATERIAL.search(candidate["text"]) and ":" not in candidate["text"]
                        and normalized(candidate["text"]) not in SCOPE_LABELS):
                    mastheads.append((candidate, report))
            previous = cells
    if len({ref["sheet"] for ref, _ in mastheads}) < 2:
        mastheads = []
    return mastheads, controls, headings, editorial


def _period_disagreement(windows):
    """Describe only normalized dates. Never infer which declaration should win."""
    from datetime import date, timedelta

    def span(first, last):
        return str(first) if first == last else f"{first} to {last}"

    def difference(first, last, start, end):
        if last < start or first > end:
            return span(first, last)
        parts = []
        if first < start:
            parts.append(span(first, start - timedelta(days=1)))
        if last > end:
            parts.append(span(end + timedelta(days=1), last))
        return " and ".join(parts)

    ordered = sorted(windows)
    message = "Conflicting current declarations for period. Date limits are inclusive. "
    if len(ordered) != 2:
        # Keep the issue readable even on workbooks with many report headers.
        return (message + f"Found {len(ordered)} different ranges, including "
                + ", ".join(span(*window) for window in ordered[:3])
                + ". Align the reporting dates before calculating any totals.")
    a, b = map(date.fromisoformat, ordered[0])
    c, d = map(date.fromisoformat, ordered[1])
    message += f"A covers {span(a, b)}. B covers {span(c, d)}. "
    for name, extra in (("A", difference(a, b, c, d)), ("B", difference(c, d, a, b))):
        if extra:
            message += f"Records dated {extra} fall only within {name}. "
    return message + "Align the reporting dates before calculating any totals."


def _scope(template, original, entries, inferred_headings=(), covers=()):
    values, consumed, issues = defaultdict(list), set(), []
    mastheads, controls, requested_headings, editorial = _scope_layout(entries)
    requested_headings.update(inferred_headings)
    consumed.update(editorial)
    for cover in covers:
        ref = cover["label"]
        consumed.add((ref["sheet"], ref["cell"]))
        if cover["role"] == "report_period":
            # Use the normal parser, conflict checks, and exact citations.
            values["period"].append((ref["text"].strip(), [ref]))
    covered = {(cover["label"]["sheet"], cover["label"]["cell"]) for cover in covers}
    for title, dates in mastheads:
        if (title["sheet"], title["cell"]) in covered:
            continue
        values["company"].append((title["text"].strip(), [title]))
        values["period"].append((dates["text"].strip(), [dates]))
        consumed.update((item["sheet"], item["cell"]) for item in (title, dates))
    empty_controls = []
    for caption, _ in entries:
        destination = DESTINATION.search(caption["text"])
        if not destination:
            continue
        first = split_outside(caption["text"][:destination.start()])[0]
        table = re.match(r"(?:list|select|table of|details of)\s+(.+)", first, re.I)
        if not table:
            continue
        labels = re.split(r"\s+(?:where|having|from|group by|sort by)\s+", table[1], maxsplit=1, flags=re.I)[0]
        try:
            names = {field_key(name) for name in fields_list(labels)}
        except RuleError:
            continue
        sheet = (destination["quoted"] or destination["plain"] or caption["sheet"]).replace("''", "'")
        row, start = coordinate_to_tuple(destination["cell"].replace("$", "").upper())
        for (owner, address), cell in original.items():
            r, c = coordinate_to_tuple(address)
            if owner == sheet and r == row - 1 and c >= start and field_key(cell.get("value", "")) in names:
                requested_headings.add((owner, address))
    for ref, cell in entries:
        if cell.get("formula") or (ref["sheet"], ref.get("cell")) in requested_headings:
            continue
        text = ref["text"].strip()
        pair = re.fullmatch(r"([^:\n]{1,60})\s*:\s*(.+)", text, re.S)
        key = SCOPE_LABELS.get(normalized(pair[1] if pair else text))
        if key is None:
            continue
        refs = [ref]
        if pair:
            value = pair[2].strip()
        else:
            location = (ref["sheet"], ref.get("cell"))
            value_col = controls.get(location)
            if location in controls and not value_col:
                issues.append({"category": "scope_ambiguous", "reason": "A value conflicts with the declared scope columns.",
                               "sheet": ref["sheet"], "cell": ref["cell"]})
                continue
            neighbor = _pair_value(ref, original, value_col)
            if neighbor is None:
                optional = False
                if value_col:
                    row, _ = coordinate_to_tuple(ref["cell"])
                    optional = not original.get((ref["sheet"], f"{get_column_letter(value_col)}{row}"), {}).get("formula")
                empty_controls.append((key, ref, optional))
                consumed.add((ref["sheet"], ref.get("cell") or ref.get("instruction_id")))
                continue
            value = str(neighbor["value"]).strip()
            refs.append(_reference(ref["sheet"], neighbor))
        for item in refs:
            consumed.add((item["sheet"], item.get("cell") or item.get("instruction_id")))
        if key in {"branches", "aliases", "companies"}:
            value = [name.strip() for name in re.split(r"[,;\n]", value) if name.strip()]
            if key == "branches" and len(value) == 1 and normalized(value[0]) in {"all", "all branches", "discover from source", "all source branches"}:
                value = []
        values[key].append((value, refs))
    scope = {"metadata": {"requirement_refs": [], "period_refs": []}}
    if covers:
        scope["metadata"]["report_context"] = covers
    declarations = [(label, value, refs) for label, items in values.items() if label in PERIOD_OPTIONS
                    for value, refs in items]
    try:
        options = period_options((label, value) for label, value, _ in declarations)
    except ValueError as exc:
        issues.append({"category": "scope_ambiguous", "reason": str(exc)})
        options = {}
    # Keep the actual setting cells. Scope review must be able to reconstruct
    # each date from citations without trusting the planner's normalized value.
    if any(key in values for key in ("period", "period_start", "period_end")):
        scope["metadata"]["period_refs"].extend(ref for _, _, group in declarations for ref in group)
    for key, entries_ in values.items():
        if key in PERIOD_OPTIONS:
            continue
        unique = {str(value) for value, _ in entries_}
        if key == "period" and len(unique) > 1:
            periods = [parse_period(value, **options) for value in unique]
            if all(p["status"] == "resolved" for p in periods):
                unique = {(p["start"], p["end"]) for p in periods}
        if len(unique) != 1:
            reason = f"Conflicting current declarations for {key}."
            if key == "period" and all(isinstance(item, tuple) for item in unique):
                reason = _period_disagreement(unique)
            issues.append({"category": "scope_ambiguous", "reason": reason})
            continue
        value = entries_[0][0]
        refs = [ref for _, group in entries_ for ref in group]
        if key in {"period", "period_start", "period_end"}:
            parsed = parse_period(value, **options)
            if parsed["status"] != "resolved":
                issues.append({"category": "scope_ambiguous", "reason": "The reporting date declaration is ambiguous or unsupported. " + parsed["reason"], "declaration": value})
                continue
            if key == "period":
                if any(scope.get(k) not in (None, parsed[v]) for k, v in (("period_start", "start"), ("period_end", "end"))):
                    issues.append({"category": "scope_ambiguous", "reason": "A reporting period conflicts with another current date declaration."})
                scope.update(period_start=parsed["start"], period_end=parsed["end"])
            else:
                bound = parsed["start" if key.endswith("start") else "end"]
                if scope.get(key) not in (None, bound):
                    issues.append({"category": "scope_ambiguous", "reason": "A reporting endpoint conflicts with another current period declaration."})
                scope[key] = bound
            # Only refs containing the original actual date expression establish dates.
            scope["metadata"]["period_refs"].extend(ref for ref in refs if parse_period(ref["text"], **options)["status"] == "resolved" and ref not in scope["metadata"]["period_refs"])
        else:
            if key == "source_row_policy":
                from ..relations import duplicate_mode
                mode = duplicate_mode(value)
                if not mode:
                    issues.append({"category": "scope_ambiguous", "reason": "The declared source duplicate policy is unsupported."})
                    continue
                scope["metadata"][key] = mode
            elif key == "companies":
                scope[key] = [{"company": name, "metadata": {"requirement_refs": copy.deepcopy(refs)}} for name in value]
            else:
                scope[key] = value
            scope["metadata"]["requirement_refs"].extend(ref for ref in refs if ref not in scope["metadata"]["requirement_refs"])
    for key, ref, optional in empty_controls:
        if optional and (key == "aliases" or normalized(ref["text"]) == "expected branches"
                         or key == "company" and (scope.get("company") or scope.get("companies"))
                         or key in {"period", "period_start", "period_end"}
                         and scope.get("period_start") and scope.get("period_end")):
            continue
        issues.append({"category": "scope_ambiguous", "reason": "A scope label has no unambiguous current value.",
                       "sheet": ref["sheet"], "cell": ref.get("cell")})
    if scope.get("company") and scope.get("companies"):
        issues.append({"category": "scope_ambiguous", "reason": "A single company and a multiple-company roster are both declared."})
    if scope.get("period_start") and scope.get("period_end") and scope["period_start"] > scope["period_end"]:
        issues.append({"category": "scope_ambiguous", "reason": "The current reporting period is inverted."})
    return scope, consumed, issues


def _adjacent_target(ref, sheet, original):
    if "cell" not in ref:
        return None
    row, col = coordinate_to_tuple(ref["cell"])
    right_col, lower_row = col + 1, row + 1
    for area in sheet.get("merged_ranges", []):
        c1, r1, c2, r2 = range_boundaries(area)
        if r1 <= row <= r2 and c1 <= col <= c2:
            right_col, lower_row = c2 + 1, r2 + 1
            break
    candidates = []
    for target in (f"{get_column_letter(right_col)}{row}", f"{get_column_letter(col)}{lower_row}"):
        cell = original.get((ref["sheet"], target))
        if cell and not cell.get("formula") and (cell.get("value") is None or normalized(cell.get("value")) in OUTPUT_MARKERS):
            candidates.append(target)
    if len(candidates) == 1:
        return candidates[0]
    return None


class _SheetRows:
    """Immutable occupied-row view, shared by every caption on a worksheet."""
    def __init__(self, sheet):
        self.rows = defaultdict(list)
        for cell in sheet.get("cells", []):
            if cell.get("value") not in (None, "") and not cell.get("formula"):
                row, col = coordinate_to_tuple(cell["address"])
                self.rows[row].append((col, cell))
        self.ordered = sorted(self.rows)
        for values in self.rows.values():
            values.sort(key=lambda item: item[0])

    def after(self, row):
        for index in range(bisect_right(self.ordered, row), len(self.ordered)):
            number = self.ordered[index]
            yield number, self.rows[number]


def _table_columns(ref, sheet, original, intent, target=None, *, row_index=None):
    rows = row_index if row_index is not None else _SheetRows(sheet)
    requested = intent.get("requested_fields", [])
    requested_keys = {field_key(value) for value in requested}
    anchor = coordinate_to_tuple(ref["cell"])[0] if "cell" in ref else 0
    target_row, target_col = coordinate_to_tuple(target) if target else (None, None)
    candidates = rows.after(anchor) if target_row is None else [(target_row - 1, rows.rows.get(target_row - 1, []))]
    for row, values in candidates:
        found = [(col, cell) for col, cell in values
                 if isinstance(cell.get("value"), str) and cell["value"].strip()
                 and (target_col is None or col >= target_col) and len(cell["value"]) <= 180
                 and (not MATERIAL.search(cell["value"]) or field_key(cell["value"]) in requested_keys)]
        minimum = 1 if target and len(requested) == 1 else 2
        if len(found) < minimum or len({normalized(cell["value"]) for _, cell in found}) != len(found):
            continue
        if requested:
            try:
                logical = {field_key(heading_definition(cell["value"])[0]) for _, cell in found}
            except RuleError:
                continue
            if logical != requested_keys and {field_key(cell["value"]) for _, cell in found} != requested_keys:
                continue
        if target_col is not None and found[0][0] != target_col:
            continue
        start = target or f"{get_column_letter(found[0][0])}{row+1}"
        origin = found[0][0]
        group_keys = {field_key(value) for value in intent.get("group_by", [])}
        columns = []
        inline_definitions = False
        for col, cell in found:
            heading = cell["value"].strip()
            try:
                label, inline = heading_definition(heading)
            except RuleError:
                return target, []
            inline_definitions |= inline is not None
            measure = aggregate(intent.get("definitions", {}).get(label, inline or label)) if group_keys and field_key(label) not in group_keys else None
            role = "group" if field_key(label) in group_keys else measure["aggregate"] if measure else "value"
            columns.append({"heading": heading, "role": role, "refs": [_reference(ref["sheet"], cell)], "column_offset": col-origin})
        if group_keys:
            columns = [{**column, "role": "value"} for column in columns]
        return start, columns
    return target, []


MODIFIER = re.compile(r"^(?:where|having|with|filter|include|exclude|group by|summarize source|sort by|order by|top|bottom|source\s*:|from\s*:|(?:company|branch|date) field|date basis|date format|as of|as at|source header|header row|detail records|calculate .+?=|compute .+?=|define .+?=|alias|field alias|map field|round|deduplicate|remove duplicates|(?:inner|left|right|full|semi|anti) join|join|normalize case|ignore case|unit of|.+? is (?:a )?fraction|.+? is percentage points)(?=\s|$)", re.I)


def _following_modifiers(ref, sheet, original, *, row_index=None):
    if "cell" not in ref:
        return []
    row, col = coordinate_to_tuple(ref["cell"])
    rows = row_index if row_index is not None else _SheetRows(sheet)
    modifiers = []
    for r, values in rows.after(row):
        if len(values) != 1:
            break
        c, cell = values[0]
        value = cell.get("value")
        if c != col or not isinstance(value, str) or not MODIFIER.search(value.strip()) or DESTINATION.search(value):
            break
        modifiers.append(_reference(ref["sheet"], cell))
    return modifiers


def _report_subtitle(ref, sheet, scope):
    """Recognize descriptive masthead context only with a corroborating layout.

    The second of two equally wide merged bands can state the team's purpose
    or describe signed inputs. Neither licenses a new operation, filter or
    currency conversion. Keep its exact location and the corroborating outputs.
    """
    if "cell" not in ref or not re.search("[•·]", ref["text"]):
        return None
    parts = [normalized(x) for x in re.split("[•·]", ref["text"])]
    if len(parts) not in (2, 3) or not re.fullmatch(
            r"[a-z]+(?: [a-z]+){0,2} (?:team|desk|office|department|unit|division|close|statement|summary)",
            parts[0]):
        return None
    if re.search(r"\b(?:no|not|only|except|never|omit|ignore|without|must|should|less|more|under|over|before|after|"
                 r"including|excluding|filter|last|current|prior|previous|next|this|branch|company|year|month|week|"
                 r"period|from|sort|by|and|or|minus|plus|limit|adjust|convert|reverse|positive|negative)\b",
                 parts[0] + " " + parts[1]) or MATERIAL.search(parts[0]):
        return None
    signed = re.fullmatch(r"(?:(?:posted|recorded|net|gross|line|source) )?"
                          r"(?:amounts|charges|totals|values|payments|transactions|entries|balances|costs|sales|fees)"
                          r" include signed (?:adjustments|reversals|returns|refunds|credits|corrections)", parts[1])
    purpose = re.fullmatch(r"review (?:demand|usage|utilisation|utilization|capacity|volume|activity)"
                           r" for (?:the|our|an?) ([a-z]+(?: [a-z]+){0,4})", parts[1])
    if not signed and not (purpose and len(parts) == 2 and not MATERIAL.search(purpose[1])):
        return None
    unit = None
    if len(parts) == 3:
        declared = re.fullmatch(r"currency in ([a-z]{3}|euros?|us dollars?|pounds sterling|yen|rupees?)", parts[2])
        if not declared:
            return None
        currency = declared[1]
        unit = {"euro": "EUR", "euros": "EUR", "us dollar": "USD", "us dollars": "USD",
                "pounds sterling": "GBP", "yen": "JPY", "rupee": "INR", "rupees": "INR"}.get(
                    currency, currency.upper())
    row, col = coordinate_to_tuple(ref["cell"])
    spans = [range_boundaries(x) for x in sheet.get("merged_ranges", [])]
    widths = {end for start, r, end, stop in spans if start == col and end > col and r == row == stop}
    if len(widths) != 1 or not any(start == col and end in widths and stop == row-1
                                   for start, _, end, stop in spans):
        return None
    previous, citations = [], []
    for cell in sheet.get("cells", []):
        if cell.get("value") is None and not cell.get("formula"):
            continue
        r, c = coordinate_to_tuple(cell["address"])
        if r < row:
            previous.append((r, c, cell))
        elif r == row and c != col:
            return None
        elif r > row and isinstance(cell.get("value"), str) and not cell.get("formula"):
            try:
                location, body = directed_caption(cell["value"].strip())
                if not location:
                    continue
                intent = parse_instruction(body, scope=scope)
            except RuleError:
                return None
            if (location["quoted"] or location["plain"] or intent.get("kind") != "aggregate"
                    or intent["group_by"] or len(intent["coverage"]) != 1):
                return None
            if signed:
                if intent["aggregate"] != "sum" or intent["filters"] or intent.get("where"):
                    return None
                if unit and not re.search(r"(?<![A-Z])" + unit + r"$", intent["field"]):
                    return None
            elif intent["aggregate"] != "count" or not intent["filters"]:
                return None
            citations.append(_reference(sheet["name"], cell))
    if not citations or len(previous) != 1:
        return None
    r, c, title = previous[0]
    if (c != col or not isinstance(title.get("value"), str) or title.get("formula")
            or (col, r, next(iter(widths)), row-1) not in spans):
        return None
    return {"role": "signed_source_description" if signed else "report_purpose",
            "header": _reference(sheet["name"], title), "subtitle": ref,
            "currency_label": unit, "supported_by": citations}


def _unbound_listing_captions(entries, claimed):
    """Keep a nominal exception schedule visible without assigning result cells.

    A qualifying phrase over corroborating fields can specify a population
    even when no verb introduces it. This evidence does not establish a
    source, a predicate interpretation or permission to write below it.
    """
    rows = defaultdict(lambda: defaultdict(dict))
    for ref, cell in entries:
        if ref.get("cell"):
            row, col = coordinate_to_tuple(ref["cell"])
            rows[ref["sheet"]][row][col] = ref, cell
    for sheet, occupied in rows.items():
        ordered = sorted(occupied)
        for top, below in zip(ordered, ordered[1:]):
            if len(occupied[top]) != 1 or len(occupied[below]) < 3:
                continue
            start, (ref, caption) = next(iter(occupied[top].items()))
            if ((sheet, ref["cell"]) in claimed or caption.get("formula")
                    or start != min(occupied[below]) or below - top > 3):
                continue
            text = normalized(ref["text"])
            match = re.fullmatch(
                r"(?:(?:instances?|cases?|exceptions?) (?:of|for) )?"
                r"(?P<subject>[a-z][a-z-]*(?: [a-z][a-z-]*){0,5}s) "
                r"(?P<link>with|without) (?P<criterion>[a-z]+(?: [a-z-]+){0,12})[.:]?", text)
            if not match or re.search(
                    r"\b(?:notes?|examples?|footnotes?|labels?|settings|instructions?|templates?|"
                    r"metadata|guidance|reference|samples?|illustrations?|headings?|descriptions?)\b", text):
                continue
            criterion = match["criterion"]
            if not (re.match(r"(?:instances?|cases?|exceptions?) (?:of|for) ", text)
                    or re.match(r"(?:opening|closing|outstanding|overdue) (?:credit|debit|balance|amount)\b",
                                criterion)):
                continue
            headers = occupied[below]
            if any(cell.get("formula") or not isinstance(cell.get("value"), str)
                   or (sheet, label["cell"]) in claimed or MATERIAL.search(label["text"])
                   or len(label["text"]) > 120 for label, cell in headers.values()):
                continue
            names = {normalized(label["text"]) for label, _ in headers.values()}
            if not all(names) or len(names) != len(headers):
                continue
            # A populated table can be an input or a reference example.
            if any(col in occupied.get(below + 1, {}) for col in headers):
                continue
            words = set(re.findall(r"[a-z]{3,}", criterion)) - {"the", "and", "for", "from", "not", "with"}
            if len(words.intersection(re.findall(r"[a-z]{3,}", " ".join(names)))) >= 2:
                yield ref


_COVER_TITLE = re.compile(r"(?:(?:audit|detail|data|activity|detail records) )?report|"
                          r"(?:audit |data |record |activity )?details|(?:detail )?(?:records|register|listing|table)")


def _cover_label(items, bands, columns):
    """Keep structural captions distinct from selections and calculations."""
    if len(items) != 1:
        return None
    col, ref, cell = items[0]
    if cell.get("formula") or not isinstance(cell.get("value"), str) or col != columns[0][0]:
        return None
    text = normalized(ref["text"])
    row, _ = coordinate_to_tuple(ref["cell"])
    band = any(left == col and top == row and right >= columns[-1][0] for left, top, right, _ in bands)
    # A section identifier has no subject or selection of its own. Additional
    # prose must itself be a recognized title in a spanning merged band.
    section = re.fullmatch(r"(?:section|annex(?:ure)?|appendix|schedule|part)(?:\s+|\s*[:–—#-]\s*)"
                           r"(?:[a-z]|\d+(?:\.\d+)*|[ivxlcdm]{1,6})(?:\s*[:–—-]\s*(.+))?", text)
    if section and not section[1]:
        return {"role": "section_label", "label": ref}
    if not band:
        return None
    title = section[1] if section else text
    if _COVER_TITLE.fullmatch(title):
        return {"role": "report_title", "label": ref}
    # Require the entire date phrase to be accounted for. A date mentioned
    # inside a filter, note, or comparison cannot establish a report period.
    dated = re.fullmatch(r"(?:(?:audit )?report(?: for |\s*[:–—-]\s*)|"
                         r"(?:(?:report|reporting|audit) )?period(?: |\s*[:–—-]\s*))(.+)", title)
    expression = dated[1] if dated else title
    period = parse_period(expression)
    if (period["status"] != "unrecognized" and normalized(period["evidence"]) == expression
            and (dated or re.search(r"\b(?:to|through)\b|[–—]", expression))):
        return {"role": "report_period", "label": ref}
    return None


def _inline_grid(labels, schemas, available):
    """Require one common source schema for a grid with calculated headings.

    The header is the only formula authority here. Never infer a constant,
    choose an implicit join, rename a source field or mix reduction grains.
    """
    from ..expressions import inspect_expression

    raw, operands, logical = [], set(), set()
    grouped = None
    for heading in labels:
        label, definition = heading_definition(heading)
        key = field_key(label)
        if (not key or key in logical or normalized(label) in OUTPUT_MARKERS
                or re.search(r"[:=]", label) or MATERIAL.search(label) and key not in available):
            return None
        logical.add(key)
        if definition is None:
            if key not in available:
                return None
            raw.append(label)
            operands.add(key)
            continue
        if key in available or re.search(r"[:=]", definition):
            return None
        measure = aggregate(definition)
        if grouped is not None and grouped != bool(measure):
            return None
        grouped = bool(measure)
        if measure:
            if measure.get("field"):
                operands.add(field_key(measure["field"]))
        else:
            # Textual selection clauses and equations with no operands cannot
            # establish a row projection. Resolve all identifiers as well as
            # the arithmetic again in the shared compiler and verifier.
            expression = re.sub(r"\[[^\[\]]+\]", "", definition)
            if not re.fullmatch(r"[\s0-9+*/().,-]*", expression) or not re.search(r"[+*/-]", expression):
                return None
            values = inspect_expression(definition)["variables"]
            if not values:
                return None
            operands.update(field_key(value) for value in values)
    if (grouped is None or not raw or (grouped and labels[:len(raw)] != raw)
            or not any(operands <= schema for schema in schemas)):
        return None
    return (raw if grouped else []), operands


def _layout_name(column):
    label = column["heading"]
    return field_key(heading_definition(label)[0] if "=" in label else label)


def _heading_tables(sheets, entries, inventory, original):
    """Find empty, uncaptained reports using the current source schemas.

    A match only establishes a candidate operation. Normal population, scope,
    header authorisation, missing-field and independent verification gates apply.
    """
    schemas = {tuple(table["columns"]) for table in (inventory or {}).get("tables", [])
               if table.get("metadata", {}).get("record_type", "table") == "table"}
    if not schemas:
        return
    names = [{field_key(field) for field in columns} for columns in schemas]
    available = set().union(*names)
    by_sheet = defaultdict(lambda: defaultdict(list))
    directed = set()
    for ref, cell in entries:
        if "cell" in ref:
            row, col = coordinate_to_tuple(ref["cell"])
            by_sheet[ref["sheet"]][row].append((col, ref, cell))
        if cell.get("formula"):
            continue
        text = normalized(ref["text"])
        if "!" in text or MATERIAL.search(text) or re.search(r"\b(?:only|never|leave blank|do not)\b", text):
            if "!" not in text and (_COVER_TITLE.fullmatch(text) or field_key(ref["text"]) in available):
                continue
            for name in sheets:
                token = normalized(name)
                if (name != ref["sheet"] and (re.search(r"(?<!\w)" + re.escape(token) + r"(?!\w)", text)
                                               or "'" + token.replace("'", "''") + "'!" in text)):
                    directed.add(name)
    for name, sheet in sheets.items():
        rows = by_sheet[name]
        if (not rows or name in directed or sheet.get("state", "visible") != "visible"
                or sheet.get("instructions") or sheet.get("data_validations")):
            continue
        row = max(rows)
        if len(rows[row]) < 2 or any(cell.get("formula") or not isinstance(cell.get("value"), str)
                                    for _, _, cell in rows[row]):
            continue
        bands = [range_boundaries(area) for area in sheet.get("merged_ranges", [])]
        if row >= 1048576 or any(bottom >= row for _, _, _, bottom in bands):
            continue
        columns = sorted((col, ref) for col, ref, _ in rows[row])
        covers = [_cover_label(items, bands, columns) for r, items in rows.items()
                  if r != row and not _scope_row(items)]
        if not all(covers):
            continue
        labels = [ref["text"].strip() for _, ref in columns]
        keys = {field_key(label) for label in labels}
        if len(keys) != len(labels) or "" in keys:
            continue
        if any(len(label) > 180 or normalized(label) in OUTPUT_MARKERS
               or re.search(r"[;!<>\n\r]|\b(?:manual|reserved|leave blank|do not|never|where|exclude|filter|only)\b", label, re.I)
               or MATERIAL.search(label) and field_key(label) not in available for label in labels):
            continue
        inline = any("=" in label for label in labels)
        if not inline and any(":" in label for label in labels):
            continue
        # A two-cell setting is still a setting even if its value happens to
        # have the same spelling as a source field.
        controls = any(normalized(label) in SCOPE_LABELS for label in labels)
        measures = {}
        try:
            for label in labels:
                if field_key(label) not in available and re.match(r"(?:" + AGG_PATTERN + r")(?:\s+of\s+|\s*\()", label, re.I):
                    measures[label] = aggregate(label)
        except RuleError:
            continue
        group_by = []
        if inline:
            if controls and len(labels) < 3:
                continue
            try:
                grid = _inline_grid(labels, names, available)
            except ValueError:
                continue
            if grid is None:
                continue
            group_by, operands = grid
        elif measures:
            group_by = [label for label in labels if label not in measures]
            if (not group_by or labels[:len(group_by)] != group_by or not all(measures.values())):
                continue
            needed = {field_key(field) for field in group_by}
            needed.update(field_key(spec["field"]) for spec in measures.values() if spec.get("field"))
            if not any(needed <= schema for schema in names):
                continue
        elif controls and (len(labels) < 3 or not any(keys <= schema for schema in names)):
            continue
        elif not any(len(schema & keys) >= 2 for schema in names):
            continue
        start = columns[0][0]
        refs = [ref for _, ref in columns]
        requirement = {"sheet": name, "target": f"{get_column_letter(start)}{row+1}", "metric": "table",
                       "description": "Inferred from current output headings and matching source fields.",
                       "refs": refs, "output_columns": [
                           {"heading": ref["text"].strip(), "role": "value", "refs": [ref], "column_offset": col - start}
                           for col, ref in columns]}
        intent = {"kind": "table", "group_by": group_by, "inferred_layout": True,
                  "coverage": [{"text": ref["text"], "kind": "output_heading", "status": "inferred"} for ref in refs]}
        if inline:
            intent["heading_equations"] = True
            intent["heading_operands"] = sorted(operands)
        from .keyed_rows import _external_settings, _setting_filters, external_condition
        required = operands if inline else needed if measures else keys & available
        source_fields = {field for schema in names if required <= schema for field in schema}
        selection = _external_settings(original, name, source_fields)
        if selection is None or selection and (inline or len(selection) != 1) or any(
                ref["sheet"] != name and not cell.get("formula") and
                external_condition(ref["text"], source_fields) for ref, cell in entries):
            intent["error"] = {"category": "ambiguous",
                               "reason": "A condition on another worksheet could restrict this report."}
        elif selection:
            intent["setting_refs"] = list(selection[0])
            intent["filters"] = _setting_filters(selection)
            intent["coverage"].extend({"text": ref["text"], "kind": "selection", "status": "inferred"}
                                      for ref in selection[0])
        if not measures and not any((keys & available) <= schema for schema in names):
            intent["error"] = {"category": "ambiguous",
                               "reason": "The requested headings span different source tables without a declared join."}
        yield requirement, intent, [{**cover, "target": requirement["target"],
                                     "supported_by": [refs[0], refs[-1]]} for cover in covers]


def _scope_row(items):
    if len(items) > 2 or any(cell.get("formula") for _, _, cell in items):
        return False
    ordered = sorted(items)
    label = ordered[0][1]["text"]
    if len(items) == 1:
        key, sep, value = label.partition(":")
        return bool(sep and value.strip() and normalized(key) in SCOPE_LABELS)
    return normalized(label) in SCOPE_LABELS and ordered[1][0] == ordered[0][0] + 1


def discover(template, *, inventory=None, progress=None):
    def stage(message, completed=None, total=None):
        if progress is not None:
            progress(message, completed, total)
    stage("Reading current template cells and instructions.")
    original = {(sheet["name"], cell["address"]): cell for sheet in template["sheets"] for cell in sheet.get("cells", [])}
    sheets = {sheet["name"]: sheet for sheet in template["sheets"]}
    entries = list(records(template))
    row_indexes = {}
    for index, (name, sheet) in enumerate(sheets.items(), 1):
        row_indexes[name] = _SheetRows(sheet)
        stage("Indexing occupied worksheet rows.", index, len(sheets))
    stage("Discovering current keyed-row requirements.")
    from .keyed_rows import discover_rows
    keyed, suspect = discover_rows(sheets, entries, original, inventory)
    stage("Discovering current output-heading layouts.")
    inferred = list(_heading_tables(sheets, entries, inventory, original))
    stage("Resolving current audit scope and settings.")
    scope, consumed, issues = _scope(template, original, entries,
                                     ((ref["sheet"], ref["cell"]) for req, _, _ in inferred for ref in req["refs"]),
                                     [cover for _, _, covers in inferred for cover in covers])
    intents, requirements, used_labels = {}, [], set(consumed)
    unlocated = defaultdict(list)
    possible_labels = []
    from ..invoice_reports import discover as invoice_reports
    from ..sales_return_reports import discover as sales_return_reports
    from ..comparison_reports import discover as comparison_reports
    from ..scheme_reports import discover as scheme_reports
    stage("Discovering specialized report requirements.")
    for requirement, intent, review in (*invoice_reports(entries), *scheme_reports(entries),
                                        *sales_return_reports(entries), *comparison_reports(entries)):
        requirements.append(requirement)
        intents[requirement["sheet"],requirement["target"]] = intent
        used_labels.update((item["sheet"], item["cell"]) for item in requirement["refs"])
        used_labels.update((item["sheet"], item["cell"]) for col in requirement["output_columns"] for item in col["refs"])
        if review:
            issues.append(review)
    for requirement, intent in keyed:
        place = requirement["sheet"], requirement["target"]
        keys = {(item["sheet"], item["cell"]) for item in requirement["refs"]}
        if place in intents or keys & consumed:
            continue
        requirements.append(requirement)
        intents[place] = intent
        used_labels.update(keys)
    layouts = {}
    for requirement, intent, _ in inferred:
        keys = {(item["sheet"], item["cell"]) for item in requirement["refs"]}
        if keys & used_labels:
            continue
        layouts[requirement["sheet"], requirement["target"]] = (requirement, intent)
        used_labels.update(keys)
    for index, (ref, cell) in enumerate(entries, 1):
        if index == 1 or index % 128 == 0 or index == len(entries):
            stage("Interpreting current template wording.", index, len(entries))
        key = (ref["sheet"], ref.get("cell") or ref.get("instruction_id"))
        if key in consumed or key in used_labels or cell.get("formula"):
            continue
        text = ref["text"].strip()
        if normalized(text) in OUTPUT_MARKERS:
            continue
        context = _report_subtitle(ref, sheets[ref["sheet"]], scope)
        if context:
            scope["metadata"].setdefault("report_context", []).append(context)
            consumed.add(key)
            continue
        try:
            destination, text = directed_caption(text)
        except RuleError as exc:
            issues.append({"category": exc.category, "reason": str(exc), "sheet": ref["sheet"],
                           **{k: ref[k] for k in ("cell", "instruction_id") if k in ref}})
            consumed.add(key)
            continue
        target_sheet, target = ref["sheet"], None
        if destination:
            target_sheet = (destination["quoted"] or destination["plain"] or target_sheet).replace("''", "'")
            target = destination["cell"].replace("$", "").upper()
            if target_sheet not in sheets or not address(target):
                issues.append({"category": "ambiguous", "reason": "The requested output destination does not exist in this workbook.", "sheet": ref["sheet"], "cell": ref.get("cell")})
                consumed.add(key)
                continue
        looks_metric = bool(re.match(r"(?:" + AGG_PATTERN + r")\b", text, re.I))
        looks_material = bool(MATERIAL.search(text))
        if not destination and not looks_metric and not looks_material:
            continue
        consumed.add(key)
        error, intent = None, None
        associated = _following_modifiers(ref, sheets[ref["sheet"]], original, row_index=row_indexes[ref["sheet"]])
        if associated:
            text = "; ".join([text, *(item["text"] for item in associated)])
            for item in associated:
                consumed.add((item["sheet"], item["cell"]))
        try:
            intent = parse_instruction(text, scope=scope)
        except RuleError as exc:
            error = exc
        if target is None and (intent or {}).get("kind") == "table":
            target, columns = _table_columns(ref, sheets[ref["sheet"]], original, intent, row_index=row_indexes[ref["sheet"]])
            # A separate instructions sheet may name every output field
            # without giving coordinates. A unique complete layout binds the
            # original caption, including all of its predicates, before any
            # default detail projection is considered.
            if target is None and layouts and intent.get("requested_fields"):
                requested = sorted(field_key(field) for field in intent["requested_fields"])
                matches = [place for place, (layout, _) in layouts.items()
                           if sorted(_layout_name(col) for col in layout["output_columns"]) == requested]
                if len(matches) == 1:
                    target_sheet, target = matches[0]
                    columns = layouts[matches[0]][0]["output_columns"]
                    if not intent.get("source"):
                        intent["inferred_layout"] = True
                elif matches:
                    for place in matches:
                        layouts[place][1]["error"] = {"category": "ambiguous",
                            "reason": "A table instruction matches multiple output sheets without naming its destination."}
        elif target and (intent or {}).get("kind") == "table":
            target, columns = _table_columns({**ref, "sheet": target_sheet}, sheets[target_sheet], original, intent, target, row_index=row_indexes[target_sheet])
        else:
            columns = []
            if target is None:
                target = _adjacent_target(ref, sheets[ref["sheet"]], original)
                if (target and key in suspect and not error and intent["kind"] in {"aggregate", "lookup"}
                        and (suspect[key] or coordinate_to_tuple(target)[0] > coordinate_to_tuple(ref["cell"])[0])):
                    error = RuleError("ambiguous", "The adjacent row identifier has no confirmed row selection.")
                if target and error and original[target_sheet, target].get("value") is None:
                    # Styling alone cannot turn an unparsed instruction into a
                    # scalar output. Keep both positions out of verified inputs.
                    # Explicit addresses and output markers remain real tasks.
                    unlocated[target_sheet, target].append(([ref, *associated], error))
                    continue
        if target is None:
            if layouts and (error or intent.get("kind") == "table"):
                # Never replace an unparsed instruction that names the output
                # fields with a successful, unfiltered detail listing.
                words = " " + field_key(text) + " "
                qualified = re.search(r"\b(?:only|where|include|exclude|filter|never|do not)\b", text, re.I)
                for layout, proposal in layouts.values():
                    hits = sum(" " + _layout_name(col) + " " in words
                               for col in layout["output_columns"])
                    operand = any(" " + name + " " in words for name in proposal.get("heading_operands", []))
                    if hits >= 2 or (hits or operand) and qualified:
                        proposal.setdefault("error", {"category": "ambiguous",
                            "reason": "An unplaced instruction mentions these headings. Its selection must be resolved first."})
            issue = {"category": error.category if error else "ambiguous",
                     "reason": str(error) if error else "The instruction has no uniquely evidenced output location.",
                     "sheet": ref["sheet"], **({"cell": ref["cell"]} if "cell" in ref else {"instruction_id": ref["instruction_id"]})}
            if (error and error.category == "unsupported" and "cell" in ref and not associated
                    and not looks_metric and cell.get("style")):
                from .label_context import nominal_label
                if nominal_label(ref["text"], MATERIAL):
                    possible_labels.append((ref, issue))
                    continue
            issues.append(issue)
            continue
        metric = "output" if error else intent["aggregate"] if intent["kind"] == "aggregate" and not intent["group_by"] else "table" if intent["kind"] == "table" or intent["group_by"] else "output" if intent["kind"] == "approved_method" else intent["kind"]
        req = {"sheet": target_sheet, "target": target, "metric": metric, "description": text, "refs": [ref, *associated]}
        if metric == "table":
            if not columns:
                _, columns = _table_columns(ref, sheets[target_sheet], original, intent, target, row_index=row_indexes[target_sheet])
            if columns:
                req["output_columns"] = columns
                used_labels.update((item["sheet"], item["cell"]) for col in columns for item in col["refs"])
            else:
                req["columns_unresolved"] = "The complete ordered output headings and physical positions are not established."
        if error:
            intent = {"error": {"category": error.category, "reason": str(error), "clause": error.clause}}
        target_key = (target_sheet, target)
        if target_key in intents and intents[target_key] != intent:
            intent = {"error": {"category": "contradictory", "reason": "Multiple different current instructions claim the same output."}}
        intents[target_key] = intent
        requirements.append(req)
    for place, (requirement, intent) in layouts.items():
        if place not in intents:
            # Settings may be shared between several independent output grids.
            # Add them only after ownership of each heading has been resolved.
            if intent.get("setting_refs"):
                requirement["refs"].extend(intent["setting_refs"])
            requirements.append(requirement)
            intents[place] = intent
    # Resolve collisions only after scanning every sheet, so moving a caption
    # before or after a conflicting declaration cannot change the decision.
    for (sheet, target), proposals in unlocated.items():
        reason = "A blank beside unresolved wording has no confirmed output mapping."
        for refs, error in proposals:
            for item in refs:
                issues.append({"category": error.category, "reason": str(error),
                               "sheet": item["sheet"], "cell": item["cell"]})
        if (sheet, target) in intents:
            reason = "A requested output overlaps a possible destination of unresolved wording."
            intents[sheet, target] = {"error": {"category": "contradictory", "reason": reason}}
        issues.append({"category": "ambiguous", "reason": reason, "sheet": sheet, "cell": target})
    # An explicit output marker cannot silently remain presentation content.
    occupied = {(req["sheet"], req["target"]) for req in requirements}
    for ref, cell in entries:
        key = (ref["sheet"], ref.get("cell"))
        if key in occupied or cell.get("formula") or normalized(ref["text"]) not in OUTPUT_MARKERS:
            continue
        reason = "An output marker has no complete current operation and destination relationship."
        issues.append({"category": "ambiguous", "reason": reason, "sheet": key[0], "cell": key[1]})
        if key[1]:
            requirements.append({"sheet": key[0], "target": key[1], "metric": "output", "description": reason, "refs": [ref]})
            intents[key] = {"error": {"category": "ambiguous", "reason": reason}}
    if possible_labels:
        from .label_context import resolve_labels
        resolve_labels(template, possible_labels, original, scope, requirements, intents, issues)
    for ref in _unbound_listing_captions(entries, consumed | used_labels | occupied):
        issues.append({"category": "ambiguous", "sheet": ref["sheet"], "cell": ref["cell"],
                       "reason": "A qualified listing above matching headings has no confirmed source, "
                                 "selection rule or output mapping."})
        consumed.add((ref["sheet"], ref["cell"]))
    stage("Validating complete template requirement coverage.")
    try:
        manifest = make_manifest(template, requirements, issues=issues)
    except PlanError:
        raise
    stage("Current template discovery complete.", len(entries), len(entries))
    return Discovery(manifest, scope, manifest["issues"], intents, consumed | used_labels)
