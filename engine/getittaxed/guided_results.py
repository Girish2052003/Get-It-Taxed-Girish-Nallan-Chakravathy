"""A Windows delivery view over verified reports. Never used as engine evidence."""

from dataclasses import dataclass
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
from .workbooks import REL, NS, digest_file, tag, xml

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
    values = {}
    for write in writes:
        key = write["sheet"], write["cell"]
        if key in values:
            raise PlanError("Multiple writes refer to one result cell.")
        values[key] = write.get("cached_value") if write["kind"] == "formula" else write.get("value")
    rows = []
    consumed = object()
    remaining = len(values)
    for entry in entries:
        state = entry["status"]
        if state not in {"verified", "no_matching_records", "unresolved"}:
            continue
        key = entry["sheet"], entry["cell"]
        # A checked blank still has its own write. Track consumed bindings so
        # a later conflicting status cannot reclassify the same output cell.
        if values.get(key) is consumed:
            raise PlanError("Multiple output entries refer to one result cell.")
        if state == "verified" and key not in values:
            raise PlanError("A verified result cell needs its own checked write.")
        if key in values:
            remaining -= 1
        value = values.get(key)
        values[key] = consumed
        rows.append((*key, state, value if state == "verified" else None,
                     entry.get("reason", "") if state != "verified" else ""))
    if remaining:
        raise PlanError("A workbook write is missing from the result ledger.")
    return rows


def _label(status):
    return {"verified": "Verified", "no_matching_records": "No matching records", "unresolved": "Needs review",
            "partial": "Partial - needs review", "failed": "No workbook", "waiting": "Paused",
            "cancelled": "Cancelled"}.get(status, "Check details")


def _has_value(value):
    """Zero and False are evidence. Cleared old data and empty text aren't figures."""
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _filled(rows):
    return sum(state == "verified" and _has_value(value) for _, _, state, value, _ in rows)


def _common_issues(manifest):
    issues = manifest.get("issues", ())
    start = manifest.get("branch_issue_start", len(issues))
    end = start + sum(len(branch.get("issues", ())) for branch in manifest["branches"])
    return (*issues[:start], *issues[end:])


def _review(category, reason, read_error=False):
    """Keep cause and next step separate from the evidence-backed reason."""
    if category in {"source_processing", "source_contract_incompatible", "source_population_incompatible"}:
        return "Source check failed", "Check the file opens and the folder is complete. Start a fresh audit."
    if category in {"processing_failure", "branch_processing_failure", "verification_failed", "execution_unverified"}:
        return "Check failed", "Open Details and check the failed step. The data may still be present."
    if category == "excel_precision":
        return "Excel number limit", "Check the exact source value and the calculation before using this figure."
    if category == "repair_failed":
        return "Repair failed", "Check the earlier attempt in Details. Confirm the instruction and its source."
    if category == "missing":
        if read_error:
            return "Source check incomplete", "Fix the source errors first. A failed read can hide available data."
        return "Missing evidence", "Check the field, period and branch in the source files. Add missing records and start again."
    if category in {"dependency_blocked", "dependency_unresolved"}:
        return "Waiting on another cell", "Resolve the earlier calculation first."
    if category in {"no_audit_outputs", "inventory_publication_blocked", "requirement_inventory_incomplete"}:
        return "Check the instructions", "Check each requested heading and output location. Clarify unclear rules in a copy."
    if category in {"timeout", "model_budget_exhausted", "planning_waiting", "planning_budget_insufficient"}:
        return "AI or time limit", "Check the limits in Settings. You can run a separate local audit."
    if category in {"unsupported", "template_feature_unsupported", "number_format_unsupported"}:
        return "Unsupported", "Review the feature in Excel. Try a supported layout in a separate copy."
    if category in {"contradictory", "inventory_conflict", "output_conflict"}:
        return "Conflicting rules", "Check which instruction applies. Keep only the intended rule in a copy."
    if "Confirm row 1" in (reason or ""):
        return "Check headings", "If row 1 names the columns on every plain sheet, choose Row 1 has column names."
    if category in {"ambiguous", "scope_ambiguous", "scope_unconfirmed", "interpretation_unresolved"}:
        return "Needs a choice", "Check the source columns and scope. Clarify the rule in a copy of the template."
    return "Needs review", "Check the instruction and its source in Details before using the result."


def _cell_categories(issues):
    return {(i["sheet"], i["cell"]): i.get("category") for i in issues
            if isinstance(i.get("sheet"), str) and isinstance(i.get("cell"), str)}


