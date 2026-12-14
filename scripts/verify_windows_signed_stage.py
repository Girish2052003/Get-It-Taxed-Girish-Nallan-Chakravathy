"""Authenticate the exact staged population of an isolated Windows test installation."""
import base64
import hashlib
from pathlib import Path
import tempfile
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from getittaxed import __version__
from getittaxed.updates import UpdateError, UpdateManager, canonical, sha256_file


def _inspector(root, platform, public):
    return UpdateManager(root / "test-state", {"updates": {"trusted_public_key": public}},
                         inspection_platform=platform)


def _public(key):
    return base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii")


def validate_stage(incoming, platform, files):
    """The temporary key signs only a test copy. Never replace the application's trusted key."""
    if platform not in ("win-x86", "win-x64", "win-arm64") or incoming.name != "app":
        raise ValueError("An isolated Windows stage is required")
    current = {"app/" + p.relative_to(incoming).as_posix(): sha256_file(p)
               for p in sorted(incoming.rglob("*")) if p.is_file()}
    if not files or current != files:
        raise ValueError("Windows update discovery changed")
    payload = {"version": __version__, "platform": platform, "files": current}
    message = canonical(payload)
    key = Ed25519PrivateKey.generate()
    with tempfile.TemporaryDirectory(prefix="native-stage-") as directory:
        root = Path(directory)
        package = root / "probe.zip"
        with zipfile.ZipFile(package, "x", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("manifest.json", message)
            archive.writestr("signature.ed25519", base64.b64encode(key.sign(message)))
            for relative in current:
                archive.write(incoming.parent / relative, relative)
        try:
            _inspector(root, platform, _public(Ed25519PrivateKey.generate())).inspect(package)
        except UpdateError as exc:
            if "signature verification failed" not in str(exc):
                raise
        else:
            raise AssertionError("A different publisher key accepted this update")
        result = _inspector(root, platform, _public(key)).inspect(package)
        if result.get("verified") is not True or result.get("manifest") != payload:
            raise AssertionError("The installed candidate and signed archive populations differ")
        return {"ephemeral_test_key": True, "wrong_key_rejected": True, "package_verified": True,
                "same_version": True, "published_upgrade": False, "version": __version__, "platform": platform,
                "files": len(current), "manifest_sha256": hashlib.sha256(message).hexdigest(),
                "package_sha256": sha256_file(package)}
