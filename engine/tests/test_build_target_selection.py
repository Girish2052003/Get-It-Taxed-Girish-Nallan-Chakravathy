"""CI target selection follows the owner's scope without weakening native gates."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/select_build_targets.py"


class BuildTargetSelectionTests(unittest.TestCase):
    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "The release staging job runs in a POSIX shell")
    def test_release_alias_staging_executes_with_only_current_platform_artifacts(self):
        workflow = (ROOT / ".github/workflows/build.yml").read_text()
        start = workflow.index("        cp docs/FIRST-START.md release-files/FIRST-START.md")
        end = workflow.index("        python - <<'PY'", start)
        commands = "\n".join(line[8:] for line in workflow[start:end].splitlines())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "docs").mkdir()
            (root / "release-files").mkdir()
            for name in ("FIRST-START.md", "LEARNING.md", "RELEASE-VALIDATION.md"):
                (root / "docs" / name).write_text("current release instructions")
            for name, value in (("GetItTaxed-0.4.0-Setup.exe", b"verified Windows installer"),
                                ("GetItTaxed-0.4.0-Linux-Universal.deb", b"verified Linux installer")):
                (root / "release-files" / name).write_bytes(value)
            result = subprocess.run(["bash", "-e", "-u", "-o", "pipefail", "-c", "version=0.4.0\n" + commands],
                                    cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "release-files/GetItTaxed-Setup.exe").read_bytes(), b"verified Windows installer")
            self.assertEqual((root / "release-files/GetItTaxed-Linux.deb").read_bytes(), b"verified Linux installer")
            self.assertEqual((root / "release-files/LEARNING.md").read_text(), "current release instructions")

    def test_scale_and_native_verification_gate_cleanup_and_draft(self):
        workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        cleanup = workflow.split("\n  cleanup:\n", 1)[1].split("\n  release:\n", 1)[0]
        release = workflow.split("\n  release:\n", 1)[1].split("\n  universal-build:\n", 1)[0]
        for job in ("engine", "financial-scale", "windows", "posix", "universal-build",
                    "universal-install", "universal-posix-build", "universal-posix-install"):
            self.assertRegex(cleanup, rf"needs: [^\n]*\b{job}\b")
            self.assertIn(f"    - {job}\n", release)
        for job in (cleanup, release):
            self.assertIn("github.event_name == 'push'", job)
            self.assertIn("github.ref == 'refs/heads/main'", job)
        self.assertIn("    - cleanup\n", release)
        self.assertIn("needs.cleanup.outputs.verified_main_sha == github.sha", release)
        self.assertLess(release.rindex("--require-only-main"), release.index("'gh', 'release', 'create'"))
        self.assertIn("financial-execution-10000.json", release)

    def test_strict_check_precedes_branch_cleanup_and_is_repeated_before_staging(self):
        workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        installed, after = workflow.split("\n  installed-evidence:\n", 1)[1].split("\n  cleanup:\n", 1)
        cleanup, release = after.split("\n  release:\n", 1)
        self.assertIn("verify_v07_matrix.py", installed)
        self.assertIn("verify_v07_requirements.py --require-complete", installed)
        self.assertIn("--suite incoming/V06-requirements-validation/engine-tests.json", installed)
        self.assertIn("github.ref == 'refs/heads/main'", installed)
        self.assertIn("needs: [installed-evidence,", cleanup)
        self.assertIn("name: Installed-assessment", release)
        self.assertLess(release.index("verify_v07_requirements.py --require-complete"),
                        release.index("'gh', 'release', 'create'"))

    def invoke(self, event, scope="windows-linux", *extra):
        return subprocess.run([sys.executable, "-S", str(SCRIPT), "--event", event,
                               "--scope", scope, *extra], capture_output=True, text=True, timeout=15)

    def select(self, event, scope="windows-linux"):
        result = self.invoke(event, scope)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_push_and_pull_request_retain_every_declared_native_and_install_case(self):
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                result = self.select(event)
                self.assertEqual({row["platform"] for row in result["posix"]["include"]},
                                 {"linux-x64", "linux-arm64"})
                self.assertEqual({row["os"] for row in result["universal_posix_build"]["include"]},
                                 {"linux"})
                self.assertEqual({row["case"] for row in result["universal_posix_install"]["include"]},
                                 {"linux-x64-deb", "linux-arm64-deb", "linux-x64-tar", "linux-arm64-tar"})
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
        result = self.select("workflow_dispatch", "all")
        self.assertFalse(result["publication_allowed"])
        self.assertEqual(len(result["posix"]["include"]), 4)

    def test_retired_platform_diagnostics_cannot_replace_the_current_release_scope(self):
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                result = self.invoke(event, "all")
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
