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
from pathlib import Path, PurePosixPath

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import __version__
from .config import ConfigurationError, atomic_json, check_endpoint


class UpdateError(RuntimeError):
    pass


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
    def __init__(self, data_dir, settings, *, active=lambda: False, install_root=None):
        self.data_dir = Path(data_dir).resolve()
        self.settings = settings
        self.active = active
        self.install_root = Path(install_root).resolve() if install_root else None
        bundled = Path(__file__).with_name("release-public-key.txt")
        self.public_key = settings.get("updates", {}).get("trusted_public_key") or (bundled.read_text().strip() if bundled.exists() else "")

    def _idle(self):
        if self.active():
            raise UpdateError("Finish or cancel the active audit before changing the application.")

    def check(self):
        address = self.settings.get("updates", {}).get("manifest_url", "")
        if not address:
            return {"available": False, "message": "No update feed configured. Signed offline packages can be imported."}
        check_endpoint(address, self.settings, ai=False)
        try:
            with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
                response = client.get(address)
                response.raise_for_status()
                if len(response.content) > 1024 * 1024:
                    raise UpdateError("Update feed is too large.")
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise UpdateError("The update feed could not be read.") from exc
        release = data.get("release", {})
        verify_signature(release, data.get("signature", ""), self.public_key)
        newer = version_tuple(release.get("version")) > version_tuple(__version__)
        return {**release, "available": newer, "verified": True,
                "message": "A publisher-verified update is available." if newer else "No newer release is available."}

    def download(self):
        release = self.check()
        if not release.get("available"):
            raise UpdateError("No newer signed update is available.")
        address = release.get("download_url", "")
        check_endpoint(address, self.settings, ai=False)
        directory = self.data_dir / "updates"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / ("GetItTaxed-" + release["version"] + ".gitu")
        temporary = target.with_suffix(".part")
        try:
            with httpx.Client(timeout=120, follow_redirects=False, trust_env=False) as client:
                with client.stream("GET", address) as response:
                    response.raise_for_status()
                    total = 0
                    with temporary.open("wb") as handle:
                        for chunk in response.iter_bytes():
                            total += len(chunk)
                            if total > 2 * 1024 ** 3:
                                raise UpdateError("Update package exceeds the 2 GiB resource budget.")
                            handle.write(chunk)
            if sha256_file(temporary) != release.get("sha256"):
                raise UpdateError("Downloaded update does not match the signed release hash.")
            self.inspect(temporary)
            os.replace(temporary, target)
            return {"package_path": str(target), "version": release["version"]}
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
                signature = archive.read("signature.ed25519").decode("ascii").strip()
                verify_signature(manifest, signature, self.public_key)
                version_tuple(manifest.get("version"))
                if manifest.get("platform") != "win-x64":
                    raise UpdateError("This package is not for Windows x64.")
                if version_tuple(manifest.get("min_engine_version", "0.1.0")) > version_tuple(__version__):
                    raise UpdateError("Install the required intermediate version first.")
                files = manifest.get("files", {})
                if not files or "app/GetItTaxed.Desktop.exe" not in files:
                    raise UpdateError("The package does not contain the desktop application.")
                if {i.filename for i in entries} != set(files) | {"manifest.json", "signature.ed25519"}:
                    raise UpdateError("Package contents do not match the signed manifest.")
                for name, digest in files.items():
                    _safe_member(name)
                    hasher = hashlib.sha256()
                    with archive.open(name) as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            hasher.update(chunk)
                    if hasher.hexdigest() != digest:
                        raise UpdateError(f"Update integrity check failed for {name}.")
                return {"verified": True, "compatible": True, "version": manifest["version"],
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
                with sqlite3.connect(database) as source, sqlite3.connect(backup / "audit.db") as dest:
                    source.backup(dest)
            script = self._activation_script(root, staging / "app", rollback=False)
            return {"restart_required": True, "version": info["version"], "staged_dir": str(staging), "activation_script": str(script)}
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    def rollback(self):
        self._idle()
        root = self._root()
        previous = root / "rollback"
        if not (previous / "GetItTaxed.Desktop.exe").exists():
            raise UpdateError("There is no previous installed version to restore.")
        script = self._activation_script(root, previous, rollback=True)
        return {"restart_required": True, "version": "previous", "activation_script": str(script)}

    def _activation_script(self, root, incoming, *, rollback):
        def q(path):
            return "'" + str(path).replace("'", "''") + "'"
        target = root / "app"
        backup = root / ("rollback-failed" if rollback else "rollback")
        script = root / "activate-update.ps1"
        content = f"""$ErrorActionPreference = 'Stop'
$deadline = (Get-Date).AddSeconds(90)
while ((Get-Process -Id {os.getpid()},{os.getppid()} -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {{ Start-Sleep -Milliseconds 250 }}
if (Get-Process -Id {os.getpid()},{os.getppid()} -ErrorAction SilentlyContinue) {{ throw 'The audit app did not close; update cancelled.' }}
$target = {q(target)}
$incoming = {q(incoming)}
$backup = {q(backup)}
if (Test-Path $backup) {{ Remove-Item -Recurse -Force $backup }}
Move-Item $target $backup
try {{
    Move-Item $incoming $target
    $probe = Start-Process -FilePath (Join-Path $target 'GetItTaxed.Desktop.exe') -ArgumentList '--smoke-test' -PassThru
    if (-not $probe.WaitForExit(60000)) {{ $probe.Kill(); throw 'New application did not start.' }}
    if ($probe.ExitCode -ne 0) {{ throw 'New application failed its startup check.' }}
    Start-Process -FilePath (Join-Path $target 'GetItTaxed.Desktop.exe')
}} catch {{
    if (Test-Path $target) {{ Remove-Item -Recurse -Force $target }}
    Move-Item $backup $target
    Start-Process -FilePath (Join-Path $target 'GetItTaxed.Desktop.exe')
    throw
}}
"""
        script.write_text(content, encoding="utf-8-sig")
        return script
