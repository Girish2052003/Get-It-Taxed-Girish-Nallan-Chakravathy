#!/usr/bin/env python3
"""Build and exercise a native, self-contained Get It Taxed Linux/macOS release.

Default gates include the actual native desktop and installed user copy.
--skip-desktop-tests is preparation only and is recorded as incomplete evidence;
release CI must not use it. Windows keeps its separate established build.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "packaging/posix"))
from linux_shortcuts import ICON, SYSTEM_ENTRY, SYSTEM_ICON, stage_shortcut
from posix_runtime import download_runtime, extract_runtime, native_host, normalize_tree, prune_build_tools, sha256, verify_native_files
from posix_portable import inspect_portable
from verify_native_distribution import verify_linux_abi_evidence
from posix_dependencies import dependency_plan, dotnet_runtime_identifier
from getittaxed import __version__
from getittaxed.architecture import CANDIDATE_PLATFORMS
from getittaxed.__main__ import default_data_dir
from getittaxed.architecture import matching_environment


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def clean_environment():
    result = dict(os.environ)
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "GETITTAXED_DEVELOPMENT_CREDENTIALS"):
        result.pop(name, None)
    result["PYTHONDONTWRITEBYTECODE"] = "1"
    result["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
    result["AVALONIA_TELEMETRY_OPTOUT"] = "1"
    return result


def run(command, *, timeout=600, capture=False, cwd=None):
    print("Running: " + " ".join(shlex.quote(str(part)) for part in command), flush=True)
    result = subprocess.run([str(part) for part in command], check=True, timeout=timeout,
                            capture_output=capture, text=True, cwd=cwd or ROOT, env=clean_environment())
    return result.stdout.strip() if capture else None


def probe_linux_interpreter(interpreter, platform):
    probe = """import json, runpy, sys
