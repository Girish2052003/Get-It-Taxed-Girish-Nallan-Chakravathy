"""An explicit completed-run resume must recheck, without rewriting history."""

import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import getittaxed.service as service
from getittaxed import workers
from getittaxed.contracts import canonical
from getittaxed.requirements import make_manifest
from getittaxed.service import Application
from getittaxed.workbooks import inspect_template
import test_retained_receipt_readmission as retained


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def observed_concurrent_verify(task, result, context):
    directory = Path(context["run_dir"]) / "concurrent-current-checks"
    directory.mkdir(exist_ok=True)
    # Separate worker processes must not append to one shared text file: an
    # append can lose another process's observation on Windows. Exclusive
    # temporary-file creation records every invocation without shared offsets.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                     suffix=".json", delete=False) as handle:
        json.dump({"task": task["id"], "attempt": context["attempt_number"],
                   "upstream": sorted(context["upstream"]),
                   "available": sorted(context["available_upstream"]),
                   "tool_budget": context["max_tool_calls"]}, handle)
    return workers.verify_task(task, result, context)


class CompletedRunReadmissionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def completed(self, *, unknown=False):
        fixture = retained.RetainedReceiptReadmissionTests()
        fixture.root = self.root
        _, plan, context, _ = fixture.fixture(unknown=unknown)
        template = inspect_template(context["template_path"])
        task = plan["tasks"][0]
        plan["scope"]["metadata"] = {"requirement_refs": task["requirement_refs"]}
        plan["cells"] = [
            {"sheet": "Audit", "cell": "A1", "kind": "static", "reason": "Original instruction"},
            {"sheet": "Audit", "cell": "B1", "kind": "output", "task_id": "count", "reason": "Scoped count"},
        ]
        manifest = make_manifest(template, [{"sheet": "Audit", "target": "B1", "metric": "count",
            "description": "The current scoped count", "refs": task["requirement_refs"]}])
        plan_path = self.root / "authored-plan.json"
        plan_path.write_text(canonical(plan))
        app = Application(self.root / "application")
        self.addCleanup(app.shutdown)
        settings = app.store.get()
        settings.update(worker_selection="manual", max_workers=1, repair_limit=0,
                        planning_page_selection="manual", profiles=[], roles={})
        app.store.save(settings)
        with patch.object(app, "_launch"), \
             patch.object(service, "execute_task", retained.historical_execute), \
             patch.object(service, "verify_task", retained.historical_verify):
            run = app.start({"template_path": context["template_path"],
                "source_path": str(Path(context["run_dir"]) / "incoming"),
                "output_dir": str(self.root / "reports"), "plan_path": str(plan_path)},
                authored_requirements=manifest)["run_id"]
            app._run(run, threading.Event())
        record = app.record(run)
        self.assertEqual("verified", record["status"], record["issues"])
        report, = record["reports"]
        branch = json.dumps(["ACME", "East"])
        history = fixture.history(app.ledger)
        return app, run, report, branch, history

    def resume(self, app, run, *, verifier=retained.observed_verify):
        with patch.object(app, "_launch") as launch:
            self.assertEqual({"run_id": run}, app.resume(run))
            launch.assert_called_once_with(run)
        with patch.object(service, "execute_task", retained.forbidden_execution), \
             patch.object(service, "verify_task", verifier):
            app._run(run, threading.Event())
        self.assertFalse((app._run_path(run) / "unexpected-execution").exists())
        self.assertFalse((app._run_path(run) / "model-budget.sqlite").exists())
        return app.record(run)

    def test_completed_success_is_rechecked_without_execution_or_publication_repair(self):
        app, run, report, branch, history = self.completed()
        states = app.ledger.states(run, branch)
        publication = app.ledger.publication_state(run, branch + ":workbook")
        original = digest(report)
        current = self.resume(app, run)
        self.assertEqual("verified", current["status"], current["issues"])
        self.assertEqual([report], current["reports"])
        self.assertEqual([], current.get("historical_reports", []))
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(publication, app.ledger.publication_state(run, branch + ":workbook"))
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))
        self.assertEqual(original, digest(report))
        checked = [json.loads(line) for line in (app._run_path(run) / "current-checks.jsonl").read_text().splitlines()]
        self.assertEqual([1], [row["attempt"] for row in checked])
        self.assertTrue(all(row["tool_budget"] == 0 for row in checked))

    def test_changed_task_completion_order_preserves_completed_workbooks_and_budgets(self):
        app = Application(self.root / "concurrent-application")
        self.addCleanup(app.shutdown)
        settings = app.store.get()
        settings.update(worker_selection="manual", max_workers=4, profiles=[], roles={})
        app.store.save(settings)
        original_run_tasks = service.run_tasks

        def ordered_tasks(*args, reverse=False, **kwargs):
            # Run the actual workers and verifier. Only their arrival order at
            # the publication boundary changes, deterministically.
            outcome = original_run_tasks(*args, **kwargs)
            identities = [task["id"] for task in args[2]["tasks"] if task["id"] in outcome["results"]]
            if reverse:
                identities.reverse()
            outcome["results"] = {identity: outcome["results"][identity] for identity in identities}
            return outcome

        with patch.object(app, "_launch"), patch.object(service, "run_tasks", side_effect=ordered_tasks):
            run = app.dispatch("demo.start", {})["run_id"]
            app._run(run, threading.Event())
        completed = app.record(run)
        self.assertEqual("verified", completed["status"], completed["issues"])
        self.assertEqual(2, len(completed["reports"]))
        branches = [json.dumps([item["scope"]["company"], item["scope"]["branch"]])
                    for item in completed["completed_branches"]]
        states = {branch: app.ledger.states(run, branch) for branch in branches}
        publications = {branch: app.ledger.publication_state(run, branch + ":workbook") for branch in branches}
        history = retained.RetainedReceiptReadmissionTests().history(app.ledger)
        original = {path: Path(path).read_bytes() for path in completed["reports"]}

        inventory = app._run_path(run) / "source-inventory.json"
        inventory_bytes = inventory.read_bytes()
        inventory.write_bytes(inventory_bytes + b"\n")
        try:
            with self.assertRaisesRegex(service.PlanError, "integrity commitment"):
                app.resume(run)
            self.assertEqual("waiting", app.record(run)["status"])
            self.assertEqual([], app.record(run)["reports"])
            self.assertEqual(original, {path: Path(path).read_bytes() for path in original})
        finally:
            inventory.write_bytes(inventory_bytes)

        with patch.object(service, "run_tasks", side_effect=lambda *args, **kwargs: ordered_tasks(*args, reverse=True, **kwargs)):
            current = self.resume(app, run, verifier=observed_concurrent_verify)
        self.assertEqual("verified", current["status"], current["issues"])
        self.assertEqual(completed["reports"], current["reports"])
        self.assertEqual([], current.get("historical_reports", []))
        self.assertEqual(states, {branch: app.ledger.states(run, branch) for branch in branches})
        self.assertEqual(publications, {branch: app.ledger.publication_state(run, branch + ":workbook") for branch in branches})
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))
        self.assertEqual(original, {path: Path(path).read_bytes() for path in original})
        checked = [json.loads(path.read_text(encoding="utf-8"))
                   for path in (app._run_path(run) / "concurrent-current-checks").glob("*.json")]
        self.assertEqual(10, len(checked))
        self.assertTrue(all(row["attempt"] == 1 and row["tool_budget"] == 0 for row in checked))

    def test_completed_old_failure_is_withdrawn_and_historical_files_are_identified(self):
        app, run, report, branch, history = self.completed(unknown=True)
        states = app.ledger.states(run, branch)
        original = digest(report)
        current = self.resume(app, run)
        self.assertNotEqual("verified", current["status"])
        self.assertEqual([], current["reports"])
        self.assertEqual([report], [item["path"] for item in current["historical_reports"]])
        self.assertTrue(all(item["current_acceptance"] == "withheld" for item in current["historical_reports"]))
        self.assertEqual(original, digest(report))
        after = app.ledger.states(run, branch)
        self.assertEqual("failed", after["count"]["state"])
        self.assertEqual(states["count"]["receipt"], after["count"]["receipt"])
        self.assertEqual(1, after["count"]["attempts"])
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))
        output = Path(current["output_dir"])
        status = json.loads((output / "Report status.json").read_text())
        self.assertEqual([], status["current_reports"])
        self.assertEqual(current["historical_reports"], status["historical_reports"])
        summary = (output / "Audit Summary.html").read_text()
        self.assertIn("Historical reports", summary)
        self.assertIn("not current accepted outputs", summary)
        self.assertIn(Path(report).name, summary)

    def test_incomplete_completed_run_recheck_preserves_acceptance_and_publication_budget(self):
        app, run, report, branch, history = self.completed()
        states = app.ledger.states(run, branch)
        publication = app.ledger.publication_state(run, branch + ":workbook")
        original = digest(report)
        paused = self.resume(app, run, verifier=retained.incomplete_negative_verify)
        self.assertEqual("waiting", paused["status"], paused["issues"])
        self.assertEqual([], paused["reports"])
        self.assertEqual([report], [item["path"] for item in paused["historical_reports"]])
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(publication, app.ledger.publication_state(run, branch + ":workbook"))

        self.assertEqual(original, digest(report))
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))
        current = self.resume(app, run)
        self.assertEqual("verified", current["status"], current["issues"])
        self.assertEqual([report], current["reports"])
        self.assertEqual([], current.get("historical_reports", []))
        self.assertEqual(publication, app.ledger.publication_state(run, branch + ":workbook"))

    def assert_withheld_notice(self, app, run, report):
        current = app.record(run)
        self.assertEqual([], current["reports"])
        output = Path(current["output_dir"])
        status = json.loads((output / "Report status.json").read_text())
        self.assertEqual([], status["current_reports"])
        self.assertEqual([report], [item["path"] for item in status["historical_reports"]])
        summary = (output / "Audit Summary.html").read_text()
        self.assertIn("not current accepted outputs", summary)
        self.assertIn("Previous publication manifest", summary)
        self.assertNotIn('<h2>Coverage</h2>', summary)

    def test_rejected_input_withdraws_output_notices_before_launch(self):
        app, run, report, branch, history = self.completed()
        original = digest(report)
        states = app.ledger.states(run, branch)
        output = Path(app.record(run)["output_dir"])
        manifest = digest(output / "run-manifest.json")
        inventory = app._run_path(run) / "source-inventory.json"
        inventory.write_bytes(inventory.read_bytes() + b"\n")
        with patch.object(app, "_launch") as launch:
            with self.assertRaisesRegex(service.PlanError, "integrity commitment"):
                app.resume(run)
            launch.assert_not_called()
        self.assert_withheld_notice(app, run, report)
        self.assertEqual("waiting", app.record(run)["status"])
        self.assertEqual(original, digest(report))
        self.assertEqual(manifest, digest(output / "run-manifest.json"))
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))
        self.assertFalse((app._run_path(run) / "model-budget.sqlite").exists())

    def test_exhausted_run_deadline_withdraws_notices_without_financial_execution(self):
        app, run, report, branch, history = self.completed()
        record = app.record(run)
        original = digest(report)
        states = app.ledger.states(run, branch)
        app._update(run, elapsed_seconds=record["settings"]["run_timeout_seconds"])
        with patch.object(app.local_models, "ensure_for_settings") as ensure:
            app._supervise_invocation(run, threading.Event())
            ensure.assert_not_called()
        self.assertEqual("failed", app.record(run)["status"])
        self.assert_withheld_notice(app, run, report)
        self.assertEqual(original, digest(report))
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))

    def test_malformed_input_commitment_withdraws_current_acceptance_and_emits_status(self):
        app, run, report, branch, history = self.completed()
        states = app.ledger.states(run, branch)
        original = digest(report)
        commitment = app._run_path(run) / "input-commitment.json"
        commitment.write_text("{", encoding="utf-8")
        with patch.object(app, "_launch") as launch, patch.object(app, "emit") as emitted:
            with self.assertRaisesRegex(service.PlanError, "unreadable input integrity"):
                app.resume(run)
            launch.assert_not_called()
        self.assert_withheld_notice(app, run, report)
        self.assertEqual("waiting", app.record(run)["status"])
        self.assertEqual("waiting", emitted.call_args.args[0]["data"]["status"])
        self.assertEqual([], emitted.call_args.args[0]["data"]["reports"])
        self.assertEqual("{", commitment.read_text())
        self.assertEqual(original, digest(report))
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))

    def test_temporarily_unreadable_commitment_withholds_without_revoking_task_history(self):
        app, run, report, branch, history = self.completed()
        states = app.ledger.states(run, branch)
        original = digest(report)
        commitment = app._run_path(run) / "input-commitment.json"
        commitment_hash = digest(commitment)
        with patch.object(service, "_read_input_commitment", side_effect=PermissionError("Synthetic unavailable input")), \
             patch.object(app, "_launch") as launch:
            with self.assertRaisesRegex(PermissionError, "Synthetic unavailable input"):
                app.resume(run)
            launch.assert_not_called()
        self.assert_withheld_notice(app, run, report)
        self.assertTrue(any(item["category"] == "retained_input_unavailable" for item in app.record(run)["issues"]))
        self.assertEqual(commitment_hash, digest(commitment))
        self.assertEqual(original, digest(report))
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))
        current = self.resume(app, run)
        self.assertEqual("verified", current["status"], current["issues"])
        self.assertEqual([report], current["reports"])

    def test_notice_rejects_redirected_output_and_can_retry_withheld_history(self):
        app, run, report, branch, history = self.completed()
        output = Path(app.record(run)["output_dir"])
        moved = output.with_name(output.name + "-retained")
        source = Path(app.record(run)["source_path"])
        original = digest(report)
        inventory = app._run_path(run) / "source-inventory.json"
        inventory.write_bytes(inventory.read_bytes() + b"\n")
        output.rename(moved)
        try:
            try:
                output.symlink_to(source, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"Directory symlinks unavailable: {exc}")
            with patch.object(app, "_launch"):
                with self.assertRaises(service.PlanError):
                    app.resume(run)
            current = app.record(run)
            self.assertEqual([], current["reports"])
            self.assertTrue(any(item["category"] == "report_status_unavailable" for item in current["issues"]))
            self.assertFalse((source / "Report status.json").exists())
            self.assertFalse((source / "Audit Summary.html").exists())
        finally:
            if output.is_symlink():
                output.unlink()
            moved.rename(output)
        with patch.object(app, "_launch"):
            with self.assertRaises(service.PlanError):
                app.resume(run)
        self.assert_withheld_notice(app, run, report)
        self.assertFalse(any(item["category"] == "report_status_unavailable" for item in app.record(run)["issues"]))
        self.assertEqual(original, digest(report))
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))

    def test_failed_supervisor_start_releases_ownership_and_keeps_retry_available(self):
        app, run, report, branch, history = self.completed()
        original = digest(report)
        states = app.ledger.states(run, branch)
        publication = app.ledger.publication_state(run, branch + ":workbook")
        original_start = threading.Thread.start
        failure = RuntimeError("Synthetic supervisor start refusal")

        def refuse_supervisor(thread):
            if thread.name == "audit-supervisor":
                raise failure
            return original_start(thread)

        with patch.object(threading.Thread, "start", refuse_supervisor):
            with self.assertRaises(RuntimeError) as raised:
                app.resume(run)
        self.assertIs(failure, raised.exception)
        self.assertEqual({}, app.active)
        self.assertEqual(set(), app.supervisors)
        self.assertEqual("waiting", app.record(run)["status"])
        self.assertEqual("processing_failure", app.record(run)["issues"][-1]["category"])
        self.assert_withheld_notice(app, run, report)
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(publication, app.ledger.publication_state(run, branch + ":workbook"))
        self.assertEqual(history, retained.RetainedReceiptReadmissionTests().history(app.ledger))
        self.assertEqual(original, digest(report))

        started = threading.Event()
        with patch.object(app, "_supervise_invocation", side_effect=lambda *_: started.set()):
            self.assertEqual({"run_id": run}, app.resume(run))
            self.assertTrue(started.wait(5), "The retry did not start its supervisor")
            with app.lock:
                owner = app.active.get(run)
            if owner is not None:
                owner[1].join(5)
                self.assertFalse(owner[1].is_alive())
        self.assertEqual({}, app.active)
        self.assertEqual(set(), app.supervisors)
        current = self.resume(app, run)
        self.assertEqual("verified", current["status"], current["issues"])
        self.assertEqual([report], current["reports"])
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(publication, app.ledger.publication_state(run, branch + ":workbook"))
        self.assertEqual(original, digest(report))


if __name__ == "__main__":
    unittest.main()
