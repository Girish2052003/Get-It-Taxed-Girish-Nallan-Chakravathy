"""Rebuild an authenticated update using public metadata and tested portable bytes."""
import argparse
import json
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from sign_release import write_signed_archive
from getittaxed.updates import UpdateManager, sha256_file, verify_signature, version_tuple


def rebuild(portable, metadata, output, public_key):
    manifest = json.loads((metadata / "manifest.json").read_text(encoding="utf-8"))
    signature = (metadata / "signature.ed25519").read_text(encoding="ascii").strip()
    feed = json.loads((metadata / "feed.json").read_text(encoding="utf-8"))
    verify_signature(manifest, signature, public_key)
    verify_signature(feed["release"], feed["signature"], public_key)
    version_tuple(manifest["version"])
    if manifest["version"] != feed["release"]["version"]:
        raise ValueError("Manifest and signed feed identify different versions.")
    if feed["release"].get("platform", "win-x64") != manifest["platform"]:
        raise ValueError("Manifest and signed feed identify different platforms.")
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        with zipfile.ZipFile(portable) as package:
            names = [entry.filename for entry in package.infolist() if not entry.is_dir()]
            if len(names) != len(set(name.casefold() for name in names)):
                raise ValueError("Duplicate portable file path.")
            actual = {name for name in names if name.startswith("app/")}
            if actual != set(manifest["files"]):
                raise ValueError("Tested portable file population differs from the signed manifest.")
            for name in sorted(actual):
                parts = PurePosixPath(name)
                if parts.is_absolute() or any(p in {"..", "."} for p in parts.parts) or "\\" in name or ":" in name:
                    raise ValueError("Unsafe portable path.")
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(name) as source, target.open("wb") as destination:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        destination.write(chunk)
                if sha256_file(target) != manifest["files"][name]:
                    raise ValueError("Portable application bytes differ from the publisher commitment.")
        output.parent.mkdir(parents=True, exist_ok=True)
        write_signed_archive(root, manifest, signature, output)
        if sha256_file(output) != feed["release"]["sha256"]:
            output.unlink()
            raise ValueError("Reconstructed package differs from the signed download hash.")
        UpdateManager(root / "verification", {"updates": {"trusted_public_key": public_key}},
                      inspection_platform=manifest["platform"]).inspect(output)
    return {"version": manifest["version"], "sha256": sha256_file(output), "files": len(manifest["files"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("portable", type=Path)
    parser.add_argument("metadata", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--public-key", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(rebuild(args.portable, args.metadata, args.output, args.public_key.read_text().strip())))
