"""Verified first-launch Linux seed installation into the ordinary user's home.

System packages provide a read-only seed. Updates replace only the user's
private copy; reopening an older system seed never overwrites that copy.
"""
from __future__ import annotations

import argparse
import base64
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

PROGRAM_ENTRIES = ("app", "bootstrap", "GetItTaxed", "manifest.json", "install-manifest.json")
RECOVERY_ENTRIES = ("rollback", "rollback-failed", ".failed-update", ".update-staging")
MIGRATION_DIRECTORY = ".publisher-trust-transition"
MIGRATION_KIND = "explicit-publisher-trust-installer"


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


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def atomic_json(path, value):
    descriptor, name = tempfile.mkstemp(prefix=".installer-journal-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as target:
            json.dump(value, target, sort_keys=True)
            target.flush()
            os.fsync(target.fileno())
        os.replace(name, path)
        sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def copy_seed(seed, temporary, value):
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
    sync_directory(temporary)


def publisher_key(root):
    values = []
    for name in ("app/engine/getittaxed/release-public-key.txt", "bootstrap/release-public-key.txt"):
        path = ordinary(root / name)
        if not path.is_file() or path.stat().st_size > 1024:
            raise ValueError("The installed publisher key is missing or oversized.")
        value = path.read_text().strip()
        try:
            decoded = base64.b64decode(value, validate=True)
        except ValueError as exc:
            raise ValueError("The installed publisher key is invalid.") from exc
        if len(decoded) != 32:
            raise ValueError("The installed publisher key is invalid.")
        values.append(value)
    if values[0] != values[1]:
        raise ValueError("The application and independent recovery bootstrap use different publisher keys.")
    return values[0]


def version_parts(version):
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("The installation version is invalid.")
    return tuple(map(int, version.split(".")))


def installed_identity(destination):
    receipt = ordinary(destination / "app/installed-release.json")
    if not receipt.exists():
        receipt = ordinary(destination / "manifest.json")
    if not receipt.is_file() or receipt.stat().st_size > 16 * 1024**2:
        raise ValueError("The existing application identity is missing or oversized.")
    value = json.loads(receipt.read_text())
    version_parts(value.get("version"))
    return value


def verify_installed_seed(destination, value):
    for name, expected in value["files"].items():
        path = ordinary(destination / name)
        if digest(path) != expected or stat.S_IMODE(path.stat().st_mode) != (0o755 if name in value["executable_files"] else 0o644):
            raise ValueError("The installed trust handoff differs from its verified seed.")
    if json.loads(ordinary(destination / "install-manifest.json").read_text()) != value:
        raise ValueError("The installed trust handoff manifest changed.")
    for entry in ("app", "bootstrap"):
        observed = {path.relative_to(destination).as_posix() for path in (destination / entry).rglob("*") if path.is_file()}
        if observed != {name for name in value["files"] if name.startswith(entry + "/")}:
            raise ValueError("The installed trust handoff has an unexpected program population.")


def recover_migration(destination):
    """Finish a verified handoff or restore the complete previous program.

    The ordinary updater deliberately cannot interpret this installer-owned
    marker, so neither launcher can execute a partially replaced installation.
    Recovery paths are fixed program entries, never paths read from a manifest.
    """
    blocker = ordinary(destination / "update-transaction.json")
    if not blocker.exists():
        return
    if blocker.stat().st_size > 4096:
        raise ValueError("Complete the pending application update before running this installer.")
    marker = json.loads(blocker.read_text())
    backup_name = marker.get("backup", "")
    if (marker.get("kind") != MIGRATION_KIND
            or not re.fullmatch(r"\.publisher-trust-backup-[0-9a-f]{16}-[0-9a-f]{16}", backup_name)):
        raise ValueError("Complete the pending application update before running this installer.")
    transition = ordinary(destination / MIGRATION_DIRECTORY)
    if not transition.exists():
        transition = ordinary(destination / backup_name)
    journal_path = ordinary(transition / "journal.json")
    if not journal_path.is_file() or journal_path.stat().st_size > 20 * 1024**2:
        raise ValueError("The publisher trust installer journal is unavailable; preserve this installation for recovery.")
    journal = json.loads(journal_path.read_text())
    if (journal.get("kind") != MIGRATION_KIND or journal.get("backup") != backup_name
            or not isinstance(journal.get("previous_entries"), list)
            or len(set(journal["previous_entries"])) != len(journal["previous_entries"])
            or not set(journal["previous_entries"]) <= set(PROGRAM_ENTRIES + RECOVERY_ENTRIES)):
        raise ValueError("The publisher trust installer journal is invalid.")
    if journal.get("state") == "verified":
        verify_installed_seed(destination, journal["seed_manifest"])
        if transition.name == MIGRATION_DIRECTORY:
            os.rename(transition, destination / backup_name)
        blocker.unlink()
        sync_directory(destination)
        return
    if journal.get("state") != "replacing" or transition.name != MIGRATION_DIRECTORY:
        raise ValueError("The publisher trust installer recovery state is invalid.")
    for name in PROGRAM_ENTRIES + RECOVERY_ENTRIES:
        original = ordinary(transition / "previous" / name)
        current = ordinary(destination / name)
        if original.exists() or name not in journal["previous_entries"]:
            if current.is_dir():
                shutil.rmtree(current)
            elif current.exists():
                current.unlink()
            if original.exists():
                os.rename(original, current)
                sync_directory(destination)
        elif not current.exists():
            raise ValueError("A previous program component is missing; preserve the installer backup for recovery.")
    blocker.unlink()
    sync_directory(destination)
    shutil.rmtree(transition)


def migrate_publisher_trust(seed, destination, value):
    lock_path = ordinary(destination / "update.lock")
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "r+b") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError("The application installation lock is not a regular file.")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Close Get It Taxed before explicitly migrating its publisher trust.") from exc
        recover_migration(destination)
        previous, new_key, old_key = installed_identity(destination), publisher_key(seed), publisher_key(destination)
        if previous.get("platform") != value["platform"]:
            raise ValueError("The publisher trust installer must preserve the installed platform.")
        if new_key == old_key:
            return {"created": False, "preserved_existing": True, "publisher_trust_migrated": False,
                    "platform": value["platform"], "destination": str(destination)}
        if version_parts(value["version"]) <= version_parts(previous["version"]):
            raise ValueError("An explicit publisher trust migration requires a newer trusted installer.")
        old_hash, new_hash = (hashlib.sha256(key.encode()).hexdigest() for key in (old_key, new_key))
        backup_name = ".publisher-trust-backup-" + old_hash[:16] + "-" + new_hash[:16]
        transition = ordinary(destination / MIGRATION_DIRECTORY)
        if transition.exists() or ordinary(destination / backup_name).exists():
            raise ValueError("An installer trust backup already exists; preserve it and resolve the previous handoff first.")
        transition.mkdir(mode=0o700)
        incoming, saved = transition / "incoming", transition / "previous"
        incoming.mkdir(); saved.mkdir()
        blocker = destination / "update-transaction.json"
        try:
            copy_seed(seed, incoming, value)
            previous_entries = [name for name in PROGRAM_ENTRIES + RECOVERY_ENTRIES if ordinary(destination / name).exists()]
            for name in previous_entries:
                for path in (destination / name).rglob("*") if (destination / name).is_dir() else ():
                    ordinary(path)
            receipt = {"kind": MIGRATION_KIND, "state": "replacing", "backup": backup_name,
                       "previous_entries": previous_entries, "from_version": previous["version"],
                       "to_version": value["version"], "old_public_key_sha256": old_hash,
                       "new_public_key_sha256": new_hash, "seed_manifest": value,
                       "explicit_installer_handoff": True, "user_data_replaced": False}
            atomic_json(transition / "journal.json", receipt)
            atomic_json(blocker, {"kind": MIGRATION_KIND, "backup": backup_name})
            for name in previous_entries:
                os.rename(destination / name, saved / name)
                sync_directory(saved); sync_directory(destination)
            for name in PROGRAM_ENTRIES:
                os.rename(incoming / name, destination / name)
                sync_directory(incoming); sync_directory(destination)
            verify_installed_seed(destination, value)
            receipt["state"] = "verified"
            atomic_json(transition / "journal.json", receipt)
            recover_migration(destination)
        except BaseException:
            if blocker.exists():
                recover_migration(destination)
            elif transition.exists():
                shutil.rmtree(transition)
            raise
    return {"created": False, "preserved_existing": False, "publisher_trust_migrated": True,
            "platform": value["platform"], "destination": str(destination), "from_version": previous["version"],
            "to_version": value["version"], "old_public_key_sha256": old_hash, "new_public_key_sha256": new_hash,
            "previous_program_backup": str(destination / backup_name), "user_data_replaced": False}


