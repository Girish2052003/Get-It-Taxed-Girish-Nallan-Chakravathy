"""Synthetic, deterministic demonstration. Never used to interpret customer data."""
import csv
import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from .config import atomic_json
from .workbooks import inspect_template
from .requirements import make_manifest
from .relation_schema import schema_family_id


def create_demo(directory):
    root = Path(directory).resolve()
    source = root / "SOURCE" / "nested" / "exports"
    source.mkdir(parents=True, exist_ok=True)
    template = root / "Example_Master.xlsx"
    workbook = Workbook()
    settings = workbook.active
    settings.title = "Scope and instructions"
    settings.append(["Example audit settings", "Value"])
    settings.append(["Company", "Example Trading"])
    settings.append(["Sample period", "2026-04-01 to 2026-06-30"])
    settings.append(["Requirement", "Include transactions with Quantity > 25. Preserve all records; no deduplication. Source row 1 contains column headings, not a transaction."])
    settings.append(["Branches", "Discover from applicable source records and report separately."])
    transactions = workbook.create_sheet("Selected transactions")
    transactions.append(["Transactions with Quantity > 25"])
    transactions.append(["Reference", "Units", "Net value"])
    transactions.append([None, None, None])
    for cell in transactions[3]:
        cell.fill = PatternFill("solid", fgColor="E8F3ED")
    summary = workbook.create_sheet("Summary")
    summary.append(["Count of selected transactions", None])
    summary.append(["Total net value", None])
    summary.append(["Mean net value", "=B2/B1"])
    summary.append(["Observation", None])
    for sheet in workbook:
        sheet.column_dimensions["A"].width = 45
        sheet.column_dimensions["B"].width = 38
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="164B3C")
    for row in (1, 2, 4):
        summary.cell(row, 2).fill = PatternFill("solid", fgColor="E8F3ED")
    workbook.save(template)
    fields = ["Company", "Branch", "Date", "Transaction", "Quantity", "Amount"]
    records = [
        ["Example Trading", "East", "2026-05-01", "E-001", "25", "99.99"],
        ["Example Trading", "East", "2026-05-02", "E-002", "26", "100.10"],
        ["Example Trading", "East", "2026-06-02", "E-003", "50", "200.20"],
        ["Example Trading", "West", "2026-05-04", "W-001", "51", "250.25"],
        ["Example Trading", "West", "2026-05-05", "W-002", "60", "300.30"],
        ["Example Trading", "East", "2026-07-01", "OUT-PERIOD", "80", "999.99"],
        ["Different Company", "East", "2026-05-01", "OTHER-COMPANY", "80", "999.99"],
    ]
    with (source / "transactions.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(fields)
        writer.writerows(records)
    inspected = inspect_template(str(template))
    requirement = [{"sheet": "Scope and instructions", "cell": "B4", "text": settings["B4"].value}]
    common = {"relation": {"type": "family", "family_id": schema_family_id({"columns": fields}),
                          "header": {"mode": "header", "row": 1,
                                     "cells": [{"column": column, "value": name} for column, name in enumerate(fields, 1)],
                                     "requirement": requirement[0]}},
              "filters": [{"field": "Quantity", "op": "gt", "value": "25"}],
              "scope_fields": {"company": "Company", "branch": "Branch", "date": "Date"},
              "deduplicate": False}
    tasks = [
        {"id": "Selected transactions!A3", "sheet": "Selected transactions", "target": "A3", "kind": "table", "depends_on": [], "requirement_refs": requirement,
         "operation": {**common, "type": "table", "include_headers": False, "columns": [{"heading": "Reference", "field": "Transaction"}, {"heading": "Units", "field": "Quantity", "value_type": "decimal"}, {"heading": "Net value", "field": "Amount", "value_type": "decimal"}]}},
        {"id": "Summary!B1", "sheet": "Summary", "target": "B1", "kind": "aggregate", "depends_on": [], "requirement_refs": requirement,
         "operation": {**common, "type": "aggregate", "aggregate": "count"}},
        {"id": "Summary!B2", "sheet": "Summary", "target": "B2", "kind": "aggregate", "depends_on": [], "requirement_refs": requirement,
         "operation": {**common, "type": "aggregate", "aggregate": "sum", "field": "Amount"}},
        {"id": "Summary!B4", "sheet": "Summary", "target": "B4", "kind": "observation", "depends_on": ["Summary!B1", "Summary!B2"], "requirement_refs": requirement,
         "operation": {"type": "observation", "text": "{count} transactions met the threshold; their net value is {amount}.", "variables": {"count": "Summary!B1", "amount": "Summary!B2"}}},
    ]
    targets = {(t["sheet"], t["target"]): t["id"] for t in tasks}
    # This projected row is an output region, including its non-anchor cells.
    for cell in ("B3", "C3"):
        targets[("Selected transactions", cell)] = "Selected transactions!A3"
    cells = []
    for sheet in inspected["sheets"]:
        for cell in sheet["cells"]:
            key = (sheet["name"], cell["address"])
            entry = {"sheet": key[0], "cell": key[1], "kind": "static" if cell.get("value") not in (None, "") else "blank",
                     "reason": "Preserve the synthetic example's original heading or formatting."}
            if key in targets:
                entry.update({"kind": "output", "task_id": targets[key], "reason": "Requested, source-supported audit output."})
            if cell.get("formula"):
                entry.update({"kind": "unresolved", "reason": "Existing formula will be parsed into the execution graph."})
            cells.append(entry)
    plan = {"version": 1, "template_sha256": inspected["sha256"], "scope": {"company": "Example Trading", "aliases": [], "branches": [],
            "period_start": "2026-04-01", "period_end": "2026-06-30", "metadata": {}}, "cells": cells, "tasks": tasks, "issues": []}
    # This fixture's acceptance requirements are authored independently of its
    # task generation. They are never used to interpret customer workbooks.
    descriptions = [("Selected transactions", "A3", "table", "A1"),
                    ("Summary", "B1", "count", "A1"), ("Summary", "B2", "sum", "A2"),
                    ("Summary", "B4", "observation", "A4")]
    requirements = []
    for sheet, target, metric, cited in descriptions:
        refs = [*requirement, {"sheet": sheet, "cell": cited, "text": workbook[sheet][cited].value}]
        requirements.append({"sheet": sheet, "target": target, "metric": metric, "refs": refs,
                             "description": workbook[sheet][cited].value})
        if metric == "table":
            columns = []
            for loc, heading in (("A2","Reference"),("B2","Units"),("C2","Net value")):
                ref = {"sheet":sheet,"cell":loc,"text":workbook[sheet][loc].value}
                columns.append({"heading":heading,"role":"value","refs":[ref]})
                refs.append(ref)
            requirements[-1]["output_columns"] = columns
        next(t for t in tasks if t["sheet"] == sheet and t["target"] == target)["requirement_refs"] = refs
    plan["requirement_manifest"] = make_manifest(inspected, requirements)
    plan_path = root / "example-plan.json"
    atomic_json(plan_path, plan)
    atomic_json(root / "expected-results.json", {"East": {"count": "2", "amount": "300.30", "mean": "150.15"},
                                               "West": {"count": "2", "amount": "550.55", "mean": "275.275"}})
    return {"template_path": str(template), "source_path": str(root / "SOURCE"), "output_dir": str(root / "Reports"), "plan_path": str(plan_path)}
