"""Check a computed receipt against the committed workbook before accepting it."""
import json
import copy
import posixpath
import zipfile
from bisect import bisect_left, bisect_right
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from lxml import etree as ET

from . import workbooks as wb
from .workbook_notes import CONTENT, EXCEL, RID, VML, evidence_target, relpath
from .contracts import PlanError, valid_partial_result
from .updates import sha256_file


_COUNTS = ("accounted_cells", "preserved_cells", "required_cells",
           "verified_cells", "no_matching_cells", "unresolved_cells")


def coverage_conditions(accounted, preserved, required, verified, no_match, unresolved):
    """Integer constraints also evaluated on symbolic counts by the release check."""
    return (accounted == preserved + required, required == verified + no_match + unresolved,
            required > 0, unresolved == 0)


def complete_counts(summary):
    counts = [summary.get(name) for name in _COUNTS]
    return (all(type(value) is int and value >= 0 for value in counts)
            and all(coverage_conditions(*counts)))


def complete_reports(branches, expected):
    """No clean run from an empty, missing, repeated or non-final branch."""
    if not expected or len(branches) != expected:
        return False
    indices, paths = set(), set()
    for branch in branches:
        index, report = branch["index"], branch.get("report")
        if (type(index) is not int or not 0 <= index < expected or index in indices
                or not report or report in paths or branch["status"] != "verified"
                or branch["issues"] or not complete_counts(branch["summary"])):
            return False
        indices.add(index)
        paths.add(report)
    return True


def checked_json(descriptor):
    path = Path(descriptor["path"])
    if sha256_file(path) != descriptor["sha256"]:
        raise PlanError("The committed publication input changed during execution.")
    return json.loads(path.read_text(encoding="utf-8"))


def receipt_issues(task, result, context):
    """Use the final gate before the immutable receipt consumes an attempt.

    Unexecuted sibling outputs remain unresolved in this provisional gate; only
    issues attached to this task can fail this attempt. All siblings are checked
    together again at publication, when ownership conflicts are fully observable.
    """
    descriptor = context.get("publication_policy")
    if descriptor is None:
        return []
    policy = checked_json(descriptor)
    plan, template = policy["plan"], policy["template"]
    if sha256_file(template["path"]) != template["sha256"]:
        raise PlanError("The workbook changed before the receipt publication check.")
    from .service import final_accountability
    available = {**context.get("available_upstream", {}), **context.get("upstream", {})}
    partial = valid_partial_result(result)
    if not partial:
        available[task["id"]] = result
    _, _, issues, _ = final_accountability(plan, template, {"results": available, "issues": [],
        "partial_results": {task["id"]: result} if partial else {}}, provisional_task=task["id"])
    found = [issue for issue in issues if issue.get("task_id") == task["id"]
             and not (partial and issue.get("partial_output_contract") == 1)]
    writes = list(result["writes"])
    if partial:
        originals = {(sheet["name"], cell["address"]): cell for sheet in template["sheets"] for cell in sheet["cells"]}
        for unknown in result["unresolved_cells"]:
            formula = originals.get((unknown["sheet"], unknown["cell"]), {}).get("formula")
            writes.append({"sheet": unknown["sheet"], "cell": unknown["cell"], "kind": "formula" if formula else "value", "value": formula or None})
    found.extend(_geometry_issues(template, writes, task["id"]))
    return found


