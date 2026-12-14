"""Lossless, closed response forms for small single-population agent requests.

The form is an alternative spelling for a model proposal. It cannot run an
operation, accept a review, grant a retry or create a requirement manifest.
Only complete original workbook batches are eligible. Anything outside this
grammar stays with the ordinary paged planning protocol.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .contracts import PlanError
from .deterministic.source_binding import SCOPE_HEADINGS
from .planning_context import REQUEST_BYTES, wire_size
from .providers import _validate_shape
from .requirements import structural_requirements


INVENTORY_PROMPT = """Independently read the entire supplied workbook. Choose the cells containing the legal entity and the date interval, not nearby labels. Classify each numbered location from its own original labels, formulas and scope. No proposed interpretation or source values are supplied. Choose the exact comparison symbol, branch treatment, duplicate treatment and the role of each possible output. A detail list under headings is table. Use expression for an existing worksheet formula. Count requested rows as count. A narrative requested from results is observation. Select uncertain for any conflict, omitted output, unsupported instruction or unclear decision. Do not fetch records or calculate amounts in this inventory pass."""
PLAN_PROMPT = """Map each numbered requested heading independently to its exact physical field in the supplied SOURCE heading row. Select the physical scope fields and the row's role from the cited instruction. Use the same records for every requested measure. The comparison field and numeric measure fields are numeric. Other projected identifiers retain their original spelling. Numerical observations will use verified measure substitutions only. Select uncertain if scope, role, projection, selection or measure is unclear or the proposed representation loses any meaning."""
REVIEW_PROMPT = """Independently review the complete original evidence, every expanded proposal and every binding. Reject missing or changed requirements, placement, scope, literals, comparisons, headings, deductions, data types, source mappings, header interpretation or dependencies. The inventory phase concerns only the workbook. In the plan phase check the current source evidence too. Return accepted and issues. Reject if anything is ambiguous or if more evidence is needed."""
OPS = {">": "gt", ">=": "ge", "<": "lt", "<=": "le", "=": "eq"}
MEASURES = {"count": "count", "number": "count", "sum": "sum", "total": "sum",
            "average": "average", "mean": "average", "maximum": "max", "minimum": "min",
            "max": "max", "min": "min", "median": "median"}
METRICS = list(dict.fromkeys([*MEASURES.values(), "table", "expression", "observation"]))
UNCERTAIN = "uncertain"


def _text(cell):
    return str(cell.get("formula") or cell["value"]).strip()


def _normalized(text):
    return " ".join(text.casefold().split())


def _choices(values):
    return {"type": "string", "enum": [*values, UNCERTAIN]}


