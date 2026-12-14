"""Bind acceptance to the actual versioned release inputs, including local edits."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIXES = ("branding/", "engine/", "desktop/", "scripts/", "packaging/", ".github/workflows/", "docs/specs/")
FILES = {"pyproject.toml", "interfaces.md", "README.md", "AGENTS.md", "docs/LEARNING.md", ".gitattributes", ".gitignore"}


def sha256(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def capture(root=ROOT):
    root = Path(root)
    # Ask Git only for release inputs. A large synthetic corpus or private
    # benchmark workspace elsewhere in the checkout must not be enumerated.
    listing = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                              "--", *PREFIXES, *sorted(FILES)],
                             cwd=root, check=True, stdout=subprocess.PIPE).stdout
    paths = sorted({item.decode("utf-8") for item in listing.split(b"\0") if item})
    files = {}
    for name in paths:
        if not (name.startswith(PREFIXES) or name in FILES):
            continue
        # Native decoder outputs belong to separately verified package receipts;
        # its versioned builder, source commitment and fixture are release inputs.
        if name.startswith("engine/tools/"):
            continue
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Release input is not a regular file: {name}")
        files[name] = sha256(path)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()
    canonical = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return {"schema_version": 1, "git_head": head, "files_sha256": files,
            "bundle_sha256": hashlib.sha256(canonical).hexdigest(),
            "scope": "Release source, tests, build and installation inputs, contracts and requirement ledger; generated native binaries bind separately."}


def require_current(identity, *, commit=None, root=ROOT):
    actual = capture(root)
    if identity.get("files_sha256") != actual["files_sha256"] or identity.get("bundle_sha256") != actual["bundle_sha256"]:
        raise ValueError("Acceptance evidence belongs to different release inputs")
    if commit is not None and (identity.get("git_head") != commit or actual["git_head"] != commit):
        raise ValueError("Acceptance evidence is not bound to the required source commit")
    return actual
