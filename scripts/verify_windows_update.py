"""Native release gate for the installed stable launcher and private-engine recovery.

Runs only on an isolated CI installation made by packaging/build.ps1. The desktop
and engine are the actual packaged binaries, while all audits/data are synthetic.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed import __version__
from getittaxed.architecture import architecture_info, installed_platform
from getittaxed.updates import UpdateError, UpdateManager, sha256_file


def main():
    if os.name != "nt":
        raise SystemExit("Native Windows update tests require Windows.")
    root = Path(sys.argv[1]).resolve()
    evidence_path = Path(sys.argv[2]).resolve()
    app = root / "app"
    launcher = root / "GetItTaxed.Launcher.exe"
    payload_platform = installed_platform(app)
    runtime = architecture_info()
    if runtime["native_platform"] != payload_platform or runtime["process_platform"] != payload_platform or runtime["emulated"] is not False:
        raise AssertionError("This native release gate requires the tested payload's real native Windows architecture.")
    manager = UpdateManager(root / "update-test-data", DEFAULTS, install_root=root)
    manager._current_receipt(root)
    original = sha256_file(app / "engine/getittaxed/__main__.py")
    checks = []

    def run(*arguments, success=True):
        result = subprocess.run([str(launcher), *arguments], timeout=100, check=False)
        if (result.returncode == 0) != success:
            raise AssertionError(f"Launcher {arguments} returned {result.returncode}")

    architecture_path = root / "launcher-update-architecture.json"
    run("--architecture", str(architecture_path))
    launcher_architecture = json.loads(architecture_path.read_text(encoding="utf-8"))
    expected_arch = payload_platform.removeprefix("win-")
    assert launcher_architecture["native_arch"] == expected_arch
    assert launcher_architecture["process_arch"] == expected_arch
    assert launcher_architecture["emulated"] is False
    assert launcher_architecture["payload_platform"] == payload_platform

    def stage(change=None):
        staging = root / ".update-staging"
        shutil.rmtree(staging, ignore_errors=True)
        incoming = staging / "app"
        shutil.copytree(app, incoming, ignore=shutil.ignore_patterns("__pycache__", "installed-release.json"))
        if change:
            change(incoming)
        files = {"app/" + path.relative_to(incoming).as_posix(): sha256_file(path)
                 for path in sorted(incoming.rglob("*")) if path.is_file()}
        atomic_json(incoming / "installed-release.json", {"version": __version__, "platform": payload_platform, "files": files})
        manager._prepare_activation(root, incoming, rollback=False, wait_pids=[])
        return incoming

    def unchanged():
        assert sha256_file(app / "engine/getittaxed/__main__.py") == original
        assert not (root / "update-transaction.json").exists()
        run("--smoke-test")

    stage()
    run("--activate", "--no-launch")
    unchanged()
    assert (root / "rollback/GetItTaxed.Desktop.exe").is_file()
    checks.append("Complete staged version activated after real desktop/private-engine handshake")

    manager._prepare_activation(root, root / "rollback", rollback=True, wait_pids=[])
    run("--activate", "--no-launch")
    unchanged()
    checks.append("Explicit previous-version rollback passed the same installed health probe")

    stage(lambda incoming: (incoming / "engine/getittaxed/__main__.py").write_text(
        "raise RuntimeError('synthetic broken private engine')\n", encoding="utf-8"))
    run("--activate", "--no-launch", success=False)
    unchanged()
    checks.append("Initialization failure restored the previous app and private engine")

    incoming = stage()
    (incoming / "engine/getittaxed/__main__.py").write_text("changed after staging\n", encoding="utf-8")
    run("--activate", "--no-launch", success=False)
    unchanged()
    checks.append("Staged bytes changed after preparation were rejected before the app was replaced")

    incoming = stage()
    (incoming / "engine/sitecustomize.py").write_text("raise RuntimeError('unlisted staged code')\n", encoding="utf-8")
    run("--activate", "--no-launch", success=False)
    unchanged()
    checks.append("An unlisted staged executable file was rejected before application replacement")

    for interrupted_state, install_incoming in (("move_old", False), ("testing", True)):
        incoming = stage()
        backup = root / "rollback"
        shutil.rmtree(backup, ignore_errors=True)
        journal_path = root / "update-transaction.json"
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        journal["state"] = interrupted_state
        atomic_json(journal_path, journal)
        app.rename(backup)
        if install_incoming:
            incoming.rename(app)
        # This is the filesystem/journal state left by a process or power interruption.
        # The stable launcher, which remains outside both directories, must recover it.
        run("--recover-only")
        unchanged()
        checks.append(f"Restart recovered an interrupted {interrupted_state} directory transaction")

    try:
        stage(lambda incoming: (incoming / "engine/python.exe").unlink())
    except UpdateError:
        assert not (root / "update-transaction.json").exists()
        checks.append("A release without the private runtime was refused before activation")
    else:
        raise AssertionError("A private runtime was not required")

    # Keep real native binaries for all recovery cases. Changing a metadata RID
    # does not turn them into an ARM/x64 fixture; it must instead be rejected.
    incoming = stage()
    journal_path = root / "update-transaction.json"
    journal_path.unlink()
    receipt_path = incoming / "installed-release.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["platform"] = "win-arm64" if payload_platform == "win-x64" else "win-x64"
    atomic_json(receipt_path, receipt)
    try:
        manager._prepare_activation(root, incoming, rollback=False, wait_pids=[])
    except UpdateError:
        assert not journal_path.exists()
    else:
        raise AssertionError("A foreign platform manifest was accepted for activation")
    unchanged()
    checks.append("Engine rejected a foreign-platform receipt while preserving the native installed application")

    incoming = stage()
    receipt_path = incoming / "installed-release.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["platform"] = "win-arm64" if payload_platform == "win-x64" else "win-x64"
    atomic_json(receipt_path, receipt)
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    journal["manifest_sha256"] = sha256_file(receipt_path)
    atomic_json(journal_path, journal)
    run("--activate", "--no-launch", success=False)
    unchanged()
    checks.append("Stable launcher independently rejected a foreign-platform receipt even when its journal hash was changed to match")

    shutil.rmtree(root / ".update-staging", ignore_errors=True)
    atomic_json(evidence_path, {"status": "passed", "platform": sys.platform, "checks": checks,
                               "payload_platform": payload_platform, "runtime_architecture": runtime,
                               "launcher_architecture": launcher_architecture,
                               "launcher_sha256": sha256_file(launcher)})
    print(json.dumps({"native_update_checks": len(checks), "status": "passed", "evidence": str(evidence_path)}))


if __name__ == "__main__":
    main()
