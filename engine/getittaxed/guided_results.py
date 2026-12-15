"""A Windows delivery view over verified reports. Never used as engine evidence."""

from datetime import datetime
import hashlib
import os
from pathlib import Path
import tempfile
from urllib.parse import unquote
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from lxml import etree as ET
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .contracts import PlanError
from .ooxml_text import encode_xstring
from .workbook_notes import CONTENT, PACKAGE_REL, RID
from .workbooks import REL, NS, tag, xml

MODES = {"deterministic": "Deterministic", "hybrid": "AI assisted", "agentic": "AI led"}


def folder_name(record, scopes, clean):
    companies = list(dict.fromkeys(str(s["company"]) for s in scopes if s.get("company")))
    company = clean(companies[0] if companies else Path(record["template_path"]).stem)[:48].rstrip(". ")
    if len(companies) > 1:
        company += f" and {len(companies)-1} more"
    date = datetime.fromisoformat(record["created_at"]).astimezone().strftime("%Y-%m-%d %H%M%S")
    return f"{date} - {MODES[record['execution_mode']]} - {company} - {record['run_id'][:8]}"


def delivery_rows(entries, writes):
    # Project only the final gate's authorized, typed writes. Never promote a
    # provisional calculation or a retained input value to the overview.
    values = {(w["sheet"], w["cell"]): w.get("cached_value") if w["kind"] == "formula" else w.get("value")
              for w in writes}
    return [(e["sheet"], e["cell"], e["status"],
             values.get((e["sheet"], e["cell"])) if e["status"] == "verified" else None,
             e.get("reason", "") if e["status"] != "verified" else "")
            for e in entries if e["status"] in {"verified", "no_matching_records", "unresolved"}]


def _label(status):
    return {"verified": "Verified", "no_matching_records": "No matching records", "unresolved": "Needs review",
            "partial": "Partial - needs review", "failed": "No workbook", "waiting": "Paused",
            "cancelled": "Cancelled"}.get(status, "Check details")


