import copy
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from getittaxed.contracts import PlanError, validate_plan
from getittaxed.expressions import ExpressionError, evaluate, evaluate_independent
from getittaxed.ledger import Ledger, LedgerError
from getittaxed.scheduler import run_tasks


def task(ident, row, deps=(), **recipe):
    return {"id": ident, "sheet": "Schedule", "target": "B" + str(row), "kind": "expression",
            "depends_on": list(deps), "operation": {"type": "expression", "expression": "1", **recipe},
            "requirement_refs": [{"sheet": "Schedule", "cell": "A1", "text": "Test calculation"}]}


def plan(*tasks):
    return {"version": 1, "template_sha256": "a" * 64, "scope": {}, "tasks": list(tasks), "cells": [], "issues": []}


def do_work(task, context):
    op = task["operation"]
    start = time.monotonic()
    if op.get("hang"):
        marker = Path(context["run_dir"]) / (task["id"] + ".pid")
        marker.write_text(str(os.getpid()))
        time.sleep(120)
    if op.get("sleep"):
        time.sleep(op["sleep"])
    if op.get("crash_once") and context["attempt_number"] == 1:
        os._exit(7)
    if op.get("unresolved"):
        return {"status": "unresolved", "category": "missing", "reason": "Absent supporting row"}
    value = str(1 + sum(int(r["value"]) for r in context["upstream"].values()))
    return {"status": "computed", "value": value,
            "writes": [{"sheet": task["sheet"], "cell": task["target"], "kind": "value", "value": value}], "tool_calls": op.get("cost", 0),
            "evidence": {"start": start, "stop": time.monotonic(), "branch": context["scope"].get("branch"),
                         "attempt": context["attempt_number"], "previous_failure": context["previous_failure"]}}


