"""Pinned private CPython preparation for native Linux/macOS builds.

Archive members are inspected before extraction. Safe internal file aliases
become ordinary copies; no symlink or hardlink is left in a signed payload.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from getittaxed.architecture import ArchitectureError, architecture_info, binary_identity, elf_metadata, matching_environment
from getittaxed.paths import normalize_system_path


# This exact pinned ARM64 archive retains the interpreter's linker input.
# It is ELF ET_REL (not a loadable runtime component), installed by CPython's
# build rules: https://github.com/python/cpython/blob/v3.12.10/Makefile.pre.in
# Keep the removal content-bound; no other relocatable/native file is skipped.
REVIEWED_BUILD_OBJECTS = {
    "lib/python3.12/config-3.12-arm-linux-gnueabihf/python.o": {
        "platform": "linux-arm32",
        "bytes": 3680,
        "sha256": "c5344bc048be9dddfc6b6642b3fac179c883319e5c1997429c67bc26c4199f1a",
        "archive_sha256": "ef77999480516477a5839c71078fe84e565731ae91c91257963062b2fd9ceeba",
        "reason": "CPython interpreter link input; installed private runtimes do not build or relink Python.",
    },
    "lib/python3.12/config-3.12-aarch64-linux-gnu/python.o": {
        "platform": "linux-arm64",
        "bytes": 4248,
        "sha256": "e0c3089cf480f8cfd42ebce82e5c5625d75f33f8bd94020de21b606aed060761",
        "archive_sha256": "e1f450b77b81a250411855bb5e5cbd0f0acbc9ad46b5ea97f224452831bb3276",
        "reason": "CPython interpreter link input; installed private runtimes do not build or relink Python.",
    },
}


def sha256(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def runtime_metadata(platform):
    metadata = json.loads((ROOT / "packaging/posix-runtimes.json").read_text())
    if metadata.get("schema") != 1 or metadata.get("python_version") != "3.12.10":
        raise ValueError("Unsupported private CPython metadata.")
    record = metadata["architectures"][platform]
    if (record.get("platform") != platform or not record["url"].startswith("https://github.com/astral-sh/python-build-standalone/releases/download/")
            or not re.fullmatch(r"[0-9a-f]{64}", record.get("sha256", ""))
            or not isinstance(record.get("bytes"), int) or not 1 <= record["bytes"] <= 256 * 1024**2):
        raise ValueError("Invalid private CPython publisher metadata.")
    return record


def native_host(platform):
    info = architecture_info()
    system = "osx" if sys.platform == "darwin" else "linux" if sys.platform.startswith("linux") else "win"
    wanted_system, architecture = platform.split("-")
    if system != wanted_system or info["native_arch"] != architecture or info["process_arch"] != architecture or info["emulated"]:
        raise ValueError("Packaging and native acceptance require the exact matching OS and native processor; cross-compilation is not native execution.")
    if system == "linux" and not matching_environment(info, platform, allow_preparation=True):
        raise ValueError("Packaging requires matching ABI observation from the running interpreter, not just its file or kernel name.")
    if platform == "linux-arm32":
        abi = elf_metadata("/proc/self/exe")
        if abi["architecture"] != "arm32" or abi["float_abi"] != "hard" or info.get("kernel_machine") not in {"armv7l", "armv8l"}:
            raise ValueError("ARM32 preparation requires a measured native ARMv7-or-later hard-float Linux userland.")
        if not shutil.which("cc"):
            raise ValueError("ARM32 preparation requires a native C compiler to build the hash-pinned zstandard source dependency.")
    return info


def download_runtime(platform, cache):
    record = runtime_metadata(platform)
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / record["filename"]
    if not path.exists():
        descriptor, name = tempfile.mkstemp(prefix=".runtime-", dir=cache)
        temporary = Path(name)
        try:
            size, digest = 0, hashlib.sha256()
            with os.fdopen(descriptor, "wb") as target, urllib.request.urlopen(record["url"], timeout=60) as source:
                if not source.geturl().startswith("https://"):
                    raise ValueError("The runtime publisher redirected away from HTTPS.")
                while block := source.read(1024**2):
                    size += len(block)
                    if size > record["bytes"]:
                        raise ValueError("The runtime archive exceeds the pinned publisher size.")
                    digest.update(block)
                    target.write(block)
            if size != record["bytes"] or digest.hexdigest() != record["sha256"]:
                raise ValueError("The private runtime failed publisher size/hash verification.")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    if path.is_symlink() or path.stat().st_size != record["bytes"] or sha256(path) != record["sha256"]:
        raise ValueError("The cached private runtime failed publisher size/hash verification.")
    return path, record


def _member_name(name, *, directory=False):
    if directory:
        name = name.rstrip("/")
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or str(path) != name or ".." in path.parts
            or "\\" in name or ":" in name or any(ord(char) < 32 for char in name)
            or not path.parts or path.parts[0] != "python"):
        raise ValueError("Unsafe private runtime archive path.")
    return path


def _link_target(member):
    raw = PurePosixPath(member.linkname)
    if raw.is_absolute() or "\\" in member.linkname or ":" in member.linkname or any(ord(char) < 32 for char in member.linkname):
        raise ValueError("A private runtime link is not internal to its archive.")
    pieces = list(PurePosixPath(member.name).parent.parts) if member.issym() else []
    for part in raw.parts:
        if part == "..":
            if len(pieces) <= 1:
                raise ValueError("A private runtime link escapes its owned root.")
            pieces.pop()
        elif part != ".":
            pieces.append(part)
    target = PurePosixPath(*pieces)
    if not target.parts or target.parts[0] != "python":
        raise ValueError("A private runtime link escapes its owned root.")
    return str(target)


def extract_runtime(archive_path, destination, *, exclude_prefixes=()):
    destination = normalize_system_path(destination)
    if destination.exists() or any(parent.is_symlink() for parent in (destination, *destination.parents)):
        raise ValueError("Runtime extraction requires a new ordinary destination.")
    with tarfile.open(archive_path, "r:gz") as archive:
        members, folded, total, excluded = {}, set(), 0, []
        for member in archive:
            path = _member_name(member.name, directory=member.isdir())
            name = str(path)
            if not (member.isdir() or member.isfile() or member.issym() or member.islnk()):
                raise ValueError("Runtime archive contains an unsupported filesystem object.")
            total += member.size
            if member.size < 0 or member.size > 1024**3 or total > 2 * 1024**3:
                raise ValueError("Runtime content exceeds the installation resource bounds.")
            if any(name == prefix.rstrip("/") or name.startswith(prefix) for prefix in exclude_prefixes):
                excluded.append({"path": name, "bytes": member.size, "link": member.linkname if member.issym() or member.islnk() else None})
                continue
            if name in members or name.casefold() in folded or len(members) >= 100000:
                raise ValueError("Runtime archive has colliding names or too many members.")
            members[name] = member
            folded.add(name.casefold())
        def regular(name, seen=()):
            if name not in members or name in seen or len(seen) > 40:
                raise ValueError("Runtime archive has an unresolved or cyclic file link.")
            member = members[name]
            if member.isfile():
                return member
            if member.issym() or member.islnk():
                return regular(_link_target(member), (*seen, name))
            raise ValueError("Runtime aliases must resolve to a regular archive file.")
        resolved = {}
        for name, member in members.items():
            if not member.isdir():
                resolved[name] = regular(name)
            for parent in PurePosixPath(name).parents:
                if str(parent) in members and not members[str(parent)].isdir():
                    raise ValueError("Runtime archive places a file underneath a file or link.")
        if sum(member.size for member in resolved.values()) > 2 * 1024**3:
            raise ValueError("Materialized runtime aliases exceed the installation resource bounds.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".private-runtime-", dir=destination.parent))
        records, aliases = {}, []
        try:
            for name, source_member in sorted(resolved.items()):
                relative = PurePosixPath(name).relative_to("python")
                output = temporary / relative
                output.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(source_member) as source, output.open("xb") as target:
                    shutil.copyfileobj(source, target, 1024**2)
                output.chmod(0o755 if source_member.mode & 0o111 else 0o644)
                records[str(relative)] = sha256(output)
                if name != source_member.name:
                    aliases.append({"path": str(relative), "source": str(PurePosixPath(source_member.name).relative_to("python")), "sha256": records[str(relative)]})
            if destination.exists():
                raise ValueError("Runtime extraction destination appeared during preparation.")
            os.replace(temporary, destination)
        finally:
            shutil.rmtree(temporary, ignore_errors=True)
    return {"regular_files": len(records), "materialized_aliases": aliases, "archive_expanded_bytes": total,
            "excluded_prefixes": list(exclude_prefixes), "excluded_members": len(excluded),
            "excluded_population_sha256": hashlib.sha256(json.dumps(excluded, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            "extracted_population_sha256": hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}


def normalize_tree(root):
    for path in Path(root).rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("Release contents may not retain links or special files.")
        path.chmod(0o755 if path.is_dir() or path.stat().st_mode & 0o111 else 0o644)


def prune_build_tools(runtime):
    """The end user never installs Python dependencies or needs pip launchers."""
    runtime = Path(runtime)
    removed, reviewed = [], []
    # Validate reviewed build inputs before removing any tooling. A changed
    # vendor archive or object requires a new review rather than a broad .o
    # exclusion, and unrelated ET_REL/foreign files still fail inspection.
    for relative, expected in REVIEWED_BUILD_OBJECTS.items():
        path = runtime / relative
        if not path.exists() and not path.is_symlink():
            continue
        if (any(parent.is_symlink() for parent in (path, *path.parents))
                or not path.is_file() or path.stat().st_size != expected["bytes"]
                or runtime_metadata(expected["platform"])["sha256"] != expected["archive_sha256"]
                or sha256(path) != expected["sha256"]):
            raise ValueError("A reviewed CPython build-only object changed or is not an ordinary file: " + relative)
        reviewed.append({"path": relative, **expected})
    site = runtime / "lib/python3.12/site-packages"
    for path in list(site.glob("pip*")) + list(site.glob("setuptools*")) + [site / "_distutils_hack", site / "distutils-precedence.pth", runtime / "lib/python3.12/ensurepip"]:
        if path.exists():
            removed.append(path.relative_to(runtime).as_posix())
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    for path in (runtime / "bin").glob("pip*"):
        removed.append(path.relative_to(runtime).as_posix())
        path.unlink()
    for path in list(runtime.rglob("__pycache__")):
        shutil.rmtree(path)
    for record in reviewed:
        (runtime / record["path"]).unlink()
        removed.append(record["path"])
    return {"removed_paths": removed, "reviewed_build_objects": reviewed}


def _managed_pe(path):
    with path.open("rb") as source:
        dos = source.read(64)
        if len(dos) < 64 or dos[:2] != b"MZ":
            return False
        offset = struct.unpack_from("<I", dos, 60)[0]
        if not 64 <= offset <= 1024**2:
            return False
        source.seek(offset)
        header = source.read(24)
        if len(header) != 24 or header[:4] != b"PE\0\0":
            return False
        optional = source.read(struct.unpack_from("<H", header, 20)[0])
        if len(optional) < 2:
            return False
        magic = struct.unpack_from("<H", optional)[0]
        start = 96 if magic == 0x10b else 112 if magic == 0x20b else -1
        return start > 0 and len(optional) >= start + 15 * 8 and all(struct.unpack_from("<II", optional, start + 14 * 8))


def verify_native_files(root, platform):
    expected_format = "ELF" if platform.startswith("linux-") else "Mach-O"
    expected_arch = platform.split("-")[1]
    records, managed, glibc_versions = [], 0, set()
    for path in sorted(Path(root).rglob("*")):
        if not path.is_file():
            continue
        with path.open("rb") as source:
            magic = source.read(4)
        if magic[:2] == b"MZ":
            if not _managed_pe(path):
                raise ValueError("A foreign native Windows executable is present in the POSIX payload: " + path.relative_to(root).as_posix())
            managed += 1
            continue
        if magic not in (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"):
            continue
        try:
            form, architectures = binary_identity(path, allow_preparation=platform == "linux-arm32")
        except (ArchitectureError, OSError) as exc:
            raise ValueError("Native component inspection failed for " + path.relative_to(root).as_posix() + ": " + str(exc)) from exc
        if form != expected_format or expected_arch not in architectures:
            raise ValueError("A native dependency does not support the release OS/processor: " + path.relative_to(root).as_posix())
        if form == "ELF":
            if expected_arch == "arm32" and elf_metadata(path)["float_abi"] != "hard":
                raise ValueError("An ARM32 dependency does not declare the required hard-float ABI: " + path.relative_to(root).as_posix())
            version_output = subprocess.run(["readelf", "--version-info", "--wide", str(path)],
                                            capture_output=True, text=True, check=True, timeout=30).stdout
            glibc_versions.update(tuple(int(part) for part in version.split("."))
                                  for version in re.findall(r"GLIBC_(\d+(?:\.\d+)+)", version_output))
        records.append({"path": path.relative_to(root).as_posix(), "format": form, "architectures": sorted(architectures), "sha256": sha256(path)})
    # Symbol references may be older than the vendor's supported baseline.
    # .NET 10 ARM32 requires glibc >= 2.35; readelf alone measured 2.34 for
    # the current desktop. Do not promise support below the upstream floor.
    runtime_floor = (2, 35) if platform == "linux-arm32" else None
    symbol_minimum = max(glibc_versions) if glibc_versions else None
    required = max([value for value in (symbol_minimum, runtime_floor) if value], default=None)
    return {"native_components": records, "managed_dotnet_assemblies": managed,
            "measured_glibc_symbol_minimum": ".".join(map(str, symbol_minimum)) if symbol_minimum else None,
            "runtime_supported_glibc_minimum": ".".join(map(str, runtime_floor)) if runtime_floor else None,
            "required_glibc_minimum": ".".join(map(str, required)) if required else None,
            "inspection_is_not_execution": True}
