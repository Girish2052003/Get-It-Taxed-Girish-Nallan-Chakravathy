"""Consolidate explicitly selected additive values from one verified audit run.

Branch reports stay intact. Selected cells are counted once. A named allocation
redistributes exactly one selected source cell. A matched elimination removes
both named interbranch legs. No currency conversion, implied weights, inferred
pairing, source edits, or grouping of different companies is permitted.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction
import os
from pathlib import Path
import re
import tempfile

from openpyxl.styles.numbers import is_date_format

from .paths import within_protected_path
from . import analytics_export as xlsx
from .audit_exports import _records
from .audit_memory import checked_path
from .contracts import fingerprint, named, query_is_tabular, require
from .workbooks import digest_file

_COORDINATE = {"measure", "branch", "cell"}


def _text(number):
    return format(number, "f")


def _amount(raw):
    # A report writer may preserve exact decimal text from a source field.
    # No guessing of separators, percentages, parentheses, or other units.
    if (not isinstance(raw, str) or len(raw) > 160
            or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?", raw)):
        return None
    value = Decimal(raw)
    return value if abs(value.as_tuple().exponent) <= 300 else None


def _identity(cell, table):
    key = {"sheet": cell["sheet"]}
    if table:
        key.update(column=cell["cell"].rstrip("0123456789"), task_id=cell["task_id"])
    else:
        key.update(cell=cell["cell"])
    return key


def _authorized(app, run_id):
    require(named(run_id), "Select a completed audit.")
    record = app.record(run_id)
    require(run_id not in app.active and record["status"] == "verified",
            "A complete verified run is required. Partial or active reports cannot contribute.")
    require(app.memory._namespace_for_run(run_id) == app.memory._namespace(),
            "Choose a report belonging to the current user and organization.")
    return record


def _options(app, record):
    run_id = record["run_id"]
    validated = app.memory._validated_run(app._run_path(run_id), record)
    require(validated is not None, "A demonstration or model sample cannot authorize consolidation.")
    _, _, _, _, _, branches, hashes = validated
    require(len(branches) > 1, "Consolidation needs at least two verified branch reports in the same run.")
    identities, active, candidates, rejected, catalog = set(), set(), {}, set(), defaultdict(list)
    workbooks = []
    first = branches[0][0]
    for scope, tasks, _, report, original in branches:
        branch = scope.get("branch")
        require(named(branch) and branch not in identities,
                "Distinct, explicitly identified branch outputs are required.")
        require(all(scope.get(k) == first.get(k) for k in ("company", "period_start", "period_end")),
                "Different companies or reporting periods cannot be combined.")
        identities.add(branch)
        data = _records(app, record, report, validated=validated)
        workbooks.append({"branch": branch, "report": report.name, "report_sha256": original,
                          "ledger_sha256": data["scope"]["ledger_sha256"]})
        by_task = {task["id"]: task for task in tasks}
        available = set()
        for item in data["cells"]:
            task = by_task[item["task_id"]]
            table = query_is_tabular(task["operation"])
            token = _identity(item, table)
            key = tuple(token.items())
            candidates[key] = token
            # A generated header belongs to the output, not the transaction set.
            if (table and task["operation"].get("include_headers", True) is True
                    and item["cell"].lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ") == task["target"].lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")):
                continue
            code = item["number_format"]
            if (item["status"] != "verified" or item["storage_type"] not in ("n", "s", "str", "inlineStr")
                    or _amount(item["value"]) is None or not code or "%" in code or is_date_format(code)):
                rejected.add(key)
                continue
            available.add(key)
            catalog[key].append({"branch": branch, **item})
        active = available if len(identities) == 1 else active & available
    active.difference_update(rejected)
    allowed = [key for key in candidates if key in active]
    require(allowed, "No common numeric scalar or complete numeric table column is available across these branches.")
    options = {"run_id": run_id, "company": first["company"], "period_start": first.get("period_start"),
               "period_end": first.get("period_end"), "branches": sorted(identities), "reports": workbooks,
               "selections": [candidates[key] for key in allowed],
               "cells": [item for key in allowed for item in catalog[key]],
               "manifest_sha256": hashes["manifest_sha256"], "plan_sha256": hashes["plan_sha256"],
               "template_sha256": data["scope"]["template_sha256"], "source_sha256": data["scope"]["source_sha256"]}
    options["options_sha256"] = fingerprint(options)
    return options


def _select(options, measures):
    require(isinstance(measures, list) and measures, "Choose at least one additive measure.")
    names, used, selected = {}, set(), {}
    for spec in measures:
        require(isinstance(spec, dict) and named(spec.get("id")) and named(spec.get("unit")),
                "Every additive measure needs a distinct label and an explicit unit.")
        measure = spec["id"]
        require(measure not in names, "Measure labels must be unique.")
        names[measure] = spec["unit"]
        selector = {k: v for k, v in spec.items() if k not in ("id", "unit")}
        require(selector in options["selections"], "Choose a verified scalar or complete task column common to all branches.")
        matched = set()
        for item in options["cells"]:
            if _identity(item, "column" in selector) != selector:
                continue
            physical = (item["branch"], item["sheet"], item["cell"])
            require(physical not in used, "A source cell cannot contribute to more than one selected measure.")
            used.add(physical)
            key = (measure, item["branch"], item["cell"])
            selected[key] = {**item, "measure": measure, "unit": spec["unit"]}
            matched.add(item["branch"])
        require(matched == set(options["branches"]), "A measure is missing one or more branch contributions.")
    return names, selected


def _coordinates(ref):
    require(isinstance(ref, dict) and set(ref) == _COORDINATE and all(named(v) for v in ref.values()),
            "Identify each affected record by measure, branch and cell.")
    return ref["measure"], ref["branch"], ref["cell"]


def _rules(options, selected, allocations, eliminations):
    require(isinstance(allocations, list) and isinstance(eliminations, list),
            "Allocation and elimination policies must be lists.")
    treatment, postings = {}, []

    def claim(ref, action):
        key = _coordinates(ref)
        require(key in selected, "The policy names a cell outside the selected verified population.")
        require(key not in treatment, "A source record cannot be allocated or eliminated twice.")
        treatment[key] = action
        return key, _amount(selected[key]["value"])

    for i, policy in enumerate(allocations, 1):
        require(isinstance(policy, dict) and set(policy) == _COORDINATE | {"weights", "reason"}
                and named(policy["reason"]), "Supply an allocation reason, source cell and weights.")
        ref = {k: policy[k] for k in ("measure", "branch", "cell")}
        label = f"Allocation {i}"
        key, amount = claim(ref, label)
        weights = policy["weights"]
        require(isinstance(weights, dict) and weights and set(weights) <= set(options["branches"]),
                "Weights must identify actual destination branches in this audit.")
        normalized = {b: _amount(w) for b, w in weights.items()}
        require(all(weight is not None and 0 < weight <= 1 for weight in normalized.values())
                and sum(map(Fraction, normalized.values())) == 1,
                "Allocation weights must be positive exact decimal strings adding to one.")
        for branch, weight in normalized.items():
            postings.append({"policy": label, **ref, "destination": branch, "weight": _text(weight),
                             "amount": _text(amount * weight), "reason": policy["reason"]})

    for i, policy in enumerate(eliminations, 1):
        require(isinstance(policy, dict) and set(policy) == {"left", "right", "reason"} and named(policy["reason"]),
                "Each elimination needs two named record references and an explicit reason.")
        label = f"Elimination {i}"
        left, lv = claim(policy["left"], label)
        right, rv = claim(policy["right"], label)
        require(left[1] != right[1] and selected[left]["unit"] == selected[right]["unit"]
                and lv and abs(lv) == abs(rv),
                "Elimination requires distinct branches, identical units and equal nonzero absolute amounts.")
        for source, other, amount in ((policy["left"], right, lv), (policy["right"], left, rv)):
            postings.append({"policy": label, "measure": source["measure"], "branch": source["branch"],
                             "cell": source["cell"], "destination": other[1], "weight": None,
                             "amount": _text(amount), "reason": policy["reason"]})
    return treatment, postings


def _calculate(names, selected, branches, postings):
    balances = {(m, b): dict.fromkeys(("gross", "allocated_in", "allocated_out", "eliminated"), Decimal(0))
                for m in names for b in branches}
    for (measure, branch, _), source in selected.items():
        balances[measure, branch]["gross"] += _amount(source["value"])
    for row in postings:
        measure = row["measure"]
        origin = balances[measure, row["branch"]]
        amount = Decimal(row["amount"])
        if row["weight"] is None:
            origin["eliminated"] += amount
        else:
            origin["allocated_out"] += amount
            balances[measure, row["destination"]]["allocated_in"] += amount
    lines, totals = [], []
    for measure, unit in names.items():
        gross = removed = net = Decimal(0)
        for branch in branches:
            fields = balances[measure, branch]
            adjusted = fields["gross"] + fields["allocated_in"] - fields["allocated_out"] - fields["eliminated"]
            lines.append({"measure": measure, "branch": branch, "unit": unit,
                          **{k: _text(v) for k, v in fields.items()}, "net": _text(adjusted)})
            gross += fields["gross"]
            removed += fields["eliminated"]
            net += adjusted
        totals.append({"measure": measure, "unit": unit, "gross": _text(gross),
                       "eliminated": _text(removed), "consolidated": _text(net)})
    return lines, totals


def _verify(options, measures, allocations, eliminations, selected, postings, lines, totals):
    """Rebuild the expected population and each amount without decimal postings."""
    expected, original_rows, oracle, units = {}, {}, defaultdict(Fraction), {}
    for spec in measures:
        m = spec["id"]
        units[m] = spec["unit"]
        for item in options["cells"]:
            if item["sheet"] != spec["sheet"]:
                continue
            if "cell" in spec:
                if item["cell"] != spec["cell"]:
                    continue
            elif (item["task_id"] != spec["task_id"]
                  or re.fullmatch(re.escape(spec["column"]) + "[1-9][0-9]*", item["cell"]) is None):
                continue
            key = (m, item["branch"], item["cell"])
            require(key not in original_rows, "Duplicated contribution in the verified report population.")
            original_rows[key] = {**item, "measure": m, "unit": spec["unit"]}
            expected[key] = Fraction(item["value"])
            oracle[m, item["branch"], "gross"] += expected[key]
    require(selected == original_rows,
            "Independent input reconciliation failed.")
    expected_postings = []
    for index, allocation in enumerate(allocations, 1):
        m, src, cell = allocation["measure"], allocation["branch"], allocation["cell"]
        original = expected[m, src, cell]
        oracle[m, src, "allocated_out"] += original
        for dest, raw in allocation["weights"].items():
            converted = original * Fraction(raw)
            oracle[m, dest, "allocated_in"] += converted
            expected_postings.append((f"Allocation {index}", m, src, cell, dest, Fraction(raw), converted, allocation["reason"]))
    for index, elimination in enumerate(eliminations, 1):
        for key, counterpart in (("left", "right"), ("right", "left")):
            m, src, cell = _coordinates(elimination[key])
            amount = expected[m, src, cell]
            oracle[m, src, "eliminated"] += amount
            expected_postings.append((f"Elimination {index}", m, src, cell, elimination[counterpart]["branch"],
                                      None, amount, elimination["reason"]))
    actual = [(p["policy"], p["measure"], p["branch"], p["cell"], p["destination"],
               None if p["weight"] is None else Fraction(p["weight"]), Fraction(p["amount"]), p["reason"])
              for p in postings]
    require(Counter(actual) == Counter(expected_postings), "Adjustment lineage or value mismatch.")
    remaining = {(m, b) for m in units for b in options["branches"]}
    sums = defaultdict(Fraction)
    for row in lines:
        m, b = row["measure"], row["branch"]
        require((m, b) in remaining and row["unit"] == units[m], "Unexpected branch, unit or duplicate output.")
        remaining.remove((m, b))
        oracle[m, b, "net"] = (oracle[m, b, "gross"] - oracle[m, b, "eliminated"]
                               - oracle[m, b, "allocated_out"] + oracle[m, b, "allocated_in"])
        for attr in ("gross", "allocated_in", "allocated_out", "eliminated", "net"):
            require(Fraction(row[attr]) == oracle[m, b, attr], "Branch posting failed exact reconciliation.")
            sums[m, attr] += oracle[m, b, attr]
    require(not remaining and Counter(row["measure"] for row in totals) == Counter(units.keys()),
            "The consolidated register does not cover every requested branch and measure.")
    for row in totals:
        m = row["measure"]
        require(row["unit"] == units[m] and Fraction(row["consolidated"]) == sums[m, "net"]
                and sums[m, "allocated_out"] == sums[m, "allocated_in"]
                and Fraction(row["gross"]) == sums[m, "gross"]
                and Fraction(row["eliminated"]) == sums[m, "eliminated"]
                and sums[m, "net"] == sums[m, "gross"] - sums[m, "eliminated"],
                "Consolidated total does not reconcile to the verified reports.")


def _tabs(result):
    options = result["options"]
    overview = [(k.replace("_", " ").capitalize(), options.get(k)) for k in (
        "company", "period_start", "period_end", "run_id", "template_sha256", "source_sha256",
        "manifest_sha256", "plan_sha256", "options_sha256")]
    overview.extend([
        ("Authorized policy SHA-256", result["policy_sha256"]),
        ("Scope", "Only the selected additive measures are included. Each physical report cell appears at most once."),
        ("Units", "The reviewer supplied the unit and confirmed additivity. No currency conversion was applied."),
        ("Precision", "Exact decimal text. Fractional allocations retain all decimal places."),
        ("Branches", "Net = gross + allocated in - allocated out - eliminated. Signed values retain their original sign."),
        ("Consolidation", "Consolidated = sum of branch net values = gross less the signed eliminated amounts."),
        ("Source reports", "The Workbooks sheet identifies the original verified reports. The Inputs sheet links each result cell to its task."),
        ("Verification", "Every movement and total has been independently checked using exact fractions.")])
    yield "Overview", ["field", "value"], overview
    for name, items in (("Consolidation", result["totals"]), ("Branches", result["branches"]),
                        ("Measures", result["measures"]), ("Adjustments", result["postings"]),
                        ("Inputs", result["inputs"]), ("Workbooks", options["reports"])):
        if items:
            fields = list(dict.fromkeys(k for row in items for k in row))
            yield name, fields, ([row.get(k) for k in fields] for row in items)


def _assert_current(app, record, options):
    require(_authorized(app, record["run_id"]) == record, "Audit changed during consolidation.")
    output = Path(record["output_dir"])
    require(digest_file(checked_path(output / "run-manifest.json")) == options["manifest_sha256"],
            "Run manifest changed during consolidation.")
    for branch in record["completed_branches"]:
        book = checked_path(branch["report"])
        ledger = branch["accountability"]
        require(digest_file(book) == branch["structure"]["sha256"]
                and digest_file(checked_path(book.parent / ledger["name"])) == ledger["sha256"],
                "Branch report or ledger changed during consolidation.")


def _save(app, record, params, result):
    path = checked_path(params["output_path"], must_exist=False)
    excluded = [app.data_dir, record["source_path"], *record.get("extra_source_paths", [])]
    require(path.suffix.lower() == ".xlsx" and not path.exists()
            and not any(within_protected_path(path, p) for p in excluded),
            "Choose a new .xlsx workbook outside private data and source directories.")
    checked_path(path.parent, directory=True)
    with tempfile.TemporaryDirectory(prefix=".consolidation-", dir=path.parent) as temp:
        staged = Path(temp) / "summary.xlsx"
        xlsx.write_tabs(staged, _tabs(result))
        sha = digest_file(staged)
        _assert_current(app, record, result["options"])
        require(path == checked_path(path, must_exist=False), "The destination changed during export.")
        if os.name == "nt":
            os.rename(staged, path)
        else:
            staged.chmod(0o600)
            os.link(staged, path)
    return str(path), sha


def dispatch(app, method, params):
    record = _authorized(app, params.get("run_id"))
    if method == "audit.consolidation.options":
        options = _options(app, record)
        _assert_current(app, record, options)
        return options
    require(method == "audit.consolidate" and params.get("confirmed") is True,
            "Explicitly confirm the additive measures, their units and all adjustment policies.")
    require(not set(params) - {"run_id", "output_path", "confirmed", "measures", "allocations", "eliminations",
                               "options_sha256"} and named(params.get("output_path")),
            "An output path and recognized policy fields are required.")
    options = _options(app, record)
    if "options_sha256" in params:
        require(params["options_sha256"] == options["options_sha256"],
                "The approved workbook selection has changed. Review the current options.")
    measures = params.get("measures")
    allocations = params.get("allocations", [])
    eliminations = params.get("eliminations", [])
    with localcontext() as ctx:
        # Exact finite decimal arithmetic. The independent rational pass also
        # rejects any inexact allocation product or rounded branch total.
        ctx.prec = 2000
        names, selected = _select(options, measures)
        treatment, postings = _rules(options, selected, allocations, eliminations)
        branches, totals = _calculate(names, selected, options["branches"], postings)
        _verify(options, measures, allocations, eliminations, selected, postings, branches, totals)
    inputs = [{**row, "policy": treatment.get(key, "Retained")} for key, row in selected.items()]
    policy_hash = fingerprint({"options_sha256": options["options_sha256"], "measures": measures,
                               "allocations": allocations, "eliminations": eliminations})
    data = {"options": options, "totals": totals, "branches": branches, "inputs": inputs,
            "measures": measures, "postings": postings, "policy_sha256": policy_hash}
    path, sha = _save(app, record, params, data)
    return {"verified": True, "export_path": path, "sha256": sha, "run_id": record["run_id"],
            "options_sha256": options["options_sha256"], "policy_sha256": policy_hash,
            "totals": totals, "branches": branches, "cells": len(inputs), "adjustments": len(postings),
            "summary": f"Reconciled {len(inputs)} cells from {len(options['branches'])} verified branch workbooks over {len(measures)} selected measures."}