def check_work(task, result, context):
    recipe = task["operation"]
    passed = context["attempt_number"] > recipe.get("fail_checks", 0)
    if recipe.get("mutate"):
        result["value"] = "9999"
    return {"passed": passed, "checks": [] if recipe.get("empty_checks") else [{"passed": passed, "name": "arithmetic"}],
            "reason": "" if passed else "Independent summation mismatch", "tool_calls": recipe.get("verify_cost", 0)}


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ledger.sqlite"
        self.ledger = Ledger(self.path)
        self.context = {"inventory": {"sha256": "b" * 64}, "scope": {"branch": "North"}, "settings": {"max_workers": 3},
                        "template_path": str(Path(self.temp.name) / "template.xlsx"), "run_dir": self.temp.name}

    def run_plan(self, p, ledger=None, **kw):
        return run_tasks(ledger or self.ledger, "audit", p, self.context, execute_task=do_work, verify_task=check_work, **kw)

    def test_initial_three_repairs_exhaustion_and_immutable_resume(self):
        p = plan(*(task(f"t{i}", i+1, fail_checks=i, mutate=True) for i in range(5)))
        out = self.run_plan(p)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["attempts"], {"t0": 1, "t1": 2, "t2": 3, "t3": 4, "t4": 4})
        self.assertEqual(out["issues"][0]["category"], "verification_failed")
        self.assertTrue(all(r["value"] == "1" for r in out["results"].values()))
        self.assertEqual(out["results"]["t3"]["evidence"]["previous_failure"]["category"], "verification_failed")
        self.assertEqual(self.run_plan(p, ledger=Ledger(self.path)), out)
        events = self.ledger.events("audit")
        self.assertEqual(sum(e["kind"] == "attempt.started" for e in events), 14)
        self.assertEqual(sum(e["kind"] == "evidence.verified" for e in events), 4)
        # sqlite3's context manager commits/rolls back; it does not close the
        # connection. Explicit close also releases the file on Windows.
        with closing(sqlite3.connect(self.path)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE audit_tasks SET receipt='{}' WHERE task_id='t0'")

    def test_failed_parent_cycle_missing_dependency_and_branch_isolation(self):
        self.context["settings"]["repair_limit"] = 0
        p = plan(task("bad", 1, unresolved=True), task("blocked", 2, ["bad"]), task("orphan", 3, ["absent"]),
                 task("cycle-a", 4, ["cycle-b"]), task("cycle-b", 5, ["cycle-a"]), task("cycle-child", 6, ["cycle-b"]),
                 task("ok", 7), task("dependent", 8, ["ok"]))
        north = self.run_plan(p, branch_key="North")
        categories = {e["task_id"]: e["category"] for e in north["issues"]}
        self.assertEqual(categories, {"bad": "missing", "blocked": "dependency_blocked", "orphan": "dependency_blocked",
                                     "cycle-a": "dependency_cycle", "cycle-b": "dependency_cycle", "cycle-child": "dependency_blocked"})
        self.assertEqual(north["attempts"]["cycle-child"], 0)
        self.assertEqual(north["results"]["dependent"]["value"], "2")
        self.context["scope"]["branch"] = "South"
        south = self.run_plan(p, branch_key="South")
        self.assertEqual(south["results"]["ok"]["evidence"]["branch"], "South")
        self.assertEqual(north["results"]["ok"]["evidence"]["branch"], "North")

    def test_input_fingerprint_and_renamed_id_cannot_reset_budget(self):
        p = plan(task("one", 1, fail_checks=1))
        self.context["settings"]["repair_limit"] = 0
        self.assertEqual(self.run_plan(p)["attempts"]["one"], 1)
        for key, value in (("id", "replacement"), ("operation", {"type": "expression", "expression": "2"})):
            changed = copy.deepcopy(p)
            changed["tasks"][0][key] = value
            with self.assertRaisesRegex(LedgerError, "inputs changed"):
                self.run_plan(changed)
        self.context["inventory"]["sha256"] = "c" * 64
        with self.assertRaises(LedgerError):
            self.run_plan(p)

    def test_bound_and_real_parallel_work(self):
        self.context["settings"]["max_workers"] = 2
        p = plan(task("a", 1, sleep=0.25), task("b", 2, sleep=0.25), task("c", 3, sleep=0.25),
                 task("join", 4, ["a", "b", "c"]))
        out = self.run_plan(p)
        self.assertEqual(out["status"], "verified")
        self.assertEqual(out["results"]["join"]["value"], "4")
        events = []
        for result in out["results"].values():
            span = result["evidence"]
            events.extend([(span["start"], 1), (span["stop"], -1)])
        count, peak = 0, 0
        for _, change in sorted(events):
            count += change
            peak = max(peak, count)
        self.assertEqual(peak, 2)

    def test_hung_worker_killed_at_task_deadline(self):
        self.context["settings"].update(repair_limit=0, task_timeout_seconds=1.5)
        p = plan(task("hang", 1, hang=True), task("ok", 2))
        start = time.monotonic()
        out = self.run_plan(p)
        self.assertLess(time.monotonic() - start, 8)
        self.assertEqual(out["issues"][0]["category"], "timeout")
        self.assertIn("ok", out["results"])
        if os.name == "posix":
            pid = int((Path(self.temp.name) / "hang.pid").read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    def test_cancel_resume_and_deadline(self):
        p = plan(task("slow", 1, sleep=0.5))
        stop = threading.Event()
        claim_deadline = time.monotonic() + 30

        def cancel_after_claim():
            self.assertLess(time.monotonic(), claim_deadline,
                            "The scheduler did not persist its first attempt within 30 seconds")
            # Preparation and process startup vary across native CI runners.
            # Cancel only after the claim is committed, using the public ledger.
            if any(event["kind"] == "attempt.started" and event["task_id"] == "slow"
                   and event["data"]["attempt"] == 1
                   for event in self.ledger.events("audit", "")):
                stop.set()
            return stop.is_set()

        cancelled = self.run_plan(p, cancel=cancel_after_claim)
        self.assertTrue(stop.is_set())
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["attempts"], {"slow": 1})
        resumed = self.run_plan(p, ledger=Ledger(self.path))
        self.assertEqual(resumed["status"], "verified")
        self.assertEqual(resumed["attempts"], {"slow": 2})
        self.context["settings"]["run_timeout_seconds"] = 0.1
        self.assertEqual(self.run_plan(p, branch_key="deadline")["status"], "deadline")

    def test_interrupted_worker_and_tool_gate(self):
        self.context["settings"].update(repair_limit=1, max_tool_calls=2)
        p = plan(task("crash", 1, crash_once=True), task("budget", 2, cost=2, verify_cost=1),
                 task("invalid", 3, empty_checks=True))
        out = self.run_plan(p)
        self.assertEqual(out["attempts"], {"crash": 2, "budget": 2, "invalid": 2})
        self.assertEqual(set(out["results"]), {"crash"})
        self.assertEqual({i["category"] for i in out["issues"]}, {"budget_exhausted", "verification_failed"})

    def test_claim_survives_parent_interruption(self):
        p = plan(task("lost", 1))
        # Simulate the persisted boundary after claim and before process.start().
        stop = threading.Event()
        stop.set()
        self.run_plan(p, cancel=stop)
        logical = self.ledger.states("audit", "")["lost"]["logical"]
        self.assertEqual(self.ledger.claim("audit", "", logical, 4), 1)
        resumed = self.run_plan(p, ledger=Ledger(self.path))
        self.assertEqual(resumed["attempts"], {"lost": 2})
        self.assertIn("attempt.interrupted", [e["kind"] for e in self.ledger.events("audit")])

    def test_concurrent_ownership_and_invalid_limits(self):
        with self.ledger.owner("audit", ""):
            with self.assertRaises(LedgerError):
                self.run_plan(plan(task("single", 1)))
        self.context["settings"]["repair_limit"] = 4
        with self.assertRaises(PlanError):
            self.run_plan(plan(task("single", 1)))

    def test_strict_shapes_and_duplicate_output_protection(self):
        cases = [plan(task("same", 1), task("same", 2)), plan(task("a", 1), task("b", 1))]
        for key, value in [("target", "A0"), ("target", "XFE1"), ("kind", "raw_sql"), ("depends_on", "one"),
                           ("timeout_seconds", -1), ("max_tool_calls", True), ("requirement_refs", [None])]:
            invalid = plan(task("bad", 1))
            invalid["tasks"][0][key] = value
            cases.append(invalid)
        for invalid in cases:
            with self.subTest(invalid=invalid), self.assertRaises(PlanError):
                validate_plan(invalid)


class ExpressionTests(unittest.TestCase):
    def test_decimal_math_references_lazy_if_string_and_independent_check(self):
        variables = {"Unit Price": "2.345", "units": "8", "'Branch A'!$C$5": "3", "segment": "domestic"}
        for expr, expected in {
            "=ROUND([Unit Price]*units,2)": Decimal("18.76"),
            "0.1+0.2": Decimal("0.3"),
            "SUM(1/3,1/3,1/3)": Decimal("1"),
            "=IF(segment=\"domestic\",MAX('Branch A'!$C$5,ABS(-2)),1/0)": Decimal("3"),
            "=ROUND(-2.675,2)": Decimal("-2.68"),
            "ROUND(125,-1)": Decimal("130"),
            "MIN(123456789012345678901234567890.99,123456789012345678901234567890.98)": Decimal("123456789012345678901234567890.98"),
            '=IF(2<=3,"yes","no")': "yes", "2<>4": True, "2^3^2": Decimal(512),
            "=2^3^2": Decimal(64), "=-2^2": Decimal(4), "-2^2": Decimal(-4),
        }.items():
            for fn in (evaluate, evaluate_independent):
                with self.subTest(fn=fn, expr=expr):
                    self.assertEqual(fn(expr, variables), expected)

    def test_explicit_rounding_and_unknowns(self):
        for fn in (evaluate, evaluate_independent):
            for expr, places, mode, expected in [
                ("1/3", 5, "half_even", "0.33333"), ("2.665", 2, "half_even", "2.66"),
                ("-2.665", 2, "half_up", "-2.67"), ("-1.999", 1, "down", "-1.9"),
            ]:
                result = fn(expr, {}, rounding={"places": places, "mode": mode})
                self.assertEqual(str(result), expected)
            with self.assertRaisesRegex(ExpressionError, "explicit rounding"):
                fn("1/3", {})
            for expr in ["missing+5", "1/0", "True+1", "x + 1", "1e99999", "2^99999",
                         "SUM()", "__import__(\"os\")", "open(\"/tmp/unsafe\")", "x.__class__()", "A1:B9", "2**4",
                         "(" * 100 + "1" + ")" * 100, "1+2)", "=A1[0]", "x"]:
                with self.subTest(expr=expr), self.assertRaises(ExpressionError):
                    fn(expr, {"x": None})


if __name__ == "__main__":
    unittest.main()