def _geometry_issues(template, writes, task_id):
    """Match reserved rectangles against only the requested rows and columns."""
    requested = defaultdict(lambda: defaultdict(list))
    requested_writes = {}
    for w in writes:
        r,c = wb.coordinates(w["cell"])
        requested[w["sheet"]][r].append(c)
        requested_writes[w['sheet'], w['cell']] = w
    issues = []
    for sheet in template["sheets"]:
        name = sheet["name"]
        if name not in requested:
            continue
        by_row = requested[name]
        rows = sorted(by_row)
        for cols in by_row.values():
            cols.sort()
        restrictions = [(area, True, None, None) for area in sheet.get("merged_ranges", [])]
        formula_cells = {}
        for cell in sheet["cells"]:
            if cell.get('formula_attributes', {}).get('t') == 'shared' and cell.get('formula_effective'):
                formula_cells[cell['address']] = cell
            area = cell.get("formula_attributes", {}).get("ref")
            if area:
                attributes = cell.get('formula_attributes', {})
                restrictions.append((area, False, attributes.get('t'), attributes.get('si')))
        for area, merged, formula_kind, group in restrictions:
            top, left, bottom, right = wb.bounds(area)
            for i in range(bisect_left(rows, top), bisect_right(rows, bottom)):
                row = rows[i]
                cols = by_row[row]
                for j in range(bisect_left(cols, left), bisect_right(cols, right)):
                    col = cols[j]
                    if merged and (row, col) == (top, left):
                        continue
                    loc = wb.address(row, col)
                    original = formula_cells.get(loc)
                    write = requested_writes.get((name, loc), {})
                    if not merged and formula_kind == 'array' and write.get('spill_anchor') == wb.address(top, left):
                        continue
                    if (not merged and formula_kind == 'shared' and original
                            and original['formula_attributes'].get('si') == group and write.get('kind') == 'formula'
                            and write.get('value') == original['formula']):
                        # The definition stays byte-for-byte equivalent; this
                        # write updates or removes only the verified cache.
                        continue
                    reason = ("Requested output is a non-anchor merged cell: " + name + "!" + wb.address(row,col)
                              if merged else "Requested output overlaps a shared or array formula range: " + area)
                    issues.append({"task_id": task_id, "category":"output_geometry", "reason":reason})
    return issues


def _check(condition, reason):
    if not condition:
        raise PlanError("Independent saved-workbook check failed: " + reason)


def _xml(node):
    return ET.tostring(node, method="c14n", exclusive=True, with_comments=True)


def _children(node, skip=()):
    return [_xml(child) for child in node if child.tag not in skip]


def _unique(nodes, key):
    result = {}
    for node in nodes:
        ident = key(node)
        _check(ident not in result, "Duplicate entry: " + str(ident))
        result[ident] = node
    return result


def _parts_by_sheet(items):
    result = defaultdict(dict)
    for item in items:
        sheet, cell = item["sheet"], item["cell"]
        _check(cell not in result[sheet], "Conflicting requests for " + sheet + "!" + cell)
        result[sheet][cell] = item
    return result


def _sheet_structure(before, after, writes, has_notes):
    ignore = {wb.tag("sheetData"), wb.tag("dimension")}
    if has_notes:
        ignore |= {wb.tag("hyperlinks"), wb.tag("legacyDrawing")}
    _check(before.attrib == after.attrib and _children(before, ignore) == _children(after, ignore),
           "Worksheet structure changed.")
    old_dim, new_dim = before.find(wb.tag("dimension")), after.find(wb.tag("dimension"))
    _check((old_dim is None) == (new_dim is None), "Worksheet dimension structure changed.")
    if old_dim is not None:
        top, left, bottom, right = wb.bounds(old_dim.get("ref"))
        for cell in writes:
            r, c = wb.coordinates(cell)
            top, left, bottom, right = min(top,r), min(left,c), max(bottom,r), max(right,c)
        _check(wb.bounds(new_dim.get("ref")) == (top, left, bottom, right), "Worksheet dimensions changed unexpectedly.")
    old_data, data = before.find(wb.tag("sheetData")), after.find(wb.tag("sheetData"))
    _check(old_data is not None and data is not None and old_data.attrib == data.attrib and
           _children(old_data, {wb.tag("row")}) == _children(data, {wb.tag("row")}), "Worksheet data structure changed.")
    old_rows = _unique(old_data.findall(wb.tag("row")), lambda n: int(n.get("r")))
    rows = _unique(data.findall(wb.tag("row")), lambda n: int(n.get("r")))
    _check(list(rows) == sorted(rows), "Worksheet row order changed.")
    writable = {wb.coordinates(c)[0] for c in writes}
    _check(old_rows.keys() <= rows.keys() and rows.keys() - old_rows.keys() <= writable,
           "Original rows disappeared or unrelated rows were added.")
    for r, node in rows.items():
        # spans is an optional OOXML performance hint. Excel commonly stores it
        # on otherwise unformatted rows, and inserting a new cell invalidates it.
        attrs = {k:v for k,v in node.attrib.items() if k != "spans"}
        old = old_rows.get(r)
        prior = {k:v for k,v in old.attrib.items() if k != "spans"} if old is not None else {"r":str(r)}
        _check(prior == attrs, "Original row formatting changed.")
        _check(_children(node, {wb.tag("c")}) == (_children(old, {wb.tag("c")}) if old is not None else []),
               "Original row extensions changed.")


