"""Paired model flows through the normal application, jobs and persistence.

Simulated cases use an in-memory HTTP transport. No socket, installed model,
native runtime execution or publisher service is required. The offline pack
removal test uses a real data-only pack with explicit local approval.
"""
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import httpx

from engine.tests.update_fixtures import elf_header, pe_header
from getittaxed import __version__
from getittaxed.architecture import architecture_info
from getittaxed.control_catalog import OPERATIONS
from getittaxed.control_service import Control, ToolError
from getittaxed.intelligence.library_packs import KIND, runtime_identity
from getittaxed.intelligence.provisioning import PUBLISHED_CATALOGUE
from getittaxed.local_models import _OFFICIAL_RELEASE_URL
from getittaxed.service import Application
from scripts.measure_control_coverage import verified


def data_pack():
    payload = b"Data only. No library code."
    record = {"sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload), "executable": False}
    manifest = {"schema": 1, "kind": KIND, **runtime_identity(), "distributions": [],
                "files": {"paired/notice.txt": record}}
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("site-packages/paired/notice.txt", payload)
    content = data.getvalue()
    source = {"id": "sample-library", "title": "Sample", "url": "https://example.invalid/library.gitml",
              "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content), "algorithms": ["lightgbm"],
              **runtime_identity(), "distributions": []}
    return content, source


class PairedModels(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.source = root / "source"
        self.source.mkdir()
        self.app = Application(root / "private")
        self.addCleanup(self.app.shutdown)
        self.reviews = []
        self.control = Control(self.app, {"confirmed": True, "full_control": True, "share_results": True,
            "autonomous": True, "source_path": str(self.source)}, lambda: True, self.approve_removal)

    def approve_removal(self, op, params):
        self.reviews.append(op.name)
        return op.name in {"models.local.delete", "intelligence.provisioning.remove"}

    def call(self, operation, **params):
        tool = "query" if OPERATIONS[operation].effect_for(params) == "read" else "execute"
        return self.control.call(tool, {"operation": operation, "parameters": params})

    def job(self, operation, expected="completed", **params):
        response = self.call(operation, **params)
        local = operation.startswith("models.local.")
        manager = self.app.local_models if local else self.app.ml_provisioner
        worker = manager.thread
        worker.join(timeout=30)
        self.assertFalse(worker.is_alive(), operation)
        status = self.call("models.local.snapshot" if local else "intelligence.provisioning.status")
        job = status["job"]
        self.assertEqual(job["id"], response["job_id"])
        self.assertEqual(job["state"], expected, job)
        return job

    def transport(self, handler):
        # Set the test installation online only while every HTTP request goes
        # through MockTransport. Unexpected methods or origins fail the test.
        original = httpx.Client
        def client(**kwargs):
            return original(transport=httpx.MockTransport(handler), **kwargs)
        replacement = patch.object(httpx, "Client", client)
        replacement.start()
        self.addCleanup(replacement.stop)
        self.app.store.save({**self.app.store.get(), "network_mode": "online"})

    def test_simulated_ollama_import_pull_roles_and_delete(self):
        endpoint = self.app.local_models.state["endpoint"]
        models, blobs, removed = {}, {}, []
        container = b"GGUF" + struct.pack("<IQQ", 3, 0, 0)
        digest = hashlib.sha256(container).hexdigest()

        def handle(request):
            self.assertTrue(str(request.url).startswith(endpoint + "/api/"))
            route, method = request.url.path, request.method
            if route == "/api/tags" and method == "GET":
                return httpx.Response(200, json={"models": list(models.values())})
            if route == "/api/blobs/sha256:" + digest:
                if method == "HEAD":
                    return httpx.Response(404)
                self.assertEqual(method, "POST")
                blobs[digest] = request.content
                return httpx.Response(201)
            body = json.loads(request.content)
            model = body["model"]
            if method == "POST" and route in {"/api/create", "/api/pull"}:
                if route == "/api/create":
                    self.assertEqual(body["files"], {"sample.gguf": "sha256:" + digest})
                    self.assertEqual(blobs[digest], container)
                models[model] = {"name": model, "digest": "sha256:" + digest}
                return httpx.Response(200, json={"status": "success"})
            if route == "/api/delete" and method == "DELETE":
                removed.append(models.pop(model)["name"])
                return httpx.Response(200, json={})
            self.fail("Unexpected local runtime request")

        self.transport(handle)
        path = self.source / "sample.gguf"
        path.write_bytes(container)
        result = self.job("models.local.import", model="selected", path=str(path))
        self.assertEqual(result["result"]["files"][0]["sha256"], digest)
        self.assertEqual(path.read_bytes(), blobs[digest])
        self.job("models.local.pull", model="temporary")
        self.assertEqual(set(models), {"selected", "temporary"})
        self.call("models.local.use", model="selected")
        settings = self.app.store.get()
        profile = next(p for p in settings["profiles"] if p["model"] == "selected")
        self.assertEqual(profile["base_url"], endpoint)
        for role in ("planner", "verifier", "repair"):
            self.assertEqual(settings["roles"][role], profile["id"])
        self.job("models.local.delete", expected="failed", model="selected")
        self.assertEqual(removed, [])
        self.job("models.local.delete", model="temporary")
        self.assertEqual(removed, ["temporary"])
        self.assertEqual(self.reviews, ["models.local.delete"] * 2)
        self.assertEqual([x["model"] for x in self.call("models.local.snapshot")["imports"]], ["selected"])

    def test_simulated_official_runtime_install_and_pinned_reinstallation(self):
        host = architecture_info()
        native = host["native_arch"]
        windows = host["system"] == "Windows"
        cpu = {"x64": "amd64", "arm64": "arm64"}[native]
        filename = f"ollama-windows-{cpu}.zip" if windows else f"ollama-linux-{cpu}.tar.zst"
        executable = "ollama.exe" if windows else "ollama"
        header = (pe_header if windows else elf_header)(native)
        archive = self.source / "runtime.zip"
        with zipfile.ZipFile(archive, "x") as package:
            package.writestr(executable, header)
        content = archive.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        url = "https://github.com/ollama/ollama/releases/download/test/" + filename
        release = {"tag_name": "test", "assets": [{"name": filename, "digest": "sha256:" + digest,
                                                  "browser_download_url": url}]}
        calls = []

        def handle(request):
            self.assertEqual(request.method, "GET")
            calls.append(str(request.url))
            if str(request.url) == _OFFICIAL_RELEASE_URL:
                return httpx.Response(200, json=release)
            self.assertEqual(str(request.url), url)
            return httpx.Response(200, content=content)

        self.transport(handle)
        for action, args in (
                ("install", {}), ("download", {"url": url, "sha256": digest}),
                ("import", {"path": str(archive), "sha256": digest}),
                ("download", {"url": url, "sha256": digest})):
            self.job("models.local.runtime." + action, **args)
            runtime = self.call("models.local.snapshot")["runtime"]
            self.assertEqual(runtime["archive_sha256"], digest)
            self.assertEqual((Path(runtime["directory"]) / executable).read_bytes(), header)
            self.assertTrue(runtime["publisher_checksum_supplied"])
            self.assertEqual(runtime["origin"], "official Ollama release")
            self.assertEqual(runtime["archive_url"], url)
            self.assertIsNone(self.app.local_models.process)
        self.assertEqual(calls, [_OFFICIAL_RELEASE_URL, url, url, url])

    def test_simulated_discover_install_and_catalog_download(self):
        content, source = data_pack()
        catalog = {"schema": 1, "kind": "get-it-taxed-optional-ml-catalogue", "application_version": __version__,
                   "packs": [source]}
        calls = []

        def handle(request):
            self.assertEqual(request.method, "GET")
            calls.append(str(request.url))
            if str(request.url) == PUBLISHED_CATALOGUE:
                return httpx.Response(200, json=catalog)
            self.assertEqual(str(request.url), source["url"])
            return httpx.Response(200, content=content)

        self.transport(handle)
        discovery = self.job("intelligence.provisioning.discover", consent=True)["result"]
        self.assertEqual(discovery["compatible_packs"], 1)
        self.assertEqual(discovery["packages_downloaded"], 0)
        self.assertEqual(calls, [PUBLISHED_CATALOGUE])
        with self.assertRaises(ToolError):
            self.call("intelligence.provisioning.install", source_id=source["id"], consent=True, catalogue_sha256="0" * 64)
        self.assertEqual(calls, [PUBLISHED_CATALOGUE])
        self.job("intelligence.provisioning.install", source_id=source["id"], consent=True,
                 catalogue_sha256=discovery["catalogue_sha256"])
        pack = self.call("intelligence.runtime.status")["packs"][0]
        self.assertEqual(pack["id"], source["sha256"])
        self.assertEqual(pack["state"], "ready")
        self.job("intelligence.provisioning.download", url=source["url"], sha256=source["sha256"], consent=True)
        self.assertEqual(calls, [PUBLISHED_CATALOGUE, source["url"], source["url"]])
        self.assertEqual(len(self.call("intelligence.runtime.status")["packs"]), 1)

    def test_offline_library_removal_retains_the_original_archive(self):
        content, source = data_pack()
        path = self.source / "sample.gitml"
        path.write_bytes(content)
        self.app.dispatch("intelligence.provisioning.configure", {"sources": [source]})
        self.call("intelligence.runtime.import", path=str(path), sha256=source["sha256"])
        pack = self.app.intelligence.library_packs.status()["packs"][0]
        installed = Path(pack["site_packages"])
        self.assertTrue((installed / "paired/notice.txt").is_file())
        self.assertEqual(pack["id"], source["sha256"])
        verified("intelligence.runtime.import")
        self.job("intelligence.provisioning.remove", pack_id=pack["id"], consent=True)
        self.assertEqual(self.reviews, ["intelligence.provisioning.remove"])
        self.assertFalse(installed.exists())
        self.assertEqual(self.app.intelligence.library_packs.status()["packs"], [])
        self.assertEqual(path.read_bytes(), content)
        verified("intelligence.provisioning.remove")
