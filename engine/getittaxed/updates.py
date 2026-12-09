"""Pinned-signature offline/online updates, staging, and reversible activation."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from contextlib import contextmanager, closing
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import __version__
from .architecture import (ArchitectureError, PLATFORM_MARKER, installed_platform,
                           validate_payload_platform, validate_platform)
from .config import ConfigurationError, atomic_json, check_endpoint


class UpdateError(RuntimeError):
    pass


REQUIRED_RELEASE_FILES = frozenset({
    "app/GetItTaxed.Desktop.exe", "app/GetItTaxed.Desktop.dll", "app/GetItTaxed.Desktop.runtimeconfig.json",
    "app/engine/python.exe", "app/engine/python312.dll", "app/engine/python312.zip", "app/engine/python312._pth",
    "app/engine/getittaxed/__init__.py", "app/engine/getittaxed/__main__.py", "app/engine/getittaxed/service.py",
})


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def version_tuple(version):
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise UpdateError("Invalid release version.")
    return tuple(map(int, version.split(".")))


def verify_signature(payload, signature, public_key):
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key, validate=True)).verify(
            base64.b64decode(signature, validate=True), canonical(payload))
    except (ValueError, InvalidSignature, TypeError) as exc:
        raise UpdateError("Publisher signature verification failed. This update was not accepted.") from exc


def _safe_member(name):
    path = PurePosixPath(name)
    if not name or "\\" in name or ":" in name or path.is_absolute() or any(p in {"..", "."} for p in path.parts):
        raise UpdateError("The update contains an unsafe path.")
    if not path.parts or path.parts[0] != "app":
        raise UpdateError("Update files must be inside the application directory.")
    for part in path.parts:
        if part.rstrip(" .") != part or part.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *("COM"+str(i) for i in range(1,10)), *("LPT"+str(i) for i in range(1,10))}:
            raise UpdateError("The update contains an unsafe Windows filename.")
    return path


class UpdateManager:
    def __init__(self, data_dir, settings, *, active=lambda: False, install_root=None, inspection_platform=None):
        self.data_dir = Path(data_dir).resolve()
        self.settings = settings
        self.active = active
        self.install_root = Path(install_root).resolve() if install_root else None
        # Publisher tooling may authenticate a different architecture without
        # executing it. Installation, feed selection and rollback never use it.
        self.inspection_platform = validate_platform(inspection_platform) if inspection_platform is not None else None
        bundled = Path(__file__).with_name("release-public-key.txt")
        self.public_key = settings.get("updates", {}).get("trusted_public_key") or (bundled.read_text().strip() if bundled.exists() else "")

    def _installed_platform(self, root=None):
        try:
            app = (root or self.install_root) / "app" if (root or self.install_root) else None
            return installed_platform(app)
        except (ArchitectureError, OSError) as exc:
            raise UpdateError(str(exc)) from exc

    @staticmethod
    def _payload_platform(expected, opener, marker_present=False):
        try:
            return validate_payload_platform(expected, opener, marker_present)
        except (ArchitectureError, OSError) as exc:
            raise UpdateError(str(exc)) from exc

    def _idle(self):
        if self.active():
            raise UpdateError("Finish or cancel the active audit before changing the application.")

    @contextmanager
    def _get(self, client, address):
        """Follow a bounded chain, reapplying current policy to every destination."""
        previous = None
        for _ in range(6):
            check_endpoint(address, self.settings, ai=False)
            if previous and urlsplit(previous).scheme == "https" and urlsplit(address).scheme != "https":
                raise UpdateError("An update redirect attempted to downgrade HTTPS.")
            with client.stream("GET", address) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise UpdateError("The update server returned an invalid redirect.")
                    previous, address = address, urljoin(address, location)
                    continue
                response.raise_for_status()
                yield response
                return
        raise UpdateError("The update server redirected too many times.")

    def check(self):
        address = self.settings.get("updates", {}).get("manifest_url", "")
        if not address:
            return {"available": False, "message": "No update feed configured. Signed offline packages can be imported."}
        check_endpoint(address, self.settings, ai=False)
        try:
            with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
                with self._get(client, address) as response:
                    content = bytearray()
                    for chunk in response.iter_bytes():
                        content.extend(chunk)
                        if len(content) > 1024 * 1024:
                            raise UpdateError("Update feed is too large.")
                    data = json.loads(content)
        except (httpx.HTTPError, ValueError) as exc:
            raise UpdateError("The update feed could not be read.") from exc
        target = self._installed_platform()
        if not isinstance(data, dict):
            raise UpdateError("The signed update feed must be an object.")
        releases = data.get("releases", {})
        if not isinstance(releases, dict):
            raise UpdateError("The update feed has an invalid platform catalogue.")
        if target in releases:
            envelope = releases[target]
            if not isinstance(envelope, dict) or not isinstance(envelope.get("release"), dict):
                raise UpdateError("The update feed has an invalid platform release.")
            release = envelope["release"]
            verify_signature(release, envelope.get("signature", ""), self.public_key)
            if release.get("platform") != target:
                raise UpdateError("The signed update release does not match the installed platform.")
        elif target == "win-x64":
            # Versions 0.1/0.2 consume this exact legacy envelope. The extension
            # does not change it; only x64 clients may use its markerless entry.
            release = data.get("release", {})
            if not isinstance(release, dict):
                raise UpdateError("The update feed has an invalid legacy release.")
            verify_signature(release, data.get("signature", ""), self.public_key)
            if release.get("platform", "win-x64") != target:
                raise UpdateError("The legacy update release is not a Windows x64 package.")
        else:
            raise UpdateError("No signed update for the installed Windows ARM64 platform is available in this feed.")
        if not re.fullmatch(r"[0-9a-f]{64}", str(release.get("sha256", ""))):
            raise UpdateError("The signed update feed has an invalid package hash.")
        newer = version_tuple(release.get("version")) > version_tuple(__version__)
        return {**release, "platform": target, "available": newer, "verified": True,
                "message": "A publisher-verified update is available." if newer else "No newer release is available."}

    def download(self):
        release = self.check()
        if not release.get("available"):
            raise UpdateError("No newer signed update is available.")
        address = release.get("download_url", "")
        check_endpoint(address, self.settings, ai=False)
        directory = self.data_dir / "updates"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / ("GetItTaxed-" + release["version"] + "-" + release["platform"] + ".gitu")
        temporary = target.with_suffix(".part")
        try:
            with httpx.Client(timeout=120, follow_redirects=False, trust_env=False) as client:
                with self._get(client, address) as response:
                    total = 0
                    with temporary.open("wb") as handle:
                        for chunk in response.iter_bytes():
                            total += len(chunk)
                            if total > 2 * 1024 ** 3:
                                raise UpdateError("Update package exceeds the 2 GiB resource budget.")
                            handle.write(chunk)
            if sha256_file(temporary) != release.get("sha256"):
                raise UpdateError("Downloaded update does not match the signed release hash.")
            inspected = self.inspect(temporary)
            if inspected["manifest"].get("platform") != self._installed_platform() or inspected["version"] != release["version"]:
                raise UpdateError("The downloaded package version or platform differs from the selected signed release.")
            os.replace(temporary, target)
            return {"package_path": str(target), "version": release["version"], "platform": release["platform"]}
        except httpx.HTTPError as exc:
            raise UpdateError("Update download failed. The installed application was not changed.") from exc
        finally:
            temporary.unlink(missing_ok=True)

    def inspect(self, package_path):
        if not self.public_key:
            raise UpdateError("No trusted publisher key is installed.")
        try:
            with zipfile.ZipFile(package_path) as archive:
                entries = archive.infolist()
                if len({i.filename.casefold() for i in entries}) != len(entries):
                    raise UpdateError("Duplicate update archive paths are prohibited.")
                if sum(i.file_size for i in entries) > 4 * 1024 ** 3:
                    raise UpdateError("Expanded update exceeds the 4 GiB resource budget.")
                for info in entries:
                    if stat.S_ISLNK(info.external_attr >> 16) or info.is_dir():
                        raise UpdateError("Update archives may contain regular files only.")
                manifest_info = archive.getinfo("manifest.json")
                if manifest_info.file_size > 16 * 1024 ** 2:
                    raise UpdateError("Update manifest exceeds its resource budget.")
                manifest = json.loads(archive.read("manifest.json"))
                if not isinstance(manifest, dict):
                    raise UpdateError("The signed release manifest must be an object.")
                signature = archive.read("signature.ed25519").decode("ascii").strip()
                verify_signature(manifest, signature, self.public_key)
                version_tuple(manifest.get("version"))
                try:
                    payload_platform = validate_platform(manifest.get("platform"))
                except ArchitectureError as exc:
                    raise UpdateError(str(exc)) from exc
                if version_tuple(manifest.get("min_engine_version", "0.1.0")) > version_tuple(__version__):
                    raise UpdateError("Install the required intermediate version first.")
                files = manifest.get("files", {})
                if not isinstance(files, dict) or not REQUIRED_RELEASE_FILES <= files.keys():
                    raise UpdateError("The package is missing required desktop or private-engine components.")
                if "app/installed-release.json" in files:
                    raise UpdateError("The installed release receipt is created locally and cannot be supplied by an update.")
                if manifest.get("launcher_protocol", 1) != 1:
                    raise UpdateError("This release requires a newer installer for its startup component.")
                if {i.filename for i in entries} != set(files) | {"manifest.json", "signature.ed25519"}:
                    raise UpdateError("Package contents do not match the signed manifest.")
                for name, digest in files.items():
                    _safe_member(name)
                    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                        raise UpdateError("The update manifest contains an invalid file hash.")
                    hasher = hashlib.sha256()
                    with archive.open(name) as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            hasher.update(chunk)
                    if hasher.hexdigest() != digest:
                        raise UpdateError(f"Update integrity check failed for {name}.")
                self._payload_platform(payload_platform, lambda name: archive.open("app/" + name), "app/" + PLATFORM_MARKER in files)
                expected_platform = self.inspection_platform or self._installed_platform()
                if payload_platform != expected_platform:
                    raise UpdateError("This package does not match the installed application platform. Use the native installer for an architecture migration.")
                return {"verified": True, "compatible": True, "version": manifest["version"],
                        "platform": payload_platform,
                        "files": len(files), "release_notes": manifest.get("release_notes", ""),
                        "manifest": manifest, "message": "Publisher signature and every file hash verified."}
        except (OSError, zipfile.BadZipFile, KeyError, ValueError) as exc:
            raise UpdateError("This is not a valid signed update package.") from exc

    def _root(self):
        root = self.install_root
        if root is None:
            # Installed layout: <root>/app/engine/getittaxed/updates.py.
            app = Path(__file__).resolve().parents[2]
            if app.name != "app" or not (app / "GetItTaxed.Desktop.exe").exists():
                raise UpdateError("Updates can be activated only from an installed Windows application.")
            root = app.parent
        return root

    def install(self, package_path):
        self._idle()
        info = self.inspect(package_path)
        if version_tuple(info["version"]) <= version_tuple(__version__):
            raise UpdateError("Use Rollback for an earlier version; installation requires a newer release.")
        root = self._root()
        if info["manifest"]["platform"] != self._installed_platform(root):
            raise UpdateError("This package cannot change the installed application architecture. Use the native installer for migration.")
        if not (root / "GetItTaxed.Launcher.exe").is_file():
            raise UpdateError("The stable startup component is missing. Run the installer to repair the application.")
        if (root / "update-transaction.json").exists():
            raise UpdateError("An update is already prepared. Close and reopen Get It Taxed to finish recovery first.")
        staging = root / ".update-staging"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        try:
            with zipfile.ZipFile(package_path) as archive:
                for name in info["manifest"]["files"]:
                    destination = staging / str(_safe_member(name))
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(name) as source, destination.open("wb") as target:
                        shutil.copyfileobj(source, target, 1024 * 1024)
                    # Check the staged bytes too: the selected archive may have changed
                    # after inspection, or the copy could have failed in storage.
                    if sha256_file(destination) != info["manifest"]["files"][name]:
                        raise UpdateError("Staged file differs from the verified release. Activation cancelled.")
            atomic_json(staging / "app" / "installed-release.json", info["manifest"])
            backup = self.data_dir / "update-backup"
            backup.mkdir(parents=True, exist_ok=True)
            for name in ("settings.json", "credentials.dpapi"):
                if (self.data_dir / name).exists():
                    shutil.copy2(self.data_dir / name, backup / name)
            database = self.data_dir / "audit.db"
            if database.exists():
                with closing(sqlite3.connect(database)) as source, closing(sqlite3.connect(backup / "audit.db")) as dest:
                    source.backup(dest)
            self._current_receipt(root)
            launcher = self._prepare_activation(root, staging / "app", rollback=False)
            return {"restart_required": True, "version": info["version"], "staged_dir": str(staging), "activation_executable": str(launcher)}
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    def rollback(self):
        self._idle()
        root = self._root()
        previous = root / "rollback"
        if not (previous / "GetItTaxed.Desktop.exe").exists():
            raise UpdateError("There is no previous installed version to restore.")
        if (root / "update-transaction.json").exists():
            raise UpdateError("An update is already prepared. Close and reopen Get It Taxed first.")
        launcher = self._prepare_activation(root, previous, rollback=True)
        return {"restart_required": True, "version": "previous", "activation_executable": str(launcher)}

    def _current_receipt(self, root):
        """The first installer has no update receipt yet; record its rollback baseline."""
        app = root / "app"
        receipt = app / "installed-release.json"
        if receipt.exists():
            return
        # A first-install baseline may have been inspected through a developer CLI.
        # Remove generated caches before recording its immutable rollback files.
        # Existing signed/recorded releases are never silently cleaned or blessed.
        for cache in sorted(app.rglob("__pycache__"), key=lambda path: len(path.parts), reverse=True):
            if cache.is_dir() and not cache.is_symlink():
                shutil.rmtree(cache)
        files = {"app/" + path.relative_to(app).as_posix(): sha256_file(path)
                 for path in sorted(app.rglob("*")) if path.is_file()}
        if not REQUIRED_RELEASE_FILES <= files.keys():
            raise UpdateError("The current installation is incomplete and cannot be preserved for rollback.")
        platform = self._installed_platform(root)
        atomic_json(receipt, {"version": __version__, "platform": platform, "launcher_protocol": 1,
                              "files": files, "receipt": "installed baseline"})

    def _prepare_activation(self, root, incoming, *, rollback, wait_pids=None):
        launcher = root / "GetItTaxed.Launcher.exe"
        if not launcher.is_file():
            raise UpdateError("The stable startup component is missing. Repair the installation first.")
        receipt = incoming / "installed-release.json"
        if not receipt.is_file():
            raise UpdateError("The selected version has no recorded file manifest.")
        manifest = json.loads(receipt.read_text(encoding="utf-8"))
        if not REQUIRED_RELEASE_FILES <= manifest.get("files", {}).keys():
            raise UpdateError("The selected version is missing required components.")
        for name, digest in manifest["files"].items():
            member = _safe_member(name)
            path = incoming.joinpath(*member.parts[1:])
            if not path.is_file() or sha256_file(path) != digest:
                raise UpdateError("The selected version differs from its recorded file manifest.")
        incoming_platform = self._payload_platform(manifest.get("platform"), lambda name: (incoming / name).open("rb"),
                                                   "app/" + PLATFORM_MARKER in manifest["files"])
        if incoming_platform != self._installed_platform(root):
            raise UpdateError("The selected version cannot change the installed application architecture.")
        self._current_receipt(root)
        atomic_json(root / "update-transaction.json", {
            "protocol": 1, "operation": "rollback" if rollback else "install", "state": "prepared",
            "incoming": "rollback" if rollback else ".update-staging/app",
            "backup": "rollback-failed" if rollback else "rollback",
            "manifest_sha256": sha256_file(receipt),
            "previous_manifest_sha256": sha256_file(root / "app" / "installed-release.json"),
            "platform": incoming_platform,
            "wait_pids": [os.getpid(), os.getppid()] if wait_pids is None else list(wait_pids),
        })
        return launcher
