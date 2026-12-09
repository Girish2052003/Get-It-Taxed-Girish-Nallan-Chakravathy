"""Native exit-code fixtures test recovery mechanics, not application or audit acceptance.

The native deployment workflow separately runs the real Avalonia desktop and
its bundled audit engine. These tiny compiled programs isolate crash/recovery.
"""
import base64
import hashlib
import importlib.util
import json
import os
import signal
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from getittaxed import __version__
from getittaxed.architecture import architecture_info, native_payload_files
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.updates import UpdateError, UpdateManager, canonical, sha256_file
from engine.tests.update_fixtures import release_payload


REPOSITORY = Path(__file__).resolve().parents[2]
if not (REPOSITORY / "packaging").exists():
    REPOSITORY = REPOSITORY.parent


@unittest.skipIf(os.name == "nt", "Native POSIX recovery is exercised on macOS/Linux")
class PosixRecoveryLauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name).resolve()
        compiler = shutil.which("cc")
        if compiler is None:
            raise RuntimeError("POSIX recovery execution tests require the CI C toolchain")
        cls.executables = {}
        for value in (0, 1):
            source, output = cls.work / f"exit{value}.c", cls.work / f"exit{value}"
            source.write_text(f"int main(void) {{ return {value}; }}\n")
            subprocess.run([compiler, str(source), "-o", str(output)], capture_output=True, check=True, timeout=30)
            cls.executables[value] = output.read_bytes()
        spec = importlib.util.spec_from_file_location("getittaxed_posix_test_launcher", REPOSITORY / "packaging/posix/launcher.py")
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)
        cls.platform = architecture_info()["process_platform"]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=self.work)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.key = Ed25519PrivateKey.generate()
        self.public = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        bootstrap = self.root / "bootstrap"
        bootstrap.mkdir()
        shutil.copyfile(REPOSITORY / "engine/getittaxed/architecture.py", bootstrap / "native_identity.py")
        (bootstrap / "release-public-key.txt").write_text(self.public)
        (self.root / "GetItTaxed").write_text("#!/bin/sh\nexit 1\n")
        (self.root / "GetItTaxed").chmod(0o755)
        self.payload = release_payload(self.platform)
        for name in native_payload_files(self.platform):
            self.payload["app/" + name] = self.executables[0]
        for name, data in self.payload.items():
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(0o755 if name.removeprefix("app/") in native_payload_files(self.platform) else 0o644)
        self.manager = UpdateManager(self.root / "user-data", {**DEFAULTS, "updates": {"trusted_public_key": self.public}}, install_root=self.root)
        atomic_json(self.root / "manifest.json", {"version": __version__, "platform": self.platform,
                    "files": {name: hashlib.sha256(data).hexdigest() for name, data in self.payload.items()},
                    "executable_files": ["app/" + name for name in native_payload_files(self.platform)]})
        self.manager._current_receipt(self.root)
        self.launcher = self.module.RecoveryLauncher(self.root)
        self.baseline = sha256_file(self.root / "app/installed-release.json")
        (self.root / "user-data").mkdir()
        (self.root / "user-data/memory-sentinel.txt").write_text("approved memory remains separate")

    def package(self, *, failure=False):
        payload = {**self.payload, "app/release-proof.txt": b"updated application fixture"}
        if failure:
            payload["app/GetItTaxed.Desktop"] = self.executables[1]
        manifest = {"version": "9.0.0", "platform": self.platform, "files": {name: hashlib.sha256(data).hexdigest() for name, data in payload.items()},
                    "executable_files": ["app/" + name for name in native_payload_files(self.platform)]}
        archive_path = self.root / "release.gitu"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("manifest.json", canonical(manifest))
            archive.writestr("signature.ed25519", base64.b64encode(self.key.sign(canonical(manifest))))
            for name, data in payload.items():
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | (0o755 if name in manifest["executable_files"] else 0o644)) << 16
                archive.writestr(info, data)
        return archive_path

    def prepare(self, *, failure=False):
        self.manager.install(self.package(failure=failure))
        value = json.loads((self.root / "update-transaction.json").read_text())
        # Simulate owners having exited; no production wait or attempt policy is changed.
        value["wait_pids"] = []
        atomic_json(self.root / "update-transaction.json", value)
        return value

    def assert_restored(self):
        self.assertEqual(sha256_file(self.root / "app/installed-release.json"), self.baseline)
        self.assertFalse((self.root / "update-transaction.json").exists())
        self.assertFalse((self.root / "app/release-proof.txt").exists())
        self.assertEqual((self.root / "user-data/memory-sentinel.txt").read_text(), "approved memory remains separate")

    def test_native_health_activation_then_rollback_preserves_user_memory(self):
        self.prepare()
        self.launcher.activate()
        self.assertEqual((self.root / "app/release-proof.txt").read_bytes(), b"updated application fixture")
        self.assertEqual(sha256_file(self.root / "rollback/installed-release.json"), self.baseline)
        self.manager.rollback()
        value = json.loads((self.root / "update-transaction.json").read_text())
        value["wait_pids"] = []
        atomic_json(self.root / "update-transaction.json", value)
        self.launcher.activate()
        self.assert_restored()

    def test_custom_publisher_can_be_inspected_but_cannot_stage_against_a_different_bootstrap_pin(self):
        pinned = (self.root / "bootstrap/release-public-key.txt").read_bytes()
        self.key = Ed25519PrivateKey.generate()
        custom_public = base64.b64encode(self.key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.manager.public_key = custom_public
        package = self.package()
        # An installed client can inspect a custom publisher without changing
        # trust in its stable launcher. Offline publisher tooling can do so too.
        self.assertTrue(self.manager.inspect(package)["verified"])
        publisher = UpdateManager(self.root / "publisher-inspection",
            {**DEFAULTS, "updates": {"trusted_public_key": custom_public}}, inspection_platform=self.platform)
        self.assertTrue(publisher.inspect(package)["verified"])
        # Model a first update: failure must not create a baseline snapshot,
        # application stage, user-data backup or transaction journal.
        (self.root / "app/installed-release.json").unlink()

        def inventory():
            return {path.relative_to(self.root).as_posix(): (sha256_file(path), stat.S_IMODE(path.stat().st_mode))
                    for path in self.root.rglob("*") if path.is_file()}

        before = inventory()
        with self.assertRaisesRegex(UpdateError, "publisher.*installer|installer.*publisher"):
            self.manager.install(package)
        self.assertEqual(inventory(), before)
        self.assertEqual((self.root / "bootstrap/release-public-key.txt").read_bytes(), pinned)
        for relative in (".update-staging", "update-transaction.json", "user-data/update-backup", "app/installed-release.json"):
            self.assertFalse((self.root / relative).exists(), relative)

    def test_failed_native_health_restores_previous_application(self):
        self.prepare(failure=True)
        with self.assertRaisesRegex(self.module.RecoveryError, "private audit engine"):
            self.launcher.activate()
        self.launcher.recover()
        self.assert_restored()
        self.assertTrue((self.root / ".failed-update/release-proof.txt").is_file())

    def test_interrupted_rename_and_testing_restore_without_running_changed_application(self):
        for state in ("move_old", "move_new", "testing"):
            with self.subTest(state=state):
                journal = self.prepare()
                if state in ("move_new", "testing"):
                    (self.root / "app").rename(self.root / "rollback")
                if state == "testing":
                    (self.root / ".update-staging/app").rename(self.root / "app")
                    (self.root / "app/engine/runtime/bin/python3.12").unlink()
                journal["state"] = state
                atomic_json(self.root / "update-transaction.json", journal)
                self.launcher.recover()
                self.assert_restored()

    def test_changed_stage_signature_population_and_mode_fail_before_directory_switch(self):
        for mutation in ("signature", "extra", "permission"):
            with self.subTest(mutation=mutation):
                self.prepare()
                stage = self.root / ".update-staging/app"
                if mutation == "signature":
                    (stage / "installed-release.signature").write_text("invalid")
                elif mutation == "extra":
                    (stage / "unlisted.py").write_text("not a release file")
                else:
                    (stage / "GetItTaxed.Desktop").chmod(0o777)
                with self.assertRaises(self.module.RecoveryError):
                    self.launcher.activate()
                self.launcher.recover()
                self.assert_restored()

    def test_filesystem_links_cannot_substitute_a_staged_native_component(self):
        self.prepare()
        path = self.root / ".update-staging/app/GetItTaxed.Desktop"
        path.unlink()
        path.symlink_to(self.root / "app/GetItTaxed.Desktop")
        with self.assertRaisesRegex(self.module.RecoveryError, "links"):
            self.launcher.activate()
        self.launcher.recover()
        self.assert_restored()

    def test_recovery_refuses_changed_baseline_and_process_lock_is_exclusive(self):
        journal = self.prepare()
        (self.root / "app").rename(self.root / "rollback")
        (self.root / "rollback/engine/getittaxed/service.py").write_bytes(b"untrusted")
        journal["state"] = "move_new"
        atomic_json(self.root / "update-transaction.json", journal)
        with self.assertRaisesRegex(self.module.RecoveryError, "differs"):
            self.launcher.recover()
        self.assertTrue((self.root / "update-transaction.json").exists())
        with self.launcher.lock(seconds=0):
            with self.assertRaisesRegex(self.module.RecoveryError, "already running"):
                with self.module.RecoveryLauncher(self.root).lock(seconds=0):
                    self.fail("A competing updater acquired the active application lock")

    def test_native_desktop_retains_ownership_if_stable_launcher_is_killed(self):
        source, binary = self.root / "wait.c", self.root / "wait"
        source.write_text("#include <stdio.h>\n#include <unistd.h>\n"
                          "int main(int argc, char **argv) { if (argc != 2) return 2; "
                          "FILE *f = fopen(argv[1], \"w\"); if (!f) return 3; "
                          "fprintf(f, \"%d\", getpid()); fclose(f); sleep(60); return 0; }\n")
        subprocess.run([shutil.which("cc"), str(source), "-o", str(binary)], capture_output=True, check=True, timeout=30)
        desktop = self.root / "app/GetItTaxed.Desktop"
        desktop.write_bytes(binary.read_bytes())
        receipt_path = self.root / "app/installed-release.json"
        receipt = json.loads(receipt_path.read_text())
        receipt["files"]["app/GetItTaxed.Desktop"] = sha256_file(desktop)
        atomic_json(receipt_path, receipt)
        ready = self.root / "desktop.pid"
        script = ("import importlib.util,sys; from pathlib import Path; "
                  "s=importlib.util.spec_from_file_location('probe_launcher',sys.argv[1]); "
                  "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
                  "x=m.RecoveryLauncher(Path(sys.argv[2])); "
                  "sys.exit(x.start([sys.argv[3]]))")
        process = subprocess.Popen([sys.executable, "-B", "-c", script,
                                    str(REPOSITORY / "packaging/posix/launcher.py"), str(self.root), str(ready)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        child = None
        try:
            deadline = time.monotonic() + 10
            while not ready.exists():
                if process.poll() is not None or time.monotonic() > deadline:
                    self.fail("The actual native ownership fixture did not initialize")
                time.sleep(0.025)
            child = int(ready.read_text())
            process.kill()
            process.wait(timeout=5)
            os.kill(child, 0)
            with self.assertRaisesRegex(self.module.RecoveryError, "already running"):
                with self.module.RecoveryLauncher(self.root).lock(seconds=0):
                    self.fail("A second launcher acquired ownership while the first native desktop survived")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            if child is not None:
                try:
                    os.kill(child, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.stdout.close()
            process.stderr.close()
        # The descriptor belongs to the actual desktop, not a stale PID file.
        with self.module.RecoveryLauncher(self.root).lock(seconds=5):
            pass


if __name__ == "__main__":
    unittest.main()
