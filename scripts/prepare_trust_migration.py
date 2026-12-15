"""Reconstruct acceptance-only signed updates from exact native workflow artifacts.

The private signing key remains outside CI. This gate consumes only public
metadata, signatures and native artifacts, retaining the final v1 update chain.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from acceptance_artifacts import verify as verify_acceptance
from published_release_history import release_platform_directories
from combine_update_feeds import update_asset, portable_asset
from rebuild_update import rebuild
from release_trust import LEGACY_FINAL_VERSION, acceptance_version, require_legacy_feed_preserved


def require_acceptance_run(run, source_commit, *, repository=None):
    run_head = run.get("head_sha")
    if (not isinstance(source_commit, str) or not re.fullmatch(r"[0-9a-f]{40}", source_commit)
            or not isinstance(run_head, str) or not re.fullmatch(r"[0-9a-f]{40}", run_head)
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or run.get("path") != ".github/workflows/trust-migration-acceptance.yml"
            or run.get("event") not in {"workflow_dispatch", "workflow_run"}
            or run.get("head_branch") != "main"):
        raise ValueError("The declared acceptance build is not a successful exact-source native workflow.")
    if run_head == source_commit:
        return
    # workflow_run uses the default branch's event revision, while checkout
    # deliberately builds the triggering candidate. A later manual dispatch
    # likewise may run after publisher-only metadata has advanced main.
    # Admit that distinction only after comparing the actual fetched trees;
    # the artifact stamp below still binds the exact original candidate.
    if repository is None:
        raise ValueError("The declared acceptance build is not a successful exact-source native workflow: its run head needs a checked source tree.")
    try:
        subprocess.run(["git", "fetch", "--depth=1", "origin", source_commit, run_head],
                       cwd=repository, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(["git", "diff", "--quiet", "--exit-code", source_commit, run_head,
                        "--", ".", ":!publisher", ":!updates"], cwd=repository, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as exc:
        raise ValueError("The declared acceptance build is not a successful exact-source native workflow: its fetched run head changes release inputs.") from exc


def prepare(root, directory, version, repository):
    root, directory = Path(root).resolve(), Path(directory).resolve()
    if not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("An exact GitHub repository is required.")
    require_legacy_feed_preserved(root)
    metadata = root / "publisher" / ("v" + version)
    value = json.loads((metadata / "trust-migration.json").read_text())
    current = acceptance_version(version)
    if (value.get("schema") != 1 or value.get("production_version") != version
            or value.get("acceptance_version") != current or value.get("acceptance_only") is not True
            or type(value.get("workflow_run_id")) is not int or value["workflow_run_id"] <= 0
            or not re.fullmatch(r"[0-9a-f]{40}", str(value.get("source_commit")))):
        raise ValueError("Publisher migration metadata requires an exact acceptance-only native build identity.")
    run = json.loads(subprocess.check_output(["gh", "api", f"repos/{repository}/actions/runs/{value['workflow_run_id']}"], text=True))
    require_acceptance_run(run, value["source_commit"], repository=root)
    subprocess.run(["git", "fetch", "--depth=1", "origin", value["source_commit"]], cwd=root, check=True)
    subprocess.run(["git", "diff", "--exit-code", value["source_commit"], "HEAD", "--", ".", ":!publisher", ":!updates"], cwd=root, check=True)
    candidate_receipt = (directory / "BUILD-RECEIPT.txt").read_text().splitlines()
    if "Source commit: " + value["source_commit"] not in candidate_receipt:
        raise ValueError("Production and acceptance-only native builds do not share the exact candidate source commit.")
    key = (root / "engine/getittaxed/release-public-key.txt").read_text().strip()
    receipts = []
    for platform, relative in release_platform_directories(version).items():
        target = directory / ("acceptance-" + platform)
        subprocess.run(["gh", "run", "download", str(value["workflow_run_id"]), "--repo", repository,
                        "--name", "Trust-acceptance-" + platform, "--dir", str(target)], check=True)
        receipt = verify_acceptance(target, root, value["source_commit"], version, platform)
        rebuild(target / portable_asset(current, platform), metadata / ("acceptance-v" + current) / relative,
                directory / update_asset(current, platform), key)
        receipts.append(receipt)
    # These are already public old-key signed releases. Re-downloading them
    # keeps the full original upgrade matrix executable without the old secret.
    for platform in release_platform_directories(version):
        subprocess.run(["gh", "release", "download", "v" + LEGACY_FINAL_VERSION, "--repo", repository,
                        "--pattern", update_asset(LEGACY_FINAL_VERSION, platform), "--dir", str(directory)], check=True)
    result = {"schema": 1, "passed": True, "production_version": version, "acceptance_only_version": current,
              "source_commit": value["source_commit"], "workflow_run_id": value["workflow_run_id"],
              "artifacts": receipts, "private_key_in_ci": False, "legacy_feed_unchanged": True}
    (directory / "trust-acceptance-source-validation.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY"), required=False)
    args = parser.parse_args()
    result = prepare(args.root, args.directory, args.version, args.repository)
    print(json.dumps({key: result[key] for key in ("passed", "source_commit", "production_version", "acceptance_only_version")}))
