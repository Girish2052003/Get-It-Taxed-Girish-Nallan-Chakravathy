"""Read and patch OOXML worksheets without reserializing unrelated package parts."""

import hashlib
import os
import posixpath
import re
import shutil
import tempfile
import zipfile
from bisect import bisect_right
from decimal import Decimal
from pathlib import Path

from lxml import etree as ET
from openpyxl.formula.tokenizer import Tokenizer, TokenizerError
from openpyxl.utils.cell import column_index_from_string, get_column_letter
from .workbook_references import resolve_formula_reference
from .number_formats import NumberFormatCatalog, WorksheetNumberFormats, SnapshotNumberFormats, check_write_format
from .ooxml_text import decode_xstring, encode_xstring

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CELL = re.compile(r"^([A-Z]{1,3})([1-9][0-9]{0,6})$")


def tag(name):
    return "{%s}%s" % (NS, name)


def coordinates(address):
    match = CELL.fullmatch(address) if isinstance(address, str) else None
    if not match:
        raise ValueError(f"Invalid cell address {address!r}")
    row, col = int(match[2]), column_index_from_string(match[1])
    if row > 1048576 or col > 16384:
        raise ValueError(f"Cell outside Excel grid {address!r}")
    return row, col


def address(row, col):
    if not 1 <= row <= 1048576 or not 1 <= col <= 16384:
        raise ValueError("Output extends past worksheet grid")
    return f"{get_column_letter(col)}{row}"


