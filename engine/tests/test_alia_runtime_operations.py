"""Synthetic retained evidence, consent, real preparation and bounded worker tests."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import multiprocessing as mp
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from getittaxed.config import atomic_json
from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence.alia.lifecycle import Coordination, RuntimeController, locked, runtime_command
from getittaxed.intelligence.alia.runtime import RuntimeClient
from getittaxed.intelligence.alia.operational_runtime import OperationalRuntime, _tree_signature
from getittaxed.intelligence.alia.policy import PolicyStore
from getittaxed.intelligence.alia.supervisor import ProactiveSupervisor
from getittaxed.intelligence.runtime import LearningInterrupted
from getittaxed.intelligence.source_index import SourceIndex
from getittaxed.intelligence.store import canonical
from getittaxed.sources import index_sources


AVAILABLE = {"cpu_percent": 20., "available_bytes": 8 * 1024**3, "available_cores": 4,
             "on_ac": True, "battery_present": False, "battery_percent": None}


def sha(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def blocked_worker(data_dir, identity, config, connection, stop):
    """Explicitly synthetic unresponsive reader for actual process termination."""
    time.sleep(20)


class OperationsFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="alia-operations-synthetic-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "selected-source"
        self.source.mkdir()
        self.data = self.root / "private"
        self.service = IntelligenceService(self.data)
        self.addCleanup(self.service.close)
        self.service.configure({"background_idle_seconds": 1, "source_scan_rows": 16,
            "max_items": 8, "sample_rows_per_table": 4, "source_index_timeout_ms": 10000,
            "source_index_max_items": 128, "memory_reserve_mb": 0, "max_memory_mb": 256})
        self.service.notify_activity(idle_ms=2000)
        self.policy = PolicyStore(self.data)
        self.operations = OperationalRuntime(self.service, policy=self.policy)
        self.company, self.branch = "Synthetic firm", "north"
        self.scope = self.service.store.scope(self.company, branch=self.branch)
        self.params = {"company": self.company, "branch": self.branch, "expected_scope": self.scope["key"]}
        self.write_source()

    def write_source(self, marker="OriginalMarker", rows=24):
        (self.source / "records.csv").write_text("Category,Value\n" + "".join(f"{marker},{row}\n" for row in range(rows)), encoding="utf-8")

    def capture(self, *, created=None, status="verified", branch=None):
        identity = uuid.uuid4().hex
        directory = self.data / "runs" / identity
        directory.mkdir(parents=True)
        inventory = index_sources(self.source, directory / "evidence")
        atomic_json(directory / "source-inventory.json", inventory)
        commitment = sha(directory / "source-inventory.json")
        record = {"run_id": identity, "status": status, "created_at": created or datetime.now(timezone.utc).isoformat(),
            "intelligence_contract": 1, "intelligence_config": self.service.config(),
            "intelligence_namespace_available": True,
            "source_capture": {"path": str(self.source), "inventory_file_sha256": commitment}}
        atomic_json(directory / "run.json", record)
        atomic_json(directory / "input-commitment.json", {"inventory_file_sha256": commitment})
        selected_branch = self.branch if branch is None else branch
        pin = self.service.pin(identity, self.company, branch=selected_branch)
        self.service.cognitive.capture(company=self.company, branch=selected_branch, inventory=inventory, expected_scope=pin["scope"]["key"])
        return identity, inventory, commitment

    def authorize(self, run_id):
        return self.operations.dispatch("intelligence.alia.source.authorize", {**self.params, "run_id": run_id, "consent": True})

    def claim(self, kind, payload, *, key=None):
        identity = self.operations._enqueue(self.scope, kind, key or uuid.uuid4().hex, payload)
        with self.service.store.db() as database:
            database.execute("UPDATE alia_operation_jobs SET state='running',passes=passes+1 WHERE id=?", (identity,))
            return self.operations._job(database.execute("SELECT * FROM alia_operation_jobs WHERE id=?", (identity,)).fetchone())

    def source_job(self, source_id):
        source = self.operations._source(source_id, self.scope["key"])
        return self.claim("source_refresh", {"source_id": source_id, "source_epoch": source["epoch"]})

    def state(self, identity):
        with self.service.store.db() as database:
            return dict(database.execute("SELECT * FROM alia_operation_jobs WHERE id=?", (identity,)).fetchone())

    def sample(self, inventory, *, cancelled=lambda: False):
        return self.operations._prepare(inventory, self.scope, self.service.config(), cancelled)


class PermissionsAndRetention(OperationsFixture):
    def test_only_new_selections_after_disclosed_consent_register_and_revoke_is_sticky(self):
        old, _, _ = self.capture(created="2020-01-01T00:00:00+00:00")
        self.assertEqual("not_authorized", self.operations.register_selected_source(old, self.company, self.branch)["status"])
        self.policy.configure({"prepare_selected_sources": True}, consent=True, service=self.service)
        self.assertEqual("selection_predates_permission", self.operations.register_selected_source(old, self.company, self.branch)["reason"])
        current, _, _ = self.capture()
        registered = self.operations.register_selected_source(current, self.company, self.branch, self.scope["key"])
        self.assertEqual("authorized", registered["status"])
        reopened = OperationalRuntime(self.service)
        status = reopened.dispatch("intelligence.alia.source.status", self.params)
        self.assertEqual(self.scope["key"], status["scope"])
        self.assertEqual("new_selection_policy", status["sources"][0]["authorization"])
        self.assertTrue(status["sources"][0]["active_permission"])
        reopened.dispatch("intelligence.alia.source.revoke", {**self.params, "source_id": registered["source_id"]})
        another, _, _ = self.capture()
        self.assertEqual("revoked", reopened.register_selected_source(another, self.company, self.branch)["status"])
        self.assertEqual("authorized", self.authorize(another)["status"])
        south = self.service.store.scope(self.company, branch="south")
        with self.assertRaises(ValueError):
            reopened.dispatch("intelligence.alia.source.authorize", {"company": self.company, "branch": "south", "run_id": another, "consent": True})
        self.assertNotEqual(south["key"], self.scope["key"])

    def test_consent_epoch_withdrawal_does_not_restore_old_watches_on_reenable(self):
        self.policy.configure({"prepare_selected_sources": True}, consent=True, service=self.service)
        identity, _, _ = self.capture()
        registered = self.operations.register_selected_source(identity, self.company, self.branch)
        job = self.source_job(registered["source_id"])
        self.assertTrue(self.operations._valid(job))
        self.policy.configure({"prepare_selected_sources": False})
        self.assertFalse(self.operations._valid(job))
        self.policy.configure({"prepare_selected_sources": True}, consent=True, service=self.service)
        self.assertFalse(self.operations._valid(job))
        self.assertFalse(self.operations.dispatch("intelligence.alia.source.status", self.params)["sources"][0]["active_permission"])

    def test_retained_snapshot_preparation_ignores_changed_original_and_resumes_real_coverage(self):
        identity, inventory, commitment = self.capture()
        originals = {str(path): sha(path) for path in (self.data / "runs" / identity).rglob("*") if path.is_file()}
        self.write_source("ChangedOriginal", 80)
        job = self.claim("source_prepare", {"run_id": identity, "inventory_sha256": commitment})
        first = self.operations.execute(job, self.service.config())
        self.assertEqual("partial", first["status"])
        visited = first["cumulative_sequential_rows"]
        reopened = OperationalRuntime(self.service)
        final = first
        for _ in range(5):
            final = reopened.execute(job, self.service.config())
            if final["complete"]:
                break
        self.assertTrue(final["complete"])
        self.assertGreater(final["cumulative_sequential_rows"], visited)
        self.assertEqual(sum(table["row_count"] for table in inventory["tables"]), final["cumulative_sequential_rows"])
        self.assertEqual(originals, {path: sha(path) for path in originals})
        index = SourceIndex(self.service.store)
        self.assertTrue(index.search(inventory, "OriginalMarker", scope=self.scope["key"]))
        self.assertFalse(index.search(inventory, "ChangedOriginal", scope=self.scope["key"]))
        self.assertFalse(index.search(inventory, "OriginalMarker", scope=self.service.store.scope(self.company, branch="south")["key"]))

    def test_live_refresh_commits_separate_current_snapshot_and_leaves_audit_evidence_unchanged(self):
        identity, original, _ = self.capture()
        before = {str(path): sha(path) for path in (self.data / "runs" / identity).rglob("*") if path.is_file()}
        source_id = self.authorize(identity)["source_id"]
        self.write_source("NewCurrentMarker", 8)
        outcome = self.operations.execute(self.source_job(source_id), self.service.config())
        self.assertEqual("completed", outcome["status"])
        self.assertTrue(outcome["changed"])
        self.assertFalse(outcome["audit_inputs_changed"])
        self.assertNotEqual(original["sha256"], outcome["source_sha256"])
        source = self.operations._source(source_id, self.scope["key"])
        prepared = self.operations._inventory({"prepared_inventory": source["payload"]["prepared_inventory"],
            "inventory_sha256": source["payload"]["prepared_sha256"]}, self.scope)
        self.assertEqual(outcome["source_sha256"], prepared["sha256"])
        self.assertTrue(SourceIndex(self.service.store).search(prepared, "NewCurrentMarker", scope=self.scope["key"]))
        self.assertEqual(before, {path: sha(path) for path in before})
        with patch("getittaxed.sources.index_sources", side_effect=AssertionError("Unchanged metadata should skip reading source content")):
            unchanged = self.operations.execute(self.source_job(source_id), self.service.config())
        self.assertFalse(unchanged["changed"])
        self.operations.forget(self.scope["key"])
        self.assertFalse((self.operations.root / source_id).exists())
        self.assertEqual([], self.operations.dispatch("intelligence.alia.source.status", self.params)["sources"])
        self.assertEqual(before, {path: sha(path) for path in before})

    def test_inventory_commitments_and_root_containment_are_enforced(self):
        identity, _, commitment = self.capture()
        job = self.claim("source_prepare", {"run_id": identity, "inventory_sha256": commitment})
        path = self.data / "runs" / identity / "source-inventory.json"
        value = json.loads(path.read_text())
        value["root"] = str(self.root / "another-folder")
        atomic_json(path, value)
        with self.assertRaisesRegex(ValueError, "commitment"):
            self.operations.execute(job, self.service.config())
        with self.assertRaises(ValueError):
            self.operations.dispatch("intelligence.alia.source.authorize", {**self.params, "run_id": "../other", "consent": True})

    def test_new_context_invalidates_old_queued_source_work_before_it_can_replace_index_generation(self):
        self.capture()
        self.operations.schedule()
        with self.service.store.db() as database:
            old = self.operations._job(database.execute("SELECT * FROM alia_operation_jobs WHERE scope=? AND kind='source_prepare'", (self.scope["key"],)).fetchone())
        self.assertTrue(self.operations._valid(old))
        self.write_source("NextSelectedMarker", 8)
        self.capture()
        self.assertFalse(self.operations._valid(old))

    def test_reparse_hint_defers_without_calling_shared_reader(self):
        identity, _, _ = self.capture()
        source_id = self.authorize(identity)["source_id"]
        with patch("getittaxed.intelligence.alia.operational_runtime._tree_signature", return_value={"reparse_points": 1}), \
             patch("getittaxed.sources.index_sources", side_effect=AssertionError("A reparse tree must not be opened")):
            result = self.operations.execute(self.source_job(source_id), self.service.config())
        self.assertEqual("unsupported_reparse_entry", result["reason"])

    def test_existing_preparation_symlink_cannot_redirect_private_writes_into_source(self):
        identity, _, _ = self.capture()
        source_id = self.authorize(identity)["source_id"]
        private = self.operations.root / source_id
        try:
            private.symlink_to(self.source, target_is_directory=True)
        except OSError:
            self.skipTest("Creating an isolated symlink is unavailable on this host.")
        before = (self.source / "records.csv").read_bytes()
        with self.assertRaises(ValueError):
            self.operations.execute(self.source_job(source_id), self.service.config())
        self.assertEqual(before, (self.source / "records.csv").read_bytes())
        private.unlink()
        private.mkdir()
        (private / "evidence").symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.operations.execute(self.source_job(source_id), self.service.config())
        self.assertEqual(before, (self.source / "records.csv").read_bytes())
        (private / "evidence").unlink()
        private.rmdir()
        self.operations.root.rmdir()
        self.operations.root.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(ValueError):
            OperationalRuntime(self.service)
        self.operations.root.unlink()

    def test_source_scan_hint_is_repeatable_and_does_not_follow_links(self):
        nested = self.source / "nested"
        nested.mkdir()
        (nested / "extra.txt").write_text("synthetic")
        first = _tree_signature(self.source, 128)
        self.assertEqual(first, _tree_signature(self.source, 128))
        if hasattr(Path, "symlink_to"):
            try:
                (self.source / "external").symlink_to(self.data, target_is_directory=True)
            except OSError:
                pass
            else:
                linked = _tree_signature(self.source, 128)
                self.assertEqual(first["bytes"], linked["bytes"])
                self.assertEqual(first["entries"] + 1, linked["entries"])


class CacheAndRecovery(OperationsFixture):
    def test_active_pin_cache_protected_and_cancellation_rolls_back_whole_pass(self):
        identity, inventory, _ = self.capture()
        self.sample(inventory)
        with self.service.store.db() as database:
            before = [tuple(row) for row in database.execute("SELECT * FROM source_items ORDER BY id")]
            generation = tuple(database.execute("SELECT * FROM source_collections").fetchone())
        calls = 0
        def cancellation():
            nonlocal calls
            calls += 1
            return calls >= 3
        with self.assertRaises(LearningInterrupted):
            self.sample(inventory, cancelled=cancellation)
        with self.service.store.db() as database:
            self.assertEqual(before, [tuple(row) for row in database.execute("SELECT * FROM source_items ORDER BY id")])
            self.assertEqual(generation, tuple(database.execute("SELECT * FROM source_collections").fetchone()))
        record = json.loads((self.data / "runs" / identity / "run.json").read_text())
        record["status"] = "waiting"
        atomic_json(self.data / "runs" / identity / "run.json", record)
        self.write_source("Changed", 16)
        changed = index_sources(self.source, self.root / "changed-evidence")
        with self.assertRaises(LearningInterrupted):
            self.sample(changed)
        with self.service.store.db() as database:
            self.assertEqual(before, [tuple(row) for row in database.execute("SELECT * FROM source_items ORDER BY id")])

    def test_cache_maintenance_applies_proposal_and_preserves_pins_receipts_and_source_files(self):
        identity, inventory, _ = self.capture(status="waiting")
        self.sample(inventory)
        protected = self.operations._protected_ids(self.scope)
        with self.service.store.db() as database:
            database.execute("INSERT INTO source_items VALUES(?,?,?,?,?,?,?)", (self.scope["key"], "stale-collection", "stale-item", "gone-table", "old-member", canonical({"id": "stale-item"}), 0.))
            database.execute("INSERT INTO source_terms VALUES(?,?,?,?,?)", (self.scope["key"], "stale-collection", "synthetic", "stale-item", 1))
            pins_before = [tuple(row) for row in database.execute("SELECT * FROM pins")]
        source_bytes = (self.source / "records.csv").read_bytes()
        result = self.operations.execute(self.claim("compaction", {}), self.service.config())
        self.assertEqual(1, result["evicted_features"])
        self.assertEqual(len(protected), result["protected_items"])
        self.assertTrue(result["anti_replay_receipts_retained"])
        with self.service.store.db() as database:
            self.assertIsNone(database.execute("SELECT 1 FROM source_items WHERE id='stale-item'").fetchone())
            self.assertTrue(protected <= {row[0] for row in database.execute("SELECT id FROM source_items")})
            self.assertEqual(pins_before, [tuple(row) for row in database.execute("SELECT * FROM pins")])
        self.assertEqual(source_bytes, (self.source / "records.csv").read_bytes())

    def test_crash_recovery_is_durable_and_four_failures_pause_source_without_resetting_attempts(self):
        identity, _, _ = self.capture()
        source_id = self.authorize(identity)["source_id"]
        job = self.source_job(source_id)
        for attempt in range(4):
            reopened = OperationalRuntime(self.service)
            self.assertEqual(1, reopened.recover()["recovered_operations"])
            self.assertEqual(attempt + 1, self.state(job["id"])["failures"])
            if attempt < 3:
                with self.service.store.db() as database:
                    database.execute("UPDATE alia_operation_jobs SET state='running' WHERE id=?", (job["id"],))
        self.assertEqual("failed", self.state(job["id"])["state"])
        self.assertFalse(self.operations.dispatch("intelligence.alia.source.status", self.params)["sources"][0]["active_permission"])
        for _ in range(3):
            self.operations.schedule()
        with self.service.store.db() as database:
            self.assertEqual(1, database.execute("SELECT count(*) FROM alia_operation_jobs WHERE kind='source_refresh'").fetchone()[0])

    def test_repeated_scheduler_pass_does_not_accumulate_pending_refresh_or_compaction(self):
        identity, _, _ = self.capture()
        self.authorize(identity)
        start = time.time()
        for offset in range(5):
            with patch("getittaxed.intelligence.alia.operational_runtime.time.time", return_value=start + 3600 * offset):
                self.operations.schedule()
        with self.service.store.db() as database:
            self.assertEqual(1, database.execute("SELECT count(*) FROM alia_operation_jobs WHERE scope=? AND kind='source_refresh'", (self.scope["key"],)).fetchone()[0])
            self.assertEqual(1, database.execute("SELECT count(*) FROM alia_operation_jobs WHERE scope=? AND kind='compaction'", (self.scope["key"],)).fetchone()[0])

    def test_cancel_rejects_another_branch_and_keeps_completion_and_cancellation_receipts(self):
        job = self.claim("compaction", {}, key="one-logical-operation")
        with self.assertRaises(ValueError):
            self.operations.dispatch("intelligence.alia.operations.cancel", {"company": self.company,
                "branch": "south", "job_id": job["id"]})
        with self.service.store.db() as database:
            database.execute("UPDATE alia_operation_jobs SET state='completed' WHERE id=?", (job["id"],))
        completed = self.operations.dispatch("intelligence.alia.operations.cancel", {**self.params, "job_id": job["id"]})
        self.assertEqual("completed", completed["status"])
        self.assertFalse(completed["changed"])
        queued = self.claim("compaction", {}, key="cancel-this-operation")
        cancelled = self.operations.dispatch("intelligence.alia.operations.cancel", {**self.params, "job_id": queued["id"]})
        self.assertEqual("cancelled", cancelled["status"])
        self.assertFalse(self.operations._valid(queued))
        with self.service.store.db() as database:
            database.execute("DELETE FROM alia_operation_jobs WHERE id=?", (queued["id"],))
        self.operations._enqueue(self.scope, "compaction", "cancel-this-operation", {})
        with self.service.store.db() as database:
            self.assertIsNone(database.execute("SELECT id FROM alia_operation_jobs WHERE id=?", (queued["id"],)).fetchone())


class ProcessAndIntegration(OperationsFixture):
    def test_detached_runtime_prepares_after_gui_and_service_close(self):
        identity, inventory, _ = self.capture()
        self.service.configure({"background_poll_seconds": 1})
        self.policy.configure({"persistent_runtime": True, "login_startup": False}, consent=True, service=self.service)
        controller = RuntimeController(self.data, self.service, lambda: {"network_mode": "offline"})
        self.addCleanup(controller.close)
        def fixture_command(data_dir, action="supervise"):
            value = runtime_command(data_dir, action)
            value[4] = str(Path(__file__).with_name("test_alia_runtime_process.py"))
            return value
        try:
            with patch("getittaxed.intelligence.alia.lifecycle.runtime_command", side_effect=fixture_command):
                # The daemon cannot start optional work until the GUI service
                # has fully closed and this external foreground lease yields.
                with controller.foreground("maintenance"):
                    self.assertEqual("connected", controller.start()["state"])
                    controller.notify_activity(60000)
                    controller.close()
                    self.service.close()
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    rows = OperationalRuntime(self.service).dispatch("intelligence.alia.operations.status", self.params)["jobs"]
                    prepared = [row for row in rows if row["kind"] == "source_prepare" and row["result"].get("rows_examined", 0) > 0]
                    if prepared:
                        break
                    time.sleep(.05)
                else:
                    self.fail("The detached runtime did not prepare retained evidence within its bounded synthetic acceptance window.")
                self.assertTrue(SourceIndex(self.service.store).search(inventory, "OriginalMarker", scope=self.scope["key"]))
                self.assertTrue(RuntimeClient(self.data).request("status")["independent_of_desktop"])
        finally:
            self.policy.configure({"persistent_runtime": False})
            replacement = RuntimeController(self.data, self.service, lambda: {})
            try:
                replacement.quiesce_for_update(timeout=15)
            finally:
                replacement.close()

    def test_real_spawned_reader_updates_shared_index_with_measured_results_and_no_public_paths(self):
        identity, inventory, _ = self.capture()
        config_before = self.service.config()
        result = self.operations.tick(resources=AVAILABLE)
        self.assertEqual("source_prepare", result["kind"])
        self.assertIn(result["result"]["status"], {"completed", "partial"})
        self.assertGreater(result["result"]["rows_examined"], 0)
        self.assertGreater(result["result"]["duration_ms"], 0)
        self.assertTrue(result["resource_adaptation"]["applied"])
        self.assertLessEqual(result["resource_adaptation"]["source_scan_rows"], config_before["source_scan_rows"])
        self.assertEqual(config_before, self.service.config())
        self.assertTrue(SourceIndex(self.service.store).search(inventory, "OriginalMarker", scope=self.scope["key"]))
        status = OperationalRuntime(self.service).dispatch("intelligence.alia.operations.status", self.params)
        self.assertEqual(self.scope["key"], status["scope"])
        self.assertTrue(status["resource_adaptation"]["applied"])
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertNotIn(str(self.root), json.dumps(status))

    def test_resource_adaptation_obeys_cpu_power_memory_and_saved_preferences(self):
        saved = self.service.config()
        self.service.configure({"source_scan_rows": 1000})
        selected = self.operations._adapt(AVAILABLE)
        self.assertLess(selected["source_scan_rows"], 1000)
        for observed, reason in (({**AVAILABLE, "cpu_percent": 99.}, "cpu_busy"),
                                 ({**AVAILABLE, "cpu_percent": None}, "cpu_measurement_unavailable"),
                                 ({**AVAILABLE, "on_ac": None, "battery_present": None}, "power_measurement_unavailable"),
                                 ({**AVAILABLE, "available_bytes": 1}, "memory_busy")):
            self.assertIsNone(self.operations._adapt(observed))
            self.assertEqual(reason, self.operations._adaptation["reason"])
        self.assertEqual(1000, self.service.config()["source_scan_rows"])
        self.assertEqual(saved["max_memory_mb"], self.service.config()["max_memory_mb"])

    def test_disk_budget_is_checked_inside_killable_worker_without_exposing_private_paths(self):
        identity, _, commitment = self.capture()
        job = self.claim("source_prepare", {"run_id": identity, "inventory_sha256": commitment})
        self.policy.configure({"preparation_max_bytes": 1024**2})
        (self.operations.root / "synthetic-existing-cache").write_bytes(b"x" * (1024**2 + 1))
        config = self.operations._adapt(AVAILABLE)
        result = self.operations._isolated(job, config, cancelled=lambda: False)
        self.assertEqual("preparation_storage_budget", result["reason"])
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_actual_process_deadline_and_foreground_cancellation_reap_unresponsive_reader(self):
        identity, _, commitment = self.capture()
        job = self.claim("source_prepare", {"run_id": identity, "inventory_sha256": commitment})
        self.policy.configure({"preparation_timeout_seconds": 1})
        config = self.operations._adapt(AVAILABLE)
        before = {child.pid for child in mp.active_children()}
        with patch("getittaxed.intelligence.alia.operational_runtime._worker", blocked_worker):
            result = self.operations._isolated(job, config, cancelled=lambda: False)
        self.assertEqual("operation_deadline", result["reason"])
        self.assertLess(result["duration_ms"], 5000)
        self.assertEqual(before, {child.pid for child in mp.active_children()})
        stop = threading.Event()
        timer = threading.Timer(.2, stop.set)
        timer.start()
        with patch("getittaxed.intelligence.alia.operational_runtime._worker", blocked_worker):
            cancelled = self.operations._isolated(job, config, cancelled=stop.is_set)
        timer.join()
        self.assertEqual("foreground_or_permission", cancelled["reason"])
        self.assertEqual(before, {child.pid for child in mp.active_children()})

    def test_supervisor_runs_operations_only_under_work_ownership(self):
        self.capture()
        supervisor = ProactiveSupervisor(self.service, self.policy, Coordination(self.data), settings_getter=lambda: {"network_mode": "offline"})
        self.addCleanup(supervisor.close)
        observed = []
        def operation_tick(owner, **kwargs):
            observed.append(locked(supervisor.coordination.root / "work.lock"))
            return {"status": "completed", "result": {"synthetic_probe": True}}
        with patch.object(OperationalRuntime, "tick", operation_tick), patch.object(supervisor, "_experiment"):
            result = supervisor.tick(resources=AVAILABLE)
        self.assertEqual([True], observed)
        self.assertEqual("completed", result["operations"]["status"])

    def test_controller_rpc_routes_private_permissions_and_missing_learning_update_cleanup(self):
        identity, _, _ = self.capture()
        controller = RuntimeController(self.data, self.service, lambda: {"network_mode": "offline"})
        self.addCleanup(controller.close)
        result = controller.dispatch("intelligence.alia.source.authorize", {**self.params, "run_id": identity, "consent": True})
        source = controller.dispatch("intelligence.alia.source.status", self.params)["sources"][0]
        self.assertEqual(result["source_id"], source["id"])
        controller.dispatch("intelligence.alia.source.revoke", {**self.params, "source_id": source["id"]})
        self.assertFalse(controller.dispatch("intelligence.alia.source.status", self.params)["sources"][0]["active_permission"])
        unavailable = RuntimeController(self.data, None, lambda: {})
        self.addCleanup(unavailable.close)
        self.assertEqual("quiesced", unavailable.quiesce_for_update()["state"])
        self.assertTrue(unavailable.coordination.foreground_pending())
        self.assertEqual("learning_unavailable", unavailable.resume_after_update_failure()["state"])
        self.assertFalse(unavailable.coordination.foreground_pending())
        self.assertFalse((unavailable.root / "update-quiescence.json").exists())

    def test_explicit_desktop_launch_refreshes_only_already_authorized_login_command(self):
        self.policy.configure({"persistent_runtime": True, "login_startup": True}, consent=True, service=self.service)
        controller = RuntimeController(self.data, self.service, lambda: {})
        self.addCleanup(controller.close)
        controller._startup = {"registered": False, "backend": "synthetic_previous_version"}
        with patch("getittaxed.intelligence.alia.lifecycle.LoginStartup.configure", return_value={"registered": True}) as register, \
             patch.object(controller, "_client") as client:
            client.return_value.request.return_value = {"generation": "synthetic-current"}
            self.assertEqual("connected", controller.start()["state"])
            register.assert_called_once_with(True)
            self.assertEqual("connected", controller.start()["state"])
            register.assert_called_once_with(True)


if __name__ == "__main__":
    unittest.main()
