"""Authenticated public client identities and distribution sequencing, using only stdlib.

Readiness checks do not authenticate a feed or prove network delivery. The actual
published clients perform those separate checks in the distribution jobs.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path


# Keep this stdlib-only: the distribution readiness job runs before installing
# engine dependencies. These directory names are part of the publisher layout,
# including the legacy Windows names retained for earlier x64 clients.
PLATFORM_DIRECTORIES = {
    "win-x64": "x64",
    "win-arm64": "arm64",
    "win-x86": "x86",
    "linux-x64": "linux-x64",
    "linux-arm64": "linux-arm64",
    "osx-x64": "osx-x64",
    "osx-arm64": "osx-arm64",
}

# The owner narrowed new releases to Windows and Linux on 2026-12-09.
# Retain the complete historical registry above: retired platforms are still
# real published clients and their signatures/artifacts must remain readable.
CURRENT_PLATFORM_DIRECTORIES = {platform: directory for platform, directory in PLATFORM_DIRECTORIES.items()
                                if platform.startswith(("win-", "linux-"))}

FIRST_WINDOWS64 = "0.9.0"
TRANSITION_BASE = "0.8.3"


def windows64_only(version):
    return version_components(version) >= version_components(FIRST_WINDOWS64)


def minimum_client(version, platform):
    """Only the transition release accepts the last pre-policy client."""
    if windows64_only(version):
        if platform not in release_platform_directories(version):
            raise ValueError("This release supports Windows x64 and ARM64 only.")
        return TRANSITION_BASE if version == FIRST_WINDOWS64 else FIRST_WINDOWS64
    return {"win-x64": "0.1.0", "win-x86": "0.4.0"}.get(platform, "0.3.0")


def release_platform_directories(version):
    """The complete required payload population for a release generation."""
    if windows64_only(version):
        return {p: PLATFORM_DIRECTORIES[p] for p in ("win-x64", "win-arm64")}
    if version_components(version) >= (0, 8, 0):
        return {p: d for p, d in PLATFORM_DIRECTORIES.items() if p.startswith("win-")}
    if version_components(version) >= (0, 4, 0):
        return dict(CURRENT_PLATFORM_DIRECTORIES)
    return {platform: directory for platform, directory in PLATFORM_DIRECTORIES.items()
            if platform != "win-x86"}


def version_components(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise ValueError("A release identity must contain three numeric version components.")
    return tuple(map(int, value.split(".")))


def validate_publication(publication, version, portables):
    """Bind pinned portable hashes to an observed published GitHub release.

    This receipt records public API metadata; it does not invent a build result
    or replace the actual old-archive hash and signed-upgrade checks in CI.
    """
    if not isinstance(publication, dict):
        raise ValueError("Published release observation must be an object.")
    source = publication.get("source_url", "")
    match = re.fullmatch(r"https://api\.github\.com/repos/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/releases/tags/v" + re.escape(version), source)
    if (not match or type(publication.get("id")) is not int or publication["id"] <= 0
            or publication.get("tag_name") != "v" + version
            or publication.get("draft") is not False or publication.get("prerelease") is not False
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", str(publication.get("published_at", "")))
            or not re.fullmatch(r"[a-f0-9]{40}", str(publication.get("target_commitish", "")))):
        raise ValueError("The observed GitHub release is not a matching published stable identity.")
    assets = publication.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Published release observation lacks its portable assets.")
    expected = {item["asset"]: item["sha256"] for item in portables.values()}
    observed, ids = {}, set()
    prefix = "https://github.com/" + match[1] + "/releases/download/v" + version + "/"
    for asset in assets:
        if not isinstance(asset, dict):
            raise ValueError("Invalid observed published asset.")
        name, identity = asset.get("name"), asset.get("id")
        if (name not in expected or name in observed or type(identity) is not int or identity <= 0 or identity in ids
                or asset.get("state") != "uploaded" or type(asset.get("size")) is not int or asset["size"] <= 0
                or asset.get("browser_download_url") != prefix + name
                or asset.get("digest") != "sha256:" + expected[name]):
            raise ValueError("Published portable differs from its observed public asset identity.")
        observed[name] = expected[name]
        ids.add(identity)
    if observed != expected:
        raise ValueError("The observed public portable population is incomplete.")


def load_published_clients(path=None):
    """Read exact historical release artifacts, not candidate publisher metadata."""
    path = Path(path) if path is not None else Path(__file__).resolve().parents[1] / "packaging/published-clients.json"
    registry = json.loads(path.read_text(encoding="utf-8"))
    if registry.get("schema") != 1 or not isinstance(registry.get("releases"), list):
        raise ValueError("Unknown published-client registry schema.")
    result = {}
    labels = {"win": "Windows", "linux": "Linux", "osx": "macOS"}
    for release in registry["releases"]:
        version = release.get("version")
        version_components(version)
        portables = release.get("portables")
        if version in result or not isinstance(portables, dict) or not portables:
            raise ValueError("Published versions must have one nonempty portable population.")
        for platform, item in portables.items():
            if platform not in PLATFORM_DIRECTORIES or not isinstance(item, dict):
                raise ValueError("Published portable platform is unknown.")
            system, arch = platform.split("-", 1)
            expected = f"GetItTaxed-{version}-{labels[system]}-{arch}.zip"
            if item.get("asset") != expected or not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256"))):
                raise ValueError("Published portable identity or digest is invalid.")
        provenance = release.get("provenance")
        if provenance is not None:
            relative = Path(str(provenance.get("path", "")))
            if relative.is_absolute() or ".." in relative.parts or relative.as_posix() != f"publisher/v{version}/build-provenance.json":
                raise ValueError("Published build provenance path is invalid.")
            source = path.parent.parent / relative
            data = source.read_bytes()
            if hashlib.sha256(data).hexdigest() != provenance.get("sha256"):
                raise ValueError("Published build provenance digest changed.")
            observed = json.loads(data)
            if observed.get("version") != version or observed.get("build_gate_passed") is not True:
                raise ValueError("Published build provenance is not a successful matching version.")
            entries = observed.get("signed_platforms", [])
            checked = {}
            for entry in entries:
                target = entry.get("platform")
                if target in checked or entry.get("version") != version or entry.get("signature_verified") is not True or entry.get("exact_public_metadata_reconstruction_verified") is not True:
                    raise ValueError("Published build provenance contains invalid signed platform evidence.")
                checked[target] = {"asset": entry.get("portable_name"), "sha256": str(entry.get("portable_digest", "")).removeprefix("sha256:")}
            if checked != portables:
                raise ValueError("Published portable population differs from its verified provenance.")
        if "publication" in release:
            validate_publication(release["publication"], version, portables)
        result[version] = portables
    if not result:
        raise ValueError("Published-client registry cannot be empty.")
    return result


def load_published_installers(path=None):
    """Separately pin explicitly executed installers to observed public assets."""
    path = Path(path) if path is not None else Path(__file__).resolve().parents[1] / "packaging/published-clients.json"
    registry = json.loads(path.read_text(encoding="utf-8"))
    if registry.get("schema") != 1 or not isinstance(registry.get("releases"), list):
        raise ValueError("Unknown published-client registry schema.")
    result = {}
    for release in registry["releases"]:
        if "installers" not in release:
            continue
        version = release.get("version"); version_components(version)
        items = release["installers"]
        if version in result or not isinstance(items, dict) or not items:
            raise ValueError("Published installer identities are incomplete or repeated.")
        for platform, item in items.items():
            if (platform not in {"win-x64", "win-arm64", "win-x86"} or not isinstance(item, dict)
                    or item.get("asset") != f"GetItTaxed-{version}-Windows-{platform.removeprefix('win-')}-Setup.exe"
                    or not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256")))):
                raise ValueError("Published native installer identity or hash is invalid.")
        validate_publication(release.get("installer_publication"), version, items)
        result[version] = items
    return result


PUBLISHED_CLIENTS = load_published_clients()
PUBLISHED_PORTABLES = {version: platforms["win-x64"]["sha256"]
                      for version, platforms in PUBLISHED_CLIENTS.items() if "win-x64" in platforms}


def previous_client_matrix(target_version, *, include_retired=False, published_version=None):
    """Select actual prior clients for platforms receiving the new release.

    Historical Apple clients remain in the authenticated registry. A diagnostic
    caller can explicitly include them; a Windows/Linux release cannot claim an
    upgrade for a platform for which it has no new package.
    """
    target = version_components(target_version)
    receiving = set(PLATFORM_DIRECTORIES if include_retired else release_platform_directories(target_version))
    if published_version is not None and published_version != target_version:
        require_newer_release(target_version, [published_version])
        baseline = PUBLISHED_CLIENTS.get(published_version)
        expected = ({"win-x64"} if version_components(published_version) < (0, 3, 0)
                    else set(release_platform_directories(published_version)))
        if baseline is None or not expected.issubset(baseline):
            raise ValueError("The active published release is missing exact historical portable identities; record it before publishing the next update.")
    runners = {"win-x64": "windows-2025" if windows64_only(target_version) else "windows-2022",
               "win-arm64": "windows-11-arm", "win-x86": "windows-2022",
               "linux-x64": "ubuntu-24.04", "linux-arm64": "ubuntu-24.04-arm",
               "osx-x64": "macos-15-intel", "osx-arm64": "macos-15"}
    cases = []
    for version in sorted(PUBLISHED_CLIENTS, key=version_components):
        if version_components(version) >= target:
            continue
        for platform, portable in sorted(PUBLISHED_CLIENTS[version].items()):
            if platform not in receiving:
                continue
            if (not include_retired and windows64_only(target_version)
                    and version_components(version) < version_components(minimum_client(target_version, platform))):
                continue
            if platform not in runners:
                raise ValueError("A historical client has no declared native acceptance runner: " + platform)
            if platform == "win-x86":
                mode = "wow64_compatibility"
            elif platform.startswith("linux-"):
                mode = "matching_linux_abi"
            else:
                mode = "native"
            cases.append({"case": version + "-" + platform, "from_version": version, "platform": platform,
                          "architecture": platform.split("-", 1)[1], "runner": runners[platform], **portable,
                          "execution_mode": mode})
    if not cases:
        raise ValueError("No previously published clients precede this target version.")
    return {"include": cases}


def require_newer_release(version, previous_versions=PUBLISHED_PORTABLES):
    target = version_components(version)
    for previous in previous_versions:
        if target <= version_components(previous):
            raise ValueError(
                f"Delivery target {version} must be newer than published client {previous}; "
                "publish and activate the intended new update before running this gate."
            )
    return version


def deferred_feeds(root, version):
    """Only the historical 0.8 series carried frozen Linux envelopes."""
    if version_components(version) < (0, 8, 0) or windows64_only(version):
        return {}
    previous = Path(root) / "publisher/v0.7.2"
    return {p: json.loads((previous / p / "feed.json").read_text(encoding="utf-8"))
            for p in ("linux-x64", "linux-arm64")}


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
    # Platform-aware generations cannot fall back to the original x64 layout
    # merely by omitting the complete catalogue and every platform directory.
    multi_platform = (version_components(version) >= (0, 3, 0) or "releases" in intended
                      or any((metadata / directory).exists() for directory in PLATFORM_DIRECTORIES.values()))
    if multi_platform:
        releases = intended.get("releases")
        present = release_platform_directories(version)
        deferred = deferred_feeds(root, version)
        if (not isinstance(releases, dict) or set(releases) != set(present) | set(deferred)
                or any(releases.get(p) != value for p, value in deferred.items())):
            raise ValueError("The activated release requires every exact signed platform entry in its complete declared set.")
        unexpected = {platform for platform, directory in PLATFORM_DIRECTORIES.items()
                      if platform not in present and (metadata / directory).exists()}
        if unexpected:
            raise ValueError("The release contains platform metadata outside its declared target set.")
        for platform, directory in present.items():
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
    # Import lazily because release_trust shares this stdlib-only registry.
    from release_trust import active_feed_path, require_legacy_feed_preserved, rotated
    if rotated(version):
        require_legacy_feed_preserved(root)
    active = json.loads((root / active_feed_path(version)).read_text(encoding="utf-8"))
    if active != intended:
        raise ValueError(
            "The intended signed update feed has not been activated; "
            "wait for Publish authenticated update feed to succeed."
        )
    if windows64_only(version):
        transition = root / "publisher" / ("v" + FIRST_WINDOWS64) / "feed.json"
        if (root / "updates/stable-v2.json").read_bytes() != transition.read_bytes():
            raise ValueError("The previous Windows feed must stop at the signed transition release.")
    return version


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--expected-version")
    parser.add_argument("--matrix", action="store_true", help="Emit actual prior published native-client CI cases.")
    parser.add_argument("--target-version")
    parser.add_argument("--windows-versions", action="store_true", help="Emit retained Windows x64 baseline versions.")
    args = parser.parse_args()
    if args.matrix:
        if not args.target_version:
            parser.error("--matrix requires --target-version")
        print(json.dumps(previous_client_matrix(args.target_version), separators=(",", ":")))
    elif args.windows_versions:
        print(json.dumps(sorted(PUBLISHED_PORTABLES, key=version_components)))
    else:
        print(delivery_target(args.repository_root, args.expected_version))
