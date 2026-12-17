"""Synthetic artifact-admission tests; never installed-runtime acceptance evidence."""
import copy
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
artifacts = importlib.import_module("acceptance_artifacts")
from engine.tests.test_installed_alia_probe import receipt_fixture


class AcceptanceInstalledAlia(unittest.TestCase):
    def candidate(self, directory):
        repository = directory / "repository"
        repository.mkdir()
        subprocess.run(["git", "init", "-q", str(repository)], check=True)
        subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=repository, check=True)
        bodies = {
            "engine/getittaxed/__init__.py": b'__version__ = "0.6.0"\n',
            "engine/getittaxed/runtime_fixture.py": b'UNCHANGED_LOGIC = True\n',
            "engine/getittaxed/release-public-key.txt": b'synthetic public pin\n',
            "scripts/verify_alia_installation.py": b'"""Synthetic probe identity only."""\n',
        }
        for name, body in bodies.items():
            path = repository / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        subprocess.run(["git", "add", "."], cwd=repository, check=True)
        subprocess.run(["git", "-c", "user.name=Acceptance test", "-c", "user.email=test@example.invalid",
                        "commit", "-qm", "Synthetic candidate"], cwd=repository, check=True)
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()
        return repository, commit, bodies

    def portable(self, path, bodies, *, change_logic=False):
        with zipfile.ZipFile(path, "w") as archive:
            for name, body in bodies.items():
                if not name.startswith("engine/"):
                    continue
                if name == "engine/getittaxed/__init__.py":
                    body = body.replace(b'0.6.0', b'0.6.1')
                elif change_logic and name.endswith("runtime_fixture.py"):
                    body = body.replace(b'True', b'False')
                archive.writestr("app/" + name, body.replace(b'\n', b'\r\n'))

    def native_receipts(self, directory, source, platform="win-x64", version="0.6.1"):
        alia = receipt_fixture(platform, source=source)
        alia["application_version"] = version
        for observation in alia["observations"]:
            if "runtime" in observation:
                observation["runtime"]["version"] = version
        values = {
            "native-architecture.json": {"passed": True, "platform": platform},
            "installed-native-architecture.json": {"passed": True, "platform": platform},
            "portable-integrity.json": {"synthetic_validation_fixture": True},
            "update-validation.json": {"passed": True},
            "installed-demo/desktop-integration.json": {
                "desktop_version": version, "private_engine_handshake": True,
                "engine_hello": {"version": version},
                "audit": {"status": "verified", "summary": {"branches": 2, "repairs": 0}},
            },
            "alia-installed.json": alia,
        }
        for name, value in values.items():
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value), encoding="utf-8")
        return alia

    def test_acceptance_source_uses_exact_candidate_and_only_version_stamped_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            repository, commit, bodies = self.candidate(directory)
            portable = directory / "acceptance.zip"
            self.portable(portable, bodies)
            engine = artifacts.verify_engine_population(portable, repository, commit, "0.6.0")
            expected = artifacts.installed_alia_source(repository, commit, engine)
            self.assertEqual(expected["source_commit"], commit)
            self.assertEqual(expected["engine_sha256"]["engine/getittaxed/__init__.py"],
                             hashlib.sha256(b'__version__ = "0.6.1"\n').hexdigest())
            self.assertEqual(expected["acceptance_script_sha256"],
                             hashlib.sha256(bodies["scripts/verify_alia_installation.py"]).hexdigest())
            # The publishing checkout stays at the production identity.
            self.assertEqual((repository / "engine/getittaxed/__init__.py").read_bytes(),
                             bodies["engine/getittaxed/__init__.py"])
            self.native_receipts(directory, expected)
            names = artifacts.native_receipts(directory, "win-x64", "0.6.1", expected_alia_source=expected)
            self.assertIn("alia-installed.json", names)

    def test_non_version_source_change_is_rejected_before_receipt_admission(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            repository, commit, bodies = self.candidate(directory)
            portable = directory / "acceptance.zip"
            self.portable(portable, bodies, change_logic=True)
            with self.assertRaisesRegex(ValueError, "non-version source changes"):
                artifacts.verify_engine_population(portable, repository, commit, "0.6.0")

    def test_old_native_gates_do_not_admit_missing_flags_only_or_stale_alia_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = receipt_fixture()["source_identity"]
            valid = self.native_receipts(directory, source)
            path = directory / "alia-installed.json"
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                artifacts.native_receipts(directory, "win-x64", "0.6.1", expected_alia_source=source)
            stale = copy.deepcopy(valid)
            stale["application_version"] = "0.6.0"
            foreign = copy.deepcopy(valid)
            foreign["source_identity"]["source_commit"] = "f" * 40
            for invalid in ({"passed": True}, stale, foreign):
                path.write_text(json.dumps(invalid), encoding="utf-8")
                with self.subTest(invalid=invalid.get("application_version")), self.assertRaises(ValueError):
                    artifacts.native_receipts(directory, "win-x64", "0.6.1", expected_alia_source=source)


if __name__ == "__main__":
    unittest.main()
