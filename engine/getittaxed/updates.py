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
import time
import zipfile
from contextlib import contextmanager, closing, nullcontext
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import __version__
from .architecture import (ArchitectureError, PLATFORM_MARKER, WINDOWS_10_FIRST_BUILD, installed_platform,
                           native_payload_files, validate_payload_platform, validate_platform, windows_build_number)
from .config import ConfigurationError, atomic_json, check_endpoint


class UpdateError(RuntimeError):
    pass


class FeedUnavailable(UpdateError):
    """A network failure is different from a rejected signature."""


REQUIRED_RELEASE_FILES = frozenset({
    "app/GetItTaxed.Desktop.exe", "app/GetItTaxed.Desktop.dll", "app/GetItTaxed.Desktop.runtimeconfig.json",
    "app/engine/python.exe", "app/engine/python312.dll", "app/engine/python312.zip", "app/engine/python312._pth",
    "app/engine/getittaxed/__init__.py", "app/engine/getittaxed/__main__.py", "app/engine/getittaxed/service.py",
})


def required_release_files(target, *, allow_preparation=False):
    validate_platform(target, allow_preparation=allow_preparation)
    if target.startswith("win-"):
        return REQUIRED_RELEASE_FILES
    return frozenset({"app/GetItTaxed.Desktop", "app/GetItTaxed.Desktop.dll",
                      "app/GetItTaxed.Desktop.runtimeconfig.json", "app/engine/runtime/bin/python3.12",
                      "app/engine/getittaxed/__init__.py", "app/engine/getittaxed/__main__.py",
                      "app/engine/getittaxed/service.py", "app/" + PLATFORM_MARKER})


def executable_files(manifest, *, allow_preparation=False):
    """Validate the signed POSIX permission declaration; Windows stays legacy compatible."""
    target = validate_platform(manifest.get("platform"), allow_preparation=allow_preparation)
    names = manifest.get("executable_files", [])
    if not isinstance(names, list) or any(not isinstance(name, str) for name in names) or len(set(names)) != len(names):
        raise UpdateError("The signed executable permission declaration is invalid.")
    if not set(names) <= manifest.get("files", {}).keys():
        raise UpdateError("An executable permission has no matching signed application file.")
    if not target.startswith("win-") and not {"app/" + name for name in native_payload_files(target, allow_preparation=allow_preparation)} <= set(names):
        raise UpdateError("The native desktop and private interpreter require signed executable permissions.")
    return set(names)


def _ordinary_path(path, boundary):
    """Reject links in the mutable installation, including every existing ancestor."""
    path, boundary = Path(path).absolute(), Path(boundary).absolute()
    if ".." in path.parts or not path.is_relative_to(boundary):
        raise UpdateError("An application file escaped its installation directory.")
    for part in (path, *path.parents):
        if part.is_symlink() or (os.name == "nt" and part.exists() and
                                 part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise UpdateError("Application update paths cannot pass through filesystem links.")
        if part == boundary:
            break
    return path


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_supported_host(target, build):
    if target not in ("win-x64", "win-arm64") or type(build) is not int or build < WINDOWS_10_FIRST_BUILD:
        raise UpdateError("Get It Taxed requires 64-bit Windows 10 or Windows 11 on x64 or ARM64.")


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
    if not isinstance(name, str) or any(ord(char) < 32 for char in name):
        raise UpdateError("The update contains an unsafe path.")
    path = PurePosixPath(name)
    if not name or str(path) != name or "\\" in name or ":" in name or path.is_absolute() or any(p in {"..", "."} for p in path.parts):
        raise UpdateError("The update contains an unsafe path.")
    if not path.parts or path.parts[0] != "app":
        raise UpdateError("Update files must be inside the application directory.")
    for part in path.parts:
        if part.rstrip(" .") != part or part.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *("COM"+str(i) for i in range(1,10)), *("LPT"+str(i) for i in range(1,10))}:
            raise UpdateError("The update contains an unsafe Windows filename.")
    return path


