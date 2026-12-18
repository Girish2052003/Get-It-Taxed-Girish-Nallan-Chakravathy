"""Release gates for two Windows payloads and their tested installer."""
import hashlib
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import verify_installer_architecture as installer
import verify_windows_090 as release
from getittaxed import __version__


class WindowsDelivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_setup_must_commit_exactly_two_64_bit_payloads(self):
        setup = self.root / "setup.exe"
        setup.write_bytes(b"synthetic installer")
        def payload(target):
            return dict(version="0.9.0", platform=target, application_files=1, archive_sha256="a"*64,
                        manifest_sha256="b"*64, launcher_sha256="c"*64)
        payloads = [payload("win-x64"), payload("win-arm64")]
        receipt = dict(schema=1, version="0.9.0", assembly_status="compiled", x86_included=False,
                       setup_sha256=installer.sha256_file(setup), payloads=payloads)
        def inspect(**overrides):
            (self.root / "universal-build.json").write_text(json.dumps({**receipt, **overrides}), encoding="utf-8")
            return installer.checked_windows_assembly(setup, x86_included=False)
        self.assertEqual(set(inspect()["input_portable_commitments"]), {"win-x64", "win-arm64"})
        for changes in (dict(payloads=payloads[:1]), dict(payloads=[payloads[0]]*2),
                        dict(payloads=payloads+[payload("win-x86")]), dict(x86_included=0),
                        dict(x86_included=True), dict(version="0.8.3")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                inspect(**changes)
        with self.assertRaisesRegex(ValueError, "x86 portables"):
            installer.validate_portable(None, "win-x86", "0.9.0")
        with self.assertRaisesRegex(ValueError, "x86 payloads"):
            (self.root / "universal-build.json").write_text(json.dumps({
                **receipt, "x86_included": True, "payloads": payloads + [payload("win-x86")]
            }), encoding="utf-8")
            installer.checked_windows_assembly(setup, x86_included=True)
        setup.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            inspect()

    def test_production_receipts_require_both_platforms_all_cases_and_all_test_groups(self):
        commit = "f"*40
        matrix = dict(commit=commit, run=12, version="0.9.0", native={"win-x64": {}, "win-arm64": {}},
                      installers={"x64-native": {}, "arm64-native": {}, "arm64-compatible-x64": {}},
                      input_sha256={})
        platforms = {target: {"skipped": {}} for target in matrix["native"]}
        matrix["platform_test_inventory"] = {"per_platform": platforms}
        def store(name, entry):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps(entry).encode()
            path.write_bytes(data)
            matrix["input_sha256"][name] = hashlib.sha256(data).hexdigest()
        def verify(**overrides):
            return release.review(self.root, {**matrix, **overrides}, commit, "12")
        tests = [dict(id=f"test_{module}.Check.test_{i}", status="passed")
                 for module, minimum in release.CHECKS.items() for i in range(minimum)]
        suite = dict(status="passed", source_unchanged=True, records_complete=True,
                     source={"git_head": commit}, tests=tests)
        engine = "V06-requirements-validation/engine-tests.json"
        store(engine, suite)
        form = dict(synthetic_only=True, displayed_native_wpf_window=True, real_private_engine=True)
        for group in release.INSTALLED.values():
            for flag in group.split():
                *prefix, name = flag.split(".")
                current = form
                for field in prefix:
                    current = current.setdefault(field, {})
                current[name] = True
        form["workspace"]["windows_personalization"]["themes_selected"] = 5
        for arch in ("x64", "arm64"):
            store(f"Windows-validation-evidence-{arch}/installed-demo/desktop-integration.json",
                  dict(desktop_architecture=dict(payload_platform="win-"+arch), desktop_version="0.9.0",
                       audit=dict(status="verified"), windows_form_bindings=form))
        self.assertEqual(verify()["status"], "passed")
        with self.assertRaises(ValueError):
            verify(native={**matrix["native"], "win-x86": {}})
        with self.assertRaises(ValueError):
            verify(installers={"x64-native": {}, "arm64-native": {}})
        with self.assertRaises(ValueError):
            verify(run=11)
        for module in release.CONTROL:
            row = next(test for test in tests if test["id"].startswith("test_" + module + "."))
            row["status"] = "skipped"
            store(engine, suite)
            with self.subTest(module=module), self.assertRaisesRegex(ValueError, module):
                verify()
            row["status"] = "passed"
            store(engine, suite)
            platforms["win-arm64"]["skipped"][row["id"]] = "platform unavailable"
            with self.subTest(module=module), self.assertRaisesRegex(ValueError, "win-arm64"):
                verify()
            platforms["win-arm64"]["skipped"].clear()
        store(engine, suite)
        # The command-line compatibility gate must check this build, while
        # the historical Python fixture above remains pinned to the original.
        receipt = self.root / "installed-assessment.json"
        output = self.root / "windows-090-checks.json"
        receipt.write_text(json.dumps({**matrix, "version": __version__}))
        cmd = [sys.executable, "-B", release.__file__, "--directory", str(self.root),
               "--commit", commit, "--run", "12", "--matrix", str(receipt), "--output", str(output)]
        stale = subprocess.run(cmd, capture_output=True, text=True)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("Incorrect installed program", stale.stderr)
        for arch in ("x64", "arm64"):
            name = f"Windows-validation-evidence-{arch}/installed-demo/desktop-integration.json"
            entry = json.loads((self.root / name).read_bytes())
            store(name, {**entry, "desktop_version": __version__})
        receipt.write_text(json.dumps({**matrix, "version": __version__}))
        candidate = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(candidate.returncode, 0, candidate.stderr)
        self.assertEqual(json.loads(output.read_bytes())["version"], __version__)
        for arch in ("x64", "arm64"):
            name = f"Windows-validation-evidence-{arch}/installed-demo/desktop-integration.json"
            entry = json.loads((self.root / name).read_bytes())
            store(name, {**entry, "desktop_version": "0.9.0"})
        desktop = "Windows-validation-evidence-arm64/installed-demo/desktop-integration.json"
        current = json.loads((self.root / desktop).read_bytes())
        current["windows_form_bindings"]["workspace"]["windows_personalization"]["assistant_pace"] = False
        store(desktop, current)
        with self.assertRaisesRegex(ValueError, "assistant_pace"):
            verify()
        (self.root / engine).write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "Changed evidence"):
            verify()
