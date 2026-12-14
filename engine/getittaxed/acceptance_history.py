"""Private, read-only views of prior workbook comparisons for a selected report."""
from __future__ import annotations

import re
from pathlib import Path

from .audit_exports import _load_bound
from .audit_memory import checked_path
from .workbooks import digest_file


def selection(app, run, supplied):
    namespace = app.memory._namespace()
    if namespace != app.memory._namespace_for_run(run):
        raise ValueError("Select an audit in the current account.")
    record = app.record(run)
    if run in app.active:
        raise ValueError("Wait for this audit to stop before comparing its report.")
    report = checked_path(supplied)
    candidates = [b for b in record.get("completed_branches", []) if b.get("report")
                  and Path(b["report"]).resolve() == report]
    if len(candidates) != 1 or report not in [Path(p).resolve() for p in record.get("reports", [])]:
        raise ValueError("Select a published branch report from this audit's history.")
    branch = candidates[0]
    digest = branch.get("structure", {}).get("sha256")
    if not digest or digest_file(report) != digest:
        raise ValueError("The published report changed after its final verification or lacks its original hash.")
    return record, branch, str(report), namespace


def _counts():
    return dict(cells=0, matching=0, differences=0, formulas=0, text_cells=0)


class Levels:
    """Group decisions from the exact comparator. No alternate acceptance rule."""
    def __init__(self):
        self.sheets, self.rows, self.texts = [], [], []

    def begin(self, name, old, new, prior, current):
        self.sheet = dict(sheet=name, expected_position=prior, actual_position=current,
                          expected_visibility=old.get("state"), actual_visibility=new.get("state"),
                          structure_matches=bool(old and new and prior == current and
                                                 all(old[k] == new[k] for k in ("state", "structure", "rows"))), **_counts())
        self.sheets.append(self.sheet)
        self.index = {}
        formats = [{v.get("r"): v for v in sheet.get("rows", [])} for sheet in (old, new)]
        for row in formats[0].keys() | formats[1].keys():
            if row and row.isdigit() and formats[0].get(row) != formats[1].get(row):
                self._row(int(row))["row_format_differs"] = True

    def _row(self, number):
        if number not in self.index:
            record = dict(sheet=self.sheet["sheet"], row=number, row_format_differs=False, **_counts())
            self.index[number] = record
            self.rows.append(record)
        return self.index[number]

    def cell(self, address, before, after, category, formula):
        match = re.fullmatch(r"[A-Za-z]{1,3}([1-9][0-9]{0,6})", address)
        if not match:
            raise ValueError("Invalid comparison cell address.")
        text = any(item["value"]["type"] == "text" for item in (before, after))
        for item in (self.sheet, self._row(int(match[1]))):
            item["cells"] += 1
            item["differences" if category else "matching"] += 1
            item["formulas"] += int(formula)
            item["text_cells"] += int(text)
        if text:
            self.texts.append(dict(sheet=self.sheet["sheet"], cell=address, difference=category,
                                   expected=before["value"], actual=after["value"]))

    def result(self):
        order = {s["sheet"]: i for i, s in enumerate(self.sheets)}
        self.rows.sort(key=lambda item: (order[item["sheet"]], item["row"]))
        return {"sheets": self.sheets, "rows": self.rows, "texts": self.texts}


def _reference(task, results):
    result = results.get(task) or {}
    evidence = result.get("evidence") or {}
    refs = evidence.get("references") or []
    upstream = [r["upstream"] for r in refs if isinstance(r, dict) and isinstance(r.get("upstream"), str)]
    if isinstance(evidence.get("upstream"), dict):
        upstream.extend(k for k in evidence["upstream"].values() if isinstance(k, str))
    sources = [{"table": source.get("id"), "file": Path(source.get("path") or "").name,
                "sheet": source.get("sheet"), "sha256": source.get("sha256")} for source in evidence.get("inputs") or []]
    rows = evidence.get("selected_rows")
    return {"task": task, "status": result.get("status"), "upstream": list(dict.fromkeys(upstream)),
            "sources": sources, "task_selected_count": evidence.get("selected_count"),
            "task_row_examples": rows[:10] if isinstance(rows, list) else [],
            "examples_truncated": isinstance(rows, list) and len(rows) > 10}


