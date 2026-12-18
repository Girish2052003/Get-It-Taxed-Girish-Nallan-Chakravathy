"""Enumerate a finite XLSX input domain through the desktop's real engine protocol.

The only fake is the local model. It returns plans and repeats the original
operation for repairs. It never supplies results. The oracle uses integer cents.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import time
from collections import Counter
from decimal import Decimal
from itertools import product
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

if __package__:
    from . import source_identity, universal_acceptance as protocol
else:
    import source_identity
    import universal_acceptance as protocol

CENTS = (-1, 0, 1, None)
MODES = ("deterministic", "hybrid", "agentic")
LAYOUTS = ("blank", "prefilled")
DOMAIN = tuple(product(LAYOUTS, CENTS, CENTS))
check = protocol.check


def fixture(root, layout, left, right):
    """Two rows, including exact duplicates. The nonblank ID preserves missing amounts."""
    root.mkdir()
    folder = root / "source" / "nested"
    folder.mkdir(parents=True)
    stale = layout == "prefilled"
    heading, total, count, formula = (("Sales", "H11", "C6", "E7") if stale
                                      else ("Amount", "B5", "F9", "J3"))
    source = Workbook()
    source.active.title = "Entries"
    source.active.append([heading, "Parcel"] if stale else ["Parcel", heading])
    for raw in (left, right):
        amount = Decimal(raw).scaleb(-2) if raw is not None else None
        source.active.append([amount, "X"] if stale else ["X", amount])
    source.active.add_table(Table(displayName="Shipments", ref="A1:B3"))
    source_path = folder / ("changed.xlsx" if stale else "records.xlsx")
    protocol.save_template(source, source_path)

    template = Workbook()
    sheet = template.active
    sheet.title = "Rolling Totals" if stale else "Schedule"
    declarations = {"A1": f"Write sum of {heading} in {total}", "A2": f"Write count of rows in {count}"}
    for address, instruction in declarations.items():
        sheet[address] = instruction
    sheet[total].number_format = "0.00"
    if stale:
        sheet[total] = 9999
    sheet[formula] = f"={total}*2"
    template_path = root / "instructions.xlsx"
    protocol.save_template(template, template_path)
    return {"sheet": sheet.title, "heading": heading, "targets": [total, count], "formula": formula,
            "declarations": declarations, "template": template_path, "file": source_path,
            "source": root / "source"}


def oracle(case, left, right):
    total, count = case["targets"]
    value = None if left is None or right is None else left + right
    return {total: None if value is None else Decimal(value).scaleb(-2), count: Decimal(2),
            case["formula"]: None if value is None else Decimal(2 * value).scaleb(-2)}


def verify_file(path, case, expected, *, guided):
    """Read both the Excel formula and its stored result, without recalculation."""
    total, _ = case["targets"]
    formula = case["formula"]
    book = load_workbook(path, data_only=False)
    try:
        tabs = [case["sheet"]] + (["Audit status"] if guided else [])
        check(book.sheetnames == tabs, f"Unexpected workbook tabs: {book.sheetnames}")
        sheet = book[case["sheet"]]
        for address, instruction in case["declarations"].items():
            check(sheet[address].value == instruction, f"Changed instruction at {address}")
        check(sheet[formula].value == f"={total}*2", "Formula text changed")
        check(sheet[total].number_format == "0.00", "Amount format changed")
        if guided:
            label = "Partial" if expected[total] is None else "Verified"
            check(book["Audit status"]["B1"].value.startswith(label), "Incorrect workbook status")
    finally:
        book.close()

    # Each generated template has just one worksheet, retained at sheet1.xml.
    with ZipFile(path) as archive:
        xml = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    stored = {}
    seen = set()
    for cell in xml.findall(".//{*}c"):
        pos = cell.get("r")
        check(pos not in seen, f"Duplicate coordinate {pos}")
        seen.add(pos)
        if pos in case["declarations"]:
            continue
        check(pos in expected, f"Unexpected cell {pos}")
        check((cell.find("{*}f") is not None) == (pos == formula), f"Unexpected formula state at {pos}")
        value = cell.findtext("{*}v")
        check(cell.get("t", "n") == "n", f"Non-numeric output at {pos}")
        if value:
            stored[pos] = Decimal(value)
    required = {key: value for key, value in expected.items() if value is not None}
    check(stored == required, f"Workbook values or formula caches differ: {stored} vs {required}")


def verify_run(call, case, expected, record, missing_cells):
    status = "partial" if missing_cells else "verified"
    check(record["status"] == status, (record["status"], record.get("issues", [])[:1]))
    check(record.get("result_kind") == "template" and len(record["reports"]) == 1, "Missing branch template")
    report = Path(record["reports"][0])
    delivery = Path(record["result_workbook"])
    check(record["filled_templates"] == [str(delivery)], "Unexpected delivered template list")
    check(record["result_sha256"][delivery.name] == protocol.digest(delivery), "Delivery hash mismatch")
    filled = 1 if missing_cells else 3
    summary = record["summary"]
    check((summary["required_cells"], summary["verified_cells"], summary["unresolved_cells"],
           summary["no_matching_cells"], record["filled_cells"]) == (3, filled, 3 - filled, 0, filled), summary)
    check(0 <= summary["repairs"] <= (3 if missing_cells else 0), "Unexpected repair budget")
    if missing_cells:
        by_category = {i["category"] for i in record["issues"]}
        check({"missing", "dependency_blocked"} <= by_category, by_category)
        receipt, = [i["evidence"] for i in record["issues"] if "evidence" in i and i["category"] == "missing"]
        check(receipt["matching_records"] == 2 and receipt["missing_records"] == len(missing_cells),
              "Wrong missing row count")
        check([item["cell"] for item in receipt["missing_locations"]] == missing_cells, "Wrong source cells")
        check(receipt["other_catalog_tables_not_examined"] == 0, "A consumed table was reported as unexamined")
    else:
        check(not record["issues"], "Verified workbook has outstanding issues")

    review = call("audit.review", run_id=record["run_id"], report_path=str(report))
    cells = {entry["cell"]: entry for entry in review["items"]}
    check(review["total"] == len(cells) == 3 and set(cells) == set(expected), "Wrong ledger coverage")
    for pos, value in expected.items():
        entry = cells[pos]
        check(entry["sheet"] == case["sheet"], f"Wrong target sheet for {pos}")
        check(entry["status"] == ("unresolved" if value is None else "verified"), f"Wrong receipt at {pos}")
        if pos in case["targets"]:
            check(entry["sources"] == [{"name": case["file"].name, "sheet": "Entries",
                                        "count": 2, "first_rows": [2, 3]}], f"Wrong row lineage for {pos}")
    verify_file(report, case, expected, guided=False)
    verify_file(delivery, case, expected, guided=True)
    return {"status": status, "filled": filled, "repairs": summary["repairs"],
            "report_sha256": protocol.digest(report), "delivery_sha256": protocol.digest(delivery)}


def run_cases(root, cases=DOMAIN):
    """Share the sidecar only. Every instance gets a fresh audit and destination."""
    results = []
    declaration = {}
    plan = protocol.provider_answer

    def reply(message, fixture_data):
        if "proposed_operation" in message:
            return {"accepted": True, "issues": []}
        if "original_operation" in message:
            return {"operation": message["original_operation"]}
        return plan(message, fixture_data)

    # Extend only the scripted HTTP fixture. The engine is a separate process.
    with patch.object(protocol, "provider_answer", reply), protocol.local_provider(declaration) as (port, observed), \
            protocol.host(root / "state") as call:
        protocol.configure(call, port)
        for index, (layout, left, right) in enumerate(cases):
            folder = root / f"case-{index}"
            case = fixture(folder, layout, left, right)
            declaration.update(case)
            expected = oracle(case, left, right)
            column = "A" if layout == "prefilled" else "B"
            missing = [f"{column}{row}" for row, amount in enumerate((left, right), 2) if amount is None]
            inputs = [case["template"], case["file"]]
            hashes = [protocol.digest(path) for path in inputs]
            for mode in MODES:
                before = observed["requests"]
                started = call("audit.start", template_path=str(case["template"]), source_path=str(case["source"]),
                               output_dir=str(folder / mode), execution_mode=mode, guided_output=True)
                deadline = time.monotonic() + 150
                while True:
                    record = call("audit.status", run_id=started["run_id"])
                    if not record["invocation_active"]:
                        break
                    if time.monotonic() >= deadline:
                        call("audit.cancel", run_id=started["run_id"])
                        raise TimeoutError(f"{mode} did not finish in time")
                    time.sleep(.075)
                requests = observed["requests"] - before
                check(not observed["errors"], observed["errors"])
                check(record["execution_mode"] == mode, "Mode changed")
                check([protocol.digest(path) for path in inputs] == hashes, "An original input changed")
                if mode == "agentic":
                    check(requests > 0, "The agentic planner skipped the provider")
                elif mode == "deterministic" or not missing:
                    check(requests == 0, "Unexpected provider use")
                try:
                    row = verify_run(call, case, expected, record, missing)
                except Exception as error:
                    raise AssertionError(f"{mode}, {layout}, cents {(left, right)}: {error}") from error
                results.append({**row, "layout": layout, "mode": mode, "cents": [left, right],
                                "requests": requests, "template_sha256": hashes[0], "source_sha256": hashes[1]})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--frozen-commit", help="Require a clean checkout at this exact commit")
    args = parser.parse_args()
    check(not args.output.exists(), "Use a new receipt path for each run")
    source = source_identity.capture()
    if args.frozen_commit:
        check(source["git_head"] == args.frozen_commit, "Source differs from frozen commit")
        check(not subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all"],
                                          cwd=source_identity.ROOT),
              "The frozen candidate must have no local changes")
    with tempfile.TemporaryDirectory() as work:
        results = run_cases(Path(work))
    counts = Counter(row["status"] for row in results)
    check(counts == {"verified": 54, "partial": 42}, counts)
    check(len({(r["mode"], r["layout"], *r["cents"]) for r in results}) == 96, "Missing or duplicate cases")
    check(source == source_identity.capture(), "Source changed during the matrix")
    receipt = {"schema_version": 1, "status": "passed", "source_commit": source["git_head"],
               "source_bundle_sha256": source["bundle_sha256"], "source_unchanged": True,
               "provider": "scripted_loopback", "cases": len(results), **counts, "results": results}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(receipt, file, indent=2, allow_nan=False)
        file.write("\n")
    print(f"Checked {len(results)} synthetic audits: {counts['verified']} verified, {counts['partial']} partial.")


if __name__ == "__main__":
    main()