def _sheet_values(name, before, after, writes, strings):
    old = _unique(before.iter(wb.tag("c")), lambda n:n.get("r"))
    cells = _unique(after.iter(wb.tag("c")), lambda n:n.get("r"))
    _check(old.keys() <= cells.keys() and cells.keys() - old.keys() <= writes.keys(), "Unexpected worksheet cells.")
    payload = {wb.tag(k) for k in ("v","f","is")}
    for loc, node in cells.items():
        _check(node.getparent().tag == wb.tag("row") and int(node.getparent().get("r")) == wb.coordinates(loc)[0],
               "Cell is stored on the wrong physical row.")
        prior = old.get(loc)
        if loc not in writes:
            _check(prior is not None and _xml(prior) == _xml(node), f"Unrequested cell change at {name}!{loc}.")
            continue
        attrs = {k:v for k,v in node.attrib.items() if k != "t"}
        old_attrs = {k:v for k,v in prior.attrib.items() if k != "t"} if prior is not None else {"r":loc}
        _check(attrs == old_attrs and _children(node, payload) == (_children(prior, payload) if prior is not None else []),
               f"Cell formatting or metadata changed at {name}!{loc}.")
    for loc, w in writes.items():
        node = cells.get(loc)
        actual = wb.read_cell(node, strings) if node is not None else {"formula":None,"value":None,"data_type":"n"}
        formula = w["kind"] == "formula"
        _check(actual["formula"] == (w["value"] if formula else None), f"Formula text differs at {name}!{loc}.")
        if node is not None:
            _check(all(len(node.findall(tag)) <= 1 for tag in payload), "Duplicate cell payload.")
            if loc in old and (orig := old[loc].find(wb.tag("f"))) is not None:
                saved = node.find(wb.tag("f"))
                expected_attrs = dict(orig.attrib)
                if w.get("spill_anchor") == loc:
                    expected_attrs.update({"t": "array", "ref": w["spill_range"]})
                _check(saved is not None and expected_attrs == saved.attrib and orig.text == saved.text,
                       f"Original formula definition changed at {name}!{loc}.")
        value = w.get("cached_value") if formula else w["value"]
        observed = actual["value"]
        if value is None:
            same = observed is None
        elif isinstance(value, bool):
            same = actual["data_type"] == "b" and observed is value
        elif w.get("value_type") in {"number","decimal"} or isinstance(value,(Decimal,int)):
            same = actual["data_type"] == "n" and observed is not None and Decimal(str(observed)) == Decimal(str(value))
        else:
            same = actual["data_type"] in {"s","str","inlineStr"} and observed == value
        _check(same, f"Saved value or cache differs at {name}!{loc}.")
    return cells


def _rels(package, part):
    if part not in package.namelist():
        return {}
    return _unique(wb.xml(package,part), lambda n:n.get("Id"))


def _internal(rel, part, suffix):
    _check(rel is not None and rel.get("Type") == wb.REL + "/" + suffix and rel.get("TargetMode") != "External",
           "Missing internal " + suffix + " relationship.")
    target = rel.get("Target", "")
    return target[1:] if target.startswith("/") else posixpath.normpath(posixpath.join(posixpath.dirname(part),target))


