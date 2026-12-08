"""Local HTTP/process protocol fixtures; these are not live-model quality tests."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from getittaxed.config import DEFAULTS, SettingsStore
from getittaxed.local_models import LocalModelError, LocalModelManager


class LocalModelTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = SettingsStore(self.root / "app")
        self.manager = LocalModelManager(self.root / "app", self.store.get, settings_saver=self.store.save)
        self.addCleanup(self.manager.close)

    def archive(self, name="runtime.zip", entries=None):
        path = self.root / name
        with zipfile.ZipFile(path, "w") as archive:
            for key, value in (entries or {"ollama.exe" if os.name == "nt" else "ollama": b"runtime"}).items():
                archive.writestr(key, value)
        return path

    def run_job(self, action, params):
        reply = self.manager.dispatch("models.local." + action, params)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            state = self.manager.status()["job"]
            if state["state"] != "running":
                return state
            time.sleep(.02)
        self.fail(f"Local model job {reply['job_id']} did not terminate")

    def server(self):
        state = {"requests": [], "models": [], "blobs": {}, "fail_create": False}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def reply(self, body, status=200):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            def do_GET(self):
                state["requests"].append(("GET", self.path, None))
                if self.path == "/api/tags" and state.get("tags_delay"):
                    time.sleep(state["tags_delay"])
                try:
                    self.reply({"version": "fixture"} if self.path == "/api/version" else {"models": state["models"]})
                except (BrokenPipeError, ConnectionResetError):
                    pass
            def do_HEAD(self):
                self.send_response(200 if self.path.rsplit("/", 1)[-1] in state["blobs"] else 404)
                self.end_headers()
            def do_POST(self):
                payload = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if self.path.startswith("/api/blobs/"):
                    digest = self.path.rsplit("/", 1)[-1]
                    if digest != "sha256:" + hashlib.sha256(payload).hexdigest():
                        return self.reply({"error": "digest"}, 400)
                    state["blobs"][digest] = payload
                    state["requests"].append(("POST", self.path, digest))
                    return self.reply({}, 201)
                body = json.loads(payload)
                state["requests"].append(("POST", self.path, body))
                if self.path == "/api/create" and state["fail_create"]:
                    return self.reply({"error": "unsupported architecture"})
                if self.path in {"/api/create", "/api/pull"}:
                    state["models"].append({"name": body["model"], "size": 123, "digest": "sha256:abc"})
                self.reply({"status": "success"})
            def do_DELETE(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                state["requests"].append(("DELETE", self.path, body))
                state["models"] = [m for m in state["models"] if m["name"] != body["model"]]
                self.reply({})
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.manager.configure_endpoint(f"http://127.0.0.1:{server.server_port}")
        return state

    def test_import_runtime_checks_hash_before_persisting_and_preserves_previous(self):
        archive = self.archive()
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        result = self.run_job("runtime.import", {"path": str(archive), "sha256": digest})
        self.assertEqual(result["state"], "completed", result)
        original = self.manager.status()["runtime"]
        self.assertEqual(original["archive_sha256"], digest)
        result = self.run_job("runtime.import", {"path": str(archive), "sha256": "0" * 64})
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.manager.status()["runtime"], original)
        reopened = LocalModelManager(self.root / "app", self.store.get)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.status()["runtime"]["archive_sha256"], digest)

    def test_zip_traversal_and_symlink_are_rejected_without_writing_outside_staging(self):
        for entry in ("../escape.txt", "C:/escape.txt", "lib/../escape.txt", "lib/CON.dll", "lib/file:stream"):
            with self.subTest(entry=entry):
                archive = self.archive(entries={entry: b"bad", "ollama.exe": b"exe"})
                result = self.run_job("runtime.import", {"path": str(archive)})
                self.assertEqual(result["state"], "failed")
        self.assertFalse((self.root / "escape.txt").exists())
        self.assertIsNone(self.manager.status()["runtime"])

    def test_gguf_import_uploads_hash_bound_bytes_and_only_registers_success(self):
        state = self.server()
        source = self.root / "model.gguf"
        source.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, 0))
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        result = self.run_job("import", {"paths": [str(source)], "model": "private-audit:latest"})
        self.assertEqual(result["state"], "completed", result)
        self.assertEqual(state["blobs"]["sha256:" + digest], source.read_bytes())
        create = next(r[2] for r in state["requests"] if r[1] == "/api/create")
        self.assertEqual(create["files"], {"model.gguf": "sha256:" + digest})
        receipt = self.manager.status()["imports"][0]
        self.assertEqual(receipt["files"][0]["sha256"], digest)
        state["fail_create"] = True
        failed = self.run_job("import", {"paths": [str(source)], "model": "rejected-model"})
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(len(self.manager.status()["imports"]), 1)

    def test_offline_policy_blocks_pull_and_runtime_download_before_network(self):
        state = self.server()
        for action, params in (("pull", {"model": "local-audit"}),
                               ("runtime.download", {"url": "https://example.com/runtime.zip", "sha256": "0"*64})):
            result = self.run_job(action, params)
            self.assertEqual(result["state"], "failed")
            self.assertIn("online", result["error"].lower())
        self.assertFalse(any(r[0] == "POST" for r in state["requests"]))

    def test_model_pull_use_and_delete_operate_on_actual_local_api(self):
        state = self.server()
        self.store.save({**DEFAULTS, "network_mode": "online"})
        result = self.run_job("pull", {"model": "local-audit:latest"})
        self.assertEqual(result["state"], "completed", result)
        selected = self.manager.dispatch("models.local.use", {"model": "local-audit:latest"})
        profile = selected["settings"]["profiles"][0]
        self.assertEqual(profile["model"], "local-audit:latest")
        self.assertEqual(profile["protocol"], "ollama")
        self.assertFalse(profile["managed_local"])
        self.assertFalse(self.manager.ensure_for_settings(selected["settings"])["required"])
        self.assertEqual(set(selected["settings"]["roles"].values()), {profile["id"]})
        # Do not destroy a model that still powers a configured role.
        refused = self.run_job("delete", {"model": "local-audit:latest"})
        self.assertEqual(refused["state"], "failed")
        self.store.save({**DEFAULTS, "network_mode": "online"})
        deleted = self.run_job("delete", {"model": "local-audit:latest"})
        self.assertEqual(deleted["state"], "completed", deleted)
        self.assertEqual(state["models"], [])

    def test_using_local_model_reasserts_selection_after_profile_was_edited(self):
        state = self.server()
        state["models"] = [{"name": "first:latest"}, {"name": "other:latest"}]
        selected = self.manager.dispatch("models.local.use", {"model": "first:latest"})["settings"]
        profile = selected["profiles"][0]
        profile["model"] = "other:latest"
        profile["base_url"] = "https://example.com/v1"
        profile["protocol"] = "openai_chat"
        profile["managed_local"] = False
        profile["api_key"] = "private-test-key"
        self.store.save(selected)
        chosen = self.manager.dispatch("models.local.use", {"model": "first:latest"})["settings"]["profiles"][0]
        self.assertEqual(chosen["model"], "first:latest")
        self.assertEqual(chosen["base_url"], self.manager.status()["endpoint"])
        self.assertEqual(chosen["protocol"], "ollama")
        self.assertFalse(chosen["managed_local"])
        self.assertFalse(chosen["has_api_key"])

    def test_deletion_protects_untagged_model_used_through_local_compatible_endpoint(self):
        state = self.server()
        state["models"] = [{"name":"selected:latest"}]
        profile={"id":"local-compatible","protocol":"openai_chat","model":"selected",
                 "base_url":self.manager.state["endpoint"]+'/v1'}
        self.store.save({**DEFAULTS,"profiles":[profile],"roles":{"planner":profile['id']}})
        refused=self.run_job("delete",{"model":"selected:latest"})
        self.assertEqual(refused["state"],"failed")
        self.assertFalse(any(request[0]=='DELETE' for request in state["requests"]))

    def test_invalid_model_file_and_remote_endpoint_do_not_send_requests(self):
        state = self.server()
        bogus = self.root / "bogus.gguf"
        bogus.write_text("not a model")
        result = self.run_job("import", {"paths": [str(bogus)], "model": "bad"})
        self.assertEqual(result["state"], "failed")
        self.assertFalse(any(r[0] == "POST" for r in state["requests"]))
        with self.assertRaises(LocalModelError):
            self.manager.configure_endpoint("https://example.com")
        with self.assertRaises(LocalModelError):
            self.manager.configure_endpoint("http://127.0.0.1:12/prefix")

    def test_real_managed_process_binds_loopback_isolates_weights_and_stops(self):
        script = """#!{python}
