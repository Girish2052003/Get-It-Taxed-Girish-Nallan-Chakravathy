"""Public synthetic tests for opt-in audit execution preferences and their boundaries."""

from decimal import Decimal
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed.service import Application

if __package__:
    from .test_three_mode_application import fixture_provider
else:
    from test_three_mode_application import fixture_provider


COMPANY = {"company": "Blue profile"}
DESK = {**COMPANY, "workspace_id": "Plan 7"}
OTHER = {"company": "Green profile", "workspace_id": DESK["workspace_id"]}
ALONE = {"workspace_id": DESK["workspace_id"]}


class AuditPreferenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.connect()
        self.paths = dict(source_path=str(self.root / "source"), output_dir=str(self.root / "output"),
                          template_path=str(self.root / "master.xlsx"))

    def connect(self):
        self.app = Application(self.root / "state")
        self.addCleanup(self.app.shutdown)
        self.call = self.app.dispatch

    def save(self, names, mode="deterministic", **values):
        self.call("workspace.save", {"mode": mode, **names, "values": values})

    def review(self, names, mode="deterministic"):
        return self.call("audit.profile", {"execution_mode": mode, **names})

    def choice(self, names, mode="deterministic"):
        return {**names, "review_sha256": self.review(names, mode)["review_sha256"]}

    def snapshot(self, **params):
        # Admission layer only. Actual workbook execution and resume are exercised below.
        with patch.object(self.app, "_launch") as launch:
            run = self.call("audit.start", {**self.paths, **params})["run_id"]
            launch.assert_called_once_with(run)
        return self.app.record(run)

    def test_exact_saved_layers_without_implicit_or_cross_company_selection(self):
        self.save({}, task_timeout_seconds=61)
        self.save(COMPANY, task_timeout_seconds=72.5)
        for i, names in enumerate((DESK, OTHER, ALONE)):
            self.save(names, worker_selection="manual", max_workers=i + 1)
        self.save(COMPANY, worker_selection="manual", max_workers=4)
        with patch.object(self.app.store.credentials, "status", side_effect=AssertionError), \
                patch.object(self.app.store.credentials, "get", side_effect=AssertionError), \
                patch("getittaxed.service.ProviderGateway", side_effect=AssertionError):
            for i, names in enumerate((DESK, OTHER, ALONE, COMPANY)):
                with self.subTest(names=names):
                    review = self.review(names)
                    self.assertEqual(review["scope"], "company" if names == COMPANY else "workspace")
                    self.assertEqual(review["roles"], {})
                    self.assertNotIn("max_tokens_per_run", review["values"])
                    self.assertEqual(review["origins"]["max_workers"], review["scope"])
                    self.assertEqual(review["origins"]["task_timeout_seconds"],
                                     "company" if names in (DESK, COMPANY) else "mode")
                    record = self.snapshot(execution_mode="deterministic", preference_scope=self.choice(names))
                    self.assertEqual(record["settings"]["max_workers"], i + 1)
                    self.assertEqual(record["settings"]["task_timeout_seconds"], 72.5 if names in (DESK, COMPANY) else 61)
                    self.assertEqual(record["preference_scope"]["review_sha256"], review["review_sha256"])
                    for name in names.values():
                        self.assertNotIn(name, json.dumps([review, record]))
            for params in ({}, {"execution_mode": "deterministic"}):
                plain = self.snapshot(**params)
                self.assertEqual(plain["settings"]["task_timeout_seconds"], 61)
                self.assertNotIn("preference_scope", plain)

    def test_malformed_missing_injected_or_ambiguous_scope_never_launches(self):
        self.save(COMPANY, task_timeout_seconds=55)
        choice = self.choice(COMPANY)
        for names in ({}, OTHER, ALONE, DESK, {"company": None}, {"company": 1}, {"company": ""},
                      {"company": "Blue profile "}, {"company": "blue profile"}, {"company": "X" * 1025},
                      {**COMPANY, "workspace_id": False}, {**COMPANY, "scope": "mode"}, {**COMPANY, "branch": "B"}):
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.review(names)
        for bad in (None, {}, "", [], COMPANY, {**choice, "review_sha256": "0" * 64},
                    {**choice, "values": {"allow_remote_ai": True}}, {**choice, "branch": "East"},
                    {**choice, "execution_mode": "agentic"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.snapshot(execution_mode="deterministic", preference_scope=bad)
        for params in ({"preference_scope": choice}, {"preferenceScope": choice}, {"workspace_id": "x"},
                       {"company": "Blue profile"}, {"scope": "global"},
                       {"execution_mode": "deterministic", "preference_scope": choice, "allow_remote_ai": True},
                       {"execution_mode": "agentic", "preference_scope": choice}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.snapshot(**params)
        self.assertEqual(self.call("history.list", {})["runs"], [])

    def test_review_binds_name_namespace_mode_and_revision_before_credentials(self):
        for names in (DESK, OTHER):
            for mode in ("deterministic", "hybrid"):
                self.save(names, mode, task_timeout_seconds=182)
        choice = self.choice(DESK, "hybrid")
        original, _ = self.app._capture_learning()

        def refused(selection=choice, mode="hybrid"):
            with patch.object(self.app.store.credentials, "status", side_effect=AssertionError), \
                    self.assertRaises(ValueError):
                self.snapshot(execution_mode=mode, preference_scope=selection)

        refused({**choice, **OTHER})
        refused(mode="deterministic")
        with patch.object(self.app, "_capture_learning", return_value=(original, False)):
            refused()
        with patch.object(self.app, "_capture_learning", return_value=({**original, "user_id": "other-user"}, True)):
            for names in (DESK, OTHER):
                for mode in ("deterministic", "hybrid"):
                    self.save(names, mode, task_timeout_seconds=182)
            self.assertNotEqual(choice, self.choice(DESK, "hybrid"))
            refused()
        self.save(DESK, "hybrid", task_timeout_seconds=190)
        self.save(DESK, "hybrid", task_timeout_seconds=182)
        refused()
        self.assertEqual(self.call("history.list", {})["runs"], [])

    def test_saved_role_routes_and_budgets_are_bound_without_granting_new_authority(self):
        settings = self.app.store.public_config()
        settings["profiles"] = [
            {"id": identity, "name": identity, "protocol": "openai_chat", "base_url": "http://127.0.0.1:9/v1",
             "model": "fixture", "max_output_tokens": 512}
            for identity in ("common", "specific")
        ]
        settings["roles"] = dict.fromkeys(("planner", "verifier", "repair"), "common")
        self.app.store.save(settings)
        for mode in ("hybrid", "agentic"):
            with self.subTest(mode=mode):
                self.save(COMPANY, mode, planner_profile="specific", max_tokens_per_run=7890)
                self.save(DESK, mode, repair_profile="specific", planning_page_selection="manual",
                          planning_page_bytes=8000, max_tool_calls=99)
                review = self.review(DESK, mode)
                self.assertNotIn("127.0.0.1", json.dumps(review))
                self.assertEqual(review["roles"], {"planner": "specific", "repair": "specific", "verifier": "common"})
                self.assertEqual([review["origins"][role + "_profile"] for role in ("planner", "repair", "verifier")],
                                 ["company", "workspace", "application"])
                choice = self.choice(DESK, mode)
                record = self.snapshot(execution_mode=mode, preference_scope=choice)
                actual = record["initial_execution_settings"]
                self.assertEqual(actual["roles"], review["roles"])
                self.assertEqual(actual["network_mode"], "offline")
                self.assertFalse(actual["allow_remote_ai"])
                self.assertEqual(actual["max_tokens_per_run"], 7890)
                self.assertEqual(actual["max_tool_calls"], 99)
                self.assertEqual(actual["planning_page_selection"], "manual")
                self.assertEqual(actual["planning_page_bytes"], 8000)
                settings["profiles"][1]["model"] += "-new"
                self.app.store.save(settings)
                with patch.object(self.app.store.credentials, "status", side_effect=AssertionError), \
                        self.assertRaisesRegex(ValueError, "review"):
                    self.snapshot(execution_mode=mode, preference_scope=choice)
        settings["profiles"].pop()
        self.app.store.save(settings)
        with self.assertRaises(ValueError):
            self.review(DESK, "agentic")

    def wait(self, identity):
        deadline = time.monotonic() + 120
        while identity in self.app.active and time.monotonic() < deadline:
            time.sleep(.025)
        if identity in self.app.active:
            self.app.cancel(identity)
            self.fail("Synthetic audit exceeded its test deadline")
        run = self.app.record(identity)
        self.assertEqual(run["status"], "verified", run["issues"])
        return run

    def test_scoped_assisted_routes_reach_loopback_without_sending_profile_labels(self):
        source = Path(self.paths["source_path"])
        source.mkdir()
        rows = [{"Amount": amount, "Status": status} for amount, status in (
            ("4.50", "approved"), ("2.25", "pending"), ("4.50", "approved"))]
        (source / "rows.json").write_text(json.dumps(rows), encoding="utf-8")
        for mode in ("hybrid", "agentic"):
            with self.subTest(mode=mode), fixture_provider() as (port, observed):
                book = Workbook()
                sheet = book.active
                sheet.title = "Summary"
                sheet["A1"] = "Write sum of Amount in B5"
                sheet["A2"] = "Write count of rows in B6"
                if mode == "hybrid":
                    sheet["A3"] = "Write sum of Amount for the approved cohort in B7"
                book.save(self.paths["template_path"])
                book.close()
                settings = self.app.store.public_config()
                settings["profiles"] = [{"id": "local", "name": "Protocol fixture", "protocol": "openai_chat",
                                         "base_url": f"http://127.0.0.1:{port}/v1", "model": "fixture",
                                         "max_output_tokens": 8192,
                                         "capabilities": {"structured_output": False, "reasoning_efforts": []}}]
                self.assertFalse(any(settings["roles"].values()))
                self.app.store.save(settings)
                self.save(COMPANY, mode, planner_profile="local", verifier_profile="local")
                self.save(DESK, mode, repair_profile="local", worker_selection="manual", max_workers=1)
                identity = self.call("audit.start", {**self.paths, "execution_mode": mode,
                                                     "preference_scope": self.choice(DESK, mode)})["run_id"]
                record = self.wait(identity)
                self.assertTrue(observed["requests"])
                for label in DESK.values():
                    self.assertNotIn(label, json.dumps(observed["requests"]))
                self.assertFalse(any(self.app.store.public_config()["roles"].values()))
                self.assertEqual(record["settings"]["roles"], dict.fromkeys(("planner", "verifier", "repair"), "local"))
                report = load_workbook(record["reports"][0], data_only=True)
                try:
                    self.assertEqual(Decimal(str(report["Summary"]["B5"].value)), Decimal("11.25"))
                    self.assertEqual(report["Summary"]["B6"].value, 3)
                    if mode == "hybrid":
                        self.assertEqual(Decimal(str(report["Summary"]["B7"].value)), Decimal("9"))
                finally:
                    report.close()

    def test_hidden_source_selection_verified_per_branch_and_retained_after_restart(self):
        source = Path(self.paths["source_path"])
        source.mkdir()
        entries = [{"Company": "Lantern", "Branch": branch, "Date": "2026-04-17", "Amount": amount}
                   for branch, amount in (("East", "7.50"), ("East", "-1.01"), ("West", "12.35"))]
        (source / "rows.json").write_text(json.dumps(entries), encoding="utf-8")
        (source / ".hidden.json").write_text(json.dumps([{**entries[0], "Amount": "500"}]), encoding="utf-8")
        book = Workbook()
        sheet = book.active
        sheet.title = "Summary"
        sheet["A1"] = "Company: Lantern"
        sheet["A2"] = "Branches: East, West"
        sheet["A3"] = "Period: 2026-04-01 to 2026-04-30"
        sheet["A4"] = "Write sum of Amount in C7"
        book.save(self.paths["template_path"])
        book.close()

        self.save(COMPANY, task_timeout_seconds=84.5)
        self.save(DESK, worker_selection="manual", max_workers=1, include_hidden_sources=False)
        identity = self.call("audit.start", {**self.paths, "execution_mode": "deterministic",
                                             "preference_scope": self.choice(DESK)})["run_id"]
        initial = self.wait(identity)
        self.assertFalse(initial["include_hidden_sources"])
        inventory = json.loads((self.app._run_path(identity) / "source-inventory.json").read_bytes())
        self.assertEqual(inventory["excluded_hidden"], [".hidden.json"])
        self.assertEqual(initial["settings"]["task_timeout_seconds"], 84.5)
        totals = {}
        for branch in initial["completed_branches"]:
            self.assertEqual(branch["scope"]["company"], "Lantern")
            saved = load_workbook(branch["report"], data_only=True)
            try:
                totals[branch["scope"]["branch"]] = Decimal(str(saved["Summary"]["C7"].value))
            finally:
                saved.close()
        self.assertEqual(totals, {"East": Decimal("6.49"), "West": Decimal("12.35")})
        files = {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in initial["reports"]}
        self.save(DESK, max_workers=3, task_timeout_seconds=101, include_hidden_sources=True)
        self.app.shutdown()
        self.connect()
        self.call("audit.resume", {"run_id": identity})
        resumed = self.wait(identity)
        for key in ("initial_execution_settings", "settings", "preference_scope", "include_hidden_sources", "reports"):
            self.assertEqual(initial[key], resumed[key])
        self.assertEqual(files, {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in resumed["reports"]})


if __name__ == "__main__":
    unittest.main()
