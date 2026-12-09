"""Failed local attempts may suggest reviewed methods, never historical answers."""
import copy
import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed.audit_experience import collect_failed_experiences
from getittaxed.audit_memory import MemoryStore
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.contracts import canonical
from getittaxed.ledger import Ledger
from getittaxed.requirements import make_manifest
from getittaxed.service import Application
from getittaxed.workbooks import digest_file, inspect_template

if __package__:
    from .test_service_release import wait_for
else:
    from test_service_release import wait_for


def _crash_after_actual_failures(data_dir, run_id, cancel, events):
    from getittaxed import service

    def crash_before_publication(*args, **kwargs):
        # All bounded native attempts have completed. Simulate an actual process
        # crash before publication, rather than fabricating a terminal record.
        os._exit(7)

    with patch.object(Application, "_publish_workbook", crash_before_publication):
        service._run_process(data_dir, run_id, cancel, events)


class AuditExperienceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = Application(self.root / "application")
        self.addCleanup(self.app.shutdown)
        settings = copy.deepcopy(DEFAULTS)
        settings.update(max_workers=1, run_timeout_seconds=60)
        self.app.store.save(settings)
        self.company = "Synthetic Maple Supplies"

    def run_lookup(self, name="first", threshold="25", amounts=("31.17", "42.29")):
        folder = self.root / name
        folder.mkdir()
        source = folder / "source"
        source.mkdir()
        (source / "transactions.json").write_text(json.dumps([
            {"Company": self.company, "Branch": "East", "Code": "item-X", "Amount": value}
            for value in amounts
        ]), encoding="utf-8")
        template_path = folder / "template.xlsx"
        instruction = f"Return the single Amount where Code equals item-X and Amount exceeds {threshold}."
        book = Workbook()
        book.active.title = "Review"
        book.active["A1"] = instruction
        book.active["B2"] = 987654321
        book.save(template_path)
        template = inspect_template(template_path)
        citation = {"sheet": "Review", "cell": "A1", "text": instruction}
        requirements = make_manifest(template, [{"sheet": "Review", "target": "B2", "metric": "lookup",
            "description": "Retrieve one matching amount", "refs": [citation]}])
        task = {"id": "single-value", "sheet": "Review", "target": "B2", "kind": "lookup", "depends_on": [],
                "requirement_refs": [citation], "operation": {"type": "lookup", "field": "Amount", "value_type": "number",
                    "table_id": "@synthetic-transactions", "expected_columns": ["Company", "Branch", "Code", "Amount"],
                    "scope_fields": {"company": "Company", "branch": "Branch"},
                    "filters": [{"field": "Code", "op": "eq", "value": "item-X"},
                                {"field": "Amount", "op": "gt", "value": threshold}]}}
        plan = {"version": 1, "template_sha256": template["sha256"],
                "scope": {"company": self.company, "branches": ["East"], "aliases": [], "metadata": {}},
                "cells": [{"sheet": "Review", "cell": "A1", "kind": "static", "reason": "Current instruction"},
                          {"sheet": "Review", "cell": "B2", "kind": "output", "reason": "Single matching amount", "task_id": task["id"]}],
                "tasks": [task], "issues": [], "requirement_manifest": requirements}
        plan_path = folder / "plan.json"
        atomic_json(plan_path, plan)
        record = wait_for(self.app, self.app.start({"template_path": str(template_path), "source_path": str(source),
            "output_dir": str(folder / "output"), "plan_path": str(plan_path)}, authored_requirements=requirements)["run_id"])
        until = time.monotonic() + 10
        while "experience_learning" not in record and time.monotonic() < until:
            time.sleep(.025)
            record = self.app.record(record["run_id"])
        self.assertIn("experience_learning", record, "Automatic failed-attempt learning must settle after financial completion")
        return self.app._run_path(record["run_id"]), record

    def test_real_failed_repairs_require_approval_and_never_override_new_requirements(self):
        directory, record = self.run_lookup()
        self.assertEqual("partial", record["status"], record["issues"])
        self.assertTrue(record["experience_learning"]["recorded"], record["experience_learning"])
        self.assertEqual(4, len(record["experience_learning"]["candidate_ids"]))
        failures = [event for event in self.app.ledger.events(record["run_id"]) if event["kind"] == "attempt.failed"]
        self.assertEqual([1, 2, 3, 4], [event["data"]["attempt"] for event in failures])
        self.assertEqual({"ambiguous"}, {event["data"]["category"] for event in failures})
        observed = collect_failed_experiences(self.app.data_dir, directory, record)
        self.assertEqual((4, 4, False), (observed["observed_count"], len(observed["candidates"]), observed["truncated"]))
        self.assertEqual(["initial_execution", "reinspect", "alternative_retrieval", "independent_reconstruction"],
                         [candidate["phase"] for candidate in observed["candidates"]])
        self.assertIn("method", observed["candidates"][0]["pattern"])
        self.assertTrue(all("method" not in candidate["pattern"] for candidate in observed["candidates"][1:]),
                        "Failed repair operations were never committed and must not be invented from mutable checkpoints")
        for candidate in observed["candidates"]:
            self.assertEqual("previous_attempt_failed", candidate["pattern"]["disposition"])
            self.assertEqual(digest_file(directory / "plan.json"), candidate["provenance"]["plan_sha256"])
            wire = canonical(candidate["pattern"])
            for old in ("31.17", "42.29", '"25"', "987654321", "item-X", "transactions.csv", "transactions.json", self.company, "Review", "B2"):
                self.assertNotIn(old, wire)
        memory = MemoryStore(self.app.data_dir)
        learned = memory.learn_failures(directory, record)
        self.assertTrue(learned["candidate_ids"])
        template = inspect_template(record["snapshot_path"])
        inventory = json.loads((directory / "source-inventory.json").read_text(encoding="utf-8"))
        self.assertEqual([], memory.retrieve(template, inventory, {"company": self.company})["hints"])
        for ident in learned["candidate_ids"]:
            self.assertEqual("pending", memory.get(ident)["trust"])
            memory.approve(ident)
        self.assertEqual(learned["candidate_ids"], memory.learn_failures(directory)["candidate_ids"])
        self.assertEqual([], memory.retrieve(template, inventory, {"company": "Synthetic Other Company"})["hints"])

        # A changed current threshold excludes the old ambiguous population.
        # The real native calculation must succeed without treating the old
        # failed method as a prohibited operation or carrying forward old data.
        next_dir, next_record = self.run_lookup("changed", threshold="50", amounts=("41.13", "73.91"))
        self.assertEqual("verified", next_record["status"], next_record["issues"])
        book = load_workbook(next_record["reports"][0], data_only=True)
        try:
            self.assertEqual("73.91", str(book["Review"]["B2"].value))
        finally:
            book.close()
        failed_hints = [hint for hint in memory.retrieve(inspect_template(next_record["snapshot_path"]), inventory,
                        {"company": self.company})["hints"] if hint["basis"] == "failed_local_attempt"]
        self.assertTrue(failed_hints)
        self.assertTrue(all(hint["trust"] == "user_approved" and hint["pattern"]["fresh_binding_required"] for hint in failed_hints))
        guidance = list((next_dir / "memory-context").glob("*.json"))
        self.assertTrue(guidance, "The current native service must capture the approved negative-method guidance")
        captured = [hint for path in guidance for hint in json.loads(path.read_text(encoding="utf-8"))["guidance"]["hints"]]
        self.assertTrue(any(hint["basis"] == "failed_local_attempt" for hint in captured))

    def test_mutated_plan_or_unbacked_failure_cannot_become_learning(self):
        directory, record = self.run_lookup()
        plan = directory / "plan.json"
        original = plan.read_bytes()
        plan.write_bytes(original.replace(b'"25"', b'"999"'))
        with self.assertRaisesRegex(ValueError, "plan|commitment"):
            collect_failed_experiences(self.app.data_dir, directory)
        plan.write_bytes(original)
        key = json.dumps([self.company, "East"], ensure_ascii=False)
        with closing(sqlite3.connect(self.app.data_dir / "audit.db")) as db:
            db.execute("INSERT INTO audit_events(ts,run,branch,task_id,kind,data) VALUES(0,?,?,?,?,?)",
                       (record["run_id"], key, "single-value", "attempt.failed", canonical({"attempt": 1, "category": "missing", "reason": "invented"})))
            db.commit()
        with self.assertRaisesRegex(ValueError, "attempt|history"):
            collect_failed_experiences(self.app.data_dir, directory)

    def test_optional_candidate_budget_reports_omitted_failures(self):
        directory, _ = self.run_lookup()
        observed = collect_failed_experiences(self.app.data_dir, directory, max_candidates=2)
        self.assertEqual(4, observed["observed_count"])
        self.assertEqual(2, len(observed["candidates"]))
        self.assertTrue(observed["truncated"])
        self.assertTrue(any(item["category"] == "candidate_limit" and item["count"] == 2 for item in observed["skipped"]))

    def test_active_runs_and_model_demonstrations_do_not_create_failed_method_claims(self):
        directory, record = self.run_lookup()
        for changed, expected in (({"status": "running"}, "run_not_terminal"),
                                  ({"model_acceptance": True}, "demonstrations_and_model_samples_are_not_client_learning")):
            atomic_json(directory / "run.json", {**record, **changed})
            observed = collect_failed_experiences(self.app.data_dir, directory)
            self.assertEqual([], observed["candidates"])
            self.assertTrue(any(item["category"] == expected for item in observed["skipped"]))

    def test_completed_failures_remain_learnable_after_actual_process_interruption(self):
        self.app._process_target = _crash_after_actual_failures
        directory, record = self.run_lookup("interrupted")
        self.assertEqual("interrupted", record["status"], record["issues"])
        self.assertEqual(4, len(record["experience_learning"]["candidate_ids"]), record["experience_learning"])
        observed = collect_failed_experiences(self.app.data_dir, directory)
        self.assertEqual(4, len(observed["candidates"]))
        self.assertTrue(all(candidate["category"] == "ambiguous" for candidate in observed["candidates"]))


