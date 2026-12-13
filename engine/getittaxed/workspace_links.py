"""Rebind explicitly selected numeric Excel references in a new local master.

Excel may store a link by its 1-based position. Never open its relationship
target. The person selects the snapshot independently and approves the exact
formulas, tab names, data population and file digests.
"""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import os
from pathlib import Path
import re
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from lxml import etree as ET

from .paths import within_protected_path
from . import workbooks as wb
from .audit_memory import checked_path
from .config import atomic_json
from .contracts import fingerprint

_PACKAGE = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_TYPE = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_RID = "{" + wb.REL + "}id"
_CELL = r"\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}"
_AREA = re.compile(_CELL + "(?::" + _CELL + ")?")
_NUM = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?")
_BOOK = "xl/workbook.xml"
_LINKS = "xl/_rels/workbook.xml.rels"


def _dump(tree):
    return ET.tostring(tree, encoding="utf-8", xml_declaration=True, standalone=True)


def _trim_links(package, book, rels, types, links):
    refs = book.find(wb.tag("externalReferences"))
    ids = {key: name for key, (kind, name) in links.items() if kind == "externalLink"}
    external = {name for name in package.namelist() if name.lower().startswith("xl/externallinks/")}
    if not ids and refs is None and not external:
        return set()
    if refs is None or len(refs) != 1 or len(ids) != 1 or refs[0].get(_RID) not in ids:
        raise ValueError("Select a master with only one external workbook at a time.")
    rid, part = next(iter(ids.items()))
    if not re.fullmatch(r"xl/externalLinks/externalLink\d+\.xml", part):
        raise ValueError("Unrecognized workbook relationship.")
    if not external <= {part, "xl/externalLinks/_rels/" + Path(part).name + ".rels"} or part not in external:
        raise ValueError("The external workbook parts are ambiguous.")
    if wb.xml(package, part).find(wb.tag("externalBook")) is None:
        raise ValueError("Only ordinary external workbook references are supported.")
    book.remove(refs)
    for node in list(rels):
        if node.get("Id") == rid:
            rels.remove(node)
    for node in list(types):
        if node.get("PartName") == "/" + part:
            types.remove(node)
    return external


