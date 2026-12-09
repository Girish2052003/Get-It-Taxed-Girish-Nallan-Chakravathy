"""Exercise the delivery harness with tiny synthetic clients, never release bytes."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from getittaxed import architecture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
gate = importlib.import_module("verify_online_update")
windows = importlib.import_module("windows_runtime")
installer = importlib.import_module("verify_installer_architecture")
posix_portable = importlib.import_module("posix_portable")


class OnlineUpdateExecutionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.portable = self.root / "synthetic-portable.zip"
        self.portable.write_bytes(b"synthetic harness identity; not an application archive")
        self.digest = hashlib.sha256(self.portable.read_bytes()).hexdigest()
        self.installation = self.root / "installation"
        self.evidence = self.root / "delivery.json"

    def run_harness(self, *, platform="win-x86", allow_wow64=False, relabel=None):
        linux = platform.startswith("linux-")
        runtime = {"native_platform": platform if linux else "win-x64", "process_platform": platform,
                   "emulated": platform == "win-x86"}
        host_runtime = {**runtime, "emulated": None,
                        "source": "Linux uname (environment-visible kernel); running process ELF"}
        host = {"native_arch": "x64", "process_arch": platform.removeprefix("win-"),
                "emulated": platform == "win-x86"}
        real_run = subprocess.run

        def prepare_synthetic_client(portable, root, selected, version):
            self.assertEqual((portable, selected, version), (self.portable, platform, "0.4.0"))
            package = root / "app/engine/getittaxed"
            package.mkdir(parents=True, exist_ok=True)
            if linux:
                # The fixture module is synthetic, but actual Linux process
                # identity still comes from the kernel's running executable.
                executable = root / "app/engine/runtime/bin/python3.12"
                executable.parent.mkdir(parents=True, exist_ok=True)
                if not executable.exists():
                    executable.symlink_to(Path(sys.executable).resolve())
            (package / "__init__.py").write_text("__version__ = '0.4.0'\n")
            (package / "architecture.py").write_text(
                f"def architecture_info(): return {runtime!r}\n"
                f"def installed_platform(): return {platform!r}\n")
            (package / "updates.py").write_text('''from pathlib import Path
import hashlib

def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

class UpdateManager:
    def __init__(self, data, settings):
        self.data = Path(data)
        self.data.mkdir(parents=True, exist_ok=True)
        self.package = self.data / 'synthetic.gitu'
        self.package.write_bytes(b'synthetic delivery fixture')

    def check(self):
        return {'available': True, 'verified': True, 'version': '0.5.0',
                'platform': PLATFORM, 'sha256': sha256_file(self.package),
                'download_url': 'https://publisher.example/synthetic.gitu'}

    def download(self):
        return {'package_path': str(self.package), 'version': '0.5.0'}
''' + f"\nPLATFORM = {platform!r}\n")

        def execute_synthetic_private_client(command, **options):
            # Execute the real bundled probe program with a tiny fixture module.
            # Only the unavailable Windows binary/host is replaced; measured
            # architecture and final receipt validation stay in production code.
            options_for_probe = [arg for arg in command[1:] if arg != "-I"] if linux else command[1:]
            checked = real_run([sys.executable, *options_for_probe],
                               cwd=self.installation / "app/engine", **options)
            if relabel and checked.returncode == 0:
                value = json.loads(checked.stdout)
                value.update(relabel)
                checked = subprocess.CompletedProcess(command, 0, json.dumps(value), checked.stderr)
            return checked

        arguments = ["verify_online_update.py", str(self.portable), str(self.installation),
                     "https://publisher.example/feed.json", "0.5.0", str(self.evidence),
                     "--from-version", "0.4.0", "--platform", platform]
        if allow_wow64:
            arguments.append("--allow-wow64")
        self.evidence.unlink(missing_ok=True)
        with patch.object(sys, "argv", arguments), \
                patch.object(gate, "PUBLISHED_CLIENTS", {"0.4.0": {platform: {"sha256": self.digest}}}), \
                patch.object(gate, "PUBLISHED_PORTABLES", {"0.4.0": self.digest}), \
                patch.object(gate, "require_host_family"), \
                patch.object(windows, "native_process", return_value=host), \
                patch.object(installer, "prepare_portable", side_effect=prepare_synthetic_client), \
                patch.object(posix_portable, "prepare_portable", side_effect=prepare_synthetic_client), \
                patch.object(architecture, "architecture_info", return_value=host_runtime), \
                patch.object(gate.subprocess, "run", side_effect=execute_synthetic_private_client), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            gate.main()
        return json.loads(self.evidence.read_text())

    def test_explicit_x86_wow64_probe_retains_measured_non_native_receipt(self):
        with self.assertRaisesRegex(ValueError, "without emulation"):
            self.run_harness()
        self.assertFalse(self.evidence.exists())
        try:
            result = self.run_harness(allow_wow64=True)
        except SystemExit as exc:
            self.fail("The online harness rejects its explicit WOW64 option: " + str(exc))
        self.assertEqual(result["execution_mode"], "wow64_compatibility")
        self.assertIs(result["native_execution"], False)
        self.assertEqual(result["runtime_architecture"], {
            "native_platform": "win-x64", "process_platform": "win-x86", "emulated": True})
        self.assertEqual(result["old_portable_sha256"], self.digest)

    def test_native_client_keeps_native_execution_evidence(self):
        result = self.run_harness(platform="win-x64")
        self.assertEqual(result.get("execution_mode"), "native")
        self.assertIs(result.get("native_execution"), True)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Actual Linux kernel process executable")
    def test_linux_historical_client_produces_fresh_matching_abi_evidence(self):
        result = self.run_harness(platform="linux-x64")
        self.assertEqual(result["execution_mode"], "matching_linux_abi")
        self.assertIsNone(result["native_execution"])
        self.assertTrue(result["running_executable_verified"])
        self.assertEqual(result["private_runtime_sha256"], gate.sha256_file(Path(sys.executable)))
        with self.assertRaisesRegex(RuntimeError, "mislabels"):
            self.run_harness(platform="linux-x64", relabel={"native_execution": True})

    def test_outer_harness_rejects_wow64_relabelled_as_native(self):
        for change in ({"execution_mode": "native"}, {"native_execution": True}):
            with self.subTest(change=change):
                try:
                    with self.assertRaisesRegex(RuntimeError, "mislabels"):
                        self.run_harness(allow_wow64=True, relabel=change)
                except SystemExit as exc:
                    self.fail("The online harness rejects its explicit WOW64 option: " + str(exc))
                self.assertFalse(self.evidence.exists())


if __name__ == "__main__":
    unittest.main()
