"""Release model/CPU-wheel contracts; generated format fixtures, no inference claim."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
import venv
from unittest.mock import patch

from engine.tests.test_optional_ml_catalogue import builder
from build_ml_library_pack import build_pack, selected_files, write_pack
import optional_ml_models as models
from getittaxed.intelligence.library_packs import file_digest, runtime_identity


class ModelCatalogueTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = {"application_version": "0.6.0", "source_commit": "a" * 40, "source_dirty": True,
                       "source_sha256": {"synthetic-contract-fixture": "b" * 64}, "source_hash_format": "utf8-lf"}
        self.cache = self.root / "cache"
        folder = self.cache / "format-fixture"
        folder.mkdir(parents=True)
        # A harmless zero tensor header, used only to test archive admission.
        header = json.dumps({"x": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}).encode()
        files = {"model.safetensors": len(header).to_bytes(8, "little") + header + b"\0" * 4,
                 "config.json": b"{}", "LICENSE": b"Synthetic test file; no pretrained model."}
        records = {}
        for name, value in files.items():
            (folder / name).write_bytes(value)
            records[name] = {"sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value), "url": "https://example.test/" + name}
        self.model = {"id": "format-fixture", "title": "Generated format fixture", "algorithm_id": "sentence_transformer",
            "repository": "synthetic/format-fixture", "revision": "d" * 40,
            "provenance": {"source": "https://example.test/model", "licence": "Synthetic test fixture"}, "files": records}
        self.policy = self.root / "model-policy.json"
        builder.write_json(self.policy, {"schema": 1, "kind": "get-it-taxed-model-asset-policy", "models": [self.model]})

    def portable(self):
        return models.build_model_catalogue(self.root / "portable", "https://example.test/release", source=self.source,
            library_policy_sha256="c" * 64, model_policy_path=self.policy, cache=self.cache)

    def native(self):
        runtime = runtime_identity()
        folder = self.root / "native"
        folder.mkdir()
        module = folder / "format_probe.py"
        module.write_text("VALUE = 42\n", encoding="utf-8")
        filename = f"GetItTaxed-optional-ml-{runtime['platform']}-{runtime['python']['abi']}-{'a' * 16}.gitml"
        archive = folder / filename
        write_pack({module.name: module}, archive, distributions=[])
        checksum = file_digest(archive)
        pack = {"id": "synthetic-native", "filename": filename, "url": "https://example.test/release/" + filename,
            "sha256": checksum, "bytes": archive.stat().st_size, **runtime, "algorithms": ["one_class_svm"], "distributions": [],
            "verification": {"passed": True, "archive_sha256": checksum, "network_used": False,
                "child_process_used": True, "parent_optional_modules_absent": True, "population_unchanged_after_execution": True,
                "algorithms": [{"id": "one_class_svm", "status": "ok", "scores": 2}]}}
        catalogue = {"schema": 1, "kind": builder.KIND, **self.source, "runtime": runtime,
            "policy_sha256": "c" * 64, "model_policy_sha256": models.policy_digest(self.policy), "packs": [pack], "unavailable": []}
        path = folder / "native.json"
        builder.write_json(path, catalogue)
        return path, catalogue

    def test_portable_stage_checks_the_complete_publisher_population_and_strict_release_merge(self):
        path, portable = self.portable()
        self.assertEqual("model_asset", portable["packs"][0]["kind"])
        self.assertFalse(portable["packs"][0]["verification"]["semantic_quality_verified"])
        self.assertEqual("requires_native_library_and_worker_check", portable["packs"][0]["verification"]["functional_status"])
        native, _ = self.native()
        merged = builder.merge_catalogues([native, path], self.root / "ML-Catalogue.json", expected_source=self.source,
                                          model_policy_path=self.policy, require_models=True)
        self.assertEqual(2, len(merged["packs"]))
        self.assertEqual(1, len(merged["runtimes"]))
        for paths in ([native], [path], [native, path, path]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                builder.merge_catalogues(paths, self.root / "rejected.json", expected_source=self.source,
                                         model_policy_path=self.policy, require_models=True)

    def test_changed_source_policy_archive_and_claimed_quality_cannot_be_merged(self):
        path, portable = self.portable()
        native, _ = self.native()
        for mutation in ("commit", "policy", "content", "algorithm", "quality", "file_count"):
            changed = copy.deepcopy(portable)
            if mutation == "commit":
                changed["source_commit"] = "e" * 40
            elif mutation == "policy":
                changed["model_policy_sha256"] = "e" * 64
            elif mutation == "content":
                changed["packs"][0]["content_sha256"] = "e" * 64
            elif mutation == "algorithm":
                changed["packs"][0]["algorithms"] = ["cross_encoder"]
            elif mutation == "quality":
                changed["packs"][0]["verification"]["semantic_quality_verified"] = True
            else:
                changed["packs"][0]["file_count"] += 1
            builder.write_json(path, changed)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                builder.merge_catalogues([native, path], self.root / "rejected.json", expected_source=self.source,
                                         model_policy_path=self.policy)
        builder.write_json(path, portable)
        archive = path.parent / portable["packs"][0]["filename"]
        archive.write_bytes(archive.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "archive bytes"):
            models.read_model_catalogue(path, policy_path=self.policy)

    def test_neural_library_cannot_advertise_support_without_an_executed_model_receipt(self):
        native, catalogue = self.native()
        pack = catalogue["packs"][0]
        pack["algorithms"] = ["sentence_transformer"]
        pack["verification"]["algorithms"][0]["id"] = "sentence_transformer"
        builder.write_json(native, catalogue)
        with self.assertRaisesRegex(ValueError, "executed publisher model"):
            builder.merge_catalogues([native], self.root / "rejected.json", expected_source=self.source, model_policy_path=self.policy)

    def test_publisher_download_is_bounded_and_hash_mismatches_leave_no_partial_file(self):
        target = self.root / "download"
        commitment = {"bytes": 4, "sha256": hashlib.sha256(b"safe").hexdigest()}
        for value in (b"safee", b"bad!", b"saf"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                models.copy_committed(io.BytesIO(value), target, commitment)
            self.assertFalse(target.exists())
        models.copy_committed(io.BytesIO(b"safe"), target, commitment)
        self.assertEqual(b"safe", target.read_bytes())

    def test_offline_cache_is_still_checked_and_no_failed_archive_is_published(self):
        (self.cache / self.model["id"] / "config.json").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "pinned"):
            self.portable()
        self.assertEqual([], list((self.root / "portable").glob("*.gitmodel")))
        self.assertFalse((self.root / "portable" / "optional-ml-catalogue-model-assets.json").exists())

    def test_official_cpu_wheel_is_the_only_direct_binary_dependency_and_gpu_closures_fail(self):
        policy = builder.load_policy(builder.POLICY)
        wheel = policy["cpu_wheels"]["linux-x64/cp312"]
        calls = []
        def resolver(extra=None, checksum=None):
            def execute(args, **kwargs):
                calls.append(args)
                rows = [{"metadata": {"name": "torch", "version": wheel["requirement"].split("==")[1]},
                    "is_direct": True, "is_yanked": False, "download_info": {"url": wheel["url"],
                        "archive_info": {"hashes": {"sha256": checksum or wheel["sha256"]}}}}]
                if extra:
                    rows.append({"metadata": {"name": extra, "version": "1.0"}, "is_direct": False,
                        "download_info": {"url": "https://files.pythonhosted.org/extra.whl", "archive_info": {"hashes": {"sha256": "f" * 64}}}})
                builder.write_json(Path(args[args.index("--report") + 1]), {"install": rows})
                return SimpleNamespace(returncode=0)
            return execute
        with patch.object(builder.subprocess, "run", resolver()):
            _, receipt = builder.install_wheels([wheel["requirement"]], [wheel["requirement"]], self.root, cpu_wheel=wheel)
        self.assertEqual(wheel["sha256"], receipt["wheels"][0]["sha256"])
        self.assertIn("torch @ " + wheel["url"] + "#sha256=" + wheel["sha256"], calls[0])
        self.assertNotIn("--extra-index-url", calls[0])
        for action in (resolver(checksum="0" * 64), resolver(extra="nvidia-cublas-cu13"), resolver(extra="triton")):
            with patch.object(builder.subprocess, "run", action), self.assertRaises(ValueError):
                builder.install_wheels([wheel["requirement"]], [], self.root, cpu_wheel=wheel)

    def test_model_policy_requires_safe_weights_immutable_revision_and_licence(self):
        policy = json.loads(self.policy.read_text())
        for change in ("revision", "pickle", "licence", "duplicates", "url"):
            value = copy.deepcopy(policy)
            model = value["models"][0]
            if change == "revision":
                model["revision"] = "main"
            elif change == "pickle":
                model["files"]["model.bin"] = model["files"].pop("model.safetensors")
            elif change == "licence":
                del model["files"]["LICENSE"]
            elif change == "duplicates":
                value["models"].append(copy.deepcopy(model))
            else:
                model["files"]["config.json"]["url"] = "https://user:secret@example.test/config.json"
            builder.write_json(self.policy, value)
            with self.subTest(change=change), self.assertRaises(ValueError):
                models.load_model_policy(self.policy)

    def test_only_known_setuptools_script_templates_are_omitted_and_native_guards_remain(self):
        root = self.root / "site-packages"
        metadata = root / "setuptools-1.0.dist-info"
        metadata.mkdir(parents=True)
        package = root / "setuptools"
        package.mkdir()
        (metadata / "METADATA").write_text("Metadata-Version: 2.4\nName: setuptools\nVersion: 1.0\n")
        names = ["setuptools/" + kind + suffix + ".exe" for kind in ("cli", "gui") for suffix in ("", "-32", "-64", "-arm64")]
        for name in names:
            (root / name).write_bytes(b"MZ" + b"\0" * 62)
        runtime = "setuptools/runtime.exe"
        (root / runtime).write_bytes(b"MZ" + b"\0" * 62)
        listed = [*names, runtime, "setuptools-1.0.dist-info/METADATA", "setuptools-1.0.dist-info/RECORD"]
        (metadata / "RECORD").write_text("".join(name + ",,\n" for name in listed))
        files, _, omitted = selected_files([root], ["setuptools==1.0"])
        self.assertEqual(set(names), {row["file"] for row in omitted})
        self.assertEqual({"nonruntime_setuptools_script_launcher"}, {row["reason"] for row in omitted})
        self.assertIn(runtime, files)
        with self.assertRaisesRegex(ValueError, "PE"):
            build_pack([root], self.root / "rejected.gitml", ["setuptools==1.0"])

    def test_native_verification_entry_point_needs_no_parent_optional_or_workbook_modules(self):
        environment = self.root / "clean-python"
        venv.EnvBuilder(with_pip=False).create(environment)
        interpreter = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        result = subprocess.run([str(interpreter), "-I", str(builder.ROOT / "scripts/build_optional_ml_catalogue.py"), "--help"],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("--model-catalogue", result.stdout)


if __name__ == "__main__":
    unittest.main()
