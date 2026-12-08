"""Publisher-only offline signing. Never distribute the private key with the app."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed.updates import UpdateManager, canonical, sha256_file


def sign_release(root: Path, key_file: Path, output: Path, *, download_url: str = "", feed: Path | None = None):
    root, key_file, output = root.resolve(), key_file.resolve(), output.resolve()
    if key_file.is_relative_to(root):
        raise ValueError("Keep the publisher private key outside the release directory.")
    key = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("Publisher key must be an Ed25519 private key.")
    public = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode("ascii")
    pinned = root / "app" / "engine" / "getittaxed" / "release-public-key.txt"
    if not pinned.is_file() or pinned.read_text(encoding="utf-8").strip() != public:
        raise ValueError("The signing key does not match the public key in the application.")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    actual = {path.relative_to(root).as_posix(): sha256_file(path)
              for path in sorted((root / "app").rglob("*")) if path.is_file()}
    if manifest.get("files") != actual:
        raise ValueError("Application bytes do not match the build manifest; rebuild before signing.")
    signature = base64.b64encode(key.sign(canonical(manifest))).decode("ascii")
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=".signing-", dir=output.parent)
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("manifest.json", canonical(manifest))
            archive.writestr("signature.ed25519", signature)
            for name in sorted(actual):
                archive.write(root / name, name)
        with tempfile.TemporaryDirectory() as inspection:
            UpdateManager(inspection, {"updates": {"trusted_public_key": public}}).inspect(temporary)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    release = {"version": manifest["version"], "sha256": sha256_file(output),
               "download_url": download_url, "release_notes": manifest.get("release_notes", "")}
    if feed is not None:
        if not download_url.startswith("https://"):
            raise ValueError("A feed requires the final HTTPS package download URL.")
        feed.parent.mkdir(parents=True, exist_ok=True)
        feed.write_text(json.dumps({"release": release, "signature": base64.b64encode(key.sign(canonical(release))).decode("ascii")}, indent=2), encoding="utf-8")
    return {"package": str(output), "version": manifest["version"], "sha256": release["sha256"], "files": len(actual)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Unpacked tested portable release containing app/ and manifest.json")
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--download-url", default="")
    parser.add_argument("--feed", type=Path)
    args = parser.parse_args()
    result = sign_release(args.root, args.key_file, args.output, download_url=args.download_url, feed=args.feed)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
