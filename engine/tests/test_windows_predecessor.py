"""Check both Windows architectures against the public, signed 0.9.1 history."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import verify_windows_predecessor as predecessor
from getittaxed import __version__
from stamp_acceptance_version import VERSION_FILES, transform
from release_trust import acceptance_version


class PublicPredecessor(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        signed = "publisher/v0.9.1"
        shutil.copytree(ROOT / signed, self.root / signed)
        (self.root / "publisher/current.json").write_text('{"version":"0.9.1"}')
        for path in ("packaging/published-clients.json", "engine/getittaxed/release-public-key.txt"):
            (self.root / path).parent.mkdir(parents=True)
            shutil.copyfile(ROOT / path, self.root / path)
        self.active = self.root / "updates/stable-v3.json"
        self.active.parent.mkdir()
        shutil.copyfile(self.root / signed / "feed.json", self.active)
        registry = json.loads((self.root / "packaging/published-clients.json").read_bytes())
        self.entry = next(row for row in registry["releases"] if row["version"] == "0.9.1")
        self.repo = self.entry["publication"]["source_url"].split("/repos/")[1].split("/releases/")[0]
        self.release = {**self.entry["publication"]}
        self.release["assets"] = [*self.release["assets"], *self.entry["installer_publication"]["assets"]]
        for message in json.loads(self.active.read_bytes())["releases"].values():
            release = message["release"]
            self.release["assets"].append({
                "name": release["download_url"].split("/")[-1], "state": "uploaded",
                "browser_download_url": release["download_url"], "digest": "sha256:" + release["sha256"]})

    def test_signed_prior_release_requires_both_native_public_packages_and_updates(self):
        record = predecessor.published_record(self.release, self.repo, "0.9.1", self.root)
        self.assertEqual(self.entry, record)
        predecessor.check_registry(record, self.root)
        for i in range(len(self.release["assets"])):
            data = json.loads(json.dumps(self.release))
            data["assets"][i]["digest"] = "sha256:" + "0" * 64
            with self.subTest(asset=i), self.assertRaises(ValueError):
                altered = predecessor.published_record(data, self.repo, "0.9.1", self.root)
                predecessor.check_registry(altered, self.root)
        duplicate = [*self.release["assets"], self.release["assets"][0]]
        for change in (dict(prerelease=True), dict(draft=True), dict(assets=duplicate),
                       dict(target_commitish="a" * 40), dict(assets=self.release["assets"][:-1])):
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                predecessor.published_record({**self.release, **change}, self.repo, "0.9.1", self.root)
        self.active.write_bytes(self.active.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "activated"):
            predecessor.published_record(self.release, self.repo, "0.9.1", self.root)

    def test_installer_desktop_and_package_use_the_same_engine_identity(self):
        metadata = tomllib.loads((ROOT / "engine/pyproject.toml").read_text())
        self.assertEqual(set(metadata["project"]["dynamic"]), {"version", "dependencies"})
        source = metadata["tool"]["setuptools"]["dynamic"]
        self.assertEqual(source["version"], {"attr": "getittaxed.__version__"})
        self.assertEqual(source["dependencies"], {"file": ["requirements.txt"]})
        target = acceptance_version(__version__)
        for name in VERSION_FILES:
            with self.subTest(name=name):
                stamped = transform(name, (ROOT / name).read_bytes(), __version__, target)
                self.assertIn(target.encode(), stamped)
