"""Installer diagnostics retain source failures and reject unbound artifacts."""
import copy
import hashlib
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts.download_diagnostic_artifact import download
from scripts.verify_universal_diagnostic_source import (ASSEMBLIES, MAC_BUILD_STEP, artifact_proof, population,
                                                      validate_reassembled_artifact, validate_source)


class UniversalDiagnosticSourceTests(unittest.TestCase):
    def setUp(self):
        self.arguments = {"repository": "owner/repository", "run_id": 123,
                          "source_sha": "a" * 40, "diagnostic_sha": "b" * 40}
        self.run = {"id": 123, "head_sha": "a" * 40, "repository": {"full_name": "owner/repository"},
                    "head_repository": {"full_name": "owner/repository"}, "path": ".github/workflows/build.yml",
                    "event": "push", "status": "completed", "conclusion": "failure"}
        self.jobs = [{"id": i, "run_id": 123, "head_sha": "a" * 40, "name": name,
                      "status": "completed", "conclusion": "success"} for i, name in enumerate(ASSEMBLIES, 1)]
        self.artifacts = [{"id": i, "name": name, "expired": False, "size_in_bytes": 789,
                           "digest": "sha256:" + str(i) * 64, "workflow_run": {"id": 123, "head_sha": "a" * 40}}
                          for i, name in enumerate(ASSEMBLIES.values(), 1)]

    def check(self, run=None, jobs=None, artifacts=None):
        return validate_source(self.run if run is None else run, self.jobs if jobs is None else jobs,
                               self.artifacts if artifacts is None else artifacts, **self.arguments)

    def test_exact_assemblies_allow_diagnostics_without_reclassifying_failed_source(self):
        receipt = self.check()
        self.assertTrue(receipt["diagnostic_only"])
        self.assertFalse(receipt["release_authorized"])
        self.assertFalse(receipt["source_gates_reclassified"])
        self.assertEqual(receipt["source_run_conclusion"], "failure")
        self.assertEqual(receipt["source_sha"], "a" * 40)
        self.assertEqual(receipt["diagnostic_sha"], "b" * 40)
        self.assertEqual(len(receipt["artifacts"]), 3)

    def test_changed_run_fork_source_workflow_or_unfinished_population_is_rejected(self):
        for field, value in (("id", 124), ("head_sha", "c" * 40), ("head_repository", {"full_name": "fork/repository"}),
                             ("repository", {"full_name": "other/repository"}), ("path", ".github/workflows/other.yml"),
                             ("event", "pull_request"), ("status", "in_progress"), ("conclusion", "cancelled")):
            run = {**self.run, field: value}
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.check(run=run)

    def test_skipped_failed_duplicate_or_different_assembly_cannot_authorize_installation(self):
        for changes in ({"conclusion": "failure"}, {"conclusion": "skipped"}, {"status": "in_progress"},
                        {"run_id": 124}, {"head_sha": "c" * 40}):
            jobs = copy.deepcopy(self.jobs)
            jobs[0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.check(jobs=jobs)
        for jobs in (self.jobs[1:], [*self.jobs, self.jobs[0]]):
            with self.assertRaises(ValueError): self.check(jobs=jobs)

    def test_artifact_origin_expiry_digest_and_uniqueness_are_mandatory(self):
        for changes in ({"expired": True}, {"digest": ""}, {"digest": "sha256:" + "x" * 64},
                        {"size_in_bytes": 0}, {"workflow_run": {"id": 124, "head_sha": "a" * 40}},
                        {"workflow_run": {"id": 123, "head_sha": "c" * 40}}):
            artifacts = copy.deepcopy(self.artifacts)
            artifacts[0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.check(artifacts=artifacts)
        for artifacts in (self.artifacts[1:], [*self.artifacts, self.artifacts[0]]):
            with self.assertRaises(ValueError): self.check(artifacts=artifacts)

    def test_paginated_metadata_cannot_silently_drop_or_repeat_records(self):
        responses = [{"total_count": 2, "jobs": [{"id": 1}]}, {"total_count": 2, "jobs": [{"id": 2}]}]
        with patch("scripts.verify_universal_diagnostic_source.api", side_effect=responses) as fetch:
            self.assertEqual(population("bound/jobs?filter=latest", "jobs"), [{"id": 1}, {"id": 2}])
        self.assertEqual(fetch.call_args_list[1].args[0], "bound/jobs?filter=latest&per_page=100&page=2")
        for second in ({"total_count": 2, "jobs": []}, {"total_count": 2, "jobs": [{"id": 1}]},
                       {"total_count": 3, "jobs": [{"id": 2}]}):
            with patch("scripts.verify_universal_diagnostic_source.api", side_effect=[responses[0], second]):
                with self.assertRaises(ValueError): population("bound/jobs", "jobs")

    def mac_native_inputs(self):
        jobs, artifacts = copy.deepcopy(self.jobs), copy.deepcopy(self.artifacts)
        for index, arch in enumerate(("x64", "arm64"), 4):
            jobs.append({"id": index, "run_id": 123, "head_sha": "a" * 40, "name": "Native desktop (osx-" + arch + ")",
                         "status": "completed", "conclusion": "failure" if arch == "arm64" else "success",
                         "steps": [{"name": MAC_BUILD_STEP, "status": "completed", "conclusion": "success"}]})
            for name in ("GetItTaxed-osx-" + arch, "POSIX-validation-evidence-osx-" + arch):
                artifacts.append({**copy.deepcopy(self.artifacts[0]), "id": len(artifacts) + 1, "name": name})
        return jobs, artifacts

    def test_reassembly_reuses_exact_native_payloads_and_existing_receipts_without_erasing_other_failures(self):
        jobs, artifacts = self.mac_native_inputs()
        result = validate_source(self.run, jobs, artifacts, **self.arguments, macos_reassembly=True)
        self.assertEqual(len(result["artifacts"]), 7)
        self.assertEqual(len(result["native_payload_build_jobs"]), 2)
        self.assertEqual(result["native_payload_build_jobs"][1]["job_conclusion"], "failure")
        self.assertEqual(result["native_payload_build_jobs"][1]["step_conclusion"], "success")
        self.assertFalse(result["source_gates_reclassified"])
        for variant in ("missing_job", "failed_native_step", "duplicate_step", "missing_receipt", "changed_artifact_origin"):
            changed_jobs, changed_artifacts = copy.deepcopy(jobs), copy.deepcopy(artifacts)
            if variant == "missing_job": changed_jobs.pop()
            if variant == "failed_native_step": changed_jobs[-1]["steps"][0]["conclusion"] = "failure"
            if variant == "duplicate_step": changed_jobs[-1]["steps"].append(changed_jobs[-1]["steps"][0])
            if variant == "missing_receipt": changed_artifacts.pop()
            if variant == "changed_artifact_origin": changed_artifacts[-1]["workflow_run"]["head_sha"] = "c" * 40
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                validate_source(self.run, changed_jobs, changed_artifacts, **self.arguments, macos_reassembly=True)

    def test_corrected_wrapper_consumers_bind_to_exact_upload_id_digest_and_current_run(self):
        artifact = {**copy.deepcopy(self.artifacts[0]), "id": 88, "name": "Corrected-macOS-universal-diagnostic",
                    "digest": "sha256:" + "e" * 64, "workflow_run": {"id": 456, "head_sha": "b" * 40}}
        arguments = {"artifact_id": 88, "upload_digest": "e" * 64, "run_id": 456, "source_sha": "b" * 40}
        admitted = validate_reassembled_artifact(artifact, **arguments)
        self.assertEqual(artifact_proof(admitted), {"id": 88, "bytes": 789, "sha256": "e" * 64})
        for changes in ({"id": 89}, {"digest": "sha256:" + "f" * 64}, {"expired": True},
                        {"name": "Other-diagnostic"}, {"workflow_run": {"id": 123, "head_sha": "a" * 40}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_reassembled_artifact({**artifact, **changes}, **arguments)


class DiagnosticArtifactByteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def fixture(self, name="universal-build.json"):
        archive = self.root / "admitted.zip"
        with zipfile.ZipFile(archive, "w") as target:
            target.writestr(name, b"synthetic committed asset")
        content = archive.read_bytes()
        return archive, {"id": 887, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}

    def actual_pipe(self, archive, *, hang=False):
        original = subprocess.Popen
        def execute(command, **options):
            self.assertEqual(command, ["gh", "api", "-H", "X-GitHub-Api-Version: 2022-11-28",
                                       "repos/owner/repository/actions/artifacts/887/zip"])
            code = "import time;time.sleep(30)" if hang else "import pathlib,sys;sys.stdout.buffer.write(pathlib.Path(sys.argv[1]).read_bytes())"
            return original([sys.executable, "-c", code, str(archive)], **options)
        return patch("scripts.download_diagnostic_artifact.subprocess.Popen", side_effect=execute)

    def test_exact_artifact_id_and_actual_zip_bytes_are_bound_before_extraction(self):
        archive, proof = self.fixture()
        destination = self.root / "tested"
        with self.actual_pipe(archive):
            result = download("owner/repository", proof, destination)
        self.assertEqual(result["artifact_id"], 887)
        self.assertEqual(result["archive_sha256"], proof["sha256"])
        self.assertTrue(result["exact_admitted_digest_verified_before_extraction"])
        self.assertEqual((destination / "universal-build.json").read_bytes(), b"synthetic committed asset")
        with self.assertRaisesRegex(ValueError, "existing"):
            download("owner/repository", proof, destination)
        self.assertEqual((destination / "universal-build.json").read_bytes(), b"synthetic committed asset")

    def test_wrong_hash_or_length_cannot_extract_or_execute_any_asset(self):
        archive, proof = self.fixture()
        for change in ({"sha256": "0" * 64}, {"bytes": proof["bytes"] - 1}, {"bytes": proof["bytes"] + 1}):
            with self.subTest(change=change), self.actual_pipe(archive):
                with self.assertRaises(ValueError):
                    download("owner/repository", {**proof, **change}, self.root / "refused")
            self.assertFalse((self.root / "refused").exists())
            self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["admitted.zip"])

    def test_matching_archive_digest_does_not_authorize_path_traversal(self):
        archive, proof = self.fixture("../escape")
        with self.actual_pipe(archive), self.assertRaisesRegex(ValueError, "unsafe"):
            download("owner/repository", proof, self.root / "refused")
        self.assertFalse((self.root / "refused").exists())
        self.assertFalse((self.root / "escape").exists())

    def test_stalled_subprocess_is_terminated_at_the_download_deadline(self):
        archive, proof = self.fixture()
        with self.actual_pipe(archive, hang=True), self.assertRaises(TimeoutError):
            download("owner/repository", proof, self.root / "refused", timeout=0.15)
        self.assertFalse((self.root / "refused").exists())

    def selected_fixture(self, extra="installed-demo/reports/run-manifest.json", *, mode=None):
        archive = self.root / "admitted.zip"
        with zipfile.ZipFile(archive, "w") as target:
            target.writestr("posix-build.json", b"the exact original receipt")
            item = zipfile.ZipInfo(extra)
            item.external_attr = (mode if mode is not None else stat.S_IFREG | 0o600) << 16
            target.writestr(item, b"unselected retained evidence")
        content = archive.read_bytes()
        return archive, {"id": 887, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}

    def test_selected_original_receipt_keeps_exact_bytes_and_validates_unselected_nested_population(self):
        archive, proof = self.selected_fixture()
        destination = self.root / "receipt-only"
        with self.actual_pipe(archive):
            result = download("owner/repository", proof, destination, member="posix-build.json")
        self.assertEqual(result["regular_assets"], 1)
        self.assertEqual(result["selected_existing_member"], "posix-build.json")
        self.assertEqual([path.name for path in destination.iterdir()], ["posix-build.json"])
        self.assertEqual((destination / "posix-build.json").read_bytes(), b"the exact original receipt")
        # Selection is exact and optional; it does not broaden flat extraction.
        for member in (None, "POSIX-build.json", "missing.json"):
            with self.subTest(member=member), self.actual_pipe(archive), self.assertRaises(ValueError):
                download("owner/repository", proof, self.root / "refused", member=member)
            self.assertFalse((self.root / "refused").exists())

    def test_unselected_traversal_links_duplicates_and_file_parent_collisions_still_fail(self):
        cases = [("../escape", None), ("nested/../escape", None), ("nested/link", stat.S_IFLNK | 0o777),
                 ("POSIX-build.json", None), ("posix-build.json/nested", None), (".", None)]
        for name, mode in cases:
            archive, proof = self.selected_fixture(name, mode=mode)
            with self.subTest(name=name), self.actual_pipe(archive), self.assertRaises(ValueError):
                download("owner/repository", proof, self.root / "refused", member="posix-build.json")
            self.assertFalse((self.root / "refused").exists())


if __name__ == "__main__":
    unittest.main()