def _outcome(state, value, reason, category, read_error):
    if state == "verified":
        return ("Verified", "") if _has_value(value) else ("Checked blank", "No current value to display.")
    if state == "no_matching_records":
        return "No matching records", "The checked selection returned no rows. Check the filter and period."
    return _review(category, reason or "", read_error)


@dataclass
class _Tab:
    first: str = ""
    preview: object = None
    filled: int = 0
    blanks: int = 0
    pending: int = 0
    empty: int = 0

    def notes(self, visible):
        notes = [] if visible else ["Hidden in the original"]
        if self.pending:
            notes.append(f"{self.pending} need review")
        if self.empty:
            notes.append(f"{self.empty} with no matches")
        if self.blanks:
            notes.append(f"{self.blanks} checked blanks")
        if not (self.filled or self.pending or self.empty or self.blanks):
            notes.append("No output identified. Check the original instructions.")
        return "  ·  ".join(notes)


def _summarize(rows, tabs):
    by_sheet = {name: _Tab() for name in tabs}
    for sheet, address, state, value, _ in rows:
        tab = by_sheet[sheet]
        if state == "verified":
            if _has_value(value):
                if not tab.first:
                    tab.first, tab.preview = address, value
                tab.filled += 1
            else:
                tab.blanks += 1
        elif state == "unresolved":
            tab.pending += 1
        elif state == "no_matching_records":
            tab.empty += 1
    return by_sheet


def _sheet(stream, manifest, branch, rows, tabs, common):
    # Write one row at a time. Calling len() on lxml child lists inside
    # either loop would traverse all previous rows / links on every step.
    links = []
    number = 0

    def line(*items):
        nonlocal number
        number += 1
        row = ET.Element("row", r=str(number))
        for letter, item in zip("ABCDE", items):
            cell = ET.SubElement(row, "c", r=letter + str(number), t="inlineStr")
            ET.SubElement(ET.SubElement(cell, "is"), "t").text = encode_xstring(str(item)[:16000])
        out.write(row)

    def jump(sheet, cell):
        if len(links) < 65000 and tabs.get(sheet) == "visible":
            links.append(("B" + str(number), "'" + sheet.replace("'", "''") + "'!" + cell))

    by_sheet = _summarize(rows, tabs)
    scope, counts = branch["scope"], branch["summary"]
    read_error = any(i.get("category") == "source_processing" for i in common)
    categories = _cell_categories(branch["issues"])
    with ET.xmlfile(stream, encoding="utf-8") as out:
        out.write_declaration()
        # The default spreadsheet namespace is inherited by every child.
        with out.element(tag("worksheet"), nsmap={None: NS}):
            views = ET.Element("sheetViews")
            view = ET.SubElement(views, "sheetView", workbookViewId="0", tabSelected="1")
            ET.SubElement(view, "pane", ySplit="1", topLeftCell="A2", activePane="bottomLeft", state="frozen")
            out.write(views)
            cols = ET.Element("cols")
            for n, width in enumerate((33, 38, 29, 68, 86), 1):
                ET.SubElement(cols, "col", min=str(n), max=str(n), width=str(width), customWidth="1")
            out.write(cols)
            with out.element("sheetData"):
                line("GET IT TAXED   /   AUDIT STATUS", _label(branch["status"]), "Whole run", _label(manifest["status"]))
                line("Company", scope.get("company") or "See template", "Branch", scope.get("branch") or "All")
                line("Mode", MODES[manifest["execution_mode"]], "Prepared", manifest["finished_at"])
                line("Required cells", counts["required_cells"], "Filled values", sum(item.filled for item in by_sheet.values()))
                line("Needs review", counts["unresolved_cells"], "No matching records", counts["no_matching_cells"])
                line("Source files", manifest["summary"]["source_files"], "Run", manifest["run_id"])
                line("Where to look", "Choose a cell in the list below.", "Cell notes", "Select an annotated cell for its evidence.")
                if manifest.get("first_row_headings"):
                    line("Your source choice", "Row 1 has column names", "Local checks", "Only for plain sheets with a matching first row. Template instructions take priority.")
                line("Template tab", "First verified cell", "Filled values", "Review before use", "First checked value")
                for sheet, tab in sorted(by_sheet.items(), key=lambda pair: -pair[1].filled):
                    if number >= 1048573:
                        break
                    visible = tabs[sheet] == "visible"
                    line(sheet, tab.first or "None", tab.filled, tab.notes(visible),
                         tab.preview if tab.first and visible else "")
                    if tab.first:
                        jump(sheet, tab.first)
                line("Sheet", "Cell", "Result", "What happened", "Next step")
                for issues in (common, branch["issues"]):
                    for issue in issues:
                        if number >= 1048574:
                            break
                        if issue.get("cell") and issues is not common:
                            continue
                        reason = issue.get("reason", "See the audit details.")
                        label, action = _review(issue.get("category"), reason, read_error)
                        line(issue.get("sheet") or "Run check", issue.get("cell") or "", label, reason, action)
                for sheet, address, state, value, reason in rows:
                    if state == "verified":
                        continue
                    if number >= 1048574:
                        break
                    label, action = _outcome(state, value, reason, categories.get((sheet, address)), read_error)
                    line(sheet, address, label, reason, action)
                    jump(sheet, address)
                if number >= 1048574:
                    line("More items", "See Details / Unresolved issues.csv")
            if links:
                with out.element("hyperlinks"):
                    for ref, location in links:
                        out.write(ET.Element("hyperlink", ref=ref, location=location))


