"""Immutable public client identities and distribution sequencing, using only stdlib.

Readiness checks do not authenticate a feed or prove network delivery. The actual
published Windows clients perform those separate checks in verify_online_update.
"""

import argparse
import json
import re
from pathlib import Path


PUBLISHED_PORTABLES = {
    "0.1.0": "2378497ff93061673aa8108103114833f4f1f635fe5216f1241b66e9f28fdace",
    "0.2.0": "0cbeb891dc034ee08200b6cb324634718e2f0ddbc49d204b80ffe83dc82c3c96",
}


def version_components(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise ValueError("A release identity must contain three numeric version components.")
    return tuple(map(int, value.split(".")))


def require_newer_release(version, previous_versions=PUBLISHED_PORTABLES):
    target = version_components(version)
    for previous in previous_versions:
        if target <= version_components(previous):
            raise ValueError(
                f"Delivery target {version} must be newer than published client {previous}; "
                "publish and activate the intended new update before running this gate."
            )
    return version


def delivery_target(repository_root, expected_version=None):
    root = Path(repository_root)
    current = json.loads((root / "publisher/current.json").read_text(encoding="utf-8"))
    version = require_newer_release(current["version"])
    if expected_version and version != expected_version:
        raise ValueError(f"Requested release {expected_version} differs from publisher target {version}.")
    metadata = root / "publisher" / ("v" + version)
    intended = json.loads((metadata / "feed.json").read_text(encoding="utf-8"))
    manifest = json.loads((metadata / "manifest.json").read_text(encoding="utf-8"))
    if intended["release"]["version"] != version or manifest["version"] != version:
        raise ValueError("Publisher target, package manifest and intended feed identify different versions.")
    active = json.loads((root / "updates/stable.json").read_text(encoding="utf-8"))
    if active != intended:
        raise ValueError(
            "The intended signed update feed has not been activated; "
            "wait for Publish authenticated update feed to succeed."
        )
    return version


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--expected-version")
    args = parser.parse_args()
    print(delivery_target(args.repository_root, args.expected_version))
