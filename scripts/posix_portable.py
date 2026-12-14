"""Bounded POSIX portable population verification; inspection does not imply execution."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed.paths import normalize_system_path

PLATFORMS = ("linux-x64", "linux-arm64", "osx-x64", "osx-arm64")
ROOT_FILES = {"GetItTaxed", "manifest.json", "install-manifest.json"}
REQUIRED = {"GetItTaxed", "manifest.json", "bootstrap/launcher.py", "bootstrap/native_identity.py",
            "bootstrap/release-public-key.txt", "bootstrap/runtime/bin/python3.12",
            "app/GetItTaxed.Desktop", "app/GetItTaxed.Desktop.dll", "app/GetItTaxed.Desktop.runtimeconfig.json",
            "app/engine/runtime/bin/python3.12", "app/engine/getittaxed/__init__.py",
            "app/engine/getittaxed/__main__.py", "app/engine/getittaxed/service.py",
            "app/engine/getittaxed/architecture.py", "app/engine/getittaxed/release-public-key.txt",
            "app/engine/getittaxed/release-platform.txt"}


def sha256_file(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def safe_member(name):
    if not isinstance(name, str) or any(ord(char) < 32 for char in name) or "\\" in name or ":" in name:
        raise ValueError("Unsafe POSIX portable path")
    path = PurePosixPath(name)
    if not name or str(path) != name or path.is_absolute() or ".." in path.parts:
        raise ValueError("Unsafe POSIX portable path")
    if name not in ROOT_FILES and (len(path.parts) < 2 or path.parts[0] not in ("app", "bootstrap")):
        raise ValueError("Unexpected file outside the portable application and recovery roots")
    return path


def no_links(path):
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise ValueError("Portable extraction cannot pass through filesystem links")


def validate_portable(archive, platform, version, *, allow_preparation=False):
    platforms = (*PLATFORMS, "linux-arm32") if allow_preparation else PLATFORMS
    if platform not in platforms or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("A concrete POSIX release version and platform are required")
    entries, folded, size = {}, set(), 0
    for info in archive.infolist():
        safe_member(info.filename)
        if info.filename.casefold() in folded:
            raise ValueError("Portable paths are duplicate or case-colliding")
        folded.add(info.filename.casefold())
        mode = info.external_attr >> 16
        if info.is_dir() or stat.S_IFMT(mode) != stat.S_IFREG or stat.S_IMODE(mode) not in (0o644, 0o755) or info.create_system != 3 or info.flag_bits & 1:
            raise ValueError("POSIX portable entries must be unencrypted regular files with 0644/0755 modes")
        size += info.file_size
        if size > 8 * 1024**3:
            raise ValueError("Portable content exceeds the 8 GiB installation budget")
        entries[info.filename] = info
    if not REQUIRED | {"install-manifest.json"} <= entries.keys():
        raise ValueError("The portable lacks a required application or independent recovery component")
    metadata = []
    for name in ("manifest.json", "install-manifest.json"):
        if entries[name].file_size > 16 * 1024**2:
            raise ValueError("Portable metadata exceeds its 16 MiB budget")
        value = json.loads(archive.read(name))
        if not isinstance(value, dict) or value.get("version") != version or value.get("platform") != platform:
            raise ValueError("Portable identity differs from the requested version or operating system")
        files, executable = value.get("files"), value.get("executable_files")
        if not isinstance(files, dict) or not isinstance(executable, list) or any(not isinstance(x, str) for x in executable) or len(set(executable)) != len(executable) or not set(executable) <= files.keys():
            raise ValueError("Portable file or executable permission declarations are invalid")
        for relative, expected in files.items():
            safe_member(relative)
            if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
                raise ValueError("Portable manifest has an invalid file digest")
            if relative not in entries:
                raise ValueError("A declared portable file is missing")
            if stat.S_IMODE(entries[relative].external_attr >> 16) != (0o755 if relative in executable else 0o644):
                raise ValueError("Portable executable mode differs from its declaration")
        metadata.append(value)
    app, install = metadata
    if set(entries) != set(install["files"]) | {"install-manifest.json"}:
        raise ValueError("Portable files differ from the exact installation population")
    app_population = {name: digest for name, digest in install["files"].items() if name.startswith("app/")}
    if app_population != app["files"] or any(name in app["files"] for name in ("app/installed-release.json", "app/installed-release.signature")):
        raise ValueError("Portable app manifest differs from the installation population")
    if not {"GetItTaxed", "bootstrap/runtime/bin/python3.12", "app/GetItTaxed.Desktop", "app/engine/runtime/bin/python3.12"} <= set(install["executable_files"]):
        raise ValueError("Portable startup components are not executable")
    if {name for name in install["executable_files"] if name.startswith("app/")} != set(app["executable_files"]):
        raise ValueError("Application executable declarations differ between manifests")
    for name, expected in install["files"].items():
        with archive.open(name) as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                raise ValueError("Portable bytes differ from their full installation manifest")
    if archive.read("app/engine/getittaxed/release-platform.txt").decode("ascii").strip() != platform:
        raise ValueError("Portable immutable platform marker differs from its manifest")
    identity = archive.read("app/engine/getittaxed/__init__.py").decode("utf-8-sig")
    match = re.search(r'__version__\s*=\s*["\'](\d+\.\d+\.\d+)["\']', identity)
    if match is None or match[1] != version:
        raise ValueError("The bundled engine release identity differs from its manifests")
    for bootstrap, application in (("bootstrap/native_identity.py", "app/engine/getittaxed/architecture.py"),
                                   ("bootstrap/release-public-key.txt", "app/engine/getittaxed/release-public-key.txt")):
        if install["files"][bootstrap] != app["files"][application]:
            raise ValueError("Initial application and recovery identity or publisher key disagree")
    # This is structural inspection from trusted repository code, never execution
    # of Python/native code taken from the untrusted archive.
    engine = str(Path(__file__).resolve().parents[1] / "engine")
    if engine not in sys.path:
        sys.path.insert(0, engine)
    from getittaxed.architecture import binary_identity, elf_metadata, validate_payload_platform
    validate_payload_platform(platform, lambda name: archive.open("app/" + name), True, allow_preparation=allow_preparation)
    with archive.open("bootstrap/runtime/bin/python3.12") as source:
        form, architectures = binary_identity(source, allow_preparation=allow_preparation)
        if platform == "linux-arm32" and elf_metadata(source)["float_abi"] != "hard":
            raise ValueError("The preparation bootstrap must declare the ARM hard-float ABI.")
    if form != ("ELF" if platform.startswith("linux-") else "Mach-O") or architectures != {platform.split("-")[1]}:
        raise ValueError("The independent recovery interpreter is for a different platform")
    return app, install, entries


def prepare_portable(path, destination, platform, version):
    path, destination = Path(path), normalize_system_path(destination)
    no_links(destination)
    if destination.exists():
        raise ValueError("Portable preparation requires a new isolated destination")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with path.open("rb") as source, zipfile.ZipFile(source) as archive:
        app, install, entries = validate_portable(archive, platform, version)
        source.seek(0)
        archive_hash = hashlib.file_digest(source, "sha256").hexdigest()
        temporary = Path(tempfile.mkdtemp(prefix=".portable-", dir=destination.parent))
        try:
            for name, info in entries.items():
                output = temporary / name
                output.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as data, output.open("xb") as target:
                    shutil.copyfileobj(data, target, 1024**2)
                output.chmod(stat.S_IMODE(info.external_attr >> 16))
                if name in install["files"] and sha256_file(output) != install["files"][name]:
                    raise ValueError("Portable file changed during extraction")
            no_links(destination)
            if destination.exists():
                raise ValueError("Portable destination appeared during preparation")
            os.replace(temporary, destination)
        finally:
            shutil.rmtree(temporary, ignore_errors=True)
    return {"platform": platform, "version": version, "archive_sha256": archive_hash,
            "manifest_sha256": sha256_file(destination / "manifest.json"),
            "install_manifest_sha256": sha256_file(destination / "install-manifest.json"),
            "application_files": len(app["files"]), "installation_files": len(install["files"]),
            "exact_archive_population_verified": True, "native_execution_tested_by_inspection": False}


def inspect_portable(path, platform, version, *, allow_preparation=False):
    with Path(path).open("rb") as source, zipfile.ZipFile(source) as archive:
        app, install, _ = validate_portable(archive, platform, version, allow_preparation=allow_preparation)
        manifest_hash = hashlib.sha256(archive.read("manifest.json")).hexdigest()
        installation_hash = hashlib.sha256(archive.read("install-manifest.json")).hexdigest()
        source.seek(0)
        return {"platform": platform, "version": version, "archive_sha256": hashlib.file_digest(source, "sha256").hexdigest(),
                "manifest_sha256": manifest_hash, "install_manifest_sha256": installation_hash,
                "application_files": len(app["files"]), "installation_files": len(install["files"]),
                "exact_archive_population_verified": True, "native_execution_tested_by_inspection": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--platform", choices=PLATFORMS, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    result = prepare_portable(args.archive, args.destination, args.platform, args.version) if args.destination else inspect_portable(args.archive, args.platform, args.version)
    if args.evidence:
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
