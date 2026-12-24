"""Local HTTP/process protocol fixtures; these are not live-model quality tests."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import socket
import shutil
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
from unittest.mock import patch

from engine.tests.update_fixtures import pe_header, elf_header, macho_header
from getittaxed.architecture import architecture_info, pe_architecture
from getittaxed.config import DEFAULTS, SettingsStore
from getittaxed.local_models import (DEFAULT_STARTUP_TIMEOUT_SECONDS, LocalModelError, LocalModelManager,
                                    _official_windows_asset, _validate_windows_runtime,
                                    _prepare_windows_runtime, _REVIEWED_WINDOWS_RUNTIME_EXTRAS)


class LocalModelTests(unittest.TestCase):
    def setUp(self):
        if os.name != "nt":
            credentials = patch.dict(os.environ, {"GETITTAXED_DEVELOPMENT_CREDENTIALS": "memory"})
            credentials.start()
            self.addCleanup(credentials.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = SettingsStore(self.root / "app")
        self.manager = LocalModelManager(self.root / "app", self.store.get, settings_saver=self.store.save)
        self.addCleanup(self.manager.close)

    def test_app_refresh_snapshot_does_not_contact_model_server(self):
        before = self.manager.status(probe=False)
        with patch.object(self.manager, "_http", side_effect=AssertionError("unexpected network request")):
            snapshot = self.manager.dispatch("models.local.snapshot", {"probe": True})
        self.assertNotIn("reachable", snapshot)
        self.assertNotIn("models", snapshot)
        self.assertEqual(snapshot["managed_running"], before["managed_running"])
        self.assertEqual(snapshot.get("job"), before.get("job"))
        self.assertEqual(self.manager.status(probe=False), before)

    def archive(self, name="runtime.zip", entries=None):
        path = self.root / name
        native = architecture_info()["native_arch"]
        default = {"ollama.exe": pe_header(native)} if os.name == "nt" else {"ollama": (macho_header if sys.platform == "darwin" else elf_header)(native)}
        with zipfile.ZipFile(path, "w") as archive:
            for key, value in (default if entries is None else entries).items():
                archive.writestr(key, value)
        return path

    def run_job(self, action, params, *, wait_seconds=10):
        reply = self.manager.dispatch("models.local." + action, params)
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            state = self.manager.status()["job"]
            if state["state"] != "running":
                return state
            time.sleep(.02)
        runtime_log = self.manager.directory / "runtime.log"
        diagnostic = runtime_log.read_text(errors="replace")[-2000:] if runtime_log.is_file() else "No runtime log"
        self.fail(f"Local model job {reply['job_id']} did not terminate; state={state}; runtime={diagnostic}")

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
                    self.reply({"version": "fixture"} if self.path == "/api/version" else
                               {"models": state.get("running", [])} if self.path == "/api/ps" else {"models": state["models"]})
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

    def test_runtime_startup_policy_is_validated_atomic_durable_and_legacy_safe(self):
        self.assertEqual(self.manager.status(probe=False)["startup_timeout_seconds"], 60)
        previous = self.manager.status(probe=False)
        for value in (True, False, None, "90", 0, .5, 301, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(LocalModelError):
                self.manager.dispatch("models.local.configure", {
                    "endpoint": "http://127.0.0.1:12349", "startup_timeout_seconds": value})
            self.assertEqual(self.manager.status(probe=False), previous)
        options = self.manager.dispatch("models.local.configure", {
            "endpoint": "http://127.0.0.1:12349", "startup_timeout_seconds": 180})
        self.assertEqual(options, {"endpoint": "http://127.0.0.1:12349", "startup_timeout_seconds": 180})
        reopened = LocalModelManager(self.root / "app", self.store.get)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.status(probe=False)["startup_timeout_seconds"], 180)
        self.assertEqual(reopened._startup_budget(), 180)
        self.assertEqual(reopened._startup_budget(.04), .04)
        self.assertEqual(reopened._startup_budget(500), 180)
        # A previous installation has no new registry field, and remains usable.
        legacy = json.loads(self.manager.path.read_text())
        legacy.pop("startup_timeout_seconds")
        self.manager.path.write_text(json.dumps(legacy))
        migrated = LocalModelManager(self.root / "app", self.store.get)
        self.addCleanup(migrated.close)
        self.assertEqual(migrated.status(probe=False)["startup_timeout_seconds"], DEFAULT_STARTUP_TIMEOUT_SECONDS)

    def test_runtime_startup_policy_cannot_change_during_provisioning(self):
        self.manager._starting = True
        try:
            with self.assertRaises(LocalModelError):
                self.manager.dispatch("models.local.configure", {"startup_timeout_seconds": 120})
        finally:
            self.manager._starting = False
        self.assertEqual(self.manager.state["startup_timeout_seconds"], 60)

    def test_recommendations_read_actual_local_catalogue_and_loaded_metadata_without_mutation(self):
        state = self.server()
        state["models"] = [{"name": "user-selected-one:custom", "size": 1024**3, "digest": "sha256:one"},
                           {"name": "different-choice:custom", "size": 2 * 1024**3, "digest": "sha256:two"},
                           {"name": "future-unmeasured:custom"}]
        state["running"] = [{"name": "different-choice:custom", "digest": "sha256:two",
                             "size": 3 * 1024**3, "size_vram": 0, "context_length": 2048}]
        hardware = {"memory": {"available_bytes": 8 * 1024**3}, "gpu": {"status": "unknown", "devices": []}}
        settings_before = self.store.get()
        registry_before = self.manager.status(probe=False)
        with patch("getittaxed.hardware.discover_hardware", return_value=hardware):
            result = self.manager.dispatch("models.local.recommendations", {})
        self.assertEqual(result["recommended_model"], "different-choice:custom")
        self.assertEqual(result["candidates"][0]["runtime_observation"]["context_length"], 2048)
        self.assertEqual(result["candidates"][-1]["assessment"], "unknown")
        self.assertTrue(result["manual_override"])
        self.assertFalse(result["settings_changed"])
        self.assertTrue(result["complete"])
        self.assertEqual(self.store.get(), settings_before)
        self.assertEqual(self.manager.status(probe=False), registry_before)
        self.assertEqual([(method, path) for method, path, _ in state["requests"]], [("GET", "/api/tags"), ("GET", "/api/ps")])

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

    def test_external_archive_replacement_cannot_swap_hash_bound_runtime_bytes(self):
        archive = self.archive("replaceable.zip")
        original_digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        original_files = {}
        with zipfile.ZipFile(archive) as source:
            for name in source.namelist():
                original_files[name] = source.read(name)
        install_snapshot = self.manager._install_snapshot

        def replace_external_then_install(snapshot, digest, expected, origin):
            # Reproduce replacement at the validation/extraction boundary. The
            # installed bytes must still come from the already admitted handle.
            replacement = {name: content + b"unadmitted replacement" for name, content in original_files.items()}
            self.archive("replaceable.zip", replacement)
            return install_snapshot(snapshot, digest, expected, origin)

        with patch.object(self.manager, "_install_snapshot", side_effect=replace_external_then_install):
            result = self.run_job("runtime.import", {"path": str(archive), "sha256": original_digest})
        self.assertEqual(result["state"], "completed", result)
        runtime = self.manager.status()["runtime"]
        self.assertEqual(runtime["archive_sha256"], original_digest)
        self.assertNotEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), original_digest)
        for name, expected_bytes in original_files.items():
            self.assertEqual((Path(runtime["directory"]) / name).read_bytes(), expected_bytes)

    def test_official_runtime_selection_uses_native_windows_architecture(self):
        release = {"assets": [{"name": name, "digest": "sha256:" + str(index) * 64,
                               "browser_download_url": "https://github.com/ollama/ollama/releases/download/test/" + name}
                              for index, name in enumerate(("ollama-windows-amd64.zip", "ollama-windows-arm64.zip"), 1)]}
        for native, process, expected in (("x64", "x64", "amd64"), ("arm64", "arm64", "arm64"), ("arm64", "x64", "arm64")):
            with self.subTest(native=native, process=process):
                chosen = _official_windows_asset(release, {"system": "Windows", "native_arch": native, "process_arch": process})
                self.assertEqual(chosen["architecture"], native)
                self.assertTrue(chosen["url"].endswith("ollama-windows-" + expected + ".zip"))
                self.assertEqual(chosen["sha256"], ("1" if native == "x64" else "2") * 64)

    def test_official_runtime_selection_rejects_missing_ambiguous_or_untrusted_assets(self):
        host = {"system": "Windows", "native_arch": "arm64", "process_arch": "x64"}
        arm = {"name": "ollama-windows-arm64.zip", "digest": "sha256:" + "a" * 64,
               "browser_download_url": "https://github.com/ollama/ollama/releases/download/test/ollama-windows-arm64.zip"}
        x64 = {**arm, "name": "ollama-windows-amd64.zip"}
        for release in ({"assets": [x64]}, {"assets": [arm, arm]}, {"assets": [{**arm, "digest": None}]},
                        {"assets": [{**arm, "browser_download_url": "https://example.com/ollama-windows-arm64.zip"}]},
                        {"assets": [{**arm, "browser_download_url": arm["browser_download_url"].replace("arm64.zip", "amd64.zip")}]},
                        {"assets": {}}, []):
            with self.subTest(release=release):
                with self.assertRaises(LocalModelError):
                    _official_windows_asset(release, host)
        for host in ({"system": "Windows", "native_arch": "unknown", "process_arch": "x64"},
                     {"system": "Windows", "native_arch": "x86"}, {"system": "Linux", "native_arch": "arm64"}):
            with self.subTest(host=host):
                with self.assertRaises(LocalModelError):
                    _official_windows_asset({"assets": [arm]}, host)

    def test_reviewed_04025_runtime_extra_is_bound_to_exact_archive_and_file(self):
        digest = "52b7b14809a96b14f982600a73dac4d23b9d53bdda49ead6018ea0fdb8570d3a"
        reviewed = _REVIEWED_WINDOWS_RUNTIME_EXTRAS[digest]
        self.assertEqual(reviewed, {
            "architecture": "arm64",
            "source": "https://github.com/ollama/ollama/releases/download/v0.40.25/ollama-windows-arm64.zip",
            "path": "lib/ollama/cuda_v13/vcruntime140_1.dll",
            "sha256": "ab2c1fe3c8666c0a9aabd68a9f924164ad93fc3f0d9067e90d193c893bfd8dce",
            "foreign_architecture": "x64",
        })
        host = {"system": "Windows", "native_arch": "arm64"}
        target = self.root / reviewed["path"]
        target.parent.mkdir(parents=True)
        target.write_bytes(pe_header("x64"))
        records = [{"path": reviewed["path"], "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}]
        self.assertEqual(_prepare_windows_runtime(self.root, records, "0" * 64, host),
                         {"removed_unused_foreign_files": []})
        with self.assertRaisesRegex(LocalModelError, "exact file receipt"):
            _prepare_windows_runtime(self.root, records, digest, host)
        with self.assertRaisesRegex(LocalModelError, "has changed"):
            _prepare_windows_runtime(self.root, [{**records[0], "sha256": reviewed["sha256"]}], digest, host)
        self.assertTrue(target.is_file())

    def test_windows_runtime_headers_are_checked_before_replacing_an_installation(self):
        host = {"system": "Windows", "native_arch": "arm64", "process_arch": "x64", "source": "fixture: native ARM64 API observation"}
        # These inert PE files test structural admission only. The separate
        # compiled subprocess fixture exercises native process lifecycle in CI.
        good = self.archive("arm-runtime.zip", {"ollama.exe": pe_header("arm64"), "lib/backend.dll": pe_header("arm64")})
        with patch("getittaxed.local_models.architecture_info", return_value=host):
            installed = self.run_job("runtime.import", {"path": str(good)})
            self.assertEqual(installed["state"], "completed", installed)
            original = self.manager.status()["runtime"]
            self.assertEqual(original["architecture"], "arm64")
            self.assertEqual(original["architecture_validation"]["native_files_checked"], 2)
            self.assertEqual(self.manager.status()["recommended_runtime_architecture"], "arm64")
            for entries in ({"ollama.exe": pe_header("x64")},
                            {"ollama.exe": pe_header("arm64"), "lib/backend.dll": pe_header("x64")},
                            {"ollama.exe": b"not an executable"}):
                invalid = self.archive("mismatched.zip", entries)
                failed = self.run_job("runtime.import", {"path": str(invalid)})
                self.assertEqual(failed["state"], "failed", failed)
                self.assertEqual(self.manager.status()["runtime"], original)
            # A registry copied from another architecture must not launch even
            # when every recorded hash is still valid.
            with patch("getittaxed.local_models.architecture_info", return_value={**host, "native_arch": "x64"}), \
                 patch("getittaxed.local_models.subprocess.Popen") as launch:
                failed = self.run_job("start", {})
                self.assertEqual(failed["state"], "failed", failed)
                self.assertIn("requires native x64", failed["error"])
                launch.assert_not_called()

    def test_windows_runtime_validation_requires_main_executable_in_receipt(self):
        directory = self.root / "headers"
        directory.mkdir()
        (directory / "backend.dll").write_bytes(pe_header("arm64"))
        host = {"system": "Windows", "native_arch": "arm64"}
        with self.assertRaisesRegex(LocalModelError, "no checked native executable"):
            _validate_windows_runtime(directory, "ollama.exe", [{"path": "backend.dll"}], host)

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
print('fixture: Python entered', flush=True)
import json, os, socket
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import TCPServer
print('fixture: standard-library imports completed', flush=True)
Path('launch-environment.json').write_text(json.dumps({{key: os.environ.get(key) for key in ('OLLAMA_HOST', 'OLLAMA_MODELS', 'OLLAMA_NO_CLOUD', 'PRIVATE_API_KEY')}}))
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def do_GET(self):
        print('fixture: HTTP request received', flush=True)
        data = json.dumps({{'version': 'process-fixture'}} if self.path == '/api/version' else {{'models': [{{'name': 'fixture-model:latest'}}]}}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)
host, port = os.environ['OLLAMA_HOST'].rsplit(':', 1)
class NumericLoopbackServer(HTTPServer):
    def server_bind(self):
        # HTTPServer adds an unbounded reverse-DNS lookup for its display name.
        # This numeric-loopback fixture still binds/listens through the actual
        # TCP server, and has no dependency on the runner's DNS configuration.
        TCPServer.server_bind(self)
        print('fixture: numeric loopback socket bound', flush=True)
        self.server_name, self.server_port = self.server_address
def reverse_dns_is_not_part_of_this_fixture(*_):
    raise RuntimeError('The numeric loopback fixture must not consult reverse DNS.')
socket.getfqdn = reverse_dns_is_not_part_of_this_fixture
print('fixture: binding loopback HTTP server', flush=True)
server = NumericLoopbackServer((host, int(port)), Handler)
print('fixture: loopback HTTP server ready', flush=True)
server.serve_forever()
""".format(python=sys.executable)
        if os.name == "nt":
            native = architecture_info()["native_arch"]
            self.assertIn(native, {"x64", "arm64"})
            if native == "arm64":
                compiler = shutil.which("dotnet")
            else:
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
            if native == "arm64":
                project = self.root / "RuntimeFixture.csproj"
                project.write_text('''<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>
<TargetFramework>net481</TargetFramework><OutputType>Exe</OutputType><PlatformTarget>ARM64</PlatformTarget>
<Prefer32Bit>false</Prefer32Bit><AssemblyName>ollama</AssemblyName><EnableDefaultCompileItems>false</EnableDefaultCompileItems>
<UseSharedCompilation>false</UseSharedCompilation></PropertyGroup><ItemGroup><Compile Include="RuntimeFixture.cs" />
<Reference Include="System.Web.Extensions" /><PackageReference Include="Microsoft.NETFramework.ReferenceAssemblies.net481" Version="1.0.3" PrivateAssets="All" />
</ItemGroup></Project>''')
                destination = self.root / "fixture-build"
                built = subprocess.run([str(compiler), "build", str(project), "-c", "Release", "-o", str(destination)],
                                       capture_output=True, text=True, timeout=120)
                binary = destination / "ollama.exe"
            else:
                built = subprocess.run([str(compiler), "/nologo", "/target:exe", "/platform:x64", "/out:" + str(binary),
                                        "/reference:System.Web.Extensions.dll", str(source)],
                                       capture_output=True, text=True, timeout=30)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            self.assertEqual(pe_architecture(binary), native)
            archive = self.archive(entries={"ollama.exe": binary.read_bytes()})
        else:
            compiler = shutil.which("cc")
            if compiler is None:
                if os.environ.get("GITHUB_ACTIONS") == "true":
                    self.fail("Native CI requires the C process-fixture compiler.")
                self.skipTest("The native C fixture compiler is unavailable on this development machine.")
            # A real native launcher preserves the strict ELF/Mach-O admission
            # check, then executes this explicitly synthetic HTTP fixture.
            source = self.root / "RuntimeFixture.c"
            source.write_text('#include <unistd.h>\n#include <string.h>\n#include <stdio.h>\n'
                              'int main(int argc,char **argv){char path[8192];char *slash=strrchr(argv[0],\'/\');'
                              'if(!slash)return 2;snprintf(path,sizeof(path),"%.*s/fixture.py",(int)(slash-argv[0]),argv[0]);'
                              'execl(' + json.dumps(sys.executable) + ',' + json.dumps(sys.executable) + ',"-u",path,(char*)0);return 3;}\n')
            binary = self.root / "ollama"
            arguments = [compiler, str(source), "-o", str(binary)]
            if sys.platform == "darwin":
                arguments += ["-arch", "arm64" if architecture_info()["native_arch"] == "arm64" else "x86_64"]
            built = subprocess.run(arguments, capture_output=True, text=True, timeout=30)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            archive = self.archive(entries={"ollama": binary.read_bytes(), "fixture.py": script.encode()})
        self.assertEqual(self.run_job("runtime.import", {"path": str(archive)})["state"], "completed")
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        os.environ["PRIVATE_API_KEY"] = "test-key-never-forward"
        self.addCleanup(os.environ.pop, "PRIVATE_API_KEY", None)
        startup_events = []
        self.manager.emit = startup_events.append
        # Observe the production startup deadline to its
        # terminal state; a shorter fixture deadline hides the real OS error.
        started = self.run_job("start", {"endpoint": f"http://127.0.0.1:{port}"}, wait_seconds=65)
        # This archive is an explicitly synthetic fixture. Its bounded stage
        # markers contain no user data. Keep them on terminal startup failure,
        # before TemporaryDirectory cleanup removes the native runner evidence.
        runtime_log = self.manager.directory / "runtime.log"
        diagnostic = runtime_log.read_text(errors="replace")[-4000:] if runtime_log.is_file() else "No fixture runtime log"
        self.assertEqual(started["state"], "completed", {"job": started, "fixture_runtime_log": diagnostic})
        phases = [event["data"]["progress"].get("startup_phase") for event in startup_events]
        self.assertEqual(phases[0:3], ["integrity", "native_validation", "launching"])
        self.assertIn("readiness", phases)
        self.assertEqual(phases[-1], "ready")
        self.assertEqual(started["progress"]["runtime_files_verified"], len(self.manager.state["runtime"]["files"]))
        self.assertEqual(started["progress"]["configured_startup_timeout_seconds"], 60)
        self.assertNotIn("test-key-never-forward", json.dumps(startup_events))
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
        stopped_children, original_stop = [], self.manager.stop
        def capture_stop():
            if self.manager.process:
                stopped_children.append(self.manager.process)
            return original_stop()
        for failing_phase in ("launching", "readiness"):
            def fail_startup_emit(event):
                if event["data"]["progress"].get("startup_phase") == failing_phase:
                    raise RuntimeError("synthetic event delivery failure")
            self.manager.emit = fail_startup_emit
            with patch.object(self.manager, "stop", side_effect=capture_stop):
                failed = self.run_job("start", {}, wait_seconds=35)
            self.assertEqual(failed["state"], "failed")
            self.assertEqual(failed["error_type"], "RuntimeError")
            self.assertNotIn("synthetic event delivery failure", failed["error"])
            self.assertEqual(len(stopped_children), 0 if failing_phase == "launching" else 1)
            if stopped_children:
                self.assertIsNotNone(stopped_children[0].poll())
            self.assertIsNone(self.manager.process)
            self.assertIsNone(self.manager.runtime_log)
            self.assertFalse(self.manager.status()["reachable"])
        self.manager.emit = startup_events.append
        # The real owned fixture process must be stopped on both an exhausted
        # smaller audit budget and explicit cancellation, regardless of the
        # user's longer startup preference. Only its health result is withheld.
        self.manager.dispatch("models.local.configure", {"startup_timeout_seconds": 180})
        for outcome in ("deadline", "cancel"):
            stopped_children.clear()
            def unavailable(*_args, **_kwargs):
                if outcome == "cancel" and self.manager.process:
                    self.manager.cancelled.set()
                raise LocalModelError("Synthetic fixture readiness withheld")
            with patch.object(self.manager, "_http", side_effect=unavailable), \
                    patch.object(self.manager, "stop", side_effect=capture_stop):
                failed = self.run_job("start", {"deadline_seconds": .25 if outcome == "deadline" else 180})
            self.assertEqual(failed["state"], "failed" if outcome == "deadline" else "cancelled")
            self.assertEqual(len(stopped_children), 1)
            self.assertIsNotNone(stopped_children[0].poll())
            self.assertIsNone(self.manager.process)
            self.assertIsNone(self.manager.runtime_log)
            if outcome == "deadline":
                self.assertLessEqual(failed["progress"]["startup_budget_seconds"], .25)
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

    def test_default_startup_budget_accepts_health_after_old_fixed_thirty_second_cutoff(self):
        # A controlled monotonic clock reproduces the observed startup interval;
        # real process lifetime and live vendor inference have separate gates.
        self.assertEqual(self.run_job("runtime.import", {"path": str(self.archive())})["state"], "completed")
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        clock = [100.0]
        running = SimpleNamespace(poll=lambda: None)
        def delayed_health(*_args, **_kwargs):
            clock[0] = 131.0
            self.manager._check_cancel()
            return {"version": "synthetic-boundary"}
        try:
            with patch("getittaxed.local_models.time.monotonic", side_effect=lambda: clock[0]), \
                    patch("getittaxed.local_models.subprocess.Popen", return_value=running), \
                    patch.object(self.manager, "_http", side_effect=delayed_health):
                result = self.manager._start({"endpoint": f"http://127.0.0.1:{port}"})
            self.assertTrue(result["managed_running"])
            self.assertEqual(self.manager._startup_deadline, 160)
        finally:
            self.manager.process = None
            self.manager._startup_deadline = None
            if self.manager.runtime_log:
                self.manager.runtime_log.close()
                self.manager.runtime_log = None

    def test_failed_runtime_start_records_completed_integrity_and_actual_exit_classification(self):
        # Native headers/import remain real. Only immediate child exit is a
        # subprocess boundary fixture; this is not live runtime acceptance.
        self.assertEqual(self.run_job("runtime.import", {"path": str(self.archive())})["state"], "completed")
        exited = SimpleNamespace(poll=lambda: 17)
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        with patch("getittaxed.local_models.subprocess.Popen", return_value=exited):
            failed = self.run_job("start", {"endpoint": f"http://127.0.0.1:{port}"})
        self.assertEqual(failed["state"], "failed")
        progress = failed["progress"]
        self.assertEqual(progress["startup_phase"], "readiness")
        self.assertEqual(progress["startup_outcome"], "failed")
        self.assertEqual(progress["process_exit_code"], 17)
        self.assertEqual(progress["readiness_attempts"], 0)
        self.assertGreaterEqual(progress["native_validation_completed_seconds"], progress["integrity_completed_seconds"])
        self.assertLessEqual(progress["startup_budget_seconds"], DEFAULT_STARTUP_TIMEOUT_SECONDS)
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

    def test_invalid_remaining_startup_budget_never_leaves_busy_or_launches_a_process(self):
        profile = {"id": "selected", "protocol": "ollama", "model": "fixture",
                   "base_url": self.manager.state["endpoint"], "managed_local": True}
        settings = {"profiles": [profile], "roles": {"planner": "selected"}}
        for remaining in (0, -1, True, float("nan"), float("inf"), "90"):
            with self.subTest(remaining=remaining), self.assertRaises(LocalModelError):
                self.manager.ensure_for_settings(settings, deadline_seconds=remaining)
            self.assertFalse(self.manager.is_busy)
            self.assertIsNone(self.manager.process)
            self.assertIsNone(self.manager._startup_deadline)

    def test_interrupted_job_recovers_as_interrupted_not_completed(self):
        self.manager.state["job"] = {"id": "interrupted-fixture", "state": "running"}
        self.manager._save()
        reopened = LocalModelManager(self.root / "app", self.store.get)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.status()["job"]["state"], "interrupted")

    def test_second_manager_observes_and_cancels_the_live_operation(self):
        started = threading.Event()
        def working(_params):
            started.set()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                self.manager._check_cancel()
                time.sleep(.01)
            self.fail("Cross-process cancellation did not reach the owner")
        with patch.object(self.manager, "_pull", side_effect=working):
            reply = self.manager.dispatch("models.local.pull", {"model": "synthetic"})
            self.assertTrue(started.wait(2))
            attached = LocalModelManager(self.root / "app", self.store.get)
            self.addCleanup(attached.close)
            self.assertEqual("running", attached.status(probe=False)["job"]["state"])
            with self.assertRaisesRegex(LocalModelError, "Another application process"):
                attached.dispatch("models.local.pull", {"model": "synthetic"})
            self.assertTrue(attached.dispatch("models.local.cancel", {})["cancel_requested"])
            self.manager.thread.join(3)
            self.assertFalse(self.manager.thread.is_alive())
            final = attached.status(probe=False)["job"]
            self.assertEqual((reply["job_id"], "cancelled"), (final["id"], final["state"]))

    def test_coordinated_manager_recovers_a_crashed_job_without_claiming_success(self):
        from contextlib import nullcontext
        self.manager.state["job"] = {"id": "crashed-owner", "state": "running"}
        self.manager._save()
        attached = LocalModelManager(self.root / "app", self.store.get, ownership_factory=nullcontext)
        self.addCleanup(attached.close)
        self.assertEqual("interrupted", attached.status(probe=False)["job"]["state"])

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
