"""Keep the verified publication directory when its initial spelling is an alias."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import getittaxed.service as service
import test_completed_run_readmission as retained
import test_retained_receipt_readmission as receipt_checks


class OutputDirectoryCommitmentTests(unittest.TestCase):
    def completed_alias(self, *, historical=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        actual = root / "canonical-reports"
        actual.mkdir()
        selected = root / "reports"
        try:
            selected.symlink_to(actual, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Directory aliases unavailable: {exc}")

        fixture = retained.CompletedRunReadmissionTests()
        fixture.root = root
        self.addCleanup(fixture.doCleanups)
        app, run, report, branch, history = fixture.completed()
        destination = Path(report).parent
        if historical:
            # Earlier versions retained the selected spelling even though the
            # actual report paths recorded the admitted canonical directory.
            app._update(run, output_dir=str(selected / destination.name))
        return fixture, app, run, report, branch, history, selected, destination

    def test_initial_output_alias_is_captured_before_rejected_readmission(self):
        fixture, app, run, report, branch, history, selected, destination = self.completed_alias()
        record = app.record(run)
        self.assertEqual(destination, destination.resolve(strict=True))
        self.assertEqual(str(destination), record["output_dir"])
        self.assertNotEqual(selected / destination.name, destination)
        original = Path(report).read_bytes()
        states = app.ledger.states(run, branch)
        publication = app.ledger.publication_state(run, branch + ":workbook")
        manifest = (destination / "run-manifest.json").read_bytes()

        inventory = app._run_path(run) / "source-inventory.json"
        inventory.write_bytes(inventory.read_bytes() + b"\n")
        with patch.object(app, "_launch") as launch:
            with self.assertRaisesRegex(service.PlanError, "integrity commitment"):
                app.resume(run)
            launch.assert_not_called()

        fixture.assert_withheld_notice(app, run, report)
        current = app.record(run)
        self.assertEqual("waiting", current["status"])
        self.assertFalse(any(issue["category"] == "report_status_unavailable" for issue in current["issues"]))
        self.assertEqual(original, Path(report).read_bytes())
        self.assertEqual(manifest, (destination / "run-manifest.json").read_bytes())
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(publication, app.ledger.publication_state(run, branch + ":workbook"))
        self.assertEqual(history, receipt_checks.RetainedReceiptReadmissionTests().history(app.ledger))
        notice = json.loads((destination / "Report status.json").read_text(encoding="utf-8"))
        self.assertEqual([], notice["current_reports"])
        self.assertEqual([report], [item["path"] for item in notice["historical_reports"]])

    def reject_retained_input(self, app, run):
        inventory = app._run_path(run) / "source-inventory.json"
        inventory.write_bytes(inventory.read_bytes() + b"\n")
        with patch.object(app, "_launch") as launch:
            with self.assertRaisesRegex(service.PlanError, "integrity commitment"):
                app.resume(run)
            launch.assert_not_called()

    def test_historical_alias_uses_its_recorded_report_parent_without_rewriting_history(self):
        fixture, app, run, report, branch, history, selected, destination = self.completed_alias(historical=True)
        original = Path(report).read_bytes()
        manifest = (destination / "run-manifest.json").read_bytes()
        states = app.ledger.states(run, branch)
        publication = app.ledger.publication_state(run, branch + ":workbook")
        selected_spelling = app.record(run)["output_dir"]
        self.reject_retained_input(app, run)
        fixture.assert_withheld_notice(app, run, report)
        current = app.record(run)
        self.assertEqual(selected_spelling, current["output_dir"])
        self.assertEqual("waiting", current["status"])
        self.assertFalse(any(issue["category"] == "report_status_unavailable" for issue in current["issues"]))
        self.assertEqual(original, Path(report).read_bytes())
        self.assertEqual(manifest, (destination / "run-manifest.json").read_bytes())
        self.assertEqual(states, app.ledger.states(run, branch))
        self.assertEqual(publication, app.ledger.publication_state(run, branch + ":workbook"))
        self.assertEqual(history, receipt_checks.RetainedReceiptReadmissionTests().history(app.ledger))

    def test_historical_alias_rejects_a_retargeted_parent(self):
        fixture, app, run, report, branch, history, selected, destination = self.completed_alias(historical=True)
        original = Path(report).read_bytes()
        old_notice = (destination / "Report status.json").read_bytes()
        foreign = selected.with_name("unrelated-output")
        (foreign / destination.name).mkdir(parents=True)
        selected.unlink()
        selected.symlink_to(foreign, target_is_directory=True)
        self.reject_retained_input(app, run)
        current = app.record(run)
        self.assertEqual([], current["reports"])
        self.assertTrue(any(issue["category"] == "report_status_unavailable" for issue in current["issues"]))
        self.assertFalse((foreign / destination.name / "Report status.json").exists())
        self.assertFalse((foreign / destination.name / "Audit Summary.html").exists())
        self.assertEqual(old_notice, (destination / "Report status.json").read_bytes())
        self.assertEqual(original, Path(report).read_bytes())

    def test_historical_alias_rejects_a_redirected_leaf(self):
        fixture, app, run, report, branch, history, selected, destination = self.completed_alias(historical=True)
        original = Path(report).read_bytes()
        moved = destination.with_name(destination.name + "-retained")
        foreign = selected.with_name("unrelated-output")
        foreign.mkdir()
        destination.rename(moved)
        try:
            destination.symlink_to(foreign, target_is_directory=True)
            self.reject_retained_input(app, run)
            current = app.record(run)
            self.assertEqual([], current["reports"])
            self.assertTrue(any(issue["category"] == "report_status_unavailable" for issue in current["issues"]))
            self.assertFalse((foreign / "Report status.json").exists())
            self.assertFalse((foreign / "Audit Summary.html").exists())
            self.assertEqual(original, (moved / Path(report).name).read_bytes())
        finally:
            destination.unlink()
            moved.rename(destination)


if __name__ == "__main__":
    unittest.main()
