"""Validate universal payload assembly and actual installed Windows architectures.

Native acceptance runs the installed binaries, including the WPF audit and the
independent workbook oracle. Portable preparation only checks bytes/PE identity;
it never claims that executing an architecture was tested on this build host.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import windows_runtime

PLATFORMS = ("win-x64", "win-arm64")
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_PORTABLE_BYTES = 8 * 1024 * 1024 * 1024
ROOT_FILES = {"manifest.json", "GetItTaxed.Launcher.exe"}
REQUIRED_FILES = {
    "app/GetItTaxed.Desktop.exe", "app/GetItTaxed.Desktop.dll",
    "app/GetItTaxed.Desktop.runtimeconfig.json", "app/engine/python.exe",
    "app/engine/python312.dll", "app/engine/python312.zip", "app/engine/python312._pth",
    "app/engine/getittaxed/__init__.py", "app/engine/getittaxed/__main__.py",
    "app/engine/getittaxed/service.py", "app/engine/getittaxed/release-platform.txt",
}


def sha256_file(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_member(name):
    if (not isinstance(name, str) or not name or any(ord(char) < 32 for char in name)
            or any(char in name for char in '\\:<>"|?*')):
        raise ValueError("Unsafe portable archive path")
    parts = PurePosixPath(name).parts
    if (name != PurePosixPath(name).as_posix() or name.startswith("/") or not parts
            or any(part in {".", ".."} for part in name.split("/"))):
        raise ValueError("Unsafe portable archive path")
    reserved = {"CON", "PRN", "AUX", "NUL", *("COM" + str(n) for n in range(1, 10)), *("LPT" + str(n) for n in range(1, 10))}
    if any(not part or part.endswith((".", " ")) or part.split(".")[0].upper() in reserved for part in parts):
        raise ValueError("Unsupported Windows archive filename")
    if name not in ROOT_FILES and (len(parts) < 2 or parts[0] != "app"):
        raise ValueError("Portable archives contain only the launcher, manifest, and application subtree")
    return parts


def validate_portable(archive, expected_platform, version):
    """Validate names, declared population, every file hash, and release identity."""
    if expected_platform not in PLATFORMS or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("A concrete supported platform and three-part version are required")
    entries, seen, size = {}, set(), 0
    for info in archive.infolist():
        name = info.filename.rstrip("/") if info.is_dir() else info.filename
        if name == "app" and info.is_dir():
            parts = ("app",)
        else:
            parts = safe_member(name)
        key = "/".join(parts).casefold()
        if key in seen:
            raise ValueError("Portable archive contains duplicate or case-colliding paths")
        seen.add(key)
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode) or info.flag_bits & 1:
            raise ValueError("Portable archives cannot contain links or encrypted entries")
        if info.is_dir():
            continue
        size += info.file_size
        if size > MAX_PORTABLE_BYTES:
            raise ValueError("Portable exceeds the explicit 8 GiB packaging resource budget")
        entries[name] = info
    if not ROOT_FILES <= entries.keys():
        raise ValueError("Portable is missing its launcher or manifest")
    if entries["manifest.json"].file_size > MAX_MANIFEST_BYTES:
        raise ValueError("Portable manifest exceeds the explicit 16 MiB metadata budget")
    manifest = json.loads(archive.read(entries["manifest.json"]))
    if not isinstance(manifest, dict) or manifest.get("version") != version or manifest.get("platform") != expected_platform:
        raise ValueError("Portable version or platform differs from the requested release")
    files = manifest.get("files")
    if not isinstance(files, dict) or not REQUIRED_FILES <= files.keys():
        raise ValueError("Portable manifest lacks required desktop/private-engine components")
    if set(entries) != set(files) | ROOT_FILES:
        raise ValueError("Portable files differ from the complete manifest population")
    for name, digest in files.items():
        if not isinstance(name, str) or not name.startswith("app/"):
            raise ValueError("Manifest files must belong to the application subtree")
        safe_member(name)
        if name == "app/installed-release.json" or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid portable manifest file or digest")
        with archive.open(entries[name]) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Portable application bytes differ from their manifest")
    marker = archive.read(entries["app/engine/getittaxed/release-platform.txt"]).decode("ascii").strip()
    if marker != expected_platform:
        raise ValueError("Portable immutable platform marker differs from its manifest")
    identity = archive.read(entries["app/engine/getittaxed/__init__.py"]).decode("utf-8-sig")
    match = re.search(r'__version__\s*=\s*["\'](\d+\.\d+\.\d+)["\']', identity)
    if match is None or match.group(1) != version:
        raise ValueError("Portable engine version differs from its release identity")
    return manifest, entries


def no_link_ancestors(path):
    for parent in (path, *path.parents):
        if parent.is_symlink() or (parent.exists() and getattr(parent.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("Packaging paths cannot pass through filesystem links")


def prepare_portable(archive_path, destination, expected_platform, version):
    archive_path, destination = Path(archive_path), Path(destination).absolute()
    no_link_ancestors(destination)
    if destination.exists():
        raise ValueError("Portable preparation requires a new destination directory")
    # Validate the archive before creating any extraction tree. The freshly
    # created tree is ours to remove if extraction or binary checks then fail.
    with zipfile.ZipFile(archive_path) as archive:
        manifest, entries = validate_portable(archive, expected_platform, version)
        destination.mkdir(parents=True)
        try:
            for name, info in entries.items():
                target = destination.joinpath(*safe_member(name))
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
            binaries = windows_runtime.verify_binary_population(destination, expected_platform.removeprefix("win-"))
        except BaseException:
            shutil.rmtree(destination)
            raise
    return {"platform": expected_platform, "version": version,
            "archive_sha256": sha256_file(archive_path),
            "manifest_sha256": sha256_file(destination / "manifest.json"),
            "launcher_sha256": sha256_file(destination / "GetItTaxed.Launcher.exe"),
            "application_files": len(manifest["files"]), "inspected_binaries": len(binaries),
            "native_execution_tested_by_preparation": False}


def installed_population(root, expected_platform):
    manifest = json.loads((root / "package-manifest.json").read_text(encoding="utf-8"))
    if manifest.get("platform") != expected_platform:
        raise AssertionError("Installer copied a different platform manifest")
    files = manifest["files"]
    if not REQUIRED_FILES <= files.keys():
        raise AssertionError("Installed manifest is incomplete")
    actual = {"app/" + path.relative_to(root / "app").as_posix()
              for path in (root / "app").rglob("*") if path.is_file()}
    if actual != set(files):
        raise AssertionError("Installed application contains stale, missing, or unlisted files")
    for name, digest in files.items():
        if sha256_file(root.joinpath(*safe_member(name))) != digest:
            raise AssertionError("Installed bytes differ from the selected portable")
    marker = (root / "app/engine/getittaxed/release-platform.txt").read_text(encoding="ascii").strip()
    if marker != expected_platform:
        raise AssertionError("Installed private-engine platform marker is incorrect")
    return manifest


def run_checked(arguments, *, timeout=180, cwd=None):
    result = subprocess.run([str(arg) for arg in arguments], capture_output=True, text=True,
                            timeout=timeout, cwd=cwd, check=False)
    if result.returncode:
        raise AssertionError(f"Validation command failed ({result.returncode}): {result.stdout[-3000:]} {result.stderr[-3000:]}")
    return result


def verify_installer(setup, destination, evidence, architecture, expected_platform):
    if os.name != "nt":
        raise RuntimeError("Installed architecture acceptance requires an actual Windows host")
    setup, destination, evidence = Path(setup).resolve(), Path(destination).absolute(), Path(evidence).absolute()
    native = windows_runtime.native_process()["native_arch"]
    expected_arch = expected_platform.removeprefix("win-")
    if architecture == "auto" and expected_arch != native:
        raise ValueError("Automatic installer acceptance must expect the native OS architecture")
    if architecture != "auto" and architecture != expected_arch:
        raise ValueError("Explicit architecture and expected platform disagree")
    emulated = expected_arch == "x64" and native == "arm64"
    if native not in {"x64", "arm64"} or expected_arch != native and not emulated:
        raise ValueError("This requested application/Windows architecture pair is unsupported")
    no_link_ancestors(destination)
    if destination.exists():
        raise ValueError("Installer validation requires a new isolated destination")
    evidence.parent.mkdir(parents=True, exist_ok=True)
    logs = evidence.parent / (evidence.stem + "-logs")
    logs.mkdir(exist_ok=True)
    checks = []

    def install(choice, target, label, succeeds=True):
        log = logs / (label + ".log")
        result = subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
            "/DIR=" + str(target), "/ARCH=" + choice, "/LOG=" + str(log)], timeout=240, check=False)
        if (result.returncode == 0) != succeeds:
            raise AssertionError(f"Installer {label} returned {result.returncode}; inspect {log.name}")

    # A compatibility acceptance also exercises an actual ARM64 -> x64
    # reinstall in this same directory, not just a clean emulated copy.
    first_choice = "auto" if emulated else architecture
    first_platform = "win-" + native if emulated else expected_platform
    install(first_choice, destination, "initial-install")
    installed_population(destination, first_platform)
    checks.append("Initial installation exactly matches its selected portable population")
    if emulated:
        run_checked([sys.executable, Path(__file__).with_name("windows_runtime.py"), "verify",
                     "--architecture", native, "--root", destination, "--evidence", logs / "before-migration.json"])
    # Old native extensions must not survive either repair or architecture
    # migration. An unrelated file at the program ROOT must remain untouched.
    residue = destination / "app/engine/Lib/site-packages/obsolete_native_dependency.pyd"
    residue.write_bytes(b"synthetic obsolete architecture residue")
    untouched = destination / "unrelated-root-file.txt"
    untouched.write_bytes(b"keep unrelated program-root file")
    data_directory = Path(os.environ["LOCALAPPDATA"]) / "GetItTaxed"
    data_directory.mkdir(parents=True, exist_ok=True)
    user_probe = data_directory / ("installer-data-preservation-" + uuid.uuid4().hex + ".txt")
    user_probe.write_bytes(b"keep separate settings-history-memory data")
    try:
        install(architecture, destination, "reinstall-or-migrate")
        if residue.exists() or untouched.read_bytes() != b"keep unrelated program-root file":
            raise AssertionError("Reinstall did not confine replacement to its owned application subtree")
        if user_probe.read_bytes() != b"keep separate settings-history-memory data":
            raise AssertionError("Installer changed separate user data")
        manifest = installed_population(destination, expected_platform)
        checks.append("Reinstall removed stale native extensions and preserved root/user-data sentinels")
        runtime_evidence = logs / "installed-runtime.json"
        runtime_command = [sys.executable, Path(__file__).with_name("windows_runtime.py"), "verify",
                           "--architecture", expected_arch, "--root", destination, "--evidence", runtime_evidence]
        if emulated:
            runtime_command.append("--allow-emulation")
        run_checked(runtime_command, timeout=180)
        runtime = json.loads(runtime_evidence.read_text(encoding="utf-8"))
        if not runtime.get("passed") or runtime.get("native_execution") != (not emulated):
            raise AssertionError("Runtime architecture evidence mislabeled native/emulated execution")
        checks.append("Installed launcher, Python, native dependencies and local CRT executed with measured architecture")
        engine = destination / "app/engine/python.exe"
        launcher = destination / "GetItTaxed.Launcher.exe"
        run_checked([engine, "-B", "-m", "getittaxed", "self-test"], cwd=destination)
        run_checked([launcher, "--smoke-test"], timeout=90, cwd=destination)
        demo = evidence.parent / (evidence.stem + "-desktop-demo")
        if demo.exists():
            raise ValueError("Desktop oracle output must be a new isolated directory")
        run_checked([launcher, "--integration-test", demo], timeout=300, cwd=destination)
        run_checked([sys.executable, Path(__file__).with_name("verify_demo.py"), demo], timeout=90)
        desktop = json.loads((demo / "desktop-integration.json").read_text(encoding="utf-8"))
        if desktop.get("desktop_version") != manifest["version"] or not desktop.get("private_engine_handshake"):
            raise AssertionError("Installed desktop/private engine identity or handshake failed")
        checks.append("Installed WPF-to-engine audit produced both branch reports accepted by independent XLSX oracle")

        rejected = ["x86", "arm32", "riscv64", "unrecognized"]
        if native == "x64":
            rejected.append("arm64")
        for choice in rejected:
            target = destination.parent / (destination.name + "-rejected-" + choice)
            if target.exists():
                raise ValueError("Negative installation target already exists")
            install(choice, target, "reject-" + choice, succeeds=False)
            if (target / "GetItTaxed.Launcher.exe").exists():
                raise AssertionError("An incompatible manual architecture installed application files")
        checks.append("Unsupported and foreign manual architecture choices rejected before installation")

        unowned = destination.parent / (destination.name + "-unowned")
        unowned.mkdir()
        sentinel = unowned / "app/engine/Lib/site-packages/existing_user_file.pyd"
        sentinel.parent.mkdir(parents=True)
        sentinel.write_bytes(b"this is not an owned application directory")
        install(architecture, unowned, "reject-unowned-directory", succeeds=False)
        if sentinel.read_bytes() != b"this is not an owned application directory" or (unowned / "GetItTaxed.Launcher.exe").exists():
            raise AssertionError("Installer modified a non-owned existing directory")
        checks.append("Existing unowned directory rejected without deleting its contents")
    finally:
        user_probe.unlink(missing_ok=True)
    result = {"schema": 1, "passed": True, "version": manifest["version"], "platform": expected_platform,
              "requested_architecture": architecture, "native_os_architecture": native,
              "execution_mode": "emulated_compatibility" if emulated else "native",
              "architecture_migration_tested": emulated, "setup_sha256": sha256_file(setup),
              "launcher_sha256": sha256_file(launcher), "checks": checks,
              "engine": runtime["engine"], "launcher": runtime["launcher"],
              "desktop_private_engine_handshake": True, "independent_xlsx_oracle": True}
    evidence.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    return result


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "prepare-portable":
        parser = argparse.ArgumentParser(description="Check and extract an exact architecture portable; no execution acceptance claim")
        parser.add_argument("archive", type=Path)
        parser.add_argument("destination", type=Path)
        parser.add_argument("--expected-platform", choices=PLATFORMS, required=True)
        parser.add_argument("--version", required=True)
        parser.add_argument("--evidence", type=Path)
        args = parser.parse_args(sys.argv[2:])
        result = prepare_portable(args.archive, args.destination, args.expected_platform, args.version)
        if args.evidence:
            args.evidence.parent.mkdir(parents=True, exist_ok=True)
            args.evidence.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("setup", type=Path)
        parser.add_argument("destination", type=Path)
        parser.add_argument("evidence", type=Path)
        parser.add_argument("--architecture", choices=("auto", "x64", "arm64"), default="auto")
        parser.add_argument("--expected-platform", choices=PLATFORMS, required=True)
        args = parser.parse_args()
        result = verify_installer(args.setup, args.destination, args.evidence, args.architecture, args.expected_platform)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
