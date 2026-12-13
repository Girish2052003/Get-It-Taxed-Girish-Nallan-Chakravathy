import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.config import atomic_json
from getittaxed.contracts import PlanError
from getittaxed.planning import TemplatePlanner
from getittaxed.planning_recovery import recover_interpretation
from getittaxed.requirements import make_manifest
from getittaxed.service import Application, final_accountability
from getittaxed.workbooks import inspect_template
from openpyxl import Workbook, load_workbook


class FailureRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.template = self.root / "current.xlsx"
        book = Workbook()
        sheet = book.active
        sheet["A1"] = "Count the current source records."
        sheet["A2"] = "Sum the current Value."
        sheet["A3"] = "Keep this heading"
        sheet["B2"] = 777
        sheet["C2"] = 888
        book.save(self.template)
        (self.root / "source").mkdir()
        (self.root / "source" / "records.json").write_text(json.dumps([
            {"ID": "p", "Value": "5"}, {"ID": "q", "Value": "10"},
        ]))
        self.refs = [{"sheet": "Sheet", "cell": cell, "text": sheet[cell].value} for cell in ("A1", "A2")]
        self.template_meta = inspect_template(self.template)
        self.manifest = make_manifest(
            self.template_meta,
            [
                {
                    "sheet": "Sheet",
                    "target": "B2",
                    "metric": "count",
                    "description": "Count",
                    "refs": [self.refs[0]],
                },
                {
                    "sheet": "Sheet",
                    "target": "C2",
                    "metric": "sum",
                    "description": "Sum",
                    "refs": [self.refs[1]],
                },
            ],
        )

    def test_driver_preserves_reviewed_sum_and_clears_failed_required_count(self):
        app = Application(self.root / "app")
        settings = app.store.get()
        settings["profiles"] = [
            {
                "id": "test",
                "protocol": "openai_chat",
                "model": "fixture",
                "base_url": "http://127.0.0.1:19000",
            }
        ]
        settings["roles"] = {"planner": "test", "verifier": "test", "repair": "test"}
        settings["repair_limit"] = 0
        app.store.save(settings)

        def fail_after_review(planner, template, inventory):
            atomic_json(planner.run_dir / "requirement-manifest.json", self.manifest)
            task = {
                "id": "Sheet!C2",
                "sheet": "Sheet",
                "target": "C2",
                "kind": "aggregate",
                "depends_on": [],
                "operation": {
                    "type": "aggregate",
                    "aggregate": "sum",
                    "field": "Value",
                    "table_id": inventory["tables"][0]["id"],
                },
                "requirement_refs": [self.refs[1]],
            }
            planner.reviewed_scope = {}
            planner.reviewed_fragments = [
                {
                    "tasks": [task],
                    "cells": [
                        {
                            "sheet": "Sheet",
                            "cell": "C2",
                            "kind": "output",
                            "task_id": "Sheet!C2",
                            "reason": "Source-backed sum",
                        }
                    ],
                    "issues": [],
                }
            ]
            raise PlanError("Other requirement could not be compiled")

        with patch.object(app, "_launch"), patch.object(TemplatePlanner, "build", fail_after_review):
            run = app.start(
                {
                    "execution_mode": "agentic",
                    "template_path": str(self.template),
                    "source_path": str(self.root / "source"),
                    "output_dir": str(self.root / "reports"),
                }
            )["run_id"]
            app._run(run, threading.Event())
        record = app.record(run)
        self.assertEqual("partial", record["status"], record)
        self.assertEqual(len(record["reports"]), 1)
        report = load_workbook(record["reports"][0])
        self.assertIsNone(report.active["B2"].value)
        self.assertIsNotNone(report.active["B2"].comment)
        self.assertEqual(15, report.active["C2"].value)
        self.assertEqual("Keep this heading", report.active["A3"].value)
        self.assertEqual(777, load_workbook(self.template).active["B2"].value)
        recovered = json.loads((app._run_path(run) / "plan.json").read_text())
        self.assertEqual(self.manifest, recovered["requirement_manifest"])
        self.assertEqual(2, len(recovered["tasks"]))
        unresolved = next(task for task in recovered["tasks"] if task["target"] == "B2")
        self.assertIn("Other requirement", unresolved["operation"]["reason"])
        self.assertEqual([self.refs[0]], unresolved["requirement_refs"])
        # A foreign hint on an otherwise legal imported/AI classification
        # cannot opt a positively identified output out of stale-value clearing.
        next(c for c in recovered["cells"] if c["cell"] == "B2")["classification_unknown"] = True
        _, writes, _, _ = final_accountability(recovered, self.template_meta, {"results": {}, "issues": []})
        self.assertTrue(any(w["cell"] == "B2" and w["value"] is None for w in writes))

    def test_recovery_checks_persisted_manifest_integrity(self):
        corrupt = {**self.manifest, "sha256": "0" * 64}
        atomic_json(self.root / "requirement-manifest.json", corrupt)
        with self.assertRaisesRegex(PlanError, "integrity"):
            recover_interpretation(object(), self.template_meta, {"tables": []}, self.root, "failure")

    def test_publication_discards_rejected_bytes_and_atomically_installs_only_accepted_candidate(self):
        from getittaxed.publication import verify_saved_report

        app = Application(self.root / "app")
        output = self.root / "reports"
        output.mkdir()
        target = output / "branch-VERIFIED.xlsx"
        writes = [{"sheet": "Sheet", "cell": "B2", "kind": "value", "value": "42", "value_type": "decimal"}]
        observed = []

        def checker(template, stage, changes, notes):
            stage = Path(stage)
            observed.append(stage)
            self.assertTrue(stage.is_file())
            self.assertNotEqual(stage.parent, output)
            self.assertFalse(target.exists())
            self.assertNotIn("VERIFIED", stage.name)
            if len(observed) != 4:
                raise PlanError("Rejected independent saved-file check")
            return verify_saved_report(template, stage, changes, notes)

        with patch("getittaxed.publication.verify_saved_report", checker):
            with self.assertRaisesRegex(PlanError, "exhausted"):
                app._publish_workbook("first", "east", self.template, target, writes, [], 2)
            self.assertEqual(list(output.iterdir()), [])
            self.assertEqual(2, app.ledger.publication_state("first", "east:workbook")["attempts"])
            result = app._publish_workbook("second", "east", self.template, target, writes, [], 2)
        self.assertEqual(str(target), result["path"])
        self.assertEqual([target], list(output.iterdir()))
        self.assertEqual(42, load_workbook(target).active["B2"].value)
        self.assertTrue(all(not stage.parent.exists() for stage in observed))
        self.assertEqual(2, app.ledger.publication_state("second", "east:workbook")["attempts"])
