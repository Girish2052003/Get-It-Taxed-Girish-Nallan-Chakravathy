#!/usr/bin/env python3
"""Bind installer-only diagnostics to one exact existing native assembly run.

A failed source workflow remains failed. Successful assembly artifacts may be
tested independently, but this tool does not authorize or publish a release.
GitHub API authentication is supplied to gh through the CI environment only.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess


ASSEMBLIES = {
    "Assemble universal installer": "GetItTaxed-Universal",
    "Assemble universal Linux installers": "GetItTaxed-Universal-linux",
    "Assemble universal macOS installers": "GetItTaxed-Universal-osx",
}


def validate_source(run, jobs, artifacts, *, repository, run_id, source_sha, diagnostic_sha):
    if (type(run_id) is not int or run_id <= 0 or
            not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or
            any(not re.fullmatch(r"[0-9a-f]{40}", value) for value in (source_sha, diagnostic_sha))):
        raise ValueError("An exact repository, numeric source run and full source/diagnostic SHAs are required.")
    if (run.get("id") != run_id or run.get("head_sha") != source_sha or
            run.get("repository", {}).get("full_name") != repository or
            run.get("head_repository", {}).get("full_name") != repository or
            run.get("path") != ".github/workflows/build.yml" or
            run.get("event") not in {"push", "workflow_dispatch"} or
            run.get("status") != "completed" or run.get("conclusion") not in {"success", "failure"}):
        raise ValueError("The source run is not the exact completed native build in this repository.")
    admitted_jobs, admitted_artifacts = [], []
    for job_name, artifact_name in ASSEMBLIES.items():
        matching = [job for job in jobs if job.get("name") == job_name]
        if (len(matching) != 1 or matching[0].get("run_id") != run_id or
                matching[0].get("status") != "completed" or matching[0].get("conclusion") != "success"):
            raise ValueError("The source run lacks one exact successful universal assembly: " + job_name)
        job = matching[0]
        if job.get("head_sha", source_sha) != source_sha:
            raise ValueError("An assembly job has a different source SHA.")
        admitted_jobs.append({"id": job["id"], "name": job_name, "conclusion": "success"})
        matching = [artifact for artifact in artifacts if artifact.get("name") == artifact_name]
        if len(matching) != 1:
            raise ValueError("The source run has a missing or ambiguous universal artifact: " + artifact_name)
        artifact = matching[0]
        origin = artifact.get("workflow_run", {})
        if (type(artifact.get("id")) is not int or artifact["id"] <= 0 or artifact.get("expired") is not False or
                type(artifact.get("size_in_bytes")) is not int or not 1 <= artifact["size_in_bytes"] <= 16 * 1024**3 or
                not re.fullmatch(r"sha256:[0-9a-f]{64}", artifact.get("digest", "")) or
                origin.get("id") != run_id or origin.get("head_sha") != source_sha):
            raise ValueError("A universal artifact is expired, unbound or lacks its exact GitHub archive digest.")
        admitted_artifacts.append({key: artifact[key] for key in ("id", "name", "size_in_bytes", "digest")})
    return {"schema": 1, "diagnostic_only": True, "release_authorized": False,
            "repository": repository, "source_run_id": run_id, "source_sha": source_sha,
            "diagnostic_sha": diagnostic_sha, "source_run_conclusion": run["conclusion"],
            "successful_assembly_jobs": admitted_jobs, "artifacts": admitted_artifacts,
            "source_gates_reclassified": False}


def api(path):
    result = subprocess.run(["gh", "api", "-H", "X-GitHub-Api-Version: 2022-11-28", path],
                            check=True, capture_output=True, text=True, timeout=60)
    if len(result.stdout.encode("utf-8")) > 8 * 1024**2:
        raise ValueError("The source provenance response exceeds its bounded metadata size.")
    return json.loads(result.stdout)


def population(path, key):
    rows, expected = [], None
    separator = "&" if "?" in path else "?"
    for page in range(1, 21):
        value = api(path + separator + "per_page=100&page=" + str(page))
        total, items = value.get("total_count"), value.get(key)
        if type(total) is not int or not 0 <= total <= 2000 or not isinstance(items, list):
            raise ValueError("Invalid bounded source provenance population.")
        if expected is not None and total != expected:
            raise ValueError("Source provenance changed while it was being read.")
        expected = total
        rows.extend(items)
        identities = [row.get("id") for row in rows]
        if any(type(identity) is not int for identity in identities) or len(set(identities)) != len(identities) or len(rows) > total:
            raise ValueError("Duplicate or excess source provenance records.")
        if len(rows) == total:
            return rows
        if not items:
            raise ValueError("Source provenance omitted required records.")
    raise ValueError("The source provenance exceeded its bounded page count.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--diagnostic-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output.exists():
        raise ValueError("An earlier diagnostic provenance receipt will not be overwritten.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repository) or args.run_id <= 0:
        raise ValueError("Invalid repository or numeric source run.")
    path = "repos/" + args.repository + "/actions/runs/" + str(args.run_id)
    run = api(path)
    result = validate_source(run, population(path + "/jobs?filter=latest", "jobs"),
                             population(path + "/artifacts", "artifacts"), repository=args.repository,
                             run_id=args.run_id, source_sha=args.source_sha, diagnostic_sha=args.diagnostic_sha)
    result["checked_at"] = datetime.now(timezone.utc).isoformat()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if os.environ.get("GITHUB_OUTPUT"):
        names = {"GetItTaxed-Universal": "windows", "GetItTaxed-Universal-linux": "linux", "GetItTaxed-Universal-osx": "osx"}
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as target:
            for artifact in result["artifacts"]:
                proof = {"id": artifact["id"], "bytes": artifact["size_in_bytes"], "sha256": artifact["digest"].removeprefix("sha256:")}
                target.write(names[artifact["name"]] + "=" + json.dumps(proof, separators=(",", ":")) + "\n")
    print(json.dumps({"diagnostic_only": True, "source_run_id": args.run_id,
                      "source_run_conclusion": result["source_run_conclusion"], "universal_artifacts": len(result["artifacts"])}))


if __name__ == "__main__":
    main()
