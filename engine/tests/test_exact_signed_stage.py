"""Structural update checks. Only the installed workflow can assert native activation."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from verify_windows_signed_stage import validate_stage, sha256_file, UpdateError
from update_fixtures import write_payload


class ExactWindowsStage(unittest.TestCase):
    def test_signed_files_must_match_platform_and_population_before_activation(self):
        for platform in ("win-x86", "win-x64", "win-arm64"):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                incoming = root / "app"
                values = write_payload(root, platform)
                files = {path:sha256_file(root / path) for path in values}
                result = validate_stage(incoming, platform, files)
                self.assertTrue(result["wrong_key_rejected"] and result["package_verified"])
                self.assertFalse(result["published_upgrade"])
                self.assertEqual(len(values), result["files"])
                self.assertEqual({path:sha256_file(root/path) for path in values}, files)
                with self.assertRaises(UpdateError):
                    validate_stage(incoming, "win-x86" if platform != "win-x86" else "win-x64", files)
                (incoming / "unexpected.txt").write_text("extra")
                with self.assertRaises(ValueError):
                    validate_stage(incoming, platform, files)
