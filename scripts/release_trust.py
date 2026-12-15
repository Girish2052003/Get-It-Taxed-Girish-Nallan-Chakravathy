"""Public release-generation policy; no private key or implicit trust delegation."""
from __future__ import annotations

from pathlib import Path

from published_release_history import (PUBLISHED_CLIENTS, previous_client_matrix,
                                       release_platform_directories, version_components)

LEGACY_FINAL_VERSION = "0.5.0"
FIRST_CURRENT_VERSION = "0.6.0"


def rotated(version):
    return version_components(version) >= version_components(FIRST_CURRENT_VERSION)


def active_feed_path(version):
    return Path("updates/stable-v2.json" if rotated(version) else "updates/stable.json")


def acceptance_version(version):
    major, minor, patch = version_components(version)
    value = f"{major}.{minor}.{patch + 1}"
    if value in PUBLISHED_CLIENTS:
        raise ValueError("An acceptance-only update must not impersonate an actually published version.")
    return value


def upgrade_matrix(version):
    """Keep every old trust-chain gate and add genuine current-key upgrades.

    v1 clients authenticate only the final v1 update. Their transition to v2 is
    a separate measured installer handoff, never a falsely labelled in-app
    update. Later v2 clients still exercise every ordinary update/rollback gate.
    """
    legacy = LEGACY_FINAL_VERSION if rotated(version) else version
    cases = [{**item, "to_version": legacy, "public_key": "packaging/release-public-key-v1.txt"
              if rotated(version) else "engine/getittaxed/release-public-key.txt"}
             for item in previous_client_matrix(legacy)["include"]]
    if rotated(version):
        cases.extend({**item, "to_version": version, "public_key": "engine/getittaxed/release-public-key.txt"}
                     for item in previous_client_matrix(version)["include"] if rotated(item["from_version"]))
    receiving = release_platform_directories(version)
    return {"include": [case for case in cases if case["platform"] in receiving]}


def migration_matrix(version):
    if not rotated(version):
        return {"include": []}
    baseline = PUBLISHED_CLIENTS.get(LEGACY_FINAL_VERSION, {})
    expected = set(release_platform_directories(version))
    if not expected <= baseline.keys():
        raise ValueError("Publisher migration requires every actually published final v1 client.")
    candidates = previous_client_matrix(version)["include"]
    cases = [{**item, "installed_version": version, "acceptance_version": acceptance_version(version)}
             for item in candidates if item["from_version"] == LEGACY_FINAL_VERSION and item["platform"] in expected]
    if len(cases) != len(expected):
        raise ValueError("Publisher migration lacks an exact native baseline population.")
    return {"include": cases}


def require_legacy_feed_preserved(root):
    root = Path(root)
    expected = root / "publisher" / ("v" + LEGACY_FINAL_VERSION) / "feed.json"
    active = root / "updates/stable.json"
    if active.read_bytes() != expected.read_bytes():
        raise ValueError("The final v1 feed must remain byte-identical for clients retaining the original key.")


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("matrix", "feed-path"))
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    if args.action == "feed-path":
        print(active_feed_path(args.version).as_posix())
    else:
        value = upgrade_matrix(args.version)
        for item in value["include"]:
            item["feed_path"] = active_feed_path(item["to_version"]).as_posix()
        print(json.dumps(value, separators=(",", ":")))
