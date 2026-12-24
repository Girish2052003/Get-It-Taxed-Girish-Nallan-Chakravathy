"""Reconcile the 540 master obligations against current execution and the original 145 gates.

A mapping is a test plan. Only source-bound executions can provide scoped test results.
The independent native, professional, blind and benchmark gates stay visible.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
import unittest
from collections import Counter
from pathlib import Path

from source_identity import ROOT, capture
from verify_v06_requirements import CANDIDATE, EXPECTED_IDS, demand, load
from verify_v06_requirements import verify_register as verify_prior

# The reviewed inventories are frozen. Reconciliation binds their evidence to
# CANDIDATE and the current source, independently of the inventory label.
INVENTORY_RELEASE = "0.9.3"
REGISTER = ROOT / "docs/specs/v07-traceability.json"
REGISTER_IDENTITY = "5cbcc1ea5fdfdf8d61fff7835287d5b291ac113cdc7b04e1aa392790d42ca548"
ADDITIONS = ROOT / "docs/specs/v07-additions.json"
ADDITIONS_IDENTITY = "7a82cc9f50c3d3d67a14cc18f36e0d5f59b7af657549835ecd7c0951359310b8"
PASS = "PASS (declared scope)"
WAIT = "WAITING FOR EXTERNAL EVIDENCE"
GAP = "NOT IMPLEMENTED"
UNTESTED = "IMPLEMENTED UNTESTED"
FAIL = "FAIL"
PARTIAL = "PARTIAL"
SUCCESS = "passed"
FAILURES = {"error", "failed", "unexpected_success"}


def identity(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def verify_register(register):
    demand(register.get("release") == INVENTORY_RELEASE, "The expanded register has the wrong inventory release")
    rows = register.get("requirements", [])
    ids = [f"GIT-{i:03d}" for i in range(1, 541)]
    demand([r.get("id") for r in rows] == ids, "All 540 ordered master identities are mandatory")
    links = register.get("prior_links", {})
    demand(set(links) == set(EXPECTED_IDS) and set(links.values()) <= set(ids),
           "Every prior obligation must have a valid master link")
    demand(identity(register) == REGISTER_IDENTITY, "Master wording, mapping or acceptance scope changed")
    prior = verify_prior(load(ROOT / register["prior_register"]))
    verify_links(rows)
    return rows, prior


def verify_additions(data):
    ids = [f"AIUX-{i:03d}" for i in range(1, 101)]
    ids.extend(f"{scope}-{i:02d}" for scope, size in (("UIRUN", 15), ("FREQ", 10), ("MAX", 10))
               for i in range(1, size + 1))
    rows = data.get("requirements", [])
    demand([r.get("id") for r in rows] == ids, "Incomplete or reordered supplemental requirements")
    demand(data.get("release") == INVENTORY_RELEASE and identity(data) == ADDITIONS_IDENTITY,
           "Supplemental wording, settings catalog or acceptance scope changed")
    verify_links(rows)
    return rows


def verify_links(rows):
    methods = {}
    for row in rows:
        key = row["id"]
        demand(row.get("coverage") in {"direct", "partial", "external", "gap"}
               and (row["coverage"] == "direct" or row.get("outstanding")),
               f"{key} lacks an explicit coverage boundary")
        demand(row.get("implementation_refs") and row.get("test_refs"), f"{key} lacks references")
        for path in row["implementation_refs"]:
            target = ROOT / path
            demand(target.is_file() and not target.is_symlink() and target.resolve().is_relative_to(ROOT),
                   f"{key} invalid source reference {path}")
        for test in row["test_refs"]:
            module, cls, name = test.split(".")
            path = ROOT / "engine/tests" / (module + ".py")
            if module not in methods:
                demand(module.startswith("test_") and path.is_file() and not path.is_symlink(),
                       f"{key} invalid test module {module}")
                methods[module] = {(c.name, m.name) for c in ast.parse(path.read_bytes()).body
                                   if isinstance(c, ast.ClassDef) for m in c.body
                                   if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name.startswith("test_")}
            demand((cls, name) in methods[module], f"{key} missing test method {test}")


def discover_ids():
    # Match the actual test loader, including generated and inherited tests.
    sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
    loader = unittest.TestLoader()
    tests = loader.discover(str(ROOT / "engine/tests"), pattern="test*.py")
    demand(not loader.errors, "Could not rediscover the complete test suite")

    def walk(suite):
        for test in suite:
            if isinstance(test, unittest.TestSuite):
                yield from walk(test)
            else:
                yield test.id()

    return set(walk(tests))


def bind_suite(receipt, source, expected_ids):
    demand(receipt.get("suite") == "complete_engine_discovery" and receipt.get("schema_version") == 1
           and receipt.get("source_unchanged") is True and receipt.get("records_complete") is True,
           "Need a complete, stable-source engine receipt")
    demand(receipt.get("source") == source, "The receipt belongs to another commit or different source bytes")
    tests = receipt.get("tests", [])
    statuses = {test["id"]: test["status"] for test in tests}
    demand(tests and len(statuses) == len(tests) == receipt.get("tests_run")
           and set(statuses) == expected_ids, "Test inventory is incomplete, repeated or foreign")
    demand(set(statuses.values()) <= FAILURES | {SUCCESS, "skipped", "expected_failure"},
           "Unrecognized recorded test outcome")
    failed = bool(set(statuses.values()) & FAILURES)
    demand(receipt.get("status") == ("failed" if failed else "passed"), "Suite result contradicts recorded tests")
    demand(receipt.get("skipped") == sum(s == "skipped" for s in statuses.values()), "Skipped count mismatch")
    return statuses


def assess(row, statuses):
    """A positive boundary test cannot convert a missing feature to an implemented one."""
    actual = {name: statuses.get(name, "unexecuted") for name in row["test_refs"]}
    results = set(actual.values())
    if results & FAILURES:
        status = FAIL
    elif row["coverage"] == "gap":
        status = GAP
    elif row["coverage"] == "external":
        status = WAIT
    elif SUCCESS not in results:
        status = UNTESTED
    elif results != {SUCCESS} or row["coverage"] == "partial":
        status = PARTIAL
    else:
        status = PASS
    return {"id": row["id"], "expected": row["requirement"], "status": status,
            "actual": actual, "coverage": row["coverage"], "outstanding": row.get("outstanding")}


def reconcile(register, receipt=None):
    before = capture()
    rows, prior = verify_register(register)
    additional = verify_additions(load(ADDITIONS))
    statuses = bind_suite(receipt, before, discover_ids()) if receipt is not None else {}
    output = [assess(row, statuses) for row in rows]
    supplemental = [assess(row, statuses) for row in additional]
    counts = dict(Counter(row["status"] for row in supplemental))
    if receipt is not None:
        demand(all("unexecuted" not in row["actual"].values() for row in output + supplemental),
               "Mapped test missing from complete engine execution")
    demand(before == capture(), "Inputs changed during verification")
    summary = dict(Counter(row["status"] for row in output))
    # Do not publish private diagnostics, stack traces or credentials in a public receipt.
    # A prior ID retains its own executable gates, even when linked to a scoped pass.
    return {"schema_version": 1, "version": CANDIDATE, "source": before,
            "register_sha256": identity(register),
            "suite_sha256": identity(receipt) if receipt is not None else None,
            "scope": "Only the exact named synthetic engine tests and their assertions. "
                     "Prior release gates, independent post-freeze challenges and real audit evidence remain separate.",
            "tests_run": len(statuses), "summary": summary, "requirements": output,
            "amendments_sha256": ADDITIONS_IDENTITY,
            "amendment_summary": counts, "amendments": supplemental,
            "amendments_complete": counts == {PASS: len(additional)} and set(statuses.values()) == {SUCCESS},
            "nonpassing_tests": {k: v for k, v in statuses.items() if v != SUCCESS},
            "prior_register": register["prior_register"],
            "prior_gates": [{"id": item["id"], "expected": item["behavior"],
                             "master_reference": register["prior_links"][item["id"]],
                             "required_checks": sorted({a["kind"] for a in item["acceptance"]})} for item in prior],
            "master_complete": summary == {PASS: len(rows)} and set(statuses.values()) == {SUCCESS}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--suite", type=Path, help="Receipt from scripts/run_engine_checks.py")
    source.add_argument("--inventory-only", action="store_true", help="Validate references without making pass claims")
    parser.add_argument("--require-complete", action="store_true", help="Fail for any pending master item, amendment or skipped test")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = reconcile(load(REGISTER), load(args.suite) if args.suite else None)
    if args.suite and args.output.resolve() == args.suite.resolve():
        parser.error("Use a separate output file")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("tests_run", "summary", "master_complete",
                                                     "amendment_summary", "amendments_complete")}))
    if set(report["nonpassing_tests"].values()) & FAILURES:
        return 1
    return 2 if args.require_complete and not (report["master_complete"] and report["amendments_complete"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
