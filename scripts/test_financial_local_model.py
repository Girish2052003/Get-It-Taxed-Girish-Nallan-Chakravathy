"""Offline stock-sample checks. No external downloads or live inference here."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts import financial_local_model as diag
from engine.tests import test_service_release as fixtures
from getittaxed.demo import create_demo


class LocalFinancialDiagnostic(unittest.TestCase):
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
