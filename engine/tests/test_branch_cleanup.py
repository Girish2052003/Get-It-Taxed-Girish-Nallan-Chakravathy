"""Use isolated real Git refs to verify cleanup leases and ancestry."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import delete_merged_branches as branch_cleanup


class BranchCleanupTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.remote = self.root / "remote.git"
        self.repo = self.root / "workspace"
        self.git(self.root, "init", "--bare", "--initial-branch=main", self.remote)
        self.git(self.root, "init", "--initial-branch=main", self.repo)
        self.git(self.repo, "remote", "add", "origin", self.remote)
        self.git(self.repo, "commit", "--allow-empty", "-m", "Original")
        self.base = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "commit", "--allow-empty", "-m", "Integrated")
        self.main = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "push", "origin", "main")

    def git(self, repo, *args):
        process = subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=Branch Test",
             "-c", "user.email=branch-test@example.invalid", *map(str, args)],
            check=True, text=True, capture_output=True,
        )
        return process.stdout.strip()

    def ref(self, name, sha):
        self.git(self.remote, "update-ref", name, sha)

    def heads(self):
        return branch_cleanup.remote_heads(self.repo, "origin")

    def cleanup(self, **options):
        expected = options.pop("expected_main", self.main)
        return branch_cleanup.cleanup(self.repo, "origin", expected, **options)

    def release_merges(self, *, unrelated_delivery=False):
        def commit(title, *parents):
            args = [arg for parent in parents for arg in ("-p", parent)]
            return self.git(self.repo, "commit-tree", "HEAD^{tree}", *args, "-m", title)

        audit_tip = commit("Audit", self.main)
        audit_merge = commit("Merge audit", self.main, audit_tip)
        delivery_tip = commit("Delivery", self.main if unrelated_delivery else audit_merge)
        self.main = commit("Merge delivery", audit_merge, delivery_tip)
        self.git(self.repo, "push", "origin", f"{self.main}:refs/heads/main")
        # Substitute the two immutable release IDs with this isolated Git history.
        self.enterContext(patch.object(branch_cleanup, "AUDIT_MERGE_093", audit_merge))
        self.enterContext(patch.object(branch_cleanup, "AUDIT_TIP_093", audit_tip))
        return {branch_cleanup.AUDIT_REF_093: audit_tip, branch_cleanup.DELIVERY_REF_093: delivery_tip}

    def retire_release(self):
        return branch_cleanup.retire_093_candidates(self.repo, "origin", self.main)

    def test_release_cleanup_accepts_only_exact_merged_heads_or_already_retired(self):
        refs = self.release_merges()
        for remaining in (refs, *({ref: tip} for ref, tip in refs.items()), {}):
            with self.subTest(remaining=remaining):
                for ref, tip in remaining.items():
                    self.ref(ref, tip)
                result = self.retire_release()
                self.assertTrue(result["passed"], result)
                self.assertTrue(result["only_main_verified"])
                self.assertEqual(result["deletion_attempted"], bool(remaining))
                self.assertEqual(result["verified_ancestors"], remaining)
                self.assertEqual({"refs/heads/main": self.main}, self.heads())

    def test_release_cleanup_rejects_moved_merged_heads_and_unrelated_branches(self):
        refs = self.release_merges()
        for changed in (*refs, "refs/heads/another-review"):
            with self.subTest(changed=changed):
                for ref, tip in refs.items():
                    self.ref(ref, tip)
                self.ref(changed, self.base)
                before = self.heads()
                with self.assertRaises(branch_cleanup.CleanupError):
                    self.retire_release()
                self.assertEqual(before, self.heads())

    def test_release_cleanup_rejects_wrong_merge_chain_even_after_one_retirement(self):
        refs = self.release_merges()
        self.ref(branch_cleanup.DELIVERY_REF_093, refs[branch_cleanup.DELIVERY_REF_093])
        before = self.heads()
        for pin in ("AUDIT_MERGE_093", "AUDIT_TIP_093"):
            with self.subTest(pin=pin), patch.object(branch_cleanup, pin, self.base):
                with self.assertRaises(branch_cleanup.CleanupError):
                    self.retire_release()
                self.assertEqual(before, self.heads())

    def test_release_cleanup_rejects_unrelated_delivery_with_exact_second_parent(self):
        for ref, tip in self.release_merges(unrelated_delivery=True).items():
            self.ref(ref, tip)
        before = self.heads()
        with self.assertRaisesRegex(branch_cleanup.CleanupError, "must build on"):
            self.retire_release()
        self.assertEqual(before, self.heads())

    def test_release_cleanup_rechecks_inventory_before_issuing_leased_push(self):
        for ref, tip in self.release_merges().items():
            self.ref(ref, tip)
        original = branch_cleanup.cleanup

        def race(*args, **kwargs):
            self.ref(branch_cleanup.DELIVERY_REF_093, self.base)
            return original(*args, **kwargs)

        with patch.object(branch_cleanup, "cleanup", side_effect=race):
            result = self.retire_release()
        self.assertFalse(result["passed"])
        self.assertFalse(result["deletion_attempted"])
        self.assertIn("audited head inventory", result["error"])
        self.assertEqual(self.base, self.heads()[branch_cleanup.DELIVERY_REF_093])
        self.assertIn(branch_cleanup.AUDIT_REF_093, self.heads())

    def test_only_the_unchanged_tested_second_parent_may_be_retired(self):
        ref = "refs/heads/candidate"
        def retire():
            return branch_cleanup.retire_candidate(self.repo, "origin", self.main, ref)
        self.ref(ref, self.base)
        with self.assertRaises(branch_cleanup.CleanupError):
            retire()
        self.git(self.repo, "checkout", "-b", "candidate", self.base)
        self.git(self.repo, "commit", "--allow-empty", "-m", "Release")
        branch = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "checkout", "main")
        self.git(self.repo, "merge", "--no-ff", "candidate", "-m", "Tested merge")
        self.main = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "push", "origin", "main")
        # Even a merged ancestor is not the exact approved release branch.
        with self.assertRaises(branch_cleanup.CleanupError):
            retire()
        self.ref(ref, branch)
        self.ref("refs/heads/other", self.base)
        before = self.heads()
        with self.assertRaises(branch_cleanup.CleanupError):
            retire()
        self.assertEqual(before, self.heads())
        self.git(self.remote, "update-ref", "-d", "refs/heads/other", self.base)
        proof = retire()
        self.assertTrue(proof["passed"], proof)
        self.assertEqual({ref: branch}, proof["deletion_candidates"])
        self.assertEqual({"refs/heads/main": self.main}, self.heads())
        self.assertFalse(retire()["deletion_attempted"])

    def test_plan_changes_no_local_refs_fetch_head_or_remote_heads(self):
        ref = "refs/heads/work/ready"
        self.ref(ref, self.base)
        fetch_file = self.repo / ".git/FETCH_HEAD"
        old_fetch = fetch_file.read_bytes() if fetch_file.exists() else None
        before = self.git(self.repo, "show-ref")
        result = self.cleanup()
        self.assertTrue(result["passed"], result)
        self.assertFalse(result["deletion_attempted"])
        self.assertEqual({ref: self.base}, result["verified_ancestors"])
        self.assertEqual(before, self.git(self.repo, "show-ref"))
        self.assertEqual(old_fetch, fetch_file.read_bytes() if fetch_file.exists() else None)
        self.assertEqual(self.base, self.heads()[ref])

    def test_publication_check_rejects_even_merged_branches_without_deleting_them(self):
        self.ref("refs/heads/merged", self.base)
        before = self.heads()
        proof = self.cleanup(require_only_main=True)
        self.assertEqual(proof["mode"], "verify")
        self.assertFalse(proof["passed"])
        self.assertFalse(proof["deletion_attempted"])
        self.assertIn("sole tested main", proof["error"])
        self.assertEqual(before, self.heads())
        self.assertFalse(self.cleanup(apply=True, require_only_main=True)["passed"])

    def test_publication_check_requires_exact_main_after_successful_cleanup(self):
        self.ref("refs/heads/merged", self.base)
        self.assertTrue(self.cleanup(apply=True)["passed"])
        proof = self.cleanup(require_only_main=True)
        self.assertTrue(proof["passed"], proof)
        self.assertTrue(proof["only_main_verified"])
        self.assertFalse(proof["deletion_attempted"])
        self.assertEqual({"refs/heads/main": self.main}, proof["heads_after_apply"])
        self.assertFalse(self.cleanup(require_only_main=True, expected_main=self.base)["passed"])

    def test_publication_check_rejects_a_new_branch_during_its_read(self):
        original = branch_cleanup.remote_heads
        calls = []

        def observe(repo, remote):
            calls.append(None)
            if len(calls) == 2:
                self.ref("refs/heads/concurrent", self.main)
            return original(repo, remote)

        with patch.object(branch_cleanup, "remote_heads", side_effect=observe):
            proof = self.cleanup(require_only_main=True)
        self.assertFalse(proof["passed"])
        self.assertFalse(proof["deletion_attempted"])
        self.assertEqual(self.main, self.heads()["refs/heads/concurrent"])

    def test_pinned_commits_can_be_fetched_without_creating_tracking_refs(self):
        unknown = self.root / "no-objects"
        self.git(self.root, "init", "--initial-branch=main", unknown)
        self.git(unknown, "remote", "add", "origin", self.remote)
        ref = "refs/heads/work/ready"
        self.ref(ref, self.base)
        result = branch_cleanup.cleanup(unknown, "origin", self.main)
        self.assertTrue(result["passed"], result)
        self.assertEqual({ref: self.base}, result["verified_ancestors"])
        self.assertEqual("", self.git(unknown, "for-each-ref"))
        self.assertFalse((unknown / ".git/FETCH_HEAD").exists())

    def test_apply_deletes_nested_branch_and_preserves_tag(self):
        ref = "refs/heads/work/nested/ready"
        self.ref(ref, self.base)
        self.ref("refs/tags/v1.0", self.base)
        result = self.cleanup(apply=True, audited_heads=self.heads())
        self.assertTrue(result["passed"], result)
        self.assertTrue(result["deletion_attempted"])
        self.assertTrue(result["only_main_verified"])
        self.assertEqual({"refs/heads/main": self.main}, self.heads())
        self.assertEqual(self.base, self.git(self.remote, "rev-parse", "refs/tags/v1.0"))

    def test_nonancestor_rejects_all_deletions(self):
        unmerged = self.git(self.repo, "commit-tree", "HEAD^{tree}", "-p", self.base, "-m", "Unmerged")
        self.git(self.repo, "push", "origin", f"{unmerged}:refs/heads/unfinished")
        self.ref("refs/heads/ready", self.base)
        before = self.heads()
        result = self.cleanup(apply=True)
        self.assertFalse(result["passed"])
        self.assertIn("outside the tested main", result["error"])
        self.assertEqual(before, self.heads())

    def test_moved_main_rejects_before_deletion(self):
        self.ref("refs/heads/ready", self.base)
        result = self.cleanup(expected_main=self.base, apply=True)
        self.assertFalse(result["passed"])
        self.assertIn("exact tested commit", result["error"])
        self.assertFalse(result["deletion_attempted"])
        self.assertIn("refs/heads/ready", self.heads())

    def test_main_moved_at_push_fails_the_postcondition(self):
        self.ref("refs/heads/ready", self.base)
        newer = self.git(self.repo, "commit-tree", "HEAD^{tree}", "-p", self.main, "-m", "New main")
        original = branch_cleanup.git

        def git(repo, *args, **kwargs):
            if args[0] == "push":
                self.git(self.repo, "push", "origin", f"{newer}:refs/heads/main")
            return original(repo, *args, **kwargs)

        with patch.object(branch_cleanup, "git", side_effect=git):
            proof = self.cleanup(apply=True)
        self.assertTrue(proof["deletion_attempted"])
        self.assertFalse(proof["passed"])
        self.assertFalse(proof["only_main_verified"])
        self.assertEqual({"refs/heads/main": newer}, proof["heads_after_apply"])

    def test_stale_one_lease_preserves_both_branches(self):
        first, second = "refs/heads/ready/first", "refs/heads/ready/second"
        self.ref(first, self.base)
        self.ref(second, self.base)
        original = branch_cleanup.git

        def git(repo, *args, **kwargs):
            if args[0] == "push":
                self.ref(second, self.main)
            return original(repo, *args, **kwargs)

        with patch.object(branch_cleanup, "git", side_effect=git):
            result = self.cleanup(apply=True)
        self.assertFalse(result["passed"])
        self.assertTrue(result["deletion_attempted"])
        self.assertEqual(self.base, result["heads_after_apply"][first])
        self.assertEqual(self.main, result["heads_after_apply"][second])

    def test_new_branch_at_push_is_preserved_and_blocks_sole_main(self):
        self.ref("refs/heads/ready", self.base)
        original = branch_cleanup.git

        def git(repo, *args, **kwargs):
            if args[0] == "push":
                self.ref("refs/heads/new-work", self.main)
            return original(repo, *args, **kwargs)

        with patch.object(branch_cleanup, "git", side_effect=git):
            result = self.cleanup(apply=True)
        self.assertFalse(result["passed"])
        self.assertIn("still advertises branches", result["error"])
        self.assertEqual(self.main, result["heads_after_apply"]["refs/heads/new-work"])

    def test_audited_inventory_rejects_new_and_moved_branches(self):
        self.ref("refs/heads/reviewed", self.base)
        audited = self.heads()
        for changed in ("refs/heads/unexpected", "refs/heads/reviewed"):
            with self.subTest(changed=changed):
                self.ref(changed, self.main)
                result = self.cleanup(apply=True, audited_heads=audited)
                self.assertFalse(result["passed"])
                self.assertIn("audited head inventory", result["error"])
                self.assertFalse(result["deletion_attempted"])

    def test_only_main_is_idempotent(self):
        for apply in (False, True):
            with self.subTest(apply=apply):
                result = self.cleanup(apply=apply)
                self.assertTrue(result["passed"], result)
                self.assertTrue(result["only_main_verified"])
                self.assertEqual({}, result["deletion_candidates"])
                self.assertFalse(result["deletion_attempted"])

    def test_distinct_push_endpoint_is_rejected(self):
        self.git(self.repo, "remote", "set-url", "--push", "origin", self.root / "elsewhere.git")
        result = self.cleanup(apply=True)
        self.assertFalse(result["passed"])
        self.assertIn("same single remote", result["error"])
        self.assertFalse(result["deletion_attempted"])

    def test_invalid_audit_receipt_does_not_disable_pin(self):
        path = self.root / "audit.json"
        path.write_text(json.dumps({"observed_heads": None}), encoding="utf-8")
        with self.assertRaisesRegex(branch_cleanup.CleanupError, "no observed head"):
            branch_cleanup.load_audited_heads(path)


if __name__ == "__main__":
    unittest.main()
