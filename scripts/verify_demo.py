"""Independent synthetic acceptance oracle; bind installed results to the tested run."""
import json
import re
import sys
from decimal import Decimal
from pathlib import Path
from openpyxl import load_workbook


def select_demo_record(root):
    root = Path(root)
    receipt_path = root / "desktop-integration.json"
    if receipt_path.exists():
        # Both native desktops explicitly record the demonstration run before
        # exercising UI bindings that can start later, intentionally failed runs.
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        audit = receipt.get("audit")
        assert isinstance(audit, dict), "Desktop receipt lacks its tested audit"
        identity = audit.get("run_id")
        assert isinstance(identity, str) and re.fullmatch(r"[a-f0-9]{32}", identity), "Invalid desktop audit identity"
        path = root / "runs" / identity / "run.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        assert record.get("run_id") == identity and record.get("demonstration") is True, "Desktop receipt does not identify a real demonstration"
        for field in ("status", "reports", "summary"):
            assert record.get(field) == audit.get(field), f"Saved audit differs from desktop receipt: {field}"
        return record

    # CLI demonstration has no desktop receipt. Select the most recent actual
    # demonstration, NOT the most recent success. A failed demo must still fail.
    records = [json.loads(p.read_text(encoding="utf-8")) for p in (root / "runs").glob("*/run.json")]
    demos = [r for r in records if r.get("demonstration") is True]
    assert demos, "No demonstration run produced"
    return max(demos, key=lambda r: (r["created_at"], r["run_id"]))


def verify(root):
    record = select_demo_record(root)
    assert record["status"] == "verified", record
    assert record["summary"]["repairs"] == 0
    assert record["summary"]["branches"] == 2
    assert len(record["reports"]) == 2
    expected = {"East": ("300.30", "150.15"), "West": ("550.55", "275.275")}
    seen = set()
    for path in record["reports"]:
        matches = [branch for branch in expected if f"-{branch}-" in Path(path).name]
        assert len(matches) == 1, f"Unexpected synthetic report identity: {path}"
        branch = matches[0]
        assert branch not in seen, f"Duplicate synthetic branch: {branch}"
        seen.add(branch)
        book = load_workbook(path, data_only=True)
        formulas = None
        try:
            assert book["Summary"]["B1"].value == 2
            assert Decimal(str(book["Summary"]["B2"].value)) == Decimal(expected[branch][0])
            assert Decimal(str(book["Summary"]["B3"].value)) == Decimal(expected[branch][1])
            assert len(list(book["Selected transactions"].iter_rows(min_row=3))) == 2
            formulas = load_workbook(path, data_only=False)
            assert formulas["Summary"]["B3"].value == "=B2/B1"
        finally:
            book.close()
            if formulas is not None:
                formulas.close()
    assert seen == set(expected)
    print("Independent XLSX acceptance: both branch totals, counts, mean values and preserved formulas passed; zero repairs.")


if __name__ == "__main__":
    verify(sys.argv[1])