class ImmutableFailureEventsTests(unittest.TestCase):
    def test_existing_database_migration_prevents_rewrite_and_allows_legacy_append(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "audit.db"
            ledger = Ledger(path)
            # Simulate the older installation: existing event table and data,
            # before the additive 0.3.0 triggers were installed.
            with closing(sqlite3.connect(path)) as db:
                db.execute("DROP TRIGGER IF EXISTS immutable_audit_event")
                db.execute("DROP TRIGGER IF EXISTS permanent_audit_event")
                db.commit()
            ledger.begin("old-run", "branch", "input-fingerprint", {"task": "logical"})
            attempt = ledger.claim("old-run", "branch", "logical", 4)
            ledger.complete_attempt("old-run", "branch", "logical", attempt, category="missing", reason="Actual failed attempt")
            original = ledger.events("old-run")
            Ledger(path)  # Add protection to the preexisting table in place.
            with closing(sqlite3.connect(path)) as db:
                for sql in ("UPDATE audit_events SET data='{}' WHERE kind='attempt.failed'",
                            "DELETE FROM audit_events WHERE kind='attempt.failed'"):
                    with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                        db.execute(sql)
                    db.rollback()
                # The old release's append-only SQL remains compatible with a
                # rollback. No column change or event rewrite is required.
                db.execute("INSERT INTO audit_events(ts,run,branch,task_id,kind,data) VALUES(0,'legacy','branch',NULL,'run.started','{}')")
                db.commit()
            self.assertEqual(original, Ledger(path).events("old-run"))
            self.assertEqual(1, len(Ledger(path).events("legacy")))


if __name__ == "__main__":
    unittest.main()
