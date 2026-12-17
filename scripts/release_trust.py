"""Public release-generation policy; no private key or implicit trust delegation."""
from __future__ import annotations

from pathlib import Path

from published_release_history import (FIRST_WINDOWS64, PUBLISHED_CLIENTS, previous_client_matrix,
                                       release_platform_directories, version_components, windows64_only)

LEGACY_FINAL_VERSION = "0.5.0"
FIRST_CURRENT_VERSION = "0.6.0"


def rotated(version):
    return version_components(version) >= version_components(FIRST_CURRENT_VERSION)


def active_feed_path(version):
    if windows64_only(version):
        return Path("updates/stable-v3.json")
    return Path("updates/stable-v2.json" if rotated(version) else "updates/stable.json")


def activation_paths(version):
    """0.8.3 clients see the transition once. The new channel continues thereafter."""
    paths = [active_feed_path(version)]
    if version == FIRST_WINDOWS64:
        paths.append(Path("updates/stable-v2.json"))
    return paths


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
    if windows64_only(version):
        cases = [{**item, "to_version": version, "public_key": "engine/getittaxed/release-public-key.txt"}
                 for item in previous_client_matrix(version)["include"]]
        if {case["platform"] for case in cases} != set(release_platform_directories(version)):
            raise ValueError("Both supported Windows targets need an authentic previous release.")
        return {"include": cases}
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
    # Testing the original-key installer handoff is an independent recovery
    # check. It never grants legacy applications access to the active feed.
    candidates = previous_client_matrix(version, include_retired=True)["include"]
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
    parser.add_argument("action", choices=("matrix", "feed-path", "activation-paths"))
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    if args.action == "activation-paths":
        print(*(item.as_posix() for item in activation_paths(args.version)), sep="\n")
    elif args.action == "feed-path":
        print(active_feed_path(args.version).as_posix())
    else:
        value = upgrade_matrix(args.version)
        for item in value["include"]:
            client = item["from_version"] if windows64_only(item["to_version"]) else item["to_version"]
            item["feed_path"] = active_feed_path(client).as_posix()
        print(json.dumps(value, separators=(",", ":")))