class UpdateManager:
    allow_legacy_feed = True
    feed_timeout = 30

    def _client(self, **kwargs):
        """Create a fresh TLS client. Trust is never supplied by a control request."""
        return httpx.Client(**kwargs)

    def __init__(self, data_dir, settings, *, active=lambda: False, install_root=None, inspection_platform=None):
        self.data_dir = Path(data_dir).resolve()
        self.settings = settings
        self.active = active
        self.progress = None
        self._last_progress = None
        self.install_root = Path(install_root).resolve() if install_root else None
        # Publisher tooling may authenticate a different architecture without
        # executing it. Installation, feed selection and rollback never use it.
        self.inspection_platform = validate_platform(inspection_platform) if inspection_platform is not None else None
        bundled = Path(__file__).with_name("release-public-key.txt")
        self.public_key = settings.get("updates", {}).get("trusted_public_key") or (bundled.read_text().strip() if bundled.exists() else "")

    def _notify(self, stage, message, percent, *, indeterminate=False):
        if self.progress is None:
            return
        percent = min(90, max(0, int(percent)))
        # Bound UI event traffic even for many tiny reads. Unknown byte totals
        # still show measured bytes instead of guessing when a transfer ends.
        now = time.monotonic()
        key = (stage, percent, indeterminate)
        if self._last_progress and self._last_progress[0] == key and now - self._last_progress[1] < .35:
            return
        self._last_progress = key, now
        try:
            self.progress({"event": "updates.progress", "data": {
                "stage": stage, "message": message, "percent": percent, "indeterminate": indeterminate}})
        except Exception:
            # A closed progress display must never invalidate a committed journal.
            pass

    def _installed_platform(self, root=None):
        try:
            app = (root or self.install_root) / "app" if (root or self.install_root) else None
            target = installed_platform(app)
            # Explicit installation roots are used by the independent offline
            # verifier for historical platform fixtures. The live client always
            # derives its own package and Windows build.
            if self.install_root is None and Path(__file__).resolve().parents[2].name == "app":
                require_supported_host(target, windows_build_number() if os.name == "nt" else 0)
            return target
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
    def _get(self, client, address, *, headers=None):
        """Follow a bounded chain, reapplying current policy to every destination."""
        previous = None
        for _ in range(6):
            check_endpoint(address, self.settings, ai=False)
            if previous and urlsplit(previous).scheme == "https" and urlsplit(address).scheme != "https":
                raise UpdateError("An update redirect attempted to downgrade HTTPS.")
            with client.stream("GET", address, headers=headers) as response:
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
        self._notify("check", "Checking the signed update list…", 0, indeterminate=True)
        try:
            with self._client(timeout=self.feed_timeout, follow_redirects=False, trust_env=False) as client:
                with self._get(client, address) as response:
                    content = bytearray()
                    for chunk in response.iter_bytes():
                        content.extend(chunk)
                        if len(content) > 1024 * 1024:
                            raise UpdateError("Update feed is too large.")
                    data = json.loads(content)
        except (ValueError, RecursionError, httpx.DecodingError) as exc:
            raise UpdateError("The update feed could not be read.") from exc
        except httpx.HTTPError as exc:
            raise FeedUnavailable("The update feed could not be reached.") from exc
        return self._select_release(data, self._installed_platform())

    def _select_release(self, data, target):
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
        elif target == "win-x64" and self.allow_legacy_feed:
            # Versions 0.1/0.2 consume this exact legacy envelope. The extension
            # does not change it; only x64 clients may use its markerless entry.
            release = data.get("release", {})
            if not isinstance(release, dict):
                raise UpdateError("The update feed has an invalid legacy release.")
            verify_signature(release, data.get("signature", ""), self.public_key)
            if release.get("platform", "win-x64") != target:
                raise UpdateError("The legacy update release is not a Windows x64 package.")
        else:
            raise UpdateError("No signed update for the installed " + target + " platform is available in this feed.")
        if not re.fullmatch(r"[0-9a-f]{64}", str(release.get("sha256", ""))):
            raise UpdateError("The signed update feed has an invalid package hash.")
        newer = version_tuple(release.get("version")) > version_tuple(__version__)
        return {**release, "platform": target, "available": newer, "verified": True,
                "message": "A publisher-verified update is available." if newer else "No newer release is available."}

    def download(self):
        return self._download_verified(self.check())

    def _download_verified(self, release):
        if not release.get("available"):
            raise UpdateError("No newer signed update is available.")
        address = release.get("download_url", "")
        check_endpoint(address, self.settings, ai=False)
        directory = _ordinary_path(self.data_dir / "updates", self.data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / ("GetItTaxed-" + release["version"] + "-" + release["platform"] + ".gitu")
        temporary, metadata = target.with_suffix(".part"), target.with_suffix(".download.json")
        for path in (target, temporary, metadata):
            _ordinary_path(path, directory)
        commitment = {"sha256": release["sha256"], "platform": release["platform"], "version": release["version"]}
        limit = 2 * 1024**3
        self._notify("download", "Looking for a previously downloaded copy…", 1, indeterminate=True)
        try:
            if target.is_file() and sha256_file(target) == release["sha256"]:
                self._notify("verify", "Checking the saved update…", 54)
                inspected = self.inspect(target)
                if inspected["version"] == release["version"] and inspected["platform"] == release["platform"]:
                    return {"package_path": str(target), "version": release["version"], "platform": release["platform"], "cached": True}
            previous = {}
            if metadata.is_file() and metadata.stat().st_size < 4096:
                try:
                    previous = json.loads(metadata.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
            if not isinstance(previous, dict) or previous.get("commitment") != commitment:
                temporary.unlink(missing_ok=True)
                previous = {}
            if temporary.exists() and temporary.stat().st_size > limit:
                temporary.unlink()
            # The URL can contain service credentials; only a signed content
            # commitment and an HTTP validator belong in this local receipt.
            etag = previous.get("etag") if isinstance(previous.get("etag"), str) else None
            atomic_json(metadata, {"commitment": commitment, "etag": etag})
            with self._client(timeout=httpx.Timeout(120, connect=30), follow_redirects=False, trust_env=False) as client:
                for attempt in range(3):
                    offset = temporary.stat().st_size if temporary.is_file() else 0
                    headers = {"Accept-Encoding": "identity"}
                    if offset:
                        headers["Range"] = f"bytes={offset}-"
                        if etag and not etag.startswith("W/"):
                            headers["If-Range"] = etag
                    try:
                        with self._get(client, address, headers=headers) as response:
                            if response.headers.get("content-encoding", "identity").lower() not in ("", "identity"):
                                raise UpdateError("The update server did not provide an identity-encoded download.")
                            append = response.status_code == 206 and offset > 0
                            if response.status_code == 206:
                                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", ""))
                                if not match or int(match[1]) != offset or not offset <= int(match[2]) < int(match[3]) <= limit:
                                    raise UpdateError("The update server returned an inconsistent partial download.")
                                expected_end = int(match[2]) + 1
                                expected_total = int(match[3])
                            elif response.status_code == 200:
                                offset = 0
                                length = response.headers.get("content-length")
                                if length is not None and (not re.fullmatch(r"[0-9]{1,12}", length)
                                                           or not 0 < int(length) <= limit):
                                    raise UpdateError("The update server returned an invalid download size.")
                                expected_total = expected_end = int(length) if length else None
                            else:
                                raise UpdateError("The update server returned an unexpected download response.")
                            current_etag = response.headers.get("etag")
                            if append and etag and current_etag and etag != current_etag:
                                temporary.unlink(missing_ok=True)
                                etag = None
                                if attempt < 2:
                                    continue
                                raise UpdateError("The update changed during transfer; retry the signed download.")
                            etag = current_etag
                            atomic_json(metadata, {"commitment": commitment, "etag": etag})
                            total = offset
                            def downloaded():
                                if expected_total:
                                    self._notify("download", f"Downloaded {total:,} of {expected_total:,} bytes.",
                                                 2 + 50 * total // expected_total)
                                else:
                                    self._notify("download", f"Downloaded {total:,} bytes. Total size unavailable.",
                                                 2, indeterminate=True)
                            downloaded()
                            with temporary.open("ab" if append else "wb") as handle:
                                for chunk in response.iter_bytes():
                                    total += len(chunk)
                                    if total > limit or (expected_end is not None and total > expected_end):
                                        raise UpdateError("Update package exceeds its declared download bounds.")
                                    handle.write(chunk)
                                    downloaded()
                                handle.flush()
                                os.fsync(handle.fileno())
                            if expected_end is not None and total != expected_end:
                                raise httpx.ReadError("The partial update ended before its declared range.")
                            if expected_total is not None and total < expected_total:
                                if attempt < 2:
                                    continue
                                raise httpx.ReadError("The update remains incomplete after bounded download retries.")
                        break
                    except httpx.HTTPError as exc:
                        # A fully received part may produce 416 on a subsequent
                        # request. Only its signed complete hash can accept it.
                        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 416 and temporary.is_file():
                            if sha256_file(temporary) == release["sha256"]:
                                break
                            temporary.unlink(missing_ok=True)
                            etag = None
                        elif isinstance(exc, httpx.HTTPStatusError) and 400 <= exc.response.status_code < 500 and exc.response.status_code not in (408, 429):
                            raise
                        if attempt == 2:
                            raise
                        time.sleep(0.25 * (attempt + 1))
            self._notify("verify", "Checking the download against the signed release…", 53)
            if not temporary.is_file() or sha256_file(temporary) != release["sha256"]:
                raise UpdateError("Downloaded update does not match the signed release hash.")
            inspected = self.inspect(temporary)
            if inspected["manifest"].get("platform") != self._installed_platform() or inspected["version"] != release["version"]:
                raise UpdateError("The downloaded package version or platform differs from the selected signed release.")
            os.replace(temporary, target)
            metadata.unlink(missing_ok=True)
            return {"package_path": str(target), "version": release["version"], "platform": release["platform"]}
        except httpx.HTTPError as exc:
            raise UpdateError("Update download was interrupted. Its verified release identity and partial bytes are retained for Retry; the installed application was not changed.") from exc
        except (UpdateError, ValueError):
            temporary.unlink(missing_ok=True)
            metadata.unlink(missing_ok=True)
            raise

    def inspect(self, package_path):
        return self._inspect(package_path, "verify", 55, 65)

    def _inspect(self, package_path, stage, start, end):
        if not self.public_key:
            raise UpdateError("No trusted publisher key is installed.")
        self._notify(stage, "Checking the publisher signature…", start)
        try:
            with zipfile.ZipFile(package_path) as archive:
                entries = archive.infolist()
                if len({i.filename.casefold() for i in entries}) != len(entries):
                    raise UpdateError("Duplicate update archive paths are prohibited.")
                if sum(i.file_size for i in entries) > 4 * 1024 ** 3:
                    raise UpdateError("Expanded update exceeds the 4 GiB resource budget.")
                for info in entries:
                    kind = stat.S_IFMT(info.external_attr >> 16)
                    if kind not in (0, stat.S_IFREG) or info.is_dir():
                        raise UpdateError("Update archives may contain regular files only.")
                manifest_info = archive.getinfo("manifest.json")
                if manifest_info.file_size > 16 * 1024 ** 2:
                    raise UpdateError("Update manifest exceeds its resource budget.")
                manifest = json.loads(archive.read("manifest.json"))
                if not isinstance(manifest, dict):
                    raise UpdateError("The signed release manifest must be an object.")
                if archive.getinfo("signature.ed25519").file_size > 1024:
                    raise UpdateError("The publisher signature exceeds its resource budget.")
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
                if not isinstance(files, dict) or not required_release_files(payload_platform) <= files.keys():
                    raise UpdateError("The package is missing required desktop or private-engine components.")
                executables = executable_files(manifest)
                if {"app/installed-release.json", "app/installed-release.signature"} & files.keys():
                    raise UpdateError("The installed release receipt is created locally and cannot be supplied by an update.")
                if manifest.get("launcher_protocol", 1) != 1:
                    raise UpdateError("This release requires a newer installer for its startup component.")
                if {i.filename for i in entries} != set(files) | {"manifest.json", "signature.ed25519"}:
                    raise UpdateError("Package contents do not match the signed manifest.")
                complete = 0
                size = sum(archive.getinfo(name).file_size for name in files)
                for index, (name, digest) in enumerate(files.items(), 1):
                    _safe_member(name)
                    if not payload_platform.startswith("win-"):
                        info = archive.getinfo(name)
                        expected_mode = stat.S_IFREG | (0o755 if name in executables else 0o644)
                        if info.create_system != 3 or info.external_attr >> 16 != expected_mode:
                            raise UpdateError("A POSIX file permission differs from its signed release declaration.")
                    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                        raise UpdateError("The update manifest contains an invalid file hash.")
                    hasher = hashlib.sha256()
                    with archive.open(name) as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            hasher.update(chunk)
                            complete += len(chunk)
                            self._notify(stage, f"Verifying file {index:,} of {len(files):,}…",
                                         start + (end - start) * complete // max(1, size))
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
            if app.name != "app" or not any((app / name).is_file() for name in ("GetItTaxed.Desktop.exe", "GetItTaxed.Desktop")):
                raise UpdateError("Updates can be activated only from an installed application.")
            root = app.parent
        _ordinary_path(root, root)
        return root

    def _launcher(self, root):
        target = self._installed_platform(root)
        name = "GetItTaxed.Launcher.exe" if target.startswith("win-") else "GetItTaxed"
        launcher = _ordinary_path(root / name, root)
        if not launcher.is_file() or (not target.startswith("win-") and not os.access(launcher, os.X_OK)):
            raise UpdateError("The stable startup component is missing or not executable. Repair the installation first.")
        return launcher

    def _activation_publisher(self, root, target):
        """POSIX activation must agree with the installer's fixed startup pin.

        A custom inspection key does not authorize changing bootstrap trust.
        Check this before any stage, baseline receipt or user-data snapshot is
        created; the independent launcher still rechecks its own pin later.
        """
        if target.startswith("win-"):
            return
        pin = _ordinary_path(root / "bootstrap/release-public-key.txt", root)
        try:
            if not stat.S_ISREG(pin.lstat().st_mode) or pin.stat().st_size > 256:
                raise ValueError("Invalid bootstrap publisher key file")
            pinned = base64.b64decode(pin.read_text(encoding="ascii").strip(), validate=True)
            selected = base64.b64decode(self.public_key, validate=True)
            Ed25519PublicKey.from_public_bytes(pinned)
            Ed25519PublicKey.from_public_bytes(selected)
        except (OSError, ValueError, TypeError) as exc:
            raise UpdateError("The stable startup publisher key is missing or invalid. Repair the installation before updating.") from exc
        if selected != pinned:
            raise UpdateError("The configured publisher key differs from the stable startup publisher key. "
                              "Use the publisher's installer to migrate publisher keys; no update was staged.")

    def install(self, package_path, *, expected_release=None):
        self._idle()
        info = self._inspect(package_path, "inspect", 66, 72)
        if expected_release is not None:
            if (info["version"] != expected_release["version"] or info["platform"] != expected_release["platform"]
                    or sha256_file(package_path) != expected_release["sha256"]):
                raise UpdateError("The signed package changed during inspection.")
            key_file = "app/engine/getittaxed/release-public-key.txt"
            with zipfile.ZipFile(package_path) as package:
                if key_file not in info["manifest"]["files"] or package.getinfo(key_file).file_size > 256:
                    raise UpdateError("The publisher key is missing or invalid.")
                key = package.read(key_file)
                if (hashlib.sha256(key).hexdigest() != info["manifest"]["files"][key_file]
                        or key.decode("ascii").strip() != self.public_key):
                    raise UpdateError("Use the publisher installer to change update keys.")
        if version_tuple(info["version"]) <= version_tuple(__version__):
            raise UpdateError("Use Rollback for an earlier version; installation requires a newer release.")
        root = self._root()
        if info["manifest"]["platform"] != self._installed_platform(root):
            raise UpdateError("This package cannot change the installed application architecture. Use the native installer for migration.")
        self._launcher(root)
        self._activation_publisher(root, info["platform"])
        if (root / "update-transaction.json").exists():
            raise UpdateError("An update is already prepared. Close and reopen Get It Taxed to finish recovery first.")
        staging = _ordinary_path(root / ".update-staging", root)
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        try:
            with zipfile.ZipFile(package_path) as archive:
                executables = executable_files(info["manifest"])
                files = info["manifest"]["files"]
                complete = 0
                size = sum(archive.getinfo(name).file_size for name in files)
                for index, name in enumerate(files, 1):
                    destination = _ordinary_path(staging / str(_safe_member(name)), root)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(name) as source, destination.open("wb") as target:
                        for chunk in iter(lambda: source.read(1024 * 1024), b""):
                            target.write(chunk)
                            complete += len(chunk)
                            self._notify("stage", f"Preparing file {index:,} of {len(files):,}…",
                                         73 + 10 * complete // max(1, size))
                    # Check the staged bytes too: the selected archive may have changed
                    # after inspection, or the copy could have failed in storage.
                    if sha256_file(destination) != info["manifest"]["files"][name]:
                        raise UpdateError("Staged file differs from the verified release. Activation cancelled.")
                    if not info["platform"].startswith("win-"):
                        destination.chmod(0o755 if name in executables else 0o644)
            atomic_json(staging / "app" / "installed-release.json", info["manifest"])
            if not info["platform"].startswith("win-"):
                with zipfile.ZipFile(package_path) as archive:
                    signature = archive.read("signature.ed25519").decode("ascii").strip()
                verify_signature(info["manifest"], signature, self.public_key)
                (staging / "app" / "installed-release.signature").write_text(signature, encoding="ascii")
            self._notify("backup", "Backing up settings and audit history…", 84)
            backup = self.data_dir / "update-backup"
            backup.mkdir(parents=True, exist_ok=True)
            for name in ("settings.json", "credentials.dpapi"):
                if (self.data_dir / name).exists():
                    shutil.copy2(self.data_dir / name, backup / name)
            for relative in ("audit.db", "memory/memory.sqlite3"):
                database = self.data_dir / relative
                if database.exists():
                    destination = backup / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with closing(sqlite3.connect(database)) as source, closing(sqlite3.connect(destination)) as dest:
                        source.backup(dest)
            self._notify("backup", "Preserving the current version for recovery…", 85)
            self._current_receipt(root)
            launcher = self._prepare_activation(root, staging / "app", rollback=False)
            return {"restart_required": True, "version": info["version"], "staged_dir": str(staging), "activation_executable": str(launcher)}
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    def rollback(self):
        self._idle()
        root = self._root()
        previous = _ordinary_path(root / "rollback", root)
        if not any((previous / name).is_file() for name in ("GetItTaxed.Desktop.exe", "GetItTaxed.Desktop")):
            raise UpdateError("There is no previous installed version to restore.")
        if (root / "update-transaction.json").exists():
            raise UpdateError("An update is already prepared. Close and reopen Get It Taxed first.")
        launcher = self._prepare_activation(root, previous, rollback=True)
        return {"restart_required": True, "version": "previous", "activation_executable": str(launcher)}

    def _current_receipt(self, root):
        """The first installer has no update receipt yet; record its rollback baseline."""
        app = _ordinary_path(root / "app", root)
        receipt = _ordinary_path(app / "installed-release.json", root)
        if receipt.exists():
            return
        platform = self._installed_platform(root)
        if not platform.startswith("win-"):
            # POSIX packages always ship their original exact app manifest.
            # A fresh snapshot would bless corruption that this known baseline
            # already rejects. Preserve its commitments and validate every byte
            # and permission before recording it for independent recovery.
            initial = _ordinary_path(root / "manifest.json", root)
            if not initial.is_file() or initial.stat().st_size > 16 * 1024**2:
                raise UpdateError("The original POSIX installation manifest is missing or oversized; repair the installation before updating.")
            try:
                manifest = json.loads(initial.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise UpdateError("The original POSIX installation manifest is invalid.") from exc
            if not isinstance(manifest, dict) or manifest.get("platform") != platform or manifest.get("version") != __version__ or manifest.get("launcher_protocol", 1) != 1:
                raise UpdateError("The original POSIX installation identity differs from the running application.")
            files = manifest.get("files")
            if not isinstance(files, dict) or not required_release_files(platform) <= files.keys() or {"app/installed-release.json", "app/installed-release.signature"} & files.keys():
                raise UpdateError("The original POSIX installation manifest has an invalid application population.")
            if len({name.casefold() for name in files}) != len(files):
                raise UpdateError("The original POSIX installation manifest contains ambiguous application paths.")
            executables = executable_files(manifest)
            population = set()
            for path in app.rglob("*"):
                _ordinary_path(path, root)
                mode = path.lstat().st_mode
                if stat.S_ISREG(mode):
                    population.add("app/" + path.relative_to(app).as_posix())
                elif not stat.S_ISDIR(mode):
                    raise UpdateError("The current POSIX application contains a non-regular file.")
            if population != set(files):
                raise UpdateError("The current POSIX application population differs from its original installation manifest.")
            for name, expected in files.items():
                member = _safe_member(name)
                path = _ordinary_path(app.joinpath(*member.parts[1:]), root)
                if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected) or sha256_file(path) != expected:
                    raise UpdateError("The current POSIX application bytes differ from the original installation manifest.")
                if stat.S_IMODE(path.stat().st_mode) != (0o755 if name in executables else 0o644):
                    raise UpdateError("The current POSIX application permissions differ from the original installation manifest.")
            atomic_json(receipt, {**manifest, "receipt": "installed baseline"})
            return
        # Legacy Windows 0.1/0.2 installations predate the POSIX manifest
        # contract; retain their existing snapshot-based rollback compatibility.
        # A first-install baseline may have been inspected through a developer CLI.
        # Remove generated caches before recording its immutable rollback files.
        # Existing signed/recorded releases are never silently cleaned or blessed.
        for cache in sorted(app.rglob("__pycache__"), key=lambda path: len(path.parts), reverse=True):
            if cache.is_dir() and not cache.is_symlink():
                shutil.rmtree(cache)
        paths = [_ordinary_path(path, root) for path in sorted(app.rglob("*"))]
        files = {"app/" + path.relative_to(app).as_posix(): sha256_file(path) for path in paths if path.is_file()}
        if not required_release_files(platform) <= files.keys():
            raise UpdateError("The current installation is incomplete and cannot be preserved for rollback.")
        manifest = {"version": __version__, "platform": platform, "launcher_protocol": 1,
                    "files": files, "receipt": "installed baseline"}
        atomic_json(receipt, manifest)

    def _prepare_activation(self, root, incoming, *, rollback, wait_pids=None):
        receipt = _ordinary_path(incoming / "installed-release.json", root)
        if not receipt.is_file():
            raise UpdateError("The selected version has no recorded file manifest.")
        manifest = json.loads(receipt.read_text(encoding="utf-8"))
        if not required_release_files(manifest.get("platform")) <= manifest.get("files", {}).keys():
            raise UpdateError("The selected version is missing required components.")
        executables = executable_files(manifest)
        population = set()
        for candidate in incoming.rglob("*"):
            _ordinary_path(candidate, root)
            if candidate.is_file() and candidate not in (receipt, incoming / "installed-release.signature"):
                population.add("app/" + candidate.relative_to(incoming).as_posix())
        if population != set(manifest["files"]):
            raise UpdateError("The selected version's file population differs from its recorded manifest.")
        files = manifest["files"]
        for index, (name, digest) in enumerate(files.items(), 1):
            self._notify("activate", f"Checking installed file {index:,} of {len(files):,}…",
                         86 + 3 * index // len(files))
            member = _safe_member(name)
            path = _ordinary_path(incoming.joinpath(*member.parts[1:]), root)
            if not path.is_file() or sha256_file(path) != digest:
                raise UpdateError("The selected version differs from its recorded file manifest.")
            if not manifest["platform"].startswith("win-") and stat.S_IMODE(path.stat().st_mode) != (0o755 if name in executables else 0o644):
                raise UpdateError("The selected version differs from its signed executable permissions.")
        incoming_platform = self._payload_platform(manifest.get("platform"), lambda name: (incoming / name).open("rb"),
                                                   "app/" + PLATFORM_MARKER in manifest["files"])
        if incoming_platform != self._installed_platform(root):
            raise UpdateError("The selected version cannot change the installed application architecture.")
        launcher = self._launcher(root)
        self._current_receipt(root)
        owners = [os.getpid(), os.getppid()] if wait_pids is None else list(wait_pids)
        from .plugin_maintenance import drain_clients
        windows = incoming_platform in {"win-x64", "win-arm64"}
        session_gate = drain_clients(root, owners) if windows else nullcontext(owners)
        with session_gate as owners:
            # Keep the activation attempt beside the launcher so an automatic
            # rollback does not immediately reinstall the same version.
            if windows:
                marker = _ordinary_path(root / "last-activation.json", root)
                atomic_json(marker, {"platform": incoming_platform,
                                     "version": __version__ if rollback else manifest["version"]})
            atomic_json(root / "update-transaction.json", {
                "protocol": 1, "operation": "rollback" if rollback else "install", "state": "prepared",
                "incoming": "rollback" if rollback else ".update-staging/app",
                "backup": "rollback-failed" if rollback else "rollback",
                "manifest_sha256": sha256_file(receipt),
                "previous_manifest_sha256": sha256_file(root / "app" / "installed-release.json"),
                "platform": incoming_platform, "wait_pids": owners,
            })
        self._notify("activate", "Update prepared. Restarting Get It Taxed…", 90)
        return launcher
