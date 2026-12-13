"""Portable, consent-gated representations of verified saved audit results.

Each export is a cell register. Numeric values retain their OOXML decimal
spelling and format codes, formulas remain inert text. No customer data leaves
the machine. Only the original workbook is the layout-preserving report.
"""
from __future__ import annotations

import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import zipfile

from lxml import etree as ET

from .paths import within_protected_path
from . import workbooks as wb
from .audit_memory import checked_path
from .contracts import fingerprint
from .publication import verify_saved_report


def _load_bound(path, digest):
    raw = checked_path(path).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("An input to the verified report has changed. Check the original audit.")
    return json.loads(raw)


def _records(app, record, report, *, validated=None):
    from .service import final_accountability
    run_id = record["run_id"]
    result = validated if validated is not None else app.memory._validated_run(app._run_path(run_id), record)
    if result is None:
        raise ValueError("Demonstrations and model samples are ineligible for verified audit exports.")
    directory, _, template, inventory, manifest, branches, hashes = result
    matches = [b for b in branches if b[3] == report]
    if len(matches) != 1:
        raise ValueError("Select exactly one published workbook from this completed audit.")
    scope, _, _, _, digest = matches[0]
    branch = next(b for b in manifest["branches"] if checked_path(b["report"]) == report)
    if branch not in record["completed_branches"] or branch["structure"]["sha256"] != digest:
        raise ValueError("The branch identity or saved workbook commitment changed.")
    ledger = branch["accountability"]
    name = ledger["name"]
    if Path(name).name != name or not name.endswith("-accountability.json"):
        raise ValueError("Unexpected accountability file reference.")
    account = _load_bound(report.parent / name, ledger["sha256"])
    if account["status"] != "verified" or account["scope"] != scope or account["issues"]:
        raise ValueError("The accountability ledger is incomplete or from another scope.")
    plan = _load_bound(directory / "plan.json", hashes["plan_sha256"])
    cells, writes, issues, summary = final_accountability(plan, template, account["tasks"])
    if issues or summary != account["summary"] or cells != account["cells"]:
        raise ValueError("The reconstructed output population differs from the original audit.")
    selected = [c for c in cells if c["status"] in {"verified", "no_matching_records"}]
    if not selected or len(selected) != summary["required_cells"]:
        raise ValueError("Cannot establish a complete population of verified outputs.")
    notes = []
    evidence = name.removesuffix("-accountability.json") + "-evidence.html"
    for cell in selected:
        anchor = fingerprint(cell.get("task_id") or [cell["sheet"], cell["cell"]])[:24]
        message = cell["status"].upper() + ": " + cell.get("reason", "Verified against the retained evidence and independent calculation checks.")
        notes.append({"sheet": cell["sheet"], "cell": cell["cell"], "text": message, "hyperlink": evidence+"#"+anchor})
    verify_saved_report(record["snapshot_path"], report, writes, notes)

    # Re-open the actual workbook. Read value strings directly, not the
    # floating-point values a spreadsheet application might present.
    outputs = {(c["sheet"], c["cell"]): c for c in selected}
    register = []
    with zipfile.ZipFile(report) as package:
        _, links, sheets = wb.package_layout(package)
        formats = wb.NumberFormatCatalog(package, links, wb.xml)
        strings = wb.shared_strings(package, links)
        for sheet, _, kind, part in sheets:
            if kind != "worksheet":
                continue
            tree = wb.xml(package, part)
            style = wb.WorksheetNumberFormats(tree, formats)
            for key, cell in outputs.items():
                if key[0] != sheet:
                    continue
                addr = key[1]
                raw = style.cells.get(addr)
                saved = wb.read_cell(raw, strings) if raw is not None else {"value": None, "formula": None, "data_type": "n"}
                if saved["data_type"] == "e" or (saved["formula"] and saved["value"] is None):
                    raise ValueError(f"{sheet}!{addr} has no verified saved formula result.")
                register.append({"sheet": sheet, "cell": addr, "status": cell["status"],
                                 "storage_type": "blank" if saved["value"] is None else saved["data_type"],
                                 "value": saved["value"], "formula": saved["formula"],
                                 "number_format": style.fields(addr)["number_format"],
                                 "task_id": cell["task_id"]})
    if len(register) != len(selected) or wb.digest_file(report) != digest:
        raise ValueError("The selected workbook changed during readback.")
    meta = {"company": scope.get("company"), "branch": scope.get("branch"),
            "period_start": scope.get("period_start"), "period_end": scope.get("period_end"),
            "date_system": template["metadata"]["date_system"], "run_id": run_id,
            "report_sha256": digest, "source_sha256": inventory["sha256"],
            "template_sha256": template["sha256"], "ledger_sha256": ledger["sha256"]}
    return {"scope": meta, "cells": register}