def _prepare(path, snapshot, source, digest):
    tab_maps, fields, imported, edits = {}, {}, defaultdict(dict), []
    for tab in source["sheets"]:
        key = tab["name"].casefold()
        if key in tab_maps or tab.get("computation_features"):
            raise ValueError("Snapshot sheets must be unambiguous and free of derived table caches.")
        tab_maps[key] = tab["name"]
        fields[key] = {c["address"]: c for c in tab["cells"]}
        if len(fields[key]) != len(tab["cells"]):
            raise ValueError("Repeated snapshot cell address.")
    aliases, changed = {}, {}
    visits = 0
    with ZipFile(path) as package:
        book, links, layout = wb.package_layout(package)
        rels = wb.xml(package, _LINKS)
        types = wb.xml(package, "[Content_Types].xml")
        removed = _trim_links(package, book, rels, types, links)
        if any("[" in (n.text or "") and "]" in (n.text or "") for n in book.iter(wb.tag("definedName"))):
            raise ValueError("Resolve external names before creating a snapshot revision.")
        occupied = {name.casefold() for name, *_ in layout}
        for name, _, kind, part in layout:
            if kind != "worksheet":
                raise ValueError("The linked master must consist of worksheets.")
            tree = wb.xml(package, part)
            dirty = False
            for node in tree.iter():
                if ET.QName(node).localname in {"formula", "formula1", "formula2"} and "[" in (node.text or ""):
                    raise ValueError("External validations and formatting formulas need separate review.")
            for cell in tree.iter(wb.tag("c")):
                f = cell.find(wb.tag("f"))
                if f is None or "[" not in (f.text or ""):
                    continue
                old = "=" + f.text
                tokens = wb.Tokenizer(old)
                revised = False
                for token in tokens.items:
                    if token.type != "OPERAND" or token.subtype != "RANGE" or "[" not in token.value:
                        continue
                    label, _, area = token.value.rpartition("!")
                    if not label and not token.value.startswith("["):
                        continue
                    if label.startswith("'") and label.endswith("'"):
                        label = label[1:-1].replace("''", "'")
                    m = re.fullmatch(r"\[([^\[\]/\\:]+)\]([^\[\]]+)", label)
                    if (not m or not _AREA.fullmatch(area) or f.attrib or
                            m[1].casefold() != ("1" if removed else snapshot.name.casefold())):
                        raise ValueError("Use direct A1 references to the selected snapshot. Paths, shared formulas and unselected workbooks are excluded.")
                    key = m[2].casefold()
                    if key not in tab_maps:
                        raise ValueError("A referenced worksheet is missing from this snapshot.")
                    alias = aliases.setdefault(key, "Input_" + digest[:10] + "_" + str(len(aliases) + 1))
                    if alias.casefold() in occupied:
                        raise ValueError("A generated input tab conflicts with an existing worksheet.")
                    r1, c1, r2, c2 = wb.bounds(area.replace("$", "").upper())
                    visits += (r2-r1+1)*(c2-c1+1)
                    if visits > 100000:
                        raise ValueError("More than 100,000 snapshot cell references require separate review.")
                    for r in range(r1, r2+1):
                        for c in range(c1, c2+1):
                            address = wb.address(r, c)
                            value = fields[key].get(address, {})
                            raw = value.get("value")
                            if (value.get("kind") != "value" or value.get("data_type") != "n" or
                                    not isinstance(raw, str) or not _NUM.fullmatch(raw) or
                                    not Decimal(raw).is_finite() or abs(Decimal(raw).adjusted()) > 307):
                                raise ValueError(f"{tab_maps[key]}!{address} needs a literal numeric source value. Caches and blanks are excluded.")
                            imported[key][address] = raw
                    token.value = "'" + alias + "'!" + area
                    revised = True
                if revised:
                    new = tokens.render()
                    if len(new) > 8192:
                        raise ValueError("A revised formula exceeds the Excel formula limit.")
                    edits.append({"sheet": name, "cell": cell.get("r"), "before": old, "after": new})
                    f.text = new[1:]
                    cell.attrib.pop("t", None)
                    for value in cell.findall(wb.tag("v")):
                        cell.remove(value)
                    dirty = True
            if dirty:
                changed[part] = _dump(tree)
        if not edits:
            raise ValueError("No direct workbook references were resolved.")
        sheets = book.find(wb.tag("sheets"))
        top = max(int(s.get("sheetId")) for s in sheets)
        for i, (key, alias) in enumerate(aliases.items(), 1):
            part, rid = "xl/worksheets/" + alias + ".xml", "rId" + alias
            if part in package.namelist() or any(n.get("Id") == rid for n in rels):
                raise ValueError("Snapshot part already exists.")
            ET.SubElement(sheets, wb.tag("sheet"), {"name": alias, "sheetId": str(top+i), _RID: rid})
            ET.SubElement(rels, _PACKAGE+"Relationship", Id=rid, Type=wb.REL+"/worksheet", Target=part[3:])
            ET.SubElement(types, _TYPE+"Override", PartName="/"+part,
                          ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
            tab = ET.Element(wb.tag("worksheet"), nsmap={None: wb.NS})
            grid = ET.SubElement(tab, wb.tag("sheetData"))
            row = None
            for address in sorted(imported[key], key=wb.coordinates):
                row_no = str(wb.coordinates(address)[0])
                if row is None or row.get("r") != row_no:
                    row = ET.SubElement(grid, wb.tag("row"), r=row_no)
                ET.SubElement(ET.SubElement(row, wb.tag("c"), r=address, t="n"), wb.tag("v")).text = imported[key][address]
            changed[part] = _dump(tab)
        calc = book.find(wb.tag("calcPr"))
        if calc is not None:
            calc.set("fullCalcOnLoad", "1")
        changed.update({_BOOK: _dump(book), _LINKS: _dump(rels), "[Content_Types].xml": _dump(types)})
    inputs = [{"sheet": tab_maps[k], "alias": alias, "cells": imported[k]} for k, alias in aliases.items()]
    return edits, inputs, changed, removed


def bind_snapshot(app, params):
    master, source = (checked_path(params[k]) for k in ("template_path", "source"))
    if master == source or any(p.suffix.lower() != ".xlsx" or within_protected_path(p, app.data_dir) for p in (master, source)):
        raise ValueError("Choose two separate local XLSX files outside private application state.")
    original, snapshot = wb.inspect_template(master), wb.inspect_template(source)
    if original["metadata"]["date_system"] != snapshot["metadata"]["date_system"]:
        raise ValueError("The two Excel calendar systems differ.")
    blocked = [u for u in original["metadata"].get("unsupported", []) if u["feature"] not in
               {"external_data_definition", "external_or_unknown_reference"}]
    if blocked:
        raise ValueError("Some master components cannot be rebound safely.")
    edits, inputs, changes, removed = _prepare(master, source, snapshot, snapshot["sha256"])
    namespace = fingerprint(app.memory._namespace())
    binding = {"namespace": namespace, "master_sha256": original["sha256"],
               "snapshot_sha256": snapshot["sha256"], "snapshot_name": source.name,
               "formulas": edits, "inputs": inputs}
    review = fingerprint(binding)
    reply = {"review_sha256": review, "snapshot_sha256": snapshot["sha256"],
             "summary": f"{len(edits)} formulas, {sum(len(s['cells']) for s in inputs)} numeric inputs. "
                        "A new master will use copied inputs. The original workbook stays intact.",
             "edits": edits, "inputs": inputs}
    if params.get("confirmed") is not True:
        return reply
    if params.get("review_sha256") != review:
        raise ValueError("Snapshot, master or user changed. Preview the references again.")
    target = checked_path(params["export_path"], must_exist=False)
    if target.exists() or target.suffix.lower() != ".xlsx" or within_protected_path(target, app.data_dir):
        raise ValueError("Select a new XLSX file outside private application state.")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staged = Path(temp) / "master.xlsx"
        with ZipFile(master) as before, ZipFile(staged, "x", ZIP_DEFLATED) as after:
            for part in before.namelist():
                if part not in removed and part not in changes:
                    after.writestr(part, before.read(part))
            for part, raw in changes.items():
                after.writestr(part, raw)
        reopened = wb.inspect_template(staged)
        cells = {(s["name"], c["address"]): c for s in reopened["sheets"] for c in s["cells"]}
        if (reopened["metadata"]["unsupported"] or
                any(cells[e["sheet"], e["cell"]]["formula"] != e["after"] or
                    cells[e["sheet"], e["cell"]].get("unresolved_references") for e in edits) or
                any(cells[tab["alias"], a]["value"] != v for tab in inputs for a, v in tab["cells"].items())):
            raise ValueError("Saved references and copied values could not be verified.")
        if (wb.digest_file(master) != original["sha256"] or wb.digest_file(source) != snapshot["sha256"]
                or fingerprint(app.memory._namespace()) != namespace):
            raise ValueError("Inputs changed during verification.")
        receipt = {**binding, "review_sha256": review, "revision_sha256": reopened["sha256"],
                   "approved_at": datetime.now(timezone.utc).isoformat()}
        atomic_json(app.data_dir / "workspace" / namespace / "snapshots" / (fingerprint(receipt)+".json"), receipt)
        os.link(staged, target)
    return {**reply, "sha256": reopened["sha256"], "export_path": str(target)}
