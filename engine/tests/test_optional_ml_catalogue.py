"""Release catalogue contracts use actual archive bytes; no network in tests."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("optional_catalogue_builder", ROOT / "scripts/build_optional_ml_catalogue.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
from build_ml_library_pack import write_pack
from getittaxed.intelligence.contracts import AlgorithmSpec
from getittaxed.intelligence.library_packs import file_digest, runtime_identity


class OptionalCatalogueTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = {"application_version": "0.5.0", "source_commit": "a" * 40,
                       "source_sha256": {"synthetic-source": "b" * 64}, "source_dirty": True, "source_hash_format": "utf8-lf"}
        self.runtime = runtime_identity()

    def sample(self):
        module = self.root / "synthetic_probe.py"
        module.write_text("VALUE = 42\n", encoding="utf-8")
        filename = f"GetItTaxed-optional-ml-{self.runtime['platform']}-{self.runtime['python']['abi']}-{'a' * 16}.gitml"
        archive = self.root / filename
        write_pack({module.name: module}, archive, distributions=[{"name": "synthetic-probe", "version": "1.0"}])
        checksum = file_digest(archive)
        pack = {"id": "synthetic-group-runtime", "filename": filename, "url": "https://example.test/release/" + filename,
                "sha256": checksum, "bytes": archive.stat().st_size, **self.runtime,
                "algorithms": ["one_class_svm"], "distributions": [{"name": "synthetic-probe", "version": "1.0"}],
                "verification": {"passed": True, "archive_sha256": checksum, "network_used": False,
                    "child_process_used": True, "parent_optional_modules_absent": True,
                    "population_unchanged_after_execution": True,
                    "algorithms": [{"id": "one_class_svm", "status": "ok", "scores": 80}]}}
        catalogue = {"schema": 1, "kind": builder.KIND, **self.source, "runtime": self.runtime,
                     "policy_sha256": "c" * 64, "packs": [pack], "unavailable": []}
        path = self.root / "native-catalogue.json"
        builder.write_json(path, catalogue)
        return path, catalogue, archive

    def test_exact_policies_and_registry_derived_groups(self):
        policy = builder.load_policy(builder.POLICY)
        groups = builder.registry_groups(policy)
        declared = next(group for group in groups if "lightgbm" in group["algorithms"])
        self.assertIn("scikit-learn==1.8.0", declared["requirements"])
        self.assertIn("lambdamart", declared["algorithms"])
        custom = SimpleNamespace(spec=AlgorithmSpec("custom", "retrieval", ("retrieval_ranking",), backend="optional"),
                                 requires=("custom_module",), needs_asset=False)
        changed = builder.registry_groups({"modules": {"custom_module": {"requirement": "custom-distribution==1.2.3", "default": True}}}, [custom])
        self.assertEqual(["custom"], changed[0]["algorithms"])
        self.assertEqual(["custom-distribution==1.2.3"], changed[0]["requirements"])
        for value in ("unbounded", "sample>=1", "sample==*", "sample @ https://example.test/source.tar.gz", "sample[build]==1.0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                builder.pinned_requirement(value)

    def test_source_hashes_bind_edits_with_portable_newlines(self):
        left, right = self.root / "left.py", self.root / "right.py"
        left.write_bytes(b"first\nsecond\n")
        right.write_bytes(b"first\r\nsecond\r\n")
        self.assertEqual(builder.source_text_digest(left), builder.source_text_digest(right))
        right.write_bytes(b"first\r\nchanged\r\n")
        self.assertNotEqual(builder.source_text_digest(left), builder.source_text_digest(right))

    def test_binary_resolver_uses_disposable_target_and_records_hashes(self):
        seen = []
        def resolver(args, **kwargs):
            seen.append((args, kwargs))
            report = Path(args[args.index("--report") + 1])
            builder.write_json(report, {"install": [{"metadata": {"name": "Synthetic", "version": "1.0"},
                "is_direct": False, "is_yanked": False, "download_info": {
                    "url": "https://files.pythonhosted.org/packages/synthetic-1.0-py3-none-any.whl",
                    "archive_info": {"hashes": {"sha256": "a" * 64}}}}]})
            return SimpleNamespace(returncode=0)
        with patch.object(builder.subprocess, "run", resolver):
            paths, receipt = builder.install_wheels(["synthetic==1.0"], [], self.root)
        self.assertEqual([self.root / "site-packages"], paths)
        self.assertEqual(0, receipt["source_builds"])
        self.assertEqual("a" * 64, receipt["wheels"][0]["sha256"])
        args, kwargs = seen[0]
        self.assertIn("--only-binary=:all:", args)
        self.assertIn("--ignore-installed", args)
        self.assertIn("--no-cache-dir", args)
        self.assertEqual("https://pypi.org/simple", args[args.index("--index-url") + 1])
        self.assertNotIn("PYTHONPATH", kwargs["env"])

    def test_source_distributions_and_unsupported_wheels_are_not_pack_candidates(self):
        def source_result(args, **kwargs):
            builder.write_json(Path(args[args.index("--report") + 1]), {"install": [{"metadata": {"name": "synthetic", "version": "1"},
                "download_info": {"url": "https://files.pythonhosted.org/synthetic.tar.gz", "archive_info": {"hashes": {"sha256": "a" * 64}}}}]})
            return SimpleNamespace(returncode=0)
        with patch.object(builder.subprocess, "run", source_result), self.assertRaisesRegex(ValueError, "binary wheel"):
            builder.install_wheels(["synthetic==1"], [], self.root)
        def unsupported(args, **kwargs):
            kwargs["stdout"].write("ERROR: No matching distribution found for synthetic==1\n")
            kwargs["stdout"].flush()
            return SimpleNamespace(returncode=1)
        with patch.object(builder.subprocess, "run", unsupported), self.assertRaises(builder.BinaryUnavailable):
            builder.install_wheels(["synthetic==1"], [], self.root)
        def disconnected(args, **kwargs):
            kwargs["stdout"].write("WARNING: Retrying after connection broken by SSLError\nERROR: No matching distribution found for synthetic==1\n")
            kwargs["stdout"].flush()
            return SimpleNamespace(returncode=1)
        with patch.object(builder.subprocess, "run", disconnected), self.assertRaisesRegex(RuntimeError, "reached reliably"):
            builder.install_wheels(["synthetic==1"], [], self.root)

    def test_merge_requires_exact_archive_source_runtime_and_execution_receipt(self):
        path, catalogue, archive = self.sample()
        merged = builder.merge_catalogues([path], self.root / "ML-Catalogue.json", expected_source=self.source)
        self.assertEqual(1, len(merged["packs"]))
        self.assertEqual([self.runtime], merged["runtimes"])
        for mutation in ("source", "checksum", "abi", "not_executed", "wrong_algorithm", "duplicate_runtime"):
            with self.subTest(mutation=mutation):
                changed = copy.deepcopy(catalogue)
                if mutation == "source":
                    changed["source_commit"] = "d" * 40
                elif mutation == "checksum":
                    changed["packs"][0]["sha256"] = "e" * 64
                elif mutation == "abi":
                    changed["packs"][0]["python"]["minor"] += 1
                elif mutation == "not_executed":
                    changed["packs"][0]["verification"]["passed"] = False
                elif mutation == "wrong_algorithm":
                    changed["packs"][0]["verification"]["algorithms"][0]["id"] = "a-different-algorithm"
                builder.write_json(path, changed)
                with self.assertRaises(ValueError):
                    builder.merge_catalogues([path, path] if mutation == "duplicate_runtime" else [path], self.root / "rejected.json", expected_source=self.source)
        builder.write_json(path, catalogue)
        archive.write_bytes(archive.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "archive"):
            builder.merge_catalogues([path], self.root / "rejected.json", expected_source=self.source)

    def test_pip_resolution_absent_binary_diagnostic_preserves_failure_boundaries(self):
        # Observed in the native win-x86, win-arm64 and linux-arm64 CI jobs:
        # identical requirement/constraint pins can produce ResolutionImpossible
        # instead of pip's older "No matching distribution found" wording.
        missing = ("ERROR: Cannot install hdbscan==0.8.44 because these package versions have conflicting dependencies.\n"
                   "The user requested hdbscan==0.8.44\nThe user requested (constraint) hdbscan==0.8.44\n"
                   "Additionally, some packages in these conflicts have no matching distributions available for your environment:\n"
                   "    hdbscan\nERROR: ResolutionImpossible\n")
        def resolver(message):
            def execute(args, **kwargs):
                kwargs["stdout"].write(message)
                kwargs["stdout"].flush()
                return SimpleNamespace(returncode=1)
            return execute
        with patch.object(builder.subprocess, "run", resolver(missing)), self.assertRaises(builder.BinaryUnavailable):
            builder.install_wheels(["hdbscan==0.8.44"], ["hdbscan==0.8.44"], self.root)
        with patch.object(builder.subprocess, "run", resolver("WARNING: Retrying after SSLError\n" + missing)), \
             self.assertRaisesRegex(RuntimeError, "reached reliably"):
            builder.install_wheels(["hdbscan==0.8.44"], ["hdbscan==0.8.44"], self.root)
        conflict = "ERROR: Cannot install package-a and package-b because these versions have conflicting dependencies.\nERROR: ResolutionImpossible\n"
        with patch.object(builder.subprocess, "run", resolver(conflict)), self.assertRaisesRegex(RuntimeError, "installation failed"):
            builder.install_wheels(["package-a==1.0"], ["package-b==2.0"], self.root)

    def test_build_failure_removes_archive_and_never_advertises_download_url(self):
        def synthetic_pack(roots, path, requirements):
            path.write_bytes(b"not a published pack")
            return {"sha256": file_digest(path), "bytes": 20, "distributions": []}
        group = {"id": "a" * 16, "library_names": ["lightgbm", "sklearn"], "algorithms": ["lightgbm", "lambdamart"],
                 "capabilities": ["retrieval_ranking"], "requirements": ["lightgbm==4.7.0", "scikit-learn==1.8.0"],
                 "policy_complete": True, "default": True, "needs_model_asset": False}
        with patch.object(builder, "source_identity", return_value=self.source), patch.object(builder, "registry_groups", return_value=[group]), \
             patch.object(builder, "install_wheels", return_value=([self.root], {"mode": "synthetic"})), \
             patch.object(builder, "build_pack", synthetic_pack), \
             patch.object(builder, "smoke_in_clean_python", side_effect=ValueError("Injected incompatible native library")):
            path, result = builder.build_catalogue(self.root / "output", "https://example.test/release")
        self.assertTrue(path.is_file())
        self.assertEqual([], result["packs"])
        self.assertEqual("failed", result["unavailable"][0]["status"])
        self.assertNotIn("url", result["unavailable"][0])
        self.assertEqual([], list(path.parent.glob("*.gitml")))
        with self.assertRaisesRegex(ValueError, "failed"):
            builder.merge_catalogues([path], self.root / "rejected.json", expected_source=self.source)


if __name__ == "__main__":
    unittest.main()
