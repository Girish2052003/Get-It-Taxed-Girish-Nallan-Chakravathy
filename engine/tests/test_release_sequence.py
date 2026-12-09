"""Release ordering gates use fixtures; real Windows delivery is a separate job."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "release_sequence", REPOSITORY / "scripts/published_release_history.py")
HISTORY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HISTORY)


class ReleaseSequenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def fixture(self, target="0.3.0", active="0.3.0", manifest="0.3.0"):
        metadata = self.root / "publisher" / ("v" + target)
        metadata.mkdir(parents=True)
        (self.root / "updates").mkdir()
        (self.root / "publisher/current.json").write_text(json.dumps({"version": target}))
        # These are sequencing fixtures, not signatures or live delivery evidence.
        intended = {"release": {"version": target}, "signature": "sequencing-fixture"}
        (metadata / "feed.json").write_text(json.dumps(intended))
        (metadata / "manifest.json").write_text(json.dumps({"version": manifest}))
        activated = {"release": {"version": active}, "signature": "sequencing-fixture"}
        (self.root / "updates/stable.json").write_text(json.dumps(activated))

    def test_code_merge_cannot_certify_same_version_as_an_upgrade(self):
        self.fixture(target="0.2.0", active="0.2.0", manifest="0.2.0")
        with self.assertRaisesRegex(ValueError, "must be newer.*0.2.0"):
            HISTORY.delivery_target(self.root)

    def test_signed_metadata_waits_for_matching_activated_feed(self):
        self.fixture(active="0.2.0")
        with self.assertRaisesRegex(ValueError, "has not been activated"):
            HISTORY.delivery_target(self.root)

    def test_package_identity_must_match_feed(self):
        self.fixture(manifest="0.2.0")
        with self.assertRaisesRegex(ValueError, "different versions"):
            HISTORY.delivery_target(self.root)

    def test_activated_newer_target_is_pinned_for_manual_revalidation(self):
        self.fixture()
        self.assertEqual(HISTORY.delivery_target(self.root, "0.3.0"), "0.3.0")
        with self.assertRaisesRegex(ValueError, "differs from publisher target"):
            HISTORY.delivery_target(self.root, "0.4.0")
        active = self.root / "updates/stable.json"
        modified = json.loads(active.read_text())
        modified["signature"] = "different-commitment"
        active.write_text(json.dumps(modified))
        with self.assertRaisesRegex(ValueError, "has not been activated"):
            HISTORY.delivery_target(self.root)

    def test_client_harness_starts_without_current_engine_or_site_packages(self):
        environment = dict(os.environ, PYTHONPATH="")
        result = subprocess.run(
            [sys.executable, "-S", str(REPOSITORY / "scripts/verify_online_update.py"), "--help"],
            env=environment, cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--from-version", result.stdout)

    def multi_arch_fixture(self):
        self.fixture()
        metadata = self.root / "publisher/v0.3.0"
        (metadata / "manifest.json").unlink()
        envelopes = {}
        for architecture in ("x64", "arm64"):
            folder = metadata / architecture
            folder.mkdir()
            platform = "win-" + architecture
            release = {"version": "0.3.0", "platform": platform, "sha256": architecture * 16,
                       "download_url": "https://publisher.example/" + architecture, "release_notes": "sequencing only"}
            envelopes[platform] = {"release": release, "signature": "sequencing-" + architecture}
            (folder / "manifest.json").write_text(json.dumps({"version": "0.3.0", "platform": platform}))
            (folder / "feed.json").write_text(json.dumps(envelopes[platform]))
        combined = {"release": {key: envelopes["win-x64"]["release"][key] for key in ("version", "sha256", "download_url", "release_notes")},
                    "signature": "legacy-sequencing", "releases": envelopes}
        (metadata / "feed.json").write_text(json.dumps(combined))
        (self.root / "updates/stable.json").write_text(json.dumps(combined))
        return metadata, combined

    def test_multi_architecture_layout_requires_both_exact_platform_metadata_entries(self):
        metadata, combined = self.multi_arch_fixture()
        self.assertEqual(HISTORY.delivery_target(self.root, "0.3.0"), "0.3.0")
        altered = json.loads((metadata / "arm64/feed.json").read_text())
        altered["signature"] = "different-platform-commitment"
        (metadata / "arm64/feed.json").write_text(json.dumps(altered))
        with self.assertRaisesRegex(ValueError, "committed signed platform"):
            HISTORY.delivery_target(self.root)
        (metadata / "arm64/feed.json").write_text(json.dumps(combined["releases"]["win-arm64"]))
        del combined["releases"]["win-arm64"]
        (metadata / "feed.json").write_text(json.dumps(combined))
        (self.root / "updates/stable.json").write_text(json.dumps(combined))
        with self.assertRaisesRegex(ValueError, "both exact"):
            HISTORY.delivery_target(self.root)

    def test_multi_architecture_readiness_rejects_mismatched_manifest_or_legacy_hash(self):
        metadata, combined = self.multi_arch_fixture()
        path = metadata / "arm64/manifest.json"
        path.write_text(json.dumps({"version": "0.3.0", "platform": "win-x64"}))
        with self.assertRaisesRegex(ValueError, "different architecture"):
            HISTORY.delivery_target(self.root)
        path.write_text(json.dumps({"version": "0.3.0", "platform": "win-arm64"}))
        combined["release"]["sha256"] = "different signed x64 commitment"
        (metadata / "feed.json").write_text(json.dumps(combined))
        (self.root / "updates/stable.json").write_text(json.dumps(combined))
        with self.assertRaisesRegex(ValueError, "exact x64"):
            HISTORY.delivery_target(self.root)


if __name__ == "__main__":
    unittest.main()
