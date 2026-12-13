"""Report proposals must pass the real audit and a separate human review."""
import copy
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from openpyxl import load_workbook

from getittaxed.config import atomic_json
from getittaxed.contracts import PlanError, canonical, fingerprint
from getittaxed.demo import create_demo
from getittaxed.learning_context import retained_guidance
from getittaxed.report_review import ReportReviews
from getittaxed.service import Application
from getittaxed.workbooks import digest_file
from engine.tests.test_service_release import model_settings, planner_server, wait_for


class ReportReviewTests(unittest.TestCase):
    def test_real_followup_review_rejects_replacement_number_and_learns_only_checked_method(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = create_demo(root / "fixture")
            plan = json.loads(Path(paths["plan_path"]).read_text(encoding="utf-8"))
            app = Application(root / "app")
            try:
                with planner_server(plan) as (port, state):
                    app.store.save(model_settings(port, max_workers=2))
                    inputs = {k: v for k, v in paths.items() if k != "plan_path"}
                    original = wait_for(app, app.start({**inputs, "execution_mode": "agentic"})["run_id"], 90)
                    self.assertEqual("verified", original["status"], original["issues"])
                    report = original["reports"][0]
                    original_hash = digest_file(report)
                    edited = root / "proposed.xlsx"
                    shutil.copyfile(report, edited)
                    book = load_workbook(edited)
                    book["Summary"]["B1"] = 999
                    book.save(edited)
                    book.close()
                    submitted = app.dispatch("corrections.submit", {"run_id": original["run_id"], "report_path": report,
                        "category": "population", "reason": "Check the complete source population rather than reusing 999.", "edited_path": str(edited)})
                    review = submitted["review"]
                    self.assertEqual("pending", review["status"])
                    self.assertGreater(review["change_count"], 0)
                    self.assertNotIn("999", review["guidance"])
                    self.assertFalse(review["financial_correctness_claim"])
                    with self.assertRaisesRegex(ValueError, "Explicitly"):
                        app.dispatch("corrections.approve", {"id": review["id"]})
                    investigated = app.dispatch("corrections.investigate", {"id": review["id"]})
                    followup = wait_for(app, investigated["run_id"], 90)
                    self.assertEqual("verified", followup["status"], followup["issues"])
                    self.assertFalse(followup["learning"]["learned"])
                    self.assertIn(review["id"], [r["id"] for r in app.dispatch("corrections.list", {"run_id": followup["run_id"]})["reviews"]])
                    result = app.dispatch("corrections.approve", {"id": review["id"], "confirmed": True})
                    self.assertEqual("verification_failed", result["review"]["status"])
                    self.assertEqual(original_hash, digest_file(report))
                    self.assertFalse(result["review"].get("method_entry_ids"))
                    self.assertTrue(any("report-review:" in canonical(request) for request in state["requests"]))

                    # A second explanation without an invented answer is checked
                    # through the same normal audit and explicitly approved.
                    second = app.dispatch("corrections.submit", {"run_id": original["run_id"], "report_path": report,
                        "category": "population", "reason": "Check all current source records and the requested filtering method."})["review"]
                    fresh = app.dispatch("corrections.investigate", {"id": second["id"]})
                    final = wait_for(app, fresh["run_id"], 90)
                    self.assertEqual("verified", final["status"], final["issues"])
                    accepted = app.dispatch("corrections.approve", {"id": second["id"], "confirmed": True})["review"]
                    self.assertEqual("approved", accepted["status"])
                    self.assertTrue(accepted["method_entry_ids"])
                    entries = [app.memory.get(i) for i in accepted["method_entry_ids"]]
                    for entry in entries:
                        self.assertTrue(entry["payload"]["pattern"]["fresh_binding_required"])
                        self.assertNotIn("999", canonical(entry["payload"]))
                        self.assertEqual(final["run_id"], entry["provenance"]["run_id"])
                    app.dispatch("corrections.reject", {"id": second["id"], "reason": "Withdraw this method"})
                    self.assertTrue(all(app.memory.get(i)["state"] == "invalidated" for i in accepted["method_entry_ids"]))
                    self.assertTrue(all(app.memory.get(i)["state"] == "invalidated" for i in accepted["learning"].get("entry_ids", [])))
                    app.intelligence.configure({"organization_id": "separate"})
                    with self.assertRaises(ValueError):
                        app.dispatch("corrections.get", {"id": second["id"]})
            finally:
                app.shutdown()

    def test_changed_review_contract_or_inputs_cannot_enter_planning(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            review = {"version": 1, "review_id": "a" * 32, "scope": {"company": "Example", "branch": "East"},
                      "template_sha256": "a" * 64, "source_sha256": "b" * 64,
                      "guidance": "Use current records", "category": "population", "policy": "Unverified proposal"}
            atomic_json(root / "run.json", {"review_context": review})
            atomic_json(root / "input-commitment.json", {"review_context_sha256": fingerprint(review)})
            guidance = retained_guidance(None, root, {"sha256": "a" * 64}, {"sha256": "b" * 64}, {"company": "Example"}, phase="planning")
            self.assertEqual("pending", guidance["hints"][0]["trust"])
            unrelated = retained_guidance(None, root, {"sha256": "a" * 64}, {"sha256": "b" * 64},
                                          {"company": "Example", "branch": "West"}, phase="repair")
            self.assertEqual([], unrelated["hints"])
            with self.assertRaises(PlanError):
                retained_guidance(None, root, {"sha256": "c" * 64}, {"sha256": "b" * 64}, {}, phase="planning")
            review["guidance"] = "Changed after capture"
            atomic_json(root / "run.json", {"review_context": review})
            with self.assertRaises(PlanError):
                retained_guidance(None, root, {"sha256": "a" * 64}, {"sha256": "b" * 64}, {}, phase="planning")

    def test_review_mutation_owns_configuration_until_it_finishes(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = Application(Path(temporary) / "app")
            entered, release = threading.Event(), threading.Event()
            def slow_review(*args):
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("The review concurrency probe did not release.")
                return {"review": {"status": "rejected"}}
            try:
                with patch.object(ReportReviews, "dispatch", slow_review), ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(app.dispatch, "corrections.reject", {"id": "synthetic"})
                    self.assertTrue(entered.wait(5))
                    try:
                        with self.assertRaisesRegex(ValueError, "learning update"):
                            app.start({})
                        with self.assertRaisesRegex(ValueError, "current audit or model"):
                            app.dispatch("settings.save", {"settings": app.store.get()})
                        # Privacy controls still take effect immediately.
                        app.dispatch("intelligence.configure", {"config": {"behavior_enabled": False}})
                    finally:
                        release.set()
                    self.assertEqual("rejected", pending.result()["review"]["status"])
                self.assertFalse(app.intelligence_busy)
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
