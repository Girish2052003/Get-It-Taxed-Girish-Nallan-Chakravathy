"""Verified first-launch Linux seed installation into the ordinary user's home.

System packages provide a read-only seed. Updates replace only the user's
private copy; reopening an older system seed never overwrites that copy.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath


def ordinary(path):
    path = Path(path).absolute()
    if any(ord(char) < 32 for char in str(path)):
        raise ValueError("An installation path contains control characters.")
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise ValueError("A user installation may not traverse symbolic links.")
    return path


def safe_name(name):
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or str(path) != name or ".." in path.parts
            or "\\" in name or ":" in name or any(ord(char) < 32 for char in name)
            or name not in {"GetItTaxed", "manifest.json"} and path.parts[0] not in {"app", "bootstrap"}):
        raise ValueError("The seed manifest has an unsafe file path.")
    return path


def digest(path):
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("The seed contains a non-regular file.")
        return hashlib.file_digest(source, "sha256").hexdigest()


def inspect_seed(seed):
    seed = ordinary(seed)
    metadata = ordinary(seed / "install-manifest.json")
    if not metadata.is_file() or metadata.stat().st_size > 16 * 1024**2:
        raise ValueError("The seed installation manifest is missing or oversized.")
    value = json.loads(metadata.read_text(encoding="utf-8"))
    if (not isinstance(value, dict) or value.get("platform") not in {"linux-x64", "linux-arm64", "linux-arm32"}
            or not re.fullmatch(r"\d+\.\d+\.\d+", value.get("version", ""))
            or not isinstance(value.get("files"), dict) or not isinstance(value.get("executable_files"), list)):
        raise ValueError("The Linux seed identity is invalid.")
    files, executable = value["files"], value["executable_files"]
    if len(set(executable)) != len(executable) or not set(executable) <= files.keys():
        raise ValueError("The Linux seed executable declaration is invalid.")
    population, folded = set(), set()
    for path in seed.rglob("*"):
        ordinary(path)
        if path.is_file():
            relative = path.relative_to(seed).as_posix()
            if relative.casefold() in folded:
                raise ValueError("The Linux seed contains colliding files.")
            folded.add(relative.casefold())
            population.add(relative)
        elif not path.is_dir():
            raise ValueError("The Linux seed contains a non-regular filesystem object.")
    if population != set(files) | {"install-manifest.json"}:
        raise ValueError("The seed files differ from their complete installation manifest.")
    required = {"GetItTaxed", "manifest.json", "bootstrap/launcher.py", "bootstrap/native_identity.py", "bootstrap/runtime/bin/python3.12",
                "app/GetItTaxed.Desktop", "app/engine/runtime/bin/python3.12", "app/engine/getittaxed/release-platform.txt"}
    if not required <= files.keys():
        raise ValueError("The seed is missing a required startup or engine component.")
    for name, expected in files.items():
        safe_name(name)
        path = ordinary(seed / name)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected) or digest(path) != expected:
            raise ValueError("The seed file hashes do not match their installation manifest.")
        if stat.S_IMODE(path.stat().st_mode) != (0o755 if name in executable else 0o644):
            raise ValueError("The seed executable permissions do not match their manifest.")
    if (seed / "app/engine/getittaxed/release-platform.txt").read_text().strip() != value["platform"]:
        raise ValueError("The seed platform marker does not match its manifest.")
    app = json.loads((seed / "manifest.json").read_text())
    if (app.get("platform") != value["platform"] or app.get("version") != value["version"]
            or app.get("files") != {name: expected for name, expected in files.items() if name.startswith("app/")}
            or set(app.get("executable_files", [])) != {name for name in executable if name.startswith("app/")}):
        raise ValueError("The application manifest disagrees with its seed population.")
    return value


def install(seed, destination):
    seed, destination = ordinary(seed), ordinary(destination)
    value = inspect_seed(seed)
    destination.parent.mkdir(parents=True, exist_ok=True)
    ordinary(destination.parent)
    if destination.parent.stat().st_uid != os.getuid():
        raise ValueError("The installation parent must belong to the current ordinary user.")
    lock_path = destination.parent / ("." + destination.name + "-installation.lock")
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "r+b") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError("The installation lock is not a regular file.")
        fcntl.flock(lock, fcntl.LOCK_EX)
        ordinary(destination)
        if destination.exists():
            if not destination.is_dir() or destination.stat().st_uid != os.getuid():
                raise ValueError("An existing installation must belong to the current user.")
            marker = ordinary(destination / "app/engine/getittaxed/release-platform.txt")
            startup = ordinary(destination / "GetItTaxed")
            if not marker.is_file() or marker.read_text().strip() != value["platform"] or not startup.is_file():
                raise ValueError("The destination already contains an unrecognized or incompatible installation.")
            # Its own launcher validates current app/rollback receipts. Initial
            # seed hashes are intentionally not imposed over later updates.
            return {"created": False, "preserved_existing": True, "platform": value["platform"], "destination": str(destination)}
        temporary = Path(tempfile.mkdtemp(prefix="." + destination.name + "-", dir=destination.parent))
        try:
            for name in sorted(set(value["files"]) | {"install-manifest.json"}):
                output = temporary / name
                output.parent.mkdir(parents=True, exist_ok=True)
                source_descriptor = os.open(ordinary(seed / name), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(source_descriptor, "rb") as source, output.open("xb") as target:
                    if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                        raise ValueError("A seed input changed to a non-regular file.")
                    shutil.copyfileobj(source, target, 1024**2)
                    target.flush()
                    os.fsync(target.fileno())
                output.chmod(0o755 if name in value["executable_files"] else 0o644)
                if name in value["files"] and digest(output) != value["files"][name]:
                    raise ValueError("The seed changed while it was being copied.")
            if json.loads((temporary / "install-manifest.json").read_text()) != value:
                raise ValueError("The seed manifest changed while it was being copied.")
            inspect_seed(temporary)
            ordinary(destination)
            if destination.exists():
                raise ValueError("The installation destination appeared while staging.")
            os.rename(temporary, destination)
            directory = os.open(destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            shutil.rmtree(temporary, ignore_errors=True)
    return {"created": True, "preserved_existing": False, "platform": value["platform"], "destination": str(destination)}


def register_user_entry(destination):
    home = Path.home()
    binary = ordinary(home / ".local/bin/get-it-taxed")
    desktop_root = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
    if not desktop_root.is_absolute():
        raise ValueError("XDG_DATA_HOME must be absolute.")
    desktop = ordinary(desktop_root / "applications/org.getittaxed.desktop")
    for path in (binary, desktop):
        path.parent.mkdir(parents=True, exist_ok=True)
        ordinary(path)
    script = '#!/bin/sh\n# Get It Taxed per-user launcher\nexec ' + shlex.quote(str(destination / "GetItTaxed")) + ' "$@"\n'
    if binary.exists() and "# Get It Taxed per-user launcher\n" not in binary.read_text():
        raise ValueError("An unrelated user command already uses get-it-taxed; the installer preserved it.")
    binary.write_text(script)
    binary.chmod(0o755)
    command = str(destination / "GetItTaxed").replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$").replace("%", "%%")
    if desktop.exists() and "X-GetItTaxed-Managed=true" not in desktop.read_text():
        raise ValueError("An unrelated desktop entry already uses this application name; the installer preserved it.")
    desktop.write_text('[Desktop Entry]\nType=Application\nName=Get It Taxed\nComment=Template-driven audit workspace\nExec="' + command + '"\nTerminal=false\nCategories=Office;Finance;\nX-GetItTaxed-Managed=true\n')
    desktop.chmod(0o644)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--destination", type=Path, default=Path.home() / ".local/opt/get-it-taxed")
    parser.add_argument("--launch", action="store_true")
    parser.add_argument("--register", action="store_true")
    args, forwarded = parser.parse_known_args()
    if os.getuid() == 0:
        raise ValueError("Open Get It Taxed as your ordinary desktop user so updates and private data remain yours.")
    seed = ordinary(args.seed)
    value = inspect_seed(seed)
    native_path = seed / "bootstrap/native_identity.py"
    spec = importlib.util.spec_from_file_location("getittaxed_seed_identity", native_path)
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    info = native.architecture_info()
    expected = "linux-" + info["process_arch"]
    if not sys.platform.startswith("linux") or value["platform"] != expected:
        raise ValueError("The installer does not match this running operating system and processor.")
    result = install(seed, args.destination)
    if args.register:
        register_user_entry(Path(result["destination"]))
    if args.launch:
        raise SystemExit(subprocess.call([str(Path(result["destination"]) / "GetItTaxed"), *forwarded]))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
