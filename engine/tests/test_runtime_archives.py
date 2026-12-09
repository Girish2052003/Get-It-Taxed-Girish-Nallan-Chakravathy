"""Synthetic archive/native-header admission tests, not vendor execution evidence."""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import struct
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from engine.tests.update_fixtures import elf_header, macho_header
from getittaxed.architecture import ArchitectureError
from getittaxed.local_models import (
    LocalModelError, _REVIEWED_DARWIN_ARCHIVE, _official_runtime_asset,
    _safe_zip_path, _validate_native_runtime,
)
from getittaxed.runtime_archives import MAX_ZSTD_WINDOW_BYTES, RuntimeArchiveError, extract_runtime
from getittaxed.runtime_macho import macho_dependencies, validate_macho_dependencies


def tar_fixture(entries, *, mode="w"):
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode=mode) as archive:
        for name, kind, value in entries:
            item = tarfile.TarInfo(name)
            item.mode = 0o755 if kind == "executable" else 0o644
            if kind in {"file", "executable"}:
                item.size = len(value)
                archive.addfile(item, io.BytesIO(value))
            else:
                item.type = {"directory": tarfile.DIRTYPE, "symlink": tarfile.SYMTYPE,
                             "hardlink": tarfile.LNKTYPE, "device": tarfile.CHRTYPE}[kind]
                if kind in {"symlink", "hardlink"}:
                    item.linkname = value
                archive.addfile(item)
    result.seek(0)
    return result


def macho_image(architecture, *, libraries=(), rpaths=(), minimum=(14, 0, 0)):
    commands = []
    for kind, values in ((0xC, libraries), (0x8000001C, rpaths)):
        for value in values:
            header_size = 24 if kind == 0xC else 12
            encoded = value.encode() + b"\0"
            size = (header_size + len(encoded) + 7) // 8 * 8
            command = bytearray(size)
            struct.pack_into("<III", command, 0, kind, size, header_size)
            command[header_size:header_size + len(encoded)] = encoded
            commands.append(command)
    version = minimum[0] << 16 | minimum[1] << 8 | minimum[2]
    commands.append(struct.pack("<IIIIII", 0x32, 24, 1, version, version, 0))
    body = b"".join(commands)
    header = bytearray(macho_header(architecture))
    struct.pack_into("<II", header, 16, len(commands), len(body))
    return bytes(header) + body


class RuntimeArchiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.index = 0

    def extract(self, archive):
        self.index += 1
        output = self.root / str(self.index)
        output.mkdir()
        records = extract_runtime(archive, output, _safe_zip_path, lambda: None)
        return output, records

    def test_tar_gzip_zstandard_materialize_only_internal_file_links_and_modes(self):
        entries = [("bin/ollama", "executable", elf_header("x64")),
                   ("lib/helper", "executable", elf_header("x64")),
                   ("lib/backend.so", "symlink", "backend.so.1"),
                   ("lib/backend.so.1", "symlink", "backend.so.1.0"),
                   ("lib/backend.so.1.0", "file", elf_header("x64", b"library")),
                   ("lib/hard.so", "hardlink", "lib/backend.so.1.0")]
        import zstandard
        raw = tar_fixture(entries).getvalue()
        archives = {"tar": io.BytesIO(raw), "gzip": tar_fixture(entries, mode="w:gz"),
                    "zstandard": io.BytesIO(zstandard.ZstdCompressor().compress(raw))}
        for encoding, archive in archives.items():
            with self.subTest(encoding=encoding):
                output, records = self.extract(archive)
                self.assertEqual(len(records), 6)
                original = (output / "lib/backend.so.1.0").read_bytes()
                for name in ("backend.so", "backend.so.1", "hard.so"):
                    self.assertFalse((output / "lib" / name).is_symlink())
                    self.assertEqual((output / "lib" / name).read_bytes(), original)
                for record in records:
                    self.assertEqual(record["sha256"], hashlib.sha256((output / record["path"]).read_bytes()).hexdigest())
                if os.name != "nt":
                    self.assertEqual((output / "lib/helper").stat().st_mode & 0o777, 0o700)
                    self.assertEqual((output / "lib/backend.so").stat().st_mode & 0o777, 0o600)

    def test_real_zstandard_window_larger_than_128kib_is_decoded_with_bounded_bytes(self):
        import zstandard
        payload = b"unchanged-runtime-fixture" * 50000
        raw = tar_fixture([("bin/ollama", "executable", elf_header("x64")),
                           ("lib/ordinary-data", "file", payload)]).getvalue()
        compressed = zstandard.ZstdCompressor(level=3, write_content_size=False).compress(raw)
        window = zstandard.get_frame_parameters(compressed).window_size
        self.assertGreater(window, 128 * 1024)
        self.assertLessEqual(window, MAX_ZSTD_WINDOW_BYTES)
        output, records = self.extract(io.BytesIO(compressed))
        self.assertEqual((output / "lib/ordinary-data").read_bytes(), payload)
        receipt = next(item for item in records if item["path"] == "lib/ordinary-data")
        self.assertEqual(receipt["sha256"], hashlib.sha256(payload).hexdigest())

    def test_zstandard_large_window_and_truncated_header_fail_before_extraction(self):
        import zstandard
        raw = tar_fixture([("bin/ollama", "executable", elf_header("x64"))]).getvalue()
        compressed = bytearray(zstandard.ZstdCompressor(write_content_size=False).compress(raw))
        self.assertEqual(compressed[4] & 0x20, 0)  # Window descriptor is present.
        compressed[5] = (28 - 10) << 3  # Valid 256MiB window declaration.
        self.assertGreater(zstandard.get_frame_parameters(compressed).window_size, MAX_ZSTD_WINDOW_BYTES)
        with self.assertRaisesRegex(RuntimeArchiveError, "decoder window limit"):
            self.extract(io.BytesIO(compressed))
        with self.assertRaisesRegex(RuntimeArchiveError, "could not be decoded"):
            self.extract(io.BytesIO(b"\x28\xb5\x2f\xfd"))
        self.assertFalse(any(self.root.rglob("ollama")))

    def test_zip_preserves_helper_executable_intent_and_rejects_symbolic_links(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as output:
            for name in ("bin/ollama", "lib/llama-server"):
                item = zipfile.ZipInfo(name)
                item.external_attr = (0o100755 << 16)
                output.writestr(item, elf_header("x64"))
        output, records = self.extract(archive)
        self.assertTrue(all(item["executable"] for item in records))
        if os.name != "nt":
            self.assertTrue(os.access(output / "lib/llama-server", os.X_OK))
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as output:
            item = zipfile.ZipInfo("alias")
            item.external_attr = (0o120777 << 16)
            output.writestr(item, "outside")
        with self.assertRaises(RuntimeArchiveError):
            self.extract(archive)

    def test_repeated_exact_directory_is_allowed_but_collisions_are_rejected(self):
        output, records = self.extract(tar_fixture([
            ("lib/", "directory", None), ("lib/a", "file", b"a"), ("lib/", "directory", None)]))
        self.assertEqual(len(records), 1)
        self.assertEqual((output / "lib/a").read_bytes(), b"a")
        for entries in ([ ("lib/a", "file", b"a"), ("LIB/b", "file", b"b") ],
                        [ ("lib/a", "file", b"a"), ("lib", "file", b"b") ],
                        [ ("lib", "file", b"a"), ("lib/a", "file", b"b") ],
                        [ ("a", "file", b"a"), ("a", "file", b"b") ]):
            with self.subTest(entries=entries), self.assertRaises(RuntimeArchiveError):
                self.extract(tar_fixture(entries))

    def test_tar_links_cannot_escape_cycle_target_directory_or_target_missing_file(self):
        for entries in ([ ("a", "symlink", "../outside") ],
                        [ ("a", "hardlink", "/etc/passwd") ],
                        [ ("a", "symlink", "b"), ("b", "symlink", "a") ],
                        [ ("folder", "directory", None), ("a", "symlink", "folder") ],
                        [ ("a", "symlink", "missing") ],
                        [ ("device", "device", None) ]):
            with self.subTest(entries=entries), self.assertRaises(RuntimeArchiveError):
                self.extract(tar_fixture(entries))
        self.assertFalse((self.root / "outside").exists())

    def test_extraction_resource_budgets_include_metadata_and_materialized_links(self):
        with patch("getittaxed.runtime_archives.MAX_BYTES", 5):
            with self.assertRaisesRegex(RuntimeArchiveError, "size limit"):
                self.extract(tar_fixture([("a", "file", b"1234"), ("b", "symlink", "a")]))
        item = tarfile.TarInfo("metadata")
        item.type, item.size = tarfile.XHDTYPE, 2 * 1024**2
        with self.assertRaisesRegex(RuntimeArchiveError, "metadata"):
            self.extract(io.BytesIO(item.tobuf()))

    def test_official_selection_covers_six_native_targets_without_emulated_fallback(self):
        names = ["ollama-windows-amd64.zip", "ollama-windows-arm64.zip", "ollama-linux-amd64.tar.zst",
                 "ollama-linux-arm64.tar.zst", "ollama-darwin.tgz"]
        release = {"assets": [{"name": name, "digest": "sha256:" + str(index) * 64,
            "browser_download_url": "https://github.com/ollama/ollama/releases/download/test/" + name}
            for index, name in enumerate(names, 1)]}
        for system, prefix in (("Windows", "win"), ("Linux", "linux"), ("Darwin", "osx")):
            for architecture in ("x64", "arm64"):
                with self.subTest(system=system, architecture=architecture):
                    host = {"system": system, "native_arch": architecture, "process_arch": "x64"}
                    result = _official_runtime_asset(release, host)
                    self.assertEqual(result["platform"], prefix + "-" + architecture)
                    self.assertEqual(result["architecture"], architecture)
        for host in ({"system": "Linux", "native_arch": "riscv64"}, {"system": "Darwin", "native_arch": "unknown"}):
            with self.assertRaises(LocalModelError):
                _official_runtime_asset(release, host)

    def test_linux_header_admission_checks_every_executable_and_library(self):
        (self.root / "ollama").write_bytes(elf_header("arm64"))
        (self.root / "helper").write_bytes(elf_header("arm64"))
        records = [{"path": "ollama", "executable": True}, {"path": "helper", "executable": True}]
        host = {"system": "Linux", "native_arch": "arm64"}
        result = _validate_native_runtime(self.root, "ollama", records, host)
        self.assertEqual(result["native_files_checked"], 2)
        self.assertFalse(result["execution_verified"])
        (self.root / "helper").write_bytes(elf_header("x64"))
        with self.assertRaisesRegex(LocalModelError, "native linux-arm64"):
            _validate_native_runtime(self.root, "ollama", records, host)

    def test_macho_native_loader_references_reject_missing_foreign_or_escaping_library(self):
        (self.root / "ollama").write_bytes(macho_image("arm64", libraries=["@rpath/backend.dylib", "/usr/lib/libSystem.B.dylib"], rpaths=["@loader_path/lib"]))
        (self.root / "lib").mkdir()
        (self.root / "lib/backend.dylib").write_bytes(macho_image("arm64"))
        population = [{"path": "ollama", "architectures": ["arm64"]},
                      {"path": "lib/backend.dylib", "architectures": ["arm64"]}]
        result = validate_macho_dependencies(self.root, "ollama", population, "arm64")
        self.assertEqual(len(result["native_slice_loader_references"]), 2)
        self.assertEqual(result["minimum_macos_by_native_image"]["ollama"], [14, 0, 0])
        for reference in ("@rpath/missing.dylib", "@loader_path/../outside.dylib", "/usr/lib/../../tmp/unsafe.dylib"):
            (self.root / "ollama").write_bytes(macho_image("arm64", libraries=[reference]))
            with self.assertRaises(ArchitectureError):
                validate_macho_dependencies(self.root, "ollama", population, "arm64")

    def test_macho_malformed_load_commands_fail_and_reviewed_optional_layout_is_exact(self):
        header = bytearray(macho_header("arm64"))
        struct.pack_into("<II", header, 16, 1, 16)
        (self.root / "ollama").write_bytes(bytes(header) + struct.pack("<IIII", 0xC, 16, 100, 0))
        with self.assertRaises(ArchitectureError):
            macho_dependencies(self.root / "ollama", "arm64")
        (self.root / "ollama").write_bytes(macho_image("arm64"))
        (self.root / "backend.so").write_bytes(macho_image("x64"))
        records = [{"path": "ollama", "executable": True}, {"path": "backend.so"}]
        host = {"system": "Darwin", "native_arch": "arm64"}
        with self.assertRaises(LocalModelError):
            _validate_native_runtime(self.root, "ollama", records, host, "0" * 64)
        # This internal unit test supplies the already-verified snapshot identity;
        # manager integration separately proves archive identity cannot be swapped.
        result = _validate_native_runtime(self.root, "ollama", records, host, _REVIEWED_DARWIN_ARCHIVE)
        self.assertEqual(result["image_files_checked"], 2)
        self.assertEqual(result["native_files_checked"], 1)
        self.assertFalse(result["execution_verified"])
        self.assertTrue((self.root / "backend.so").is_file())
        (self.root / "ollama").write_bytes(macho_image("arm64", libraries=["@loader_path/backend.so"]))
        with self.assertRaisesRegex(LocalModelError, "no matching"):
            _validate_native_runtime(self.root, "ollama", records, host, _REVIEWED_DARWIN_ARCHIVE)


if __name__ == "__main__":
    unittest.main()
