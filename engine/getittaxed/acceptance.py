"""Independent, exact OOXML comparison against a user-confirmed accepted report.

This module never executes an audit plan or borrows its arithmetic. A matching
workbook is necessary evidence, not permission to promote a partial audit.
"""

import hashlib
import json
import posixpath
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

from lxml import etree as ET
from openpyxl.styles.numbers import BUILTIN_FORMATS


S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
P = "{http://schemas.openxmlformats.org/package/2006/relationships}"
SCOPE_FIELDS = ("company", "branch", "period_start", "period_end")


def _hash(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def _xml(archive, name):
    info = archive.getinfo(name)
    if info.file_size > 256 * 1024 * 1024:
        raise ValueError("An acceptance XML part exceeds the 256 MiB parsing limit.")
    data = archive.read(name)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("XML entities are not accepted in a financial report.")
    return ET.fromstring(data, ET.XMLParser(resolve_entities=False, no_network=True))


def _tree(node):
    if node is None:
        return None
    return [node.tag, sorted(node.attrib.items()), node.text or "", [_tree(child) for child in node]]


def _styles(archive):
    if "xl/styles.xml" not in archive.namelist():
        return [None]
    root = _xml(archive, "xl/styles.xml")
    formats = dict(BUILTIN_FORMATS)
    formats.update({int(n.get("numFmtId")): n.get("formatCode") for n in root.findall(f"{S}numFmts/{S}numFmt")})
    groups = {key: list(root.find(S + key)) if root.find(S + key) is not None else []
              for key in ("fonts", "fills", "borders", "cellStyleXfs")}
    values = []
    for xf in root.findall(f"{S}cellXfs/{S}xf"):
        attrs = {k: v for k, v in xf.attrib.items() if k not in {"fontId", "fillId", "borderId", "numFmtId", "xfId"}}
        style = {"attributes": attrs, "format": formats.get(int(xf.get("numFmtId", "0"))),
                 "children": [_tree(n) for n in xf]}
        for attr, group in (("fontId", "fonts"), ("fillId", "fills"), ("borderId", "borders"), ("xfId", "cellStyleXfs")):
            index = int(xf.get(attr, "0"))
            style[group] = _tree(groups[group][index]) if index < len(groups[group]) else None
        values.append(style)
    return values or [None]


def _value(cell, strings):
    kind = cell.get("t", "n")
    node = cell.find(S + "v")
    raw = None if node is None else node.text
    if kind == "inlineStr":
        inline = cell.find(S + "is")
        return {"type": "text", "value": "".join(inline.itertext()) if inline is not None else ""}
    if kind == "str" and node is not None and raw is None:
        return {"type": "text", "value": ""}
    if raw is None:
        return {"type": "blank", "value": None}
    if kind == "s":
        return {"type": "text", "value": strings[int(raw)]}
    if kind == "b":
        if raw not in {"0", "1"}:
            raise ValueError("Invalid Boolean cell in accepted report.")
        return {"type": "boolean", "value": raw == "1"}
    if kind in {"str", "d", "e"}:
        return {"type": {"str": "text", "d": "date", "e": "error"}[kind], "value": raw}
    if kind != "n":
        raise ValueError("Unsupported cell type in acceptance: " + kind)
    try:
        number = Decimal(raw)
        if not number.is_finite():
            raise InvalidOperation
    except InvalidOperation:
        raise ValueError("Invalid numeric cell in accepted report.") from None
    return {"type": "number", "value": str(number)}


def _read(path):
    path = Path(path).resolve()
    before = _hash(path)
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names):
            raise ValueError("A report contains duplicate package entries.")
        book = _xml(archive, "xl/workbook.xml")
        properties = book.find(S + "workbookPr")
        epoch = properties.get("date1904", "0") if properties is not None else "0"
        if epoch not in {"0", "1", "true", "false"}:
            raise ValueError("Invalid workbook date system.")
        date_system = "1904" if epoch in {"1", "true"} else "1900"
        relationships = {n.get("Id"): n for n in _xml(archive, "xl/_rels/workbook.xml.rels")}
        strings = []
        if "xl/sharedStrings.xml" in names:
            strings = ["".join(n.itertext()) for n in _xml(archive, "xl/sharedStrings.xml")]
        styles = _styles(archive)
        sheets = []
        for entry in book.findall(f"{S}sheets/{S}sheet"):
            relation = relationships[entry.get(R + "id")]
            if relation.get("TargetMode") == "External":
                raise ValueError("A report worksheet cannot be an external package relationship.")
            target = relation.get("Target", "")
            member = posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/" + target)
            if not member.startswith("xl/"):
                raise ValueError("A worksheet relationship leaves the report package.")
            root = _xml(archive, member)
            cells = {}
            for cell in root.iter(S + "c"):
                address = cell.get("r")
                if not address or address in cells:
                    raise ValueError("Invalid or duplicated cell in report.")
                formula = cell.find(S + "f")
                style_id = int(cell.get("s", "0"))
                if style_id >= len(styles) or style_id < 0:
                    raise ValueError("Invalid report cell style.")
                cells[address] = {"value": _value(cell, strings), "formula": _tree(formula), "style": styles[style_id]}
            # Evidence hyperlinks/comments are additions made by publication;
            # they do not alter the accepted financial values or original layout.
            ignored = {S + x for x in ("sheetData", "dimension", "hyperlinks", "legacyDrawing", "sheetViews")}
            structure = [_tree(n) for n in root if n.tag not in ignored]
            rows = [{k: v for k, v in n.attrib.items() if k != "spans"}
                    for n in root.findall(f"{S}sheetData/{S}row")
                    if any(k not in {"r", "spans"} for k in n.attrib)]
            sheets.append({"name": entry.get("name"), "state": entry.get("state", "visible"),
                           "cells": cells, "structure": structure, "rows": rows})
        preserved = {name: hashlib.sha256(archive.read(name)).hexdigest() for name in names
                     if name in {"xl/vbaProject.bin", "xl/connections.xml"} or name.startswith(("xl/tables/", "xl/externalLinks/", "xl/embeddings/", "xl/pivotTables/", "xl/pivotCache/"))}
        result = {"path": str(path), "sha256": before, "sheets": sheets, "date_system": date_system,
                  "defined_names": _tree(book.find(S + "definedNames")), "advanced_parts": preserved}
    if _hash(path) != before:
        raise ValueError("A workbook changed during acceptance comparison.")
    return result


