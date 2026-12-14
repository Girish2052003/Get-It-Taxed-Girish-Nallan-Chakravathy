from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from verify_test_observations import MAC, PRIVATE, summarize


class PlatformObservationReview(unittest.TestCase):
    def setUp(self):
        names = sorted(MAC | PRIVATE | {"central", "native"})
        self.central = {
            "source": {"git_head": "commit", "bundle_sha256": "digest"},
            "status": "passed", "tests_run": len(names), "skipped": len(names)-1,
            "tests": [{"id": name, "status": "passed" if name == "central" else "skipped"} for name in names]
        }
        missing = [key for key in names if key != "native"]
        self.platforms = {
            host: {"counts": {"passed": 1, "skipped": len(missing)}, "skipped": dict.fromkeys(missing, "")}
            for host in ("linux-arm64", "linux-x64", "win-x64", "win-x86", "win-arm64")
        }
        self.matrix = {"commit": "commit", "run": 1, "source_sha256": "digest", "platform_test_inventory": {
            "discovered": len(names), "per_platform": self.platforms, "no_host_pass": missing,
            "passed_on_one_or_more_targets": 1,
        }}
        self.macs = [{"source": "commit", "architecture": arch, "os": f"macOS-15-{arch}-64bit",
                      "bundle_sha256": "digest", "passed": sorted(MAC)} for arch in ("arm64", "x86_64")]

    def review(self):
        return summarize(self.matrix, self.central, self.macs, list(PRIVATE))

    def test_all_observed_never_grants_approval_or_erases_skips(self):
        result = self.review()
        self.assertEqual(result["discovered"], result["passed_at_least_once"])
        self.assertIn("native", result["central_skips"])
        self.assertIn("central", result["platform_skips"]["win-x86"])
        self.assertFalse(result["publication_allowed"])

    def test_skipped_everywhere_stays_open(self):
        next(x for x in self.central["tests"] if x["id"] == "central")["status"] = "skipped"
        self.central["skipped"] += 1
        self.assertEqual(self.review()["no_passing_observation"], ["central"])

    def test_failure_on_one_host_is_never_masked(self):
        self.platforms["win-x86"]["counts"]["failed"] = 1
        with self.assertRaises(ValueError):
            self.review()

    def test_central_failure_cannot_be_substituted(self):
        self.central["tests"][0]["status"] = "failed"
        with self.assertRaises(ValueError):
            self.review()

    def test_wrong_mac_source_or_duplicate_host_rejected(self):
        with self.assertRaises(ValueError):
            summarize(self.matrix, self.central, [self.macs[0]]*2, PRIVATE)
        self.macs[0]["bundle_sha256"] = "other"
        with self.assertRaises(ValueError):
            self.review()

    def test_only_exact_private_population_is_accepted(self):
        with self.assertRaises(ValueError):
            summarize(self.matrix, self.central, self.macs, list(PRIVATE)[:-1])
        with self.assertRaises(ValueError):
            summarize(self.matrix, self.central, self.macs, list(PRIVATE) + ["extra"])

    def test_incomplete_platform_population_rejected(self):
        self.platforms.pop("linux-arm64")
        with self.assertRaises(ValueError):
            self.review()
