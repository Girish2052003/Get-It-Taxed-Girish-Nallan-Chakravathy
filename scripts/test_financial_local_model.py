"""Offline stock-sample checks. No external downloads or live inference here."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts import financial_local_model as diag
from engine.tests import test_service_release as fixtures
from getittaxed.demo import create_demo


class LocalFinancialDiagnostic(unittest.TestCase):
    def test_decision_rejection_metadata_does_not_export_workbook_text(self):
        private = "a local path, model response or workbook label"
        sample = {"rejections": [
            {"attempt": 2, "stage": "expansion", "fields": ["comparison", "output_7", private], "reason": private},
            {"attempt": 3, "stage": "review", "fields": ["column_2", "column_1 | " + private]},
            {"attempt": 4, "stage": private, "fields": []},
            {"attempt": False, "stage": "decision", "fields": ["source_row"]}]}
        self.assertEqual(diag._rejections(sample), [
            {"attempt": 2, "stage": "expansion", "fields": ["comparison", "output_7"]},
            {"attempt": 3, "stage": "review", "fields": ["column_2"]}])
        self.assertEqual(diag._rejections({"failure": private}), [])

    def trial(self, wrong=False):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        app = diag.Application(root / "state")
        self.addCleanup(app.shutdown)
        proposal = json.loads(Path(create_demo(root / "only-for-loopback-double")["plan_path"]).read_text())
        if wrong:
            next(t for t in proposal["tasks"] if t["id"] == "Summary!B2")["operation"]["field"] = "Quantity"
        with fixtures.planner_server(proposal) as (port, state):
            app.store.save(fixtures.model_settings(port, **diag.LIMITS))
            expected = app.store.get()
            run_id = app.dispatch("models.acceptance.start", {})["run_id"]
            record = fixtures.wait_for(app, run_id)
        self.assertNotIn("expected-results.json", json.dumps(state["requests"]))
        self.assertFalse(record["configuration_revisions"])
        for field in ("roles", "profiles", "network_mode", "allow_remote_ai", *diag.LIMITS):
            self.assertEqual(expected[field], record["settings"][field])
        return record, diag.audit_evidence(app, run_id)

    def test_exact_results_without_native_inference_cannot_pass(self):
        record, audit = self.trial()
        score = audit["independent_check"]
        self.assertTrue(score["passed"], score)
        self.assertEqual({b["branch"]: b["observed_total"] for b in score["branches"]},
                         {"East": "300.3", "West": "550.55"})
        self.assertGreater(audit["audit_budget"]["calls"], 0)
        self.assertEqual(audit["audit_budget"]["max_calls"], diag.LIMITS["max_tool_calls"])
        self.assertEqual(audit["audit_budget"]["max_tokens"], diag.LIMITS["max_tokens_per_run"])
        self.assertEqual({p["phase"].split(":page:")[0] for p in audit["planning_attempts"] if p["accepted"]},
                         {"inventory", "inventory:blind", "plan"})
        self.assertGreater(len(audit["responses"]), 0)
        self.assertFalse(diag.model_response_observed(audit))
        self.assertFalse(diag.accepted(dict(audit=audit, owned_runtime_stopped=True, native_runners=[{}],
                                            loaded_model=True, server=True, bound_profile=True)))
        self.assertNotIn(str(record["source_path"]), json.dumps(audit))
        for field in ({"imported_plan_path": "injected"}, {"model_acceptance": False}, {"demonstration": True}):
            with self.assertRaisesRegex(diag.DiagnosticError, "ineligible_sample_run"):
                diag.score_saved({**record, **field})
        branch = record["completed_branches"][0]
        self.assertFalse(diag.score_saved({**record, "completed_branches": [branch, branch]})["passed"])
        report = Path(branch["report"])
        book = diag.load_workbook(report)
        book["Summary"]["B2"] = 0
        book.save(report)
        book.close()
        self.assertFalse(diag.score_saved(record)["passed"])
        ledger = Path(record["output_dir"]) / branch["accountability"]["name"]
        ledger.write_bytes(ledger.read_bytes() + b" ")
        with self.assertRaisesRegex(diag.DiagnosticError, "changed_accountability"):
            diag.score_saved(record)

    def test_wrong_field_rejected(self):
        _, audit = self.trial(wrong=True)
        self.assertFalse(audit["independent_check"]["passed"])
        self.assertEqual(audit["status"], "partial")
        self.assertGreater(audit["issue_categories"].get("model_sample_mismatch", 0), 0)

    def test_official_source_pins_match_existing_receipts(self):
        base = diag.ROOT / "docs" / "validation"
        small = json.loads((base / "managed-model-linux-native-runner-0.3.0.json").read_text())
        large = json.loads((base / "local-inference-0.3.0.json").read_text())["model"]
        for field in ("sha256", "url"):
            self.assertEqual(diag.RUNTIME[field], small["upstream_runtime"][field])
        self.assertEqual("v" + diag.RUNTIME["version"], small["upstream_runtime"]["tag"])
        for field in ("sha256", "bytes", "url", "revision"):
            self.assertEqual(diag.MODELS["qwen3-0.6b"][field], small["upstream_model"][field])
            self.assertEqual(diag.MODELS["qwen3-4b"][field], large[{"url": "source_url", "revision": "model_revision"}.get(field, field)])

    def test_ollama_answer_without_a_plan_is_observed_but_not_accepted(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        bodies = []

        class EmptyPlanner(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                bodies.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                response = json.dumps({"message": {"content": "{}"}, "done": True, "done_reason": "stop",
                                       "prompt_eval_count": 30, "eval_count": 2}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        server = ThreadingHTTPServer(("127.0.0.1", 0), EmptyPlanner)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, daemon=True).start()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        app = diag.Application(Path(directory.name) / "state")
        self.addCleanup(app.shutdown)
        settings = fixtures.model_settings(server.server_port, **diag.LIMITS)
        settings["profiles"][0].update(**diag.INFERENCE, protocol="ollama",
                                      base_url=f"http://127.0.0.1:{server.server_port}")
        app.store.save(settings)
        run_id = app.dispatch("models.acceptance.start", {})["run_id"]
        fixtures.wait_for(app, run_id)
        audit = diag.audit_evidence(app, run_id)
        self.assertTrue(diag.model_response_observed(audit), audit)
        self.assertFalse(audit["independent_check"]["passed"])
        self.assertFalse(diag.accepted({"audit": audit}))
        self.assertLessEqual(len(bodies), diag.LIMITS["max_tool_calls"])
        self.assertEqual(len(bodies), len(audit["responses"]))
        for path, body in bodies:
            self.assertEqual(path, "/api/chat")
            self.assertEqual(body["options"]["num_predict"], diag.INFERENCE["max_output_tokens"])
            self.assertEqual(body["options"]["num_gpu"], 0)
            self.assertFalse(body["think"])
            self.assertNotIn("expected-results.json", json.dumps(body))

    def test_workspace_stock_sales_and_forecasts_through_three_modes(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        bodies = []
        answers = {text: action for entries in (diag.QUESTIONS, diag.FALLBACK) for action, text in entries.items()}

        class Router(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                bodies.append(body)
                question = json.loads(body["messages"][-1]["content"])["question"]
                response = json.dumps({"message": {"content": json.dumps({"action": answers[question]})},
                                       "done": True, "done_reason": "stop", "eval_count": 8}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Router)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, daemon=True).start()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        app = diag.Application(root / "state")
        self.addCleanup(app.shutdown)
        settings = fixtures.model_settings(server.server_port, **diag.LIMITS)
        settings["profiles"][0].update(**diag.INFERENCE, protocol="ollama",
                                      base_url=f"http://127.0.0.1:{server.server_port}")
        settings["profiles"][0].update(timeout_seconds=diag.WORKSPACE_TIMEOUT, max_output_tokens=48)
        settings.update(max_tool_calls=1, max_tokens_per_run=4096, run_timeout_seconds=120)
        app.store.save(settings)
        source = diag.sales_source(root)
        for mode, fallback in (("deterministic", False), ("hybrid", False), ("agentic", False), ("hybrid", True)):
            for action in diag.QUESTIONS:
                with self.subTest(mode=mode, action=action, fallback=fallback):
                    outcome = diag.workspace_case(app, source, mode, action, fallback)
                    self.assertTrue(outcome["passed"], outcome)
                    self.assertEqual(len(outcome["responses"]), int(mode == "agentic" or fallback))
                    score = outcome["independent_check"]
                    self.assertEqual(score["selected_total"], "20260.80")
                    if action == "forecast":
                        self.assertEqual(diag.Decimal(score["holdout_mae"]), 18)
                        self.assertEqual(diag.Decimal(score["naive_mae"]), 9)
        self.assertEqual(len(bodies), 4)
        self.assertNotIn(str(source), json.dumps(bodies))
        self.assertNotIn("20260.80", json.dumps(bodies))

        # A confident but wrong classification cannot satisfy a known request,
        # even when the unintended operation successfully saves another file.
        answers[diag.FALLBACK["forecast"]] = "analytics"
        (root / "hybrid-forecast-1.xlsx").unlink()
        failure = diag.workspace_case(app, source, "hybrid", "forecast", True)
        self.assertFalse(failure["passed"])
        self.assertEqual(failure["selected_action"], "analytics")
        self.assertEqual(failure["error"], "missing_or_wrong_workspace_result")
        self.assertEqual(len(failure["responses"]), 1)

    def test_workspace_rejects_tampered_exports_and_source(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        app = diag.Application(root / "state")
        self.addCleanup(app.shutdown)
        source = diag.sales_source(root)
        for action, sheet, cell in (("analytics", "Breakdowns", "E2"), ("analytics", "Group comparisons", "E"),
                                    ("analytics", "Group evidence", "F"), ("forecast", "Held out", "C2"),
                                    ("forecast", "Forecast", "C2")):
            with self.subTest(sheet=sheet):
                report = root / (sheet + ".xlsx")
                result = app.dispatch("workspace.run", dict(
                    action=action, source=str(source), mode="deterministic", export_path=str(report),
                    metric="Sales", dimension="Region", frequency="monthly", horizon=3, date_column="Date",
                    model="moving_average", moving_window=3, backtest_windows=6, calibration_windows=12,
                    selection_windows=6, confidence="0.8"))
                self.assertTrue(diag.score_workspace(source, report, result, action)["passed"])
                book = diag.load_workbook(report)
                if sheet in ("Group comparisons", "Group evidence"):
                    cell += str(next(r[3].row for r in book[sheet] if r[3].value == "YoY"))
                book[sheet][cell] = "123.45"
                book.save(report)
                book.close()
                self.assertFalse(diag.score_workspace(source, report, result, action)["passed"])
        source.write_bytes(source.read_bytes().replace(b"90.15", b"95.15"))
        with self.assertRaisesRegex(diag.DiagnosticError, "changed_sales_source"):
            diag.score_workspace(source, report, result, action)