def _same_value(left, right):
    if left["type"] != right["type"]:
        return False
    if left["type"] == "number":
        return Decimal(left["value"]) == Decimal(right["value"])
    return left == right


def _scope_issues(actual, expected, confirmed):
    issues = []
    if confirmed is not True:
        issues.append({"category": "baseline_unconfirmed", "reason": "Confirm that this is an independently accepted report for the stated scope."})
    for label, scope in (("actual", actual), ("accepted", expected)):
        if not isinstance(scope, dict) or any(k not in scope for k in SCOPE_FIELDS):
            issues.append({"category": "scope_unconfirmed", "reason": f"The {label} report needs company, branch and both period boundaries."})
            continue
        try:
            start, end = date.fromisoformat(scope["period_start"]), date.fromisoformat(scope["period_end"])
            if start > end or not isinstance(scope["company"], str) or not scope["company"].strip():
                raise ValueError
            if scope["branch"] is not None and not isinstance(scope["branch"], str):
                raise ValueError
        except (ValueError, TypeError):
            issues.append({"category": "scope_unconfirmed", "reason": f"The {label} scope has invalid company, branch or period values."})
    if isinstance(actual, dict) and isinstance(expected, dict):
        for key in SCOPE_FIELDS:
            if key in actual and key in expected and actual[key] != expected[key]:
                issues.append({"category": "scope_mismatch", "field": key, "reason": f"The accepted and generated reports have different {key}."})
    return issues