from getittaxed.architecture import architecture_info
gate = runpy.run_path(sys.argv[1])
print(json.dumps({
    'runtime_architecture': architecture_info(),
    'execution_mode': gate['LINUX_ABI_MODE'],
    'native_execution': None,
    'running_executable_verified': True,
    'private_runtime_sha256': gate['linux_running_executable_digest'](sys.argv[2]),
}))
"""
    evidence = json.loads(run([interpreter, "-I", "-B", "-c", probe,
                               ROOT / "scripts/verify_native_distribution.py", interpreter], capture=True))
    verify_linux_abi_evidence(evidence, platform, require_current_observation=True,
                              allow_preparation=platform in CANDIDATE_PLATFORMS)
    if evidence["private_runtime_sha256"] != sha256(interpreter):
        raise RuntimeError("The running Linux interpreter differs from the packaged executable.")
    return evidence


def package_files(package):
    roots = [package / "app", package / "bootstrap", package / "GetItTaxed", package / "manifest.json"]
    files = [path for root in roots for path in ([root] if root.is_file() else root.rglob("*")) if path.is_file()]
    if any(path.is_symlink() for path in package.rglob("*")):
        raise ValueError("An installation payload contains a link.")
    return sorted(files)


def install_manifest(package, platform, version):
    files = package_files(package)
    value = {"schema": 1, "version": version, "platform": platform,
             "files": {path.relative_to(package).as_posix(): sha256(path) for path in files},
             "executable_files": [path.relative_to(package).as_posix() for path in files if stat.S_IMODE(path.stat().st_mode) == 0o755]}
    write_json(package / "install-manifest.json", value)
    (package / "install-manifest.json").chmod(0o644)
    return value


def portable_zip(package, output, manifest):
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
        for name in sorted(set(manifest["files"]) | {"install-manifest.json"}):
            path = package / name
            info = zipfile.ZipInfo(name, (2025, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | stat.S_IMODE(path.stat().st_mode)) << 16
            with path.open("rb") as source, archive.open(info, "w", force_zip64=True) as target:
                shutil.copyfileobj(source, target, 1024**2)


def package_linux(package, output, version, architecture, glibc_minimum):
    if not isinstance(glibc_minimum, str) or not re.fullmatch(r"\d+(?:\.\d+)+", glibc_minimum):
        raise ValueError("The Linux installer needs the measured native dependency GLIBC requirement.")
    debian_architecture = {"x64": "amd64", "arm64": "arm64", "arm32": "armhf"}[architecture]
    stem = f"GetItTaxed-{version}-Linux-{architecture}"
    stage = output / "deb-root"
    seed = stage / "usr/lib/get-it-taxed"
    shutil.copytree(package, seed)
    binary = stage / "usr/bin/get-it-taxed"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_text('#!/bin/sh\nset -eu\nexec /usr/lib/get-it-taxed/bootstrap/runtime/bin/python3.12 -I -B /usr/lib/get-it-taxed/bootstrap/install_user.py --seed /usr/lib/get-it-taxed --register --launch "$@"\n')
    binary.chmod(0o755)
    stage_shortcut(stage, seed)
    control = stage / "DEBIAN/control"
    control.parent.mkdir(parents=True)
    size_kib = (sum(path.stat().st_size for path in stage.rglob("*") if path.is_file()) + 1023) // 1024
    control.write_text(f'''Package: get-it-taxed
Version: {version}
Section: office
Priority: optional
Architecture: {debian_architecture}
Maintainer: Get It Taxed project
Installed-Size: {size_kib}
Depends: libc6 (>= {glibc_minimum}), libgcc-s1, libstdc++6, libx11-6, libice6, libsm6, libfontconfig1, libfreetype6, libgssapi-krb5-2, zlib1g, libssl3 | libssl3t64, libicu74 | libicu76 | libicu72 | libicu70, ca-certificates, tzdata, dbus-user-session
Recommends: gnome-keyring | keepassxc
Description: Get It Taxed native template-driven audit workspace
 Includes private application runtimes and a verified per-user installation.
 User settings, secure credentials and audit history remain outside binaries.
''')
    normalize_tree(stage)
    deb = output / (stem + ".deb")
    run(["dpkg-deb", "--build", "--root-owner-group", "--uniform-compression", "-Zgzip", stage, deb])
    # The optional tar installer uses the same canonical verified seed. Its
    # bootstrap Python means the user does not install Python or run pip.
    tar_path = output / (stem + ".tar.gz")
    install_script = b'#!/bin/sh\nset -eu\ninstaller_root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)\nexec "$installer_root/payload/bootstrap/runtime/bin/python3.12" -I -B "$installer_root/payload/bootstrap/install_user.py" --seed "$installer_root/payload" --register --launch "$@"\n'
    import io
    with tarfile.open(tar_path, "w:gz", compresslevel=6) as archive:
        info = tarfile.TarInfo(stem + "/Install Get It Taxed.sh")
        info.size, info.mode, info.mtime = len(install_script), 0o755, 0
        archive.addfile(info, io.BytesIO(install_script))
        for path in sorted(package.rglob("*")):
            if path.is_file():
                archive.add(path, arcname=stem + "/payload/" + path.relative_to(package).as_posix(), recursive=False)
    shutil.rmtree(stage)
    return {"deb": deb, "tar": tar_path}


def package_macos(package, output, version, architecture):
    stage = output / "pkg-root"
    application = stage / "Applications/Get It Taxed.app"
    contents = application / "Contents"
    runtime = contents / "Resources/runtime"
    shutil.copytree(package, runtime)
    executable = contents / "MacOS/GetItTaxed"
    executable.parent.mkdir(parents=True)
    executable.write_text('#!/bin/sh\nset -eu\napp_macos=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)\nexec "$app_macos/../Resources/runtime/GetItTaxed" "$@"\n')
    executable.chmod(0o755)
    with (contents / "Info.plist").open("wb") as target:
        plistlib.dump({"CFBundleName": "Get It Taxed", "CFBundleDisplayName": "Get It Taxed",
                       "CFBundleIdentifier": "org.getittaxed.desktop", "CFBundleExecutable": "GetItTaxed",
                       "CFBundlePackageType": "APPL", "CFBundleShortVersionString": version,
                       "CFBundleVersion": version, "LSMinimumSystemVersion": "14.0", "NSHighResolutionCapable": True}, target)
    normalize_tree(stage)
    components = output / "mac-component.plist"
    run(["pkgbuild", "--analyze", "--root", stage, components])
    with components.open("rb") as source:
        definition = plistlib.load(source)
    for component in definition:
        component["BundleIsRelocatable"] = False
        component["BundleHasStrictIdentifier"] = True
        component["BundleOverwriteAction"] = "upgrade"
    with components.open("wb") as target:
        plistlib.dump(definition, target)
    component_package = output / "get-it-taxed-component.pkg"
    run(["pkgbuild", "--root", stage, "--component-plist", components, "--identifier", "org.getittaxed.desktop",
         "--version", version, "--install-location", "/", component_package])
    distribution = output / "Distribution.xml"
    distribution.write_text(f'''<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
  <title>Get It Taxed {escape(version)}</title>
  <options customize="never" require-scripts="false" hostArchitectures="{"x86_64" if architecture == "x64" else "arm64"}"/>
  <domains enable_anywhere="false" enable_currentUserHome="true" enable_localSystem="false"/>
  <volume-check script="true"><allowed-os-versions><os-version min="14.0"/></allowed-os-versions></volume-check>
  <choices-outline><line choice="default"/></choices-outline>
  <choice id="default" visible="false"><pkg-ref id="org.getittaxed.desktop"/></choice>
  <pkg-ref id="org.getittaxed.desktop" version="{escape(version)}" onConclusion="none">get-it-taxed-component.pkg</pkg-ref>
</installer-gui-script>
''')
    installer = output / f"GetItTaxed-{version}-macOS-{architecture}.pkg"
    run(["productbuild", "--distribution", distribution, "--package-path", output, installer])
    # A .app zip is provided for inspection/portable use, while .pkg is the
    # guided per-user install. Publisher signing is an independent gate.
    app_zip = output / f"GetItTaxed-{version}-macOS-{architecture}.app.zip"
    run(["ditto", "-c", "-k", "--keepParent", application, app_zip])
    shutil.rmtree(stage)
    component_package.unlink()
    return {"pkg": installer, "app_zip": app_zip}


def installed_gate(platform, installers, output, version):
    if platform.startswith("linux-"):
        installed = Path.home() / ".local/opt/get-it-taxed"
        if installed.exists():
            raise RuntimeError("The native installer gate requires a clean CI user's application location; it will not delete an existing user's application.")
        prefix = [] if os.getuid() == 0 else ["sudo", "-n"]
        run([*prefix, "dpkg", "-i", installers["deb"]])
        if os.getuid() == 0:
            raise RuntimeError("Run the desktop acceptance job as an ordinary user, using sudo only for the .deb installation.")
        entry = Path("/usr/bin/get-it-taxed")
        run([entry, "--integration-test", output / "installed-demo"], timeout=300)
        if not installed.is_dir() or installed.stat().st_uid != os.getuid():
            raise RuntimeError("The system seed did not create an ordinary-user-owned application copy.")
        data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        user_entry = data / "applications/org.getittaxed.desktop"
        user_icon = installed / "app/GetItTaxed.png"
        if (not user_icon.read_bytes() == (Path("/") / SYSTEM_ICON).read_bytes() == ICON.read_bytes()
                or "Icon=org.getittaxed" not in (Path("/") / SYSTEM_ENTRY).read_text().splitlines()
                or f"Icon={user_icon}" not in user_entry.read_text(encoding="utf-8").splitlines()):
            raise RuntimeError("Installed Linux shortcuts must use the packaged application icon.")
        install_kind = "System .deb seed and automatic ordinary-user first-launch copy"
    else:
        app = Path.home() / "Applications/Get It Taxed.app"
        if app.exists():
            raise RuntimeError("The native installer gate requires a clean CI user's Applications location.")
        domains = run(["installer", "-dominfo", "-pkg", installers["pkg"]], capture=True)
        if "CurrentUserHomeDirectory" not in domains or "LocalSystem" in domains:
            raise RuntimeError("The actual macOS installer does not advertise an exclusively current-user-home installation domain.")
        run(["installer", "-pkg", installers["pkg"], "-target", "CurrentUserHomeDirectory"], timeout=300)
        installed = app / "Contents/Resources/runtime"
        entry = app / "Contents/MacOS/GetItTaxed"
        run([entry, "--integration-test", output / "installed-demo"], timeout=300)
        install_kind = "macOS Installer CurrentUserHomeDirectory .pkg"
    run([sys.executable, ROOT / "scripts/verify_demo.py", output / "installed-demo"])
    run([installed / "GetItTaxed", "--architecture", output / "installed-native-architecture.json"])
    native = json.loads((output / "installed-native-architecture.json").read_text())
    observed = (matching_environment(native, platform) if platform.startswith("linux-")
                else native["native_platform"] == native["process_platform"] == platform and not native["emulated"])
    if native.get("payload_platform") != platform or not observed:
        raise RuntimeError("The executed installer bootstrap and payload do not match the selected platform ABI.")
    # Check the documented default data directory independently of the
    # integration fixture's explicit output directory.
    default_data = Path(default_data_dir())
    default_data.mkdir(parents=True, exist_ok=True)
    sentinel = default_data / "native-installer-test-state.json"
    if sentinel.exists():
        raise RuntimeError("A prior installer-state probe exists; the gate will not overwrite it.")
    sentinel.write_text('{"synthetic_history":"preserve-current-user-state","attempts":4}\n')
    try:
        snapshot = {path.relative_to(output / "installed-demo").as_posix(): sha256(path)
                    for path in (output / "installed-demo").rglob("*") if path.is_file()}
        sentinel_hash = sha256(sentinel)
        run([entry, "--smoke-test"], timeout=100)
        if sha256(sentinel) != sentinel_hash:
            raise RuntimeError("Reopening the installer entry changed existing user data.")
        for relative, expected in snapshot.items():
            if sha256(output / "installed-demo" / relative) != expected:
                raise RuntimeError("Reopening the installed application changed the prior audit fixture.")
    finally:
        sentinel.unlink(missing_ok=True)
    write_json(output / "installer-validation.json", {"passed": True, "platform": platform, "version": version,
               "installation": install_kind, "native_installed_process": native,
               "advertised_installer_domains": domains if platform.startswith("osx-") else None,
               "separate_writable_user_data": True, "existing_audit_fixture_preserved": True,
               "ordinary_user_owns_installed_application": installed.stat().st_uid == os.getuid(),
               "default_user_data_writable": os.access(default_data, os.W_OK),
               "repeat_system_seed_launch_preserved_user_copy": platform.startswith("linux-"),
               "desktop_integration_receipt": "installed-demo/desktop-integration.json"})
    if platform.startswith("linux-"):
        run([sys.executable, ROOT / "scripts/verify_alia_installation.py", "--installed", installed,
             "--workspace", output / "alia-installed-workspace", "--evidence", output / "alia-installed.json",
             "--platform", platform, "--version", version], timeout=360)
    # The update harness owns an isolated native installation copy and restores
    # its test signing key. It never mutates the portable or a production pin.
    isolated = output / "native-update-installation"
    shutil.copytree(installed, isolated)
    run([sys.executable, ROOT / "scripts/verify_posix_update.py", isolated, output / "update-validation.json"], timeout=1200)
    shutil.rmtree(isolated)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("linux-x64", "linux-arm64", "linux-arm32", "osx-x64", "osx-arm64"), required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts")
    parser.add_argument("--version", default=__version__)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--dotnet", default="dotnet")
    parser.add_argument("--skip-desktop-tests", action="store_true", help="Prepare artifacts only; never use for release acceptance.")
    args = parser.parse_args()
    if args.version != __version__ or not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        raise ValueError("Desktop, private engine and package must use the unchanged current release identity.")
    preparation_only = args.platform in CANDIDATE_PLATFORMS
    if preparation_only and not args.skip_desktop_tests:
        parser.error("The ARM32 recipe is preparation-only and requires --skip-desktop-tests.")
    preparation_flag = ["--preparation-only"] if preparation_only else []
    start = time.monotonic()
    host = native_host(args.platform)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    package = output / "package"
    if package.exists():
        raise ValueError("Use a fresh build output directory; an existing package will not be overwritten.")
    app, bootstrap = package / "app", package / "bootstrap"
    engine, runtime = app / "engine", app / "engine/runtime"
    app.mkdir(parents=True)
    bootstrap.mkdir()
    archive, upstream = download_runtime(args.platform, args.cache or output / "runtime-cache")
    preparation = {"schema": 1, "platform": args.platform, "upstream": upstream,
                   "publisher_archive_sha256_verified": True,
                   "excluded_terminal_database_reason": "The private audit engine and Avalonia UI do not use curses or terminal databases; upstream terminal aliases collide under portable path rules."}
    preparation["application"] = extract_runtime(archive, runtime, exclude_prefixes=("python/share/terminfo/",))
    preparation["bootstrap"] = extract_runtime(archive, bootstrap / "runtime", exclude_prefixes=("python/share/terminfo/",))
    interpreter = runtime / "bin/python3.12"
    bootstrap_interpreter = bootstrap / "runtime/bin/python3.12"
    version_probe = json.loads(run([interpreter, "-I", "-B", "-c", "import json,sys,platform;print(json.dumps({'version':list(sys.version_info[:3]),'machine':platform.machine()}))"], capture=True))
    if version_probe["version"] != [3, 12, 10]:
        raise RuntimeError("The actual private interpreter differs from pinned CPython3.12.10.")
    preparation["executed_private_python"] = version_probe
    policy = dependency_plan((ROOT / "engine/requirements.txt").read_text(), args.platform)
    selected_requirements = output / "selected-python-requirements.txt"
    selected_requirements.write_text(policy["requirements"], encoding="utf-8")
    preparation["dependency_policy"] = {key: value for key, value in policy.items() if key != "requirements"}
    run([interpreter, "-I", "-B", "-m", "pip", "install", "--disable-pip-version-check", *policy["pip_format_arguments"], "--no-compile",
         "--report", output / "python-dependency-install.json", "-r", selected_requirements])
    cryptography_pin = next(line.strip() for line in (ROOT / "engine/requirements.txt").read_text().splitlines() if line.startswith("cryptography=="))
    run([bootstrap_interpreter, "-I", "-B", "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:", "--no-compile",
         "--report", output / "bootstrap-dependency-install.json", cryptography_pin])
    shutil.copytree(ROOT / "engine/getittaxed", engine / "getittaxed", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (engine / "getittaxed/release-platform.txt").write_text(args.platform + "\n", encoding="ascii")
    run([sys.executable, ROOT / "scripts/build_archive_decoder.py", "--platform", args.platform,
         "--engine-dir", engine, "--cache", args.cache or output / "archive-decoder-cache",
         "--evidence", output / "archive-decoder-build.json"], timeout=1000)
    site = runtime / "lib/python3.12/site-packages"
    (site / "getittaxed.pth").write_text("../../../..\n", encoding="ascii")
    for source, target in ((ROOT / "packaging/posix/GetItTaxed", package / "GetItTaxed"),
                           (ROOT / "packaging/posix/launcher.py", bootstrap / "launcher.py"),
                           (ROOT / "packaging/posix/install_user.py", bootstrap / "install_user.py"),
                           (engine / "getittaxed/architecture.py", bootstrap / "native_identity.py"),
                           (engine / "getittaxed/release-public-key.txt", bootstrap / "release-public-key.txt")):
        shutil.copyfile(source, target)
    (package / "GetItTaxed").chmod(0o755)
    preparation["application_build_tools_removed"] = prune_build_tools(runtime)
    preparation["bootstrap_build_tools_removed"] = prune_build_tools(bootstrap / "runtime")
    write_json(output / "runtime-preparation.json", preparation)
    project = ROOT / "desktop/GetItTaxed.CrossPlatform/GetItTaxed.CrossPlatform.csproj"
    run([args.dotnet, "restore", project, "--locked-mode", "-p:SelfContained=true"], timeout=900)
    run([args.dotnet, "publish", project, "-c", "Release", "-r", dotnet_runtime_identifier(args.platform), "--no-restore",
         "--self-contained", "true", "-o", app, "-p:Version=" + args.version], timeout=900)
    if args.platform.startswith("linux-"):
        shutil.copyfile(ICON, app / "GetItTaxed.png")
    shutil.copy2(ROOT / "README.md", app / "README.md")
    shutil.copytree(ROOT / "docs", app / "docs")
    shutil.copy2(selected_requirements, app / "BUNDLED-DEPENDENCIES.txt")
    write_json(app / "BUNDLED-POSIX-RUNTIME.json", preparation)
    normalize_tree(package)
    run([interpreter, "-I", "-B", "-m", "getittaxed", "self-test"])
    run([interpreter, "-I", "-B", "-m", "getittaxed", "demo", "--data-dir", output / "bundled-demo"], timeout=300)
    run([sys.executable, ROOT / "scripts/verify_demo.py", output / "bundled-demo"])
    if args.platform.startswith("linux-"):
        execution_evidence = probe_linux_interpreter(interpreter, args.platform)
        actual = execution_evidence["runtime_architecture"]
    else:
        execution_evidence = {}
        actual = json.loads(run([interpreter, "-I", "-B", "-c", "import json;from getittaxed.architecture import architecture_info;print(json.dumps(architecture_info()))"], capture=True))
        if actual["native_platform"] != args.platform or actual["process_platform"] != args.platform or actual["emulated"]:
            raise RuntimeError("The packaged private engine did not execute on its actual native platform.")
    inspection = verify_native_files(package, args.platform)
    write_json(output / "native-architecture.json", {"platform": args.platform, "build_host": host, "executed_engine": actual, **inspection})
    run([sys.executable, ROOT / "scripts/package_manifest.py", package, "--version", args.version, "--platform", args.platform, *preparation_flag])
    if not args.skip_desktop_tests:
        run([package / "GetItTaxed", "--smoke-test"], timeout=100)
    # Startup locks are runtime state, never shipped as release payloads.
    (package / "update.lock").unlink(missing_ok=True)
    (package / "launcher.log").unlink(missing_ok=True)
    normalize_tree(package)
    manifest = install_manifest(package, args.platform, args.version)
    if execution_evidence and execution_evidence["private_runtime_sha256"] != manifest["files"][interpreter.relative_to(package).as_posix()]:
        raise RuntimeError("The final installation manifest does not contain the executed Linux interpreter bytes.")
    os_label = "Linux" if args.platform.startswith("linux-") else "macOS"
    architecture = args.platform.split("-")[1]
    portable = output / f"GetItTaxed-{args.version}-{os_label}-{architecture}.zip"
    portable_zip(package, portable, manifest)
    write_json(output / "portable-integrity.json", inspect_portable(portable, args.platform, args.version, allow_preparation=preparation_only))
    installers = (package_linux(package, output, args.version, architecture, inspection["required_glibc_minimum"])
                  if args.platform.startswith("linux-") else package_macos(package, output, args.version, architecture))
    if not args.skip_desktop_tests:
        installed_gate(args.platform, installers, output, args.version)
    receipt = {"schema": 1, "platform": args.platform, "version": args.version,
               "private_engine_native_execution": None if execution_evidence else True,
               **execution_evidence, "native_desktop_and_installer_gate": not args.skip_desktop_tests,
               "release_acceptance_complete": not args.skip_desktop_tests and not preparation_only,
               "target_status": "preparation_only" if preparation_only else "established_package_target",
               "publisher_os_certificate_used": False,
               "artifacts": [{"name": path.name, "bytes": path.stat().st_size, "sha256": sha256(path)} for path in [portable, *installers.values()]],
               "elapsed_seconds": round(time.monotonic() - start, 3), "finished_at": datetime.now(timezone.utc).isoformat()}
    write_json(output / "posix-build.json", receipt)
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
