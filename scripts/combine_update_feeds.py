"""Combine authenticated per-platform releases without breaking legacy clients.

Signing is publisher-only. ``--verify`` requires only the public key and checks
the complete committed metadata relationship; it never signs or changes files.
It does not replace reconstruction/inspection of the actual update archives.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from published_release_history import deferred_feeds, CURRENT_PLATFORM_DIRECTORIES, PLATFORM_DIRECTORIES, release_platform_directories
from published_release_history import minimum_client, windows64_only
from getittaxed.architecture import PLATFORM_MARKER
from getittaxed.config import atomic_json
from getittaxed.updates import _safe_member, canonical, executable_files, required_release_files, verify_signature, version_tuple


PLATFORMS = CURRENT_PLATFORM_DIRECTORIES
LEGACY_FIELDS = ("version", "sha256", "download_url", "release_notes")


def update_asset(version, platform):
    if platform == "win-x64":
        return f"GetItTaxed-{version}.gitu"
    system, architecture = platform.split("-")
    return f"GetItTaxed-{version}-" + {"win": "Windows", "linux": "Linux", "osx": "macOS"}[system] + f"-{architecture}.gitu"


def portable_asset(version, platform):
    system, architecture = platform.split("-")
    return f"GetItTaxed-{version}-" + {"win": "Windows", "linux": "Linux", "osx": "macOS"}[system] + f"-{architecture}.zip"


def read_json(path, limit=1024 * 1024):
    path = Path(path)
    if path.stat().st_size > limit:
        raise ValueError("Publisher metadata exceeds its explicit resource budget.")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Publisher metadata must contain a JSON object.")
    return value


def authenticated_platforms(metadata, public_key, platforms=None):
    """Return exact signed envelopes after validating both committed manifests."""
    metadata = Path(metadata)
    envelopes, version = {}, None
    for platform, directory in (PLATFORMS if platforms is None else platforms).items():
        location = metadata / directory
        manifest = read_json(location / "manifest.json", 16 * 1024 * 1024)
        signature_path = location / "signature.ed25519"
        if signature_path.stat().st_size > 1024:
            raise ValueError("Publisher signature exceeds its resource budget.")
        verify_signature(manifest, signature_path.read_text(encoding="ascii").strip(), public_key)
        envelope = read_json(location / "feed.json")
        if set(envelope) != {"release", "signature"} or not isinstance(envelope["release"], dict):
            raise ValueError("A platform feed must contain exactly a release and its signature.")
        release = envelope["release"]
        verify_signature(release, envelope["signature"], public_key)
        version_tuple(release.get("version"))
        if manifest.get("version") != release["version"] or (version is not None and version != release["version"]):
            raise ValueError("Publisher manifests and platform feeds must identify one exact release version.")
        version = release["version"]
        if manifest.get("platform") != platform or release.get("platform") != platform:
            raise ValueError("Publisher metadata cannot relabel a platform release.")
        if not set(LEGACY_FIELDS) <= release.keys() or not isinstance(release["release_notes"], str):
            raise ValueError("The platform release is missing required distribution fields.")
        if release["release_notes"] != manifest.get("release_notes", ""):
            raise ValueError("The signed release notes differ from the committed package manifest.")
        if not isinstance(release["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", release["sha256"]):
            raise ValueError("A platform release has an invalid signed package hash.")
        if not isinstance(release["download_url"], str):
            raise ValueError("A platform release requires its final public HTTPS URL.")
        url = urlsplit(release["download_url"])
        asset = update_asset(version, platform)
        if url.scheme != "https" or not url.netloc or url.username or url.password or url.fragment or not url.path.endswith("/" + asset):
            raise ValueError("A platform release URL must identify its exact final HTTPS update asset.")
        files = manifest.get("files")
        if not isinstance(files, dict) or not (required_release_files(platform) | {"app/" + PLATFORM_MARKER}) <= files.keys():
            raise ValueError("The signed platform manifest is missing required application components.")
        if {"app/installed-release.json", "app/installed-release.signature"} & files.keys() or manifest.get("launcher_protocol", 1) != 1:
            raise ValueError("The platform manifest has an unsupported launcher or local receipt.")
        executable_files(manifest)
        for name, digest in files.items():
            _safe_member(name)
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("The signed platform manifest contains an invalid application hash.")
        if version_tuple(manifest.get("min_engine_version", "0.1.0")) > version_tuple(version):
            raise ValueError("A platform manifest requires an engine newer than its own release.")
        if windows64_only(version) and manifest.get("min_engine_version") != minimum_client(version, platform):
            raise ValueError("The package does not enforce the required Windows transition version.")
        if platform != "win-x64" and version_tuple(manifest.get("min_engine_version", "0.1.0")) < (0, 3, 0):
            raise ValueError("Native platform metadata must require an architecture-aware engine release.")
        envelopes[platform] = envelope
    return version, envelopes


def legacy_release(envelopes):
    # Keep precisely the original four signed fields. Removing platform from
    # an already signed RID object would invalidate that object's signature.
    return {field: envelopes["win-x64"]["release"][field] for field in LEGACY_FIELDS}


def verify_combined(metadata, public_key, output=None):
    combined = read_json(output or Path(metadata) / "feed.json")
    if set(combined) != {"release", "signature", "releases"}:
        raise ValueError("The combined feed must contain the legacy envelope and the exact platform map.")
    # Historical six-platform signatures stay verifiable. New releases require
    # all five Windows/Linux payloads; a missing supported target is never
    # mistaken for a deliberate scope change.
    verify_signature(combined["release"], combined["signature"], public_key)
    required = release_platform_directories(combined["release"].get("version"))
    present = {platform: directory for platform, directory in PLATFORM_DIRECTORIES.items()
               if (Path(metadata) / directory).exists()}
    if set(present) != set(required):
        raise ValueError("The publisher platform metadata set is incomplete.")
    version, envelopes = authenticated_platforms(metadata, public_key, present)
    if combined["release"] != legacy_release(envelopes):
        raise ValueError("The signed legacy release differs from the exact x64 distribution commitment.")
    deferred = deferred_feeds(Path(metadata).parent.parent, version)
    for platform, item in deferred.items():
        verify_signature(item["release"], item["signature"], public_key)
        if item["release"]["version"] != "0.7.2" or item["release"]["platform"] != platform:
            raise ValueError("The deferred client identity changed.")
    if combined["releases"] != {**envelopes, **deferred}:
        raise ValueError("The combined platform map differs from the committed signed platform feeds.")
    return {"verified": True, "version": version, "platforms": sorted(envelopes),
            "legacy_platform": "win-x64", "legacy_release_fields": list(LEGACY_FIELDS)}


def combine(metadata, public_key, key_file, output=None):
    metadata, key_file = Path(metadata).resolve(), Path(key_file).resolve()
    output = Path(output).resolve() if output is not None else metadata / "feed.json"
    if key_file.is_relative_to(metadata):
        raise ValueError("Keep the publisher private key outside the public release metadata directory.")
    protected = {metadata / directory / name for directory in PLATFORM_DIRECTORIES.values()
                 for name in ("feed.json", "manifest.json", "signature.ed25519")}
    if output == key_file or output in protected:
        raise ValueError("The combined feed cannot overwrite signing inputs or private keys.")
    target = read_json(metadata / "x64/feed.json")["release"]["version"]
    platforms = release_platform_directories(target)
    version, envelopes = authenticated_platforms(metadata, public_key, platforms)
    if set(platforms) - set(PLATFORMS):
        raise ValueError("New publication requires the current Windows/Linux release generation.")
    key = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("The publisher key must be an Ed25519 private key.")
    actual_public = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode("ascii")
    if actual_public != public_key.strip():
        raise ValueError("The private publisher key does not match the pinned public key.")
    legacy = legacy_release(envelopes)
    combined = {"release": legacy, "signature": base64.b64encode(key.sign(canonical(legacy))).decode("ascii"),
                "releases": {**envelopes, **deferred_feeds(metadata.parent.parent, version)}}
    output.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(output, combined)
    return {**verify_combined(metadata, public_key, output), "written": str(output)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metadata", type=Path, help="Version directory containing authenticated platform metadata directories")
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--output", type=Path, help="Combined root feed.json by default")
    parser.add_argument("--verify", action="store_true", help="Authenticate existing metadata without signing or writing")
    args = parser.parse_args()
    public = args.public_key.read_text(encoding="ascii").strip()
    if args.verify:
        if args.key_file is not None:
            parser.error("--verify does not take a private key")
        result = verify_combined(args.metadata, public, args.output)
    else:
        if args.key_file is None:
            parser.error("Signing the original legacy envelope requires --key-file")
        result = combine(args.metadata, public, args.key_file, args.output)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