def _comment_text(comment):
    return wb.rich_text(comment.find(wb.tag("text")))


def _notes(original, saved, part, requested, targets):
    prior = wb.xml(original,part) if part in original.namelist() else ET.Element(wb.tag("comments"))
    tree = wb.xml(saved,part)
    parents = {wb.tag("authors"), wb.tag("commentList")}
    _check(tree.tag == wb.tag("comments") and tree.attrib == prior.attrib and
           _children(tree,parents) == _children(prior,parents), "Comments part structure changed.")
    authors = tree.findall("m:authors/m:author", {"m":wb.NS})
    before_authors = prior.findall("m:authors/m:author", {"m":wb.NS})
    _check([_xml(n) for n in authors[:len(before_authors)]] == [_xml(n) for n in before_authors]
           and [n.text for n in authors[len(before_authors):]] in ([], ["Get It Taxed"]), "Original note authors changed.")
    old = _unique(prior.iter(wb.tag("comment")), lambda n:n.get("ref"))
    comments = _unique(tree.iter(wb.tag("comment")), lambda n:n.get("ref"))
    _check(comments.keys() == old.keys() | requested.keys(), "Original notes disappeared or unrelated notes were added.")
    for cell, current in comments.items():
        previous = old.get(cell)
        if cell not in requested:
            _check(_xml(current) == _xml(previous), "Unrelated original comment changed.")
            continue
        addition = requested[cell]["text"] + ("\nEvidence: " + targets[cell] if cell in targets else "")
        if previous is None:
            author = int(current.get("authorId", "-1"))
            _check(0 <= author < len(authors) and authors[author].text == "Get It Taxed" and _comment_text(current) == addition,
                   "Missing expected note or author at " + cell)
            continue
        _check(current.attrib == previous.attrib and
               _children(current,{wb.tag("text")}) == _children(previous,{wb.tag("text")}), "Original comment metadata changed.")
        old_text = previous.find(wb.tag("text"))
        remaining = copy.deepcopy(current.find(wb.tag("text")))
        added = remaining.findall(wb.tag("r"))
        _check(bool(added) and wb.rich_text(added[-1]) == "\n\nGet It Taxed\n" + addition, "Saved note failed to append expected evidence at " + cell)
        remaining.remove(added[-1])
        # A plain t becomes a plain first rich-text run when another run is appended.
        if old_text.find(wb.tag("t")) is not None:
            wrapped = remaining.find(wb.tag("r"))
            if wrapped is not None and not wrapped.attrib and len(wrapped) == 1 and wrapped[0].tag == wb.tag("t"):
                pos = remaining.index(wrapped)
                remaining.insert(pos, wrapped[0])
                remaining.remove(wrapped)
        _check(_xml(old_text) == _xml(remaining), "Original rich comment text or formatting changed.")


def _note_location(shape):
    data = shape.find(f"{{{EXCEL}}}ClientData[@ObjectType='Note']")
    if data is not None:
        return wb.address(1+int(data.findtext(f"{{{EXCEL}}}Row")), 1+int(data.findtext(f"{{{EXCEL}}}Column")))
    return None


def _shapes(original, saved, part, requested, secondary):
    tree = wb.xml(saved,part)
    prior = wb.xml(original,part) if part in original.namelist() else ET.Element("xml")
    _check(tree.tag == prior.tag and tree.attrib == prior.attrib, "VML drawing identity changed.")
    old_elements = list(prior)
    _check(len(tree) >= len(old_elements), "Original VML drawing objects disappeared.")
    seen = set()
    for i, shape in enumerate(tree):
        cell = _note_location(shape) if shape.tag == f"{{{VML}}}shape" else None
        if cell:
            _check(cell not in seen, "Duplicate VML note shape.")
            seen.add(cell)
            if cell in secondary:
                _check(shape.get("href") == secondary[cell], "Missing clickable secondary evidence link at " + cell)
        if i < len(old_elements):
            old = old_elements[i]
            candidate = shape
            if cell in secondary and old.get("href") is None:
                candidate = copy.deepcopy(shape)
                candidate.attrib.pop("href", None)
            _check(_xml(candidate) == _xml(old), "Existing VML drawing or note shape changed.")
        elif cell:
            _check(cell in requested, "Unrequested VML note shape.")
        else:
            _check(shape.tag == f"{{{VML}}}shapetype" and shape.get("id") == "_x0000_t202"
                   or shape.tag == "{urn:schemas-microsoft-com:office:office}shapelayout", "Unexpected new VML object.")
    _check(requested.keys() <= seen, "Evidence note lacks a worksheet shape.")


