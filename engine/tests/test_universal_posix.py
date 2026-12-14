"""Synthetic package/selector contracts; these tests are not native OS acceptance."""

import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from getittaxed import __version__
from getittaxed.architecture import native_payload_files
from engine.tests.update_fixtures import elf_header, macho_header

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from posix_portable import REQUIRED, inspect_portable, prepare_portable, sha256_file


def load(name, relative):
    specification = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


BUILD = load("getittaxed_universal_builder_tests", "packaging/build-universal-posix.py")
GATE = load("getittaxed_universal_gate_tests", "scripts/verify_universal_posix.py")
POSIX_BUILD = load("getittaxed_posix_builder_tests", "packaging/build-posix.py")


def linux_execution_fixture(digest):
    return {
        "execution_mode": "matching_linux_abi", "native_execution": None, "running_executable_verified": True,
        "private_runtime_sha256": digest,
        "runtime_architecture": {"native_platform": "linux-x64", "process_platform": "linux-x64",
                                 "emulated": None, "source": "Linux uname (environment-visible kernel); running process ELF"},
    }


class UniversalPosixTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def portable(self, platform):
        # Structural binary headers deliberately cannot execute. Native gates
        # consume real build outputs and independently launch both processes.
        body = {name: b"synthetic metadata fixture" for name in REQUIRED - {"manifest.json", "install-manifest.json"}}
        body["bootstrap/install_user.py"] = b"synthetic installer fixture"
        body["app/engine/getittaxed/__init__.py"] = ('__version__ = "' + __version__ + '"\n').encode()
        body["app/engine/getittaxed/release-platform.txt"] = (platform + "\n").encode()
        family, arch = platform.split("-")
        if family == "linux":
            body["app/GetItTaxed.png"] = (ROOT / "branding/GetItTaxed.png").read_bytes()
        header = elf_header if family == "linux" else macho_header
        for name in native_payload_files(platform):
            body["app/" + name] = header(arch)
        body["bootstrap/runtime/bin/python3.12"] = header(arch)
        executable = {"app/" + name for name in native_payload_files(platform)} | {"GetItTaxed", "bootstrap/runtime/bin/python3.12"}
        app = {"version": __version__, "platform": platform,
               "files": {name: hashlib.sha256(value).hexdigest() for name, value in body.items() if name.startswith("app/")},
               "executable_files": sorted(name for name in executable if name.startswith("app/"))}
        body["manifest.json"] = json.dumps(app).encode()
        installation = {"schema": 1, "version": __version__, "platform": platform,
                        "files": {name: hashlib.sha256(value).hexdigest() for name, value in body.items()},
                        "executable_files": sorted(executable)}
        body["install-manifest.json"] = json.dumps(installation).encode()
        path = self.root / (platform + ".zip")
        with zipfile.ZipFile(path, "w") as archive:
            for name, value in body.items():
                item = zipfile.ZipInfo(name)
                item.create_system = 3
                item.external_attr = (stat.S_IFREG | (0o755 if name in executable else 0o644)) << 16
                archive.writestr(item, value)
        return path

    def test_native_build_receipt_must_match_exact_portable_and_complete_native_gate(self):
        portable = self.portable("linux-x64")
        receipt = {"platform": "linux-x64", "version": __version__, "private_engine_native_execution": None,
                   **linux_execution_fixture(hashlib.sha256(elf_header("x64")).hexdigest()),
                   "native_desktop_and_installer_gate": True, "release_acceptance_complete": True,
                   "artifacts": [{"name": portable.name, "bytes": portable.stat().st_size, "sha256": sha256_file(portable)}]}
        path = self.root / "receipt.json"
        for change in (None, "prepared_only", "wrong_platform", "wrong_version", "bytes", "hash", "duplicate",
                       "wrong_runtime_digest", "fallback_process", "legacy", "overclaim"):
            value = copy.deepcopy(receipt)
            if change == "prepared_only": value["release_acceptance_complete"] = False
            if change == "wrong_platform": value["platform"] = "linux-arm64"
            if change == "wrong_version": value["version"] = "0.0.0"
            if change == "bytes": value["artifacts"][0]["bytes"] += 1
            if change == "hash": value["artifacts"][0]["sha256"] = "0" * 64
            if change == "duplicate": value["artifacts"].append(value["artifacts"][0])
            if change == "wrong_runtime_digest": value["private_runtime_sha256"] = "0" * 64
            if change == "fallback_process": value["runtime_architecture"]["source"] = "interpreter file ELF"
            if change == "legacy":
                for key in linux_execution_fixture(""):
                    value.pop(key)
                value["private_engine_native_execution"] = True
            if change == "overclaim": value["private_engine_native_execution"] = True
            path.write_text(json.dumps(value))
            with self.subTest(change=change):
                if change is None:
                    result = BUILD.checked_build_receipt(path, portable, "linux-x64", __version__)
                    self.assertEqual(result["portable"]["sha256"], sha256_file(portable))
                else:
                    with self.assertRaises(ValueError):
                        BUILD.checked_build_receipt(path, portable, "linux-x64", __version__)

    def test_build_probe_rejects_file_only_observation_and_wrong_running_digest(self):
        executable = self.root / "python3.12"
        executable.write_bytes(elf_header("x64"))
        evidence = linux_execution_fixture(sha256_file(executable))
        with patch.object(POSIX_BUILD, "run", return_value=json.dumps(evidence)):
            self.assertEqual(POSIX_BUILD.probe_linux_interpreter(executable, "linux-x64"), evidence)
        invalid = copy.deepcopy(evidence)
        invalid["runtime_architecture"]["source"] = "Linux uname (environment-visible kernel); interpreter file ELF"
        with patch.object(POSIX_BUILD, "run", return_value=json.dumps(invalid)), self.assertRaisesRegex(RuntimeError, "process ABI"):
            POSIX_BUILD.probe_linux_interpreter(executable, "linux-x64")
        with patch.object(POSIX_BUILD, "run", return_value=json.dumps({**evidence, "private_runtime_sha256": "0" * 64})), self.assertRaisesRegex(RuntimeError, "differs from"):
            POSIX_BUILD.probe_linux_interpreter(executable, "linux-x64")

    def test_macos_build_receipt_keeps_native_confirmation(self):
        portable = self.portable("osx-arm64")
        path = self.root / "mac-receipt.json"
        receipt = {"platform": "osx-arm64", "version": __version__, "private_engine_native_execution": True,
                   "native_desktop_and_installer_gate": True, "release_acceptance_complete": True,
                   "artifacts": [{"name": portable.name, "bytes": portable.stat().st_size, "sha256": sha256_file(portable)}]}
        path.write_text(json.dumps(receipt))
        BUILD.checked_build_receipt(path, portable, "osx-arm64", __version__)

    def test_artifact_snapshot_rejects_changed_or_growing_input_before_any_execution(self):
        source = self.root / "artifact.zip"
        source.write_bytes(b"Exact previously tested archive bytes")
        expected = {"bytes": source.stat().st_size, "sha256": sha256_file(source)}
        target = self.root / "owned.zip"
        BUILD.snapshot_artifact(source, target, expected)
        self.assertEqual(source.read_bytes(), target.read_bytes())
        target.write_bytes(b"Existing user-owned file must survive refusal")
        with self.assertRaises(FileExistsError):
            BUILD.snapshot_artifact(source, target, expected)
        self.assertEqual(target.read_bytes(), b"Existing user-owned file must survive refusal")
        for value in (b"Changed archive", b"Longer changed archive" * 10):
            source.write_bytes(value)
            destination = self.root / "refused.zip"
            with self.assertRaises(ValueError): BUILD.snapshot_artifact(source, destination, expected)
            self.assertFalse(destination.exists())

    @unittest.skipIf(os.name == "nt", "Native POSIX permission semantics require POSIX")
    def test_both_exact_seed_populations_and_architectures_are_checked(self):
        base = self.root / "bundle"
        inputs = {}
        for platform in ("linux-x64", "linux-arm64"):
            portable = self.portable(platform)
            inputs[platform] = prepare_portable(portable, base / "seeds" / platform, platform, __version__)
            self.assertEqual(inputs[platform], inspect_portable(portable, platform, __version__))
        metadata = {"schema": 1, "version": __version__, "operating_system": "linux", "selection": "automatic_native",
                    "inputs": inputs, "native_build_receipts": {}}
        (base / "universal-installer.json").write_text(json.dumps(metadata))
        self.assertEqual(set(GATE.checked_bundle(base, metadata)), {"linux-x64", "linux-arm64"})
        for mode in ("bytes", "permission", "extra"):
            with self.subTest(mode=mode):
                root = self.root / mode
                shutil.copytree(base, root)
                target = root / "seeds/linux-arm64/app/engine/getittaxed/service.py"
                if mode == "bytes": target.write_bytes(b"changed")
                if mode == "permission": target.chmod(0o755)
                if mode == "extra": (root / "unexpected").write_text("unlisted")
                with self.assertRaises(ValueError): GATE.checked_bundle(root, metadata)
        with self.assertRaises(ValueError):
            prepare_portable(self.portable("linux-x64"), self.root / "wrong-target", "linux-arm64", __version__)

    def test_mac_distribution_exclusively_selects_one_per_user_native_component(self):
        document = ET.fromstring(BUILD.mac_distribution(__version__))
        options = document.find("options")
        self.assertEqual(set(options.attrib["hostArchitectures"].split(",")), {"x86_64", "arm64"})
        self.assertEqual(options.attrib["customize"], "never")
        self.assertEqual(document.find("domains").attrib,
                         {"enable_anywhere": "false", "enable_currentUserHome": "true", "enable_localSystem": "false"})
        self.assertEqual(document.find("installation-check").attrib["script"], "installationAllowed()")
        self.assertEqual(document.find("volume-check/allowed-os-versions/os-version").attrib["min"], "14.0")
        self.assertEqual({choice.attrib["id"] for choice in document.findall("choice")}, {"native-x64", "native-arm64"})
        for architecture in ("x64", "arm64"):
            choice = next(choice for choice in document.findall("choice") if choice.attrib["id"] == "native-" + architecture)
            self.assertEqual(choice.attrib["selected"], "nativeSelected('" + architecture + "')")
            self.assertEqual((choice.attrib["visible"], choice.attrib["enabled"]), ("false", "false"))

    @staticmethod
    def universal_selector_header():
        # Structural only: the native gate must run the real compiled helper.
        return (struct.pack(">II", 0xcafebabe, 2) +
                struct.pack(">IIIII", 0x01000007, 0, 48, 32, 0) +
                struct.pack(">IIIII", 0x0100000c, 0, 80, 32, 0) +
                macho_header("x64") + macho_header("arm64"))

    @unittest.skipIf(os.name == "nt", "The product executable mode is a POSIX contract")
    def test_actual_product_must_contain_exact_executable_selector_in_scripts(self):
        content = self.universal_selector_header()
        expected = hashlib.sha256(content).hexdigest()
        for variant in ("correct", "resources_only", "changed", "single_slice", "nonexecutable", "extra", "linked"):
            with self.subTest(variant=variant):
                expanded = self.root / variant
                scripts = expanded / ("Resources" if variant == "resources_only" else "Scripts")
                scripts.mkdir(parents=True)
                target = scripts / BUILD.SELECTOR_NAME
                target.write_bytes(macho_header("x64") if variant == "single_slice" else content)
                target.chmod(0o644 if variant == "nonexecutable" else 0o755)
                if variant == "changed": target.write_bytes(content + b"changed")
                if variant == "extra": (scripts / "unlisted-helper").write_bytes(content)
                if variant == "linked":
                    outside = self.root / "linked-outside"
                    target.rename(outside)
                    target.symlink_to(outside)
                if variant == "correct":
                    self.assertEqual(BUILD.checked_packaged_mac_selector(expanded, expected), target)
                else:
                    with self.assertRaises(ValueError):
                        BUILD.checked_packaged_mac_selector(expanded, expected)

    @unittest.skipIf(os.name == "nt", "The product executable mode is a POSIX contract")
    def test_mac_producer_uses_scripts_and_reopens_emitted_product_before_success(self):
        work, output = self.root / "work", self.root / "artifacts"
        work.mkdir()
        output.mkdir()
        for arch in ("x64", "arm64"):
            (work / ("pkg-root-" + arch) / "Applications/Get It Taxed.app/Contents/Resources/runtime").mkdir(parents=True)
        content = self.universal_selector_header()
        expected = hashlib.sha256(content).hexdigest()
        native = {"native_arch": "arm64", "process_arch": "arm64"}
        def compile_fixture(scripts, _work):
            target = scripts / BUILD.SELECTOR_NAME
            target.write_bytes(content)
            target.chmod(0o755)
            return {"sha256": expected}
        def execute(command, *, capture=False, timeout=600):
            if command[0] == "pkgbuild" and "--analyze" in command:
                Path(command[-1]).write_bytes(plistlib.dumps([]))
            elif command[0] == "productbuild":
                self.assertIn("--scripts", command)
                self.assertNotIn("--resources", command)
                self.assertEqual(command[command.index("--scripts") + 1], work / "Scripts")
                Path(command[-1]).write_bytes(b"non-native synthetic product")
            elif command[:2] == ["/usr/sbin/pkgutil", "--expand"]:
                shutil.copytree(work / "Scripts", Path(command[-1]) / "Scripts")
            elif command[-1] == "--json":
                self.assertEqual(Path(command[0]), work / "emitted-product/Scripts" / BUILD.SELECTOR_NAME)
                return json.dumps(native)
        with patch.object(BUILD, "compile_mac_selector", side_effect=compile_fixture), \
                patch.object(BUILD, "run", side_effect=execute) as commands, \
                patch.object(BUILD, "architecture_info", return_value={**native, "emulated": False}):
            _, receipt = BUILD.assemble_macos(work, output, __version__, {})
        self.assertTrue(receipt["packaged_selector"]["actual_product_expanded"])
        self.assertEqual(receipt["packaged_selector"]["sha256"], expected)
        self.assertEqual(receipt["packaged_selector"]["build_host_execution"], native)
        self.assertTrue(any(call.args[0][:2] == ["/usr/sbin/pkgutil", "--expand"] for call in commands.call_args_list))

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("dpkg-deb"), "Requires Linux dpkg-deb")
    def test_native_installers_share_the_manifest_icon_and_reject_mismatched_branding(self):
        seed, output = self.root / "seed", self.root / "native"
        output.mkdir()
        prepare_portable(self.portable("linux-x64"), seed, "linux-x64", __version__)
        artifacts = POSIX_BUILD.package_linux(seed, output, __version__, "x64", "2.28")
        installed = self.root / "deb"
        subprocess.run(["dpkg-deb", "--extract", artifacts["deb"], installed], check=True, timeout=30)
        icon = (ROOT / "branding/GetItTaxed.png").read_bytes()
        self.assertEqual((installed / "usr/share/icons/hicolor/256x256/apps/org.getittaxed.png").read_bytes(), icon)
        self.assertEqual((installed / "usr/lib/get-it-taxed/app/GetItTaxed.png").read_bytes(), icon)
        with tarfile.open(artifacts["tar"]) as archive:
            path = next(name for name in archive.getnames() if name.endswith("/payload/app/GetItTaxed.png"))
            with archive.extractfile(path) as image:
                self.assertEqual(image.read(), icon)
        (seed / "app/GetItTaxed.png").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "icon"):
            POSIX_BUILD.stage_shortcut(self.root / "untrusted", seed)

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("dpkg-deb"), "Actual Debian archive assembly requires Linux dpkg-deb")
    def test_real_deb_and_tar_assembly_preserve_both_structural_fixture_populations(self):
        stage, output = self.root / "stage", self.root / "artifacts"
        output.mkdir()
        inputs = {}
        for platform in ("linux-x64", "linux-arm64"):
            inputs[platform] = prepare_portable(self.portable(platform), stage / "usr/lib/get-it-taxed/seeds" / platform,
                                               platform, __version__)
        metadata = {"schema": 1, "version": __version__, "operating_system": "linux", "selection": "automatic_native",
                    "inputs": inputs, "native_build_receipts": {}}
        artifacts, detail = BUILD.assemble_linux(stage, output, __version__, metadata,
                                                {"linux-x64": {"required_glibc_minimum": "2.28"},
                                                 "linux-arm64": {"required_glibc_minimum": "2.34"}})
        self.assertEqual(detail["required_glibc_minimum"], "2.34")
        deb = next(path for path in artifacts if path.suffix == ".deb")
        architecture = subprocess.run(["dpkg-deb", "--field", deb, "Architecture"], capture_output=True, text=True, check=True)
        self.assertEqual(architecture.stdout.strip(), "all")
        extracted = self.root / "deb-extracted"
        subprocess.run(["dpkg-deb", "--extract", deb, extracted], check=True, timeout=30)
        self.assertEqual(set(GATE.checked_bundle(extracted / "usr/lib/get-it-taxed", metadata)), set(inputs))
        self.assertEqual((extracted / "usr/bin/get-it-taxed").read_text(),
                         BUILD.linux_entry(requirements={"linux-x64": "2.28", "linux-arm64": "2.34"}))
        desktop = extracted / "usr/share/applications/org.getittaxed.desktop"
        image = (ROOT / "branding/GetItTaxed.png").read_bytes()
        self.assertIn("Icon=org.getittaxed", desktop.read_text().splitlines())
        self.assertEqual((extracted / "usr/share/icons/hicolor/256x256/apps/org.getittaxed.png").read_bytes(), image)
        tar = next(path for path in artifacts if path.name.endswith(".tar.gz"))
        tar_root = GATE.safe_tar_extract(tar, self.root / "tar-extracted", __version__)
        receipt = {**metadata, **detail}
        self.assertEqual(set(GATE.checked_bundle(tar_root, receipt, tar=True)), set(inputs))
        for platform in inputs:
            for bundle in (extracted / "usr/lib/get-it-taxed", tar_root):
                self.assertEqual((bundle / "seeds" / platform / "app/GetItTaxed.png").read_bytes(), image)
        # Both archives use the verified installer to register the private copy.
        install = load("getittaxed_user_shortcut_test", "packaging/posix/install_user.py")
        home, data = self.root / "home", self.root / "data"
        target = home / "Get It Taxed"
        install.install(tar_root / "seeds/linux-x64", target)
        with patch.dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(data)):
            install.register_user_entry(target)
            install.register_user_entry(target)
        entry = (data / "applications/org.getittaxed.desktop").read_text().splitlines()
        self.assertIn(f'Exec="{target / "GetItTaxed"}"', entry)
        self.assertIn(f'Icon={target / "app/GetItTaxed.png"}', entry)
        self.assertEqual((target / "app/GetItTaxed.png").read_bytes(), image)
        for required in (None, {}, {"linux-x64": "2.28"}, {"linux-x64": "2.28", "linux-arm64": None},
                         {"linux-x64": "2.28", "linux-arm64": "2.27"}):
            with self.subTest(required=required), self.assertRaises(ValueError):
                GATE.checked_bundle(tar_root, {**receipt, "payload_glibc_requirements": required}, tar=True)
        # These tiny headers are intentionally nonexecutable; no native result
        # or release acceptance receipt is produced by this structure test.

    @unittest.skipUnless(shutil.which("node"), "Actual JavaScript evaluation requires Node")
    def test_actual_distribution_javascript_fails_closed_on_probe_and_observation_errors(self):
        cases = [(10, {}, "x64"), (20, {}, "arm64"), (70, {}, "unknown"), (None, {}, "unknown"), (0, {}, "unknown"),
                 (10, {"hw.optional.arm64": 1}, "unknown"), (10, {"sysctl.proc_translated": 1}, "unknown"),
                 (10, {"hw.cputype": 16777228}, "unknown"), (20, {"hw.optional.arm64": 2}, "unknown"),
                 (20, {"hw.cputype": 16777223, "sysctl.proc_translated": 1}, "arm64")]
        program = '''const input=JSON.parse(process.argv[1]);
var my={result:{}};
var system={run:(name,arg)=>{if(name!=="GetItTaxedNativeSelector"||arg!=="--select")throw Error("Unexpected invocation");return input.code;},
sysctl:name=>input.observations[name],log:()=>{}};
''' + BUILD.mac_selection_script() + '''
const allowed=installationAllowed(); console.log(JSON.stringify({selection:nativeSelection(),allowed,
x64:nativeSelected('x64'),arm64:nativeSelected('arm64'),result:my.result}));'''
        for code, observations, expected in cases:
            with self.subTest(code=code, observations=observations):
                result = subprocess.run([shutil.which("node"), "-e", program, json.dumps({"code": code, "observations": observations})],
                                        capture_output=True, text=True, check=True, timeout=20)
                actual = json.loads(result.stdout)
                self.assertEqual(actual["selection"], expected)
                self.assertEqual(actual["allowed"], expected != "unknown")
                self.assertEqual(int(actual["x64"]) + int(actual["arm64"]), int(expected != "unknown"))
                if expected == "unknown": self.assertEqual(actual["result"]["type"], "Fatal")

    @unittest.skipUnless(os.name != "nt" and shutil.which("cc"), "Compile the exact pure classifier on a POSIX C compiler")
    def test_compiled_native_classifier_preserves_errno_and_translation_distinctions(self):
        # The production selector exposes no synthetic-observation command.
        # This separately compiled unit harness only calls its pure classifier.
        source = self.root / "classify.c"
        source.write_text('#define GETITTAXED_SELECTOR_UNIT\n#include ' + json.dumps(str(ROOT / "packaging/posix/macos-native-selector.c")) + '''
struct test_case {struct observation cpu,arm,translated,capable; int process,expected;};
int main(void) {
 struct test_case cases[] = {
  {{7,0},{0,ENOENT},{0,ENOENT},{1,0},10,10},
  {{16777223,0},{0,0},{0,0},{0,ENOENT},10,10},
  {{16777228,0},{1,0},{0,0},{0,ENOENT},20,20},
  {{16777223,0},{1,0},{1,0},{0,ENOENT},10,20},
  {{16777223,0},{0,ENOENT},{1,0},{0,ENOENT},10,20},
  {{7,0},{0,ENOENT},{0,ENOENT},{0,0},10,70},
  {{7,0},{0,ENOENT},{0,ENOENT},{1,EPERM},10,70},
  {{16777223,0},{0,EPERM},{0,ENOENT},{0,ENOENT},10,70},
  {{16777223,0},{0,ENOENT},{0,EIO},{0,ENOENT},10,70},
  {{16777223,EPERM},{0,ENOENT},{0,ENOENT},{0,ENOENT},10,70},
  {{16777223,0},{0,0},{1,0},{0,ENOENT},10,70},
  {{16777228,0},{1,0},{1,0},{0,ENOENT},20,70},
  {{16777223,0},{0,0},{0,0},{0,ENOENT},20,70},
  {{16777228,0},{2,0},{0,0},{0,ENOENT},20,70}
 };
 unsigned count=sizeof(cases)/sizeof(cases[0]);
 for(unsigned i=0;i<count;i++) {
  struct test_case t=cases[i];
  if(select_native(t.cpu,t.arm,t.translated,t.capable,t.process)!=t.expected) return 1;
 }
 printf("%u\\n",count); return 0;
}
''')
        binary = self.root / "classify"
        subprocess.run([shutil.which("cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", source, "-o", binary], check=True, timeout=30)
        result = subprocess.run([binary], check=True, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.stdout.strip(), "14")

    @unittest.skipIf(os.name == "nt", "The Linux shell selector is exercised on POSIX")
    def test_shell_kernel_selection_has_no_unknown_architecture_fallback(self):
        observation = self.root / "uname-fixture"
        observation.write_text('#!/bin/sh\ncase "$1" in -s) printf "%s\\n" "$GIT_TAXED_TEST_OS";; -m) printf "%s\\n" "$GIT_TAXED_TEST_MACHINE";; *) exit 1;; esac\n')
        observation.chmod(0o755)
        elf = self.root / "elf-fixture"
        elf.write_text('#!/bin/sh\nprintf "%s\\n" "$GIT_TAXED_TEST_ELF"\n')
        elf.chmod(0o755)
        libc = self.root / "libc-fixture"
        libc.write_text('#!/bin/sh\nprintf "%s\\n" "$GIT_TAXED_TEST_LIBC"\n')
        libc.chmod(0o755)
        script = self.root / "select.sh"
        script.write_text('set -eu\n' + BUILD.linux_selection_code().replace("/usr/bin/uname", str(observation))
                          .replace("/usr/bin/od", str(elf)).replace("/usr/bin/getconf", str(libc)) + 'printf "%s\\n" "$git_taxed_platform"\n')
        cases = [("Linux", "x86_64", 62, 2, "glibc 2.36", "linux-x64"),
                 ("Linux", "aarch64", 183, 2, "glibc 2.36", "linux-arm64"),
                 ("Linux", "arm64", 183, 2, "glibc 2.36", "linux-arm64"),
                 ("Linux", "x86_64", 3, 1, "glibc 2.36", None),
                 ("Linux", "aarch64", 40, 1, "glibc 2.36", None),
                 ("Linux", "aarch64", 62, 2, "glibc 2.36", None),
                 ("Linux", "riscv64", 243, 2, "glibc 2.36", None),
                 ("Linux", "x86_64", 62, 2, "glibc 2.17", None),
                 ("Linux", "x86_64", 62, 2, "musl 1.2.5", None),
                 ("Linux", "x86_64", 62, 2, "glibc 2..36", None),
                 ("Linux", "unknown", 62, 2, "glibc 2.36", None),
                 ("Darwin", "x86_64", 62, 2, "glibc 2.36", None)]
        for system, machine, cpu, bits, libc_version, expected in cases:
            header = bytearray(20)
            header[:7] = b"\x7fELF" + bytes((bits, 1, 1))
            struct.pack_into("<H", header, 18, cpu)
            result = subprocess.run(["/bin/sh", script], capture_output=True, text=True,
                                    env={**os.environ, "GIT_TAXED_TEST_OS": system, "GIT_TAXED_TEST_MACHINE": machine,
                                         "GIT_TAXED_TEST_ELF": " ".join(map(str, header)), "GIT_TAXED_TEST_LIBC": libc_version}, timeout=10)
            with self.subTest(system=system, machine=machine, cpu=cpu, libc=libc_version):
                self.assertEqual(result.returncode, 0 if expected else 64)
                self.assertEqual(result.stdout.strip(), expected or "")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Actual procfs/libc selection requires Linux")
    def test_actual_linux_userland_selection_preserves_launcher_arguments(self):
        from getittaxed.architecture import architecture_info
        info = architecture_info()
        if info["process_platform"] not in {"linux-x64", "linux-arm64"}:
            self.skipTest("No established universal payload for this test host")
        script = self.root / "native-select.sh"
        script.write_text('set -eu\n' + BUILD.linux_selection_code() + 'printf "%s\\n" "$git_taxed_platform" "$@"\n')
        args = ["--integration-test", "space and Å", "--literal=$HOME"]
        result = subprocess.run(["/bin/sh", script, *args], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [info["process_platform"], *args])

    def test_actual_installer_choice_output_requires_one_exact_native_selection(self):
        for values in ((True, False), (False, True), (False, False), (True, True)):
            records = [{"choiceIdentifier": "native-" + arch, "choiceAttribute": "selected", "attributeSetting": value}
                       for arch, value in zip(("x64", "arm64"), values)]
            raw = plistlib.dumps(records).decode()
            if sum(values) == 1:
                self.assertEqual(GATE.choice_selections(raw), {"native-x64": values[0], "native-arm64": values[1]})
            else:
                with self.assertRaises(ValueError): GATE.choice_selections(raw)
        records.append(records[0])
        with self.assertRaises(ValueError): GATE.choice_selections(plistlib.dumps(records).decode())

    def test_native_choice_query_requests_flat_changes_and_retains_exact_output(self):
        installer = self.root / "GetItTaxed.pkg"
        records = [{"choiceIdentifier": "native-" + arch, "choiceAttribute": "selected", "attributeSetting": value}
                   for arch, value in (("x64", False), ("arm64", True))]
        raw = plistlib.dumps(records).decode("utf-8")
        with patch.object(GATE, "run", return_value=raw) as execute:
            selected, captured = GATE.query_mac_choices(installer)
        execute.assert_called_once_with(["/usr/sbin/installer", "-showChoiceChangesXML", "-pkg", installer,
                                        "-target", "CurrentUserHomeDirectory"], capture=True)
        self.assertEqual(selected, {"native-x64": False, "native-arm64": True})
        self.assertEqual(captured, raw)
        hierarchical = [{"choiceIdentifier": "native-arm64", "choiceIsSelected": True, "childItems": []}]
        with patch.object(GATE, "run", return_value=plistlib.dumps(hierarchical).decode("utf-8")):
            with self.assertRaises(ValueError): GATE.query_mac_choices(installer)

    def test_tar_links_escape_collisions_and_unknown_forms_are_rejected(self):
        stem = f"GetItTaxed-{__version__}-Linux-Universal"
        for index, name in enumerate((stem + "/../outside", "/absolute", stem + "/linked")):
            path = self.root / f"bad-{index}.tar.gz"
            with tarfile.open(path, "w:gz") as archive:
                item = tarfile.TarInfo(name)
                item.mode = 0o755
                if index == 2:
                    item.type, item.linkname = tarfile.SYMTYPE, "outside"
                    archive.addfile(item)
                else:
                    item.size = 1
                    archive.addfile(item, io.BytesIO(b"x"))
            with self.assertRaises(ValueError): GATE.safe_tar_extract(path, self.root / f"rejected-{index}", __version__)
            self.assertFalse((self.root / f"rejected-{index}").exists())
        self.assertEqual(GATE.installer_form("native.tar.gz", "linux-arm64"), "tar")
        with self.assertRaises(ValueError): GATE.installer_form("native.pkg", "linux-x64")
        with self.assertRaises(ValueError): GATE.installer_form("native.deb", "osx-arm64")


if __name__ == "__main__":
    unittest.main()
