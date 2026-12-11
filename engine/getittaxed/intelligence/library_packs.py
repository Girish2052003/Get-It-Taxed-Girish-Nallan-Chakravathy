"""Admit explicit offline ML library archives outside the signed application.

This is a local executable-code import, not a publisher certificate. The OS
user/data-directory boundary applies. Revalidation caches hashes only while the
complete file population and inode/size/time/mode fingerprint remain unchanged.
Windows cache reuse also requires a live, unchanged directory notification.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import platform as platform_module
import re
import shutil
import stat
import struct
import sys
import tempfile
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from .file_changes import current_change_guard, guard_unchanged

KIND = "get-it-taxed-ml-library-pack"
MAX_FILES = 100000
MAX_BYTES = 16 * 1024 ** 3
MAX_ARCHIVE_BYTES = 8 * 1024 ** 3
MAX_MANIFEST_BYTES = 32 * 1024 ** 2
SHA256 = re.compile(r"^[0-9a-f]{64}$")
RESERVED = {"sitecustomize", "sitecustomize.py", "usercustomize", "usercustomize.py", "getittaxed", "getittaxed.py"}


class AdmissionChanged(ValueError):
    """The notification invalidated this pass, even if its hashes matched."""


def runtime_identity():
    from getittaxed.architecture import architecture_info
    info = architecture_info()
    target = info.get("process_platform")
    if target not in {"win-x86", "win-x64", "win-arm64", "linux-x64", "linux-arm64"}:
        raise ValueError("This process has no admitted optional-ML library platform")
    return {"platform": target, "python": {"implementation": sys.implementation.name,
            "major": sys.version_info.major, "minor": sys.version_info.minor,
            "abi": f"cp{sys.version_info.major}{sys.version_info.minor}"}}


def canonical_name(value):
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value or ":" in value:
        raise ValueError("The library archive contains an invalid path")
    name = PurePosixPath(value)
    if name.is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError("The library archive contains a path traversal")
    if any(part.rstrip(" .") != part or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", part) for part in name.parts):
        raise ValueError("The library archive contains a nonportable path")
    if name.parts[0].casefold() in RESERVED or name.name.casefold() in RESERVED or name.suffix.casefold() == ".pth":
        raise ValueError("Library packs cannot execute startup .pth/customization files or replace the application")
    return name.as_posix()


def linked(path):
    value = path.lstat()
    return stat.S_ISLNK(value.st_mode) or bool(getattr(value, "st_file_attributes", 0) & 0x400)


def signature(value):
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns, stat.S_IMODE(value.st_mode))


def file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def strict_json(value):
    def unique(entries):
        result = {}
        for key, item in entries:
            if key in result:
                raise ValueError("ML library metadata contains a duplicate JSON key")
            result[key] = item
        return result
    def nonfinite(value):
        raise ValueError("ML library metadata contains a non-finite JSON value")
    return json.loads(value, object_pairs_hook=unique, parse_constant=nonfinite)


def native_identity(path, target):
    """Validate native headers without importing or running the library."""
    abi = re.search(r"(?:cpython-|\.cp)(\d{2,3})(?:[-_.])", Path(path).name)
    if abi and abi.group(1) != f"{sys.version_info.major}{sys.version_info.minor}":
        raise ValueError("A native extension filename targets a different Python ABI")
    with Path(path).open("rb") as handle:
        header = handle.read(64)
        if header[:4] == b"\x7fELF":
            if len(header) < 20 or header[4] not in (1, 2) or header[5] not in (1, 2):
                raise ValueError("Malformed ELF library image")
            machine = struct.unpack(("<" if header[5] == 1 else ">") + "H", header[18:20])[0]
            expected = {"linux-x64": (62, 2), "linux-arm64": (183, 2)}.get(target)
            if expected != (machine, header[4]) or header[5] != (1 if sys.byteorder == "little" else 2):
                raise ValueError("A native ML library has a different process architecture")
            minimum = ()
            handle.seek(0)
            carry = b""
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                combined = carry + block
                for version in re.findall(rb"GLIBC_(\d+\.\d+(?:\.\d+)?)", combined):
                    minimum = max(minimum, tuple(map(int, version.split(b"."))))
                carry = combined[-64:]
            return {"format": "ELF", "machine": machine, "glibc": list(minimum)}
        if header[:2] == b"MZ":
            if len(header) < 64:
                raise ValueError("Malformed PE library image")
            offset = struct.unpack("<I", header[60:64])[0]
            if offset > 16 * 1024 ** 2:
                raise ValueError("Invalid PE header location")
            handle.seek(offset)
            pe = handle.read(26)
            if len(pe) < 26 or pe[:4] != b"PE\x00\x00":
                raise ValueError("Malformed PE library image")
            machine = struct.unpack("<H", pe[4:6])[0]
            expected = {"win-x86": 0x14c, "win-x64": 0x8664, "win-arm64": 0xaa64}.get(target)
            magic = struct.unpack("<H", pe[24:26])[0]
            if machine != expected or magic != (0x10b if target == "win-x86" else 0x20b):
                raise ValueError("A native ML library has a different process architecture")
            return {"format": "PE", "machine": machine}
        if header[:4] in {b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}:
            raise ValueError("A library pack for Windows/Linux contains a foreign Mach-O image")
        if Path(path).suffix.lower() in {".pyd", ".dll", ".so", ".dylib", ".exe"} or re.search(r"\.so\.[0-9]", Path(path).name):
            raise ValueError("A declared native library has no recognized native header")
    return None


def validate_manifest(manifest):
    identity = runtime_identity()
    if not isinstance(manifest, dict) or type(manifest.get("schema")) is not int or manifest.get("schema") != 1 or manifest.get("kind") != KIND:
        raise ValueError("Unknown ML library-pack manifest")
    if manifest.get("platform") != identity["platform"] or manifest.get("python") != identity["python"]:
        raise ValueError("The ML library pack targets a different process platform or Python ABI")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
        raise ValueError("Invalid ML library-pack file population")
    folded, total = set(), 0
    for name, record in files.items():
        canonical_name(name)
        if name.casefold() in folded:
            raise ValueError("The library pack has colliding paths")
        folded.add(name.casefold())
        if not isinstance(record, dict) or not SHA256.fullmatch(str(record.get("sha256", ""))):
            raise ValueError("A library file has an invalid SHA-256 commitment")
        if type(record.get("bytes")) is not int or not 0 <= record["bytes"] <= MAX_BYTES or type(record.get("executable")) is not bool:
            raise ValueError("A library file has invalid size or mode metadata")
        total += record["bytes"]
    if total > MAX_BYTES:
        raise ValueError("The library pack exceeds the extracted-byte budget")
    distributions = manifest.get("distributions", [])
    if not isinstance(distributions, list) or len(distributions) > 1000:
        raise ValueError("Invalid library distribution metadata")
    for record in distributions:
        if not isinstance(record, dict) or not isinstance(record.get("name"), str) or not isinstance(record.get("version"), str):
            raise ValueError("Invalid library distribution identity")
    return total


class LibraryPacks:
    def __init__(self, data_dir):
        base = Path(data_dir).resolve()
        self.root = base / "intelligence" / "runtimes"
        if (base / "intelligence").exists() and linked(base / "intelligence"):
            raise ValueError("The ML library store cannot be a filesystem link")
        if self.root.exists() and linked(self.root):
            raise ValueError("The ML library store cannot be a filesystem link")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if linked(base / "intelligence") or linked(self.root):
            raise ValueError("The ML library store cannot be a filesystem link")
        self._cache = {}
        self._metadata_cache = {}
        self._change_guards = {}
        self._lock = threading.RLock()

    def _discard_cache(self, identity):
        self._cache.pop(identity, None)
        self._metadata_cache.pop(identity, None)
        guard = self._change_guards.pop(identity, None)
        if guard is not None:
            guard.close()

    def close(self):
        with self._lock:
            for identity in list(self._change_guards):
                self._discard_cache(identity)

    def _population(self, root):
        root_stat = root.lstat()
        if (stat.S_ISLNK(root_stat.st_mode) or bool(getattr(root_stat, "st_file_attributes", 0) & 0x400)
                or not stat.S_ISDIR(root_stat.st_mode)):
            raise ValueError("The admitted library directory became a link")
        population, fingerprint = {}, {".": signature(root_stat)}
        pending = [(str(root), "")]
        while pending:
            directory, prefix = pending.pop()
            with os.scandir(directory) as entries:
                for entry in entries:
                    # Windows DirEntry.stat uses cached enumeration metadata
                    # with zero file identity. Read current non-following stat
                    # there; POSIX DirEntry.stat already makes that system call.
                    # Manifest admission validates spelling and exact population.
                    observed = (os.stat(entry.path, follow_symlinks=False) if os.name == "nt"
                                else entry.stat(follow_symlinks=False))
                    if (stat.S_ISLNK(observed.st_mode)
                            or bool(getattr(observed, "st_file_attributes", 0) & 0x400)):
                        raise ValueError("An admitted library contains a link or special file")
                    relative = prefix + entry.name
                    if stat.S_ISDIR(observed.st_mode):
                        fingerprint[relative + "/"] = signature(observed)
                        pending.append((entry.path, relative + "/"))
                    elif stat.S_ISREG(observed.st_mode):
                        population[relative] = entry.path
                        fingerprint[relative] = signature(observed)
                        if len(population) > MAX_FILES:
                            raise ValueError("An admitted library exceeds its file budget")
                    else:
                        raise ValueError("An admitted library contains a link or special file")
        return population, fingerprint

    def _check(self, directory):
        for attempt in range(2):
            try:
                return self._checked(directory)
            except AdmissionChanged:
                # Windows can notify for delayed metadata updates as well as
                # changed bytes. The entire pass loses its authority. Retry
                # once with a new guard and no metadata/hash cache; never clear
                # a signalled handle and reuse its previous proof. A second
                # signal fails closed, while an actual hash/population/native
                # violation is never retried.
                self._discard_cache(directory.name)
                if attempt:
                    raise
            except Exception:
                self._discard_cache(directory.name)
                raise

    def _checked(self, directory):
        receipt_path, manifest_path = directory / "receipt.json", directory / "manifest.json"
        if linked(directory) or linked(receipt_path) or linked(manifest_path):
            raise ValueError("The admitted library metadata is linked")
        guard, reusable = current_change_guard(directory, self._change_guards.get(directory.name), required=os.name == "nt")
        if guard is None:
            self._change_guards.pop(directory.name, None)
        else:
            self._change_guards[directory.name] = guard
        if not reusable:
            self._cache.pop(directory.name, None)
            self._metadata_cache.pop(directory.name, None)
        if manifest_path.stat().st_size > MAX_MANIFEST_BYTES or receipt_path.stat().st_size > MAX_MANIFEST_BYTES:
            raise ValueError("Oversized admitted library metadata")
        metadata_fingerprint = (signature(manifest_path.stat()), signature(receipt_path.stat()))
        cached = self._metadata_cache.get(directory.name)
        if cached is not None and cached[0] == metadata_fingerprint:
            _, manifest, receipt = cached
        else:
            receipt = strict_json(receipt_path.read_text(encoding="utf-8"))
            if not isinstance(receipt, dict) or type(receipt.get("schema")) is not int or receipt.get("schema") != 1:
                raise ValueError("The admitted library receipt is invalid")
            manifest_bytes = manifest_path.read_bytes()
            if receipt.get("id") != directory.name or not SHA256.fullmatch(directory.name) or receipt.get("archive_sha256") != directory.name:
                raise ValueError("An admitted library has an invalid identity")
            if hashlib.sha256(manifest_bytes).hexdigest() != receipt.get("manifest_sha256"):
                raise ValueError("An admitted library manifest changed")
            manifest = strict_json(manifest_bytes)
            validate_manifest(manifest)
            if (signature(manifest_path.stat()), signature(receipt_path.stat())) != metadata_fingerprint:
                raise ValueError("The admitted library metadata changed while it was checked")
        payload = directory / "site-packages"
        population, fingerprint = self._population(payload)
        fingerprint["@manifest"] = signature(manifest_path.stat())
        fingerprint["@receipt"] = signature(receipt_path.stat())
        if set(population) != set(manifest["files"]):
            raise ValueError("The admitted ML library file population changed")
        if self._cache.get(directory.name) != fingerprint:
            glibc = ()
            for name, path in population.items():
                path = Path(path)
                commitment = manifest["files"][name]
                if path.stat().st_size != commitment["bytes"] or file_digest(path) != commitment["sha256"]:
                    raise ValueError("An admitted ML library file changed: " + name)
                if os.name != "nt" and bool(path.stat().st_mode & 0o111) != commitment["executable"]:
                    raise ValueError("An admitted ML library executable permission changed")
                image = native_identity(path, manifest["platform"])
                if image:
                    glibc = max(glibc, tuple(image.get("glibc", [])))
            if glibc:
                family, version = platform_module.libc_ver()
                observed = tuple(int(x) for x in version.split(".") if x.isdigit())
                if family != "glibc" or not observed or observed < glibc:
                    raise ValueError("The ML library pack needs a newer or different Linux C runtime")
            _, after = self._population(payload)
            after["@manifest"] = signature(manifest_path.stat())
            after["@receipt"] = signature(receipt_path.stat())
            if after != fingerprint:
                raise ValueError("An admitted library changed while its hashes were checked")
        if not guard_unchanged(guard):
            result = getattr(guard, "last_wait_result", None)
            detail = "" if result is None else " (notification wait result " + str(result) + ")"
            raise AdmissionChanged("An admitted library changed during its admission checks" + detail)
        if os.name != "nt" or guard is not None:
            self._cache[directory.name] = fingerprint
            self._metadata_cache[directory.name] = (metadata_fingerprint, manifest, receipt)
        receipt = copy.deepcopy(receipt)
        receipt.update({"state": "ready", "site_packages": str(payload), "platform": manifest["platform"],
                        "python": copy.deepcopy(manifest["python"]), "distributions": copy.deepcopy(manifest.get("distributions", []))})
        return receipt

    def status(self):
        with self._lock:
            packs = []
            for path in sorted(self.root.iterdir(), key=lambda p: p.name):
                if not SHA256.fullmatch(path.name):
                    continue
                try:
                    packs.append(self._check(path))
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    packs.append({"id": path.name, "state": "invalid", "reason": str(exc)})
            present = {p["id"] for p in packs}
            for identity in set(self._change_guards) - present:
                self._discard_cache(identity)
            return {"packs": packs, "network_used": False, "boundary": "local_executable_code_selected_by_the_OS_user"}

    def paths(self):
        ready = [p for p in self.status()["packs"] if p["state"] == "ready"]
        ready.sort(key=lambda p: (p.get("imported_at", ""), p["id"]), reverse=True)
        return [p["site_packages"] for p in ready]

    def candidate_paths(self):
        """List tentative locations for nonexecuting dependency discovery only.

        This shallow listing does not admit a pack or qualify an adapter. The
        executor must call paths() for complete, current metadata/population/hash
        admission immediately before executing. Keeping discovery separate
        avoids repeating that expensive scan while selecting one request.
        """
        with self._lock:
            candidates = []
            for directory in sorted(self.root.iterdir(), key=lambda p: p.name):
                payload = directory / "site-packages"
                try:
                    if (SHA256.fullmatch(directory.name) and not linked(directory) and directory.is_dir()
                            and payload.is_dir() and not linked(payload)):
                        candidates.append(str(payload))
                except OSError:
                    # Incomplete, removed or concurrently replaced candidates
                    # have no discovery/admission authority over other packs.
                    continue
            return candidates

    def import_pack(self, path, expected_sha256=None, *, check_cancel=None):
        check_cancel = check_cancel or (lambda: None)
        check_cancel()
        source = Path(path)
        if not source.is_file():
            raise FileNotFoundError("The selected ML library pack is unavailable: " + str(source))
        if linked(source):
            raise ValueError("The selected ML library archive cannot be a filesystem link")
        if expected_sha256 is not None:
            expected_sha256 = str(expected_sha256).lower()
            if not SHA256.fullmatch(expected_sha256):
                raise ValueError("The expected library-pack SHA-256 must contain 64 hexadecimal characters")
        with self._lock, tempfile.TemporaryDirectory(prefix=".import-", dir=self.root) as temporary:
            temporary = Path(temporary)
            snapshot = temporary / "snapshot.zip"
            digest, count = hashlib.sha256(), 0
            with source.open("rb") as incoming, snapshot.open("xb") as frozen:
                before = signature(os.fstat(incoming.fileno()))
                for block in iter(lambda: incoming.read(1024 * 1024), b""):
                    check_cancel()
                    count += len(block)
                    if count > MAX_ARCHIVE_BYTES:
                        raise ValueError("The library archive exceeds its byte budget")
                    digest.update(block)
                    frozen.write(block)
                if before != signature(os.fstat(incoming.fileno())):
                    raise ValueError("The source library archive changed during capture")
            identifier = digest.hexdigest()
            if expected_sha256 and identifier != expected_sha256:
                raise ValueError("The selected ML library archive does not match its expected SHA-256")
            destination = self.root / identifier
            if destination.exists():
                return self._check(destination)
            stage = temporary / "stage"
            payload = stage / "site-packages"
            payload.mkdir(parents=True, mode=0o700)
            with zipfile.ZipFile(snapshot) as archive:
                entries, folded = {}, set()
                for entry in archive.infolist():
                    check_cancel()
                    if entry.is_dir():
                        raise ValueError("Library archives must contain only declared regular files")
                    name = entry.filename
                    if name in entries or name.casefold() in folded:
                        raise ValueError("The library archive contains duplicate or colliding paths")
                    folded.add(name.casefold())
                    mode = entry.external_attr >> 16
                    if stat.S_IFMT(mode) not in (0, stat.S_IFREG) or mode & 0o7000 or entry.flag_bits & 1:
                        raise ValueError("The library archive contains special, privileged, linked or encrypted entries")
                    if name != "manifest.json":
                        if not name.startswith("site-packages/"):
                            raise ValueError("The library archive contains an undeclared root")
                        canonical_name(name[len("site-packages/"):])
                    entries[name] = entry
                    if len(entries) > MAX_FILES + 1:
                        raise ValueError("The library archive exceeds its file budget")
                if "manifest.json" not in entries or entries["manifest.json"].file_size > MAX_MANIFEST_BYTES:
                    raise ValueError("The library archive has no bounded manifest")
                manifest_bytes = archive.read("manifest.json")
                manifest = strict_json(manifest_bytes)
                total = validate_manifest(manifest)
                if set(entries) != {"manifest.json"} | {"site-packages/" + name for name in manifest["files"]}:
                    raise ValueError("The archive population differs from the declared library files")
                if shutil.disk_usage(self.root).free < total + 64 * 1024 ** 2:
                    raise ValueError("There is not enough free space for this ML library pack")
                for name, commitment in manifest["files"].items():
                    check_cancel()
                    entry = entries["site-packages/" + name]
                    if entry.file_size != commitment["bytes"]:
                        raise ValueError("A library member size differs from its manifest")
                    target = payload.joinpath(*PurePosixPath(name).parts)
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    digest, written = hashlib.sha256(), 0
                    with archive.open(entry) as incoming, target.open("xb") as outgoing:
                        for block in iter(lambda: incoming.read(1024 * 1024), b""):
                            check_cancel()
                            written += len(block)
                            if written > commitment["bytes"]:
                                raise ValueError("A library member expanded beyond its declared size")
                            digest.update(block)
                            outgoing.write(block)
                    if written != commitment["bytes"] or digest.hexdigest() != commitment["sha256"]:
                        raise ValueError("A library member differs from its SHA-256 commitment")
                    target.chmod(0o700 if commitment["executable"] else 0o600)
            (stage / "manifest.json").write_bytes(manifest_bytes)
            receipt = {"schema": 1, "id": identifier, "archive_sha256": identifier,
                       "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                       "imported_at": datetime.now(timezone.utc).isoformat(), "files": len(manifest["files"]), "bytes": total,
                       "source_name": source.name, "provenance": "expected_sha256_verified" if expected_sha256 else "user_selected_local_archive",
                       "expected_sha256": expected_sha256, "state": "ready"}
            (stage / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
            # Check native identities and the full captured population before it
            # becomes an importable admitted directory.
            staging_identity = temporary / identifier
            stage.rename(staging_identity)
            self._check(staging_identity)
            self._discard_cache(identifier)
            check_cancel()
            staging_identity.rename(destination)
            return self._check(destination)
