#!/usr/bin/env python3
"""Bind fresh diagnostic installer consumers to the exact uploaded wrapper ZIP.

This records a wrapper-only diagnostic artifact; it never reclassifies source
native gates or authorizes publication. The actual bytes remain checked again
by download_diagnostic_artifact.py before any extraction or execution.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re

from verify_universal_diagnostic_source import api, artifact_proof, validate_reassembled_artifact


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--artifact-id", type=int, required=True)
    parser.add_argument("--upload-digest", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repository) or args.run_id <= 0 or
            args.artifact_id <= 0 or not re.fullmatch(r"[0-9a-f]{40}", args.source_sha) or
            not re.fullmatch(r"[0-9a-f]{64}", args.upload_digest)):
        raise ValueError("An exact repository, current run/SHA and uploaded artifact commitment are required.")
    if args.output.exists() or args.output.is_symlink():
        raise ValueError("An earlier diagnostic reassembly admission will not be overwritten.")
    artifact = api("repos/" + args.repository + "/actions/artifacts/" + str(args.artifact_id))
    admitted = validate_reassembled_artifact(artifact, artifact_id=args.artifact_id, upload_digest=args.upload_digest,
                                             run_id=args.run_id, source_sha=args.source_sha)
    proof = artifact_proof(admitted)
    result = {"schema": 1, "diagnostic_only": True, "release_authorized": False,
              "repository": args.repository, "reassembly_run_id": args.run_id,
              "reassembly_source_sha": args.source_sha, "artifact": admitted,
              "upload_result_matches_github_metadata": True}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as target:
            target.write("corrected=" + json.dumps(proof, separators=(",", ":")) + "\n")
    print(json.dumps({"diagnostic_only": True, "artifact_id": admitted["id"],
                      "exact_upload_digest_verified": True}, sort_keys=True))


if __name__ == "__main__":
    main()
