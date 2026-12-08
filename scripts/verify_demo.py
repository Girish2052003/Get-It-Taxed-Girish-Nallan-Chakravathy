"""Independent acceptance oracle: inspect emitted Excel values and formulas."""
import json
import sys
from decimal import Decimal
from pathlib import Path
from openpyxl import load_workbook

root = Path(sys.argv[1])
runs = sorted((root / "runs").glob("*/run.json"), key=lambda p:p.stat().st_mtime)
assert runs, "No demonstration run produced"
record = json.loads(runs[-1].read_text(encoding="utf-8"))
assert record["status"] == "verified", record
assert record["summary"]["repairs"] == 0
assert len(record["reports"]) == 2
for path in record["reports"]:
    book = load_workbook(path, data_only=True)
    branch = "East" if "-East-" in path else "West"
    expected = {"East": ("300.30", "150.15"), "West": ("550.55", "275.275")}[branch]
    assert book["Summary"]["B1"].value == 2
    assert Decimal(str(book["Summary"]["B2"].value)) == Decimal(expected[0])
    assert Decimal(str(book["Summary"]["B3"].value)) == Decimal(expected[1])
    assert len(list(book["Selected transactions"].iter_rows(min_row=3))) == 2
    assert load_workbook(path, data_only=False)["Summary"]["B3"].value == "=B2/B1"
print("Independent XLSX acceptance: both branch totals, counts, mean values and preserved formulas passed; zero repairs.")
