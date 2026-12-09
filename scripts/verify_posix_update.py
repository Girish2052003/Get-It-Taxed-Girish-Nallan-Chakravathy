"""Real installed POSIX desktop/private-engine recovery gate using isolated test signatures.

The application version stays unchanged: this proves activation/recovery mechanics,
not an upgrade from a previously published macOS/Linux version. Only the isolated
test installation's bootstrap public key is temporarily replaced with a generated
test key. Release payloads and the production signing key are never modified.
"""
from __future__ import annotations

import argparse
import base64
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed import __version__
from getittaxed.architecture import architecture_info, installed_platform
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.updates import UpdateError, UpdateManager, canonical, sha256_file


def verify_desktop_lock_survival(root, launcher):
    """Kill the real stable launcher; its running native desktop must retain ownership."""
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    owner = subprocess.Popen([str(launcher)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment)
    child = None
    try:
        deadline = time.monotonic() + 30
        while child is None:
            if owner.poll() is not None:
                raise AssertionError("The real desktop launcher exited before its ownership probe: " + owner.stderr.read().decode(errors="replace")[-2000:])
            snapshot = subprocess.run(["ps", "-ww", "-axo", "pid=,ppid=,args="], capture_output=True, text=True, check=True, timeout=10)
            if len(snapshot.stdout) > 4 * 1024**2:
                raise AssertionError("The native process observation exceeded its bounded size")
            for line in snapshot.stdout.splitlines():
                fields = line.strip().split(None, 2)
                executable = str(root / "app/GetItTaxed.Desktop")
                if len(fields) == 3 and fields[1] == str(owner.pid) and (fields[2] == executable or fields[2].startswith(executable + " ")):
                    child = int(fields[0])
                    break
            if time.monotonic() > deadline:
                raise AssertionError("The actual native desktop process did not appear before its deadline")
            time.sleep(0.1)
        # Give the actual .NET app host time to initialize; a successful fork
        # alone does not prove that the native host retains inherited handles.
        ready = time.monotonic() + 2
        while time.monotonic() < ready:
            os.kill(child, 0)
            if owner.poll() is not None:
                raise AssertionError("The real desktop closed before the ownership interruption")
            time.sleep(0.1)
        owner.kill()
        owner.wait(timeout=10)
        os.kill(child, 0)
        descriptor = os.open(root / "update.lock", os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise AssertionError("The update lock was released while the actual native desktop survived")
        finally:
            os.close(descriptor)
        return {"actual_desktop_pid": child, "launcher_killed": True,
                "competing_update_lock_refused": True, "native_desktop_retained_inherited_lock": True}
    finally:
        if owner.poll() is None:
            owner.kill()
        owner.wait(timeout=10)
        if child is not None:
            try:
                os.killpg(child, signal.SIGKILL)
            except ProcessLookupError:
                pass
        owner.stdout.close()
        owner.stderr.close()
        descriptor = os.open(root / "update.lock", os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
        try:
            deadline = time.monotonic() + 10
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise AssertionError("The actual native desktop did not release its lock after termination")
                    time.sleep(0.1)
        finally:
            os.close(descriptor)


def verify(root, evidence):
    root, evidence = Path(root).resolve(), Path(evidence).resolve()
    if evidence.is_relative_to(root) or os.name == "nt":
        raise ValueError("Native POSIX recovery needs an isolated installation and external evidence path.")
    app, launcher = root / "app", root / "GetItTaxed"
    target, measured = installed_platform(app), architecture_info()
    if measured["native_platform"] != target or measured["process_platform"] != target or measured["emulated"] is not False:
        raise RuntimeError("Native update evidence requires the installed platform's actual native process and host.")
    if not launcher.is_file() or not (root / "install-manifest.json").is_file():
        raise ValueError("A complete installed portable payload is required for native recovery validation.")
    pin = root / "bootstrap/release-public-key.txt"
    original_pin = pin.read_bytes()
    test_key = Ed25519PrivateKey.generate()
    public = base64.b64encode(test_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode("ascii")
    manager = UpdateManager(root / "update-test-data", {**DEFAULTS, "updates": {"trusted_public_key": public}}, install_root=root)
    manager._current_receipt(root)
    baseline = (app / "installed-release.json").read_bytes()
    original = sha256_file(app / "engine/getittaxed/__main__.py")
    checks = []
    test_data = root / "update-test-data"
    test_data.mkdir(exist_ok=True)
    sentinel = test_data / "preserved-user-state.json"
    atomic_json(sentinel, {"audit_history": "synthetic same-release recovery gate", "memory": "remains in user data", "attempts": 4})
    sentinel_digest = sha256_file(sentinel)

    def memory_script(code, *arguments):
        environment = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
            environment.pop(key, None)
        result = subprocess.run(
            [str(app / "engine/runtime/bin/python3.12"), "-I", "-B", "-X", "utf8", "-c", code,
             str(test_data), str(app / "engine"), *map(str, arguments)],
            check=True, capture_output=True, text=True, timeout=30, env=environment)
        return json.loads(result.stdout)

    memory_prelude = '''import json,sys
from pathlib import Path
import getittaxed
from getittaxed.audit_memory import MemoryStore
assert Path(getittaxed.__file__).resolve().is_relative_to(Path(sys.argv[2]).resolve()), 'Memory check must use the installed engine'
memory=MemoryStore(sys.argv[1])
'''
    memory_read = '''status=memory.status()
print(json.dumps({'entry':memory.get(ident),'preferences':{key:status[key] for key in ('schema','enabled','auto_learn')}}))
'''
    expected_memory = memory_script(memory_prelude + '''memory.configure(enabled=True,auto_learn=False)
created=memory.dispatch('memory.add_mapping',{'company':'Synthetic Native Recovery Company','mapping_kind':'field','logical':'Quantity','physical':'Units'})
ident=created['id']
''' + memory_read)
    assert expected_memory["entry"]["trust"] == "user_approved"
    assert expected_memory["entry"]["payload"]["labels"] == [
        {"mapping_kind": "field", "logical": "Quantity", "physical": "Units", "schema_headers": []}]

    def memory_fingerprint():
        directory = test_data / "memory"
        return {path.relative_to(directory).as_posix(): sha256_file(path)
                for path in sorted(directory.rglob("*")) if path.is_file()}

    memory_commitment = memory_fingerprint()
    assert "memory.sqlite3" in memory_commitment
    memory_validation = {"installed_private_interpreter_used": True, "approved_entry_reopened": True,
                         "preferences": expected_memory["preferences"], "files_sha256": memory_commitment,
                         "successful_post_transaction_reads": 0}

    def run(*arguments, success=True):
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run([str(launcher), *arguments], capture_output=True, text=True, timeout=240, env=environment)
        if (result.returncode == 0) != success:
            raise AssertionError(f"Installed launcher {arguments} returned {result.returncode}: {result.stderr[-2500:]}")

    def write_receipt(incoming, manifest):
        atomic_json(incoming / "installed-release.json", manifest)
        (incoming / "installed-release.signature").write_text(base64.b64encode(test_key.sign(canonical(manifest))).decode("ascii"))

    def stage(change=None):
        staging = root / ".update-staging"
        shutil.rmtree(staging, ignore_errors=True)
        incoming = staging / "app"
        shutil.copytree(app, incoming, ignore=shutil.ignore_patterns("__pycache__", "installed-release.json", "installed-release.signature"))
        if change:
            change(incoming)
        files = {"app/" + path.relative_to(incoming).as_posix(): sha256_file(path)
                 for path in sorted(incoming.rglob("*")) if path.is_file()}
        executable = ["app/" + path.relative_to(incoming).as_posix() for path in sorted(incoming.rglob("*"))
                      if path.is_file() and path.stat().st_mode & 0o111]
        write_receipt(incoming, {"version": __version__, "platform": target, "files": files, "executable_files": executable})
        manager._prepare_activation(root, incoming, rollback=False, wait_pids=[])
        return incoming

    def unchanged():
        assert sha256_file(app / "engine/getittaxed/__main__.py") == original
        assert sha256_file(sentinel) == sentinel_digest
        assert not (root / "update-transaction.json").exists()
        run("--smoke-test")
        assert memory_fingerprint() == memory_commitment, "Native recovery changed the actual audit knowledge database"
        observed_memory = memory_script(memory_prelude + "ident=sys.argv[3]\n" + memory_read,
                                        expected_memory["entry"]["id"])
        assert observed_memory == expected_memory, "Native recovery changed approved knowledge, lineage or learning preferences"
        assert memory_fingerprint() == memory_commitment, "Reopening approved knowledge changed retained memory bytes"
        memory_validation["successful_post_transaction_reads"] += 1

    receipt = {"passed": False, "platform": target, "runtime_architecture": measured,
               "version": __version__, "same_version_activation_test": True, "published_version_upgrade_tested": False,
               "ephemeral_signing_key_used_only_in_isolated_test_installation": True, "checks": checks,
               "audit_memory_preservation": memory_validation,
               "launcher_sha256": sha256_file(launcher), "bootstrap_sha256": sha256_file(root / "bootstrap/launcher.py")}
    try:
        pin.write_text(public, encoding="ascii")
        native_path = root / "native-launcher.json"
        run("--architecture", str(native_path))
        native = json.loads(native_path.read_text())
        assert native["native_platform"] == target and native["process_platform"] == target and native["payload_platform"] == target
        assert native["emulated"] is False
        receipt["launcher_architecture"] = native
        receipt["desktop_lock_survival"] = verify_desktop_lock_survival(root, launcher)
        checks.append("Actual native desktop retained exclusive ownership after the stable launcher was killed; termination released it")
        stage()
        run("--activate", "--no-launch")
        unchanged()
        checks.append("Authenticated same-version native payload activated after actual Avalonia/private-engine health check")
        manager._prepare_activation(root, root / "rollback", rollback=True, wait_pids=[])
        run("--activate", "--no-launch")
        unchanged()
        checks.append("Explicit rollback passed the actual installed desktop/private-engine check")
        stage(lambda directory: (directory / "engine/getittaxed/__main__.py").write_text("raise RuntimeError('synthetic broken private engine')\n"))
        run("--activate", "--no-launch", success=False)
        unchanged()
        checks.append("Broken private engine caused health failure and restoration through the separate recovery runtime")
        incoming = stage()
        (incoming / "engine/getittaxed/__main__.py").write_text("changed after staging\n")
        run("--activate", "--no-launch", success=False)
        unchanged()
        checks.append("Changed staged bytes were rejected before application replacement")
        incoming = stage()
        (incoming / "engine/sitecustomize.py").write_text("unlisted staged code\n")
        run("--activate", "--no-launch", success=False)
        unchanged()
        checks.append("Unlisted application file rejected by exact population validation")
        incoming = stage()
        (incoming / "GetItTaxed.Desktop").chmod(0o777)
        run("--activate", "--no-launch", success=False)
        unchanged()
        checks.append("Unsigned executable permission changes rejected")
        incoming = stage()
        (incoming / "installed-release.signature").write_text("invalid signature")
        run("--activate", "--no-launch", success=False)
        unchanged()
        checks.append("Stable independent bootstrap rejected an invalid publisher signature")
        for state, move_new in (("move_old", False), ("testing", True)):
            incoming = stage()
            backup = root / "rollback"
            shutil.rmtree(backup, ignore_errors=True)
            journal_path = root / "update-transaction.json"
            journal = json.loads(journal_path.read_text())
            journal["state"] = state
            atomic_json(journal_path, journal)
            app.rename(backup)
            if move_new:
                incoming.rename(app)
                (app / "engine/runtime/bin/python3.12").unlink()
            run("--recover-only")
            unchanged()
            checks.append(f"Restart recovered interrupted {state} transaction without using the broken application interpreter")
        try:
            stage(lambda directory: (directory / "engine/runtime/bin/python3.12").unlink())
        except UpdateError:
            assert not (root / "update-transaction.json").exists()
        else:
            raise AssertionError("A missing private interpreter was accepted")
        checks.append("Incomplete private runtime refused before activation")
        incoming = stage()
        manifest = json.loads((incoming / "installed-release.json").read_text())
        manifest["platform"] = target.rsplit("-", 1)[0] + ("-arm64" if target.endswith("x64") else "-x64")
        write_receipt(incoming, manifest)
        journal_path = root / "update-transaction.json"
        journal = json.loads(journal_path.read_text())
        journal["manifest_sha256"] = sha256_file(incoming / "installed-release.json")
        atomic_json(journal_path, journal)
        run("--activate", "--no-launch", success=False)
        unchanged()
        checks.append("Stable bootstrap independently rejected a signed foreign-architecture receipt with a matching journal digest")
        checks.append("The installed native engine reopened identical approved audit knowledge, lineage and learning preferences after every exercised activation, rollback and recovery; database bytes remained unchanged")
        receipt["passed"] = True
    except Exception as exc:
        receipt["error"] = type(exc).__name__ + ": " + str(exc)
        raise
    finally:
        pin.write_bytes(original_pin)
        # Restore the original baseline receipt; only the isolated CI copy was
        # used for test-signed activations, never a distributable archive.
        if (app / "engine/getittaxed/__main__.py").is_file() and sha256_file(app / "engine/getittaxed/__main__.py") == original:
            (app / "installed-release.json").write_bytes(baseline)
            (app / "installed-release.signature").unlink(missing_ok=True)
        evidence.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(evidence, receipt)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installation", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    result = verify(args.installation, args.evidence)
    print(json.dumps({"passed": result["passed"], "native_update_checks": len(result["checks"]), "platform": result["platform"]}))
