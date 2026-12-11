"""Stamp an isolated acceptance-only native build from one exact clean candidate.

Only release identity declarations change. This script never edits production
publisher metadata, feeds, keys or source logic and must run in a disposable CI
checkout. Its receipt binds every changed file to the original source commit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from release_trust import acceptance_version

VERSION_FILES = {
    "engine/getittaxed/__init__.py": r'(__version__\s*=\s*["\'])({version})(["\'])',
    "desktop/GetItTaxed.Desktop/GetItTaxed.Desktop.csproj": r'(<Version>)({version})(</Version>)',
    "desktop/GetItTaxed.CrossPlatform/GetItTaxed.CrossPlatform.csproj": r'(<Version>)({version})(</Version>)',
    "packaging/installer.iss": r'(#define AppVersion ")({version})(")',
}


def transform(relative, data, original, target):
    text = data.replace(b"\r\n", b"\n").decode("utf-8")
    pattern = VERSION_FILES[relative].format(version=re.escape(original))
    revised, count = re.subn(pattern, lambda match: match[1] + target + match[3], text)
    if count != 1:
        raise ValueError("An acceptance identity declaration is absent, repeated or not at the candidate version: " + relative)
    return revised.encode("utf-8")


def stamp(root, candidate, original, target, output):
    root = Path(root).resolve()
    if not re.fullmatch(r"[0-9a-f]{40}", candidate) or target != acceptance_version(original):
        raise ValueError("Acceptance build requires an exact source commit and its next patch identity.")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True)
    if head != candidate or status.strip():
        raise ValueError("Acceptance stamping requires the exact clean candidate in a disposable checkout.")
    changes = []
    for relative in VERSION_FILES:
        path = root / relative
        original_bytes = path.read_bytes().replace(b"\r\n", b"\n")
        revised = transform(relative, original_bytes, original, target)
        changes.append({"path": relative, "before_sha256": hashlib.sha256(original_bytes).hexdigest(),
                        "after_sha256": hashlib.sha256(revised).hexdigest()})
    # Validate every declaration before mutating any file.
    for item in changes:
        path = root / item["path"]
        path.write_bytes(transform(item["path"], path.read_bytes(), original, target))
    result = {"schema": 1, "acceptance_only": True, "production_version": original, "acceptance_version": target,
              "source_commit": candidate, "changed_files": changes, "production_publication_allowed": False,
              "source_text_line_endings": "LF canonical"}
    output = Path(output); output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--production-version", required=True)
    parser.add_argument("--acceptance-version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = stamp(args.repository, args.candidate, args.production_version, args.acceptance_version, args.output)
    print(json.dumps({key: result[key] for key in ("source_commit", "production_version", "acceptance_version", "acceptance_only")}))
