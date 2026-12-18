"""Run the Linux publisher's gates against an isolated Git remote."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "Linux publisher requires a POSIX shell")
class FeedPublicationGate(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.remote, self.repo = root / "remote.git", root / "work"
        self.git(root, "init", "--bare", "--initial-branch=main", self.remote)
        self.git(root, "init", "--initial-branch=main", self.repo)
        self.git(self.repo, "remote", "add", "origin", self.remote)
        self.git(self.repo, "commit", "--allow-empty", "-m", "Original")
        self.base = self.git(self.repo, "rev-parse", "HEAD")
        (self.repo / "scripts").mkdir()
        for name in ("delete_merged_branches.py", "release_trust.py", "published_release_history.py"):
            shutil.copy(ROOT / "scripts" / name, self.repo / "scripts")
        (self.repo / "packaging").mkdir()
        (self.repo / "packaging/published-clients.json").write_text('{"schema":1,"releases":[{"version":"0.1.0","portables":{"win-x64":{"asset":"GetItTaxed-0.1.0-Windows-x64.zip","sha256":"' + '1' * 64 + '"}}}]}')
        (self.repo / "updates").mkdir()
        (self.repo / "updates/stable.json").write_text('{"synthetic_original_key_feed":"preserve exact bytes"}\n')
        feed = self.repo / "publisher/v0.6.0/feed.json"
        feed.parent.mkdir(parents=True)
        feed.write_text('{"test": true}\n')
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-m", "Tested publisher inputs")
        self.tested = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "push", "origin", "main")

    @staticmethod
    def git(repo, *args):
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=Feed test", "-c",
             "user.email=feed@example.invalid", *map(str, args)],
            capture_output=True, text=True, check=True,
        ).stdout.strip()

    def activate(self, version="0.6.0"):
        workflow = (ROOT / ".github/workflows/publish-update.yml").read_text()
        step = workflow.split("      - name: Activate feed after published asset verification\n", 1)[1]
        block = step.split("        run: |\n", 1)[1]
        lines = []
        for line in block.splitlines():
            if line.strip() and not line.startswith("          "):
                break
            lines.append(line)
        return subprocess.run(
            ["bash", "-eo", "pipefail", "-c", textwrap.dedent("\n".join(lines))],
            cwd=self.repo, capture_output=True, text=True,
            env={**os.environ, "VERSION": version, "TESTED_MAIN": self.tested, "ORIGINAL_MAIN": self.base},
        )

    def test_exact_tested_parent_can_publish_feed(self):
        result = self.activate()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(self.tested, self.git(self.remote, "rev-parse", "refs/heads/main^"))
        self.assertEqual('{"test": true}', self.git(self.remote, "show", "refs/heads/main:updates/stable-v2.json"))
        self.assertEqual('{"synthetic_original_key_feed":"preserve exact bytes"}',
                         self.git(self.remote, "show", "refs/heads/main:updates/stable.json"))

    def test_receipts_must_come_from_the_successful_build_attempt(self):
        workflow = (ROOT / ".github/workflows/publish-update.yml").read_text()
        block = workflow.split("> tested/patch-run.json\n", 1)[1].split("      - name:", 1)[0]
        (self.repo / "tested").mkdir()
        (self.repo / "committed").mkdir()
        source = "4" * 40
        for name in ("BUILD-RECEIPT.txt", "SHA256SUMS.txt", "universal-build.json",
                     "installed-assessment.json", "universal-acceptance.json",
                     "bounded-workbook-checks.json", "workbook-coverage-smt.json"):
            for folder in ("tested", "committed"):
                (self.repo / folder / name).write_text(name)
        def run(version, attempt):
            for folder in ("tested", "committed"):
                (self.repo / folder / "patch-validation.json").write_text(json.dumps(
                    {"source": source, "run": 517, "version": version}))
            path = "windows.yml" if version == "0.9.3" else "windows-091-release.yml"
            (self.repo / "tested/patch-run.json").write_text(json.dumps({
                "head_sha": source, "repository": {"full_name": "test/repo"}, "head_branch": "main",
                "path": ".github/workflows/" + path, "status": "completed", "conclusion": "success",
                "id": 517, "run_attempt": attempt}))
            return subprocess.run(["bash", "-eo", "pipefail", "-c",
                'gh() { echo "$*"; }\nrun=517\n' + textwrap.dedent(block)],
                cwd=self.repo, capture_output=True, text=True,
                env={**os.environ, "VERSION": version, "GH_REPO": "test/repo"})
        for version, attempt, suffix in (("0.9.2", 2, ""), ("0.9.3", 1, "-1"), ("0.9.3", 3, "-3")):
            result = run(version, attempt)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("run download 517 -R test/repo -n Offline-signing-receipts" +
                             suffix + " -D committed", result.stdout.strip())
        for invalid in (None, True, 0, -1, "2"):
            result = run("0.9.3", invalid)
            self.assertNotEqual(0, result.returncode)
            self.assertNotIn("run download", result.stdout)
        (self.repo / "committed/installed-assessment.json").write_text("different run")
        self.assertNotEqual(0, run("0.9.3", 3).returncode)

    def test_transition_and_next_patch_use_different_publication_channels(self):
        for version in ("0.9.0", "0.9.1", "0.9.2", "0.9.3"):
            feed = self.repo / "publisher" / ("v" + version) / "feed.json"
            feed.parent.mkdir(parents=True)
            feed.write_text('{"test": "' + version + '"}\n')
            self.git(self.repo, "add", ".")
            self.git(self.repo, "commit", "-m", "Checked fixture " + version)
            self.tested = self.git(self.repo, "rev-parse", "HEAD")
            self.git(self.repo, "push", "origin", "main")
            result = self.activate(version)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual('{"test": "0.9.0"}', self.git(self.remote, "show", "refs/heads/main:updates/stable-v2.json"))
            self.assertEqual(feed.read_text().strip(), self.git(self.remote, "show", "refs/heads/main:updates/stable-v3.json"))

    def test_rewind_after_check_keeps_remote_at_rewound_commit(self):
        hook = self.repo / ".git/hooks/post-commit"
        hook.write_text('#!/bin/sh\ngit --git-dir="$(git remote get-url origin)" update-ref '
                        'refs/heads/main "$ORIGINAL_MAIN" "$TESTED_MAIN"\n')
        hook.chmod(0o755)
        result = self.activate()
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(self.base, self.git(self.remote, "rev-parse", "refs/heads/main"))
        self.assertEqual(self.tested, self.git(self.repo, "rev-parse", "HEAD^"))
        self.assertIn("stale info", result.stderr)

    def test_patch_cannot_overwrite_an_unexpected_v3_feed(self):
        for version in ("0.9.1", "0.9.2", "0.9.3"):
            path = self.repo / "publisher" / ("v" + version) / "feed.json"
            path.parent.mkdir(parents=True)
            path.write_text('{"test": "' + version + '"}\n')
        (self.repo / "updates/stable-v3.json").write_text('{"test":"foreign"}\n')
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-m", "Unrecognized feed")
        self.tested = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "push", "origin", "main")
        for version in ("0.9.2", "0.9.3"):
            with self.subTest(version=version):
                self.assertNotEqual(0, self.activate(version).returncode)
        self.assertEqual(self.tested, self.git(self.remote, "rev-parse", "refs/heads/main"))
        self.assertEqual('{"test":"foreign"}', self.git(self.remote, "show", "refs/heads/main:updates/stable-v3.json"))

    def test_unrelated_local_checkout_cannot_publish(self):
        self.git(self.repo, "commit", "--allow-empty", "-m", "Untested local change")
        result = self.activate()
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(self.tested, self.git(self.remote, "rev-parse", "refs/heads/main"))


    def test_audit_release_cannot_jump_from_091_to_093(self):
        for version in ("0.9.1", "0.9.2", "0.9.3"):
            feed = self.repo / "publisher" / ("v" + version) / "feed.json"
            feed.parent.mkdir(parents=True)
            feed.write_text('{"test": "' + version + '"}\n')
        (self.repo / "updates/stable-v3.json").write_bytes((self.repo / "publisher/v0.9.1/feed.json").read_bytes())
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-m", "Unactivated predecessor")
        self.tested = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "push", "origin", "main")
        self.assertNotEqual(0, self.activate("0.9.3").returncode)
        self.assertEqual(self.tested, self.git(self.remote, "rev-parse", "refs/heads/main"))
