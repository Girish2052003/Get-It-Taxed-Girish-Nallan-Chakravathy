"""Reviewed model bytes use the existing bounded provisioning lifecycle.

Weights below are format-only synthetic data. They are never represented as a
pretrained model or used to claim semantic accuracy.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import httpx

from getittaxed import __version__
from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence.algorithms.optional import local_asset
from getittaxed.intelligence.alia.lifecycle import read_private_json
from getittaxed.intelligence.alia.policy import PolicyStore
from getittaxed.intelligence.alia.provisioning import AutonomousProvisioning, catalogue_snapshot
from getittaxed.intelligence.model_assets import KIND, content_fingerprint
from getittaxed.intelligence.provisioning import MLProvisioner
from scripts.build_ml_model_asset import build_asset


AVAILABLE = {"cpu_percent": 2., "available_bytes": 8 * 1024**3, "on_ac": True,
             "battery_percent": None, "battery_present": False}
PROVENANCE = {"source": "https://example.com/synthetic-format-fixture", "licence": "Project-authored synthetic test data"}


def tensor_bytes():
    header = json.dumps({"synthetic": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}).encode()
    header += b" " * (-len(header) % 8)
    return struct.pack("<Q", len(header)) + header + struct.pack("<f", 0.)


def model_archive(path, *, files=None, modes=None, extra=(), manifest_changes=None):
    files = files or {"model.safetensors": tensor_bytes(), "config.json": b"{}"}
    records = {name: {"sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value)} for name, value in files.items()}
    manifest = {"schema": 1, "kind": KIND, "algorithm_id": "sentence_transformer",
                "provenance": PROVENANCE, "content_sha256": content_fingerprint(records), "files": records}
    manifest.update(manifest_changes or {})
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in [("manifest.json", json.dumps(manifest).encode()),
                              *(("model/" + name, value) for name, value in files.items()), *extra]:
            entry = zipfile.ZipInfo(name)
            entry.external_attr = (modes or {}).get(name, stat.S_IFREG | 0o600) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, content)
    payload = path.read_bytes()
    return {"id": "synthetic-model", "title": "Synthetic format-only model archive", "kind": "model_asset",
            "url": "https://example.com/synthetic-model.zip", "platform": "any", "algorithms": ["sentence_transformer"],
            "sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload), "extracted_bytes": sum(len(v) for v in files.values()),
            "file_count": len(files), "content_sha256": content_fingerprint(records), "provenance": copy.deepcopy(PROVENANCE)}


class ModelArchiveProvisioning(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="alia-model-data-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.service = IntelligenceService(self.root / "app")
        self.addCleanup(self.service.close)
        self.settings = {"network_mode": "online"}
        self.manager = MLProvisioner(self.service, lambda: self.settings)
        self.addCleanup(self.manager.close)
        self.archive = self.root / "model.zip"
        self.source = model_archive(self.archive)
        self.manager.configure([self.source])
        self.policy = PolicyStore(self.service.store.data_dir)
        self.automatic = AutonomousProvisioning(self.service, lambda: self.settings, self.policy, manager=self.manager)
        self.addCleanup(self.automatic.close)

    def authorize(self):
        self.policy.configure({"autonomous_provisioning": True}, consent=True, service=self.service,
                              catalogue_sha256=catalogue_snapshot(self.service.store.data_dir)["sha256"])

    def network(self, respond=None):
        client = httpx.Client
        respond = respond or (lambda request: httpx.Response(200, content=self.archive.read_bytes()))
        return patch("getittaxed.intelligence.provisioning.httpx.Client",
                     side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw))

    def install(self, source=None):
        source = source or self.source
        self.manager.configure([source])
        with self.network():
            self.manager.dispatch("intelligence.provisioning.install", {"source_id": source["id"], "consent": True,
                "catalogue_sha256": catalogue_snapshot(self.service.store.data_dir)["sha256"]})
            self.manager.thread.join(10)
        self.assertFalse(self.manager.busy)
        return self.manager.status()["job"]

    def test_once_reviewed_model_is_downloaded_bound_evaluated_or_honestly_unqualified(self):
        self.authorize()
        calls = []
        def respond(request):
            calls.append(str(request.url))
            return httpx.Response(200, content=self.archive.read_bytes())
        with self.network(respond):
            first = self.automatic.tick(resources=AVAILABLE)
            second = self.automatic.tick(resources=AVAILABLE)
        self.assertEqual(first["state"], "completed", self.manager.status())
        self.assertEqual(first["kind"], "model_asset")
        self.assertEqual(second["downloads_started"], 0)
        self.assertEqual(calls, [self.source["url"]])
        asset = self.service.config()["local_assets"]["sentence_transformer"]
        self.assertEqual(asset["sha256"], self.source["content_sha256"])
        self.assertEqual(asset["archive_sha256"], self.source["sha256"])
        self.assertEqual(asset["provenance"], {**PROVENANCE, "authority": "reviewed_catalogue"})
        self.assertEqual(asset["catalogue_sha256"], self.policy.get()["catalogue_sha256"])
        self.assertEqual(local_asset({"local_asset": asset})[1], "content_hashes_verified")
        self.assertIn(asset["functional_evaluation"]["status"], {"unavailable", "failed"})
        self.assertFalse(asset["functional_evaluation"].get("passed"))
        self.assertFalse(asset["functional_evaluation"]["semantic_quality_established"])
        self.assertFalse(asset["functional_evaluation"]["financial_authority"])
        self.assertEqual(len(read_private_json(self.automatic.path)["operations"]), 1)

    def test_existing_offline_directory_choice_is_preserved(self):
        folder = self.root / "explicit-local-model"
        folder.mkdir()
        (folder / "model.safetensors").write_bytes(tensor_bytes())
        self.manager.start("asset", {"algorithm_id": "sentence_transformer", "path": str(folder), "consent": True})
        self.manager.thread.join(5)
        original = self.service.config()["local_assets"]["sentence_transformer"]
        self.authorize()
        with self.network(lambda request: self.fail("A manual model choice must not be silently replaced.")):
            result = self.automatic.tick(resources=AVAILABLE)
        self.assertEqual(result["downloads_started"], 0)
        self.assertEqual(self.service.config()["local_assets"]["sentence_transformer"], original)

    def test_changed_reviewed_catalogue_needs_new_authorization_and_stale_install_is_rejected(self):
        self.authorize()
        old = self.policy.get()["catalogue_sha256"]
        changed = {**self.source, "title": "Different reviewed model entry"}
        self.manager.configure([changed])
        with self.network(lambda request: self.fail("The old catalogue permission does not cover changed entries.")):
            result = self.automatic.tick(resources=AVAILABLE)
            with self.assertRaisesRegex(ValueError, "catalogue changed"):
                self.manager.dispatch("intelligence.provisioning.install", {"source_id": self.source["id"], "consent": True,
                                                                            "catalogue_sha256": old})
        self.assertEqual(result["reason"], "catalogue_not_authorized")
        self.authorize()
        with self.network():
            self.assertEqual(self.automatic.tick(resources=AVAILABLE)["state"], "completed", self.manager.status())

    def test_current_network_memory_and_disabled_algorithm_gates_prevent_downloads(self):
        self.authorize()
        with self.network(lambda request: self.fail("This resource or privacy gate must prevent network work.")):
            self.settings["network_mode"] = "offline"
            self.assertEqual(self.automatic.tick(resources=AVAILABLE)["reason"], "network_permission")
            with self.assertRaisesRegex(ValueError, "Online"):
                self.manager.start("install", {"source_id": self.source["id"], "consent": True})
            self.settings["network_mode"] = "online"
            self.assertEqual(self.automatic.tick(resources={**AVAILABLE, "available_bytes": 1})["reason"], "hardware_headroom")
            self.service.configure({"disabled_algorithms": ["sentence_transformer"]})
            self.assertEqual(self.automatic.tick(resources=AVAILABLE)["downloads_started"], 0)
        self.assertEqual(self.service.config()["local_assets"], {})

    def test_revocation_during_stream_cancels_admission_without_refunding_budget(self):
        self.authorize()
        payload = self.archive.read_bytes()
        owner = self
        class RevokedStream(httpx.SyncByteStream):
            def __iter__(self):
                yield payload[:20]
                owner.policy.configure({"autonomous_provisioning": False})
                yield payload[20:]
        with self.network(lambda request: httpx.Response(200, stream=RevokedStream())):
            result = self.automatic.tick(resources=AVAILABLE)
        self.assertEqual(result["state"], "cancelled", result)
        self.assertEqual(self.service.config()["local_assets"], {})
        operations = read_private_json(self.automatic.path)["operations"]
        self.assertEqual(operations[0]["bytes"], len(payload))
        self.assertEqual(operations[0]["state"], "cancelled")
        self.assertFalse(any(self.manager.model_assets.root.iterdir()))

    def test_bad_archive_hash_consumes_only_its_reviewed_budget_and_cannot_bind_assets(self):
        self.source["sha256"] = "0" * 64
        self.manager.configure([self.source])
        self.authorize()
        with self.network():
            result = self.automatic.tick(resources=AVAILABLE)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.service.config()["local_assets"], {})
        self.assertEqual(read_private_json(self.automatic.path)["operations"][0]["bytes"], self.source["bytes"])

    def test_unsafe_populations_and_custom_code_are_rejected_before_configuration(self):
        for name, kwargs in {
            "python": {"files": {"model.safetensors": tensor_bytes(), "custom.py": b"raise RuntimeError('must never execute')"}},
            "pickle": {"files": {"model.safetensors": tensor_bytes(), "pytorch_model.bin": b"not admitted"}},
            "traversal": {"extra": [("model/../escape.json", b"{}")]},
            "link": {"modes": {"model/config.json": stat.S_IFLNK | 0o600}},
            "executable": {"modes": {"model/config.json": stat.S_IFREG | 0o755}},
            "custom_module": {"files": {"model.safetensors": tensor_bytes(), "modules.json": b'[{"type":"untrusted.Custom","path":""}]'}},
            "remote_code": {"files": {"model.safetensors": tensor_bytes(), "config.json": b'{"auto_map":{"AutoModel":"custom.Model"}}'}},
            "custom_activation": {"files": {"model.safetensors": tensor_bytes(), "config.json": b'{"activation_function":"untrusted.Class"}'}},
            "online_override": {"files": {"model.safetensors": tensor_bytes(), "config.json": b'{"local_files_only":false}'}},
            "unsafe_tensor_override": {"files": {"model.safetensors": tensor_bytes(), "config.json": b'{"use_safetensors":false}'}},
            "unlisted": {"extra": [("model/unlisted.json", b"{}")]},
            "duplicate_json": {"files": {"model.safetensors": tensor_bytes(), "config.json": b'{"x":1,"x":2}'}},
        }.items():
            with self.subTest(case=name):
                source = model_archive(self.archive, **kwargs)
                job = self.install(source)
                self.assertEqual(job["state"], "failed", job)
                self.assertEqual(self.service.config()["local_assets"], {})
                self.assertFalse(any(self.manager.model_assets.root.iterdir()))
        self.assertFalse((self.root / "escape.json").exists())

    def test_exact_expansion_count_provenance_and_content_commitments_are_required(self):
        for changed in ({"extracted_bytes": self.source["extracted_bytes"] - 1},
                        {"file_count": self.source["file_count"] + 1}, {"content_sha256": "1" * 64},
                        {"bytes": self.source["bytes"] + 1},
                        {"provenance": {**PROVENANCE, "licence": "Different licence"}}):
            with self.subTest(changed=changed):
                job = self.install({**self.source, **changed})
                self.assertEqual(job["state"], "failed", job)
                self.assertEqual(self.service.config()["local_assets"], {})

    def test_catalogue_rejects_missing_provenance_library_payload_or_unregistered_asset(self):
        for changed in ({"provenance": {}}, {"algorithms": ["bm25"]}, {"python": {"implementation": "cpython"}},
                        {"provenance": {**PROVENANCE, "source": "https://example.com/model?token=private"}},
                        {"bytes": True}, {"file_count": 10001}, {"kind": "arbitrary_code"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.manager.configure([{**self.source, **changed}])

    def test_data_mutation_is_detected_before_optional_inference_can_use_the_asset(self):
        self.assertEqual(self.install()["state"], "completed")
        asset = self.service.config()["local_assets"]["sentence_transformer"]
        (Path(asset["path"]) / "config.json").write_text('{"changed":true}')
        with self.assertRaisesRegex(ValueError, "hash"):
            local_asset({"local_asset": asset})

    def test_member_hash_failure_preserves_a_previously_admitted_model(self):
        self.assertEqual(self.install()["state"], "completed")
        original = self.service.config()["local_assets"]["sentence_transformer"]
        with zipfile.ZipFile(self.archive) as archive:
            entries = [(entry, archive.read(entry)) for entry in archive.infolist()]
        with zipfile.ZipFile(self.archive, "w") as archive:
            for entry, content in entries:
                archive.writestr(entry, b"[]" if entry.filename == "model/config.json" else content)
        source = {**self.source, "sha256": hashlib.sha256(self.archive.read_bytes()).hexdigest(), "bytes": self.archive.stat().st_size}
        job = self.install(source)
        self.assertEqual(job["state"], "failed", job)
        self.assertIn("member differs", job["summary"])
        self.assertEqual(self.service.config()["local_assets"]["sentence_transformer"], original)
        self.assertEqual(local_asset({"local_asset": original})[1], "content_hashes_verified")

    def test_published_model_discovery_keeps_portable_provenance_and_downloads_no_weights(self):
        catalogue = {"schema": 1, "kind": "get-it-taxed-optional-ml-catalogue", "application_version": __version__, "packs": [self.source]}
        calls = []
        def response(request):
            calls.append(str(request.url))
            return httpx.Response(200, json=catalogue)
        with self.network(response):
            self.manager.start("discover", {"url": "https://example.com/catalogue.json", "consent": True})
            self.manager.thread.join(5)
        job = self.manager.status()["job"]
        self.assertEqual(job["state"], "completed", job)
        self.assertEqual(calls, ["https://example.com/catalogue.json"])
        self.assertEqual(self.manager.status()["sources"], [self.source])
        self.assertEqual(self.service.config()["local_assets"], {})

    def test_offline_builder_produces_the_same_admitted_contract_without_executing_a_model(self):
        folder = self.root / "prepared-model"
        folder.mkdir()
        (folder / "model.safetensors").write_bytes(tensor_bytes())
        (folder / "config.json").write_bytes(b"{}")
        source = build_asset(folder, self.archive, algorithm_id="sentence_transformer", provenance=PROVENANCE,
                             source_id="prepared", title="Prepared synthetic model data", url="https://example.com/prepared.zip")
        job = self.install(source)
        self.assertEqual(job["state"], "completed", job)
        self.assertEqual(job["result"]["sha256"], source["content_sha256"])
        self.assertFalse(job["result"]["functional_evaluation"].get("passed"))

    def test_managed_model_waits_for_current_qualification_and_internal_budget_preserves_training_limits(self):
        self.assertEqual(self.install()["state"], "completed")
        saved = self.service.config()
        adapter = self.service.registry.get("sentence_transformer")
        asset = saved["local_assets"]["sentence_transformer"]
        calls = []
        def functional_fixture(adapter, action, payload, **kwargs):
            # This controlled return tests admission/budget wiring only. The
            # release builder separately runs the real publisher encoder.
            calls.append(kwargs)
            self.assertFalse(kwargs["cancelled"]())
            return {"status": "ok", "scores": [.8, .2]}
        with patch("getittaxed.intelligence.algorithms.optional.dependencies", return_value=[]), \
             patch.object(self.service.executor, "execute", side_effect=functional_fixture):
            self.assertFalse(adapter.availability(self.service.registry.parameters("sentence_transformer", saved))["available"])
            result = self.manager._evaluate_asset("sentence_transformer", asset)
            self.assertTrue(result["passed"])
            self.assertFalse(result["semantic_quality_established"])
            self.assertEqual(30000, result["qualification_budget_ms"])
            self.assertEqual(3, len(result["request_elapsed_ms"]))
            self.assertTrue(all(0 < call["timeout_ms"] <= 30000 for call in calls))
            self.assertTrue(all(call["config"]["_asset_qualification"] == asset["sha256"] for call in calls))
            current = self.service.config()
            self.assertEqual(saved["training_timeout_ms"], current["training_timeout_ms"])
            self.assertEqual(saved["max_runtime_ms"], current["max_runtime_ms"])
            self.assertTrue(adapter.availability(self.service.registry.parameters("sentence_transformer", current))["available"])
            untrusted = {**current, "_asset_qualification": asset["sha256"],
                "algorithm_parameters": {"sentence_transformer": {"_asset_qualification": asset["sha256"]}}}
            self.assertNotIn("_asset_qualification", self.service.registry.parameters("sentence_transformer", untrusted))
            parameters = self.service.registry.parameters("sentence_transformer", current)
            parameters["local_asset"]["functional_evaluation"]["asset_sha256"] = "0" * 64
            self.assertFalse(adapter.availability(parameters)["available"])
            calls.clear()
            assets = copy.deepcopy(current["local_assets"])
            assets["sentence_transformer"].pop("functional_evaluation")
            self.service.store.configure({"local_assets": assets})
            result = self.service.cognitive.dispatch("intelligence.alia.asset.evaluate", {"algorithm_id": "sentence_transformer"})
            self.assertTrue(result["passed"])
            self.assertEqual([saved["training_timeout_ms"]] * 3, [call["timeout_ms"] for call in calls])
            self.assertTrue(adapter.availability(self.service.registry.parameters("sentence_transformer", self.service.config()))["available"])

    def test_idle_warm_is_local_with_download_permission_off_and_obeys_current_privacy(self):
        self.assertEqual(self.install()["state"], "completed")
        self.settings["network_mode"] = "offline"
        self.policy.configure({"autonomous_provisioning": False})
        warmed, calls = [False], []
        def readiness(*args, **kwargs):
            return {"state": "warm" if warmed[0] else "cold", "warm": warmed[0], "observed_cold_ms": None}
        def execution(adapter, action, payload, **kwargs):
            calls.append(kwargs)
            self.assertFalse(kwargs["cancelled"]())
            warmed[0] = True
            return {"status": "ok", "scores": [.8, .2]}
        with patch("getittaxed.intelligence.algorithms.optional.dependencies", return_value=[]), \
             patch("getittaxed.intelligence.alia.provisioning.dependencies", return_value=[]), \
             patch.object(self.service.executor, "asset_readiness", side_effect=readiness), \
             patch.object(self.service.executor, "execute", side_effect=execution), \
             self.network(lambda request: self.fail("Local warming cannot perform a download.")):
            self.service.configure({"background_learning": False})
            self.assertEqual("deferred", self.automatic.tick(resources=AVAILABLE)["state"])
            self.assertFalse(calls)
            self.service.configure({"background_learning": True})
            outcome = self.automatic.tick(resources=AVAILABLE)
            self.assertEqual(("completed", "model_warm", 0), (outcome["state"], outcome["kind"], outcome["downloads_started"]))
            self.assertFalse(outcome["network_used"])
            self.assertEqual(3, len(calls))
            self.assertFalse(self.policy.get()["autonomous_provisioning"])
            self.assertEqual(0, self.automatic.tick(resources=AVAILABLE)["downloads_started"])
            self.assertEqual(3, len(calls))


if __name__ == "__main__":
    unittest.main()