def _navigation(original, saved, part, before, tree, cells, notes):
    rel_file = relpath(part)
    old, rels = _rels(original,rel_file), _rels(saved,rel_file)
    _check(old.keys() <= rels.keys() and all(_xml(node) == _xml(rels[k]) for k,node in old.items()),
           "Original worksheet relationships changed.")
    comment_ids = [k for k,n in rels.items() if n.get("Type") == wb.REL + "/comments"]
    _check(len(comment_ids) == 1, "Missing or ambiguous worksheet comments relationship.")
    legacy = tree.findall(wb.tag("legacyDrawing"))
    old_legacy = before.findall(wb.tag("legacyDrawing"))
    _check(len(legacy) == 1 and (not old_legacy or [_xml(n) for n in old_legacy] == [_xml(legacy[0])]),
           "Original or expected worksheet notes drawing is missing.")
    drawing_id = legacy[0].get(RID)
    comments = _internal(rels[comment_ids[0]], part, "comments")
    drawing = _internal(rels.get(drawing_id), part, "vmlDrawing")
    used = {comment_ids[0], drawing_id}
    targets = {cell:evidence_target(n["hyperlink"]) for cell,n in notes.items() if n.get("hyperlink") is not None}
    old_links = _unique(before.iter(wb.tag("hyperlink")), lambda n:n.get("ref"))
    links = _unique(tree.iter(wb.tag("hyperlink")), lambda n:n.get("ref"))
    _check(old_links.keys() <= links.keys() and all(_xml(node) == _xml(links[k]) for k,node in old_links.items()),
           "Original worksheet hyperlinks changed.")
    old_single = {ref.replace("$","") for ref in old_links if ":" not in ref}
    old_ranges = [wb.bounds(ref.replace("$","")) for ref in old_links if ":" in ref]
    direct, secondary = set(), {}
    for cell,target in targets.items():
        node = cells.get(cell)
        populated = node is not None and (node.findtext(wb.tag("v")) not in (None,"") or node.find(wb.tag("is")) is not None)
        r,c = wb.coordinates(cell)
        existing = cell in old_single or any(a<=r<=e and b<=c<=f for a,b,e,f in old_ranges)
        if not populated or existing:
            secondary[cell] = target
            continue
        link = links.get(cell)
        _check(link is not None and not link.get("location"), "Missing clickable evidence link at " + cell)
        ident = link.get(RID)
        rel = rels.get(ident)
        _check(rel is not None and rel.get("Type") == wb.REL + "/hyperlink" and rel.get("TargetMode") == "External"
               and rel.get("Target") == target, "Wrong evidence hyperlink target at " + cell)
        direct.add(cell)
        used.add(ident)
    _check(links.keys() - old_links.keys() == direct, "Unexpected worksheet hyperlinks.")
    _check(rels.keys() - old.keys() <= used, "Unrequested worksheet relationship.")
    _notes(original,saved,comments,notes,targets)
    _shapes(original,saved,drawing,notes,secondary)
    return {rel_file,comments,drawing}, {comments:"application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml",
                                        drawing:"application/vnd.openxmlformats-officedocument.vmlDrawing"}


