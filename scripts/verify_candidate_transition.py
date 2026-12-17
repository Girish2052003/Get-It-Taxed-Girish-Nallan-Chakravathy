"""Rehearse the transition on each native Windows host before the release decision.

A key exists only in this process. The signed test archive is temporary, never
uploaded or installed onto an end user's system. It cannot authenticate to an
unmodified user's production key. Real publisher checks remain mandatory.
"""
import argparse
import base64
import json
from pathlib import Path
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from sign_release import canonical, write_signed_archive
from getittaxed import __version__
from getittaxed.updates import verify_signature, UpdateError
from published_release_history import TRANSITION_BASE, FIRST_WINDOWS64, PUBLISHED_CLIENTS
from verify_installer_architecture import prepare_portable
from verify_published_upgrade import verify, _validate_transition

ROOT = Path(__file__).resolve().parents[1]


def test_archive(root, destination, pinned):
    manifest = json.loads((root / "manifest.json").read_bytes())
    bundled = (root / "app/engine/getittaxed/release-public-key.txt").read_text().strip()
    if not pinned or bundled != pinned or manifest.get("min_engine_version") != TRANSITION_BASE:
        raise ValueError("The candidate must retain the approved publisher key and transition policy")
    k = Ed25519PrivateKey.generate()
    public = base64.b64encode(k.public_key().public_bytes_raw()).decode("ascii")
    signature = base64.b64encode(k.sign(canonical(manifest))).decode("ascii")
    verify_signature(manifest, signature, public)
    try:
        verify_signature(manifest, signature, pinned)
    except UpdateError:
        pass
    else:
        raise ValueError("The production key must reject a test signature")
    write_signed_archive(root, manifest, signature, destination)
    return public


def review_trial(record, target, archive_sha256, routes):
    if (record.get("ephemeral_test_key") is not True or record.get("candidate_only") is not True
            or record.get("native_execution") is not True
            or record.get("plugin_pairing_retained") is not True
            or record.get("operations") != routes or not routes
            or record.get("verified", {}).get("production_publisher_signature") is not False
            or record.get("old_portable_sha256") != PUBLISHED_CLIENTS[TRANSITION_BASE][target]["sha256"]
            or record.get("candidate_sha256") != archive_sha256):
        raise ValueError("Isolated transition differs from the candidate or misstates the signing identity")
    _validate_transition(record, target, TRANSITION_BASE, FIRST_WINDOWS64, False, "ephemeral_signature")
    return {"from": TRANSITION_BASE, "to": FIRST_WINDOWS64, "verified_rollback": True,
            "plugin_pairing_retained": True, "operations": routes, "ephemeral_test_key": True,
            "production_publisher_signature": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=["x64","arm64"], required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    args = parser.parse_args()
    base = args.artifacts.resolve(strict=True)
    target = "win-" + args.architecture
    if __version__ != FIRST_WINDOWS64:
        raise ValueError("Select the applicable migration baseline for the next release")
    old = base / PUBLISHED_CLIENTS[TRANSITION_BASE][target]["asset"]
    new = base / f"GetItTaxed-{__version__}-Windows-{args.architecture}.zip"
    evidence = base / "candidate-transition.json"
    pin = (ROOT / "engine/getittaxed/release-public-key.txt").read_text().strip()
    with tempfile.TemporaryDirectory(prefix="git-up-") as work:
        root = Path(work).resolve()
        source = root / "src"
        prepared = prepare_portable(new, source, target, __version__)
        package = root / "trial.gitu"
        public = test_archive(source, package, pin)
        receipt = verify(old, package, root / "app-test", root / "private.json", platform=target,
                         previous=TRANSITION_BASE, current=__version__, rehearsal_key=public)
        if (receipt.get("plugin_pairing_retained") is not True
                or receipt["verified"]["production_publisher_signature"] is not False
                or receipt["verified"]["ephemeral_signature"] is not True):
            raise ValueError("Invalid trial classification")
        # No installation paths, identifiers, private config or generated commands.
        fields = ("candidate_only", "ephemeral_test_key", "operations", "passed", "platform",
                  "from_version", "to_version", "verified", "stages", "plugin_pairing_retained",
                  "native_execution", "old_portable_sha256", "checks", "upgrade_performed", "execution_mode")
        record = {k:receipt[k] for k in fields}
        record["candidate_sha256"] = prepared["archive_sha256"]
    review_trial(record, target, prepared["archive_sha256"], receipt["operations"])
    evidence.write_text(json.dumps(record, indent=2)+"\n", encoding="utf-8")
    print("Candidate transition passed with a disposable signing key. Production verification remains separate.")


if __name__ == "__main__":
    main()