def _data_hash(worksheet):
    data = worksheet.find(tag("sheetData"))
    if data is None:
        raise PlanError("A checked worksheet has no cell data section.")
    return hashlib.sha256(ET.tostring(data)).digest()


def _template(path, branch, manifest, rows, common):
    """Add a final tab without reserializing original cells, charts or VBA."""
    source = Path(branch["report"])
    if source.is_symlink() or source.resolve() != source:
        raise PlanError("The checked report was redirected.")
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != branch["structure"]["sha256"]:
            raise PlanError("The checked report changed before delivery.")
        if path is None:
            return  # Keep a checked empty report in Details only.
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
            views = book.find(tag("bookViews"))
            if views is None:
                views = ET.Element(tag("bookViews"))
                sheets.addprevious(views)
            first_view = views.find(tag("workbookView"))
            if first_view is None:
                first_view = ET.SubElement(views, tag("workbookView"))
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
            # Keep digests, never whole worksheet trees, across sheets. Each
            # original and copied worksheet is decompressed just once.
            expected = {}
            expected_parts = set(src.namelist()) | {"xl/" + part}
            for item in src.infolist():
                key = item.filename
                if key.startswith("xl/worksheets/") and key.endswith(".xml"):
                    # Do not open a grouped sheet selection. Change only view
                    # state in this delivery copy, never the checked report.
                    payload = src.read(item)
                    if b"tabSelected" in payload:
                        worksheet = ET.fromstring(payload, ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
                        expected[key] = (True, _data_hash(worksheet))
                        for view in worksheet.iter(tag("sheetView")):
                            if view.get("workbookViewId", "0") == "0":
                                view.attrib.pop("tabSelected", None)
                        payload = ET.tostring(worksheet, encoding="utf-8", xml_declaration=True)
                    else:
                        expected[key] = (False, hashlib.sha256(payload).digest())
                    dest.writestr(key, payload)
                    continue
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
            with dest.open("xl/" + part, "w", force_zip64=True) as status:
                _sheet(status, manifest, branch, rows, tabs, common)
    with ZipFile(path) as check:
        if set(check.namelist()) != expected_parts or len(check.namelist()) != len(expected_parts):
            raise PlanError("The delivered workbook could not be read back.")
        # Reading every member to EOF also verifies every ZIP CRC. Compare
        # worksheet bytes, or just sheetData where selection markers changed.
        for item in check.namelist():
            changed, original = expected.get(item, (False, None))
            if changed:
                copied = _data_hash(xml(check, item))
            else:
                with check.open(item) as part_stream:
                    copied = hashlib.file_digest(part_stream, "sha256").digest()
            if original is not None and copied != original:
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

    common = _common_issues(manifest)
    read_error = any(i.get("category") == "source_processing" for i in common)
    top = page("Start here", (36, 44, 32, 16, 16, 16, 55), "A5")
    append(top, ["GET IT TAXED" if files else "GET IT TAXED   /   REVIEW LIST",
                 _label(manifest["status"]), MODES[manifest["execution_mode"]]], True)
    append(top, ["Prepared", manifest["finished_at"], "Source files", manifest["summary"]["source_files"]])
    if files:
        append(top, ["Open a filled template", "Each branch has its own figures.", "See the Results tabs for all cells."])
    else:
        append(top, ["No values to display", "Check the reasons below before using this run.", "See Details for full records."])
    append(top, ["Company", "Branch", "Status", "Filled", "Review", "No matches", "Open workbook" if files else "Next step"], True)
    count = 0
    checks = {}
    def collect(scope, issues):
        for issue in issues:
            reason = issue.get("reason") or "See Details for the full check."
            label, action = _review(issue.get("category"), reason, read_error)
            checks.setdefault((scope, label), (action, reason))

    collect("Whole run", common)
    for branch in manifest["branches"]:
        company, location = (branch["scope"].get(k) or "" for k in ("company", "branch"))
        summary = branch["summary"]
        filename = files.get(branch["index"])
        rows = projections.get(branch["index"], ()) if branch.get("report", True) else ()
        issues = branch.get("issues", ())
        categories = _cell_categories(issues)
        scope = f"#{branch['index']+1} {company} {location}".strip()
        collect(scope, issues)
        filled = _filled(rows)
        hint = "See checks below and the Results tabs."
        if not filename:
            if summary.get("no_matching_cells") and not summary.get("unresolved_cells"):
                hint = "No matching records. Check the selection and period."
            elif summary.get("verified_cells") and not summary.get("unresolved_cells"):
                hint = "The checked cells are blank. See the Results tabs."
            elif not rows:
                hint = "See the checks below or open Details."
                if not issues and not common:
                    collect(scope, [{"category": "no_audit_outputs", "reason": "No output cells were identified."}])
        append(top, [company, location, _label(branch["status"]), filled,
                     summary.get("unresolved_cells"), summary.get("no_matching_cells"), filename or hint], link=filename)
        for sheet, address, outcome, value, reason in rows:
            if count % 1000000 == 0:
                tab = page(f"Results {count // 1000000 + 1}", (32, 34, 30, 12, 30, 32, 70, 90), "C2")
                append(tab, ["Company", "Branch", "Template tab", "Cell", "Status", "Checked value", "Notes", "Next step"], True)
            label, action = _outcome(outcome, value, reason, categories.get((sheet, address)), read_error)
            append(tab, [company, location, sheet, address, label, value if outcome == "verified" else None, reason, action])
            count += 1
            if count % 1000000 == 0:
                tab.auto_filter.ref = "A1:H1000001"
    if count % 1000000:
        tab.auto_filter.ref = f"A1:H{count % 1000000 + 1}"
    if checks:
        append(top, ["Scope", "Check", "First reason for each check", "", "", "", "Next step"], True)
        for index, ((scope, label), (action, reason)) in enumerate(checks.items()):
            if index + len(manifest["branches"]) >= 1048570:
                append(top, ["See Details for the remaining checks."])
                break
            append(top, [scope, label, reason, None, None, None, action])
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
    common = _common_issues(manifest)
    files = {}
    filled_cells = 0
    with tempfile.TemporaryDirectory(dir=root, prefix=".preparing-") as temp:
        stage = Path(temp)
        for branch in manifest["branches"]:
            if not branch["report"]:
                continue
            index = branch["index"]
            rows = projections[index]
            filled = _filled(rows)
            if not filled:
                # The authoritative audit copy remains under Details. A checked
                # empty selection or the removal of old data isn't a filled file.
                _template(None, branch, manifest, rows, common)
                continue
            filled_cells += filled
            suffix = Path(branch["report"]).suffix
            suffix = ".xlsx" if suffix == ".xltx" else suffix
            label = "Verified" if branch["status"] == "verified" else "Partial"
            filename = f"{index+1:03d} - Filled template - {label}{suffix}"
            _template(stage / filename, branch, manifest, rows, common)
            files[index] = filename
        if len(manifest["branches"]) != 1 or not files:
            kind = "summary" if files else "review"
            first = ("00 - Audit results - " + ("Verified" if manifest["status"] == "verified" else "Partial") + ".xlsx"
                     if files else "00 - Review list - No verified values.xlsx")
            _overview(stage / first, manifest, files, projections)
        else:
            kind = "template"
            first = next(iter(files.values()))
        hashes = {}
        for name in {first, *files.values()}:
            path = stage / name
            if path.resolve(strict=True) != path:
                raise PlanError("An Excel results file was redirected.")
            hashes[name] = digest_file(path)
        recheck()
        if os.path.lexists(target) or stage.resolve() != stage:
            raise PlanError("The results folder is occupied. No files were replaced.")
        stage.rename(target)
    return {"result_dir": str(target), "result_workbook": str(target / first), "result_kind": kind,
            "filled_cells": filled_cells, "result_sha256": hashes,
            "filled_templates": [str(target / name) for name in files.values()]}
