"""Persistent learning accepts evidence, never old answers or model assertions."""
import copy
import csv
import json
import os
import sqlite3
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
import zipfile
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from engine.tests.source_layout_fixture import source_header, with_headers

from getittaxed.audit_memory import MemoryStore
from getittaxed.audit_memory_patterns import method_from_task
from getittaxed.contracts import canonical, fingerprint
from getittaxed import execution, workbooks, sources
from getittaxed.ledger import Ledger
from getittaxed.publication import verify_saved_report


def wait_for_memory_audit(app, run_id, *, timeout=120, idle_timeout=30, clock=time):
    """Observe slow native workers only while bounded work visibly advances.

    This test covers planning, two branch publications, and historical learning.
    It does not impose a machine-speed requirement or alter any application
    budget. A new phase or verified ledger receipt renews observation; messages,
    timestamps and repeated receipts cannot hide a stalled invocation.
    """
    started = last_progress = clock.monotonic()
    phases = {name: index for index, name in enumerate(("queued", "indexing", "planning", "running", "verified"))}
    highest_phase, receipts = -1, set()
    while run_id in app.active:
        record = app.record(run_id)
        phase = phases.get(record.get("status"), -1)
        observed = {event["seq"] for event in app.ledger.events(run_id)
                    if event["kind"] in {"attempt.verified", "publication.verified"}}
        now = clock.monotonic()
        if phase > highest_phase or observed - receipts:
            last_progress = now
            highest_phase = max(highest_phase, phase)
            receipts.update(observed)
        if now - started >= timeout or now - last_progress >= idle_timeout:
            diagnostic = {"status": record.get("status"), "elapsed_seconds": now - started,
                          "idle_seconds": now - last_progress, "verified_receipts": len(receipts),
                          "progress": record.get("progress"), "issues": record.get("issues"),
                          "learning": record.get("learning")}
            app.cancel(run_id)
            raise AssertionError("Memory audit exceeded its bounded test observation: " + json.dumps(diagnostic))
        clock.sleep(.1)
    return app.record(run_id)


class MemoryAuditObservationTests(unittest.TestCase):
    def observe(self, status, receipts, *, settle_at=None):
        clock = SimpleNamespace(now=0.)
        clock.monotonic = lambda: clock.now
        clock.sleep = lambda seconds: setattr(clock, "now", clock.now + seconds)
        app = SimpleNamespace(active={"audit"}, cancelled=False)

        def record(run_id):
            if settle_at is not None and clock.now >= settle_at:
                app.active.clear()
                return {"status": "verified"}
            return {"status": status(clock.now), "updated_at": clock.now,
                    "progress": {"message": "heartbeat " + str(clock.now)}}

        def cancel(run_id):
            app.cancelled = True

        app.record, app.cancel = record, cancel
        app.ledger = SimpleNamespace(events=lambda run_id: receipts(clock.now))
        return app, clock

    def test_completed_work_can_extend_observation_beyond_thirty_seconds(self):
        app, clock = self.observe(lambda now: "planning" if now < 20 else "running",
                                  lambda now: [{"seq": 1, "kind": "attempt.verified"}] if now >= 35 else [],
                                  settle_at=50)
        self.assertEqual("verified", wait_for_memory_audit(app, "audit", clock=clock)["status"])
        self.assertGreater(clock.now, 30)
        self.assertFalse(app.cancelled)

    def test_heartbeats_and_repeated_receipts_do_not_extend_a_stall(self):
        app, clock = self.observe(lambda now: "running",
                                  lambda now: [{"seq": 1, "kind": "attempt.verified"}])
        with self.assertRaisesRegex(AssertionError, '"idle_seconds": 30'):
            wait_for_memory_audit(app, "audit", clock=clock)
        self.assertTrue(app.cancelled)
        self.assertLess(clock.now, 31)

    def test_continuing_receipts_cannot_remove_the_absolute_observation_cap(self):
        app, clock = self.observe(lambda now: "running",
                                  lambda now: [{"seq": int(now), "kind": "publication.verified"}])
        with self.assertRaisesRegex(AssertionError, '"elapsed_seconds": 120'):
            wait_for_memory_audit(app, "audit", clock=clock)
        self.assertTrue(app.cancelled)
        self.assertLess(clock.now, 121)

    def test_slow_state_read_cannot_accept_verified_completion_after_the_absolute_cap(self):
        app, clock = self.observe(lambda now: "running", lambda now: [])

        def delayed_record(run_id):
            clock.now = 121.
            app.active.clear()
            return {"status": "verified"}

        app.record = delayed_record
        with self.assertRaisesRegex(AssertionError, '"elapsed_seconds": 121'):
            wait_for_memory_audit(app, "audit", clock=clock)
        self.assertTrue(app.cancelled)


class AuditMemoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "app-data"
        self.memory = MemoryStore(self.data)
        self.company = "Synthetic Cedar Trading"
        self.template = self.root / "old-master.xlsx"
        self.report = self.root / "old-report.xlsx"
        self.source = self.root / "historical-source"
        self.source.mkdir()
        (self.source / "rows.csv").write_text("Company,Amount\nSynthetic Cedar Trading,234.56\n", encoding="utf-8")
        book = Workbook()
        book.active.title = "Review"
        book.active["A1"] = "Sum Amount where Amount exceeds 25."
        book.active["B2"] = 987654321
        book.active["C2"] = "=B2*25"
        book.save(self.template)
        book.active["B2"] = 234.56
        book.save(self.report)

    def import_history(self, **overrides):
        params = {"template_path": str(self.template), "source_path": str(self.source),
                  "report_paths": [str(self.report)], "company": self.company}
        params.update(overrides)
        return self.memory.dispatch("memory.import_history", params)

    def retrieve(self, company=None):
        template = workbooks.inspect_template(self.template)
        return self.memory.retrieve(template, {"sha256": "a" * 64, "tables": []},
                                    {"company": company or self.company, "period_start": "2026-01-01"})

    def test_import_is_pending_and_approval_preserves_provenance_without_answers(self):
        imported = self.import_history()
        self.assertEqual("pending", imported["trust"])
        self.assertEqual([], self.retrieve()["hints"])
        self.memory.dispatch("memory.approve", {"id": imported["id"]})
        hints = self.retrieve()["hints"]
        self.assertTrue(hints)
        wire = canonical(hints)
        for forbidden in ("234.56", "987654321", '"25"', "old-master", "rows.csv", self.company):
            self.assertNotIn(forbidden, wire)
        self.assertIn("current_requirement_literal", wire)
        entry = self.memory.dispatch("memory.get", {"id": imported["id"]})
        self.assertEqual("user_approved", entry["trust"])
        self.assertFalse(entry["payload"]["independently_verified"])
        self.assertEqual(workbooks.digest_file(self.template), entry["provenance"]["template_sha256"])
        (self.source / "rows.csv").write_text("later change", encoding="utf-8")
        for artifact in entry["provenance"]["artifacts"]:
            self.assertEqual(artifact["sha256"], workbooks.digest_file(self.memory.artifact_path(artifact["sha256"])))

    def test_current_threshold_changes_do_not_replay_historical_constants(self):
        imported = self.import_history()
        self.memory.dispatch("memory.approve", {"id": imported["id"]})
        book = Workbook()
        book.active.title = "Review"
        book.active["A1"] = "Sum Amount where Amount exceeds 50."
        book.active["B2"] = 0
        book.active["C2"] = "=B2*50"
        book.save(self.template)
        hints = self.retrieve()["hints"]
        self.assertTrue(hints, "Changing the threshold must retain only reusable structure")
        self.assertNotIn('"25"', canonical(hints))
        self.assertNotIn("234.56", canonical(hints))
        self.assertTrue(all(h["pattern"]["fresh_binding_required"] for h in hints))

    def test_company_isolation_and_explicit_global_deidentification(self):
        imported = self.import_history()
        self.memory.dispatch("memory.approve", {"id": imported["id"]})
        self.assertEqual([], self.retrieve("Synthetic Birch Trading")["hints"])
        method = next(item for item in self.memory.dispatch("memory.list", {})["entries"] if item["layer"] == "procedural")
        promoted = self.memory.dispatch("memory.approve", {"id": method["id"], "scope": "global"})
        entry = self.memory.dispatch("memory.get", {"id": promoted["id"]})
        wire = canonical(entry)
        for forbidden in (self.company, "old-report.xlsx", "234.56", "987654321"):
            self.assertNotIn(forbidden, wire)
        self.assertEqual("global", entry["scope"])
        self.assertTrue(self.retrieve("Synthetic Birch Trading")["hints"])
        unknown = self.memory.retrieve(workbooks.inspect_template(self.template), {"sha256": "b" * 64}, {}, 8)["hints"]
        self.assertTrue(unknown)
        self.assertTrue(all(h["scope"] == "global" for h in unknown))

    def test_invalidation_cascades_and_corrective_notes_never_enter_hints(self):
        imported = self.import_history()
        self.memory.dispatch("memory.approve", {"id": imported["id"]})
        corrected = self.memory.dispatch("memory.correct", {"id": imported["id"], "category": "threshold",
            "note": "Past answer 234.56 was wrong; old threshold 25 must not override current 50."})
        self.assertEqual("invalidated", self.memory.dispatch("memory.get", {"id": imported["id"]})["state"])
        hints = self.retrieve()["hints"]
        self.assertTrue(any(h["layer"] == "corrective" for h in hints))
        self.assertNotIn("234.56", canonical(hints))
        self.assertNotIn("50", canonical([h["pattern"] for h in hints]))
        self.assertTrue(all("note" not in h for h in hints))
        with self.assertRaises(ValueError):
            self.memory.dispatch("memory.approve", {"id": imported["id"]})
        self.memory.dispatch("memory.delete", {"id": corrected["id"]})
        self.assertEqual([], self.retrieve()["hints"])

    def test_manual_corrections_preserve_distinct_method_meaning_without_old_values_or_paths(self):
        imported = self.import_history()
        first = self.memory.correct(imported["id"], "source_population",
            "Exclude freight from purchase value. The old threshold was 25 and old answer ₹234.56 for 2026-04-01. "
            "Consult C:\\Private Client\\April\\purchases.xlsx and https://private.example/audit?amount=234.56.")
        hints = self.retrieve()["hints"]
        first_guidance = next(h["corrective_guidance"] for h in hints if "corrective_guidance" in h)
        text = first_guidance["quoted_user_interpretation"]
        self.assertIn("Exclude freight from purchase value", text)
        self.assertEqual("historical_hint_only", first_guidance["authority"])
        for forbidden in ("25", "234.56", "2026-04-01", "Private Client", "purchases.xlsx", "private.example"):
            self.assertNotIn(forbidden, text)
        self.assertIn("{current_requirement_value}", text)
        self.assertIn("{current_period}", text)
        self.assertIn("{current_source_reference}", text)
        second = self.memory.correct(first["id"], "source_population", "Include freight in purchase value when the current audit instructions request landed cost.")
        current = next(h["corrective_guidance"]["quoted_user_interpretation"] for h in self.retrieve()["hints"] if "corrective_guidance" in h)
        self.assertIn("Include freight in purchase value", current)
        self.assertNotEqual(text, current)
        self.assertEqual([], self.retrieve("Synthetic Birch Trading")["hints"])
        global_method = self.memory.approve(second["id"], "global")
        global_entry = self.memory.get(global_method["id"])
        self.assertNotIn("guidance", global_entry["payload"])
        self.assertNotIn("note", global_entry["payload"])
        global_hints = self.retrieve("Synthetic Birch Trading")["hints"]
        self.assertTrue(global_hints)
        self.assertFalse(any("corrective_guidance" in h for h in global_hints))
        self.assertNotIn("freight", canonical(global_entry))

    def test_guidance_import_validation_cannot_bypass_redaction(self):
        from getittaxed.audit_memory_guidance import correction_guidance, validate_guidance
        note = "Exclude freight. Prior amount was twenty five thousand, ⅩⅩⅤ and ₹１，２３４.５０. Old run was H1 2026; source was old-report.csv."
        safe = correction_guidance(note)
        validate_guidance(safe)
        self.assertEqual(safe, correction_guidance(safe))
        self.assertNotIn("twenty five", safe)
        self.assertNotIn("XXV", safe)
        self.assertFalse(any(char.isnumeric() for char in safe))
        self.assertNotIn("old-report.csv", safe)
        with self.assertRaises(ValueError):
            validate_guidance("Use the previous answer 234.56")
        with self.assertRaises(ValueError):
            validate_guidance("Use C:\\private\\source.xlsx")
        with self.assertRaises(ValueError):
            self.memory._validate_payload("corrective", {"pattern": {"schema": 1, "category": "other", "fresh_binding_required": True},
                "basis": "user_correction", "guidance": "Exclude freight from purchase value."}, "global")

    def test_guidance_redacts_entire_authorization_and_quoted_credential_values(self):
        from getittaxed.audit_memory_guidance import correction_guidance, validate_guidance
        for header, secret in (("Authorization: Bearer sk-SYNTHETICSECRET", "sk-SYNTHETICSECRET"),
                               ("Authorization: Basic dXNlcjpTeW50aGV0aWNTZWNyZXQ=", "dXNlcjpTeW50aGV0aWNTZWNyZXQ="),
                               ('"api_key": "sk-SYNTHETICSECRET"', "sk-SYNTHETICSECRET"),
                               ('“client_secret”: “SYNTHETICSECRET”', "SYNTHETICSECRET"),
                               ("token: SYNTHETICSECRET", "SYNTHETICSECRET"),
                               ("password: synthetic secret passphrase", "secret passphrase")):
            with self.subTest(header=header):
                sanitized = correction_guidance(header + "; exclude freight from purchase value.")
                self.assertNotIn(secret, sanitized)
                self.assertEqual("{redacted_credential}; exclude freight from purchase value.", sanitized)
                self.assertIn("exclude freight from purchase value", sanitized)
                validate_guidance(sanitized)

    def test_spaced_credential_label_saves_one_complete_redacted_correction(self):
        imported = self.import_history()
        self.memory.approve(imported["id"])
        result = self.memory.correct(imported["id"], "source_population",
                                     "API  key: sk-SYNTHETICSECRET; exclude freight from purchase value.")
        saved = self.memory.get(result["id"])
        self.assertEqual("{redacted_credential}; exclude freight from purchase value.", saved["payload"]["guidance"])
        self.assertEqual("user_approved", saved["trust"])
        self.assertEqual("invalidated", self.memory.get(imported["id"])["state"])
        self.assertNotIn("sk-SYNTHETICSECRET", canonical(self.retrieve()["hints"]))

    def test_rejected_correction_preserves_previous_entries_and_lifecycle_atomically(self):
        imported = self.import_history()
        self.memory.approve(imported["id"])
        ids = [imported["id"], *imported["candidate_ids"]]
        previous = {ident: self.memory.get(ident) for ident in ids}
        hints = self.retrieve()["hints"]
        # A real database constraint fails insertion after validation. The
        # original and all its descendants must survive with unchanged history.
        with self.memory._db(write=True) as db:
            db.execute("""CREATE TRIGGER reject_correction_insert BEFORE INSERT ON memory_entries
                          WHEN NEW.layer='corrective' BEGIN SELECT RAISE(ABORT,'synthetic storage rejection'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic storage rejection"):
            self.memory.correct(imported["id"], "source_population", "Exclude freight from purchase value.")
        self.assertEqual(previous, {ident: self.memory.get(ident) for ident in ids})
        self.assertEqual(hints, self.retrieve()["hints"])
        self.assertEqual(0, self.memory.list(layer="corrective")["total"])

    def test_persistence_configuration_and_working_memory_are_model_independent(self):
        item = self.import_history()
        self.memory.dispatch("memory.approve", {"id": item["id"]})
        work = self.memory.record_working("f" * 32, {"company": self.company}, template_sha256="1" * 64,
                                         source_sha256="2" * 64, phase="planning", task_summary={"completed": 2, "total": 8})
        reopened = MemoryStore(self.data)
        self.assertEqual("planning", reopened.dispatch("memory.get", {"id": work["id"]})["payload"]["phase"])
        reopened.dispatch("memory.configure", {"enabled": False})
        self.assertFalse(MemoryStore(self.data).status()["enabled"])
        self.assertEqual([], self.retrieve()["hints"])
        reopened.dispatch("memory.configure", {"enabled": True})
        self.assertTrue(self.retrieve()["hints"])
        self.assertFalse(any(h["layer"] == "working" for h in self.retrieve()["hints"]))

    def test_export_import_validates_bytes_resets_trust_and_retains_history(self):
        item = self.import_history()
        self.memory.dispatch("memory.approve", {"id": item["id"]})
        package = self.root / "memory.gtmemory"
        result = self.memory.dispatch("memory.backup", {"output_path": str(package)})
        self.assertTrue(package.is_file())
        self.assertEqual(workbooks.digest_file(package), result["sha256"])
        target = MemoryStore(self.root / "new-install")
        imported = target.dispatch("memory.import", {"package_path": str(package)})
        self.assertGreater(imported["imported"], 0)
        entries = target.dispatch("memory.list", {})["entries"]
        self.assertTrue(all(e["trust"] == "pending" for e in entries))
        self.assertEqual([], target.retrieve(workbooks.inspect_template(self.template), {}, {"company": self.company})["hints"])
        episode = next(e for e in entries if e["layer"] == "episodic")
        target.dispatch("memory.approve", {"id": episode["id"]})
        self.assertTrue(target.retrieve(workbooks.inspect_template(self.template), {}, {"company": self.company})["hints"])

    def test_import_rejects_symlinks_traversal_and_executable_patterns(self):
        if hasattr(os, "symlink"):
            link = self.source / "linked.csv"
            link.symlink_to(self.template)
            with self.assertRaisesRegex(ValueError, "[Ss]ymbolic|[Ss]ymlink"):
                self.import_history()
            link.unlink()
        bad = self.root / "traversal.gtmemory"
        with zipfile.ZipFile(bad, "w") as package:
            package.writestr("../escape", "bad")
            package.writestr("memory.json", "{}")
        with self.assertRaises(ValueError):
            self.memory.dispatch("memory.import", {"package_path": str(bad)})
        self.assertFalse((self.root / "escape").exists())
        from getittaxed.audit_memory_patterns import validate_pattern
        with self.assertRaises(ValueError):
            validate_pattern({"schema": 1, "kind": "expression", "expression": "__import__('os').system('boom')"})
        with self.assertRaises(ValueError):
            validate_pattern({"schema": 1, "value": "234.56"})

    def test_procedural_extraction_discards_scope_ids_thresholds_and_literal_text(self):
        task = {"kind": "aggregate", "depends_on": [], "operation": {"aggregate": "sum", "table_id": "secret-file-id",
            "field": "PrivateAmount", "filters": [{"field": "Amount", "op": "gt", "value": "25"}],
            "scope_fields": {"company": "Synthetic Cedar Trading"}, "rounding": {"places": 2, "mode": "half_up"}}}
        pattern = method_from_task(task)
        wire = canonical(pattern)
        for forbidden in ("secret-file-id", "PrivateAmount", self.company, '"25"', "half_up"):
            self.assertNotIn(forbidden, wire)
        self.assertIn("current_comparison_operator", wire)
        self.assertIn("current_requirement_literal", wire)

    def test_company_mappings_are_useful_literals_but_never_global_or_numeric(self):
        result = self.memory.dispatch("memory.add_mapping", {"company": self.company,
            "mapping_kind": "field", "logical": "Net amount", "physical": "Net Sales", "schema_headers": ["Company", "Net Sales"]})
        template = workbooks.inspect_template(self.template)
        inventory = {"tables": [{"columns": ["Company", "Net Sales"]}]}
        hints = self.memory.retrieve(template, inventory, {"company": self.company})["hints"]
        self.assertEqual("Net Sales", hints[0]["labels"][0]["physical"])
        self.assertEqual([], self.memory.retrieve(template, inventory, {"company": "Synthetic Birch Trading"})["hints"])
        self.assertEqual([], self.memory.retrieve(template, inventory, {})["hints"])
        self.memory.dispatch("memory.approve", {"id": result["id"], "scope": "global"})
        global_hints = self.memory.retrieve(template, inventory, {"company": "Synthetic Birch Trading"})["hints"]
        self.assertTrue(global_hints)
        self.assertNotIn("Net Sales", canonical(global_hints))
        with self.assertRaises(ValueError):
            self.memory.dispatch("memory.add_mapping", {"company": self.company,
                "mapping_kind": "field", "logical": "Net amount", "physical": "Total above 25"})
        alias = self.memory.dispatch("memory.add_mapping", {"company": self.company,
            "mapping_kind": "alias", "logical": self.company, "physical": "Cedar"})
        self.assertEqual("user_approved", alias["trust"])
        self.assertNotIn("Cedar", canonical(self.memory.retrieve(template, inventory, {"company": "Synthetic Birch Trading"})))

    def test_changed_template_structure_keeps_relevant_company_methods_and_current_mappings(self):
        imported = self.import_history()
        self.memory.approve(imported["id"])
        mapped = self.memory.add_mapping(company=self.company, mapping_kind="field", logical="Net amount", physical="Amount")
        book = load_workbook(self.template)
        book.active.title = "Renamed current audit"
        book.create_sheet("New annexure")["A1"] = "Additional current requirement"
        book.active["D1"] = "A newly added report column"
        book.save(self.template)
        book.close()
        inventory = {"sha256": "a" * 64, "tables": [{"columns": ["Company", "Amount"]}]}
        hints = self.memory.retrieve(workbooks.inspect_template(self.template), inventory, {"company": self.company})["hints"]
        self.assertTrue(any(h["id"] == mapped["id"] and h["relevance"] == "current_source_labels" for h in hints))
        self.assertTrue(any(h["layer"] == "procedural" and h["relevance"] == "general_method_pattern" for h in hints))
        self.assertEqual("current_source_labels", hints[0]["relevance"])
        self.assertEqual([], self.memory.retrieve(workbooks.inspect_template(self.template), inventory,
                                                 {"company": "Synthetic Birch Trading"})["hints"])

    def test_approved_changed_narrative_learns_finite_style_without_private_prose(self):
        book = load_workbook(self.template)
        book.active["A8"] = "Observation"
        book.active["B8"] = "Preserve this existing instruction and do not learn it as a new narrative."
        book.save(self.template)
        book.active["B8"] = ("- Accordingly, Synthetic Cedar Trading recorded 234.56 for the threshold 25.\n"
                             "- The retained source evidence indicates a variance and requires further review.")
        book.save(self.report)
        book.close()
        imported = self.import_history()
        self.assertEqual([], self.retrieve()["hints"])
        self.memory.approve(imported["id"])
        hints = self.retrieve()["hints"]
        styles = [h["pattern"]["style"] for h in hints if "style" in h["pattern"]]
        self.assertTrue(styles)
        self.assertEqual("bullets", styles[0]["layout"])
        self.assertEqual("formal", styles[0]["formality_markers"])
        self.assertEqual("present", styles[0]["evidence_markers"])
        for forbidden in (self.company, "234.56", "25", "Accordingly", "Preserve this existing instruction"):
            self.assertNotIn(forbidden, canonical(styles))
        from getittaxed.audit_memory_style import historical_styles, validate_style
        original = workbooks.inspect_template(self.template)
        self.assertEqual([], historical_styles(original, [original]))
        with self.assertRaises(ValueError):
            validate_style({**styles[0], "historical_sentence": "Confidential past answer 234.56"})

    def test_imported_lineage_cannot_approve_another_company(self):
        first = self.memory.dispatch("memory.add_mapping", {"company": self.company,
            "mapping_kind": "field", "logical": "Net amount", "physical": "Net Sales"})
        second = self.memory.dispatch("memory.add_mapping", {"company": "Synthetic Birch Trading",
            "mapping_kind": "field", "logical": "Gross amount", "physical": "Gross Sales"})
        package = self.root / "poisoned-lineage.gtmemory"
        self.memory.export(package)
        with zipfile.ZipFile(package) as archive:
            manifest = json.loads(archive.read("memory.json"))
        manifest["parents"][second["id"]] = first["id"]
        next(e for e in manifest["entries"] if e["id"] == second["id"])["parent_id"] = first["id"]
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("memory.json", canonical(manifest))
        target = MemoryStore(self.root / "other-app")
        with self.assertRaisesRegex(ValueError, "[Cc]ompany|[Ll]ineage"):
            target.import_package(package)
        self.assertEqual(0, target.status()["entries"])

    def test_global_history_is_deidentified_and_import_needs_separate_global_approval(self):
        original = self.memory.dispatch("memory.add_mapping", {"company": self.company,
            "mapping_kind": "field", "logical": "Net amount", "physical": "Net Sales"})
        promoted = self.memory.approve(original["id"], "global")
        package = self.root / "separate-global-approval.gtmemory"
        self.memory.export(package)
        target = MemoryStore(self.root / "other-app")
        target.import_package(package)
        company_entry = next(e for e in target.list()["entries"] if e["scope"] == "company")
        global_entry = next(e for e in target.list()["entries"] if e["scope"] == "global")
        target.approve(company_entry["id"])
        self.assertEqual("pending", target.get(global_entry["id"])["trust"])
        self.memory.invalidate(original["id"], self.company + " confidential client note, amount 234.56")
        global_wire = canonical(self.memory.get(promoted["id"]))
        self.assertNotIn(self.company, global_wire)
        self.assertNotIn("234.56", global_wire)
        self.assertEqual("invalidated", self.memory.get(promoted["id"])["state"])

    def test_artifact_tampering_fails_approval_import_and_verified_learning(self):
        item = self.import_history()
        package = self.root / "tampered-artifact.gtmemory"
        self.memory.export(package)
        with zipfile.ZipFile(package) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        artifact_name = next(name for name in members if name.startswith("artifacts/"))
        altered = bytearray(members[artifact_name])
        altered[len(altered) // 2] ^= 1
        members[artifact_name] = bytes(altered)
        with zipfile.ZipFile(package, "w") as archive:
            for name, payload in members.items():
                archive.writestr(name, payload)
        other = MemoryStore(self.root / "other-install")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            other.import_package(package)
        self.assertEqual(0, other.status()["entries"])
        retained = item["provenance"]["artifacts"][0]
        self.memory.artifact_path(retained["sha256"]).write_bytes(b"not the retained workbook")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.memory.approve(item["id"])
        directory, record = self.make_verified_run()
        Path(record["reports"][0]).write_bytes(b"replaced after verification")
        with self.assertRaisesRegex(ValueError, "publication receipt"):
            self.memory.learn_run(directory)

    def test_delete_removes_unshared_private_snapshots_and_disable_stops_learning(self):
        item = self.import_history()
        retained = [a["sha256"] for a in item["provenance"]["artifacts"]]
        result = self.memory.delete(item["id"])
        self.assertEqual(3, len(result["deleted_ids"]))
        self.assertEqual(0, self.memory.status()["entries"])
        self.assertEqual(0, self.memory.status()["artifact_bytes"])
        for digest in retained:
            self.assertFalse((self.memory.artifacts / (digest + ".blob")).exists())
        self.assertTrue(self.template.is_file())
        self.assertTrue((self.source / "rows.csv").is_file())
        directory, record = self.make_verified_run()
        self.memory.configure(enabled=False)
        self.assertFalse(self.memory.learn_run(directory)["learned"])
        self.assertEqual(0, self.memory.status()["entries"])

    def test_run_artifact_change_between_validation_and_snapshot_is_rejected(self):
        directory, record = self.make_verified_run()
        snapshot = self.memory._snapshot
        def racing_snapshot(path, role, name=None):
            if role == "plan":
                Path(path).write_text("{}", encoding="utf-8")
            return snapshot(path, role, name)
        with patch.object(self.memory, "_snapshot", racing_snapshot):
            with self.assertRaisesRegex(ValueError, "Verified plan changed"):
                self.memory.learn_run(directory)
        self.assertEqual(0, self.memory.status()["entries"])
        self.assertEqual(0, self.memory.status()["artifact_bytes"])

    def test_backup_cannot_overwrite_any_private_application_data(self):
        sensitive = self.data / "audit.db"
        sensitive.write_bytes(b"private original audit receipts")
        for path in (sensitive, self.data / "settings.json", self.data / "runs" / "new.zip"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(ValueError, "private application data"):
                    self.memory.export(path)
        self.assertEqual(b"private original audit receipts", sensitive.read_bytes())

    def test_failed_import_removes_only_new_unreferenced_artifacts(self):
        existing = self.import_history()
        previous = self.memory.status()["artifact_bytes"]
        source = self.root / "failed-source"
        source.mkdir()
        (source / "new.csv").write_text("Company,Amount\nBroken,333.33\n", encoding="utf-8")
        broken = self.root / "broken-report.xlsx"
        broken.write_bytes(b"not an OOXML report")
        with self.assertRaises(zipfile.BadZipFile):
            self.import_history(source_path=str(source), report_paths=[str(broken)])
        self.assertEqual(previous, self.memory.status()["artifact_bytes"])
        self.assertEqual(3, self.memory.status()["entries"])
        for item in existing["provenance"]["artifacts"]:
            self.assertTrue(self.memory.artifact_path(item["sha256"]).is_file())
        with self.memory._db() as db:
            self.assertEqual(0, db.execute("SELECT COUNT(*) FROM memory_artifact_pending").fetchone()[0])

    def test_failed_import_cleanup_cannot_remove_another_concurrent_imports_artifact(self):
        other = MemoryStore(self.data)
        a_ready, b_ready, fail_a, finish_b = (threading.Event() for _ in range(4))
        errors, results = [], []
        original_a, original_b = self.memory._snapshot, other._snapshot
        def delayed_a(path, role, name=None):
            result = original_a(path, role, name)
            if role == "template":
                a_ready.set()
                if not fail_a.wait(10):
                    raise TimeoutError("Other import did not register its pending reference")
                raise ValueError("Synthetic failure after retaining a shared artifact")
            return result
        def delayed_b(path, role, name=None):
            result = original_b(path, role, name)
            if role == "template":
                b_ready.set()
                if not finish_b.wait(10):
                    raise TimeoutError("Failed import cleanup did not finish")
            return result
        def run_a():
            try:
                self.import_history()
            except Exception as exc:
                errors.append(exc)
        def run_b():
            try:
                results.append(other.import_history(template_path=self.template, source_path=self.source,
                    report_paths=[self.report], company=self.company))
            except Exception as exc:
                errors.append(exc)
        with patch.object(self.memory, "_snapshot", delayed_a), patch.object(other, "_snapshot", delayed_b):
            a, b = threading.Thread(target=run_a), threading.Thread(target=run_b)
            a.start()
            try:
                self.assertTrue(a_ready.wait(10))
                b.start()
                self.assertTrue(b_ready.wait(10))
                fail_a.set()
                a.join(10)
                self.assertFalse(a.is_alive())
                self.assertTrue(self.memory.artifact_path(workbooks.digest_file(self.template)).is_file())
            finally:
                fail_a.set()
                finish_b.set()
                a.join(10)
                if b.ident is not None:
                    b.join(10)
        self.assertEqual(1, len(errors), errors)
        self.assertIsInstance(errors[0], ValueError)
        self.assertEqual(1, len(results), results)
        self.assertEqual(3, other.status()["entries"])
        for artifact in results[0]["provenance"]["artifacts"]:
            self.assertEqual(artifact["sha256"], workbooks.digest_file(other.artifact_path(artifact["sha256"])))

    def make_verified_run(self):
        run_id = "a" * 32
        directory = self.data / "runs" / run_id
        directory.mkdir(parents=True)
        snapshot = directory / "template.xlsx"
        snapshot.write_bytes(self.template.read_bytes())
        template = workbooks.inspect_template(snapshot)
        inventory = sources.index_sources(self.source, directory / "evidence")
        task = {"id": "total", "sheet": "Review", "target": "B2", "kind": "aggregate", "depends_on": [],
                "requirement_refs": [{"sheet": "Review", "cell": "A1", "text": "Sum Amount where Amount exceeds 25."}],
                "operation": {"aggregate": "sum", "table_id": inventory["tables"][0]["id"], "field": "Amount",
                              "filters": [{"field": "Amount", "op": "gt", "value": "25"}]}}
        task["operation"] = with_headers(task["operation"], {
            inventory["tables"][0]["id"]: source_header(["Company", "Amount"], task["requirement_refs"][0])})
        scope = {"company": self.company, "branch": None, "period_start": None, "period_end": None}
        plan = {"version": 1, "template_sha256": template["sha256"], "scope": scope, "tasks": [task],
                "cells": [{"sheet": "Review", "cell": "B2", "kind": "output", "reason": "Requested total", "task_id": "total"}], "issues": []}
        context = {"inventory": inventory, "scope": {}, "template_path": str(snapshot), "upstream": {}}
        result = execution.execute_task(task, context)
        checks = execution.verify_task(task, result, context)
        self.assertTrue(checks["passed"], checks)
        ledger = Ledger(self.data / "audit.db")
        branch_key = json.dumps([self.company, None], ensure_ascii=False)
        ledger.begin(run_id, branch_key, fingerprint(plan), {"total": "total"})
        attempt = ledger.claim(run_id, branch_key, "total", 4)
        ledger.complete_attempt(run_id, branch_key, "total", attempt, result=result, verification=checks)
        output = self.root / "reports"
        output.mkdir()
        report = output / "branch-VERIFIED.xlsx"
        structure = workbooks.write_report(snapshot, report, result["writes"])
        structure["independent_saved_checks"] = verify_saved_report(snapshot, report, result["writes"], [])
        attempt = ledger.claim_publication(run_id, branch_key + ":workbook")
        ledger.complete_publication(run_id, branch_key + ":workbook", attempt,
                                    receipt={"sha256": workbooks.digest_file(report), "structure": structure})
        branch = {"scope": scope, "status": "verified", "report": str(report), "summary": {"required_cells": 1}, "issues": []}
        manifest = {"run_id": run_id, "status": "verified", "template_sha256": template["sha256"],
                    "source_sha256": inventory["sha256"], "branches": [branch], "reports": [str(report)], "issues": [],
                    "summary": {"required_cells": 1, "verified_cells": 1, "unresolved_cells": 0}, "demonstration": False}
        record = {**manifest, "snapshot_path": str(snapshot), "snapshot_sha256": template["sha256"], "output_dir": str(output)}
        for name, value in (("run.json", record), ("plan.json", plan), ("source-inventory.json", inventory)):
            (directory / name).write_text(canonical(value), encoding="utf-8")
        (output / "run-manifest.json").write_text(canonical(manifest), encoding="utf-8")
        (directory / "input-commitment.json").write_text(canonical({"template_sha256": template["sha256"],
            "plan_sha256": workbooks.digest_file(directory / "plan.json"),
            "inventory_file_sha256": workbooks.digest_file(directory / "source-inventory.json")}), encoding="utf-8")
        return directory, record

    def test_verified_run_learns_from_local_receipts_and_is_idempotent(self):
        directory, record = self.make_verified_run()
        result = self.memory.learn_run(directory, record)
        self.assertTrue(result["learned"])
        hints = self.retrieve()["hints"]
        self.assertTrue(hints)
        self.assertTrue(any(h["trust"] == "engine_verified" for h in hints))
        self.assertNotIn("234.56", canonical(hints))
        self.assertEqual(result["entry_ids"], self.memory.learn_run(directory)["entry_ids"])
        rows = self.memory.dispatch("memory.list", {})["entries"]
        self.assertTrue(any(row["layer"] == "episodic" for row in rows))
        self.assertTrue(any(row["layer"] == "procedural" for row in rows))
        self.assertTrue(any(row["layer"] == "semantic" for row in rows))

    def test_tampered_or_model_only_run_cannot_gain_engine_trust(self):
        directory, record = self.make_verified_run()
        (directory / "plan.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.memory.learn_run(directory, record)
        self.assertEqual([], self.memory.dispatch("memory.list", {})["entries"])
        with self.assertRaises(ValueError):
            self.memory.dispatch("memory.learn_run", {"status": "verified", "model_says_passed": True})

    @unittest.skipUnless(os.name == "nt", "Windows short-path identity requires the Windows filesystem API")
    def test_windows_short_path_aliases_preserve_run_confinement(self):
        import ctypes
        from ctypes import wintypes
        directory, record = self.make_verified_run()
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        kernel.GetShortPathNameW.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = kernel.GetShortPathNameW(str(directory.resolve()), buffer, len(buffer))
        if not length or length >= len(buffer):
            self.skipTest("This Windows filesystem does not expose a short path for the fixture")
        short = Path(buffer.value)
        self.assertTrue(self.memory.learn_run(short, record)["learned"])
        outside = self.root / ("b" * 32)
        outside.mkdir()
        with self.assertRaisesRegex(ValueError, "private run store"):
            self.memory.learn_run(outside)

    def test_two_branch_service_learns_then_uses_current_threshold_and_current_amounts(self):
        from engine.tests.test_service_release import model_settings, planner_server
        from getittaxed.demo import create_demo
        from getittaxed.service import Application
        app = Application(self.data)
        self.addCleanup(app.shutdown)
        paths = create_demo(self.root / "learning-service")
        plan = json.loads(Path(paths.pop("plan_path")).read_text(encoding="utf-8"))
        with planner_server(plan) as (port, first_requests):
            app.store.save(model_settings(port))
            first = wait_for_memory_audit(app, app.start({**paths, "execution_mode": "agentic"})["run_id"])
        self.assertEqual("verified", first["status"], first["issues"])
        self.assertEqual(2, first["summary"]["branches"])
        self.assertTrue(first["learning"]["learned"], first["learning"])
        episodes = self.memory.list(layer="episodic")["entries"]
        self.assertEqual(1, len(episodes), "One company episode groups all its verified branch methods")
        learned = self.memory.get(episodes[0]["id"])
        self.assertEqual(2, learned["payload"]["summary"]["branches"])
        self.assertEqual(2, len([a for a in learned["provenance"]["artifacts"] if a["role"] == "report"]))
        old_mapping = next(entry for entry in self.memory.list(layer="semantic")["entries"] if entry["trust"] == "engine_verified")
        self.memory.correct(old_mapping["id"], "source_population",
            "Preserve every source transaction and include all requested source populations; use the current threshold instead of historical 25.")

        # A new current audit uses a different threshold and different source
        # values. Reusing the prior filter or prior answers gives wrong figures.
        book = load_workbook(paths["template_path"])
        current_rule = ("Include transactions with Quantity > 50. Preserve all records; no deduplication. "
                        "Source row 1 contains column headings, not a transaction.")
        book["Scope and instructions"]["B4"] = current_rule
        book["Selected transactions"]["A1"] = "Transactions with Quantity > 50"
        book.save(paths["template_path"])
        book.close()
        source = next(Path(paths["source_path"]).rglob("*.csv"))
        with source.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        new_values = [("45", "699.99"), ("51", "701.25"), ("50", "702.50"), ("49", "801.75"), ("75", "802.80")]
        for row, (quantity, amount) in zip(rows[1:6], new_values):
            row[4], row[5] = quantity, amount
        with source.open("w", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerows(rows)
        for task in plan["tasks"]:
            for predicate in task["operation"].get("filters", []):
                predicate["value"] = "50"
            if task["operation"].get("relation", {}).get("header"):
                task["operation"]["relation"]["header"]["requirement"]["text"] = current_rule
        plan["template_sha256"] = workbooks.digest_file(paths["template_path"])
        with planner_server(plan) as (port, second_requests):
            app.store.save(model_settings(port))
            second = wait_for_memory_audit(app, app.start({**paths, "execution_mode": "agentic"})["run_id"])
        self.assertEqual("verified", second["status"], second["issues"])
        self.assertEqual(2, second["summary"]["branches"])
        self.assertTrue(second["learning"]["learned"], second["learning"])
        totals = set()
        for report in second["reports"]:
            book = load_workbook(report, data_only=True)
            totals.add(str(book["Summary"]["B2"].value))
            self.assertEqual(1, book["Summary"]["B1"].value)
            book.close()
        self.assertEqual({"701.25", "802.8"}, totals)
        incoming = [request["input"] for request in second_requests["requests"] if "input" in request]
        inventories = [request for request in incoming if request.get("phase") == "inventory"]
        plans = [request for request in incoming if request.get("phase") == "plan"]
        self.assertTrue(inventories and plans)
        self.assertTrue(all("historical_learning" not in request for request in inventories),
                        "Independent requirement discovery must not inherit historical assumptions")
        self.assertTrue(any(request.get("historical_learning", {}).get("hints") for request in plans))
        for request in plans:
            guidance = request.get("historical_learning", {})
            wire = canonical(guidance)
            self.assertLessEqual(len(wire.encode("utf-8")), 8192)
            for stale in ('"25"', "300.30", "550.55", "E-002", "transactions.csv"):
                self.assertNotIn(stale, wire)
        self.assertTrue(any("style" in hint["pattern"] for request in plans
                            for hint in request.get("historical_learning", {}).get("hints", [])),
                        "Finite verified observation styles must reach actual observation planning")
        self.assertTrue(any("Preserve every source transaction" in hint.get("corrective_guidance", {}).get("quoted_user_interpretation", "")
                            for request in plans for hint in request.get("historical_learning", {}).get("hints", [])),
                        "The actual planning request must receive meaningful approved manual interpretation")
        saved = json.loads((app._run_path(second["run_id"]) / "plan.json").read_text(encoding="utf-8"))
        self.assertTrue(all(predicate["value"] == "50" for task in saved["tasks"]
                            for predicate in task["operation"].get("filters", [])))


if __name__ == "__main__":
    unittest.main()