def _literal(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _csv(path, data):
    # JSON string quoting is retained *inside* the CSV field. This preserves
    # leading zeros, quotes and literal formula-like text without evaluating it.
    columns = [*data["cells"][0], *data["scope"]]
    with path.open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(columns)
        for cell in data["cells"]:
            values = {**cell, **data["scope"]}
            writer.writerow([_literal(values[c]) for c in columns])
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader) != columns:
            raise ValueError("CSV register headings changed.")
        for row, expected in zip(reader, data["cells"], strict=True):
            actual = dict(zip(columns, map(json.loads, row), strict=True))
            if actual != {**expected, **data["scope"]}:
                raise ValueError("CSV output does not match the saved workbook.")


def _json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    if json.loads(path.read_text(encoding="utf-8")) != data:
        raise ValueError("JSON output does not match the saved workbook.")


def _lines(data):
    yield "Get It Taxed  /  Verified audit results"
    yield "Exact stored values. Excel format codes are shown separately."
    yield "Quoted text is literal. A null value means no stored content."
    for key, value in data["scope"].items():
        yield key.replace("_", " ").capitalize() + "  " + _literal(value)
    yield f"Verified outputs  /  {len(data['cells'])} cells"
    for i, cell in enumerate(data["cells"], 1):
        yield f"{i}.  {_literal(cell['sheet'])}  /  {cell['cell']}  /  {cell['status']}"
        yield f"Value  {_literal(cell['value'])}  /  type {cell['storage_type']}  /  format {_literal(cell['number_format'])}"
        if cell["formula"]:
            yield "Formula  " + _literal(cell["formula"])
        yield "Task  " + _literal(cell["task_id"])


def _verify_text(lines, data):
    """Independently parse and reconcile each printed result, including formulas."""
    decoder = json.JSONDecoder()
    iterator = iter(lines)
    def take(prefix):
        line = next(iterator, None)
        if line is None or not line.startswith(prefix):
            raise ValueError("A printed result is missing or out of sequence.")
        return line[len(prefix):]
    def decode(text):
        value, end = decoder.raw_decode(text)
        return value, text[end:]
    take("Get It Taxed")
    take("Exact stored values.")
    take("Quoted text is literal.")
    for key, value in data["scope"].items():
        actual = json.loads(take(key.replace("_", " ").capitalize() + "  "))
        if actual != value:
            raise ValueError("Printed audit scope changed.")
    if take("Verified outputs  /  ") != f"{len(data['cells'])} cells":
        raise ValueError("Printed result count changed.")
    for i, expected in enumerate(data["cells"], 1):
        sheet, tail = decode(take(str(i) + ".  "))
        if not tail.startswith("  /  "):
            raise ValueError("Missing sheet or result address.")
        address, status = tail[5:].split("  /  ")
        value, tail = decode(take("Value  "))
        if not tail.startswith("  /  type "):
            raise ValueError("Missing value type.")
        storage, code = tail[10:].split("  /  format ", 1)
        formula = json.loads(take("Formula  ")) if expected["formula"] else None
        task = json.loads(take("Task  "))
        actual = dict(sheet=sheet, cell=address, status=status, storage_type=storage,
                      value=value, formula=formula, number_format=json.loads(code), task_id=task)
        if actual != expected:
            raise ValueError("Printed value does not represent the selected workbook.")
    if next(iterator, None) is not None:
        raise ValueError("Extra result text after the verified register.")


