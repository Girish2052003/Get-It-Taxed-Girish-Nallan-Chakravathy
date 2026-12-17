"""Publishing decisions use command fixtures; real GitHub writes stay in CI."""
import importlib
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
publisher = importlib.import_module("publish_release_evidence")
from verify_v06_requirements import CANDIDATE


def formal_receipt_fixture():
    """Publication-schema sample, never evidence of actual native execution."""
    from verify_v06_requirements import EXPECTED_IDS, PLATFORMS
    native = {}
    for platform in PLATFORMS:
        linux = platform.startswith("linux-")
        mode = "matching_linux_abi" if linux else "wow64_compatibility" if platform == "win-x86" else "native"
        backend = ("linux_user_systemd" if linux else "windows_current_user_startup_folder" if platform == "win-x64"
                   else "windows_current_user_run")
        native[platform] = {"receipt_sha256": "b" * 64, "private_runtime_sha256": "c" * 64,
                            "startup_command_sha256": "d" * 64, "registration_backend": backend,
                            "execution_mode": mode, "native_execution": None if linux else mode == "native"}
    return {"passed": True, "version": CANDIDATE, "status": "release_validated", "publication_allowed": True,
            "requirement_count": 145, "source": {"git_head": "a" * 40}, "native_platforms": sorted(PLATFORMS),
            "requirements": [{"id": identity, "status": "validated", "release_gates_pending": []} for identity in EXPECTED_IDS],
            "installed_alia": {"scope": "installed_command_and_process_loss", "platforms": native,
                               "os_login_event_observed": False, "os_reboot_observed": False, "gui_close_observed": False}}


class ReleaseFixture:
    def __init__(self, assets=None):
        self.assets = dict(assets or {})
        self.calls = []
        self.corrupt_upload = False
        self.fail_listing = False

    def __call__(self, command, **options):
        self.calls.append(command)
        assert command[:2] == ["gh", "release"]
        assert command[-2:] == ["--repo", "synthetic-owner/synthetic-repository"]
        assert command[3] == f"v{CANDIDATE}", "No historical release is in this fixture's write scope"
        if command[2] == "view":
            if self.fail_listing:
                raise subprocess.CalledProcessError(1, command, stderr="Synthetic authentication failure")
            value = {"tagName": f"v{CANDIDATE}", "assets": [{"name": name} for name in self.assets]}
            return subprocess.CompletedProcess(command, 0, json.dumps(value), "")
        if command[2] == "download":
            name, directory = command[command.index("--pattern") + 1], command[command.index("--dir") + 1]
            Path(directory, name).write_bytes(self.assets[name])
        elif command[2] == "upload":
            source = Path(command[4])
            assert source.name not in self.assets or "--clobber" in command
            self.assets[source.name] = b"wrong uploaded bytes" if self.corrupt_upload else source.read_bytes()
        else:
            raise AssertionError("Unexpected GitHub mutation")
        return subprocess.CompletedProcess(command, 0, "", "")


class PublishReleaseEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "native-package-x64.json"
        self.receipt = {"passed": True, "release_version": CANDIDATE, "client_version": CANDIDATE,
                        "version_after": CANDIDATE, "platform": "win-x64", "fixture": "receipt publication only"}
        self.path.write_text(json.dumps(self.receipt), encoding="utf-8")

    def publish(self, remote):
        return publisher.publish(self.path, CANDIDATE, "synthetic-owner/synthetic-repository", run=remote)

    def test_identical_current_receipt_is_retained_without_upload(self):
        remote = ReleaseFixture({self.path.name: self.path.read_bytes()})
        result = self.publish(remote)
        self.assertEqual(result["action"], "retained")
        self.assertTrue(result["published_bytes_verified"])
        self.assertFalse(any(command[2] == "upload" for command in remote.calls))

    def test_stale_current_receipt_is_replaced_and_read_back_without_touching_packages(self):
        untouched = {f"GetItTaxed-{CANDIDATE}.gitu": b"unchanged signed package", "BUILD-RECEIPT.txt": b"unchanged provenance"}
        remote = ReleaseFixture({**untouched, self.path.name: b"previous generated CI evidence"})
        result = self.publish(remote)
        self.assertEqual(result["action"], "replaced")
        self.assertNotEqual(result["previous_sha256"], result["sha256"])
        self.assertEqual(remote.assets[self.path.name], self.path.read_bytes())
        self.assertEqual({name: remote.assets[name] for name in untouched}, untouched)
        uploads = [command for command in remote.calls if command[2] == "upload"]
        self.assertEqual(len(uploads), 1)
        self.assertIn("--clobber", uploads[0])
        self.assertEqual(sum(command[2] == "download" for command in remote.calls), 2)

    def test_absent_current_receipt_is_created_and_exact_bytes_are_verified(self):
        remote = ReleaseFixture()
        result = self.publish(remote)
        self.assertEqual(result["action"], "created")
        self.assertIsNone(result["previous_sha256"])
        self.assertEqual(remote.assets[self.path.name], self.path.read_bytes())
        self.assertFalse(any("--clobber" in command for command in remote.calls))

    def test_historical_releases_packages_and_failed_or_foreign_receipts_are_rejected_before_network(self):
        remote = ReleaseFixture()
        with self.assertRaisesRegex(ValueError, "must be newer"):
            publisher.publish(self.path, "0.3.0", "synthetic-owner/synthetic-repository", run=remote)
        package = self.root / f"GetItTaxed-{CANDIDATE}.gitu"
        package.write_bytes(b"not an evidence receipt")
        with self.assertRaisesRegex(ValueError, "generated release-evidence"):
            publisher.publish(package, CANDIDATE, "synthetic-owner/synthetic-repository", run=remote)
        for edits in ({"passed": False}, {"release_version": "0.3.0"}, {"platform": "win-arm64"}):
            self.path.write_text(json.dumps({**self.receipt, **edits}), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.publish(remote)
        self.assertEqual(remote.calls, [])

    def test_rejects_retired_target_even_if_attached_to_the_correct_release(self):
        self.path = self.root / "native-package-x86.json"
        self.path.write_text(json.dumps({**self.receipt, "platform": "win-x86"}))
        remote = ReleaseFixture()
        with self.assertRaisesRegex(ValueError, "generated release-evidence"):
            self.publish(remote)
        self.assertEqual(remote.calls, [])

    def test_failed_release_lookup_never_becomes_permission_to_replace_an_asset(self):
        remote = ReleaseFixture({self.path.name: b"previous evidence"})
        remote.fail_listing = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.publish(remote)
        self.assertEqual(len(remote.calls), 1)
        self.assertEqual(remote.assets[self.path.name], b"previous evidence")

    def test_upload_success_without_matching_public_bytes_does_not_pass(self):
        remote = ReleaseFixture()
        remote.corrupt_upload = True
        with self.assertRaisesRegex(ValueError, "differ from the fresh"):
            self.publish(remote)

    def test_only_complete_formal_release_receipt_is_publishable(self):
        self.path = self.root / "v06-requirements-release.json"
        valid = formal_receipt_fixture()
        self.path.write_text(json.dumps(valid), encoding="utf-8")
        remote = ReleaseFixture()
        self.assertEqual("created", self.publish(remote)["action"])
        for mutate in (lambda r: r.update(status="engine_validated_release_pending"),
                       lambda r: r.update(publication_allowed=False),
                       lambda r: r["requirements"].pop(),
                       lambda r: r["requirements"][0].update(release_gates_pending=["native_release"]),
                       lambda r: r["native_platforms"].pop(),
                       lambda r: r["source"].update(git_head="unbound")):
            value = copy.deepcopy(valid)
            mutate(value)
            self.path.write_text(json.dumps(value), encoding="utf-8")
            untouched = ReleaseFixture()
            with self.assertRaisesRegex(ValueError, "incomplete requirements"):
                self.publish(untouched)
            self.assertEqual([], untouched.calls)

    def test_formal_receipt_refresh_requires_all_installed_lifecycle_digests_and_claim_limits(self):
        self.path = self.root / "v06-requirements-release.json"
        mutations = {
            "missing summary": lambda r: r.pop("installed_alia"),
            "different scope": lambda r: r["installed_alia"].update(scope="os_boot"),
            "missing platform": lambda r: r["installed_alia"]["platforms"].pop("win-arm64"),
            "extra platform": lambda r: r["installed_alia"]["platforms"].update({"osx-arm64": {}}),
            "invalid digest": lambda r: r["installed_alia"]["platforms"]["win-x64"].update(receipt_sha256="unbound"),
            "missing interpreter": lambda r: r["installed_alia"]["platforms"]["win-arm64"].pop("private_runtime_sha256"),
            "numeric command digest": lambda r: r["installed_alia"]["platforms"]["win-x64"].update(startup_command_sha256=int("1" * 64)),
            "wrong OS backend": lambda r: r["installed_alia"]["platforms"]["win-arm64"].update(registration_backend="linux_user_systemd"),
            "unobserved login": lambda r: r["installed_alia"].update(os_login_event_observed=True),
            "omitted reboot limit": lambda r: r["installed_alia"].pop("os_reboot_observed"),
            "unobserved GUI exit": lambda r: r["installed_alia"].update(gui_close_observed=True),
            "relabeled WOW64": lambda r: r["installed_alia"]["platforms"]["win-x64"].update(execution_mode="wow64_compatibility"),
            "unproved Windows host": lambda r: r["installed_alia"]["platforms"]["win-x64"].update(native_execution=None),
        }
        for label, mutate in mutations.items():
            value = formal_receipt_fixture()
            mutate(value)
            self.path.write_text(json.dumps(value), encoding="utf-8")
            remote = ReleaseFixture()
            with self.subTest(case=label), self.assertRaisesRegex(ValueError, "incomplete installed ALIA"):
                self.publish(remote)
            self.assertEqual([], remote.calls)

    def test_provisional_engine_evidence_cannot_be_published_as_a_release_receipt(self):
        self.path = self.root / "v06-requirements-engine.json"
        self.path.write_text(json.dumps({"passed": True, "version": CANDIDATE}), encoding="utf-8")
        remote = ReleaseFixture()
        with self.assertRaisesRegex(ValueError, "recognized generated"):
            self.publish(remote)
        self.assertEqual([], remote.calls)


if __name__ == "__main__":
    unittest.main()
