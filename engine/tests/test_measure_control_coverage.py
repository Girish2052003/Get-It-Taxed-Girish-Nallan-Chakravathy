"""Test the measurement boundary, with real app results kept separate from transport doubles."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from getittaxed.control_service import Control
from getittaxed.service import Application
from scripts.measure_control_coverage import Measurement, disposition, summarize, verified


class MeasurementRules(unittest.TestCase):
    def test_denials_previews_and_mocked_or_failed_tests_never_prove_success(self):
        positive = dict(test="case", tool="query", paired=True, simulated=False, invoked=True, review=False,
                        postcondition=True, transport="pipe", outcome="returned")
        for change in (dict(test="failed"), dict(invoked=False), dict(review=None), dict(simulated=True),
                       dict(outcome="preview"), dict(outcome="refused"), dict(outcome="negative_reply"),
                       dict(outcome="failed")):
            with self.subTest(change=change):
                result = summarize([{**positive, **change}], {"case"})
                self.assertFalse(result["returned"] or result["checked"] or result["pipe"])
        self.assertTrue(summarize([positive], {"case"})["checked"])
        self.assertFalse(summarize([{**positive, "postcondition":False}], {"case"})["checked"])
        self.assertEqual(disposition({"accepted":False}, {}), "negative_reply")
        self.assertEqual(disposition({}, {"preview":True}), "preview")
        self.assertEqual(disposition({"status":"running"}, {}), "acknowledged")

    def test_postcondition_requires_the_same_operation_in_the_passing_test(self):
        trace = Measurement()
        trace.test = "current"
        with self.assertRaises(ValueError):
            trace.confirm("appearance")
        trace.events["appearance"].append({"test":"other", "outcome":"returned"})
        with self.assertRaises(ValueError):
            trace.confirm("appearance")
        trace.events["appearance"].append({"test":"current", "outcome":"failed"})
        with self.assertRaises(ValueError):
            trace.confirm("appearance")


class ControlResults(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.events = []
        self.app = Application(Path(work.name) / "state", self.events.append)
        self.addCleanup(self.app.shutdown)
        grant = dict(confirmed=True, full_control=True, share_results=True, autonomous=True)
        self.control = Control(self.app, grant, lambda:True, lambda op, p:True)

    def call(self, operation, *, read=False, **params):
        return self.control.call("query" if read else "execute", {"operation":operation, "parameters":params})

    def test_shared_settings_and_activity_without_argument_content(self):
        self.call("appearance", values={"font_size":21, "theme":"dark"})
        view = self.app.dispatch("workspace.settings", {"scope":"global"})["effective"]
        self.assertEqual((view["font_size"], view["theme"]), (21, "dark"))
        verified("appearance")
        self.call("settings.patch", changes={"max_workers":2, "worker_selection":"manual"})
        self.assertEqual(self.app.store.get()["max_workers"], 2)
        verified("settings.patch")
        prior = json.loads(self.control.log.read_bytes())
        entries = self.call("control.log", read=True)["entries"]
        self.assertEqual(entries[:-1], prior)
        self.assertIn("settings.patch", json.dumps(entries))
        self.assertNotIn("worker_selection", json.dumps(entries))
        verified("control.log")

    def test_navigation_request_delivery_to_desktop_event_stream(self):
        # The independent observation here is event delivery, not WPF rendering.
        self.app.dispatch("assistant.desktop", {"pages":["History","Workspace"], "current_page":"Workspace"})
        self.assertEqual(self.call("desktop.status", read=True)["current_page"], "Workspace")
        verified("desktop.status")
        self.call("desktop.navigate", page="History")
        self.assertEqual(self.events[-1]["data"]["page"], "History")
        verified("desktop.navigate")
        self.call("desktop.pace", pace="Slow")
        self.assertEqual(self.events[-1]["data"]["pace"], "Slow")
        verified("desktop.pace")

    def test_simulated_provider_and_local_runtime_network_responses(self):
        profile = dict(id="sample", protocol="openai_chat", base_url="http://127.0.0.1:11435",
                       model="example", max_output_tokens=256)
        self.app.store.save({**self.app.store.get(), "profiles":[profile], "roles":{"planner":"sample"}})
        paths = []

        def service(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            path = request.url.path
            paths.append(path)
            if path == "/chat/completions":
                help_request = b"help guide" in request.content
                answer = {"answer":"Open History."} if help_request else {"ok":True}
                return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(answer)}}]})
            return httpx.Response(200, json={
                "/models":{"data":[{"id":"example"}]},
                "/models/example":{"id":"example","capabilities":{"vision":True}},
                "/api/version":{"version":"sample"},
                "/api/tags":{"models":[{"name":"example"}]},
            }[path])

        client = httpx.Client
        def isolated(*args, **kwargs):
            return client(*args, **{**kwargs, "transport":httpx.MockTransport(service)})

        with patch("httpx.Client", side_effect=isolated):
            self.assertEqual(self.call("models.list", profile=profile)["models"][0]["id"], "example")
            self.assertTrue(self.call("models.test", profile=profile)["ok"])
            self.assertEqual(self.call("models.catalog", profile_id="sample", refresh=True)["models"][0]["id"], "example")
            self.assertTrue(self.call("models.capabilities", profile_id="sample", refresh=True)["capabilities"]["vision"])
            self.assertTrue(self.call("models.local.status", read=True)["reachable"])
            self.assertEqual(self.call("guide.ask", topic="History", question="Where are the reports?",
                instructions="Open History.", profile="sample", endpoint=profile["base_url"], model="example"),
                {"answer":"Open History."})
        self.assertEqual(paths.count("/chat/completions"), 2)

    def test_simulated_managed_model_import_pull_assignment_and_removal(self):
        # Exercise the real asynchronous manager, inventory reconciliation,
        # profile save and activity recording with an isolated Ollama double.
        managed = self.app.local_models
        self.app.store.save({**self.app.store.get(), "network_mode":"online"})
        path = self.app.data_dir.parent / "sample.gguf"
        path.write_bytes(b"GGUF" + (3).to_bytes(4,"little") + bytes(16))
        installed = set()
        uploads = []

        def endpoint(method, suffix, *, body=None, content=None, **options):
            if suffix.startswith("/api/blobs/"):
                if method == "HEAD":
                    return {"exists":False}
                uploads.append(b"".join(content))
            elif suffix in {"/api/create","/api/pull"}:
                installed.add(body["model"])
            elif suffix == "/api/tags":
                return {"models":[{"name":name} for name in sorted(installed)]}
            elif suffix == "/api/delete":
                installed.remove(body["model"])
            else:
                raise AssertionError("Unexpected local endpoint")
            return {}

        def submit(action, **params):
            operation = "models.local." + action
            queued = self.call(operation, **params)
            managed.thread.join(20)
            self.assertFalse(managed.thread.is_alive())
            status = self.call("models.local.snapshot", read=True)["job"]
            self.assertEqual(status["id"], queued["job_id"])
            self.assertEqual(status["state"], "completed", status)
            return status["result"]

        with patch.object(managed, "_http", side_effect=endpoint):
            self.assertEqual(submit("import", path=str(path), model="sample")["method"], "gguf_import")
            self.assertEqual(uploads, [path.read_bytes()])
            self.assertEqual(submit("pull", model="additional")["model"], "additional")
            self.call("models.local.use", model="sample")
            saved = self.app.store.get()
            profile, = [p for p in saved["profiles"] if p["model"]=="sample"]
            for role in ("planner","verifier","repair"):
                self.assertEqual(saved["roles"][role], profile["id"])
            self.assertEqual(submit("delete", model="additional")["deleted"], "additional")
            self.assertEqual(installed, {"sample"})
            with patch.object(managed, "_official_runtime", return_value={"fixture":True}) as installer:
                self.assertTrue(submit("runtime.install")["fixture"])
                installer.assert_called_once_with({})

    def test_simulated_retrieval_asset_evaluation_reports_provenance_without_quality_claim(self):
        # The tensor is a format fixture. Simulated scores exercise the three
        # probes and the receipt path, never a real model or its quality.
        from engine.tests.test_ml_model_assets import PROVENANCE, tensor_bytes

        model = self.app.data_dir.parent / "fixture"
        model.mkdir()
        (model / "model.safetensors").write_bytes(tensor_bytes())
        (model / "config.json").write_text("{}", encoding="utf-8")
        algorithm = "sentence_transformer"
        queued = self.call("intelligence.provisioning.asset", path=str(model), algorithm_id=algorithm,
                           consent=True, provenance=PROVENANCE)
        self.app.ml_provisioner.thread.join(20)
        job = self.call("intelligence.provisioning.status", read=True)["job"]
        self.assertEqual((job["id"], job["state"]), (queued["job_id"], "completed"))
        fingerprint = job["result"]["sha256"]
        with patch("getittaxed.intelligence.algorithms.optional.dependencies", return_value=[]), \
             patch.object(self.app.intelligence.executor, "execute",
                          return_value={"status":"ok", "scores":[0.75,0.25]}) as inference:
            result = self.call("intelligence.alia.asset.evaluate", algorithm_id=algorithm)
        self.assertEqual(result["status"], "evaluated", result)
        self.assertEqual(result["asset_sha256"], fingerprint)
        self.assertEqual(result["declared_provenance"]["licence"], PROVENANCE["licence"])
        self.assertEqual(inference.call_count, result["probes"])
        self.assertTrue(all(c.kwargs["config"]["_asset_qualification"] == fingerprint
                            for c in inference.call_args_list))
        self.assertFalse(result["semantic_quality_established"])
        self.assertFalse(result["financial_authority"])
