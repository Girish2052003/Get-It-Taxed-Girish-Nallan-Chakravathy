"""Cross-check an actual public Windows release before testing its successor.

Use the JSON from GitHub's releases/tags/v<version> endpoint. --print-entry
prints the public registry record after checking the signed deployment.
Nothing in this script writes registry data, uploads files or signs anything.
"""
import argparse
import json
from pathlib import Path
import re

from combine_update_feeds import portable_asset, update_asset, verify_combined
from published_release_history import validate_publication

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ("win-arm64", "win-x64")


def published_record(data, repository, version, root=ROOT):
    source = f"https://api.github.com/repos/{repository}/releases/tags/v{version}"
    metadata = root / "publisher" / ("v" + version)
    active = root / "updates/stable-v3.json"
    if (active.is_symlink() or active.read_bytes() != (metadata / "feed.json").read_bytes()
            or json.loads((root / "publisher/current.json").read_bytes())["version"] != version):
        raise ValueError("The previous Windows release has not been activated")
    pin = (root / "engine/getittaxed/release-public-key.txt").read_text().strip()
    if verify_combined(metadata, pin)["version"] != version:
        raise ValueError("The signed Windows version differs")
    trial = json.loads((metadata / "trust-migration.json").read_bytes())
    if data["target_commitish"] != trial["source_commit"] or trial["production_version"] != version:
        raise ValueError("The previous release had a different source")
    assets = {item["name"]: item for item in data["assets"]}
    if len(assets) != len(data["assets"]):
        raise ValueError("Duplicate published asset name")
    signed = json.loads(active.read_bytes())["releases"]
    for platform in PLATFORMS:
        item = assets.get(update_asset(version, platform), {})
        release = signed[platform]["release"]
        if (item.get("digest") != "sha256:" + release["sha256"]
                or item.get("browser_download_url") != release["download_url"]
                or item.get("state") != "uploaded"):
            raise ValueError("The published update and active signed feed differ")
    record = {"version": version}
    for key, proof, suffix in (("portables", "publication", ".zip"),
                               ("installers", "installer_publication", "-Setup.exe")):
        observed = {k: data[k] for k in ("id", "tag_name", "draft", "prerelease", "published_at", "target_commitish")}
        observed.update(source_url=source, assets=[])
        entries = {}
        for platform in PLATFORMS:
            name = portable_asset(version, platform).removesuffix(".zip") + suffix
            item = assets.get(name)
            if not item or not re.fullmatch("sha256:[0-9a-f]{64}", str(item.get("digest"))):
                raise ValueError("Missing or invalid published asset " + name)
            observed["assets"].append({k: item[k] for k in
                                       ("id", "name", "size", "state", "digest", "browser_download_url")})
            entries[platform] = {"asset": name, "sha256": item["digest"].removeprefix("sha256:")}
        validate_publication(observed, version, entries)
        record[proof], record[key] = observed, entries
    return record


def check_registry(record, root=ROOT):
    entries = json.loads((root / "packaging/published-clients.json").read_bytes())["releases"]
    if [row for row in entries if row["version"] == record["version"]] != [record]:
        raise ValueError("The published client registry does not match the previous stable release")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--print-entry", action="store_true")
    args = parser.parse_args()
    prior = published_record(json.loads(args.release.read_bytes()), args.repository, args.version)
    if args.print_entry:
        print(json.dumps(prior, indent=2))
    else:
        check_registry(prior)
        print("Verified the installed transition baseline", args.version)
