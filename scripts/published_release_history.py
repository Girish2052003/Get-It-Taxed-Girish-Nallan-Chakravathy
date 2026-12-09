"""Immutable public client identities and distribution sequencing, using only stdlib.

Readiness checks do not authenticate a feed or prove network delivery. The actual
published clients perform those separate checks in the distribution jobs.
"""

import argparse
import json
import re
from pathlib import Path


PUBLISHED_PORTABLES = {
    "0.1.0": "2378497ff93061673aa8108103114833f4f1f635fe5216f1241b66e9f28fdace",
    "0.2.0": "0cbeb891dc034ee08200b6cb324634718e2f0ddbc49d204b80ffe83dc82c3c96",
}

# Keep this stdlib-only: the distribution readiness job runs before installing
# engine dependencies. These directory names are part of the publisher layout,
# including the legacy Windows names retained for earlier x64 clients.
PLATFORM_DIRECTORIES = {
    "win-x64": "x64",
    "win-arm64": "arm64",
    "linux-x64": "linux-x64",
    "linux-arm64": "linux-arm64",
    "osx-x64": "osx-x64",
    "osx-arm64": "osx-arm64",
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
    if intended["release"]["version"] != version:
        raise ValueError("Publisher target, package manifest and intended feed identify different versions.")
    multi_platform = any((metadata / directory).exists() for directory in PLATFORM_DIRECTORIES.values()) or "releases" in intended
    if multi_platform:
        if not isinstance(intended.get("releases"), dict) or set(intended["releases"]) != set(PLATFORM_DIRECTORIES):
            raise ValueError("The activated release requires all six exact signed platform entries.")
        for platform, directory in PLATFORM_DIRECTORIES.items():
            platform_metadata = metadata / directory
            if not platform_metadata.is_dir():
                raise ValueError(f"Publisher platform {platform} is missing its required {directory} metadata directory.")
            manifest = json.loads((platform_metadata / "manifest.json").read_text(encoding="utf-8"))
            platform_feed = json.loads((platform_metadata / "feed.json").read_text(encoding="utf-8"))
            if manifest.get("version") != version or platform_feed["release"].get("version") != version:
                raise ValueError("Publisher target, package manifest and intended feed identify different versions.")
            if manifest.get("platform") != platform or platform_feed["release"].get("platform") != platform:
                raise ValueError("Publisher platform metadata identifies a different architecture.")
            if intended["releases"][platform] != platform_feed:
                raise ValueError("The combined feed differs from its committed signed platform metadata.")
        x64 = intended["releases"]["win-x64"]["release"]
        if intended["release"] != {name: x64[name] for name in ("version", "sha256", "download_url", "release_notes")}:
            raise ValueError("The legacy feed differs from the exact x64 release commitment.")
    else:
        manifest = json.loads((metadata / "manifest.json").read_text(encoding="utf-8"))
        if manifest["version"] != version:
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