_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_TYPES = b'''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>'''
_LINK = b'''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>'''


def _docx(path, data):
    doc = ET.Element(_WORD+"document", nsmap={"w": _WORD[1:-1]})
    body = ET.SubElement(doc, _WORD+"body")
    for i, line in enumerate(_lines(data)):
        heading = i == 0 or line.startswith("Verified outputs") or line[0].isdigit()
        p = ET.SubElement(body, _WORD+"p")
        style = ET.SubElement(p, _WORD+"pPr")
        if heading:
            ET.SubElement(style, _WORD+"keepNext")
        ET.SubElement(style, _WORD+"spacing", {_WORD+"before": "170" if heading else "0", _WORD+"after": "48"})
        run = ET.SubElement(p, _WORD+"r")
        props = ET.SubElement(run, _WORD+"rPr")
        if heading:
            ET.SubElement(props, _WORD+"b")
        ET.SubElement(props, _WORD+"color", {_WORD+"val": "115952" if heading else "243D49"})
        ET.SubElement(props, _WORD+"sz", {_WORD+"val": "36" if i == 0 else "24" if heading else "20"})
        node = ET.SubElement(run, _WORD+"t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"})
        node.text = line
    ET.SubElement(body, _WORD+"sectPr")
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as out:
        out.writestr("[Content_Types].xml", _TYPES)
        out.writestr("_rels/.rels", _LINK)
        out.writestr("word/document.xml", ET.tostring(doc, encoding="utf-8", xml_declaration=True))
    with zipfile.ZipFile(path) as saved:
        if (saved.testzip() or saved.namelist() != ["[Content_Types].xml", "_rels/.rels", "word/document.xml"]
                or saved.read("[Content_Types].xml") != _TYPES or saved.read("_rels/.rels") != _LINK):
            raise ValueError("DOCX parts did not verify.")
        xml = wb.xml(saved, "word/document.xml")
        _verify_text((t.text for t in xml.iter(_WORD+"t")), data)


