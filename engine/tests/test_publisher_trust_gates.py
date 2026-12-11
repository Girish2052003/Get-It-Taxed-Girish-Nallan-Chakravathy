"""Reject incomplete synthetic receipts; these tests do not execute native clients."""
import copy
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
trust = importlib.import_module("release_trust")
migration = importlib.import_module("verify_publisher_migration")
collector = importlib.import_module("collect_upgrade_evidence")
stamping = importlib.import_module("stamp_acceptance_version")
from engine.tests.test_published_upgrade_gate import receipt


def migration_receipt(platform="linux-arm64"):
    value = receipt(platform, "0.6.0", "0.6.1", wow64=platform == "win-x86")
    original = {**copy.deepcopy(value["stages"][0]), "version": "0.5.0"}
    value["stages"][0]["stage"] = "installer_handoff"
    value["stages"].insert(0, original)
    value.update(schema=2, from_version="0.5.0", installed_version="0.6.0", acceptance_only=True,
                 installer_handoff_performed=True)
    value["verified"].pop("original_recovery_component")
    value["verified"].update({name: True for name in migration.MIGRATION_CHECKS})
    root = Path(__file__).resolve().parents[2]
    value["trust_handoff"] = {"old_public_key_sha256": migration.key_digest((root / "packaging/release-public-key-v1.txt").read_text()),
        "new_public_key_sha256": migration.key_digest((root / "engine/getittaxed/release-public-key.txt").read_text()),
        "production_update_sha256": "3" * 64, "production_portable_sha256": "4" * 64, "installer_sha256": "5" * 64,
        "old_key_rejection": {"signature_rejected": True, "staged": False}}
    return value


