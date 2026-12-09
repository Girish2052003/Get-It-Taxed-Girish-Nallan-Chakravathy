#!/usr/bin/env python3
"""Install one real universal POSIX installer form on its actual native host.

Run .deb and .tar.gz in separate fresh Linux jobs, and .pkg in fresh macOS
jobs, on both supported processors. A structural fixture is not native proof.
The gate never deletes an existing user's application to manufacture a pass.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import plistlib
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "engine"))
from posix_portable import no_links, safe_member, sha256_file
from posix_runtime import native_host
from getittaxed import __version__
from getittaxed.__main__ import default_data_dir
from getittaxed.architecture import matching_environment


def builder():
    specification = importlib.util.spec_from_file_location("getittaxed_universal_build", ROOT / "packaging/build-universal-posix.py")
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def read_json(path, limit=16 * 1024**2):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("A required installer evidence file is missing, linked or oversized.")
    return json.loads(path.read_text(encoding="utf-8"))


def clean_environment():
    result = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "GETITTAXED_DEVELOPMENT_CREDENTIALS"):
        result.pop(key, None)
    result["PYTHONDONTWRITEBYTECODE"] = "1"
    return result


def run(command, *, capture=False, timeout=600):
    result = subprocess.run([str(x) for x in command], check=True, capture_output=capture, text=True,
                            timeout=timeout, env=clean_environment())
    return result.stdout.strip() if capture else None


def installer_form(path, platform):
    name = Path(path).name
    if platform.startswith("linux-"):
        if name.endswith(".deb"):
            return "deb"
        if name.endswith(".tar.gz"):
            return "tar"
    elif platform.startswith("osx-") and name.endswith(".pkg"):
        return "pkg"
    raise ValueError("This native gate requires a supported installer form for its current operating system.")


def checked_assembly(receipt_path, installer, platform, version):
    receipt = read_json(receipt_path)
    os_name = platform.split("-")[0]
    if (receipt.get("schema") != 1 or receipt.get("assembly_passed") is not True or
            receipt.get("operating_system") != os_name or receipt.get("version") != version or
            receipt.get("selection") != "automatic_native" or
            set(receipt.get("inputs", {})) != {os_name + "-x64", os_name + "-arm64"}):
        raise ValueError("The universal assembly receipt has a different release or native platform population.")
    matches = [item for item in receipt.get("artifacts", []) if item.get("name") == installer.name]
    if len(matches) != 1 or matches[0].get("bytes") != installer.stat().st_size or matches[0].get("sha256") != sha256_file(installer):
        raise ValueError("The installer bytes differ from the universal assembly receipt.")
    if os_name == "linux":
        linux_payload_requirements(receipt)
    return receipt


def linux_payload_requirements(receipt):
    requirements = receipt.get("payload_glibc_requirements")
    if (not isinstance(requirements, dict) or set(requirements) != set(receipt.get("inputs", {}))
            or not requirements):
        raise ValueError("The Linux assembly receipt must contain measured GLIBC requirements for every included payload.")
    # Validate the same bounded target/version grammar used during assembly.
    # Missing receipt observations must never inherit selector defaults.
    builder().linux_selection_code(requirements)
    return requirements


def expected_metadata(receipt):
    return {key: receipt[key] for key in ("schema", "version", "operating_system", "selection", "inputs", "native_build_receipts")}


def committed_tree(root, expected, *, exact=True):
    root = Path(root)
    no_links(root)
    for name, key in (("install-manifest.json", "install_manifest_sha256"), ("manifest.json", "manifest_sha256")):
        if sha256_file(root / name) != expected[key]:
            raise ValueError("The installed native manifest differs from the exact tested portable.")
    manifest = read_json(root / "install-manifest.json")
    if manifest.get("platform") != expected["platform"] or manifest.get("version") != expected["version"]:
        raise ValueError("The installed native seed has a different release identity.")
    files, executable = manifest["files"], set(manifest["executable_files"])
    actual = set()
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("The installed native payload contains a link or non-regular entry.")
        if path.is_file():
            actual.add(path.relative_to(root).as_posix())
    expected_population = set(files) | {"install-manifest.json"}
    if exact and actual != expected_population or not expected_population <= actual:
        raise ValueError("The native payload population differs from the tested portable.")
    for name, digest in files.items():
        safe_member(name)
        path = root / name
        if sha256_file(path) != digest or stat.S_IMODE(path.stat().st_mode) != (0o755 if name in executable else 0o644):
            raise ValueError("A native payload file or executable permission differs from the tested portable.")
    return {"platform": manifest["platform"], "files": len(files), "exact_population_checked": exact,
            "all_committed_bytes_and_modes_match": True}


def safe_tar_extract(archive_path, destination, version):
    destination = Path(destination)
    if destination.exists():
        raise ValueError("The tar gate requires a new owned extraction directory.")
    stem = f"GetItTaxed-{version}-Linux-Universal"
    entries, folded, total = [], set(), 0
    with tarfile.open(archive_path, "r:gz") as archive:
        for item in archive:
            name, path = item.name, PurePosixPath(item.name)
            if (not name or path.is_absolute() or str(path) != name or ".." in path.parts or
                    "\\" in name or ":" in name or any(ord(char) < 32 for char in name) or
                    len(path.parts) < 2 or path.parts[0] != stem or item.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or item.sparse or
                    item.mode not in (0o644, 0o755) or name.casefold() in folded):
                raise ValueError("The universal tar contains an unsafe, linked, duplicate or non-regular entry.")
            folded.add(name.casefold())
            total += item.size
            if total > 16 * 1024**3:
                raise ValueError("The two-seed tar exceeds its 16 GiB installation resource limit.")
            entries.append(item)
        destination.mkdir(parents=True)
        for item in entries:
            output = destination.joinpath(*PurePosixPath(item.name).parts)
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(item) as source, output.open("xb") as target:
                shutil.copyfileobj(source, target, 1024**2)
            output.chmod(item.mode)
    return destination / stem


def checked_bundle(root, receipt, *, tar=False):
    metadata = read_json(root / "universal-installer.json")
    if metadata != expected_metadata(receipt):
        raise ValueError("The bundled architecture selections differ from the assembly receipt.")
    population = {"universal-installer.json"}
    inspected = {}
    for platform, expected in receipt["inputs"].items():
        seed = root / "seeds" / platform
        inspected[platform] = committed_tree(seed, expected)
        population.update("seeds/" + platform + "/" + name for name in read_json(seed / "install-manifest.json")["files"])
        population.add("seeds/" + platform + "/install-manifest.json")
    if tar:
        population.add("Install Get It Taxed.sh")
        entry = root / "Install Get It Taxed.sh"
        if entry.read_text() != builder().linux_entry(portable=True, requirements=linux_payload_requirements(receipt)) or stat.S_IMODE(entry.stat().st_mode) != 0o755:
            raise ValueError("The combined tar's native selection entry was changed.")
    actual = set()
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("The universal seed root contains a link or non-regular object.")
        if path.is_file():
            actual.add(path.relative_to(root).as_posix())
    if actual != population:
        raise ValueError("The universal root does not contain exactly the two committed native seeds.")
    return inspected


def choice_selections(raw):
    choices = plistlib.loads(raw.encode("utf-8"))
    selected = {}
    for item in choices:
        if item.get("choiceIdentifier") in {"native-x64", "native-arm64"} and item.get("choiceAttribute") == "selected":
            if item["choiceIdentifier"] in selected or type(item.get("attributeSetting")) not in (bool, int):
                raise ValueError("The native installer choice result is duplicated or not boolean.")
            value = item["attributeSetting"]
            if value not in (0, 1):
                raise ValueError("The native installer selection is not a boolean choice.")
            selected[item["choiceIdentifier"]] = bool(value)
    if set(selected) != {"native-x64", "native-arm64"} or sum(selected.values()) != 1:
        raise ValueError("The actual installer did not select exactly one supported native component.")
    return selected


def query_mac_choices(installer):
    # installer(8): -showChoicesXML emits the hierarchical presentation tree;
    # -showChoiceChangesXML emits the flat attributes parsed above.
    raw = run(["/usr/sbin/installer", "-showChoiceChangesXML", "-pkg", installer,
               "-target", "CurrentUserHomeDirectory"], capture=True)
    return choice_selections(raw), raw


def verify(args):
    host = native_host(args.platform)
    if os.getuid() == 0:
        raise ValueError("Native first-install acceptance must run as an ordinary desktop user.")
    installer = args.installer.resolve(strict=True)
    form = installer_form(installer, args.platform)
    receipt_path = (args.build_receipt or installer.parent / "universal-posix-build.json").resolve(strict=True)
    receipt = checked_assembly(receipt_path, installer, args.platform, __version__)
    installer_record = next(item for item in receipt["artifacts"] if item["name"] == installer.name)
    receipt_hash = sha256_file(receipt_path)
    output = args.demo_output.resolve()
    if output.exists():
        raise ValueError("Use a new demonstration evidence directory; an earlier outcome will not be overwritten.")
    output.parent.mkdir(parents=True, exist_ok=True)
    default_data = Path(default_data_dir())
    default_data.mkdir(parents=True, exist_ok=True)
    sentinel = default_data / ("universal-installer-proof-" + uuid.uuid4().hex + ".json")
    sentinel.write_text('{"synthetic_history":"preserve-existing-user-state","attempts":4}\n', encoding="utf-8")
    sentinel_hash = sha256_file(sentinel)
    inspected, selected, helper, domains, choice_xml = {}, {}, None, None, None
    try:
        with tempfile.TemporaryDirectory(prefix="getittaxed-universal-gate-") as temporary:
            work = Path(temporary).resolve()
            snapshot = work / installer.name
            builder().snapshot_artifact(installer, snapshot, installer_record)
            installer = snapshot
            if form in {"deb", "tar"}:
                installed = Path.home() / ".local/opt/get-it-taxed"
                if installed.exists() or installed.is_symlink():
                    raise ValueError("A user application already exists; the first-install gate will preserve it and stop.")
                if form == "deb":
                    if Path("/usr/lib/get-it-taxed").exists():
                        raise ValueError("A system seed already exists; use a fresh native installer job.")
                    if run(["dpkg-deb", "--field", installer, "Architecture"], capture=True) != "all":
                        raise ValueError("The universal Debian package is not architecture-independent.")
                    run(["sudo", "-n", "dpkg", "-i", installer])
                    seed_root = Path("/usr/lib/get-it-taxed")
                    inspected = checked_bundle(seed_root, receipt)
                    entry = Path("/usr/bin/get-it-taxed")
                    if entry.read_text() != builder().linux_entry(requirements=linux_payload_requirements(receipt)) or stat.S_IMODE(entry.stat().st_mode) != 0o755:
                        raise ValueError("The installed Debian native-selection wrapper differs from this build.")
                else:
                    seed_root = safe_tar_extract(installer, work / "tar", __version__)
                    inspected = checked_bundle(seed_root, receipt, tar=True)
                    entry = seed_root / "Install Get It Taxed.sh"
                os_name = run(["/usr/bin/uname", "-s"], capture=True)
                machine = run(["/usr/bin/uname", "-m"], capture=True)
                observed = {"x86_64": "linux-x64", "aarch64": "linux-arm64", "arm64": "linux-arm64"}.get(machine)
                if os_name != "Linux" or observed != args.platform:
                    raise ValueError("The kernel observations do not establish this gate's native Linux target.")
                selected = {"operating_system": os_name, "kernel_machine": machine, "selected_platform": observed}
            else:
                application = Path.home() / "Applications/Get It Taxed.app"
                if application.exists() or application.is_symlink():
                    raise ValueError("An application bundle already exists; use a fresh native first-install job.")
                expanded = work / "product"
                run(["/usr/sbin/pkgutil", "--expand", installer, expanded])
                selector = builder().checked_packaged_mac_selector(expanded, receipt["selector"]["sha256"])
                helper = json.loads(run([selector, "--json"], capture=True))
                if helper.get("native_arch") != host["native_arch"] or helper.get("process_arch") != host["native_arch"]:
                    raise ValueError("The actual universal installer helper did not execute natively.")
                domains = run(["/usr/sbin/installer", "-dominfo", "-pkg", installer], capture=True)
                if "CurrentUserHomeDirectory" not in domains or "LocalSystem" in domains:
                    raise ValueError("The universal macOS installer is not exclusively per-user.")
                selected, choice_xml = query_mac_choices(installer)
                if selected != {"native-x64": args.platform == "osx-x64", "native-arm64": args.platform == "osx-arm64"}:
                    raise ValueError("The actual Installer selected a different native component.")
                run(["/usr/sbin/installer", "-pkg", installer, "-target", "CurrentUserHomeDirectory"])
                installed = application / "Contents/Resources/runtime"
                if read_json(application / "Contents/Resources/universal-installer.json") != expected_metadata(receipt):
                    raise ValueError("The installed application wrapper has a different universal identity.")
                inspected[args.platform] = committed_tree(installed, receipt["inputs"][args.platform])
                entry = application / "Contents/MacOS/GetItTaxed"
            # This invocation actually creates the Linux user copy or opens the
            # macOS Installer-created bundle and displays the native desktop.
            run([entry, "--integration-test", output], timeout=300)
            run([sys.executable, ROOT / "scripts/verify_demo.py", output])
            desktop = read_json(output / "desktop-integration.json")
            snapshot = desktop.get("desktop_architecture", {})
            arch = args.platform.split("-")[1]
            if (desktop.get("native_window_opened") is not True or desktop.get("private_engine_handshake") is not True or
                    desktop.get("desktop_version") != __version__ or desktop.get("engine_hello", {}).get("version") != __version__ or
                    snapshot.get("native_arch") != arch or snapshot.get("process_arch") != arch or
                    snapshot.get("payload_platform") != args.platform or
                    "emulated" not in snapshot or snapshot["emulated"] is not (None if args.platform.startswith("linux-") else False)):
                raise ValueError("The installed desktop did not demonstrate the actual native architecture and private engine handshake.")
            code = "import json;from getittaxed.architecture import architecture_info,installed_platform;x=architecture_info();x['payload_platform']=installed_platform();print(json.dumps(x))"
            engine = json.loads(run([installed / "app/engine/runtime/bin/python3.12", "-I", "-B", "-c", code], capture=True))
            if engine.get("payload_platform") != args.platform or not matching_environment(engine, args.platform):
                raise ValueError("The installed private engine is not native for the selected payload and operating system.")
            if installed.stat().st_uid != os.getuid():
                raise ValueError("The ordinary user does not own the installed application.")
            committed = committed_tree(installed, receipt["inputs"][args.platform], exact=False)
            before = {p.relative_to(output).as_posix(): sha256_file(p) for p in output.rglob("*") if p.is_file()}
            run([entry, "--smoke-test"], timeout=100)
            if sha256_file(sentinel) != sentinel_hash or not os.access(default_data, os.W_OK):
                raise ValueError("Installer startup changed existing user data or left it unwritable.")
            if any(sha256_file(output / name) != digest for name, digest in before.items()):
                raise ValueError("Repeated installer startup changed the accepted audit fixture.")
            committed_tree(installed, receipt["inputs"][args.platform], exact=False)
    finally:
        sentinel.unlink(missing_ok=True)
    return {"schema": 1, "passed": True, "version": __version__, "platform": args.platform, "installer_form": form,
            "automatic_native_selection": True, "selection_observations": selected, "native_selector": helper,
            "advertised_installer_domains": domains, "installer_choice_changes_xml": choice_xml,
            "native_build_host": host,
            "installer_sha256": installer_record["sha256"], "assembly_receipt_sha256": receipt_hash,
            "input_portable_commitments": receipt["inputs"], "inspected_seed_populations": inspected,
            "installed_committed_population": committed, "desktop_native_architecture": snapshot,
            "private_engine_native_architecture": engine, "actual_native_window_opened": True,
            "private_engine_handshake": True, "independent_xlsx_oracle": True,
            "ordinary_user_owns_application": True, "separate_writable_user_data_preserved": True,
            "prior_audit_fixture_preserved": True, "user_chose_cpu_architecture": False,
            "desktop_integration_receipt": "desktop-integration.json in the requested demo evidence directory",
            "publisher_os_certificate_used": False, "finished_at": datetime.now(timezone.utc).isoformat()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("linux-x64", "linux-arm64", "osx-x64", "osx-arm64"), required=True)
    parser.add_argument("--installer", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--demo-output", type=Path, required=True)
    parser.add_argument("--build-receipt", type=Path)
    args = parser.parse_args(argv)
    if args.report.exists():
        raise ValueError("An earlier native installer receipt will not be overwritten.")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = verify(args)
    except Exception as error:
        args.report.write_text(json.dumps({"schema": 1, "passed": False, "platform": args.platform,
                                          "error_type": type(error).__name__, "reason": str(error)}, indent=2) + "\n")
        raise
    args.report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"passed": True, "platform": args.platform, "installer_form": result["installer_form"],
                      "automatic_native_selection": True}, sort_keys=True))


if __name__ == "__main__":
    main()