def _pdf(path, data):
    """Fixed-width, paginated register using the standard PDF Courier font."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject as N

    writer = PdfWriter()
    face = DictionaryObject({N("/Type"): N("/Font"), N("/Subtype"): N("/Type1"),
                             N("/BaseFont"): N("/Courier"), N("/Encoding"): N("/WinAnsiEncoding")})
    wrapped = []
    for line in _lines(data):
        try:
            line.encode("cp1252")
        except UnicodeEncodeError as exc:
            raise ValueError("The standard PDF font cannot represent all text. Choose DOCX, CSV or JSON.") from exc
        # The continuation prefix keeps wrapped leading spaces unambiguous.
        wrapped.extend(("> " if pos else "") + line[pos:pos+86] for pos in range(0, len(line), 86))
    page_lines = []
    for start in range(0, len(wrapped), 49):
        page = writer.add_blank_page(width=595, height=842)
        page[N("/Resources")] = DictionaryObject({N("/Font"): DictionaryObject({N("/F1"): face})})
        title = f"GET IT TAXED    /    AUDIT RESULTS                                    PAGE {len(page_lines)+1}"
        lines = [title, *wrapped[start:start+49]]
        page_lines.append(lines)
        contents = [b"0.06 0.34 0.31 rg 36 769 523 3 re f", b"BT /F1 10 Tf 42 790 Td"]
        for index, line in enumerate(lines):
            if index:
                contents.append(b"0 -42 Td /F1 9 Tf 0.08 0.17 0.23 rg" if index == 1 else b"0 -14 Td")
            contents.append(b"<"+line.encode("cp1252").hex().encode("ascii")+b"> Tj")
        stream = DecodedStreamObject()
        stream.set_data(b"\n".join(contents + [b"ET"]))
        page[N("/Contents")] = writer._add_object(stream)
    with path.open("xb") as out:
        writer.write(out)
    with path.open("rb") as src:
        book = PdfReader(src, strict=True)
        restored = []
        for page, expected in zip(book.pages, page_lines, strict=True):
            readback = page.extract_text().rstrip("\n").split("\n")
            if readback != expected:
                raise ValueError("PDF text did not reproduce the saved values. Choose DOCX, CSV or JSON.")
            for line in readback[1:]:
                if line.startswith("> "):
                    restored[-1] += line[2:]
                else:
                    restored.append(line)
        _verify_text(restored, data)


_WRITERS = {".csv": _csv, ".json": _json, ".docx": _docx, ".pdf": _pdf}


def export_report(app, params):
    if params.get("confirmed") is not True:
        raise ValueError("Explicitly confirm export of this branch's verified audit results.")
    if any(not isinstance(params.get(key), str) or not params[key].strip()
           for key in ("run_id", "report_path", "output_path")):
        raise ValueError("Choose an audit, a published report and an output path.")
    run = params["run_id"]
    record = app.record(run)
    if run in app.active or record.get("status") != "verified":
        raise ValueError("Only a completed, verified audit can be exported.")
    if app.memory._namespace_for_run(run) != app.memory._namespace():
        raise ValueError("Choose a report belonging to the current user and organization.")
    report = checked_path(params["report_path"])
    target = checked_path(params["output_path"], must_exist=False)
    suffix = target.suffix.lower()
    if suffix not in _WRITERS and suffix != ".xlsx":
        raise ValueError("Supported audit result exports are XLSX, CSV, PDF, DOCX and JSON.")
    layout = params.get("layout")
    if suffix == ".xlsx":
        if (not isinstance(layout, dict) or set(layout) != {"split", "rows_per_part"}
                or layout["split"] is not True or type(layout["rows_per_part"]) is not int
                or not 1 <= layout["rows_per_part"] <= 1048575):
            raise ValueError("Confirm the split layout and choose 1 to 1,048,575 records per worksheet.")
    elif layout is not None:
        raise ValueError("Use the split layout only with an XLSX results register.")
    protected = [app.data_dir, record["source_path"], *record.get("extra_source_paths", [])]
    if target.exists() or any(within_protected_path(target, p) for p in protected):
        raise ValueError("Choose a new file outside the source and private application folders.")
    checked_path(target.parent, directory=True)
    data = _records(app, record, report)
    with tempfile.TemporaryDirectory(prefix=".audit-export-", dir=target.parent) as temp:
        staged = Path(temp) / ("report" + suffix)
        if suffix == ".xlsx":
            from .analytics_export import write_tabs
            fields = ["ordinal", *data["cells"][0], *data["scope"]]
            def values():
                for index, cell in enumerate(data["cells"], 1):
                    complete = {"ordinal": index, **cell, **data["scope"]}
                    if set(complete) != set(fields):
                        raise ValueError("The audit cells do not share the selected register schema.")
                    yield [complete[key] for key in fields]
            parts = write_tabs(staged, [("Results", fields, values())], rows_per_part=layout["rows_per_part"])
            if sum(item[1]-1 for item in parts.values()) != len(data["cells"]):
                raise ValueError("The split workbook does not account for all verified results.")
        else:
            _WRITERS[suffix](staged, data)
        if os.name != "nt":
            staged.chmod(0o600)
        digest = wb.digest_file(staged)
        if (wb.digest_file(report) != data["scope"]["report_sha256"]
                or app.memory._namespace_for_run(run) != app.memory._namespace()
                or app.record(run) != record or checked_path(target, must_exist=False) != target):
            raise ValueError("Audit, user or destination changed before export. Nothing published.")
        # Exclusive publication on the same volume, including a racing creator.
        if os.name == "nt":
            os.rename(staged, target)
        else:
            os.link(staged, target)
    count = len(data["cells"])
    return {"summary": f"Reopened and checked {count} saved result cells in {suffix[1:].upper()}.",
            "export_path": str(target), "sha256": digest, "format": suffix[1:], "cells": count,
            "report_sha256": data["scope"]["report_sha256"], "verified": True,
            **({"layout": layout, "parts": list(parts)} if suffix == ".xlsx" else {})}
