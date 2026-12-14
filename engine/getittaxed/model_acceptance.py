"""Known-answer checks for the optional, configured-model synthetic audit."""

from collections import Counter
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from openpyxl import load_workbook

from .demo import create_demo


# This oracle belongs only to the fixture. The engine never supplies it to a
# planner/verifier as an instruction or adds it to the indexed source directory.
_EXPECTED = {
    "East": {
        "count": 2,
        "total": "300.30",
        "mean": "150.15",
        "rows": [("E-002", 26, "100.10"), ("E-003", 50, "200.20")],
    },
    "West": {
        "count": 2,
        "total": "550.55",
        "mean": "275.275",
        "rows": [("W-001", 51, "250.25"), ("W-002", 60, "300.30")],
    },
}


def start_sample(app):
    paths = create_demo(Path(app.data_dir) / "model-samples" / uuid4().hex)
    paths.pop("plan_path")
    return app.start({**paths, "execution_mode": "agentic"}, model_acceptance=True)


def _problem(reason, **location):
    return {"category": "model_sample_mismatch", "reason": reason, **location}


def check_sample_scopes(branches):
    observed = Counter((b.get("scope", {}).get("company"), b.get("scope", {}).get("branch")) for b in branches)
    expected = Counter(("Example Trading", key) for key in _EXPECTED)
    if observed != expected:
        return [
            _problem(
                "The synthetic sample requires exactly one saved report for each of its East and West branches."
            )
        ]
    return []


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    return Decimal(str(value))


def check_saved_branch(scope, report_path, entries):
    branch = scope.get("branch")
    if branch not in _EXPECTED or scope.get("company") != "Example Trading":
        return [_problem("Saved report has an unexpected synthetic company or branch.", branch=branch)]
    expected = _EXPECTED[branch]
    issues = []

    def fail(reason, sheet, cell):
        issues.append(_problem(reason, sheet=sheet, cell=cell, branch=branch))

    statuses = {(c["sheet"], c["cell"]): c.get("status") for c in entries}
    for key in [("Summary", f"B{row}") for row in (1, 2, 3, 4)] + [
        ("Selected transactions", f"{col}{row}") for row in (3, 4) for col in "ABC"
    ]:
        if statuses.get(key) != "verified":
            fail("A required sample output lacks verified accountability.", *key)
    if any(c.get("status") == "unresolved" for c in entries):
        issues.append(_problem("The synthetic sample has unresolved output cells.", branch=branch))
    try:
        book = load_workbook(report_path, read_only=True, data_only=True)
        try:
            summary = book["Summary"]
            for row, metric in enumerate(("count", "total", "mean"), 1):
                loc = f"B{row}"
                if _number(summary[loc].value) != Decimal(str(expected[metric])):
                    fail(
                        f"The saved {metric} differs from the independently expected synthetic result.",
                        "Summary",
                        loc,
                    )
            observation = summary["B4"].value
            if not isinstance(observation, str) or not observation.strip():
                fail("The required synthetic observation is empty.", "Summary", "B4")
            found = []
            for row in book["Selected transactions"].iter_rows(min_row=3, values_only=True):
                if any(v is not None for v in row):
                    if len(row) < 3 or any(v is not None for v in row[3:]):
                        fail("The saved synthetic detail has unexpected columns.", "Selected transactions", "A3")
                        break
                    found.append((row[0], _number(row[1]), _number(row[2])))
            required = [(ident, Decimal(units), Decimal(amount)) for ident, units, amount in expected["rows"]]
            if Counter(found) != Counter(required):
                fail(
                    "The saved detail rows, units or net amounts differ from the expected synthetic population.",
                    "Selected transactions",
                    "A3",
                )
        finally:
            book.close()
        formulas = load_workbook(report_path, read_only=True, data_only=False)
        try:
            if formulas["Summary"]["B3"].value != "=B2/B1":
                fail("The original mean formula was not preserved in the saved sample.", "Summary", "B3")
        finally:
            formulas.close()
    except Exception as exc:
        issues.append(_problem(f"Could not independently read the saved synthetic report: {exc}", branch=branch))
    return issues