class PublisherTrustGateTests(unittest.TestCase):
    def setUp(self):
        # A local rejection-test fixture, never a public-release provenance
        # claim. Production policy still requires authentic registry records.
        synthetic = {platform: {"asset": f"GetItTaxed-0.5.0-{'Windows' if platform.startswith('win-') else 'Linux'}-{platform.split('-')[1]}.zip",
                                "sha256": "f" * 64}
                     for platform in ("win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64")}
        context = patch.dict(trust.PUBLISHED_CLIENTS, {"0.5.0": synthetic})
        context.start(); self.addCleanup(context.stop)

    def test_policy_retains_every_v1_gate_and_every_actual_final_v1_client(self):
        ordinary = trust.upgrade_matrix("0.6.0")["include"]
        baseline = trust.previous_client_matrix("0.5.0")["include"]
        self.assertEqual({item["case"] for item in ordinary}, {item["case"] for item in baseline})
        self.assertEqual(len(ordinary), 11)
        self.assertTrue(all(item["to_version"] == "0.5.0" and item["public_key"].endswith("-v1.txt") for item in ordinary))
        handoffs = trust.migration_matrix("0.6.0")["include"]
        self.assertEqual(len(handoffs), 5)
        self.assertEqual({item["platform"] for item in handoffs}, {"win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64"})
        self.assertTrue(all(item["from_version"] == "0.5.0" and item["acceptance_version"] == "0.6.1" for item in handoffs))
        self.assertEqual(trust.active_feed_path("0.5.0").name, "stable.json")
        self.assertEqual(trust.active_feed_path("0.6.0").name, "stable-v2.json")
        with patch.dict(trust.PUBLISHED_CLIENTS, {"0.5.0": {}}), self.assertRaisesRegex(ValueError, "every actually published"):
            trust.migration_matrix("0.6.0")

    def test_receipt_requires_real_ordered_handoff_and_rejects_same_version_substitute(self):
        value = migration_receipt()
        migration.validate_migration_result(value, "linux-arm64", "0.6.0")
        for index in range(len(value["stages"])):
            broken = copy.deepcopy(value)
            broken["stages"][index]["version"] = "0.6.0" if index != 1 else "0.5.0"
            if broken["stages"] == value["stages"]:
                continue
            with self.subTest(stage=index), self.assertRaisesRegex(ValueError, "ordered"):
                migration.validate_migration_result(broken, "linux-arm64", "0.6.0")
        for name in migration.MIGRATION_CHECKS:
            broken = copy.deepcopy(value); broken["verified"][name] = False
            with self.subTest(check=name), self.assertRaisesRegex(ValueError, "required trust"):
                migration.validate_migration_result(broken, "linux-arm64", "0.6.0")
        broken = copy.deepcopy(value)
        broken["trust_handoff"]["new_public_key_sha256"] = broken["trust_handoff"]["old_public_key_sha256"]
        with self.assertRaisesRegex(ValueError, "incomplete key"):
            migration.validate_migration_result(broken, "linux-arm64", "0.6.0")

    def test_migration_retains_independent_ordinary_native_and_preservation_checks(self):
        value = migration_receipt("win-x86")
        migration.validate_migration_result(value, "win-x86", "0.6.0", allow_wow64=True)
        with self.assertRaises(RuntimeError):
            migration.validate_migration_result(value, "win-x86", "0.6.0")
        value["verified"]["protected_credential"] = False
        with self.assertRaisesRegex(ValueError, "required preservation"):
            migration.validate_migration_result(value, "win-x86", "0.6.0", allow_wow64=True)

    def test_unrecorded_old_windows_installer_is_refused_before_any_execution(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            foreign = root / "untrusted-setup.exe"; foreign.write_bytes(b"not a recorded published installer")
            handoff = object.__new__(migration.InstallerHandoff)
            handoff.old_installer = foreign
            with patch.object(handoff, "windows_setup") as execute:
                with self.assertRaisesRegex(ValueError, "was not executed"):
                    handoff.prepare(root / "old.zip", root / "installation", "win-x64", "0.5.0", None)
                execute.assert_not_called()

    def fixture(self, directory):
        def package(version, platform):
            path = directory / collector.update_asset(version, platform)
            path.write_bytes(("synthetic receipt-validation fixture " + version + platform).encode())
            return hashlib.sha256(path.read_bytes()).hexdigest()
        for item in trust.upgrade_matrix("0.6.0")["include"]:
            previous, platform = item["from_version"], item["platform"]
            if previous in {"0.1.0", "0.2.0"}:
                value = {"passed": True, "from_version": previous, "to_version": "0.5.0",
                         "checks": ["synthetic retained gate"] * 6,
                         "verified": {name: True for name in collector.LEARNING_CHECKS}}
            else:
                value = receipt(platform, previous, "0.5.0", wow64=platform == "win-x86")
            value.update(old_portable_sha256=item["sha256"], update_sha256=package("0.5.0", platform))
            (directory / ("upgrade-from-" + item["case"] + ".json")).write_text(json.dumps(value))
        for item in trust.migration_matrix("0.6.0")["include"]:
            platform = item["platform"]
            value = migration_receipt(platform)
            value.update(old_portable_sha256=item["sha256"], update_sha256=package("0.6.1", platform))
            value["trust_handoff"]["production_update_sha256"] = package("0.6.0", platform)
            (directory / ("publisher-migration-" + platform + ".json")).write_text(json.dumps(value))

    def test_release_collection_requires_both_trust_chains_and_exact_update_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); self.fixture(root)
            result = collector.collect(root, "0.6.0")
            self.assertEqual(result["expected_client_count"], 11)
            self.assertEqual(result["expected_migration_count"], 5)
            for name in ("upgrade-from-0.1.0-win-x64.json", "publisher-migration-linux-arm64.json"):
                path = root / name; original = path.read_bytes(); path.unlink()
                with self.subTest(missing=name), self.assertRaises(ValueError):
                    collector.collect(root, "0.6.0")
                path.write_bytes(original)
            (root / collector.update_asset("0.6.1", "linux-arm64")).write_bytes(b"changed acceptance payload")
            with self.assertRaisesRegex(ValueError, "different production or acceptance"):
                collector.collect(root, "0.6.0")

    def test_acceptance_stamp_only_changes_declared_identity_and_requires_clean_exact_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            contents = {
                "engine/getittaxed/__init__.py": '__version__ = "0.6.0"\n',
                "desktop/GetItTaxed.Desktop/GetItTaxed.Desktop.csproj": '<Project><Version>0.6.0</Version></Project>\n',
                "desktop/GetItTaxed.CrossPlatform/GetItTaxed.CrossPlatform.csproj": '<Project><Version>0.6.0</Version></Project>\n',
                "packaging/installer.iss": '#define AppVersion "0.6.0"\n',
            }
            for name, body in contents.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(body)
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.name=Acceptance test", "-c", "user.email=test@example.invalid", "commit", "-qm", "Synthetic candidate"], cwd=root, check=True)
            commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            result = stamping.stamp(root, commit, "0.6.0", "0.6.1", root / "receipt.json")
            self.assertFalse(result["production_publication_allowed"])
            for name, before in contents.items():
                self.assertEqual((root / name).read_text(), before.replace("0.6.0", "0.6.1"))
            with self.assertRaisesRegex(ValueError, "clean candidate"):
                stamping.stamp(root, commit, "0.6.0", "0.6.1", root / "receipt2.json")

    def test_automatic_acceptance_still_requires_exact_successful_main_candidate(self):
        from prepare_trust_migration import require_acceptance_run
        source = "a" * 40
        run = {"status": "completed", "conclusion": "success", "head_sha": source, "head_branch": "main",
               "path": ".github/workflows/trust-migration-acceptance.yml", "event": "workflow_run"}
        require_acceptance_run(run, source)
        require_acceptance_run({**run, "event": "workflow_dispatch"}, source)
        for edit in ({"conclusion": "failure"}, {"head_sha": "b" * 40}, {"head_branch": "feature/unreviewed"},
                     {"event": "pull_request"}, {"path": ".github/workflows/build.yml"}):
            with self.subTest(edit=edit), self.assertRaisesRegex(ValueError, "successful exact-source"):
                require_acceptance_run({**run, **edit}, source)

    def test_acceptance_run_head_may_advance_only_over_fetched_publisher_metadata(self):
        from prepare_trust_migration import require_acceptance_run
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            origin, checkout = root / "origin", root / "checkout"
            subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)
            subprocess.run(["git", "init", "-q", str(checkout)], check=True)
            subprocess.run(["git", "remote", "add", "origin", str(origin)], cwd=checkout, check=True)

            def commit(changes):
                for name, body in changes.items():
                    path = origin / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(body, encoding="utf-8")
                subprocess.run(["git", "add", "."], cwd=origin, check=True)
                subprocess.run(["git", "-c", "user.name=Acceptance test", "-c", "user.email=test@example.invalid",
                                "commit", "-qm", "Synthetic source identity"], cwd=origin, check=True)
                return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=origin, text=True).strip()

            engine = "engine/getittaxed/__init__.py"
            workflow = ".github/workflows/trust-migration-acceptance.yml"
            source = commit({engine: '__version__ = "0.6.0"\n', workflow: "name: Checked acceptance\n",
                             "publisher/current.json": '{}\n', "updates/stable-v2.json": '{}\n'})
            metadata = commit({"publisher/current.json": '{"version":"0.6.0"}\n',
                               "updates/stable-v2.json": '{"synthetic_metadata":true}\n'})
            run = {"status": "completed", "conclusion": "success", "head_sha": metadata, "head_branch": "main",
                   "path": workflow, "event": "workflow_run"}
            for event in ("workflow_run", "workflow_dispatch"):
                require_acceptance_run({**run, "event": event}, source, repository=checkout)
            self.assertEqual(source, subprocess.check_output(["git", "rev-parse", source], cwd=checkout, text=True).strip())
            self.assertEqual(metadata, subprocess.check_output(["git", "rev-parse", metadata], cwd=checkout, text=True).strip())

            changed_engine = commit({engine: '__version__ = "0.6.1"\n'})
            changed_workflow = commit({engine: '__version__ = "0.6.0"\n', workflow: "name: Different acceptance\n"})
            for run_head in (changed_engine, changed_workflow, "f" * 40):
                with self.subTest(head=run_head), self.assertRaisesRegex(ValueError, "fetched run head"):
                    require_acceptance_run({**run, "head_sha": run_head}, source, repository=checkout)

    def test_acceptance_run_rejects_malformed_or_untrusted_identity_before_git(self):
        import prepare_trust_migration
        source = "a" * 40
        run = {"status": "completed", "conclusion": "success", "head_sha": "b" * 40, "head_branch": "main",
               "path": ".github/workflows/trust-migration-acceptance.yml", "event": "workflow_run"}
        with patch.object(prepare_trust_migration.subprocess, "run") as git:
            for value in (None, True, 123, "a" * 39, "a" * 41, "--upload-pack=untrusted", "a" * 40 + "\n"):
                for candidate, head in ((value, run["head_sha"]), (source, value)):
                    with self.subTest(source=candidate, head=head), self.assertRaisesRegex(ValueError, "successful exact-source"):
                        prepare_trust_migration.require_acceptance_run({**run, "head_sha": head}, candidate, repository=Path.cwd())
            for edit in ({"status": "in_progress"}, {"conclusion": "failure"}, {"head_branch": "feature/unreviewed"},
                         {"event": "pull_request"}, {"path": ".github/workflows/build.yml"}):
                with self.subTest(edit=edit), self.assertRaisesRegex(ValueError, "successful exact-source"):
                    prepare_trust_migration.require_acceptance_run({**run, **edit}, source, repository=Path.cwd())
            git.assert_not_called()


if __name__ == "__main__":
    unittest.main()