import json, os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
Path('launch-environment.json').write_text(json.dumps({{key: os.environ.get(key) for key in ('OLLAMA_HOST', 'OLLAMA_MODELS', 'OLLAMA_NO_CLOUD', 'PRIVATE_API_KEY')}}))
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def do_GET(self):
        data = json.dumps({{'version': 'process-fixture'}} if self.path == '/api/version' else {{'models': [{{'name': 'fixture-model:latest'}}]}}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)
host, port = os.environ['OLLAMA_HOST'].rsplit(':', 1)
HTTPServer((host, int(port)), Handler).serve_forever()
""".format(python=sys.executable)
        if os.name == "nt":
            system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
            compilers = [system_root / "Microsoft.NET" / framework / "v4.0.30319" / "csc.exe"
                         for framework in ("Framework64", "Framework")]
            compiler = next((p for p in compilers if p.is_file()), None)
            if compiler is None:
                if os.environ.get("GITHUB_ACTIONS") == "true":
                    self.fail("Windows CI requires the native C# process fixture compiler.")
                self.skipTest("The Windows C# fixture compiler is not available on this development machine.")
            source = self.root / "RuntimeFixture.cs"
            source.write_text(r'''
using System;
using System.Collections.Generic;
using System.Net;
using System.Text;
using System.IO;
using System.Web.Script.Serialization;
class RuntimeFixture {
    static void Main() {
        var environment = new Dictionary<string, string>();
        foreach (var key in new[] {"OLLAMA_HOST", "OLLAMA_MODELS", "OLLAMA_NO_CLOUD", "PRIVATE_API_KEY"})
            environment[key] = Environment.GetEnvironmentVariable(key);
        File.WriteAllText("launch-environment.json", new JavaScriptSerializer().Serialize(environment));
        var listener = new HttpListener();
        listener.Prefixes.Add("http://" + environment["OLLAMA_HOST"] + "/");
        listener.Start();
        while (true) {
            var request = listener.GetContext();
            var text = request.Request.Url.AbsolutePath == "/api/version"
                ? "{\"version\":\"windows-process-fixture\"}"
                : "{\"models\":[{\"name\":\"fixture-model:latest\"}]}";
            var body = Encoding.UTF8.GetBytes(text);
            request.Response.ContentType = "application/json";
            request.Response.ContentLength64 = body.Length;
            request.Response.OutputStream.Write(body, 0, body.Length);
            request.Response.Close();
        }
    }
}
''')
            binary = self.root / "ollama.exe"
            built = subprocess.run([str(compiler), "/nologo", "/target:exe", "/out:" + str(binary),
                                    "/reference:System.Web.Extensions.dll", str(source)],
                                   capture_output=True, text=True, timeout=30)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            archive = self.archive(entries={"ollama.exe": binary.read_bytes()})
        else:
            archive = self.archive(entries={"ollama": script.encode()})
        self.assertEqual(self.run_job("runtime.import", {"path": str(archive)})["state"], "completed")
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        os.environ["PRIVATE_API_KEY"] = "test-key-never-forward"
        self.addCleanup(os.environ.pop, "PRIVATE_API_KEY", None)
        started = self.run_job("start", {"endpoint": f"http://127.0.0.1:{port}"})
        self.assertEqual(started["state"], "completed", started)
        state = self.manager.status()
        self.assertTrue(state["managed_running"])
        self.assertTrue(state["reachable"])
        launch = json.loads((Path(state["runtime"]["directory"]) / "launch-environment.json").read_text())
        self.assertEqual(launch["OLLAMA_NO_CLOUD"], "1")
        self.assertEqual(launch["OLLAMA_HOST"], f"127.0.0.1:{port}")
        self.assertEqual(launch["OLLAMA_MODELS"], str(self.manager.directory / "models"))
        self.assertIsNone(launch["PRIVATE_API_KEY"])
        selected = self.manager.dispatch("models.local.use", {"model": "fixture-model:latest"})
        self.assertTrue(selected["settings"]["profiles"][0]["managed_local"])
        self.assertFalse(self.manager.dispatch("models.local.cancel", {})["cancel_requested"])
        self.assertTrue(self.manager.status()["managed_running"])
        self.manager.stop()
        self.assertFalse(self.manager.status()["reachable"])
        self.assertTrue(self.manager.ensure_for_settings(selected["settings"])["ready"])
        self.manager.close()
        self.assertIsNone(self.manager.process)

    def test_runtime_tampering_is_rejected_before_launch(self):
        archive = self.archive()
        self.assertEqual(self.run_job("runtime.import", {"path": str(archive)})["state"], "completed")
        runtime = self.manager.status()["runtime"]
        (Path(runtime["directory"]) / runtime["executable"]).write_bytes(b"tampered")
        result = self.run_job("start", {})
        self.assertEqual(result["state"], "failed")
        self.assertIn("integrity", result["error"].lower())
        self.assertIsNone(self.manager.process)

    def test_existing_runtime_health_check_obeys_remaining_audit_startup_budget(self):
        state = self.server()
        state["tags_delay"] = 1.5
        profile = {"id":"selected", "protocol":"ollama", "model":"fixture",
                   "base_url":self.manager.state["endpoint"], "managed_local":True}
        # Only the existing-process marker is synthetic here; the delayed health
        # response crosses a real HTTP socket. Native lifecycle has its own test.
        self.manager.process = SimpleNamespace(poll=lambda:None)
        began = time.monotonic()
        try:
            with self.assertRaises(LocalModelError):
                self.manager.ensure_for_settings({"profiles":[profile],"roles":{"planner":"selected"}},deadline_seconds=.15)
        finally:
            self.manager.process = None
        self.assertLess(time.monotonic()-began,1.0)
        self.assertFalse(self.manager.is_busy)
        self.assertIsNone(self.manager._startup_deadline)

    def test_interrupted_job_recovers_as_interrupted_not_completed(self):
        self.manager.state["job"] = {"id": "interrupted-fixture", "state": "running"}
        self.manager._save()
        reopened = LocalModelManager(self.root / "app", self.store.get)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.status()["job"]["state"], "interrupted")

    def test_download_checks_redirect_and_digest_with_real_http_stream(self):
        archive = self.archive()
        raw = archive.read_bytes()
        self.store.save({**DEFAULTS, "network_mode": "online"})
        class DownloadHandler(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/runtime.zip")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
        server = ThreadingHTTPServer(("127.0.0.1", 0), DownloadHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/redirect"
        bad = self.run_job("runtime.download", {"url": url, "sha256": "0" * 64})
        self.assertEqual(bad["state"], "failed")
        self.assertIsNone(self.manager.status()["runtime"])
        good = self.run_job("runtime.download", {"url": url, "sha256": hashlib.sha256(raw).hexdigest()})
        self.assertEqual(good["state"], "completed", good)
        self.assertTrue(self.manager.status()["runtime"]["publisher_checksum_supplied"])


if __name__ == "__main__":
    unittest.main()
