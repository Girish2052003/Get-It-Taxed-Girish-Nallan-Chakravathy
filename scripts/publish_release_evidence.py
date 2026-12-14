"""Attach the exact successful current CI receipt, retaining identical assets.

Only recognized generated evidence JSON may be refreshed. Historical releases,
application packages, signatures and source metadata are outside this helper.
Git history and previous workflow artifacts are never changed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from published_release_history import release_platform_directories, previous_client_matrix, require_newer_release
from release_trust import rotated, upgrade_matrix


def validate_receipt(path, version):
    require_newer_release(version)
    path = Path(path)
    native = {f"native-{kind}-{directory}.json": platform
              for kind in ("package", "online") for platform, directory in release_platform_directories(version).items()}
    cases = upgrade_matrix(version)["include"] if rotated(version) else previous_client_matrix(version)["include"]
    historical = {"previous-online-" + item["case"] + ".json": item for item in cases}
    if path.name not in {"previous-upgrade-validation.json", "online-update-validation.json", "v06-requirements-release.json", *native, *historical}:
        raise ValueError("Only recognized generated release-evidence JSON may be refreshed")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Release evidence must be a regular generated file")
    payload = path.read_bytes()
    receipt = json.loads(payload.decode("utf-8-sig"))
    if not isinstance(receipt, dict) or receipt.get("passed") is not True:
        raise ValueError("Only a successful CI receipt may replace public evidence")
    field = "version" if path.name == "v06-requirements-release.json" else "to_version" if path.name == "previous-upgrade-validation.json" else "release_version"
    target = historical.get(path.name, {}).get("to_version", version)
    if receipt.get(field) != target:
        raise ValueError("Fresh evidence belongs to a different target release")
    if path.name == "v06-requirements-release.json":
        from verify_v06_requirements import CANDIDATE, EXPECTED_IDS, PLATFORMS, validate_installed_alia_summary
        if (version != CANDIDATE or receipt.get("status") != "release_validated" or receipt.get("publication_allowed") is not True
                or receipt.get("requirement_count") != 145 or [row.get("id") for row in receipt.get("requirements", [])] != EXPECTED_IDS
                or any(row.get("status") != "validated" or row.get("release_gates_pending") for row in receipt["requirements"])
                or set(receipt.get("native_platforms", [])) != PLATFORMS
                or not re.fullmatch(r"[0-9a-f]{40}", str(receipt.get("source", {}).get("git_head")))):
            raise ValueError("Formal release evidence has incomplete requirements, native gates or source identity")
        validate_installed_alia_summary(receipt.get("installed_alia"))
    if path.name in native and (receipt.get("platform") != native[path.name]
                               or receipt.get("client_version") != version or receipt.get("version_after") != version):
        raise ValueError("Fresh native evidence has a different actual client identity")
    if path.name in historical:
        expected = historical[path.name]
        if (receipt.get("platform") != expected["platform"] or receipt.get("client_version") != expected["from_version"]
                or receipt.get("old_portable_sha256") != expected["sha256"]):
            raise ValueError("Fresh historical-client evidence has a different published client identity")
    return payload


def publish(path, version, repository, *, run=subprocess.run):
    path = Path(path).absolute()
    payload = validate_receipt(path, version)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("A GitHub owner/repository identifier is required")
    tag = "v" + version

    def command(*arguments):
        return run(["gh", "release", *arguments, "--repo", repository], capture_output=True,
                   text=True, timeout=120, check=True)

    # A transport/authentication failure is not evidence that an asset is absent.
    release = json.loads(command("view", tag, "--json", "tagName,assets").stdout)
    if release.get("tagName") != tag or not isinstance(release.get("assets"), list):
        raise ValueError("GitHub returned a different release identity or incomplete asset list")
    existing = [asset for asset in release["assets"] if asset.get("name") == path.name]
    if len(existing) > 1:
        raise ValueError("The target release repeats an evidence asset name")
    previous_hash = None
    digest = hashlib.sha256(payload).hexdigest()
    with tempfile.TemporaryDirectory(prefix="getittaxed-release-evidence-") as temporary:
        downloaded = Path(temporary) / path.name
        if existing:
            command("download", tag, "--pattern", path.name, "--dir", temporary)
            previous = downloaded.read_bytes()
            previous_hash = hashlib.sha256(previous).hexdigest()
            if previous == payload:
                return {"version": version, "asset": path.name, "action": "retained", "sha256": digest,
                        "previous_sha256": previous_hash, "published_bytes_verified": True}
            downloaded.unlink()
        # Only this checked current-release evidence asset can be replaced.
        # Signed application packages and old releases are never accepted here.
        command("upload", tag, str(path), *(["--clobber"] if existing else []))
        command("download", tag, "--pattern", path.name, "--dir", temporary)
        if downloaded.read_bytes() != payload:
            raise ValueError("Published evidence bytes differ from the fresh trusted CI receipt")
    return {"version": version, "asset": path.name, "action": "replaced" if existing else "created",
            "sha256": digest, "previous_sha256": previous_hash, "published_bytes_verified": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("version")
    parser.add_argument("--repository", required=True)
    args = parser.parse_args()
    print(json.dumps(publish(args.evidence, args.version, args.repository), sort_keys=True))
