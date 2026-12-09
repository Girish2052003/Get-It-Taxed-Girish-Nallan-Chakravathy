"""Verify same-release delivery with the actual current native bundled client.

This is inspection/delivery acceptance, never a same-version upgrade. The outer
harness is standard-library-only; signature and update operations run inside the
released private Python environment, without importing this checkout's engine.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit


PLATFORMS = ("win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64", "osx-x64", "osx-arm64")
LINUX_ABI_MODE = "matching_linux_abi"


def execution_mode(runtime, expected_platform, allow_wow64=False, *, allow_preparation=False):
    source = runtime.get("source")
    observed_linux_process = (expected_platform.startswith("linux-")
                              and "emulated" in runtime and runtime["emulated"] is None
                              and isinstance(source, str) and source.endswith("; running process ELF"))
    prefix = "detected_" if allow_preparation and expected_platform == "linux-arm32" else ""
    if (runtime.get(prefix + "native_platform") == expected_platform
            and runtime.get(prefix + "process_platform") == expected_platform
            and (runtime.get("emulated") is False or observed_linux_process)):
        return LINUX_ABI_MODE if expected_platform.startswith("linux-") else "native"
    if (allow_wow64 and expected_platform == "win-x86" and runtime.get("native_platform") == "win-x64"
            and runtime.get("process_platform") == "win-x86" and runtime.get("emulated") is True):
        return "wow64_compatibility"
    raise RuntimeError("Distribution evidence is missing target process ABI measurements or explicitly authorized x86-on-x64 compatibility.")


def native_execution_verdict(mode):
    """Report unknown host execution for an environment-scoped Linux ABI."""
    return None if mode == LINUX_ABI_MODE else mode == "native"


def private_interpreter(workspace, platform):
    return Path(workspace) / ("app/engine/python.exe" if platform.startswith("win-") else "app/engine/runtime/bin/python3.12")


def require_host_family(target):
    if target.startswith("win-") and os.name != "nt":
        raise RuntimeError("Native distribution acceptance requires an actual Windows host.")
    if target.startswith("linux-") and not sys.platform.startswith("linux"):
        raise RuntimeError("Native distribution acceptance requires an actual Linux host.")
    if target.startswith("osx-") and sys.platform != "darwin":
        raise RuntimeError("Native distribution acceptance requires an actual macOS host.")


def sha256_file(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def linux_running_executable_digest(interpreter):
    executable = Path("/proc/self/exe")
    if not executable.samefile(interpreter):
        raise RuntimeError("The kernel's running executable is not the committed bundled interpreter.")
    return sha256_file(executable)


def verify_linux_abi_evidence(result, platform, *, require_current_observation=False, allow_preparation=False):
    runtime = result.get("runtime_architecture", {})
    if (execution_mode(runtime, platform, allow_preparation=allow_preparation) != LINUX_ABI_MODE
            or require_current_observation and runtime["emulated"] is not None
            or result.get("execution_mode") != LINUX_ABI_MODE
            or result.get("native_execution", False) is not None
            or result.get("running_executable_verified") is not True
            or not isinstance(result.get("private_runtime_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", result["private_runtime_sha256"])):
        raise RuntimeError("Linux ABI evidence mislabels execution or omits executed-binary identity.")


def public_https(value):
    if not isinstance(value, str):
        raise ValueError("Distribution verification requires a public HTTPS URL.")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Distribution verification requires a public HTTPS URL without embedded credentials.")
    return value


def bundled_probe(workspace, expected_platform, expected_version, *, feed=None, offline_package=None, allow_wow64=False):
    """Called only by the actual private interpreter extracted from the release."""
    import httpx
    import getittaxed
    import getittaxed.updates as updates
    from getittaxed.architecture import architecture_info, installed_platform

    require_host_family(expected_platform)
    runtime = architecture_info()
    mode = execution_mode(runtime, expected_platform, allow_wow64)
    if getittaxed.__version__ != expected_version:
        raise RuntimeError("The actual bundled version differs from the release under inspection.")
    if installed_platform() != expected_platform:
        raise RuntimeError("The actual bundled payload differs from the selected architecture.")
    workspace = Path(workspace)
    package_directory = (workspace / "app/engine/getittaxed").resolve()
    if not Path(updates.__file__).resolve().is_relative_to(package_directory):
        raise RuntimeError("The updater module was not imported from the actual extracted private runtime.")
    interpreter = private_interpreter(workspace, expected_platform)
    if not Path(sys.executable).samefile(interpreter):
        raise RuntimeError("Distribution inspection is not running through the actual bundled interpreter.")
    runtime_digest = linux_running_executable_digest(interpreter) if mode == LINUX_ABI_MODE else sha256_file(interpreter)
    settings = {"network_mode": "online" if feed else "offline", "allow_remote_ai": False,
                "updates": {"manifest_url": public_https(feed) if feed else ""}}
    manager = updates.UpdateManager(workspace / "delivery-data", settings)
    result = {"passed": False, "verification_only": True, "upgrade_performed": False,
              "client_version": getittaxed.__version__, "release_version": expected_version,
              "platform": expected_platform, "runtime_architecture": runtime,
              "execution_mode": mode, "native_execution": native_execution_verdict(mode),
              "private_runtime_sha256": runtime_digest,
              "client_module_sha256": sha256_file(updates.__file__), "checks": []}
    if mode == LINUX_ABI_MODE:
        result["running_executable_verified"] = True
        verify_linux_abi_evidence(result, expected_platform, require_current_observation=True)
    if feed:
        selected = manager.check()
        if (selected.get("verified") is not True or selected.get("version") != expected_version
                or selected.get("platform") != expected_platform or selected.get("available") is not False):
            raise RuntimeError("The real current client did not select the expected signed same-release platform entry.")
        address = public_https(selected["download_url"])
        target = workspace / ("delivery-" + expected_platform + ".gitu")
        temporary = target.with_suffix(".part")
        try:
            # download() intentionally offers only newer versions. Reuse the
            # actual bundled client's guarded HTTP transport for read-only
            # same-version distribution inspection; no version/availability
            # field is modified, and install()/activation is never invoked.
            with httpx.Client(timeout=120, follow_redirects=False, trust_env=False) as client:
                with manager._get(client, address) as response:
                    total = 0
                    with temporary.open("xb") as output:
                        for chunk in response.iter_bytes():
                            total += len(chunk)
                            if total > 2 * 1024 ** 3:
                                raise RuntimeError("The public update exceeds the client download resource budget.")
                            output.write(chunk)
            digest = sha256_file(temporary)
            if digest != selected["sha256"]:
                raise RuntimeError("Actual HTTPS download bytes differ from the selected signed release hash.")
            inspected = manager.inspect(temporary)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        result.update(mode="online_current_release_inspection", feed_url=feed, download_url=address,
                      newer_update_available=selected["available"], sha256=digest, package_bytes=target.stat().st_size)
        result["checks"].extend([
            "Actual bundled current client selected and authenticated its platform entry from the public HTTPS feed",
            "Actual client guarded HTTP transport downloaded the public HTTPS package and checked the signed archive hash",
        ])
    else:
        if offline_package is None:
            raise ValueError("An offline package is required when no feed is supplied.")
        target = Path(offline_package)
        inspected = manager.inspect(target)
        result.update(mode="offline_current_release_inspection", sha256=sha256_file(target), package_bytes=target.stat().st_size)
        result["checks"].append("Actual bundled client inspected the local signed package with offline network policy")
    if (inspected.get("verified") is not True or inspected.get("compatible") is not True
            or inspected.get("version") != expected_version or inspected.get("platform") != expected_platform):
        raise RuntimeError("The actual client rejected package identity, signature or architecture compatibility.")
    if getittaxed.__version__ != expected_version or installed_platform() != expected_platform:
        raise RuntimeError("Read-only distribution inspection changed the running release identity.")
    if (workspace / "update-transaction.json").exists():
        raise RuntimeError("Distribution inspection unexpectedly prepared an installation transaction.")
    result.update(passed=True, version_after=getittaxed.__version__, authenticated_files=inspected["files"])
    result["checks"].extend([
        "Actual bundled updater authenticated the package manifest, every application file and native architecture anchors",
        "Same-version inspection left the installed version unchanged and prepared no update transaction",
    ])
    return result


def verify_result(result, expected_platform, expected_version, online, allow_wow64=False):
    if not isinstance(result, dict) or result.get("passed") is not True:
        raise RuntimeError("The actual bundled client did not report successful distribution inspection.")
    if any(result.get(key) != expected_version for key in ("client_version", "release_version", "version_after")):
        raise RuntimeError("Distribution evidence must retain the actual same-version identity.")
    if result.get("platform") != expected_platform or result.get("verification_only") is not True or result.get("upgrade_performed") is not False:
        raise RuntimeError("Distribution evidence cannot relabel a platform or claim a same-version upgrade.")
    runtime = result.get("runtime_architecture", {})
    measured = execution_mode(runtime, expected_platform, allow_wow64)
    mode_reported = result.get("execution_mode", "native")
    execution_reported = result.get("native_execution", True)
    if measured == LINUX_ABI_MODE:
        if mode_reported == LINUX_ABI_MODE:
            verify_linux_abi_evidence(result, expected_platform, require_current_observation=True)
            if not isinstance(result.get("client_module_sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", result["client_module_sha256"]):
                raise RuntimeError("Distribution evidence mislabels Linux ABI execution or omits executed-binary identity.")
        elif not (mode_reported == "native" and execution_reported is True and runtime.get("emulated") is False
                  and "running_executable_verified" not in result):
            raise RuntimeError("Distribution evidence mislabels Linux ABI execution as native-host acceptance.")
    elif mode_reported != measured or execution_reported is not (measured == "native"):
        raise RuntimeError("Distribution evidence mislabels compatibility execution as native OS acceptance.")
    mode = "online_current_release_inspection" if online else "offline_current_release_inspection"
    if result.get("mode") != mode or (online and result.get("newer_update_available") is not False):
        raise RuntimeError("Distribution evidence has an inconsistent verification mode.")
    if not isinstance(result.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", result["sha256"]):
        raise RuntimeError("Distribution evidence is missing the actual package digest.")
    if type(result.get("package_bytes")) is not int or result["package_bytes"] <= 0:
        raise RuntimeError("Distribution evidence is missing the actual package size.")


def verify_distribution(portable, workspace, evidence, *, platform, version, feed=None, offline_package=None, allow_wow64=False):
    require_host_family(platform)
    if bool(feed) == bool(offline_package):
        raise ValueError("Choose exactly one public feed or offline package.")
    if feed:
        public_https(feed)
    # Structural identity/path helpers need only the standard library. Actual
    # update/provider modules are loaded solely by the released private Python
    # probe below, which independently checks each module's installed origin.
    if platform.startswith("win-"):
        from verify_installer_architecture import prepare_portable
        from windows_runtime import native_process, require_execution
        require_execution(native_process(), platform.removeprefix("win-"), allow_wow64 and platform == "win-x86")
    else:
        from posix_portable import prepare_portable
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
        from getittaxed.architecture import architecture_info
        execution_mode(architecture_info(), platform)
    portable, workspace, evidence = Path(portable).resolve(), Path(workspace).absolute(), Path(evidence).absolute()
    if evidence.is_relative_to(workspace):
        raise ValueError("Distribution evidence must be outside the isolated application workspace.")
    prepared = prepare_portable(portable, workspace, platform, version)
    offline_hash = sha256_file(offline_package) if offline_package else None
    pinned = Path(__file__).resolve().parents[1] / "engine/getittaxed/release-public-key.txt"
    if (workspace / "app/engine/getittaxed/release-public-key.txt").read_text(encoding="ascii").strip() != pinned.read_text(encoding="ascii").strip():
        raise RuntimeError("The bundled application does not contain the pinned publisher public key.")
    manifest = json.loads((workspace / "manifest.json").read_text(encoding="utf-8"))
    interpreter = private_interpreter(workspace, platform)
    command = [str(interpreter), *( [] if platform.startswith("win-") else ["-I"] ), "-B", str(Path(__file__).resolve()),
               "--bundled-probe", str(workspace), "--platform", platform, "--version", version]
    command += ["--feed", feed] if feed else ["--offline-package", str(Path(offline_package).resolve())]
    if allow_wow64:
        command.append("--allow-wow64")
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    completed = subprocess.run(command, cwd=workspace, env=environment, capture_output=True, text=True, timeout=600, check=False)
    if completed.returncode:
        raise RuntimeError("The actual current bundled client failed distribution inspection: " + completed.stderr[-4000:])
    result = json.loads(completed.stdout.strip().splitlines()[-1])
    if platform.startswith("linux-") and result.get("execution_mode") != LINUX_ABI_MODE:
        raise RuntimeError("New Linux distribution measurements require the matching-ABI receipt format.")
    verify_result(result, platform, version, bool(feed), allow_wow64)
    if result.get("client_module_sha256") != manifest["files"]["app/engine/getittaxed/updates.py"]:
        raise RuntimeError("Distribution inspection did not execute the portable's committed updater module.")
    if result.get("private_runtime_sha256") != manifest["files"][interpreter.relative_to(workspace).as_posix()]:
        raise RuntimeError("Distribution inspection did not execute the portable's committed private interpreter.")
    package = workspace / ("delivery-" + platform + ".gitu") if feed else Path(offline_package)
    digest = sha256_file(package)
    if digest != result["sha256"] or package.stat().st_size != result["package_bytes"] or (offline_hash and digest != offline_hash):
        raise RuntimeError("Distribution package bytes changed or differ from the actual client's inspected receipt.")
    actual = {"app/" + path.relative_to(workspace / "app").as_posix(): sha256_file(path)
              for path in (workspace / "app").rglob("*") if path.is_file()}
    if actual != manifest["files"] or (workspace / "update-transaction.json").exists():
        raise RuntimeError("Read-only distribution inspection changed the installed application population.")
    result.update(portable_sha256=prepared["archive_sha256"], portable_manifest_sha256=prepared["manifest_sha256"],
                  application_unchanged=True)
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    return result


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    probe = len(sys.argv) > 1 and sys.argv[1] == "--bundled-probe"
    if probe:
        parser.add_argument("--bundled-probe", dest="workspace", type=Path, required=True)
    else:
        parser.add_argument("portable", type=Path)
        parser.add_argument("workspace", type=Path, help="New isolated extraction/verification directory")
        parser.add_argument("evidence", type=Path)
    parser.add_argument("--platform", choices=PLATFORMS, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--allow-wow64", action="store_true", help="Explicitly verify x86 execution on x64 Windows without a native 32-bit OS claim")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--feed")
    mode.add_argument("--offline-package", type=Path)
    return probe, parser.parse_args()


if __name__ == "__main__":
    probe, args = arguments()
    if probe:
        result = bundled_probe(args.workspace, args.platform, args.version, feed=args.feed, offline_package=args.offline_package, allow_wow64=args.allow_wow64)
    else:
        result = verify_distribution(args.portable, args.workspace, args.evidence, platform=args.platform,
                                     version=args.version, feed=args.feed, offline_package=args.offline_package, allow_wow64=args.allow_wow64)
    print(json.dumps(result, sort_keys=True))
