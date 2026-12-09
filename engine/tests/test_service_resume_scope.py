"""Protect retained source admission and period-specific scope discovery."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed import service, sources
from getittaxed.contracts import PlanError
from getittaxed.source_population_compatibility import SourcePopulationIncompatible


class ServiceResumeScopeTests(unittest.TestCase):
    def test_resume_ignores_uncommitted_population_but_rejects_tampered_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = service.Application(temporary, recover=False)
            try:
                run = "b" * 32
                directory = app._run_path(run)
                record_path = directory / "run.json"
                inventory_path = directory / "source-inventory.json"
                record = {"run_id": run, "status": "waiting"}
                service.atomic_json(record_path, record)
                service.atomic_json(inventory_path, {"tables": [{"id": "a" * 64, "metadata": {
                    "structural_counts": {"summary": 1}}}]})
                digest = hashlib.sha256(inventory_path.read_bytes()).hexdigest()
                with patch.object(app, "_launch") as launch:
                    self.assertEqual(app.resume(run), {"run_id": run})
                    launch.assert_called_once_with(run)
                    launch.reset_mock()
                    service.atomic_json(record_path, {**record, "source_capture": {
                        "inventory_file_sha256": "0" * 64}})
                    with self.assertRaisesRegex(PlanError, "input integrity commitment"):
                        app.resume(run)
                    launch.assert_not_called()
                    service.atomic_json(record_path, record)
                    service.atomic_json(directory / "input-commitment.json", {
                        "template_sha256": "a" * 64, "inventory_file_sha256": digest})
                    with self.assertRaises(SourcePopulationIncompatible):
                        app.resume(run)
                    with self.assertRaises(SourcePopulationIncompatible):
                        app.reconfigure(run, {})
                    launch.assert_not_called()
                    self.assertEqual(app.record(run), record)
            finally:
                app.shutdown()

    def test_only_period_relevant_blank_scopes_are_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            incoming = root / "incoming"
            incoming.mkdir()
            (incoming / "transactions.json").write_text(json.dumps([
                {"Company": "ACME", "Branch": branch, "Date": date}
                for branch, date in (("East", "2026-03-01"), ("", "2025-03-01"),
                                     ("", "2026-04-01"), ("", "unknown"))
            ]), encoding="utf-8")
            inventory = sources.index_sources(incoming, root / "cache")
            plan = {"version": 1, "template_sha256": "a" * 64, "cells": [], "issues": [],
                    "scope": {"period_start": "2026-01-01", "period_end": "2026-06-30"},
                    "tasks": [{"id": "count", "sheet": "Audit", "target": "B1", "kind": "aggregate",
                               "depends_on": [], "requirement_refs": [], "operation": {"aggregate": "count", "relation": {
                                   "type": "source", "table_id": inventory["tables"][0]["id"],
                                   "scope_fields": {"company": "Company", "branch": "Branch", "date": "Date"}}}}]}
            issues = []
            scopes = service.discover_scopes(plan, inventory, issues)
            self.assertEqual([("ACME", "East")], [(scope["company"], scope["branch"]) for scope in scopes])
            self.assertCountEqual([(3, "branch"), (4, None)],
                             [(issue["row"], issue.get("dimension")) for issue in issues])
