#!/usr/bin/env python3
"""Download one admitted immutable GitHub artifact ID and enforce its ZIP hash.

Unlike download-artifact's warning-only digest comparison, mismatch fails
before extraction. gh owns authenticated GitHub redirects; credentials never
enter command arguments, output files, receipts or application configuration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import zipfile


def checked_name(name, *, flat):
    path = PurePosixPath(name)
    if (not name or not path.parts or str(path) != name or path.is_absolute() or any(part in {".", ".."} for part in path.parts) or
            any(char in name for char in ("\\", ":")) or any(ord(char) < 32 for char in name) or
            (flat and path.name != name)):
        raise ValueError("A diagnostic artifact contains an unsafe asset path.")
    return path


def extract_assets(archive_path, destination, *, member=None):
    """Validate every entry, then extract flat assets or one exact named member.

    Selection permits the original evidence ZIP to retain its safely named
    nested evidence files. It does not invent a receipt, flatten arbitrary paths
    or admit links/traversal in unselected entries.
    """
    if member is not None:
        checked_name(member, flat=True)
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError("An existing artifact destination will not be overwritten.")
    with zipfile.ZipFile(archive_path) as archive:
        members, names, size = [], set(), 0
        for item in archive.infolist():
            name, mode = item.filename, item.external_attr >> 16
            checked_name(name, flat=member is None)
            if (item.is_dir() or stat.S_IFMT(mode) not in {0, stat.S_IFREG} or mode & 0o7000 or
                    name.casefold() in names or item.flag_bits & 1):
                raise ValueError("A diagnostic artifact contains an unsafe, linked, duplicate or non-regular asset.")
            names.add(name.casefold())
            size += item.file_size
            if len(names) > 100 or size > 16 * 1024**3:
                raise ValueError("The admitted installer assets exceed their extraction resource bound.")
            members.append(item)
        if not members:
            raise ValueError("The admitted artifact is empty.")
        if any(str(parent) in names for name in names for parent in PurePosixPath(name).parents if str(parent) != "."):
            raise ValueError("A diagnostic artifact has a file and directory path collision.")
        if member is not None:
            members = [item for item in members if item.filename == member]
            if len(members) != 1:
                raise ValueError("The admitted artifact lacks the exact requested existing member.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".diagnostic-assets-", dir=destination.parent) as temporary:
            staged = Path(temporary) / "files"
            staged.mkdir()
            for item in members:
                with archive.open(item) as source, (staged / item.filename).open("xb") as target:
                    shutil.copyfileobj(source, target, 1024**2)
                (staged / item.filename).chmod(0o644)
            if destination.exists() or destination.is_symlink():
                raise ValueError("An artifact destination appeared during preparation.")
            os.replace(staged, destination)
    return len(members)


def download(repository, proof, destination, *, timeout=600, member=None):
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or
            not isinstance(proof, dict) or set(proof) != {"id", "bytes", "sha256"} or
            type(proof.get("id")) is not int or proof["id"] <= 0 or
            type(proof.get("bytes")) is not int or not 1 <= proof["bytes"] <= 16 * 1024**3 or
            not re.fullmatch(r"[0-9a-f]{64}", proof.get("sha256", ""))):
        raise ValueError("The exact admitted artifact ID, byte length and SHA-256 are required.")
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError("An existing diagnostic artifact destination will not be overwritten.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    endpoint = "repos/" + repository + "/actions/artifacts/" + str(proof["id"]) + "/zip"
    expired = threading.Event()
    with tempfile.TemporaryDirectory(prefix=".diagnostic-download-", dir=destination.parent) as temporary:
        archive = Path(temporary) / "admitted.zip"
        process = subprocess.Popen(["gh", "api", "-H", "X-GitHub-Api-Version: 2022-11-28", endpoint],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        def terminate_at_deadline():
            if process.poll() is None:
                expired.set()
                try:
                    process.kill()
                except OSError:
                    pass
        timer = threading.Timer(timeout, terminate_at_deadline)
        timer.daemon = True
        timer.start()
        count, digest = 0, hashlib.sha256()
        try:
            with archive.open("xb") as target:
                while block := process.stdout.read(64 * 1024):
                    count += len(block)
                    if count > proof["bytes"]:
                        raise ValueError("The downloaded artifact exceeds its admitted byte length.")
                    digest.update(block)
                    target.write(block)
            code = process.wait(timeout=5)
            if expired.is_set():
                raise TimeoutError("The exact artifact download exceeded its deadline.")
            if code:
                raise RuntimeError("The admitted GitHub artifact download failed with exit status " + str(code) + ".")
            if count != proof["bytes"] or digest.hexdigest() != proof["sha256"]:
                raise ValueError("The downloaded artifact differs from its admitted byte length or SHA-256.")
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            process.stdout.close()
        files = extract_assets(archive, destination, member=member)
    return {"artifact_id": proof["id"], "archive_bytes": count, "archive_sha256": digest.hexdigest(),
            "exact_admitted_digest_verified_before_extraction": True, "regular_assets": files,
            "selected_existing_member": member}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--member", help="Extract only this exact existing flat member, after validating every archive path.")
    args = parser.parse_args(argv)
    proof = json.loads(os.environ["GETITTAXED_ARTIFACT_PROOF"])
    print(json.dumps(download(args.repository, proof, args.destination, member=args.member), sort_keys=True))


if __name__ == "__main__":
    main()