def _content_types(original, saved, permitted):
    name = "[Content_Types].xml"
    before, after = wb.xml(original,name), wb.xml(saved,name)
    key = lambda n:(n.tag,n.get("PartName") or n.get("Extension"))
    old = _unique(before,key)
    current = _unique(after,key)
    _check(before.tag == after.tag and before.attrib == after.attrib and old.keys() <= current.keys() and
           all(_xml(current[k]) == _xml(v) for k,v in old.items()), "Original content types changed.")
    for k in current.keys()-old.keys():
        node = current[k]
        part = node.get("PartName","").removeprefix("/")
        _check(node.tag == f"{{{CONTENT}}}Override" and part in permitted and node.get("ContentType") == permitted[part],
               "Unrequested package content type.")
    defaults = {n.get("Extension"):n.get("ContentType") for n in current.values() if n.tag == f"{{{CONTENT}}}Default"}
    for part, mime in permitted.items():
        node = current.get((f"{{{CONTENT}}}Override", "/" + part))
        actual = node.get("ContentType") if node is not None else defaults.get(part.rsplit(".",1)[-1])
        _check(actual == mime, "Missing content type for note or drawing.")


def verify_saved_report(template_path, report_path, writes, annotations):
    """Compare saved values, native hyperlink targets, notes and original OOXML against the template."""
    expected, notes = _parts_by_sheet(writes), _parts_by_sheet(annotations)
    requested = expected.keys() | notes.keys()
    number_format_checks = []
    with zipfile.ZipFile(template_path) as original, zipfile.ZipFile(report_path) as saved:
        _check(saved.testzip() is None, "Corrupt ZIP member.")
        _, _, before_layout = wb.package_layout(original)
        _, links, layout = wb.package_layout(saved)
        formats = wb.NumberFormatCatalog(saved, links, wb.xml)
        _check(before_layout == layout, "Worksheet order, name, visibility or part changed.")
        sheets = {name:part for name,_,kind,part in layout if kind == "worksheet"}
        _check(requested <= sheets.keys(), "A requested worksheet is absent.")
        strings = wb.shared_strings(saved, links)
        changed, mime = set(), {}
        for name in sorted(requested):
            part = sheets[name]
            before, after = wb.xml(original,part), wb.xml(saved,part)
            changed.add(part)
            _sheet_structure(before, after, expected[name], bool(notes[name]))
            cells = _sheet_values(name, before, after, expected[name], strings)
            formatter = wb.WorksheetNumberFormats(after, formats)
            old_cells = {node.get("r"): node for node in before.iter(wb.tag("c"))}
            for loc, write in expected[name].items():
                old = old_cells.get(loc)
                formula = old.find(wb.tag("f")) if old is not None else None
                original_formula = "=" + (formula.text or "") if formula is not None else None
                node = cells.get(loc)
                actual = wb.read_cell(node, strings) if node is not None else {"value": None}
                saved_write = {**write, "cached_value" if write["kind"] == "formula" else "value": actual["value"]}
                # OOXML numeric literals are read as strings. Keep the saved
                # cell type even for integer/Decimal writes with no type tag.
                if actual.get("data_type") == "n" and actual["value"] is not None:
                    saved_write["value_type"] = "decimal"
                issue, observation = wb.check_write_format(saved_write, formatter.fields(loc),
                                                          original_formula=original_formula, overrides=formatter.overrides)
                _check(issue is None, f"Number format or percentage unit at {name}!{loc}: " + (issue["reason"] if issue else ""))
                if observation:
                    number_format_checks.append(observation)
            if notes[name]:
                parts, types = _navigation(original,saved,part,before,after,cells,notes[name])
                changed.update(parts)
                mime.update(types)
        if mime:
            _content_types(original,saved,mime)
            changed.add("[Content_Types].xml")
        old, new = set(original.namelist()), set(saved.namelist())
        _check(old <= new and new-old <= changed, "Original parts disappeared or unrelated parts were added.")
        for part in old - changed:
            _check(original.read(part) == saved.read(part), "Unrequested package part changed: " + part)
    return {"writes":len(writes), "annotations":len(annotations), "original_parts_preserved":True,
            **({"number_format_checks": number_format_checks} if number_format_checks else {})}
