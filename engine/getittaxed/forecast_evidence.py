"""Portable forecast receipts, independent scoring and read-after-write XLSX checks."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from itertools import chain
from decimal import Decimal as D, ROUND_HALF_EVEN
from fractions import Fraction
from pathlib import Path

from .paths import normalize_system_path, within_protected_path


def available_forecast_bytes(memory_mb):
    """Admission ceiling from the selected budget, address space and OS headroom."""
    from .hardware import _measure_resources
    available = _measure_resources()["memory"]["available_bytes"]
    return min(memory_mb * 1024**2, sys.maxsize, available if available is not None else sys.maxsize)


def digest(value):
    content = json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def number(value):
    if (type(value) not in (str, int) or len(str(value)) > 100 or
            not str(value).isascii() or any(char not in "+-.0123456789" for char in str(value))):
        raise ValueError("Use a decimal string or integer for numeric input.")
    raw = str(value).lstrip("+-").split(".")
    if len(raw[0]) > 48 or (len(raw) > 1 and len(raw[1]) > 24):
        raise ValueError("Observation exceeds 48 integer or 24 fractional digits.")
    try:
        return D(value)
    except ArithmeticError as exc:
        raise ValueError("Invalid decimal input.") from exc


def rounded(value, places):
    return value.quantize(D(1).scaleb(-places), rounding=ROUND_HALF_EVEN)


def display(value, places=8):
    text = format(rounded(value, places), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def verify_row_counts(observed, lineage, rolling_days=0):
    """Reconcile counts. Overlapping windows may reuse a row only on consecutive dates."""
    if not isinstance(lineage, list) or len(lineage) != len(observed):
        raise ValueError("Count observations require verified row lineage for each period.")
    seen = {}
    for i, (period, row) in enumerate(zip(observed, lineage)):
        refs = row.get("evidence") if isinstance(row, dict) else None
        if (not refs or not isinstance(refs, list) or period["date"] != row.get("date")
                or type(row.get("lines")) is not int or len(refs) != row["lines"]
                or Fraction(period["value"]) != len(refs)):
            raise ValueError("Count observations do not match dated row membership.")
        for ref in refs:
            if not isinstance(ref, str) or not ref:
                raise ValueError("Each physical row requires a source reference.")
            if ref in seen:
                first, previous = seen[ref]
                if previous != i - 1 or i - first >= rolling_days:
                    raise ValueError("Physical row reuse exceeds the declared window overlap.")
            else:
                first = i
            seen[ref] = first, i


def score(errors):
    """Report one-step metrics in original units. Never divide by observed zero."""
    return {"mae": display(sum(map(abs, errors)) / len(errors)),
            "rmse": display((sum(e * e for e in errors) / len(errors)).sqrt()),
            "bias": display(sum(errors) / len(errors)), "windows": len(errors)}


def verify_scores(observed, folds, report, *, lead=1, predictor="prediction"):
    """Reconstruct metrics with integer fractions from serialized, dated values.

    Verify the nearest eight-decimal RMS by squaring the allowed bounds. This
    intentionally does not reuse the model, score function or Decimal square root.
    """
    if not folds or len(folds) != report["windows"]:
        raise ArithmeticError("Wrong number of dated evaluation windows.")
    residuals = []
    for n, row in enumerate(folds, len(observed) - len(folds)):
        if (n < lead or row["date"] != observed[n]["date"] or row["actual"] != observed[n]["value"] or
                row["trained_through"] != observed[n - lead]["date"] or row["trained_through"] >= row["date"] or
                row["baseline"] != observed[n - lead]["value"]):
            raise ArithmeticError("Chronological evaluation record failed.")
        residuals.append(Fraction(row["actual"]) - Fraction(row[predictor]))
    verify_errors(residuals, report)


def verify_errors(residuals, report):
    """Cross-check a serialized evaluation against exact signed errors."""
    step = Fraction(1, 100000000)
    count = len(residuals)
    if not count or report["windows"] != count:
        raise ArithmeticError("Unexpected number of errors.")
    mae = sum(map(abs, residuals)) / count
    bias = sum(residuals) / count
    mse = sum(e ** 2 for e in residuals) / count
    radius = Fraction(report["rmse"])
    if (Fraction(report["mae"]) != round(mae / step) * step or
            Fraction(report["bias"]) != round(bias / step) * step or radius < 0 or
            not max(0, radius - step / 2) ** 2 <= mse <= (radius + step / 2) ** 2):
        raise ArithmeticError("Independent holdout scoring failed.")


def check_previous(previous, result):
    """Score only newly observed periods, scoped to the same committed series."""
    if not isinstance(previous, dict) or previous.get("status") != "ok":
        raise ValueError("A completed prior forecast is required.")
    if previous.get("receipt_sha256") != receipt(previous):
        raise ValueError("Previous forecast commitment mismatch.")
    if previous["scope_sha256"] != result["scope_sha256"]:
        raise ValueError("The previous forecast belongs to a different scope.")
    rows = result["observed"]
    if previous["observed"] != rows[:len(previous["observed"])]:
        raise ValueError("Changed historical observations require a fresh evaluation.")
    from .forecast_outcomes import evaluate
    return evaluate(previous, rows)


def receipt(result):
    # This is an integrity commitment, not an authenticated user approval.
    return digest({k: v for k, v in result.items() if k not in ("receipt_sha256", "export_path", "export_sha256")})


def _tables(result, accounting=None):
    meta = [(key, str(result[key])) for key in ("metric", "frequency", "model", "summary", "receipt_sha256",
                                                "series_sha256", "scope_sha256", "sources_sha256")]
    meta += [("Warning", text) for text in result["warnings"]]
    meta += [(k, json.dumps(result[k], sort_keys=True, ensure_ascii=False)) for k in (
        "settings", "interval", "diagnostics", "decisions", "evaluation", "verification")]
    yield "Method and limits", ("Field", "Value"), meta
    if result.get("quality"):
        yield "Forecast quality", ("Field", "Value"), ((k, "" if v is None else str(v)) for k, v in result["quality"].items())
    if result.get("calendar"):
        yield "Calendar", ("Field", "Position", "Value"), (
            (key, str(i), str(value))
            for key, values in result["calendar"].items()
            for i, value in enumerate(values if isinstance(values, list) else [values], 1))
    if result.get("multiresolution"):
        from .multiresolution import tables
        yield from tables(result)
    from .forecast_outcomes import tables as outcome_tables
    yield from outcome_tables(result)
    if result.get("groups"):
        yield "Group evaluation", ("Dimension", "Group", "Status", "Summary", "Group input SHA256"), (
            (g["dimension"], g["group"], g["status"], g["summary"], g["input_sha256"]) for g in result["groups"])
        yield "Group forecasts", ("Dimension", "Group", "Model", "Period", "Estimate", "Lower", "Upper"), (
            (g["dimension"], g["group"], g["model"], p["date"], p["value"], p["lower"], p["upper"])
            for g in result["groups"] for p in g["predictions"])
        yield "Bottom up", ("Dimension", "Period", "Sum of group estimates", "Difference from direct"), (
            (b["dimension"], p["date"], p["value"], p["difference_from_direct"])
            for b in result["bottom_up"] for p in b["predictions"])
    if accounting:
        headings = ("ref", "field", "original", "indicator_field", "indicator_original", "direction",
                    "accounting_sign", "signed_value")
        yield "Accounting signs", headings, (
            tuple(str(row[col]) if row.get(col) is not None else "" for col in headings) for row in accounting)
    if any(trial.get("by_lead") for trial in result["trials"]):
        yield "Selection by lead", ("model", "lead", "windows", "mae", "rmse", "bias", "absolute_loss_sum", "squared_loss_sum", "folds_sha256"), (
            (trial["model"], *(str(row[k]) for k in ("lead", "windows", "mae", "rmse", "bias", "absolute_loss_sum", "squared_loss_sum", "folds_sha256")))
            for trial in result["trials"] for row in trial.get("by_lead", []))
    if result.get("series_lineage"):
        yield "Source rows", ("Period", "Source row"), (
            (row["date"], ref) for row in result["series_lineage"] for ref in row["evidence"])
    for name, items, columns in (
        ("Observed", result["observed"], ("date", "value")),
        ("Forecast", result["predictions"], ("date", "value", "lower", "upper")),
        ("Hypothetical", result["scenario"], ("date", "value", "lower", "upper")),
        ("Errors by lead", result["backtest"]["by_lead"], (
            "lead", "windows", "mae", "rmse", "bias", "calibration_count", "empirical_radius", "holdout_coverage",
            "wape_pct", "baseline_wape_pct", "mae_skill_pct", "baseline_comparison")),
        ("Held out", result["backtest"]["folds"], ("trained_through", "date", "prediction", "actual", "baseline")),
        ("Model trials", result["trials"], ("model", "family", "mae", "rmse", "windows", "origins", "selection_population_sha256", "trial_sha256")),
        ("Sources", result["sources"], ("path", "sheet", "sha256")),
    ):
        if items:
            yield name, columns, (tuple("" if row.get(key) is None else str(row[key]) for key in columns) for row in items)

    if result.get("measure_forecasts"):
        bundle = result["measure_forecasts"]
        yield "Measure forecast status", ("Measure", "Status", "Coverage", "Sheet prefix", "Unit basis", "Summary", "Requested choices"), (
            (row["metric"], row["status"], row["coverage"], f"M{i}" if row["status"]=="ok" else "", row["unit_basis"], row["summary"], json.dumps(row.get("requested_options",{}), sort_keys=True))
            for i,row in enumerate(bundle["results"],1))
        for i,entry in enumerate(bundle["results"],1):
            if entry["status"] != "ok":
                continue
            child=entry["report"]
            if child["receipt_sha256"] != receipt(child):
                raise ArithmeticError("An additional forecast changed before export.")
            names=set()
            for title, headings, rows in _tables(child):
                name=(f"M{i} "+title)[:31]
                if name in names:
                    raise ArithmeticError("Additional forecast worksheet names collide.")
                names.add(name)
                yield name,headings,rows


def _path(raw, source):
    path = normalize_system_path(raw)
    if path.suffix.casefold() != ".xlsx" or not path.parent.is_dir():
        raise ValueError("Choose a new .xlsx file in an existing report directory.")
    if os.name == "nt" and (path.is_reserved() or ":" in str(path)[len(path.drive):]):
        raise ValueError("A normal report filename is required.")
    if any(p.is_symlink() or p.is_junction() for p in path.parents) or os.path.lexists(path):
        raise ValueError("Existing files and linked report locations cannot be used.")
    if source and within_protected_path(path, source):
        raise ValueError("Choose a report destination outside the source.")
    return path


def export_workbook(result, raw, source, *, accounting=None):
    """Write literal strings and confirm every value before publication."""
    if (digest(accounting) if accounting else None) != result["verification"].get("accounting_evidence_sha256"):
        raise ArithmeticError("The forecast sign convention evidence changed before export.")
    from openpyxl import Workbook, load_workbook
    from openpyxl.cell import WriteOnlyCell

    target = _path(raw, source)
    handle, staging = tempfile.mkstemp(suffix=".xlsx", dir=target.parent)
    os.close(handle)
    try:
        workbook = Workbook(write_only=True)
        for name, headings, rows in _tables(result, accounting):
            sheet = workbook.create_sheet(name)
            sheet.freeze_panes = "A2"
            for col in range(len(headings)):
                sheet.column_dimensions[chr(65 + col)].width = 28
            for row_number, values in enumerate(chain([headings], rows), 1):
                if row_number > 1048576:
                    raise ValueError("This report exceeds Excel's worksheet row limit.")
                cells = []
                for item in values:
                    if len(item) > 32767:
                        raise ValueError("A report text field exceeds Excel's cell length.")
                    cell = WriteOnlyCell(sheet, value=item)
                    cell.data_type = "s"
                    cells.append(cell)
                sheet.append(cells)
        workbook.save(staging)
        saved = load_workbook(staging, read_only=True, data_only=False)
        try:
            if saved.sheetnames != [name for name, _, _ in _tables(result, accounting)]:
                raise ArithmeticError("Forecast worksheet population changed.")
            for name, headings, rows in _tables(result, accounting):
                reader = saved[name].iter_rows()
                for expected in chain([headings], rows):
                    cells = next(reader, ())
                    values = tuple(c.value if c.value is not None else "" for c in cells)
                    if any(c.data_type == "f" for c in cells) or values != expected:
                        raise ArithmeticError("Forecast workbook failed readback.")
                if next(reader, None) is not None:
                    raise ArithmeticError("Uncommitted rows in forecast workbook.")
        finally:
            saved.close()
        with open(staging, "rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        os.link(staging, target)
        return {"export_path": str(target), "export_sha256": checksum}
    finally:
        Path(staging).unlink(missing_ok=True)
