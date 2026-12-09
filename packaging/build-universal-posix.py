#!/usr/bin/env python3
"""Assemble automatic native installers from both exact tested POSIX portables.

Assembly verifies populations and native binary identities; it is not native
installation acceptance. verify_universal_posix.py must pass on both native
architectures of the corresponding operating system before publication.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "engine"))
from posix_portable import no_links, prepare_portable, sha256_file
from posix_runtime import normalize_tree, verify_native_files
from verify_native_distribution import verify_linux_abi_evidence
from getittaxed import __version__
from getittaxed.architecture import architecture_info, binary_identity

SELECTOR_NAME = "GetItTaxedNativeSelector"
MAC_COMPONENT_IDS = {arch: "org.getittaxed.desktop.native." + arch for arch in ("x64", "arm64")}


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run(command, *, capture=False, timeout=600):
    result = subprocess.run([str(x) for x in command], check=True, capture_output=capture,
                            text=True, timeout=timeout)
    return result.stdout.strip() if capture else None


def checked_build_receipt(path, portable, platform, version):
    path, portable = Path(path), Path(portable)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024**2:
        raise ValueError("A bounded native build receipt is required beside each tested portable.")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if (receipt.get("platform") != platform or receipt.get("version") != version or
            any(receipt.get(key) is not True for key in ("native_desktop_and_installer_gate", "release_acceptance_complete"))):
        raise ValueError("A preparation-only, failed or mismatched native build cannot enter a universal installer.")
    matches = [item for item in receipt.get("artifacts", []) if item.get("name") == portable.name]
    if len(matches) != 1 or matches[0].get("bytes") != portable.stat().st_size or matches[0].get("sha256") != sha256_file(portable):
        raise ValueError("The portable differs from its passing native build artifact receipt.")
    if platform.startswith("linux-"):
        try:
            verify_linux_abi_evidence(receipt, platform, require_current_observation=True)
        except RuntimeError as exc:
            raise ValueError("A fresh Linux build requires matching running-binary ABI evidence.") from exc
        if receipt.get("private_engine_native_execution", False) is not None:
            raise ValueError("A Linux build cannot claim native-host execution from matching ABI evidence.")
        with zipfile.ZipFile(portable) as archive:
            manifest_info = archive.getinfo("manifest.json")
            if manifest_info.file_size > 16 * 1024**2:
                raise ValueError("Portable metadata exceeds its 16 MiB budget.")
            manifest = json.loads(archive.read(manifest_info))
        # prepare_portable subsequently verifies this exact archive population
        # and every file digest before any assembly can use the seed.
        if receipt["private_runtime_sha256"] != manifest.get("files", {}).get("app/engine/runtime/bin/python3.12"):
            raise ValueError("The portable interpreter differs from the executed Linux build digest.")
    elif receipt.get("private_engine_native_execution") is not True:
        raise ValueError("A native private-engine receipt is required for the macOS universal installer.")
    return {"sha256": sha256_file(path), "portable": matches[0]}


def snapshot_artifact(source, destination, expected):
    """Use owned immutable bytes after checking the exact passed-build hash."""
    count, digest = 0, hashlib.sha256()
    created = False
    try:
        with Path(source).open("rb") as incoming, Path(destination).open("xb") as output:
            created = True
            while block := incoming.read(1024**2):
                count += len(block)
                if count > expected["bytes"]:
                    raise ValueError("An input artifact grew beyond its tested build receipt.")
                output.write(block)
                digest.update(block)
        if count != expected["bytes"] or digest.hexdigest() != expected["sha256"]:
            raise ValueError("An input artifact changed after its tested build receipt was checked.")
    except Exception:
        if created:
            Path(destination).unlink(missing_ok=True)
        raise


def linux_selection_code(requirements=None):
    """Select an included GNU payload from the kernel AND current shell's ELF.

    This shell preflight needs no Python/.NET installation. It is not proof of
    desktop dependencies or native execution, which the installer gates test.
    Function-local positional parameters preserve every caller argument.
    """
    requirements = {"linux-x64": "2.27", "linux-arm64": "2.27"} if requirements is None else requirements
    if (not isinstance(requirements, dict) or not requirements or
            any(target not in {"linux-x64", "linux-arm64", "linux-arm32"} or
                not isinstance(version, str) or not re.fullmatch(r"\d{1,5}(?:\.\d{1,5}){1,3}", version)
                for target, version in requirements.items())):
        raise ValueError("Every included Linux payload requires a measured GLIBC minimum.")
    choices = "\n".join("    " + target + ") git_taxed_minimum=" + version + " ;;" for target, version in sorted(requirements.items()))
    return r'''git_taxed_fail() {
    echo "Get It Taxed: $1 No payload was selected." >&2
    exit 64
}
getittaxed_linux_identity() {
    git_taxed_os=$(/usr/bin/uname -s) || git_taxed_fail "The kernel could not be measured."
    git_taxed_machine=$(/usr/bin/uname -m) || git_taxed_fail "The processor could not be measured."
    [ "$git_taxed_os" = Linux ] || git_taxed_fail "This installer requires Linux."
    git_taxed_elf=$(/usr/bin/od -An -v -tu1 -N20 "/proc/$$/exe") || git_taxed_fail "The running userland ELF could not be measured."
    set -- $git_taxed_elf
    [ "$#" -eq 20 ] || git_taxed_fail "The running userland ELF header is truncated."
    [ "$1:$2:$3:$4:$6:$7" = "127:69:76:70:1:1" ] || git_taxed_fail "The userland ELF format or byte order is unsupported."
    git_taxed_class=$5
    shift 18
    case "$git_taxed_class:$1:$2" in
        2:62:0) git_taxed_process=x64 ;;
        2:183:0) git_taxed_process=arm64 ;;
        1:3:0) git_taxed_process=x86 ;;
        1:40:0) git_taxed_process=arm32 ;;
        2:243:0) git_taxed_process=riscv64 ;;
        *) git_taxed_fail "This userland processor has no included application payload." ;;
    esac
    case "$git_taxed_machine:$git_taxed_process" in
        x86_64:x64|amd64:x64|x86_64:x86|i386:x86|i486:x86|i586:x86|i686:x86|aarch64:arm64|arm64:arm64|aarch64:arm32|arm64:arm32|armv7l:arm32|armv8l:arm32|riscv64:riscv64) ;;
        *) git_taxed_fail "The kernel and userland processor observations disagree." ;;
    esac
    git_taxed_platform=linux-$git_taxed_process
    case "$git_taxed_platform" in
''' + choices + r'''
        *) git_taxed_fail "No tested payload for this exact userland architecture is included in this installer." ;;
    esac
    if [ "$git_taxed_process" = arm32 ]; then
        git_taxed_flags=$(/usr/bin/od -An -v -tu1 -j36 -N4 "/proc/$$/exe") || git_taxed_fail "The ARM floating-point ABI could not be measured."
        set -- $git_taxed_flags
        [ "$#" -eq 4 ] || git_taxed_fail "The ARM flags are truncated."
        [ "$(( $2 & 6 ))" -eq 4 ] || git_taxed_fail "This payload requires the ARM hard-float ABI."
    fi
    git_taxed_libc=$(/usr/bin/getconf GNU_LIBC_VERSION 2>/dev/null) || git_taxed_fail "A GNU libc userland could not be established; musl requires its own compatible payload."
    case "$git_taxed_libc" in
        "glibc "*) git_taxed_version=${git_taxed_libc#glibc } ;;
        *) git_taxed_fail "The current libc family is unknown or incompatible." ;;
    esac
    case "$git_taxed_version" in
        ""|*[!0-9.]*|.*|*.|*..*) git_taxed_fail "The GNU libc version is invalid." ;;
    esac
    git_taxed_have=$git_taxed_version
    git_taxed_need=$git_taxed_minimum
    while [ -n "$git_taxed_have" ] || [ -n "$git_taxed_need" ]; do
        git_taxed_have_part=${git_taxed_have%%.*}
        git_taxed_need_part=${git_taxed_need%%.*}
        [ "${git_taxed_have_part:-0}" -ge "${git_taxed_need_part:-0}" ] || git_taxed_fail "This payload requires GNU libc $git_taxed_minimum or newer; observed $git_taxed_version."
        [ "${git_taxed_have_part:-0}" -le "${git_taxed_need_part:-0}" ] || break
        case "$git_taxed_have" in *.*) git_taxed_have=${git_taxed_have#*.} ;; *) git_taxed_have= ;; esac
        case "$git_taxed_need" in *.*) git_taxed_need=${git_taxed_need#*.} ;; *) git_taxed_need= ;; esac
    done
}
getittaxed_linux_identity
'''


def linux_entry(*, portable=False, requirements=None):
    location = ('git_taxed_installer_root=$(CDPATH= cd -- "$(/usr/bin/dirname -- "$0")" && pwd -P)\n'
                'git_taxed_seed="$git_taxed_installer_root/seeds/$git_taxed_platform"\n' if portable else
                'git_taxed_seed="/usr/lib/get-it-taxed/seeds/$git_taxed_platform"\n')
    return ('#!/bin/sh\nset -eu\n' + linux_selection_code(requirements) + location +
            'exec "$git_taxed_seed/bootstrap/runtime/bin/python3.12" -I -B '
            '"$git_taxed_seed/bootstrap/install_user.py" --seed "$git_taxed_seed" --register --launch "$@"\n')


def mac_selection_script():
    return '''// productbuild --scripts embeds the executable used by Apple system.run.
// Its exit status is authoritative; undefined/other failures never select a CPU.
var nativeSelectionCache = null;
function optionalObservation(name) {
    try { var value = system.sysctl(name); return typeof value === "number" ? value : null; }
    catch (error) { return null; }
}
function nativeSelection() {
    if (nativeSelectionCache !== null) return nativeSelectionCache;
    var code;
    try { code = system.run("GetItTaxedNativeSelector", "--select"); }
    catch (error) { code = undefined; }
    var selected = code === 10 ? "x64" : code === 20 ? "arm64" : "unknown";
    // JS observations can contradict a result; missing optional JS values do
    // not become false hardware facts. The helper preserved native errno.
    var arm = optionalObservation("hw.optional.arm64");
    var translated = optionalObservation("sysctl.proc_translated");
    var cpu = optionalObservation("hw.cputype");
    if (selected === "x64" && (arm === 1 || translated === 1 || cpu === 16777228)) selected = "unknown";
    if (arm !== null && arm !== 0 && arm !== 1) selected = "unknown";
    if (translated !== null && translated !== 0 && translated !== 1) selected = "unknown";
    if (cpu !== null && cpu !== 7 && cpu !== 16777223 && cpu !== 16777228) selected = "unknown";
    system.log("Get It Taxed native selection: " + selected + "; helper status=" + code);
    nativeSelectionCache = selected;
    return selected;
}
function nativeSelected(architecture) { return nativeSelection() === architecture; }
function installationAllowed() {
    if (nativeSelection() === "unknown") {
        my.result.type = "Fatal";
        my.result.title = "Native processor could not be verified";
        my.result.message = "The required installer hardware check could not establish a supported native processor. No architecture was selected.";
        return false;
    }
    return true;
}
'''


def mac_distribution(version):
    choices = "\n".join(
        f'  <choice id="native-{arch}" title="Native {arch} application" description="Automatically selected native application" visible="false" enabled="false" selected="nativeSelected(\'{arch}\')"><pkg-ref id="{MAC_COMPONENT_IDS[arch]}"/></choice>'
        for arch in ("x64", "arm64"))
    packages = "\n".join(
        f'  <pkg-ref id="{MAC_COMPONENT_IDS[arch]}" version="{escape(version)}" active="nativeSelected(\'{arch}\')" onConclusion="none">get-it-taxed-{arch}.pkg</pkg-ref>'
        for arch in ("x64", "arm64"))
    return f'''<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
  <title>Get It Taxed {escape(version)}</title>
  <options customize="never" require-scripts="true" allow-external-scripts="true" hostArchitectures="x86_64,arm64"/>
  <domains enable_anywhere="false" enable_currentUserHome="true" enable_localSystem="false"/>
  <volume-check script="true"><allowed-os-versions><os-version min="14.0"/></allowed-os-versions></volume-check>
  <installation-check script="installationAllowed()"/>
  <script><![CDATA[{mac_selection_script()}]]></script>
  <choices-outline><line choice="native-x64"/><line choice="native-arm64"/></choices-outline>
{choices}
{packages}
</installer-gui-script>
'''


def compile_mac_selector(scripts, work):
    source = ROOT / "packaging/posix/macos-native-selector.c"
    slices = []
    for architecture, compiler_name in (("x64", "x86_64"), ("arm64", "arm64")):
        output = work / ("native-selector-" + architecture)
        run(["xcrun", "clang", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-arch", compiler_name,
             "-mmacosx-version-min=14.0", source, "-o", output])
        if binary_identity(output) != ("Mach-O", {architecture}):
            raise ValueError("The native selector compiler produced a different architecture.")
        slices.append(output)
    target = scripts / SELECTOR_NAME
    run(["xcrun", "lipo", "-create", *slices, "-output", target])
    target.chmod(0o755)
    if binary_identity(target) != ("Mach-O", {"x64", "arm64"}):
        raise ValueError("The installer selector lacks both exact native Mach-O slices.")
    lipo = run(["xcrun", "lipo", "-archs", target], capture=True)
    if set(lipo.split()) != {"x86_64", "arm64"}:
        raise ValueError("The native lipo inspection disagrees with the selector Mach-O headers.")
    actual = json.loads(run([target, "--json"], capture=True))
    host = architecture_info()
    if actual.get("native_arch") != host["native_arch"] or actual.get("process_arch") != host["native_arch"] or host["emulated"]:
        raise ValueError("The installer selector did not execute on this build host's native processor.")
    return {"sha256": sha256_file(target), "source_sha256": sha256_file(source), "slices": ["x64", "arm64"],
            "build_host_execution": actual,
            "run_api": "https://developer.apple.com/documentation/installer_js/system/1812364-run",
            "sysctl_api": "https://developer.apple.com/documentation/installer_js/system/1812308-sysctl"}


def checked_packaged_mac_selector(expanded, expected_sha256):
    """Require the actual product's exact executable after native pkgutil expansion.

    productbuild(1) specifies --scripts for distribution system.run() programs.
    The producer and native installation gate each observe this postcondition;
    an omitted or differently packaged helper is an error, never a fallback.
    """
    scripts = Path(expanded) / "Scripts"
    target = scripts / SELECTOR_NAME
    no_links(target)
    if (not scripts.is_dir() or sorted(path.name for path in scripts.iterdir()) != [SELECTOR_NAME] or
            not target.is_file() or stat.S_IMODE(target.stat().st_mode) != 0o755 or
            binary_identity(target) != ("Mach-O", {"x64", "arm64"}) or
            sha256_file(target) != expected_sha256):
        raise ValueError("The emitted product lacks its exact executable universal selector in Scripts.")
    return target


def inspect_mac_product(installer, expanded, selector):
    run(["/usr/sbin/pkgutil", "--expand", installer, expanded])
    target = checked_packaged_mac_selector(expanded, selector["sha256"])
    actual = json.loads(run([target, "--json"], capture=True))
    host = architecture_info()
    if (actual.get("native_arch") != host["native_arch"] or
            actual.get("process_arch") != host["native_arch"] or host["emulated"]):
        raise ValueError("The selector extracted from the emitted product did not execute natively.")
    return {"member": "Scripts/" + SELECTOR_NAME, "sha256": sha256_file(target),
            "executable_mode": "0755", "slices": ["x64", "arm64"],
            "actual_product_expanded": True, "build_host_execution": actual}


def mac_wrapper(application, version, metadata):
    contents = application / "Contents"
    entry = contents / "MacOS/GetItTaxed"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text('#!/bin/sh\nset -eu\napp_macos=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)\nexec "$app_macos/../Resources/runtime/GetItTaxed" "$@"\n')
    entry.chmod(0o755)
    with (contents / "Info.plist").open("wb") as target:
        plistlib.dump({"CFBundleName": "Get It Taxed", "CFBundleDisplayName": "Get It Taxed",
                      "CFBundleIdentifier": "org.getittaxed.desktop", "CFBundleExecutable": "GetItTaxed",
                      "CFBundlePackageType": "APPL", "CFBundleShortVersionString": version,
                      "CFBundleVersion": version, "LSMinimumSystemVersion": "14.0", "NSHighResolutionCapable": True}, target)
    write_json(contents / "Resources/universal-installer.json", metadata)


def assemble_linux(stage, output, version, metadata, inspections):
    payload_requirements = {target: value["required_glibc_minimum"] for target, value in inspections.items()}
    selection = linux_selection_code(payload_requirements)
    binary = stage / "usr/bin/get-it-taxed"
    binary.parent.mkdir(parents=True)
    binary.write_text(linux_entry(requirements=payload_requirements), encoding="utf-8")
    binary.chmod(0o755)
    write_json(stage / "usr/lib/get-it-taxed/universal-installer.json", metadata)
    desktop = stage / "usr/share/applications/org.getittaxed.desktop"
    desktop.parent.mkdir(parents=True)
    desktop.write_text('[Desktop Entry]\nType=Application\nName=Get It Taxed\nComment=Template-driven audit workspace\nExec=/usr/bin/get-it-taxed\nTerminal=false\nCategories=Office;Finance;\n')
    control = stage / "DEBIAN/control"
    control.parent.mkdir()
    requirements = [value["required_glibc_minimum"] for value in inspections.values()]
    if any(not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+)+", value) for value in requirements):
        raise ValueError("Both Linux native dependency GLIBC requirements must be measured.")
    minimum = max(requirements, key=lambda value: tuple(map(int, value.split("."))))
    size = (sum(p.stat().st_size for p in stage.rglob("*") if p.is_file()) + 1023) // 1024
    control.write_text(f'''Package: get-it-taxed
Version: {version}
Section: office
Priority: optional
Architecture: all
Maintainer: Get It Taxed project
Installed-Size: {size}
Depends: libc6 (>= {minimum}), libgcc-s1, libstdc++6, libx11-6, libice6, libsm6, libfontconfig1, libfreetype6, libgssapi-krb5-2, zlib1g, libssl3 | libssl3t64, libicu74 | libicu76 | libicu72 | libicu70, ca-certificates, tzdata, dbus-user-session
Recommends: gnome-keyring | keepassxc
Description: Get It Taxed automatic native audit workspace installer
 Selects the native x64 or ARM64 payload automatically on supported Linux.
 Private runtimes are included; user settings and audit history stay separate.
''')
    preinst = control.parent / "preinst"
    preinst.write_text('#!/bin/sh\nset -eu\n' + selection + 'exit 0\n')
    preinst.chmod(0o755)
    normalize_tree(stage)
    stem = f"GetItTaxed-{version}-Linux-Universal"
    deb = output / (stem + ".deb")
    run(["dpkg-deb", "--build", "--root-owner-group", "--uniform-compression", "-Zgzip", stage, deb])
    tar_path = output / (stem + ".tar.gz")
    with tarfile.open(tar_path, "w:gz", compresslevel=6) as archive:
        script = linux_entry(portable=True, requirements=payload_requirements).encode("utf-8")
        info = tarfile.TarInfo(stem + "/Install Get It Taxed.sh")
        info.size, info.mode, info.mtime = len(script), 0o755, 0
        archive.addfile(info, io.BytesIO(script))
        root = stage / "usr/lib/get-it-taxed"
        for path in sorted(root.rglob("*")):
            if path.is_file():
                info = archive.gettarinfo(path, arcname=stem + "/" + path.relative_to(root).as_posix())
                info.uid = info.gid = info.mtime = 0
                info.uname = info.gname = ""
                with path.open("rb") as source:
                    archive.addfile(info, source)
    return [deb, tar_path], {"required_glibc_minimum": minimum, "payload_glibc_requirements": payload_requirements,
                            "automatic_selection": "Kernel plus actual shell ELF userland, ARM float ABI and measured GNU libc; native bootstrap validates the selected seed"}


def assemble_macos(work, output, version, metadata):
    scripts = work / "Scripts"
    scripts.mkdir()
    selector = compile_mac_selector(scripts, work)
    for architecture in ("x64", "arm64"):
        stage = work / ("pkg-root-" + architecture)
        mac_wrapper(stage / "Applications/Get It Taxed.app", version, metadata)
        normalize_tree(stage)
        components = work / ("components-" + architecture + ".plist")
        run(["pkgbuild", "--analyze", "--root", stage, components])
        definition = plistlib.loads(components.read_bytes())
        for component in definition:
            component.update(BundleIsRelocatable=False, BundleHasStrictIdentifier=True, BundleOverwriteAction="upgrade")
        components.write_bytes(plistlib.dumps(definition))
        run(["pkgbuild", "--root", stage, "--component-plist", components,
             "--identifier", MAC_COMPONENT_IDS[architecture], "--version", version, "--install-location", "/",
             work / ("get-it-taxed-" + architecture + ".pkg")])
    distribution = work / "Distribution.xml"
    distribution.write_text(mac_distribution(version), encoding="utf-8")
    installer = output / f"GetItTaxed-{version}-macOS-Universal.pkg"
    run(["productbuild", "--distribution", distribution, "--package-path", work, "--scripts", scripts, installer])
    packaged_selector = inspect_mac_product(installer, work / "emitted-product", selector)
    return [installer], {"automatic_selection": "Universal native sysctlbyname probe with errno; Installer JS closed choices and cross-checks",
                         "selector": selector, "packaged_selector": packaged_selector,
                         "distribution_sha256": sha256_file(distribution)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--os", choices=("linux", "osx"), required=True)
    parser.add_argument("--x64-portable", type=Path, required=True)
    parser.add_argument("--arm64-portable", type=Path, required=True)
    parser.add_argument("--x64-build-receipt", type=Path)
    parser.add_argument("--arm64-build-receipt", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", default=__version__)
    args = parser.parse_args(argv)
    if args.version != __version__ or not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        raise ValueError("Universal installers must preserve the actual current release identity.")
    if (args.os == "linux" and not sys.platform.startswith("linux")) or (args.os == "osx" and sys.platform != "darwin"):
        raise ValueError("Build the product installer on its actual operating system.")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("Use a new empty universal installer output directory.")
    inputs, proofs, inspections = {}, {}, {}
    with tempfile.TemporaryDirectory(prefix=".universal-", dir=output) as temporary:
        work = Path(temporary)
        linux_stage = work / "deb-root"
        for architecture in ("x64", "arm64"):
            platform = args.os + "-" + architecture
            portable = getattr(args, architecture + "_portable").resolve(strict=True)
            receipt = getattr(args, architecture + "_build_receipt") or portable.parent / "posix-build.json"
            proofs[platform] = checked_build_receipt(receipt, portable, platform, args.version)
            snapshot = work / ("tested-" + architecture + ".zip")
            snapshot_artifact(portable, snapshot, proofs[platform]["portable"])
            destination = (linux_stage / "usr/lib/get-it-taxed/seeds" / platform if args.os == "linux" else
                           work / ("pkg-root-" + architecture) / "Applications/Get It Taxed.app/Contents/Resources/runtime")
            inputs[platform] = prepare_portable(snapshot, destination, platform, args.version)
            if inputs[platform]["archive_sha256"] != proofs[platform]["portable"]["sha256"]:
                raise ValueError("The prepared archive no longer matches the tested native artifact.")
            snapshot.unlink()
            if args.os == "linux" and not (destination / "bootstrap/install_user.py").is_file():
                raise ValueError("The tested Linux portable lacks its required verified per-user installer.")
            inspections[platform] = verify_native_files(destination, platform)
        metadata = {"schema": 1, "version": args.version, "operating_system": args.os,
                    "selection": "automatic_native", "inputs": inputs, "native_build_receipts": proofs}
        artifacts, detail = (assemble_linux(linux_stage, output, args.version, metadata, inspections)
                             if args.os == "linux" else assemble_macos(work, output, args.version, metadata))
        receipt = {**metadata, "assembly_passed": True, "native_universal_installation_tested": False,
                   "publisher_os_certificate_used": False, "native_inspection": inspections, **detail,
                   "artifacts": [{"name": p.name, "bytes": p.stat().st_size, "sha256": sha256_file(p)} for p in artifacts],
                   "finished_at": datetime.now(timezone.utc).isoformat()}
        write_json(output / "universal-posix-build.json", receipt)
    print(json.dumps({"assembly_passed": True, "native_universal_installation_tested": False,
                      "artifacts": [p.name for p in artifacts]}, sort_keys=True))


if __name__ == "__main__":
    main()