def _sheet(manifest, branch, rows, tabs):
    root = ET.Element(tag("worksheet"), nsmap={None: NS})
    view = ET.SubElement(ET.SubElement(root, tag("sheetViews")), tag("sheetView"), workbookViewId="0", tabSelected="1")
    ET.SubElement(view, tag("pane"), ySplit="1", topLeftCell="A2", activePane="bottomLeft", state="frozen")
    cols = ET.SubElement(root, tag("cols"))
    for n, width in enumerate((33, 45, 28, 80), 1):
        ET.SubElement(cols, tag("col"), min=str(n), max=str(n), width=str(width), customWidth="1")
    data = ET.SubElement(root, tag("sheetData"))
    links = ET.SubElement(root, tag("hyperlinks"))

    def line(*items):
        r = len(data) + 1
        row = ET.SubElement(data, tag("row"), r=str(r))
        for letter, item in zip("ABCD", items):
            cell = ET.SubElement(row, tag("c"), r=letter + str(r), t="inlineStr")
            ET.SubElement(ET.SubElement(cell, tag("is")), tag("t")).text = encode_xstring(str(item)[:16000])
        return r

    scope, counts = branch["scope"], branch["summary"]
    line("GET IT TAXED   /   AUDIT STATUS", _label(branch["status"]), "Whole run", _label(manifest["status"]))
    line("Company", scope.get("company") or "See template", "Branch", scope.get("branch") or "All")
    line("Mode", MODES[manifest["execution_mode"]], "Prepared", manifest["finished_at"])
    line("Required cells", counts["required_cells"], "Verified", counts["verified_cells"])
    line("Needs review", counts["unresolved_cells"], "No matching records", counts["no_matching_cells"])
    line("Source files", manifest["summary"]["source_files"], "Run", manifest["run_id"])
    line("Where to look", "Choose a cell in the list below.", "Cell notes", "Select an annotated cell for its evidence.")
    if manifest.get("first_row_headings"):
        line("Your source choice", "Row 1 has column names", "Local checks", "Only for plain sheets with a matching first row. Template instructions take priority.")
    def jump(row, sheet, cell):
        if len(links) < 65000 and tabs.get(sheet) == "visible":
            ET.SubElement(links, tag("hyperlink"), ref="B" + str(row),
                          location="'" + sheet.replace("'", "''") + "'!" + cell)

    # Keep the location of actual writes ahead of potentially thousands
    # of issue rows. No-output tabs are explicit, even on a partial run.
    by_sheet = {name: [None, 0, 0, 0] for name in tabs}
    for sheet, address, state, _, _ in rows:
        counts = by_sheet[sheet]
        if state == "verified":
            counts[0] = counts[0] or address
            counts[1] += 1
        elif state == "unresolved":
            counts[2] += 1
        elif state == "no_matching_records":
            counts[3] += 1
    line("Template tab", "First verified cell", "Verified cells", "Review before use")
    for sheet, (first, count, pending, empty) in sorted(by_sheet.items(), key=lambda pair: -pair[1][1]):
        if len(data) >= 1048573:
            break
        note = []
        if tabs[sheet] != "visible":
            note.append("Hidden in the original")
        if pending:
            note.append(f"{pending} need review")
        if empty:
            note.append(f"{empty} with no matches")
        if not (count or pending or empty):
            note.append("No output identified. Check the original instructions.")
        number = line(sheet, first or "None", count, "  ·  ".join(note))
        if first:
            jump(number, sheet, first)
    line("Sheet", "Cell", "Result", "What to check")
    for sheet, address, state, _, reason in rows:
        if state == "verified":
            continue
        if len(data) >= 1048574:
            line("More items", "See Details / Unresolved issues.csv")
            break
        r = line(sheet, address, _label(state), reason)
        jump(r, sheet, address)
    for issue in manifest["issues"][:manifest["branch_issue_start"]] + branch["issues"]:
        if len(data) >= 1048575:
            break
        if not issue.get("cell"):
            line("Run check", issue.get("sheet", ""), "Review", issue.get("reason", "See the audit details."))
    if not len(links):
        root.remove(links)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _template(path, branch, manifest, rows):
    """Add a final tab without reserializing original cells, charts or VBA."""
    source = Path(branch["report"])
    if source.is_symlink() or source.resolve() != source:
        raise PlanError("The checked report was redirected.")
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != branch["structure"]["sha256"]:
            raise PlanError("The checked report changed before delivery.")
        stream.seek(0)
        with ZipFile(stream) as src, ZipFile(path, "x", ZIP_DEFLATED) as dest:
            book = xml(src, "xl/workbook.xml")
            sheets = book.find(tag("sheets"))
            tabs = {node.get("name"): node.get("state", "visible") for node in sheets}
            names = {node.get("name").casefold() for node in sheets}
            name = "Audit status"
            i = 1
            while name.casefold() in names:
                i += 1
                name = f"Audit status {i}"
            sid = str(max(int(node.get("sheetId")) for node in sheets) + 1)
            rid = "rIdGetItTaxed" + uuid4().hex
            part = f"worksheets/{rid}.xml"
            first_view = book.find(f"{tag('bookViews')}/{tag('workbookView')}")
            if first_view is not None:
                first_view.set("activeTab", str(len(sheets)))
            ET.SubElement(sheets, tag("sheet"), {"name": name, "sheetId": sid, RID: rid})
            rels = xml(src, "xl/_rels/workbook.xml.rels")
            ET.SubElement(rels, f"{{{PACKAGE_REL}}}Relationship", Id=rid, Type=REL + "/worksheet", Target=part)
            types = xml(src, "[Content_Types].xml")
            if source.suffix.lower() == ".xltx":
                for part_type in types:
                    if part_type.get("PartName") == "/xl/workbook.xml":
                        part_type.set("ContentType", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml")
            ET.SubElement(types, f"{{{CONTENT}}}Override", PartName="/xl/" + part,
                          ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
            patched = {"xl/workbook.xml": book, "xl/_rels/workbook.xml.rels": rels, "[Content_Types].xml": types}
            evidence = branch["accountability"]["name"].removesuffix("-accountability.json") + "-evidence.html"
            for item in src.infolist():
                key = item.filename
                if first_view is not None and key.startswith("xl/worksheets/") and key.endswith(".xml"):
                    # Do not open a grouped sheet selection. Change only view
                    # state in this delivery copy, never the checked report.
                    if b"tabSelected" in src.read(key):
                        worksheet = xml(src, key)
                        for view in worksheet.iter(tag("sheetView")):
                            if view.get("workbookViewId", "0") == "0":
                                view.attrib.pop("tabSelected", None)
                        patched[key] = worksheet
                if key.startswith("xl/worksheets/_rels/") and key.endswith(".rels"):
                    relationships = xml(src, key)
                    for link in relationships:
                        target = link.get("Target", "")
                        if link.get("Type") == REL + "/hyperlink" and unquote(target.split("#")[0]) == evidence:
                            link.set("Target", "../Details/" + target)
                            patched[key] = relationships
                if key in patched:
                    dest.writestr(key, ET.tostring(patched[key], encoding="utf-8", xml_declaration=True))
                else:
                    dest.writestr(key, src.read(key))
            dest.writestr("xl/" + part, _sheet(manifest, branch, rows, tabs))
    with ZipFile(path) as check:
        if check.testzip() is not None:
            raise PlanError("The delivered workbook could not be read back.")
        # Verify the packaged result, independently of the in-memory counters.
        with ZipFile(source) as checked:
            for item in checked.namelist():
                if not item.startswith("xl/worksheets/") or not item.endswith(".xml"):
                    continue
                if item not in patched:
                    same = checked.read(item) == check.read(item)
                else:
                    original = xml(checked, item).find(tag("sheetData"))
                    copied = xml(check, item).find(tag("sheetData"))
                    same = (original is not None and copied is not None and
                            ET.tostring(original) == ET.tostring(copied))
                if not same:
                    raise PlanError("The delivered worksheet differs from its verified report.")


def _overview(path, manifest, files, projections):
    book = Workbook(write_only=True)
    title = Font(name="Calibri", bold=True, color="FFFFFF", size=12)
    band = PatternFill("solid", fgColor="3349A4")

    def append(sheet, values, heading=False, link=None):
        cells = []
        for value in values:
            cell = WriteOnlyCell(sheet)
            if isinstance(value, str):
                cell.value = encode_xstring(value[:16000])
                cell.data_type = "s"
            else:
                cell.value = value
            if heading:
                cell.font, cell.fill = title, band
            cells.append(cell)
        if link:
            cells[-1].hyperlink = link
            cells[-1].font = Font(color="314DBC", underline="single")
        sheet.append(cells)

    def page(name, widths, freeze):
        sheet = book.create_sheet(name)
        sheet.freeze_panes = freeze
        sheet.sheet_view.showGridLines = False
        for i, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(i)].width = width
        return sheet

    top = page("Start here", (36, 44, 28, 16, 16, 16, 46), "A5")
    append(top, ["GET IT TAXED", _label(manifest["status"]), MODES[manifest["execution_mode"]]], True)
    append(top, ["Prepared", manifest["finished_at"], "Source files", manifest["summary"]["source_files"]])
    append(top, ["Open a filled template", "Each branch has its own figures.", "See the Results tabs for all cells."])
    append(top, ["Company", "Branch", "Status", "Verified", "Review", "No matches", "Open workbook"], True)
    count = 0
    for branch in manifest["branches"]:
        company, location = (branch["scope"].get(k) or "" for k in ("company", "branch"))
        summary = branch["summary"]
        filename = files.get(branch["index"])
        append(top, [company, location, _label(branch["status"]), summary.get("verified_cells"),
                     summary.get("unresolved_cells"), summary.get("no_matching_cells"), filename or "See Details"], link=filename)
        for sheet, address, outcome, value, reason in projections.get(branch["index"], ()):
            if count % 1000000 == 0:
                tab = page(f"Results {count // 1000000 + 1}", (32, 34, 30, 12, 24, 32, 70), "C2")
                append(tab, ["Company", "Branch", "Template tab", "Cell", "Status", "Checked value", "Notes"], True)
            append(tab, [company, location, sheet, address, _label(outcome), value, reason])
            count += 1
    book.save(path)


def retire(details, recheck):
    """Keep earlier results visible only as history during a recheck."""
    previous = details.parent / "Results"
    if previous.exists():
        recheck()
        if previous.resolve() != previous or not previous.is_dir():
            raise PlanError("The earlier results folder was redirected.")
        previous.rename(previous.with_name("Previous results " + uuid4().hex[:8]))


def deliver(details, manifest, projections, recheck):
    if details.name != "Details" or manifest["status"] not in {"verified", "partial"}:
        return {}
    recheck()
    root = details.parent
    target = root / "Results"
    files = {}
    with tempfile.TemporaryDirectory(dir=root, prefix=".preparing-") as temp:
        stage = Path(temp)
        for branch in manifest["branches"]:
            if not branch["report"]:
                continue
            index = branch["index"]
            suffix = Path(branch["report"]).suffix
            suffix = ".xlsx" if suffix == ".xltx" else suffix
            label = "Verified" if branch["status"] == "verified" else "Partial"
            description = "Filled template" if branch["summary"].get("verified_cells") else "No verified values"
            filename = f"{index+1:03d} - {description} - {label}{suffix}"
            _template(stage / filename, branch, manifest, projections[index])
            files[index] = filename
        if len(manifest["branches"]) != 1 or not files:
            first = "00 - Audit results - " + ("Verified" if manifest["status"] == "verified" else "Partial") + ".xlsx"
            _overview(stage / first, manifest, files, projections)
        else:
            first = next(iter(files.values()))
        recheck()
        if os.path.lexists(target) or stage.resolve() != stage:
            raise PlanError("The results folder is occupied. No files were replaced.")
        stage.rename(target)
    return {"result_dir": str(target), "result_workbook": str(target / first),
            "filled_templates": [str(target / name) for name in files.values()]}
