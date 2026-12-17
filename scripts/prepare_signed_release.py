"""Offline Windows publisher. Produce public signatures only, without activating a feed.

Use a clean checkout of the exact source named by the Actions build receipt.
The signing key stays outside the checkout and all build directories.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from acceptance_artifacts import sha256, verify as verify_acceptance, verify_engine_population
from combine_update_feeds import combine, portable_asset, update_asset
from getittaxed import __version__
from getittaxed.config import atomic_json
from published_release_history import minimum_client, release_platform_directories, require_newer_release, windows64_only
from rebuild_update import rebuild
from release_trust import acceptance_version, require_legacy_feed_preserved
from sign_release import sign_release
from verify_installer_architecture import prepare_portable


ROOT = Path(__file__).resolve().parents[1]


def verify_receipt(release, repository, version, source):
    lines = (release / "BUILD-RECEIPT.txt").read_text(encoding="utf-8-sig").splitlines()
    for label, expected in (("Source commit: ", source), ("Version: ", version)):
        if [line for line in lines if line.startswith(label)] != [label + expected]:
            raise ValueError("Build receipt must identify this exact source and version.")
    runs = [line for line in lines if line.startswith("Build and acceptance workflow: ")]
    if len(runs) != 1 or not re.fullmatch(
            r"Build and acceptance workflow: https://github\.com/" + re.escape(repository) + r"/actions/runs/[1-9][0-9]*",
            runs[0]):
        raise ValueError("Build receipt lacks an exact production workflow identity.")
    entries = {}
    for line in (release / "SHA256SUMS.txt").read_text(encoding="utf-8-sig").splitlines():
        digest, name = line.split("  ", 1)
        if name in entries or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("Missing or repeated build commitment.")
        entries[name] = digest
    names = {portable_asset(version, platform) for platform in release_platform_directories(version)}
    if {name for name in entries if name.endswith(".zip")} != names:
        raise ValueError("The release portable population does not match the supported platforms.")
    for name in names:
        if sha256(release / name) != entries[name]:
            raise ValueError("A production portable differs from its verified build receipt.")
    return entries


def sign_portable(portable, metadata, key_file, public_key, repository, platform, version, digest):
    """Sign the verified portable and prove CI can reconstruct the exact signed bytes."""
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        unpacked = work / "portable"
        result = prepare_portable(portable, unpacked, platform, version)
        if result["archive_sha256"] != digest:
            raise ValueError("Portable identity changed before signing.")
        manifest = json.loads((unpacked / "manifest.json").read_bytes())
        if manifest.get("min_engine_version") != minimum_client(version, platform):
            raise ValueError("The build has the wrong update transition policy.")
        if (unpacked / "app/engine/getittaxed/release-public-key.txt").read_text().strip() != public_key:
            raise ValueError("The tested portable and the checked-out publisher have different trust roots.")
        name = update_asset(version, platform)
        url = f"https://github.com/{repository}/releases/download/v{version}/{name}"
        metadata.mkdir(parents=True, exist_ok=False)
        package = work / name
        signed = sign_release(unpacked, key_file, package, download_url=url, feed=metadata / "feed.json")
        # Retain exactly the public inputs used in the authenticated archive.
        with zipfile.ZipFile(package) as archive:
            for field in ("manifest.json", "signature.ed25519"):
                (metadata / field).write_bytes(archive.read(field))
        package.unlink()
        rebuilt = rebuild(portable, metadata, package, public_key)
        if rebuilt["sha256"] != signed["sha256"]:
            raise ValueError("Public reconstruction disagrees with the signed package.")
        return signed["sha256"]


def prepare(release_dir, acceptance_dir, acceptance_run, key_file, repository):
    release, acceptance, key = [Path(p).resolve() for p in (release_dir, acceptance_dir, key_file)]
    if any(key.is_relative_to(base) for base in (ROOT, release, acceptance)):
        raise ValueError("Keep the private key outside the repository and all build directories.")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", repository) or acceptance_run <= 0:
        raise ValueError("An exact repository and acceptance workflow run number are required.")
    version = require_newer_release(__version__)
    if not windows64_only(version):
        raise ValueError("This publisher prepares current Windows 64-bit releases only.")
    next_version = acceptance_version(version)
    source = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if not re.fullmatch("[a-f0-9]{40}", source):
        raise ValueError("Invalid source revision.")
    subprocess.run(["git", "diff", "--quiet", source, "--", "."], cwd=ROOT, check=True)
    require_legacy_feed_preserved(ROOT)
    publisher = ROOT / "publisher"
    destination = publisher / ("v" + version)
    if destination.exists() or destination.is_symlink() or publisher.is_symlink():
        raise ValueError("Existing or redirected signing outputs cannot be overwritten.")
    public_key = (ROOT / "engine/getittaxed/release-public-key.txt").read_text().strip()
    hashes = verify_receipt(release, repository, version, source)
    platforms = release_platform_directories(version)
    inputs = []
    for platform, relative in platforms.items():
        name = portable_asset(version, platform)
        verify_engine_population(release / name, ROOT, source, version, stamped=False)
        inputs.append((release / name, relative, platform, version, hashes[name]))
        folder = acceptance / ("Trust-acceptance-" + platform)
        validation = verify_acceptance(folder, ROOT, source, version, platform)
        isolated = portable_asset(next_version, platform)
        inputs.append((folder / isolated, "acceptance-v" + next_version + "/" + relative,
                       platform, next_version, validation["files"][isolated]))
    # No release metadata is published to the checkout until every source,
    # artifact, signature and reconstruction (including both rollback probes) agrees.
    with tempfile.TemporaryDirectory(dir=publisher) as work:
        candidate = Path(work) / destination.name
        for portable, directory, platform, target, digest in inputs:
            sign_portable(portable, candidate / directory, key, public_key, repository, platform, target, digest)
        status = combine(candidate, public_key, key)
        atomic_json(candidate / "trust-migration.json", {
            "schema": 1, "production_version": version, "acceptance_version": next_version,
            "acceptance_only": True, "workflow_run_id": acceptance_run, "source_commit": source})
        candidate.rename(destination)
        try:
            atomic_json(publisher / "current.json", {"version": version})
        except Exception:
            destination.rename(candidate)
            raise
    return {"version": version, "source_commit": source, "platforms": status["platforms"],
            "acceptance_version": next_version, "metadata_ready": True, "published": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-dir", type=Path, required=True)
    parser.add_argument("--acceptance-dir", type=Path, required=True)
    parser.add_argument("--acceptance-run", type=int, required=True)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--repository", required=True, help="GitHub owner/repository")
    print(json.dumps(prepare(**vars(parser.parse_args()))))