def _closed(fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


@dataclass
class Form:
    prompt: str
    schema: dict
    evidence: dict
    expand: Callable[[dict], dict]

    def contract(self):
        return [1, self.prompt, REVIEW_PROMPT, self.schema, self.evidence]

    def request(self, gateway, role, security, payload, *, proposal=None, review_schema=None):
        reviewing = proposal is not None
        schema = review_schema if reviewing else self.schema
        body = {**payload, "decision_context": self.evidence}
        prompt = security + (REVIEW_PROMPT if reviewing else self.prompt)
        if reviewing:
            body.update(proposal=proposal, contract=self.prompt)
        if len(prompt.encode("utf-8")) + wire_size(body) + wire_size(schema) + 70 > REQUEST_BYTES:
            raise PlanError("The complete decision form exceeds the request budget. Use paged planning.")
        answer = gateway.request_json(role, prompt, body, schema)
        _validate_shape(answer, schema)
        if UNCERTAIN in answer.values():
            raise PlanError("The model identified an uncertain decision. Use the complete planning language.")
        return answer


@dataclass
class Output:
    sheet: str
    target: str
    label: dict
    metric: str
    headings: tuple = ()
    operand: str = ""

    def key(self):
        return self.sheet, self.target


def _selection(text):
    """Match an entire positive row selection, never an embedded substring."""
    m = re.fullmatch(
        r"(?:(?:include|list|show|select|report)\s+)?(?P<subject>[\w -]+?)\s+(?:where|with|having)\s+"
        r"(?P<bracket>\[)?(?P<field>[\w -]+?)(?(bracket)\])\s*(?P<op>>=|<=|>|<|=)\s*(?P<value>-?\d+(?:\.\d+)?)", text, re.I)
    if not m or re.search(r"\b(?:and|or|not|except|exclude|distinct|unique|every|only|without|unless|no|ignore|skip|omit|never|instead|deduplicate)\b",
                          m["subject"] + " " + m["field"], re.I):
        return None
    return _normalized(m["subject"]), m["field"].strip(), m["op"], m["value"]


def _rule(text):
    clauses = [s.strip() for s in re.split(r"\.(?=\s+|$)|;", text) if s.strip()]
    condition = _selection(clauses[0]) if clauses else None
    header = None
    for clause in clauses[1:]:
        if re.fullmatch(r"(?:preserve|keep|retain) all (?:records|rows|duplicates)|no deduplication|do not deduplicate", clause, re.I):
            continue
        declaration = re.fullmatch(
            r"(?:source |input )?row ([1-9]\d{0,6}) (?:contains|holds|is|has) (?:the )?(?:column )?"
            r"(?:headings|headers|header)(?:, not an? (?:[\w-]+|data row))?", clause, re.I)
        if not declaration or header is not None or int(declaration[1]) > 1048576:
            return None
        header = int(declaration[1])
    return (condition, header) if condition else None


def _physical_rows(sheet):
    if (sheet.get("state", "visible") != "visible" or sheet.get("part_type", "worksheet") != "worksheet"
            or any(sheet.get(k) for k in ("instructions", "merged_ranges", "symbolic_ranges",
                                         "data_validations", "formatted_ranges", "referenced_ranges"))):
        return None
    rows = {}
    for c in sheet.get("cells", []):
        if not c.get("formula") and c.get("value") is not None and not isinstance(c["value"], str):
            return None
        if c.get("value") is not None and not c.get("formula") and not _text(c):
            return None
        row, col = coordinate_to_tuple(c["address"])
        rows.setdefault(row, {})[col] = c
    return rows


def _detail(rows):
    # A standalone caption, a contiguous heading band and an actual styled body.
    if len(rows) < 3:
        return None
    first, second, *body = sorted(rows)
    caption = [c for c in rows[first].values() if c.get("value") is not None]
    if len(caption) != 1 or any(c.get("formula") for row in rows.values() for c in row.values()):
        return None
    selection = _selection(_text(caption[0]).rstrip("."))
    columns = sorted(rows[second])
    if (not selection or second != first + 1 or body != list(range(second + 1, second + 1 + len(body)))
            or columns != list(range(min(columns), max(columns) + 1))
            or set(rows[first]) - set(columns) or min(rows[first]) != min(columns)
            or rows[first][min(columns)] is not caption[0]
            or any(sorted(rows[r]) != columns for r in body)
            or any(c.get("value") is not None or not c.get("style") for r in body for c in rows[r].values())):
        return None
    headings = tuple(rows[second][col] for col in columns)
    if (not all(c.get("value") and re.fullmatch(r"[\w -]+", _text(c)) for c in headings)
            or len({_normalized(_text(c)) for c in headings}) != len(headings)):
        return None
    return selection, caption[0], headings, rows[body[0]][columns[0]]["address"]


def _scalar(sheet, label, dest):
    if dest.get("formula"):
        if not re.fullmatch(r"[\w -]+", _text(label)) or re.search(
                r"\b(?:where|except|unless|exclude|ignore|skip|without|only|filter|if|when)\b", _text(label), re.I):
            return None
        return Output(sheet, dest["address"], label, "expression")
    if not dest.get("style"):
        return None
    text = _normalized(_text(label))
    if text in {"observation", "observations", "commentary", "narrative"}:
        return Output(sheet, dest["address"], label, "observation")
    m = re.fullmatch(r"([a-z]+)(?: of)? ([\w -]+)", text)
    if not m or m[1] not in MEASURES:
        return None
    return Output(sheet, dest["address"], label, MEASURES[m[1]], operand=m[2])


@dataclass
class Layout:
    pages: list
    refs: dict
    settings: dict
    rule: tuple
    outputs: list
    table: Output

    def ref(self, sheet, cell):
        return {"ref_id": self.refs[sheet, cell["address"]]}

    def check_coverage(self, proposal, scope):
        """A syntactically valid but empty answer is not an inventory."""
        if proposal["issues"]:
            return  # Keep reported uncertainty for the existing issue gates.
        locations = {(r["sheet"], r["target"]) for r in proposal["requirements"]}
        missing = [item.key() for item in self.outputs if item.metric != "expression" and item.key() not in locations]
        if missing:
            raise PlanError("The original workbook still has unclassified candidate outputs. "
                            "Inspect all prepared headings or describe a placement issue.")
        start, end = re.split(r"\s+to\s+", _text(self.settings["period"][2]), flags=re.I)
        if (scope.get("company") != _text(self.settings["company"][2]) or scope.get("companies")
                or scope.get("period_start") != start or scope.get("period_end") != end or scope.get("branches")):
            raise PlanError("The current legal identity, period or explicit branch-discovery instruction was omitted or changed.")

    def inventory(self):
        _, field, symbol, value = self.rule[0]
        settings = self.settings
        originals = {(p["name"], r["cell"]["address"]): r["cell"] for p in self.pages
                     for r in p["entries"] if "cell" in r}
        setting_cells = {k: sheet + "!" + dest["address"] for k, (sheet, label, dest) in settings.items()}
        properties = {"company_cell": _choices(setting_cells.values()), "period_cell": _choices(setting_cells.values()),
                      "comparison": _choices(OPS), "duplicates": _choices(["preserve", "remove"]),
                      "branches": _choices(["discover", "named"])}
        questions = {}
        for n, item in enumerate(self.outputs, 1):
            ident = f"output_{n}"
            properties[ident] = _choices(METRICS)
            questions[ident] = {"sheet": item.sheet, "location": item.target, "label": _text(item.label)}
            if item.headings:
                questions[ident]["headings"] = [_text(c) for c in item.headings]
            if originals.get(item.key(), {}).get("formula"):
                questions[ident]["formula"] = originals[item.key()]["formula"]

        def expand(answer):
            if (answer["company_cell"] != setting_cells["company"]
                    or answer["period_cell"] != setting_cells["period"]):
                raise PlanError("The selected scope references conflict with the original labels.")
            if (answer["comparison"] != symbol or answer["duplicates"] != "preserve"
                    or answer["branches"] != "discover"):
                raise PlanError("The selected comparison, multiplicity or branch policy conflicts with the original wording.")
            scope_refs = []
            for key in ("company", "branches"):
                sheet, label, dest = settings[key]
                scope_refs.extend([self.ref(sheet, label), self.ref(sheet, dest)])
            scope = {"company": _text(settings["company"][2]), "metadata": {
                "requirement_refs": scope_refs,
                "period_refs": [self.ref(settings["period"][0], settings["period"][2])]}}
            declarations = []
            for n, item in enumerate(self.outputs, 1):
                metric = answer[f"output_{n}"]
                if metric != item.metric:
                    raise PlanError(f"output_{n} conflicts with its original label, formula or detail layout.")
                refs = [self.ref(item.sheet, item.label)]
                declaration = {"sheet": item.sheet, "target": item.target, "metric": metric,
                               "description": _text(item.label), "refs": refs}
                if metric == "expression":
                    refs.append({"ref_id": self.refs[item.key()]})
                else:
                    refs.append(self.ref(settings["rule"][0], settings["rule"][2]))
                    if metric != "observation":
                        declaration["predicates"] = [{"field": field, "op": OPS[symbol], "value": value}]
                if metric == "table":
                    declaration["output_columns"] = [
                        {"heading": _text(c), "role": "value", "refs": [self.ref(item.sheet, c)]}
                        for c in item.headings]
                declarations.append(declaration)
            return {"scope": scope, "requirements": declarations, "issues": []}
        return Form(INVENTORY_PROMPT, _closed(properties), {"locations": questions}, expand)


def complete_layout(template, pages):
    """An optional short-form grammar. Fail closed to general planning."""
    if (any(template.get("metadata", {}).get(k) for k in ("unsupported", "defined_names", "tables"))
            or len(pages) != len(template["sheets"])
            or any(p.get("pages") != 1 or p.get("page") != 1 for p in pages)
            or {p["name"] for p in pages} != {s["name"] for s in template["sheets"]}):
        return None
    refs = {(p["name"], r["cell"]["address"]): r["ref_id"] for p in pages for r in p["entries"]
            if "ref_id" in r and "cell" in r}
    settings, outputs, table = {}, [], None
    for sheet in template["sheets"]:
        name = sheet["name"]
        rows = _physical_rows(sheet)
        if not rows or any((name, c["address"]) not in refs for c in sheet["cells"]
                           if c.get("formula") or c.get("value") is not None):
            return None
        detail = _detail(rows)
        if detail:
            if table is not None:
                return None
            selection, caption, headings, target = detail
            table = Output(name, target, caption, "table", headings)
            outputs.append(table)
            continue
        for row in rows.values():
            if len(row) != 2 or max(row) != min(row) + 1:
                return None
            label, dest = (row[i] for i in sorted(row))
            if not label.get("value") or label.get("formula"):
                return None
            if dest.get("value") is None or dest.get("formula"):
                scalar = _scalar(name, label, dest)
                if not scalar:
                    return None
                outputs.append(scalar)
                continue
            key, text = _normalized(_text(label)), _text(dest)
            if (re.fullmatch(r"(?:[\w-]+ )?(?:audit |report )?(?:settings|parameters|field|key|setting)", key)
                    and _normalized(text) in {"value", "setting", "parameter"}):
                continue
            if key in SCOPE_HEADINGS["company"]:
                key = "company"
            elif key in ("period", "reporting period", "sample period", "audit period", "report period"):
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\s+to\s+\d{4}-\d{2}-\d{2}", text, re.I):
                    return None
                key = "period"
            elif key in ("branches", "locations", "offices"):
                if not re.fullmatch(r"(?:discover|identify|derive) (?:branches )?from (?:applicable |current )?"
                                    r"source(?: records)?(?: and report separately)?[.]?", text, re.I):
                    return None
                key = "branches"
            elif key in ("rule", "selection", "requirement", "population", "filter", "criteria"):
                key = "rule"
            else:
                return None
            if key in settings:
                return None
            settings[key] = (name, label, dest)
    if table is None or set(settings) != {"company", "period", "branches", "rule"}:
        return None
    rule = _rule(_text(settings["rule"][2]))
    if not rule or rule[0] != selection or not rule[1]:
        return None
    if any(req["metric"] != "expression" for req in structural_requirements(template)):
        return None
    headings = {_normalized(_text(c)) for c in table.headings}
    for item in outputs:
        if item.metric == "count":
            if item.operand not in (selection[0], "selected " + selection[0], "rows", "records"):
                return None
        elif item.metric in MEASURES.values() and item.operand not in headings:
            return None
    return Layout(pages, refs, settings, rule, outputs, table)


def source_form(layout, assigned, inventory, data):
    """Offer the model exact physical field selectors, never guessed aliases."""
    if (inventory.get("errors") or len(inventory.get("tables", [])) != 1
            or any("document" in r for r in data["requirements"])
            or "document" in data["scope"]
            or data["sources"]["family_index"].get("pages") != 1):
        return None
    requested = {(r["sheet"], r["target"]): r for r in assigned}
    if (len(requested) != len(assigned)
            or set(requested) != {item.key() for item in layout.outputs if item.metric != "expression"}
            or any(requested[item.key()]["metric"] != item.metric
                   for item in layout.outputs if item.metric != "expression")):
        return None
    source, = inventory["tables"]
    meta = source.get("metadata", {})
    candidate = meta.get("header_candidate") or {}
    fields = source["columns"]
    (_, field, symbol, value), header_row = layout.rule
    if (header_row != candidate.get("row") or meta.get("preamble") or meta.get("generated_headings")
            or meta.get("structural_counts") != {"ambiguous_header": 1}
            or candidate.get("values") != fields or field not in fields
            or len({_normalized(f) for f in fields}) != len(fields)
            or any(_normalized(f) == UNCERTAIN for f in fields)
            or meta.get("column_positions") != {f: n for n, f in enumerate(fields, 1)}):
        return None
    dimension = {}
    for key in ("company", "branch", "date"):
        choices = [f for f in fields if _normalized(f) in SCOPE_HEADINGS[key]]
        if len(choices) != 1:
            return None
        dimension[key] = choices[0]
    available = [f for f in fields if f not in dimension.values()]
    if field not in available or len(available) < len(layout.table.headings):
        return None
    properties = {"source_row": _choices(["header", "record"]),
                  **{k: _choices(fields) for k in dimension}}
    mapping = {}
    for n, heading in enumerate(layout.table.headings, 1):
        properties[f"column_{n}"] = _choices(available)
        mapping[f"column_{n}"] = _text(heading)
    measure_fields = {item.operand for item in layout.outputs
                      if item.metric in MEASURES.values() and item.metric != "count"}
    if (any(item.metric == "observation" for item in layout.outputs)
            and not any(item.metric in MEASURES.values() for item in layout.outputs)):
        return None
    header = {"row": header_row, "cells": [{"column": i, "value": f} for i, f in enumerate(fields, 1)]}
    context = {"source_table": source["id"], "source_rows": source["row_count"],
               "physical_heading_candidate": header, "requested_columns": mapping,
               "original_workbook": layout.pages}

    def expand(answer):
        if answer["source_row"] != "header" or any(answer[k] != f for k, f in dimension.items()):
            raise PlanError("Source heading or scope field choices conflict with their physical evidence.")
        selected = {_normalized(label): answer[key] for key, label in mapping.items()}
        if len(set(selected.values())) != len(selected):
            raise PlanError("Different output headings cannot reuse a field in this response form.")
        for label, chosen in selected.items():
            literal = [f for f in fields if _normalized(f) == label]
            if literal and chosen != literal[0]:
                raise PlanError("A projected field contradicts its exact heading.")
        # Each alias is the agent's decision and is exposed to semantic review.
        # Neither the matching code nor a model supplies any source value.
        cells, tasks = [], []
        measures = [i for i in layout.outputs if i.metric in MEASURES.values()]
        for item in layout.outputs:
            if item.metric == "expression":
                continue
            requirement = requested[item.key()]
            ident = item.sheet + "!" + item.target
            task = {"id": ident, "sheet": item.sheet, "target": item.target, "depends_on": [],
                    "requirement_refs": requirement["refs"]}
            if item.metric == "observation":
                variables = {f"m{n}": other.sheet + "!" + other.target for n, other in enumerate(measures)}
                names = ["Selected row count" if m.metric == "count" else m.metric.title() + " of " + m.operand
                         for m in measures]
                if any(re.search(r"[{}\d]", name) for name in names):
                    raise PlanError("Observation labels require a more specific checked wording.")
                narrative = ". ".join(name + " {" + key + "}" for name, key in zip(names, variables)) + "."
                op = {"type": "observation", "variables": variables, "text": narrative}
                task["depends_on"] = list(variables.values())
            else:
                sheet, _, rule = layout.settings["rule"]
                citation, = [r for r in requirement["refs"]
                             if r["sheet"] == sheet and r.get("cell") == rule["address"]]
                op = {"relation": {"type": "source", "table_id": source["id"],
                                   "header": {**header, "mode": answer["source_row"], "requirement": citation}},
                      "scope_fields": {k: answer[k] for k in dimension}, "deduplicate": False,
                      "filters": [{"field": field, "op": OPS[symbol], "value": value}]}
                if item.metric == "table":
                    columns = []
                    for key, heading in mapping.items():
                        numeric = answer[key] == field or _normalized(heading) in measure_fields
                        columns.append({"heading": heading, "field": answer[key],
                                        "value_type": "decimal" if numeric else "text"})
                    op.update(type="table", columns=columns, include_headers=False)
                else:
                    op.update(type="aggregate", aggregate=item.metric)
                    if item.metric != "count":
                        op["field"] = selected[item.operand]
            task.update(kind=op["type"], operation=op)
            tasks.append(task)
            addresses = [item.target]
            if item.metric == "table":
                row, col = coordinate_to_tuple(item.target)
                addresses = [get_column_letter(col + i) + str(row) for i in range(len(item.headings))]
            cells.extend({"sheet": item.sheet, "cell": c, "task_id": ident,
                          "kind": "observation" if item.metric == "observation" else "output",
                          "reason": "Current workbook output selected through the reviewed field mapping."}
                         for c in addresses)
        return {"cells": cells, "tasks": tasks, "issues": []}

    return Form(PLAN_PROMPT, _closed(properties), context, expand)