def digest_file(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def xml(package, name):
    parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    return ET.fromstring(package.read(name), parser)


def relationships(package, parent):
    folder, base = posixpath.split(parent)
    relpath = posixpath.join(folder, "_rels", base + ".rels")
    links = {}
    for link in xml(package, relpath):
        if link.get("TargetMode") == "External":
            continue
        target = link.get("Target", "")
        part = (
            target.lstrip("/")
            if target.startswith("/")
            else posixpath.normpath(posixpath.join(folder, target))
        )
        if part.startswith("../"):
            raise ValueError("Invalid package relationship")
        links[link.get("Id")] = (link.get("Type", "").rsplit("/", 1)[-1], part)
    return links


def package_layout(package):
    if len(set(package.namelist())) != len(package.infolist()):
        raise ValueError("Ambiguous duplicate OOXML package parts")
    workbook = next(
        (p for t, p in relationships(package, "").values() if t == "officeDocument"),
        None,
    )
    if not workbook:
        raise ValueError("OOXML workbook part missing")
    root = xml(package, workbook)
    if root.tag != tag("workbook"):
        raise ValueError("Unsupported OOXML workbook namespace")
    links = relationships(package, workbook)
    sheets = []
    for node in root.findall("m:sheets/m:sheet", {"m": NS}):
        kind, part = links[node.get("{%s}id" % REL)]
        sheets.append((node.get("name"), node.get("state", "visible"), kind, part))
    return root, links, sheets


_TEXT = tag("t")
_INLINE = tag("is")


def rich_text(node):
    if node is None:
        return ""
    # Plain inline and shared strings need no rich-run XPath traversal.
    if len(node) == 1 and node[0].tag == _TEXT:
        return decode_xstring(node[0].text or "")
    return "".join(
        decode_xstring(t.text or "") for t in node.xpath("./m:t|./m:r/m:t", namespaces={"m": NS})
    )


def shared_strings(package, links):
    part = next((p for t, p in links.values() if t == "sharedStrings"), None)
    return (
        [rich_text(si) for si in xml(package, part).findall(tag("si"))] if part else []
    )


def decode_cell_value(cell, strings, kind, value):
    """Decode a stored OOXML value after the caller checks formula ownership."""
    if kind == "inlineStr":
        value = rich_text(cell.find(_INLINE))
    elif kind == "s" and value is not None:
        index = int(value)
        if index < 0 or index >= len(strings):
            raise ValueError("Invalid shared string index")
        value = strings[index]
    elif kind == "str" and value is not None:
        value = decode_xstring(value)
    elif kind == "b" and value is not None:
        if value not in ("0", "1"):
            raise ValueError("Invalid workbook Boolean")
        value = value == "1"
    return value


def read_cell(cell, strings):
    kind = cell.get("t", "n")
    value = decode_cell_value(cell, strings, kind, cell.findtext(tag("v")))
    formula = cell.find(tag("f"))
    return {
        "address": cell.get("r"),
        "value": value,
        "formula": None if formula is None else "=" + (formula.text or ""),
        "style": int(cell.get("s", "0")),
        "data_type": kind,
        "kind": "formula"
        if formula is not None
        else "value"
        if value is not None
        else "blank",
    }


def formula_refs(formula, sheet, snapshot=None, cell=None):
    try:
        from .formula_arrays import normalize
        tokens = Tokenizer(normalize(formula)).items
    except (TokenizerError, IndexError, ValueError):
        return [], [formula]
    refs, unknown = [], []
    for token in tokens:
        if token.type != "OPERAND" or token.subtype != "RANGE":
            continue
        target = token.value
        if snapshot is not None:
            try:
                resolved = resolve_formula_reference(snapshot, target, sheet, cell)
                if 'range' in resolved:
                    refs.append({'sheet': resolved['sheet'], 'range': resolved['range']})
            except ValueError:
                unknown.append(target)
            continue
        name, sep, area = target.rpartition("!")
        name = name.strip("'").replace("''", "'") if sep else sheet
        area = area.replace("$", "").upper()
        try:
            bounds(area)
        except ValueError:
            unknown.append(target)
        else:
            refs.append({"sheet": name, "range": area})
    return refs, unknown


def bounds(area):
    parts = area.split(":")
    if len(parts) > 2:
        raise ValueError("Invalid cell range")
    r1, c1 = coordinates(parts[0])
    r2, c2 = coordinates(parts[-1])
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def uninterpreted_parts(package):
    """List instruction-bearing package content outside the supported cell model.

    Keeping bytes intact does not establish that their requirements were understood.
    These specific feature families therefore prevent a clean audit verdict; normal
    style, font, theme, print-layout and document bookkeeping parts are not flagged.
    """
    features, related = [], {}
    types = {
        "comments": "cell_comments", "threadedComment": "threaded_comments",
        "threadedComments": "threaded_comments", "drawing": "drawing_or_textbox",
        "vmlDrawing": "drawing_or_textbox", "chart": "chart_content", "chartEx": "chart_content",
        "customXml": "custom_xml", "custom-properties": "custom_document_properties",
        "oleObject": "embedded_object", "package": "embedded_object",
        "control": "interactive_control", "ctrlProp": "interactive_control",
        "vbaProject": "workbook_macro", "externalLink": "external_data_definition",
        "connections": "external_data_definition", "queryTable": "external_data_definition",
        "pivotTable": "pivot_table", "pivotCacheDefinition": "pivot_cache",
        "pivotCacheRecords": "pivot_cache", "webextension": "web_addin",
        "webextensiontaskpanes": "web_addin",
    }
    # Relationship types carry meaning even if an OOXML producer uses unfamiliar
    # part filenames. The path checks below also expose retained orphan features.
    for relation_part in package.namelist():
        if not relation_part.endswith(".rels"):
            continue
        folder = posixpath.dirname(posixpath.dirname(relation_part))
        for link in xml(package, relation_part):
            feature = types.get(link.get("Type", "").rsplit("/", 1)[-1])
            if not feature or link.get("TargetMode") == "External":
                continue
            target = link.get("Target", "")
            resolved = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
            related[resolved] = feature
    for part in package.namelist():
        path = part.casefold()
        if "/_rels/" in path or path.endswith("/"):
            continue
        feature = related.get(part)
        if feature:
            pass
        elif path.startswith("customxml/"):
            feature = "custom_xml"
        elif path == "docprops/custom.xml":
            feature = "custom_document_properties"
        elif path.startswith("xl/threadedcomments/"):
            feature = "threaded_comments"
        elif path.startswith("xl/comments/") or re.fullmatch(r"xl/comments[0-9]+\.xml", path):
            feature = "cell_comments"
        elif path.startswith("xl/drawings/"):
            feature = "drawing_or_textbox"
        elif path.startswith("xl/charts/"):
            feature = "chart_content"
        elif path.startswith("xl/embeddings/"):
            feature = "embedded_object"
        elif path.startswith("xl/activex/") or path.startswith("xl/ctrlprops/"):
            feature = "interactive_control"
        elif path.endswith("/vbaproject.bin"):
            feature = "workbook_macro"
        elif path.startswith("xl/externallinks/") or path.startswith("xl/querytables/") or path == "xl/connections.xml":
            feature = "external_data_definition"
        elif path.startswith("xl/pivottables/"):
            feature = "pivot_table"
        elif path.startswith("xl/pivotcache/"):
            feature = "pivot_cache"
        elif path.startswith("xl/webextensions/"):
            feature = "web_addin"
        if feature:
            with package.open(part) as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
            features.append({"feature": feature, "part": part, "sha256": sha, "handling": "preserved_not_executed",
                             "reason": "Preserved package content is not interpreted as audit requirements by the current cell planner."})
    return features


def inline_list_validation(node):
    """Recognize a literal dropdown without additional natural-language rules."""
    if node.tag != tag("dataValidation") or node.get("type") != "list":
        return None
    formulas = node.findall(tag("formula1"))
    if len(formulas) != 1 or len(node) != 1 or formulas[0].attrib:
        return None
    raw = formulas[0].text or ""
    literal = raw.strip()
    if literal.startswith("="):
        literal = literal[1:].strip()
    match = re.fullmatch(r'"((?:[^"]|"")*)"', literal)
    if not match:
        return None
    ranges = node.get("sqref", "").replace("$", "").upper().split()
    try:
        if not ranges:
            return None
        for area in ranges:
            bounds(area)
    except ValueError:
        return None
    if node.get("allowBlank", "0") not in {"0", "1", "false", "true"}:
        return None
    return {"type": "list", "kind": "inline_list", "ranges": ranges,
            "allowed_values": match[1].replace('""', '"').split(","),
            "allow_blank": node.get("allowBlank", "0") in {"1", "true"},
            "formula1": raw, "attributes": dict(node.attrib)}


def inspect_template(path):
    from .workbook_instructions import related_instructions

    path = Path(path).resolve()
    understood = set()
    sheets, refs, unsupported = [], [], []
    with zipfile.ZipFile(path) as package:
        root, links, layout = package_layout(package)
        number_formats = NumberFormatCatalog(package, links, xml)
        sheet_formats = {}
        strings = shared_strings(package, links)
        names_data = [{"name": n.get("name"), "text": n.text, "local_sheet_id": n.get("localSheetId")}
                      for n in root.iter(tag("definedName"))]
        tables_data = []
        unsupported.extend(uninterpreted_parts(package))
        for name, state, kind, part in layout:
            sheet = {
                "name": name,
                "state": state,
                "part_type": kind,
                "cells": [],
                "merged_ranges": [],
                "dimensions": None,
                "referenced_ranges": [],
                "formatted_ranges": [],
                "data_validations": [],
                "instructions": [],
            }
            sheets.append(sheet)
            if kind != "worksheet":
                unsupported.append({"sheet": name, "feature": kind})
                continue
            tree = xml(package, part)
            sheet_formats[name] = WorksheetNumberFormats(tree, number_formats)
            sheet["number_format_defaults"] = sheet_formats[name].snapshot()
            sheet["number_format_overrides"] = sheet_formats[name].overrides
            understood.update(related_instructions(package, part, sheet))
            table_parts = []
            for table_kind, table_part in relationships(package, part).values() if posixpath.join(posixpath.dirname(part), '_rels', posixpath.basename(part) + '.rels') in package.namelist() else []:
                if table_kind != 'table':
                    continue
                table_node = xml(package, table_part)
                table_parts.append((table_part, table_node))
                columns = [c.get('name') for c in table_node.findall('m:tableColumns/m:tableColumn', {'m': NS})]
                table_area = table_node.get('ref', '')
                top, left, bottom, right = bounds(table_area)
                headers, totals = int(table_node.get('headerRowCount', '1')), int(table_node.get('totalsRowCount', '0'))
                if (headers not in {0, 1} or totals not in {0, 1} or len(columns) != right-left+1
                        or any(not c for c in columns) or len({c.casefold() for c in columns}) != len(columns)):
                    raise ValueError('Table definition has inconsistent column or row geometry')
                tables_data.append({'name': table_node.get('name') or table_node.get('displayName'),
                                    'display_name': table_node.get('displayName') or table_node.get('name'),
                                    'sheet': name, 'range': table_area, 'columns': columns,
                                    'header_rows': headers, 'total_rows': totals, 'part': table_part})
            from .workbook_features import inspect_computations
            computations, _ = inspect_computations(package, part, table_parts)
            if computations:
                sheet["computation_features"] = computations
                unsupported.extend({**feature, "sheet": name, "sha256": feature["declaration_sha256"]}
                                   for feature in computations)

            def record(kind, text, area=None):
                if not text or not text.strip():
                    return
                item = {"kind": kind, "text": text, "part": part}
                if area:
                    try:
                        r1, c1, _, _ = bounds(area.split()[0].replace("$", "").upper())
                    except ValueError:
                        pass
                    else:
                        item.update(cell=address(r1, c1), range=area)
                sheet["instructions"].append(item)

            for node in tree.iter():
                local = ET.QName(node).localname if isinstance(node.tag, str) else ""
                feature = None
                if local == "headerFooter" and any(text.strip() for text in node.itertext()):
                    for field in node:
                        record("header_footer", "".join(field.itertext()))
                elif local == "dataValidation":
                    for kind, attr in (("validation_prompt", "prompt"), ("validation_error", "error")):
                        record(kind, "\n".join(t for t in (node.get(attr + "Title"), node.get(attr)) if t), node.get("sqref"))
                    supported = inline_list_validation(node)
                    if supported is not None:
                        sheet["data_validations"].append(supported)
                    elif (node.get("type") not in (None, "none")
                          or any(text.strip() for text in node.itertext())):
                        feature = "validation_instructions_or_constraints"
                elif local == "hyperlink" and node.get("tooltip"):
                    record("hyperlink_tooltip", node.get("tooltip"), node.get("ref"))
                if feature:
                    unsupported.append({"sheet": name, "feature": feature, "part": part,
                                        "location": node.get("sqref") or node.get("ref") or local,
                                        "sha256": hashlib.sha256(ET.tostring(node)).hexdigest(),
                                        "reason": "This non-cell instruction or constraint is preserved but not interpreted by the current cell planner."})
            for instruction in sheet["instructions"]:
                if not instruction.get("cell"):
                    unsupported.append({"sheet": name, "feature": "unanchored_instruction",
                                        "part": instruction["part"], "location": instruction["kind"],
                                        "sha256": hashlib.sha256(instruction["text"].encode()).hexdigest(),
                                        "reason": "The text is extracted, but no worksheet cell anchor is available for an audit citation."})
            dim = tree.find(tag("dimension"))
            sheet["dimensions"] = dim.get("ref") if dim is not None else None
            sheet["merged_ranges"] = [m.get("ref") for m in tree.iter(tag("mergeCell"))]
            for col in tree.iter(tag("col")):
                if col.get("style"):
                    sheet["formatted_ranges"].append(
                        {
                            "columns": [int(col.get("min")), int(col.get("max"))],
                            "style": int(col.get("style")),
                            **number_formats.fields(int(col.get("style")), "column"),
                        }
                    )
            for row in tree.iter(tag("row")):
                if row.get("s"):
                    sheet["formatted_ranges"].append(
                        {"row": int(row.get("r")), "style": int(row.get("s")),
                         "custom_format": row.get("customFormat", "0") in ("1", "true"),
                         **number_formats.fields(int(row.get("s")), "row")}
                    )
                for node in row.findall(tag("c")):
                    cell = read_cell(node, strings)
                    coordinates(cell["address"])
                    sheet["cells"].append(cell)
                    if cell["formula"]:
                        references, unknown = formula_refs(cell["formula"], name)
                        refs.extend(references)
                        cell["references"] = references
                        fnode = node.find(tag("f"))
                        if fnode.attrib:
                            cell["formula_attributes"] = dict(fnode.attrib)
                        if unknown:
                            cell["unresolved_references"] = unknown
            for merged in sheet["merged_ranges"]:
                bounds(merged)
        # Names can refer forward to worksheets or tables later in the package.
        # Resolve only after all definitions are inventoried.
        from .workbook_references import expand_shared_formulas
        reference_model = {'sheets': sheets, 'metadata': {'defined_names': names_data, 'tables': tables_data}}
        refs = []
        for sheet in sheets:
            expand_shared_formulas(sheet)
            for cell in sheet['cells']:
                if cell.get('formula'):
                    references, unknown = formula_refs(cell.get('formula_effective', cell['formula']), sheet['name'], reference_model, cell['address'])
                    cell['references'] = references
                    cell.pop('unresolved_references', None)
                    if unknown:
                        cell['unresolved_references'] = unknown
                    refs.extend(references)
        names = {s["name"].casefold(): s for s in sheets}
        known = {s["name"]: {c["address"] for c in s["cells"]} for s in sheets}
        for ref in refs:
            dest = names.get(ref["sheet"].casefold())
            if not dest:
                unsupported.append({"feature": "external_or_unknown_reference", **ref})
                continue
            area = ref["range"]
            if ":" in area:
                if area not in dest["referenced_ranges"]:
                    dest["referenced_ranges"].append(area)
            elif area not in known[dest["name"]]:
                dest["cells"].append(
                    {
                        "address": area,
                        "value": None,
                        "formula": None,
                        "style": 0,
                        "kind": "blank",
                        "referenced": True,
                    }
                )
                known[dest["name"]].add(area)
        # Represent ordinary ranges as cells as well. Keep massive worksheet ranges symbolic.
        for sh in sheets:
            already = known[sh["name"]]
            remaining = 100_000
            sh["symbolic_ranges"] = []
            for category, areas in [
                ("merged", sh["merged_ranges"]),
                ("referenced", sh["referenced_ranges"]),
            ]:
                for area in areas:
                    r1, c1, r2, c2 = bounds(area)
                    size = (r2 - r1 + 1) * (c2 - c1 + 1)
                    if size > remaining:
                        sh["symbolic_ranges"].append(
                            {"range": area, "category": category}
                        )
                        continue
                    remaining -= size
                    for r in range(r1, r2 + 1):
                        for c in range(c1, c2 + 1):
                            loc = address(r, c)
                            if loc not in already:
                                sh["cells"].append(
                                    {
                                        "address": loc,
                                        "value": None,
                                        "formula": None,
                                        "style": 0,
                                        "kind": "blank",
                                        category: True,
                                    }
                                )
                                already.add(loc)
        for sheet in sheets:
            if sheet["name"] in sheet_formats:
                for cell in sheet["cells"]:
                    cell.update(sheet_formats[sheet["name"]].fields(cell["address"]))
        for defined in names_data:
            if not (defined["name"] or "").startswith("_xlnm."):
                try:
                    local = int(defined['local_sheet_id']) if defined['local_sheet_id'] is not None else 0
                    resolve_formula_reference(reference_model, defined['name'], sheets[local]['name'])
                except (ValueError, IndexError, TypeError) as exc:
                    unsupported.append({"feature": "defined_name_semantics", "name": defined["name"],
                                        "local_sheet_id": defined["local_sheet_id"], "reason": str(exc)})
    # Keep declared range evidence in computation_features. Only template
    # arrays recognized by our evaluator can proceed to task verification.
    from .formula_arrays import declared
    checked_arrays = {(s["name"], c["address"], declared(c)) for s in sheets for c in s["cells"]
                      if c.get("formula_attributes", {}).get("t") == "array" and declared(c)}
    unsupported = [f for f in unsupported if f.get("feature") != "array_formula" or
                   (f.get("sheet"), f.get("anchor"), f.get("range")) not in checked_arrays]
    props = root.find(tag("workbookPr"))
    epoch = "1904" if props is not None and props.get("date1904") in ("1", "true") else "1900"
    return {
        "path": str(path),
        "sha256": digest_file(path),
        "sheets": sheets,
        "metadata": {"unsupported": [f for f in unsupported if f.get("part") not in understood or f.get("feature") == "unanchored_instruction"],
                     "defined_names": names_data, "tables": tables_data, "date_system": epoch,
                     "number_formats": number_formats.snapshot()},
    }


def diff_templates(before, after):
    def mapping(inv):
        return {(s["name"], c["address"]): c for s in inv["sheets"] for c in s["cells"]}

    a, b = mapping(before), mapping(after)
    return {
        "changed": before["sha256"] != after["sha256"],
        "sheets_before": [s["name"] for s in before["sheets"]],
        "sheets_after": [s["name"] for s in after["sheets"]],
        "cells": [
            {"sheet": k[0], "cell": k[1], "before": a.get(k), "after": b.get(k)}
            for k in sorted(a.keys() | b.keys())
            if a.get(k) != b.get(k)
        ],
    }


def patch_sheet(tree, writes, warnings):
    data = tree.find(tag("sheetData"))
    if data is None:
        raise ValueError("Worksheet is missing sheetData")
    rows = {int(r.get("r")): r for r in data.findall(tag("row"))}
    original_rows = sorted(rows)
    previous_row = None
    merges = [bounds(m.get("ref")) for m in tree.iter(tag("mergeCell"))]
    reserved = [(bounds(f.get("ref")), f.get('t'), f.get('si')) for f in tree.iter(tag("f")) if f.get("ref")]
    dimension = tree.find(tag("dimension"))
    extent = list(bounds(dimension.get("ref"))) if dimension is not None else None
    for w in sorted(writes, key=lambda x: coordinates(x["cell"])):
        loc = w["cell"]
        rn, cn = coordinates(loc)
        if any(
            a <= rn <= c and b <= cn <= d and (a, b) != (rn, cn)
            for a, b, c, d in merges
        ) and not (w["kind"] == "value" and w["value"] is None):
            raise ValueError(f"Cannot write non-anchor merged cell {loc}")
        if rn not in rows:
            row = ET.Element(tag("row"), r=str(rn))
            next_index = bisect_right(original_rows, rn)
            if next_index == len(original_rows):
                data.append(row)
            else:
                rows[original_rows[next_index]].addprevious(row)
            rows[rn] = row
        row = rows[rn]
        if rn != previous_row:
            existing = {coordinates(c.get("r"))[1]: c for c in row.findall(tag("c"))}
            original_columns = sorted(existing)
            extension = next((child for child in row if child.tag != tag("c")), None)
            previous_row = rn
        node = existing.get(cn)
        if node is None:
            node = ET.Element(tag("c"), r=loc)
            next_index = bisect_right(original_columns, cn)
            if next_index < len(original_columns):
                existing[original_columns[next_index]].addprevious(node)
            elif extension is not None:
                extension.addprevious(node)
            else:
                row.append(node)
        previous_formula = node.find(tag("f"))
        reservations = [(area, kind, ident) for area, kind, ident in reserved
                        if area[0] <= rn <= area[2] and area[1] <= cn <= area[3]]
        if reservations:
            clear_cache = (previous_formula is not None and w["kind"] == "formula"
                           and w["value"] == "=" + (previous_formula.text or "") and "cached_value" not in w)
            clear_value = previous_formula is None and w["kind"] == "value" and w["value"] is None
            shared_cache = (previous_formula is not None and w['kind'] == 'formula'
                            and w['value'] == '=' + (previous_formula.text or '')
                            and previous_formula.get('t') == 'shared'
                            and all(kind == 'shared' and ident == previous_formula.get('si') for _, kind, ident in reservations))
            array_cache = all(kind == "array" and w.get("spill_anchor") == address(*area[:2])
                              for area, kind, _ in reservations)
            if not (clear_cache or clear_value or shared_cache or array_cache):
                raise ValueError(f"Cannot overwrite array/shared formula range {loc}")
        if previous_formula is not None and w["kind"] != "formula":
            raise ValueError(f"Cannot replace existing formula with a scalar at {loc}")
        for child in list(node):
            if child.tag in (tag("f"), tag("v"), tag("is")):
                node.remove(child)
        node.attrib.pop("t", None)
        value = w["value"]
        if w["kind"] == "formula":
            if (
                not isinstance(value, str)
                or not value.startswith("=")
                or (len(value) < 2 and (previous_formula is None or not previous_formula.attrib))
            ):
                raise ValueError(
                    "Formula requires a leading equals sign and expression"
                )
            if previous_formula is not None and value != "=" + (previous_formula.text or ""):
                raise ValueError(f"Cannot change existing formula at {loc}")
            new = ET.Element(tag("f"), dict(previous_formula.attrib) if previous_formula is not None else {})
            if w.get("spill_anchor") == loc:
                new.attrib.update({"t": "array", "ref": w["spill_range"]})
            new.text = value[1:]
        elif value is None:
            # Only the caller's explicit owned-output clear reaches this branch.
            # Retain the cell/style while removing its previous value or text.
            new = None
        elif isinstance(value, bool):
            node.set("t", "b")
            new = ET.Element(tag("v"))
            new.text = "1" if value else "0"
        elif w.get("value_type") in ("number", "decimal") or isinstance(
            value, (Decimal, int)
        ):
            dec = Decimal(str(value))
            if not dec.is_finite() or (dec and not -307 <= dec.adjusted() <= 307):
                raise ValueError(f"Number outside supported Excel range at {loc}")
            if len("".join(map(str, dec.as_tuple().digits)).rstrip("0")) > 15:
                warnings.append(
                    {
                        "sheet": w["sheet"],
                        "cell": loc,
                        "category": "excel_precision",
                        "exact": str(dec),
                    }
                )
            new = ET.Element(tag("v"))
            new.text = str(dec)
        elif isinstance(value, str):
            if len(value.encode("utf-16-le")) // 2 > 32767:
                raise ValueError(f"Text exceeds Excel cell limit at {loc}")
            node.set("t", "inlineStr")
            new = ET.Element(tag("is"))
            text = ET.SubElement(new, tag("t"))
            text.text = encode_xstring(value)
            if value != value.strip():
                text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        else:
            raise ValueError(f"Invalid output value at {loc}")
        if new is not None:
            node.insert(0, new)
        if w["kind"] == "formula" and "cached_value" in w:
            cached = w["cached_value"]
            kind = w.get("value_type")
            if kind in ("decimal", "number"):
                dec = Decimal(str(cached))
                if not dec.is_finite() or (dec and not -307 <= dec.adjusted() <= 307):
                    raise ValueError(f"Unsupported numeric formula cache at {loc}")
                if len("".join(map(str, dec.as_tuple().digits)).rstrip("0")) > 15:
                    warnings.append(
                        {
                            "sheet": w["sheet"],
                            "cell": loc,
                            "category": "excel_precision",
                            "exact": str(dec),
                        }
                    )
                text = str(dec)
            elif kind == "boolean" and isinstance(cached, bool):
                node.set("t", "b")
                text = "1" if cached else "0"
            elif kind == "text" and isinstance(cached, str):
                node.set("t", "str")
                text = encode_xstring(cached)
            else:
                raise ValueError(f"Invalid formula cache at {loc}")
            val_node = ET.Element(tag("v"))
            val_node.text = text
            node.insert(1, val_node)
        row.attrib.pop("spans", None)
        if extent:
            extent = [
                min(extent[0], rn),
                min(extent[1], cn),
                max(extent[2], rn),
                max(extent[3], cn),
            ]
    if extent:
        dimension.set("ref", f"{address(*extent[:2])}:{address(*extent[2:])}")


def precision_issues(writes):
    """Report Excel representation limitations before deciding the report status."""
    result = []
    for write in writes:
        if write.get("kind") == "formula":
            value = write.get("cached_value")
            numeric = write.get("value_type") in ("decimal", "number")
        else:
            value = write.get("value")
            numeric = write.get("value_type") in ("decimal", "number") or type(value) in (Decimal, int)
        if not numeric or value is None:
            continue
        try:
            dec = Decimal(str(value))
            if not dec.is_finite() or (dec and not -307 <= dec.adjusted() <= 307):
                code = "numeric_range"
                reason = "The exact number is outside the supported Excel numeric range."
            elif len("".join(map(str, dec.as_tuple().digits)).rstrip("0")) > 15:
                code = "significant_digits"
                reason = "This number has more than 15 significant digits. Excel cannot keep it exact. Check the source. If rounding is allowed, specify the places and method in the template."
            else:
                continue
        except (ValueError, ArithmeticError):
            code = "invalid_decimal"
            reason = "The output is not an exact supported decimal value."
        result.append({"sheet": write["sheet"], "cell": write["cell"], "category": "excel_precision",
                       "precision_code": code, "reason": reason, "exact": str(value)})
    return result


def number_format_issues(template, writes):
    """Reject percentage representation conflicts against the captured styles.

    An older execution snapshot may omit style metadata. Its original captured
    workbook is reread only if the stored input hash still agrees. No current
    user edit is substituted for that run's input, and no value is rescaled.
    """
    if not writes:
        return []
    if not isinstance(template, dict):
        template = inspect_template(template)
    if "number_formats" not in template.get("metadata", {}):
        path = template.get("path")
        try:
            original_available = bool(path) and template.get("sha256") == digest_file(path)
        except OSError:
            # Missing original styles remain unsupported for an actual numeric
            # write. They cannot prevent unrelated unresolved outputs being
            # recorded, or cause a current workbook to replace the old snapshot.
            original_available = False
        if original_available:
            template = inspect_template(path)
    catalogue = template.get("metadata", {}).get("number_formats", {})
    formats = {sheet["name"]: SnapshotNumberFormats(sheet, catalogue) for sheet in template["sheets"]}
    issues = []
    for write in writes:
        formatter = formats.get(write["sheet"])
        if formatter is None:
            issues.append({"sheet": write["sheet"], "cell": write["cell"], "category": "number_format_unsupported",
                           "reason": "The output worksheet is absent from the captured template."})
            continue
        original = formatter.cells.get(write["cell"], {}).get("formula")
        issue, _ = check_write_format(write, formatter.fields(write["cell"]), original_formula=original,
                                      overrides=formatter.overrides)
        if issue:
            issues.append(issue)
    return issues


def validation_issues(template_path, writes):
    """Check literal-list constraints against the final original-plus-write values.

    Unknown formulas and nonliteral validation rules never become certified by this
    helper. Unsupported rules are already listed by the template inspector. Missing
    cells in a large required range are reported as a counted range issue, avoiding
    allocation of a worksheet-sized list of empty positions.
    """
    template = inspect_template(template_path)
    final = {
        sheet["name"]: {cell["address"]: {
            "value": cell.get("value"), "unknown_formula": bool(cell.get("formula")),
        } for cell in sheet["cells"]}
        for sheet in template["sheets"]
    }
    for write in writes:
        if write["sheet"] not in final:
            raise ValueError("Validation received a write to an unknown worksheet")
        is_formula = write.get("kind") == "formula"
        final[write["sheet"]][write["cell"].upper()] = {
            "value": write.get("cached_value") if is_formula else write.get("value"),
            "unknown_formula": is_formula and "cached_value" not in write,
        }
    issues = []
    for sheet in template["sheets"]:
        values = [(loc, coordinates(loc), value) for loc, value in final[sheet["name"]].items()]
        for validation in sheet.get("data_validations", []):
            allowed = validation["allowed_values"]
            for area in validation["ranges"]:
                r1, c1, r2, c2 = bounds(area)
                width = c2 - c1 + 1
                occupied = set()
                for loc, (row, col), entry in values:
                    if not (r1 <= row <= r2 and c1 <= col <= c2):
                        continue
                    value = entry["value"]
                    if entry["unknown_formula"]:
                        occupied.add((row-r1)*width + col-c1)
                        reason = "The list-constrained formula has no accepted final calculation; its original cache cannot establish a valid selection."
                    elif value is None or value == "":
                        continue
                    else:
                        occupied.add((row-r1)*width + col-c1)
                        text = ("TRUE" if value else "FALSE") if isinstance(value, bool) else str(value)
                        if text in allowed:
                            continue
                        reason = "The final value does not exactly match any permitted literal dropdown entry."
                    issues.append({"category": "template_validation", "sheet": sheet["name"],
                                   "cell": loc, "range": area, "reason": reason,
                                   "actual": value, "allowed_values": allowed})
                missing_count = (r2-r1+1)*width - len(occupied)
                if missing_count and not validation["allow_blank"]:
                    first = 0
                    while first in occupied:
                        first += 1
                    issues.append({"category": "template_validation", "sheet": sheet["name"],
                                   "cell": address(r1 + first//width, c1 + first%width), "range": area,
                                   "reason": "The literal dropdown does not permit blank values in the constrained range.",
                                   "blank_cells": missing_count, "allowed_values": allowed})
    return issues


def write_report(template_path, output_path, writes, annotations=None):
    source, target = Path(template_path).resolve(), Path(output_path).resolve()
    if source == target or (target.exists() and os.path.samefile(source, target)):
        raise ValueError("Report must have a separate output path")
    from .workbook_notes import NoteParts

    groups, note_groups, seen, annotated, warnings = {}, {}, set(), set(), []
    number_format_checks = []
    for write in writes:
        key = (write["sheet"], write["cell"])
        coordinates(key[1])
        if key in seen:
            raise ValueError(f"Conflicting writes to {key}")
        seen.add(key)
        if write["kind"] not in ("value", "formula"):
            raise ValueError("Invalid write kind")
        groups.setdefault(key[0], []).append(write)
    for note in annotations or ():
        key = (note["sheet"], note["cell"])
        coordinates(key[1])
        if key in annotated:
            raise ValueError(f"Conflicting annotations at {key}")
        annotated.add(key)
        note_groups.setdefault(key[0], []).append(note)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        snapshot = Path(temp) / "original"
        staged = Path(temp) / "report"
        shutil.copyfile(source, snapshot)
        from .formula_arrays import check_writes
        check_writes(snapshot, [w for group in groups.values() for w in group])
        with zipfile.ZipFile(snapshot) as package:
            _, links, layout = package_layout(package)
            number_formats = NumberFormatCatalog(package, links, xml)
            changes = NoteParts(package)
            sheets = {n: p for n, _, k, p in layout if k == "worksheet"}
            for sheet in sorted(groups.keys() | note_groups.keys()):
                if sheet not in sheets:
                    raise ValueError("Unknown or non-worksheet output sheet")
                part = sheets[sheet]
                tree = xml(package, part)
                if sheet in groups:
                    formatter = WorksheetNumberFormats(tree, number_formats)
                    for write in groups[sheet]:
                        node = formatter.cells.get(write["cell"])
                        formula = node.find(tag("f")) if node is not None else None
                        original = "=" + (formula.text or "") if formula is not None else None
                        issue, observation = check_write_format(write, formatter.fields(write["cell"]),
                                                               original_formula=original, overrides=formatter.overrides)
                        if issue:
                            raise ValueError(f"{sheet}!{write['cell']}: {issue['reason']}")
                        if observation:
                            number_format_checks.append(observation)
                    patch_sheet(tree, groups[sheet], warnings)
                if sheet in note_groups:
                    changes.annotate(tree, sheet, part, note_groups[sheet], warnings)
                changes.changed[part] = tree
            with zipfile.ZipFile(staged, "w", allowZip64=True) as out:
                out.comment = package.comment
                for item in package.infolist():
                    if item.filename in changes.changed:
                        tree = changes.changed.pop(item.filename)
                        out.writestr(item, ET.tostring(tree, encoding="UTF-8", xml_declaration=True))
                    else:
                        with package.open(item) as src, out.open(item, "w", force_zip64=item.file_size >= 2**31) as dst:
                            shutil.copyfileobj(src, dst)
                for name, tree in changes.changed.items():
                    out.writestr(name, ET.tostring(tree, encoding="UTF-8", xml_declaration=True),
                                 compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(staged) as report:
            if report.testzip():
                raise ValueError("Corrupt report package")
            package_layout(report)
        original_hash = digest_file(snapshot)
        if digest_file(source) != original_hash:
            raise ValueError("Template changed during report generation")
        report_hash = digest_file(staged)
        os.replace(staged, target)
    return {
        "path": str(target),
        "sha256": report_hash,
        "template_sha256": original_hash,
        "writes": len(seen),
        "annotations": len(annotated),
        "warnings": warnings,
        "number_format_checks": number_format_checks,
    }
