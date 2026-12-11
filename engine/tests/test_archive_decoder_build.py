"""Pinned native decoder build admission; actual compilation is a release gate."""
import hashlib
import io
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


if __name__ == "__main__":
    unittest.main()