def install(seed, destination, *, migrate_trust=False):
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
            if migrate_trust:
                return migrate_publisher_trust(seed, destination, value)
            marker = ordinary(destination / "app/engine/getittaxed/release-platform.txt")
            startup = ordinary(destination / "GetItTaxed")
            if not marker.is_file() or marker.read_text().strip() != value["platform"] or not startup.is_file():
                raise ValueError("The destination already contains an unrecognized or incompatible installation.")
            # Its own launcher validates current app/rollback receipts. Initial
            # seed hashes are intentionally not imposed over later updates.
            return {"created": False, "preserved_existing": True, "platform": value["platform"], "destination": str(destination)}
        temporary = Path(tempfile.mkdtemp(prefix="." + destination.name + "-", dir=destination.parent))
        try:
            copy_seed(seed, temporary, value)
            ordinary(destination)
            if destination.exists():
                raise ValueError("The installation destination appeared while staging.")
            os.rename(temporary, destination)
            sync_directory(destination.parent)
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
    # Use the installed copy, never the temporary tar extraction directory.
    # Reopening an older, preserved copy can use the system package's icon.
    image = ordinary(destination / "app/GetItTaxed.png")
    icon = str(image).replace("\\", "\\\\") if image.is_file() else "org.getittaxed"
    desktop.write_text(
        "[Desktop Entry]\nType=Application\nName=Get It Taxed\n"
        "Comment=Check spreadsheets, forecast trends and run audits\n"
        f'Exec="{command}"\nIcon={icon}\nTerminal=false\n'
        "Categories=Office;Finance;\nX-GetItTaxed-Managed=true\n",
        encoding="utf-8",
    )
    desktop.chmod(0o644)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--destination", type=Path, default=Path.home() / ".local/opt/get-it-taxed")
    parser.add_argument("--launch", action="store_true")
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--migrate-publisher-trust", action="store_true",
                        help="Explicitly install this trusted newer seed and its publisher key, preserving user data")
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
    result = install(seed, args.destination, migrate_trust=args.migrate_publisher_trust)
    if args.register:
        register_user_entry(Path(result["destination"]))
    if args.launch:
        raise SystemExit(subprocess.call([str(Path(result["destination"]) / "GetItTaxed"), *forwarded]))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
