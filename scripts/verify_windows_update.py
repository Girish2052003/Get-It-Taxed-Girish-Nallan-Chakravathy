"""Native release gate for the installed stable launcher and private-engine recovery.

Runs only on an isolated CI installation made by packaging/build.ps1. The desktop
and engine are the actual packaged binaries, while all audits/data are synthetic.
"""
from __future__ import annotations

import json
import argparse
import os
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed import __version__
from getittaxed.architecture import architecture_info, installed_platform
from getittaxed.updates import UpdateError, UpdateManager, sha256_file
from windows_runtime import require_execution
from verify_windows_signed_stage import validate_stage


def waiting_plugin(app, home):
    """Keep the bundled interpreter and its DLLs open across a signed activation."""
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, LOCALAPPDATA=str(home))
    engine = app / "engine"
    python = engine / "python.exe"
    helper = """
import json
from getittaxed.__main__ import default_data_dir
from getittaxed.assistant_connection import connect
print(json.dumps(connect(default_data_dir(), {
    "confirmed": True, "full_control": True, "share_results": False, "first_row_headings": False,
    "template_path": "", "source_path": "", "output_dir": "",
})))
"""
    setup = subprocess.run([str(python), "-B", "-E", "-X", "utf8", "-c", helper],
                           stdout=subprocess.PIPE, cwd=engine, env=env, check=True, timeout=60)
    with zipfile.ZipFile(json.loads(setup.stdout)["package"]) as archive:
        command = json.loads(archive.read("mcp.json"))["mcpServers"]["get-it-taxed"]
    assert Path(command["command"]).samefile(python) and Path(command["cwd"]).samefile(engine)
    return subprocess.Popen([command["command"], *command["args"]], cwd=engine, env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def verify_handshake(plugin):
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "activation-test", "version": "1"}}}
    plugin.stdin.write(json.dumps(hello).encode() + b"\n")
    plugin.stdin.flush()
    result = []
    reader = threading.Thread(target=lambda: result.append(plugin.stdout.readline()), daemon=True)
    reader.start()
    reader.join(60)
    if not result or not result[0]:
        raise AssertionError("The installed MCP client did not initialize before staging.")
    assert json.loads(result[0])["result"]["serverInfo"]["version"] == __version__


