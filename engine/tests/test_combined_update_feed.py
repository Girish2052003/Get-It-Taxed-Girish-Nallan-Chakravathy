"""Real Ed25519 metadata checks; synthetic packages are not native acceptance."""
import base64
import copy
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from getittaxed.updates import UpdateError, canonical, verify_signature
from getittaxed.architecture import native_payload_files
from engine.tests.update_fixtures import release_payload


SOURCE = Path(__file__).resolve().parents[2] / "scripts/combine_update_feeds.py"
SPEC = importlib.util.spec_from_file_location("combined_update_feed", SOURCE)
COMBINER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COMBINER)


class CombinedUpdateFeedTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.metadata = self.root / "publisher/v0.4.0"
        self.key = Ed25519PrivateKey.generate()
        self.public = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.key_file = self.root / "publisher-private.pem"
        self.key_file.write_bytes(self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.public_file = self.root / "publisher-public.txt"
        self.public_file.write_text(self.public)
        for platform, directory in COMBINER.PLATFORMS.items():
            folder = self.metadata / directory
            folder.mkdir(parents=True)
            payload = release_payload(platform)
            manifest = {"version": "0.4.0", "platform": platform, "launcher_protocol": 1,
                        "min_engine_version": "0.1.0" if platform == "win-x64" else "0.4.0", "release_notes": "Synthetic signing validation",
                        "files": {name: hashlib.sha256(value).hexdigest() for name, value in payload.items()}}
            if not platform.startswith("win-"):
                manifest["executable_files"] = ["app/" + name for name in native_payload_files(platform)]
            asset = COMBINER.update_asset("0.4.0", platform)
            release = {"version": "0.4.0", "platform": platform, "release_notes": manifest["release_notes"],
                       "download_url": "https://publisher.example/v0.4.0/" + asset,
                       "sha256": hashlib.sha256(platform.encode()).hexdigest()}
            self.write_manifest(folder, manifest)
            self.write_feed(folder / "feed.json", release)

    def signature(self, value):
        return base64.b64encode(self.key.sign(canonical(value))).decode()

    def write_feed(self, path, release):
        path.write_text(json.dumps({"release": release, "signature": self.signature(release)}))

    def write_manifest(self, folder, manifest):
        (folder / "manifest.json").write_text(json.dumps(manifest))
        (folder / "signature.ed25519").write_text(self.signature(manifest))

    def test_exact_legacy_signature_and_each_architecture_commitment_survive_combination(self):
        inputs = {path.relative_to(self.metadata): path.read_bytes() for path in self.metadata.rglob("*") if path.is_file()}
        receipt = COMBINER.combine(self.metadata, self.public, self.key_file)
        combined = json.loads((self.metadata / "feed.json").read_text())
        self.assertEqual(receipt["version"], "0.4.0")
        self.assertEqual(receipt["platforms"], ["linux-arm64", "linux-x64", "win-arm64", "win-x64", "win-x86"])
        self.assertEqual(set(combined["release"]), {"version", "sha256", "download_url", "release_notes"})
        # This is the exact canonical payload used by the unmodified old client.
        verify_signature(combined["release"], combined["signature"], self.public)
        for platform, directory in COMBINER.PLATFORMS.items():
            self.assertEqual(combined["releases"][platform], json.loads((self.metadata / directory / "feed.json").read_text()))
        self.assertEqual(inputs, {path: (self.metadata / path).read_bytes() for path in inputs})
        original = (self.metadata / "feed.json").read_bytes()
        COMBINER.combine(self.metadata, self.public, self.key_file)
        self.assertEqual((self.metadata / "feed.json").read_bytes(), original)
        self.key_file.unlink()
        result = subprocess.run([sys.executable, str(SOURCE), str(self.metadata), "--public-key", str(self.public_file), "--verify"],
                                check=True, capture_output=True, text=True, timeout=30)
        self.assertTrue(json.loads(result.stdout)["verified"])
        self.assertEqual((self.metadata / "feed.json").read_bytes(), original)

    def test_bad_manifest_or_platform_signature_cannot_produce_a_combined_feed(self):
        for name in ("manifest.json", "feed.json"):
            path = self.metadata / "arm64" / name
            original = path.read_bytes()
            value = json.loads(original)
            (value["release"] if name == "feed.json" else value)["version"] = "0.5.0"
            path.write_text(json.dumps(value))
            with self.subTest(name=name), self.assertRaisesRegex(UpdateError, "signature"):
                COMBINER.combine(self.metadata, self.public, self.key_file)
            self.assertFalse((self.metadata / "feed.json").exists())
            path.write_bytes(original)

    def test_historical_six_platform_feed_remains_verifiable_and_new_release_requires_x86(self):
        repository = Path(__file__).resolve().parents[2]
        historical = repository / "publisher/v0.3.0"
        public = (repository / "engine/getittaxed/release-public-key.txt").read_text().strip()
        receipt = COMBINER.verify_combined(historical, public)
        self.assertEqual(receipt["platforms"], ["linux-arm64", "linux-x64", "osx-arm64", "osx-x64", "win-arm64", "win-x64"])
        COMBINER.combine(self.metadata, self.public, self.key_file)
        path = self.metadata / "feed.json"
        combined = json.loads(path.read_text())
        del combined["releases"]["win-x86"]
        path.write_text(json.dumps(combined))
        with self.assertRaisesRegex(ValueError, "platform map"):
            COMBINER.verify_combined(self.metadata, self.public)
        shutil.rmtree(self.metadata / "x86")
        with self.assertRaisesRegex(ValueError, "metadata set is incomplete"):
            COMBINER.verify_combined(self.metadata, self.public)
        with self.assertRaises(FileNotFoundError):
            COMBINER.combine(self.metadata, self.public, self.key_file)

    def test_validly_signed_inconsistent_platform_version_hash_url_or_notes_are_rejected(self):
        folder = self.metadata / "arm64"
        feed_path = folder / "feed.json"
        original = json.loads(feed_path.read_text())["release"]
        for field, value in (("platform", "win-x64"), ("version", "0.5.0"), ("sha256", "bad-hash"),
                             ("download_url", "https://publisher.example/v0.4.0/GetItTaxed-0.3.0.gitu"),
                             ("release_notes", "different committed notes")):
            changed = {**original, field: value}
            self.write_feed(feed_path, changed)
            with self.subTest(field=field), self.assertRaises(ValueError):
                COMBINER.combine(self.metadata, self.public, self.key_file)
            self.assertFalse((self.metadata / "feed.json").exists())
        self.write_feed(feed_path, original)
        manifest_path = folder / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["files"]["app/engine/python.exe"] = "invalid-file-hash"
        self.write_manifest(folder, manifest)
        with self.assertRaisesRegex(ValueError, "application hash"):
            COMBINER.combine(self.metadata, self.public, self.key_file)

    def test_combined_map_cannot_omit_replace_or_relabel_individually_signed_entries(self):
        COMBINER.combine(self.metadata, self.public, self.key_file)
        path = self.metadata / "feed.json"
        original = json.loads(path.read_text())
        for alteration in ("missing", "swapped", "legacy-hash", "extra-legacy-field"):
            changed = copy.deepcopy(original)
            if alteration == "missing":
                del changed["releases"]["win-arm64"]
            elif alteration == "swapped":
                changed["releases"]["win-arm64"] = changed["releases"]["win-x64"]
            else:
                changed["release"]["sha256" if alteration == "legacy-hash" else "platform"] = "b" * 64 if alteration == "legacy-hash" else "win-x64"
                changed["signature"] = self.signature(changed["release"])
            path.write_text(json.dumps(changed))
            with self.subTest(alteration=alteration), self.assertRaises(ValueError):
                COMBINER.verify_combined(self.metadata, self.public)

    def test_wrong_private_key_or_output_alias_does_not_replace_existing_feed(self):
        COMBINER.combine(self.metadata, self.public, self.key_file)
        previous = (self.metadata / "feed.json").read_bytes()
        wrong = Ed25519PrivateKey.generate()
        self.key_file.write_bytes(wrong.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        with self.assertRaisesRegex(ValueError, "pinned public"):
            COMBINER.combine(self.metadata, self.public, self.key_file)
        self.assertEqual((self.metadata / "feed.json").read_bytes(), previous)
        with self.assertRaisesRegex(ValueError, "overwrite"):
            COMBINER.combine(self.metadata, self.public, self.key_file, self.metadata / "x64/feed.json")

    def current_windows_linux_metadata(self):
        """Use independently signed current-version fixtures, retaining old tests."""
        for platform, directory in COMBINER.PLATFORMS.items():
            folder = self.metadata / directory
            if platform.startswith("osx-"):
                shutil.rmtree(folder)
                continue
            manifest = json.loads((folder / "manifest.json").read_text())
            manifest["version"] = "0.4.0"
            self.write_manifest(folder, manifest)
            release = json.loads((folder / "feed.json").read_text())["release"]
            release["version"] = "0.4.0"
            release["download_url"] = "https://publisher.example/v0.4.0/" + COMBINER.update_asset("0.4.0", platform)
            self.write_feed(folder / "feed.json", release)

    def test_current_release_authenticates_all_windows_linux_targets_without_apple(self):
        self.current_windows_linux_metadata()
        result = COMBINER.combine(self.metadata, self.public, self.key_file)
        self.assertEqual(result["platforms"], ["linux-arm64", "linux-x64", "win-arm64", "win-x64", "win-x86"])
        self.assertTrue(COMBINER.verify_combined(self.metadata, self.public)["verified"])
        combined = json.loads((self.metadata / "feed.json").read_text())
        verify_signature(combined["release"], combined["signature"], self.public)
        self.assertEqual(combined["release"]["version"], "0.4.0")

    def test_current_release_cannot_use_apple_scope_change_to_omit_required_payload(self):
        self.current_windows_linux_metadata()
        for directory in ("x86", "linux-arm64", "arm64"):
            original = self.metadata / directory
            hidden = self.root / ("withheld-" + directory)
            original.rename(hidden)
            try:
                with self.subTest(directory=directory), self.assertRaises((ValueError, FileNotFoundError)):
                    COMBINER.combine(self.metadata, self.public, self.key_file)
                self.assertFalse((self.metadata / "feed.json").exists())
            finally:
                hidden.rename(original)


if __name__ == "__main__":
    unittest.main()
