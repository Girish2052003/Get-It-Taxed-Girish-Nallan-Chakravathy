"""Plan or atomically remove remote branches already contained by tested main."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


MAIN = "refs/heads/main"
SHA = re.compile(r"[0-9a-f]{40}")
AUDIT_MERGE_093 = "85cd089076083be61b697df3ae1acfbdea13b330"
AUDIT_TIP_093 = "4659aae8fe8b0e4498d3ed5f6086a2ab11f6efce"
AUDIT_REF_093 = "refs/heads/codex/audit-completion-0.9.3"
DELIVERY_REF_093 = "refs/heads/codex/verified-delivery-093"


class CleanupError(RuntimeError):
    """The cleanup could not establish its safety conditions."""


def git(repo, *args, check=True):
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args], text=True, capture_output=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=180, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CleanupError(f"Git could not finish {args[0]}.") from exc
    if check and result.returncode:
        # Remote error text can contain configured URLs and credentials.
        raise CleanupError(f"Git {args[0]} failed with status {result.returncode}.")
    return result


def validated_heads(repo, heads):
    if not isinstance(heads, dict) or MAIN not in heads:
        raise CleanupError("The head inventory must include refs/heads/main.")
    for ref, sha in heads.items():
        if (not isinstance(ref, str) or not ref.startswith("refs/heads/")
                or git(repo, "check-ref-format", ref, check=False).returncode
                or not isinstance(sha, str) or not SHA.fullmatch(sha)):
            raise CleanupError("The head inventory contains an invalid branch identity.")
    return heads


def remote_heads(repo, remote):
    output = git(repo, "ls-remote", "--refs", "--heads", "--", remote).stdout
    heads = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 2 or fields[1] in heads:
            raise CleanupError("Git returned an invalid or duplicate remote head.")
        heads[fields[1]] = fields[0]
    return validated_heads(repo, heads)


def verify_main(heads, expected_main):
    if heads[MAIN] != expected_main:
        raise CleanupError("Remote main no longer equals the exact tested commit.")


def cleanup(repo, remote, expected_main, *, apply=False, audited_heads=None, require_only_main=False):
    """Return a receipt for a plan or attempt; never push outside apply mode."""
    proof = {
        "schema": 1, "mode": "verify" if require_only_main else "apply" if apply else "plan", "passed": False,
        "tested_main": expected_main, "started_at": datetime.now(timezone.utc).isoformat(),
        "verified_ancestors": {}, "deletion_attempted": False, "only_main_verified": False,
    }
    try:
        if apply and require_only_main:
            raise CleanupError("The publication check must not request deletion.")
        if not isinstance(expected_main, str) or not SHA.fullmatch(expected_main):
            raise CleanupError("A full tested main commit SHA is required.")
        if not isinstance(remote, str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", remote):
            raise CleanupError("Use the name of a configured Git remote.")
        fetch_urls = git(repo, "remote", "get-url", "--all", remote).stdout.splitlines()
        push_urls = git(repo, "remote", "get-url", "--push", "--all", remote).stdout.splitlines()
        if len(fetch_urls) != 1 or push_urls != fetch_urls:
            raise CleanupError("The configured fetch and push endpoints must be the same single remote.")
        observed = remote_heads(repo, remote)
        proof["observed_heads"] = observed
        verify_main(observed, expected_main)
        if audited_heads is not None and validated_heads(repo, audited_heads) != observed:
            raise CleanupError("Remote branches differ from the audited head inventory.")
        candidates = sorted(ref for ref in observed if ref != MAIN)
        proof["deletion_candidates"] = {ref: observed[ref] for ref in candidates}
        if require_only_main and candidates:
            raise CleanupError("Publication requires the sole tested main branch; cleanup has not established it.")
        if candidates:
            # Fetch immutable objects by their advertised IDs only. An empty
            # refmap and no FETCH_HEAD prevent changing the caller's refs.
            git(repo, "fetch", "--no-tags", "--no-prune", "--no-write-fetch-head", "--no-auto-maintenance",
                "--refmap=", remote, *sorted(set(observed.values())))
            for ref in candidates:
                result = git(repo, "merge-base", "--is-ancestor", observed[ref], expected_main, check=False)
                if result.returncode == 1:
                    raise CleanupError(f"{ref} has commits outside the tested main.")
                if result.returncode:
                    raise CleanupError(f"Could not verify the ancestry of {ref}.")
                proof["verified_ancestors"][ref] = observed[ref]
        before = remote_heads(repo, remote)
        proof["heads_before_apply"] = before
        verify_main(before, expected_main)
        if before != observed:
            raise CleanupError("Remote branches changed after ancestry verification.")
        if apply and candidates:
            proof["deletion_attempted"] = True
            try:
                git(repo, "push", "--atomic", "--no-follow-tags", *(f"--force-with-lease={ref}:{observed[ref]}" for ref in candidates),
                    remote, *(f":{ref}" for ref in candidates))
            finally:
                # A nonzero push can still represent an ambiguous transport
                # result. Observe remote state before reporting the failure.
                try:
                    proof["heads_after_apply"] = remote_heads(repo, remote)
                except CleanupError:
                    proof["heads_after_apply"] = None
        if apply or not candidates:
            after = proof.get("heads_after_apply")
            if after is None:
                after = remote_heads(repo, remote)
                proof["heads_after_apply"] = after
            verify_main(after, expected_main)
            if set(after) != {MAIN}:
                raise CleanupError("The remote still advertises branches other than tested main.")
            proof["only_main_verified"] = True
        proof["passed"] = True
    except CleanupError as exc:
        proof["error"] = str(exc)
    finally:
        proof["finished_at"] = datetime.now(timezone.utc).isoformat()
    return proof


def retire_candidate(repo, remote, tested_main, candidate):
    """Retire only the named, unchanged second parent of the tested merge.

    A different branch, a new commit, or an unrelated merge must be reviewed
    separately. A rerun after successful cleanup performs only the read check.
    """
    if candidate == MAIN or not candidate.startswith("refs/heads/"):
        raise CleanupError("Choose a single release branch distinct from main.")
    heads = remote_heads(repo, remote)
    verify_main(heads, tested_main)
    if heads == {MAIN: tested_main}:
        return cleanup(repo, remote, tested_main, require_only_main=True)
    if set(heads) != {MAIN, candidate}:
        raise CleanupError("Other work is present. Leave every branch in place.")
    parents = git(repo, "rev-list", "--parents", "-n", "1", tested_main).stdout.split()
    if len(parents) != 3 or parents[0] != tested_main or parents[2] != heads[candidate]:
        raise CleanupError("The release branch is not the exact merged head of the tested commit.")
    return cleanup(repo, remote, tested_main, apply=True, audited_heads=heads)


def retire_093_candidates(repo, remote, tested_main):
    """Retire the two reviewed Windows 0.9.3 heads after the follow-up merge.

    Both merges must be intact. GitHub may already have retired either ref.
    Any remaining ref must still point to its own exact merged commit.
    """
    heads = remote_heads(repo, remote)
    verify_main(heads, tested_main)
    if heads == {MAIN: tested_main}:
        return cleanup(repo, remote, tested_main, require_only_main=True)
    if set(heads) - {MAIN, AUDIT_REF_093, DELIVERY_REF_093}:
        raise CleanupError("Other work is present. Leave every branch in place.")
    delivery = git(repo, "rev-list", "--parents", "-n", "1", tested_main).stdout.split()
    if len(delivery) != 3 or delivery[:2] != [tested_main, AUDIT_MERGE_093]:
        raise CleanupError("Expected the delivery merge directly on the reviewed audit merge.")
    audit = git(repo, "rev-list", "--parents", "-n", "1", AUDIT_MERGE_093).stdout.split()
    if len(audit) != 3 or audit[0] != AUDIT_MERGE_093 or audit[2] != AUDIT_TIP_093:
        raise CleanupError("The audit merge does not match the reviewed release head.")
    delivery_tip = delivery[2]
    if delivery_tip == AUDIT_MERGE_093 or git(
            repo, "merge-base", "--is-ancestor", AUDIT_MERGE_093, delivery_tip, check=False).returncode:
        raise CleanupError("The delivery head must build on the reviewed audit merge.")
    for ref, tip in ((AUDIT_REF_093, AUDIT_TIP_093), (DELIVERY_REF_093, delivery_tip)):
        if ref in heads and heads[ref] != tip:
            raise CleanupError("A release branch differs from its exact merged head.")
    return cleanup(repo, remote, tested_main, apply=True, audited_heads=heads)


def load_audited_heads(path):
    if path is None:
        return None
    with path.open(encoding="utf-8") as handle:
        raw = handle.read(2 * 1024**2 + 1)
    if len(raw) > 2 * 1024**2:
        raise CleanupError("The audited head inventory exceeds its size limit.")

    def unique_keys(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise CleanupError("The audited head inventory has duplicate keys.")
        return result

    data = json.loads(raw, object_pairs_hook=unique_keys)
    if not isinstance(data, dict):
        raise CleanupError("The audited head inventory must be a JSON object.")
    heads = data.get("observed_heads", data)
    if not isinstance(heads, dict):
        raise CleanupError("The audited head inventory has no observed head mapping.")
    return heads


def write_receipt(path, receipt):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".cleanup-receipt-", dir=path.parent) as temp:
        staging = Path(temp) / path.name
        staging.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(staging, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--tested-main", required=True, help="Exact commit that passed the required main gates")
    parser.add_argument("--audited-heads", type=Path, help="Optional previous plan receipt or exact ref-to-SHA JSON mapping")
    parser.add_argument("--receipt", type=Path, help="Write the JSON receipt in addition to stdout")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Apply atomically leased deletions after all checks")
    mode.add_argument("--require-only-main", action="store_true", help="Read-only publication check: fail if any other branch exists")
    args = parser.parse_args(argv)
    try:
        audited = load_audited_heads(args.audited_heads)
        proof = cleanup(args.repo, args.remote, args.tested_main, apply=args.apply, audited_heads=audited,
                        require_only_main=args.require_only_main)
    except (OSError, ValueError, CleanupError) as exc:
        proof = {"schema": 1, "mode": "verify" if args.require_only_main else "apply" if args.apply else "plan",
                 "passed": False, "tested_main": args.tested_main, "error": str(exc)}
    if args.receipt:
        write_receipt(args.receipt, proof)
    print(json.dumps(proof, indent=2, sort_keys=True))
    return 0 if proof["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