def compare_workbooks(actual_path, expected_path, *, actual_scope, expected_scope,
                      baseline_confirmed=False, execution_status="unverified"):
    """Compare all stored cells, formula caches and report layout; no tolerance or exclusions."""
    if Path(actual_path).samefile(expected_path):
        raise ValueError("Select a separate independently accepted workbook, not the generated report itself.")
    actual, expected = _read(actual_path), _read(expected_path)
    differences, issues = [], _scope_issues(actual_scope, expected_scope, baseline_confirmed)
    if execution_status != "verified":
        issues.append({"category": "execution_unverified", "reason": "Workbook equality cannot promote an incomplete or unverified audit."})
    from .acceptance_history import Levels
    levels = Levels()
    compared = matches = formulas = 0

    def difference(category, **details):
        differences.append({"category": category, **details})

    old_sheets, new_sheets = expected["sheets"], actual["sheets"]
    if [(s["name"], s["state"]) for s in old_sheets] != [(s["name"], s["state"]) for s in new_sheets]:
        difference("sheet_structure", reason="Worksheet names, order or visibility differ.")
    old_by_name, new_by_name = ({s["name"]: s for s in rows} for rows in (old_sheets, new_sheets))
    if len(new_by_name) != len(new_sheets) or len(old_by_name) != len(old_sheets):
        raise ValueError("Duplicate worksheet name in comparison.")
    positions = [{s["name"]: i for i, s in enumerate(sheets, 1)} for sheets in (old_sheets, new_sheets)]
    blank = {"value": {"type": "blank", "value": None}, "formula": None, "style": None}
    for name in dict.fromkeys([*old_by_name, *new_by_name]):
        old, new = old_by_name.get(name, {}), new_by_name.get(name, {})
        levels.begin(name, old, new, positions[0].get(name), positions[1].get(name))
        if old.get("structure") != new.get("structure") or old.get("rows") != new.get("rows"):
            difference("sheet_structure", sheet=name, reason="Worksheet ranges, layout or row formatting differ.")
        old_cells, new_cells = old.get("cells", {}), new.get("cells", {})
        for address in sorted(old_cells.keys() | new_cells.keys()):
            before, after = old_cells.get(address, blank), new_cells.get(address, blank)
            compared += 1
            formula = before["formula"] is not None or after["formula"] is not None
            formulas += int(formula)
            category = None
            if before["formula"] != after["formula"]:
                category = "formula_mismatch"
            elif formula and (before["value"]["type"] == "blank" or after["value"]["type"] == "blank"):
                category = "formula_cache_missing"
            elif before["value"]["type"] == "error" or after["value"]["type"] == "error":
                category = "cell_error"
            elif not _same_value(before["value"], after["value"]):
                category = "formula_cache_mismatch" if formula else "value_mismatch"
            elif before["style"] != after["style"]:
                category = "cell_format_mismatch"
            levels.cell(address, before, after, category, formula)
            if category:
                difference(category, sheet=name, cell=address, expected=before, actual=after)
            else:
                matches += 1
    for key in ("date_system", "defined_names", "advanced_parts"):
        if expected[key] != actual[key]:
            difference("workbook_structure", part=key, reason="Named definitions or preserved advanced workbook parts differ.")
    if compared == 0:
        issues.append({"category": "empty_baseline", "reason": "An empty workbook cannot establish audit acceptance."})
    equivalent = not differences and compared > 0
    accepted = equivalent and not issues
    return {"version": 1, "status": "accepted" if accepted else "mismatch" if differences else "incomplete",
            "levels": levels.result(), "accepted": accepted, "equivalent": equivalent,
            "compared_cells": compared, "matching_cells": matches, "formula_cells": formulas,
            "mismatch_count": len(differences), "differences": differences, "issues": issues,
            "actual_path": actual["path"], "actual_sha256": actual["sha256"],
            "expected_path": expected["path"], "expected_sha256": expected["sha256"],
            "actual_scope": actual_scope, "expected_scope": expected_scope,
            "baseline_confirmed": baseline_confirmed is True, "execution_status": execution_status,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "method": "Independent OOXML values, exact decimals, original formulas, cached results and workbook structure."}


def compare_run(app, params):
    """Compare one retained branch report and persist the full receipt privately."""
    run_id = params["run_id"]
    from .acceptance_history import selection, bind_evidence
    from .audit_memory import checked_path
    from .config import atomic_json
    record, branch, requested, namespace = selection(app, run_id, params["report_path"])
    expected_hash = branch["structure"]["sha256"]
    verified = record.get("status") == "verified" and branch.get("status") == "verified"
    result = compare_workbooks(requested, params["baseline_path"], actual_scope=branch["scope"],
                               expected_scope=params.get("expected_scope"),
                               baseline_confirmed=params.get("baseline_confirmed", False),
                               execution_status="verified" if verified else "partial")
    if record.get("demonstration") or record.get("model_acceptance"):
        result["issues"].append({"category": "synthetic_sample",
            "reason": "A synthetic sample cannot establish acceptance of a private audit."})
        result.update(accepted=False, status="mismatch" if result["differences"] else "incomplete")
    if result["actual_sha256"] != expected_hash:
        raise ValueError("The published report changed before independent comparison began.")
    bind_evidence(result, record, branch)
    directory = checked_path(app._run_path(run_id) / "acceptance", directory=True, must_exist=False)
    directory.mkdir(exist_ok=True)
    output = directory / (uuid4().hex + ".json")
    atomic_json(output, {**result, "run_id": run_id})
    summary = {k: v for k, v in result.items() if k not in {"differences", "issues", "levels"}}
    summary.update(receipt_path=str(output), receipt_sha256=_hash(output), issues=result["issues"], differences=result["differences"][:50])
    with app.lock, app.state_lock:
        latest = app.record(run_id)
        if (namespace != app.memory._namespace() or run_id in app.active or any(latest.get(k) != record.get(k)
                for k in ("status", "completed_branches", "reports", "invocation_started_at"))):
            output.unlink(missing_ok=True)
            raise ValueError("The audit changed during comparison. Refresh the selection.")
        app._update(run_id, acceptance=[*latest.get("acceptance", []), {k: v for k, v in summary.items() if k != "differences"}])
    return summary
