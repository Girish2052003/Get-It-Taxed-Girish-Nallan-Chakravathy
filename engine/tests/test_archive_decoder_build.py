"""Pinned native decoder build admission; actual compilation is a release gate."""
import hashlib
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import rarfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import build_archive_decoder as builder


class ArchiveDecoderBuildTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="decoder-build-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def archive(self, members):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w:gz") as archive:
            for name, body, kind in members:
                entry = tarfile.TarInfo(name)
                if kind == "link":
                    entry.type = tarfile.SYMTYPE
                    entry.linkname = body.decode()
                else:
                    entry.size = len(body)
                archive.addfile(entry, io.BytesIO(body) if kind != "link" else None)
        return output.getvalue()

    def test_changed_source_archive_cannot_reach_a_compiler_or_destination(self):
        source = self.root / "unrarsrc-7.3.2.tar.gz"
        source.write_bytes(b"x" * builder.SOURCE_BYTES)
        with patch.object(builder, "require_host", return_value={}), patch.object(builder, "compile_source") as compiler:
            with self.assertRaisesRegex(ValueError, "hash"):
                builder.build_decoder(self.root / "engine", "linux-x64", archive=source)
        compiler.assert_not_called()
        self.assertFalse((self.root / "engine").exists())

    def test_source_links_escape_case_collisions_and_file_ancestors_fail_before_writing(self):
        variants = [[("unrar/../escape", b"bad", "file")], [("/unrar/absolute", b"bad", "file")],
                    [("unrar/link", b"../../escape", "link")],
                    [("unrar/same", b"one", "file"), ("unrar/SAME", b"two", "file")],
                    [("unrar/parent", b"one", "file"), ("unrar/parent/child", b"two", "file")]]
        for index, variant in enumerate(variants):
            destination = self.root / str(index)
            with self.subTest(index=index), self.assertRaises(ValueError):
                builder.extract_source(self.archive(variant), destination)
            self.assertFalse(destination.exists())

    def test_foreign_binary_is_rejected_without_executing_it(self):
        foreign = "linux-arm64" if sys.platform == "win32" else "win-arm64"
        with patch.object(builder.subprocess, "run") as launch:
            with self.assertRaisesRegex(ValueError, "native architecture"):
                builder.verify_decoder(Path(sys.executable), foreign)
        launch.assert_not_called()

    def test_compressed_fixture_and_stored_reference_are_content_pinned(self):
        self.assertEqual(builder.FIXTURE_SHA256, builder.sha256(builder.FIXTURE))
        with rarfile.RarFile(builder.FIXTURE) as archive:
            items = archive.infolist()
            self.assertEqual(["stest1.txt", "stest2.txt"], [item.filename for item in items])
            self.assertNotEqual(rarfile.RAR_M0, items[0].compress_type)
            self.assertEqual(55, items[0].compress_size)
            self.assertEqual(rarfile.RAR_M0, items[1].compress_type)
            expected = archive.read("stest2.txt")
        self.assertEqual(2048, len(expected))
        self.assertEqual(builder.MEMBER_SHA256, hashlib.sha256(expected).hexdigest())
        self.assertEqual(b"".join(f"{number:03d}\n".encode() for number in range(512)), expected)

    def test_native_banner_requires_the_pinned_version_and_exact_target_suffix(self):
        # Pinned upstream cmdmix.cpp appends _WIN_ARSTR, as defined in
        # raros.hpp, on Windows only. Binary architecture remains a separate
        # prerequisite; banner acceptance still precedes fixture extraction.
        payload = b"".join(f"{number:03d}\n".encode() for number in range(512))
        cases = (("win-x86", "PE", "x86", " x86"),
                 ("win-x64", "PE", "x64", " x64"),
                 ("win-arm64", "PE", "arm64", " ARM64"),
                 ("linux-x64", "ELF", "x64", ""))
        for target, form, architecture, suffix in cases:
            banner = "UNRAR 7.30 beta 2" + suffix + " freeware      Copyright (c) 1993-2026 Alexander Roshal"
            def execute(command, **kwargs):
                stdout = ("\r\n" + banner + "\r\n").encode() if command[-1] == "-?" else payload
                return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr=b"")
            with self.subTest(target=target), \
                    patch.object(builder, "binary_identity", return_value=(form, {architecture})), \
                    patch.object(builder.subprocess, "run", side_effect=execute):
                try:
                    observed = builder.verify_decoder(Path("synthetic-native-decoder"), target)
                except ValueError as error:
                    self.fail(f"The pinned upstream platform banner was rejected: {error}")
                self.assertEqual(banner, observed["help_banner"])
                self.assertEqual([2048, 2048], [item["bytes"] for item in observed["members"]])
        for wrong in ("UNRAR 7.30 beta 1 x64 freeware", "UNRAR 7.30 beta 2 x86 freeware",
                      "UNRAR 7.30 beta 2 freeware", "UNRAR 7.30 beta 2 x64 freewareX"):
            with self.subTest(rejected=wrong), \
                    patch.object(builder, "binary_identity", return_value=("PE", {"x64"})), \
                    patch.object(builder.subprocess, "run", return_value=subprocess.CompletedProcess(
                        [], 0, stdout=wrong.encode(), stderr=b"")):
                with self.assertRaisesRegex(ValueError, "pinned upstream version"):
                    builder.verify_decoder(Path("synthetic-native-decoder"), "win-x64")

    def test_windows_compiler_inventory_is_closed_and_targets_all_three_architectures(self):
        names = ["rar.cpp", *(f"file{index}.cpp" for index in range(41))]
        for name in names:
            (self.root / name).write_text("// Synthetic compile-file inventory; never executed.\n")
        project = self.root / "UnRAR.vcxproj"
        def write_project(extra=""):
            project.write_text('<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003"><ItemGroup>'
                               + "".join('<ClCompile Include="' + name + '"/>' for name in names)
                               + extra + "</ItemGroup></Project>")
        write_project()
        for architecture, machine in (("x86", "X86"), ("x64", "X64"), ("arm64", "ARM64")):
            command = builder.windows_command(self.root, architecture, 2)
            self.assertIn("/MT", command)
            self.assertIn("/DUNRAR", command)
            self.assertIn("/MACHINE:" + machine, command)
            self.assertEqual(set(names), {part for part in command if part.endswith(".cpp")})
        write_project('<ClCompile Include="../external.cpp"/>')
        with self.assertRaisesRegex(ValueError, "finite regular-file"):
            builder.windows_command(self.root, "arm64", 2)

    def test_native_host_gate_preserves_explicit_x86_compatibility_distinction(self):
        observed = {"system": "Windows", "native_arch": "x64", "process_arch": "x86", "emulated": True,
                    "native_platform": "win-x64", "process_platform": "win-x86"}
        with patch.object(builder, "architecture_info", return_value=observed):
            with self.assertRaises(ValueError):
                builder.require_host("win-x86")
            self.assertEqual(observed, builder.require_host("win-x86", allow_compatibility_host=True))
            with self.assertRaises(ValueError):
                builder.require_host("win-arm64", allow_compatibility_host=True)

    def test_windows_build_launches_the_compiler_resolved_in_its_selected_environment(self):
        # A real child writes the build result. Only the external toolchain is
        # substituted: its short executable name is absent from the parent PATH.
        # This catches the Windows CreateProcess search boundary, where env's
        # PATH does not control resolution of a bare executable name.
        environment = dict(os.environ, PATH=str(self.root / "selected tools"))
        command = ["getittaxed-fixture-compiler.exe", "-c",
                   "from pathlib import Path; Path('unrar.exe').write_bytes(b'compiled-fixture')"]
        def find_compiler(name, *, path=None):
            if name == "cl.exe" and path == environment["PATH"]:
                return str(Path(sys.executable).absolute())
            return None
        with patch.object(builder, "windows_environment", return_value=environment), \
                patch.object(builder, "windows_command", return_value=command), \
                patch.object(builder.shutil, "which", side_effect=find_compiler):
            try:
                output = builder.compile_source(self.root, "win-x64", 2, {"native_arch": "x64"})
            except OSError as error:
                self.fail(f"The selected compiler was not launched by its resolved path: {error}")
        self.assertEqual(self.root / "unrar.exe", output)
        self.assertEqual(b"compiled-fixture", output.read_bytes())

    def test_windows_build_rejects_a_compiler_that_disappeared_before_launch(self):
        with patch.object(builder, "windows_environment", return_value={"PATH": str(self.root)}), \
                patch.object(builder, "windows_command", return_value=[sys.executable, "-c", "pass"]), \
                patch.object(builder.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "compiler is unavailable"):
                builder.compile_source(self.root, "win-arm64", 2, {"native_arch": "arm64"})
        self.assertFalse((self.root / "obj").exists())

    def test_windows_setup_keeps_cmd_quoting_and_failure_output_private(self):
        installation = self.root / "Synthetic C++ Tools"
        setup = installation / "VC/Auxiliary/Build/vcvarsall.bat"
        setup.parent.mkdir(parents=True)
        setup.write_text("@echo off\nexit /b 1\n", encoding="ascii")
        environment = {"VSINSTALLDIR": str(installation), "VSCMD_ARG_TGT_ARCH": "",
                       "ProgramFiles(x86)": str(self.root / "absent"),
                       "ProgramFiles": str(self.root / "absent"), "COMSPEC": "cmd.exe"}
        failure = subprocess.CalledProcessError(1, "synthetic command", output="PRIVATE_ENV=synthetic value",
                                                stderr="PRIVATE_ENV=synthetic value")
        with patch.dict(os.environ, environment), patch.object(builder.subprocess, "run", side_effect=failure) as run:
            with self.assertRaisesRegex(ValueError, "could not be initialized") as caught:
                builder.windows_environment("win-x64", {"native_arch": "x64"})
        command = run.call_args.args[0]
        self.assertIsInstance(command, str)
        self.assertIn(f'/c "call "{setup}" amd64 >nul && set"', command)
        self.assertNotIn('\\"', command)
        self.assertNotIn("PRIVATE_ENV", str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)
        with patch.dict(os.environ, {**environment, "COMSPEC": 'cmd.exe" & echo injected'}), \
                patch.object(builder.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "command processor path"):
                builder.windows_environment("win-x64", {"native_arch": "x64"})
        run.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "requires the actual Windows command processor")
    def test_real_windows_spaced_batch_returns_each_target_environment(self):
        installation = self.root / "Synthetic C++ Tools"
        setup = installation / "VC/Auxiliary/Build/vcvarsall.bat"
        setup.parent.mkdir(parents=True)
        setup.write_text('@echo off\nset "PATH=%~dp0"\n'
                         'set "GETITTAXED_DECODER_PROBE=%~1"\n'
                         'set "GETITTAXED_DECODER_VALUE=literal=value with spaces"\nexit /b 0\n', encoding="ascii")
        # This sentinel is located with shutil.which; no compiler is executed.
        (setup.parent / "cl.exe").write_bytes(b"Synthetic path-resolution sentinel")
        environment = {"VSINSTALLDIR": str(installation), "VSCMD_ARG_TGT_ARCH": "",
                       "ProgramFiles(x86)": str(self.root / "absent"),
                       "ProgramFiles": str(self.root / "absent"),
                       "CL": "/synthetic", "_CL_": "/synthetic", "LINK": "/synthetic"}
        for target, native, expected in (("win-x86", "x64", "amd64_x86"),
                                         ("win-x64", "x64", "amd64"),
                                         ("win-arm64", "arm64", "arm64")):
            with self.subTest(target=target), patch.dict(os.environ, environment):
                observed = builder.windows_environment(target, {"native_arch": native})
            self.assertEqual(expected, observed["GETITTAXED_DECODER_PROBE"])
            self.assertEqual("literal=value with spaces", observed["GETITTAXED_DECODER_VALUE"])
            for name in ("CL", "_CL_", "LINK"):
                self.assertNotIn(name, observed)


if __name__ == "__main__":
    unittest.main()
