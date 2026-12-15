"""Cross-host coverage cannot turn a skip into a local success."""
from pathlib import Path
import copy
import hashlib
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
import verify_platform_suites as suites


class NativeTestPopulation(unittest.TestCase):
    def setUp(self):
        files={"entry.py":"a"*64}
        self.current={"git_head":"a"*40, "files_sha256":files,
                      "bundle_sha256":hashlib.sha256(json.dumps(files,separators=(",",":")).encode()).hexdigest()}
        self.central=dict(tests=[{"id":"one"},{"id":"two"},{"id":"three"}])

    def sample(self,platform):
        compat=platform=="win-x86"
        flags={"process_platform":platform,"native_platform":"win-x64" if compat else platform,
               "emulated":None if platform.startswith("linux") else compat}
        return dict(source=copy.deepcopy(self.current),status="passed",tests_run=3,skipped=1 if compat else 2,
                    normalized_checkout_sha256="b"*64,measured_architecture=flags,schema_version=1,
                    source_unchanged=True,records_complete=True,suite="complete_engine_discovery",
                    tests=[{"id":"one","status":"passed"},{"id":"two","status":"passed" if compat else "skipped"},
                           {"id":"three","status":"skipped","detail":"external dependency"}])

    def test_exact_five_targets_retain_all_skips_even_when_another_host_passes(self):
        def read(folder,filename):
            self.assertEqual(filename,"platform-tests.json")
            return self.sample("win-"+folder.split("-")[-1] if folder.startswith("Windows-") else folder.split("log-")[-1])
        windows = {"win-x64", "win-arm64", "win-x86"}
        self.assertEqual(windows, suites.PLATFORMS)
        with patch.object(suites, "checkout_identity", return_value="b"*64):
            active = suites.compare_suites(read, self.central, self.current)
            self.assertEqual(windows, set(active["per_platform"]))
            self.assertEqual(["three"], active["no_host_pass"])
            self.assertEqual(["win-x86"], active["selective_passes"]["two"])
            self.assertIn("two", active["per_platform"]["win-arm64"]["skipped"])
            with patch.object(suites, "PLATFORMS", windows | {"linux-x64", "linux-arm64"}):
                report = suites.compare_suites(read, self.central, self.current)
        self.assertEqual(2,report["passed_on_one_or_more_targets"])
        self.assertEqual(["three"],report["no_host_pass"])
        self.assertEqual(["win-x86"],report["selective_passes"]["two"])
        self.assertEqual(5,len(report["per_platform"]))
        self.assertIn("two",report["per_platform"]["linux-arm64"]["skipped"])

    def test_host_substitution_source_mutation_or_incomplete_test_set_fails(self):
        for mutation in (lambda d:d["source"].update(git_head="c"*40),
                         lambda d:d["source"]["files_sha256"].update({"entry.py":"f"*64}),
                         lambda d:d.update(normalized_checkout_sha256="e"*64),
                         lambda d:d["measured_architecture"].update(emulated=False),
                         lambda d:d["measured_architecture"].update(native_platform="win-x86"),
                         lambda d:d["tests"][1].update(id="three"),lambda d:d["tests"].pop(),
                         lambda d:d["tests"][0].update(status="failed"),lambda d:d.update(source_unchanged=False)):
            bad=self.sample("win-x86")
            mutation(bad)
            with self.assertRaises(ValueError):
                suites.validate_suite("win-x86",bad,self.current,"b"*64,{"one","two","three"})
