"""ARM32 recipe contracts; these fixtures never count as native acceptance."""
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from posix_dependencies import ARM32_ZSTANDARD, dependency_plan, dotnet_runtime_identifier
from posix_runtime import native_host, runtime_metadata
from getittaxed import architecture, platform_support
from engine.tests.test_platform_autodetection import elf_image


class Arm32BuildPreparationTests(unittest.TestCase):
    def test_candidate_recipe_does_not_claim_a_published_or_accepted_payload(self):
        identity = {"system": "Linux", "native_arch": "arm32", "process_arch": "arm32", "native_platform": "linux-arm32"}
        with patch.object(platform_support, "_linux_environment", return_value={}):
            status = platform_support.discover_platform(identity)["application_payload"]
        self.assertEqual(status["status"], "preparation_only")
        self.assertTrue(status["build_preparation_available"])
        self.assertIsNone(status["published_payload_available"])
        self.assertFalse(status["native_installation_verified"])
        self.assertNotIn("linux-arm32", architecture.ESTABLISHED_PACKAGE_TARGETS)
        with self.assertRaises(architecture.ArchitectureError):
            architecture.validate_platform("linux-arm32")

    def test_native_build_is_not_enabled_by_renaming_a_foreign_cpu(self):
        with patch("posix_runtime.architecture_info", return_value={"native_arch": "x64", "process_arch": "x64", "emulated": False}):
            with self.assertRaisesRegex(ValueError, "native processor"):
                native_host("linux-arm32")

    def test_candidate_requires_arm_hard_float_private_and_desktop_binaries(self):
        good = elf_image(40, 32, flags=0x05000400)
        self.assertEqual(architecture.validate_payload_platform("linux-arm32", lambda _: io.BytesIO(good), allow_preparation=True), "linux-arm32")
        for flags in (0x05000000, 0x05000200):
            with self.subTest(flags=flags), self.assertRaisesRegex(architecture.ArchitectureError, "hard-float"):
                architecture.validate_payload_platform("linux-arm32", lambda _: io.BytesIO(elf_image(40, 32, flags=flags)), allow_preparation=True)

    def test_only_reviewed_dependencies_have_arm32_exceptions(self):
        requirements = (ROOT / "engine/requirements.txt").read_text()
        usual = dependency_plan(requirements, "linux-arm64")
        self.assertEqual(usual["requirements"], requirements)
        self.assertEqual(usual["pip_format_arguments"], ["--only-binary=:all:"])
        arm = dependency_plan(requirements, "linux-arm32")
        self.assertNotIn("duckdb==", arm["requirements"])
        self.assertIn("zstandard @ " + ARM32_ZSTANDARD["url"] + "#sha256=" + ARM32_ZSTANDARD["sha256"], arm["requirements"])
        self.assertEqual([x["name"] for x in arm["source_builds"]], ["zstandard"])
        for line in requirements.splitlines():
            if line and not line.startswith(("duckdb==", "zstandard==")):
                self.assertIn(line, arm["requirements"].splitlines())
        for old, new in (("duckdb==1.4.3", "duckdb==99.0.0"), ("zstandard==0.26.0", "zstandard==99.0.0")):
            with self.assertRaises(ValueError):
                dependency_plan(requirements.replace(old, new), "linux-arm32")

    def test_pinned_armv7_runtime_uses_actual_dotnet_arm_rid(self):
        record = runtime_metadata("linux-arm32")
        self.assertEqual(record["status"], "preparation_only")
        self.assertEqual(record["target"], "armv7-unknown-linux-gnueabihf")
        self.assertEqual(record["float_abi"], "hard")
        self.assertEqual(dotnet_runtime_identifier("linux-arm32"), "linux-arm")
        lock = json.loads((ROOT / "desktop/GetItTaxed.CrossPlatform/packages.lock.json").read_text())
        self.assertIn("net10.0/linux-arm", lock["dependencies"])


if __name__ == "__main__":
    unittest.main()
