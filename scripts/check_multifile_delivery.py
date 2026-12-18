"""Reopen synthetic multi-file reports in all modes with and without authorized rounding."""
from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import tempfile
import time
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

if __package__:
    from . import bounded_workbook_checks as bounded, universal_acceptance as protocol
else:
    import bounded_workbook_checks as bounded
    import universal_acceptance as protocol

check = protocol.check


def make_case(root, files, rows, scenario):
    case = bounded.fixture(root, "prefilled", 0, 1)
    case["file"].unlink()
    case.update(all_files=True, round_cents=scenario == "authorized")
    if case["round_cents"]:
        book = load_workbook(case["template"])
        instruction = "Write sum of Sales; round to 2 decimal places half up in H11"
        case["declarations"]["A1"] = book.active["A1"] = instruction
        case["template"].unlink()
        protocol.save_template(book, case["template"])

    cents = 0
    inputs = [case["template"]]
    extra = Decimal(0) if scenario == "exact" else Decimal("0.00500000000000001")
    for batch in range(files):
        book = Workbook()
        sheet = book.active
        sheet.title = "Sales rows"
        sheet.append(["Sales", "Parcel"])
        amounts = []
        for j in range(rows):
            units = (batch * 19 + j * 29) % 20003 - 5000
            cents += units
            amount = Decimal(units).scaleb(-2)
            if batch == j == 0:
                amount += extra
            amounts.append(amount)
            # A preformatted numeric literal keeps the fixture independent of
            # binary float conversion in the workbook writer.
            sheet.append([format(amount, "f"), f"P{j % 100}"])
            sheet.cell(j + 2, 1).data_type = "n"
        sheet.add_table(Table(displayName="Transactions", ref=f"A1:B{rows+1}"))
        path = case["source"] / f"part-{batch}.xlsx"
        protocol.save_template(book, path)
        with ZipFile(path) as archive:
            xml = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            check([Decimal(v.text) for v in xml.findall(".//{*}v")] == amounts, "Source XML lost precision")
        inputs.append(path)
    total = Decimal(cents).scaleb(-2) + extra
    if scenario == "withhold":
        check(len(total.as_tuple().digits) > 15, "Expected an inexact Excel total")
        total = None
    elif case["round_cents"]:
        total = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    expected = {case["targets"][0]: total, case["targets"][1]: Decimal(files * rows),
                case["formula"]: None if total is None else total * 2}
    return case, expected, inputs


def run(root, files, rows, scenario):
    case, expected, inputs = make_case(root, files, rows, scenario)
    before = [protocol.digest(path) for path in inputs]
    original = protocol.provider_answer

    def reply(message, fixture):
        if "proposed_operation" in message:
            return {"accepted": True, "issues": []}
        if "original_operation" in message:
            return {"operation": message["original_operation"]}
        return original(message, fixture)

    with patch.object(protocol, "provider_answer", reply), protocol.local_provider(case) as (port, observed), \
            protocol.host(root / "state") as call:
        protocol.configure(call, port)
        for mode in bounded.MODES:
            previous = observed["requests"]
            started = call("audit.start", template_path=str(case["template"]), source_path=str(case["source"]),
                           output_dir=str(root / mode), execution_mode=mode, guided_output=True)
            deadline = time.monotonic() + 300
            while (record := call("audit.status", run_id=started["run_id"]))["invocation_active"]:
                if time.monotonic() >= deadline:
                    call("audit.cancel", run_id=started["run_id"])
                    raise TimeoutError(mode)
                time.sleep(.1)
            check(record["execution_mode"] == mode and not observed["errors"], observed["errors"])
            if mode != "hybrid" or scenario != "withhold":
                check((observed["requests"] > previous) == (mode == "agentic"), "Unexpected provider use")
            partial = scenario == "withhold"
            check(record["status"] == ("partial" if partial else "verified"), str(record["issues"])[:500])
            check(record["summary"]["source_files"] == files, "Missing input file")
            check(record["filled_cells"] == (1 if partial else 3), "Incorrect verified count")
            report, = record["reports"]
            delivery = Path(record["result_workbook"])
            check(record["result_sha256"][delivery.name] == protocol.digest(delivery), "Delivery hash mismatch")
            bounded.verify_file(Path(report), case, expected, guided=False)
            bounded.verify_file(delivery, case, expected, guided=True)
            if partial:
                book = load_workbook(delivery, data_only=True)
                try:
                    row = next(r for r in book["Audit status"].values if r[:2] == (case["sheet"], case["targets"][0]))
                    check("15 significant digits" in row[3], "Original precision warning was lost")
                finally:
                    book.close()
            check([protocol.digest(path) for path in inputs] == before, "An original input changed")
            print(scenario, mode, record["status"], expected, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=31)
    parser.add_argument("--rows", type=int, default=1000)
    args = parser.parse_args()
    if args.files < 2 or not 1 <= args.rows < 1048576:
        parser.error("Use at least two files and a valid worksheet row count.")
    with tempfile.TemporaryDirectory() as work:
        for name in ("exact", "withhold", "authorized"):
            run(Path(work) / name, args.files, args.rows, name)