def main():
    if os.name != "nt":
        raise SystemExit("Native Windows update tests require Windows.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--allow-emulation", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    evidence_path = args.evidence.resolve()
    app = root / "app"
    launcher = root / "GetItTaxed.Launcher.exe"
    payload_platform = installed_platform(app)
    runtime = architecture_info()
    expected_arch = payload_platform.removeprefix("win-")
    execution_mode = require_execution(runtime, expected_arch, args.allow_emulation)
    if runtime["process_platform"] != payload_platform:
        raise AssertionError("The verification interpreter and installed application differ in architecture.")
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
    assert launcher_architecture["native_arch"] == runtime["native_arch"]
    assert launcher_architecture["process_arch"] == expected_arch
    assert launcher_architecture["emulated"] is runtime["emulated"]
    assert require_execution(launcher_architecture, expected_arch, args.allow_emulation) == execution_mode
    assert launcher_architecture["payload_platform"] == payload_platform

    signed_stage = {}

    def stage(change=None, *, authenticate=False):
        staging = root / ".update-staging"
        shutil.rmtree(staging, ignore_errors=True)
        incoming = staging / "app"
        shutil.copytree(app, incoming, ignore=shutil.ignore_patterns("__pycache__", "installed-release.json"))
        if change:
            change(incoming)
        files = {"app/" + path.relative_to(incoming).as_posix(): sha256_file(path)
                 for path in sorted(incoming.rglob("*")) if path.is_file()}
        if authenticate:
            signed_stage.update(validate_stage(incoming, payload_platform, files))
        atomic_json(incoming / "installed-release.json", {"version": __version__, "platform": payload_platform, "files": files})
        manager._prepare_activation(root, incoming, rollback=False, wait_pids=[])
        return incoming

    def unchanged():
        assert sha256_file(app / "engine/getittaxed/__main__.py") == original
        assert not (root / "update-transaction.json").exists()
        run("--smoke-test")

    from verify_plugin_activation import observe_binding
    profile = root / "update-test-data" / "paired"
    before = observe_binding(app, profile, "prepare", expected_version=__version__)

    def retained(stage):
        if observe_binding(app, profile, stage, expected_version=__version__) != before:
            raise AssertionError("Application activation changed the existing pairing.")

    with waiting_plugin(app, root / "update-test-data" / "client") as plugin:
        verify_handshake(plugin)
        stage(authenticate=True)
        journal = json.loads((root / "update-transaction.json").read_text(encoding="utf-8"))
        assert plugin.pid in journal["wait_pids"]
        run("--activate", "--no-launch")
        # A client may keep its end of stdin open through the entire update.
        assert plugin.wait(timeout=10) == 0 and not plugin.stdin.closed
    unchanged()
    assert (root / "rollback/GetItTaxed.Desktop.exe").is_file()
    retained("activated")
    checks.append("Idle packaged MCP client released the private runtime before signed activation")
    checks.append("Complete staged version activated after real desktop/private-engine handshake")

    manager._prepare_activation(root, root / "rollback", rollback=True, wait_pids=[])
    run("--activate", "--no-launch")
    unchanged()
    retained("rolled_back")
    checks.append("Explicit previous-version rollback passed the same installed health probe")

    # Simulate the bundled child exiting before its first reply. The launched
    # desktop can reconnect once, but only a real second handshake may commit.
    marker = root / "synthetic-early-engine-exit"
    def interrupt_first_handshake(incoming):
        entry = incoming / "engine/getittaxed/__main__.py"
        fixture = ("from pathlib import Path\n"
                   "marker = Path(__file__).resolve().parents[3] / 'synthetic-early-engine-exit'\n"
                   "if not marker.exists():\n"
                   "    marker.touch()\n"
                   "    raise SystemExit(1)\n")
        entry.write_bytes(fixture.encode() + entry.read_bytes())

    stage(interrupt_first_handshake)
    run("--activate", "--no-launch")
    assert marker.is_file() and not (root / "update-transaction.json").exists()
    retry_log = (root / "update-recovery.log").read_text(encoding="utf-8-sig")
    assert "Retrying the private engine once." in retry_log
    assert "Update committed after desktop/private-engine health verification" in retry_log.split("Retrying the private engine once.")[-1]
    manager._prepare_activation(root, root / "rollback", rollback=True, wait_pids=[])
    run("--activate", "--no-launch")
    unchanged()
    marker.unlink()
    checks.append("One early engine exit recovered after a fresh private engine and version handshake")

    stage(lambda incoming: (incoming / "engine/getittaxed/__main__.py").write_text(
        "raise RuntimeError('synthetic broken private engine')\n", encoding="utf-8"))
    run("--activate", "--no-launch", success=False)
    unchanged()
    retained("recovered")
    checks.append("Managed pairing and live settings survived activation, rollback and health recovery")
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

    incoming = stage()
    receipt = incoming / "installed-release.json"
    manifest = json.loads(receipt.read_bytes())
    manifest["version"] = "0.0.0" if __version__ != "0.0.0" else "0.0.1"
    atomic_json(receipt, manifest)
    journal_path = root / "update-transaction.json"
    journal = json.loads(journal_path.read_bytes())
    journal["manifest_sha256"] = sha256_file(receipt)
    atomic_json(journal_path, journal)
    run("--activate", "--no-launch", success=False)
    unchanged()
    log = (root / "update-recovery.log").read_text(encoding="utf-8-sig")
    assert "The selected release version differs from the desktop executable." in log
    checks.append("Stable launcher rejected a false version even with matching file and journal hashes")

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
    atomic_json(evidence_path, {"status": "passed", "platform": sys.platform, "checks": checks, "signed_stage": signed_stage,
                               "payload_platform": payload_platform, "runtime_architecture": runtime,
                               "execution_mode": execution_mode, "native_execution": execution_mode == "native",
                               "launcher_architecture": launcher_architecture,
                               "launcher_sha256": sha256_file(launcher)})
    print(json.dumps({"native_update_checks": len(checks), "status": "passed", "evidence": str(evidence_path)}))


if __name__ == "__main__":
    main()