def bind_evidence(result, record, branch):
    levels = result["levels"]
    levels.update(ledger_sha256=None, observations=[], references={}, accountable={})
    commitment = branch.get("accountability")
    if not commitment:
        return
    name = commitment["name"]
    if Path(name).name != name or not name.endswith("-accountability.json"):
        raise ValueError("Invalid branch evidence name.")
    ledger = _load_bound(Path(record["output_dir"]) / name, commitment["sha256"])
    if ledger.get("scope") != branch["scope"]:
        raise ValueError("Branch evidence scope differs from the selected workbook.")
    levels["ledger_sha256"] = commitment["sha256"]
    cells = {(c["sheet"], c["cell"]): c for c in ledger["cells"]}
    results = ledger["tasks"].get("results") or {}
    for entry in levels["texts"]:
        cell = cells.get((entry["sheet"], entry["cell"]), {})
        task = cell.get("task_id")
        evidence = results.get(task, {}).get("evidence") or {}
        operation = evidence.get("operation")
        # Never infer an observation from sentence length, headings or language.
        if cell.get("kind") == "observation" or (isinstance(operation, dict) and operation.get("type") == "observation"):
            levels["observations"].append({**entry, "task": task, "cell_status": cell.get("status")})
    for i, diff in enumerate(result["differences"]):
        cell = cells.get((diff.get("sheet"), diff.get("cell")))
        if not cell:
            continue
        levels["accountable"][str(i)] = {k: cell.get(k) for k in ("task_id", "status", "reason", "evidence_ref")}
        pending = [cell.get("task_id")]
        while pending:
            task = pending.pop()
            if task not in results or task in levels["references"]:
                continue
            entry = levels["references"][task] = _reference(task, results)
            pending.extend(entry["upstream"])


def _difference(index, diff, levels):
    item = {k: v for k, v in diff.items() if k not in ("expected", "actual")}
    for label in ("expected", "actual"):
        if label in diff:
            value = diff[label]
            item[label] = value["value"]
            if value.get("formula"):
                item[label + "_formula"] = value["formula"][2]
    context = levels.get("accountable", {}).get(str(index))
    if context:
        item["accountability"] = context
        task = context.get("task_id")
        refs = levels.get("references", {})
        if task in refs:
            item["task_evidence"] = [refs[task], *(refs[k] for k in refs[task]["upstream"] if k in refs)]
    return item


def dispatch(app, method, params):
    run = params["run_id"]
    keys = {"run_id", "report_path"}
    if method == "acceptance.review":
        keys.update(("receipt_sha256", "page", "view", "sheet"))
    if set(params) - keys:
        raise ValueError("Unexpected comparison option.")
    record, branch, report, namespace = selection(app, run, params["report_path"])
    expected = branch["structure"]["sha256"]
    matches = [r for r in reversed(record.get("acceptance", []))
               if r.get("actual_path") == report and r.get("actual_sha256") == expected and
               r.get("actual_scope") == branch["scope"]]
    if method == "acceptance.history":
        if namespace != app.memory._namespace() or run in app.active:
            raise ValueError("This account or audit changed. Refresh the selection.")
        return {"run_id": run, "receipts": [{k: entry[k] for k in ("created_at", "status", "receipt_sha256",
                "mismatch_count", "compared_cells", "baseline_confirmed")} for entry in matches]}
    page, view, sheet = params.get("page", 0), params.get("view", "differences"), params.get("sheet", "")
    if (type(page) is not int or page < 0 or not isinstance(sheet, str)
            or view not in ("differences", "sheets", "rows", "observations", "texts")):
        raise ValueError("Choose a valid comparison view and page.")
    selected = [r for r in matches if r["receipt_sha256"] == params.get("receipt_sha256")]
    if len(selected) != 1:
        raise ValueError("Select a saved comparison for this report.")
    receipt = selected[0]
    path = Path(receipt["receipt_path"])
    if (path.parent != checked_path(app._run_path(run) / "acceptance", directory=True) or not re.fullmatch(r"[a-f0-9]{32}\.json", path.name)):
        raise ValueError("Invalid comparison receipt path.")
    saved = _load_bound(path, receipt["receipt_sha256"])
    if (saved["run_id"] != run or any(saved[k] != receipt[k] for k in
            ("actual_path", "actual_scope", "actual_sha256", "expected_sha256", "status", "created_at"))):
        raise ValueError("The comparison receipt does not match this audit.")
    levels = saved.get("levels", {})
    if not levels and view != "differences":
        raise ValueError("This older receipt contains flat differences only. Run a fresh comparison for this view.")
    source = saved["differences"] if view == "differences" else levels[view]
    entries = []
    count = 0
    for i, item in enumerate(source):
        if sheet and item.get("sheet") != sheet:
            continue
        if page * 20 <= count < (page + 1) * 20:
            entries.append(_difference(i, item, levels) if view == "differences" else item)
        count += 1
    if page and not entries:
        raise ValueError("Choose an existing comparison page.")
    if namespace != app.memory._namespace() or run in app.active:
        raise ValueError("This account or audit changed. Refresh the selection.")
    return {"items": entries, "page": page, "total": count, "more": count > (page + 1) * 20,
            "issues": saved["issues"], "scope": saved["actual_scope"], "status": saved["status"],
            "ledger_available": bool(levels.get("ledger_sha256")), "baseline_confirmed": saved["baseline_confirmed"],
            "baseline_name": Path(saved["expected_path"]).name, "expected_sha256": saved["expected_sha256"],
            "receipt_sha256": receipt["receipt_sha256"], "receipt_path": str(path)}
