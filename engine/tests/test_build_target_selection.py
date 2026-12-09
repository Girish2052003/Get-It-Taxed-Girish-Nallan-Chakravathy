"""CI target selection keeps priority runs separate from release authorization."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/select_build_targets.py"


class BuildTargetSelectionTests(unittest.TestCase):
    def invoke(self, event, scope="all", *extra):
        return subprocess.run([sys.executable, "-S", str(SCRIPT), "--event", event,
                               "--scope", scope, *extra], capture_output=True, text=True, timeout=15)

    def select(self, event, scope="all"):
        result = self.invoke(event, scope)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_push_and_pull_request_retain_every_declared_native_and_install_case(self):
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                result = self.select(event)
                self.assertEqual({row["platform"] for row in result["posix"]["include"]},
                                 {"linux-x64", "linux-arm64", "osx-x64", "osx-arm64"})
                self.assertEqual({row["os"] for row in result["universal_posix_build"]["include"]},
                                 {"linux", "osx"})
                self.assertEqual({row["case"] for row in result["universal_posix_install"]["include"]},
                                 {"linux-x64-deb", "linux-arm64-deb", "linux-x64-tar", "linux-arm64-tar",
                                  "osx-x64-pkg", "osx-arm64-pkg"})
                self.assertEqual(result["publication_allowed"], event == "push")

    def test_manual_priority_run_exercises_every_linux_installer_without_authorizing_release(self):
        result = self.select("workflow_dispatch", "windows-linux")
        self.assertFalse(result["publication_allowed"])
        self.assertEqual({row["platform"] for row in result["posix"]["include"]},
                         {"linux-x64", "linux-arm64"})
        self.assertEqual([row["os"] for row in result["universal_posix_build"]["include"]], ["linux"])
        installs = result["universal_posix_install"]["include"]
        self.assertEqual({(row["platform"], row["form"]) for row in installs},
                         {("linux-x64", "deb"), ("linux-arm64", "deb"),
                          ("linux-x64", "tar.gz"), ("linux-arm64", "tar.gz")})
        self.assertEqual(len(installs), 4)

    def test_manual_all_targets_are_still_evidence_only(self):
        result = self.select("workflow_dispatch")
        self.assertFalse(result["publication_allowed"])
        self.assertEqual(len(result["posix"]["include"]), 4)

    def test_explicit_priority_development_branch_runs_linux_cases_without_publication(self):
        result = self.invoke("push", "windows-linux", "--ref", "refs/heads/build/windows-linux/verified-candidate")
        self.assertEqual(result.returncode, 0, result.stderr)
        targets = json.loads(result.stdout)
        self.assertFalse(targets["publication_allowed"])
        self.assertEqual({row["platform"] for row in targets["posix"]["include"]},
                         {"linux-x64", "linux-arm64"})
        self.assertEqual(len(targets["universal_posix_install"]["include"]), 4)

    def test_priority_ref_cannot_reduce_main_pr_tag_or_lookalike_branches(self):
        for event, ref in (("push", "refs/heads/main"),
                           ("push", "refs/heads/build/windows-linux"),
                           ("push", "refs/tags/build/windows-linux/candidate"),
                           ("push", "refs/heads/build/windows-linux-extra/candidate"),
                           ("pull_request", "refs/heads/build/windows-linux/candidate")):
            with self.subTest(event=event, ref=ref):
                result = self.invoke(event, "windows-linux", "--ref", ref)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("requires a manual", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_priority_scope_cannot_silently_reduce_push_or_pull_request_gates(self):
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                result = self.invoke(event, "windows-linux")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("manual", result.stderr.lower())
                self.assertEqual(result.stdout, "")

    def test_unknown_scope_event_and_output_fail_without_fabricated_targets(self):
        for event, scope in (("push", "linux"), ("release", "all"), ("workflow_dispatch", "")):
            result = self.invoke(event, scope)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")

    def test_github_output_preserves_exact_json_matrices_and_boolean_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "outputs"
            path.write_text("existing=retained\n", encoding="utf-8")
            result = self.invoke("workflow_dispatch", "windows-linux", "--github-output", str(path))
            self.assertEqual(result.returncode, 0, result.stderr)
            records = dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())
            self.assertEqual(records.pop("existing"), "retained")
            self.assertEqual({key: json.loads(value) for key, value in records.items()}, json.loads(result.stdout))
            self.assertEqual(records["publication_allowed"], "false")


if __name__ == "__main__":
    unittest.main()
