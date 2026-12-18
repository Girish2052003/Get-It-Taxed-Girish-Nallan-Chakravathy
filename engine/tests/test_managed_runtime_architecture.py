"""Inert PE/import fixtures; actual vendor runtime execution is a separate CI gate."""
import copy
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine.tests.test_windows_runtime_packaging import pe_fixture
from getittaxed.architecture import ArchitectureError, pe_imports
from getittaxed.local_models import LocalModelError, _prepare_windows_runtime, _validate_windows_runtime


class ManagedRuntimeArchitectureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.host = {"system": "Windows", "native_arch": "arm64", "process_arch": "arm64"}
        self.foreign_path = "lib/vcruntime140_1.dll"
        self.archive_hash = "a" * 64

    def population(self, *, imports=(), delayed=()):
        values = {"ollama.exe": pe_fixture(0xAA64, imports, delayed), self.foreign_path: pe_fixture(0x8664)}
        records = []
        for name, value in values.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
            records.append({"path": name, "sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value)})
        reviewed = {self.archive_hash: {"architecture": "arm64", "source": "https://example.invalid/synthetic.zip",
                    "path": self.foreign_path, "sha256": records[1]["sha256"], "foreign_architecture": "x64"}}
        return records, reviewed

    def test_import_metadata_reads_direct_and_delayed_tables_with_bounded_io(self):
        class Metered(io.BytesIO):
            total_read = 0
            def read(self, count=-1):
                self.assert_count(count)
                self.total_read += count
                return super().read(count)
            @staticmethod
            def assert_count(count):
                if count < 0 or count > 1024**2:
                    raise AssertionError("Unbounded PE read")
        image = Metered(pe_fixture(0xAA64, ["MSVCP140.dll"], ["VCRUNTIME140_1.dll"]))
        self.assertEqual(pe_imports(image), ["msvcp140.dll", "vcruntime140_1.dll"])
        self.assertLess(image.total_read, 8192)
        with self.assertRaises(ArchitectureError):
            pe_imports(io.BytesIO(b"MZ" + b"\0" * 20))
        malformed = bytearray(pe_fixture(0xAA64, ["MSVCP140.dll"]))
        malformed[532:552] = malformed[512:532]  # remove the terminator
        with self.assertRaisesRegex(ArchitectureError, "unterminated"):
            pe_imports(io.BytesIO(malformed))

    def test_exact_reviewed_unreferenced_extra_is_removed_and_receipted(self):
        records, reviewed = self.population()
        with patch("getittaxed.local_models._REVIEWED_WINDOWS_RUNTIME_EXTRAS", reviewed):
            result = _prepare_windows_runtime(self.root, records, self.archive_hash, self.host)
        self.assertFalse((self.root / self.foreign_path).exists())
        self.assertEqual([record["path"] for record in records], ["ollama.exe"])
        receipt = result["removed_unused_foreign_files"][0]
        self.assertEqual(receipt["archive_sha256"], self.archive_hash)
        self.assertEqual(receipt["native_import_tables_checked"], 2)
        self.assertEqual(_validate_windows_runtime(self.root, "ollama.exe", records, self.host)["architecture"], "arm64")

    def test_unknown_archive_or_changed_foreign_file_never_inherits_exclusion(self):
        records, reviewed = self.population()
        original = copy.deepcopy(records)
        with patch("getittaxed.local_models._REVIEWED_WINDOWS_RUNTIME_EXTRAS", reviewed):
            result = _prepare_windows_runtime(self.root, records, "b" * 64, self.host)
            self.assertEqual(result["removed_unused_foreign_files"], [])
            self.assertEqual(records, original)
            with self.assertRaisesRegex(LocalModelError, "requires native arm64"):
                _validate_windows_runtime(self.root, "ollama.exe", records, self.host)
            (self.root / self.foreign_path).write_bytes(pe_fixture(0x8664) + b"changed")
            with self.assertRaisesRegex(LocalModelError, "has changed"):
                _prepare_windows_runtime(self.root, records, self.archive_hash, self.host)
        self.assertTrue((self.root / self.foreign_path).exists())
        self.assertEqual(records, original)

    def test_receipt_for_a_different_build_of_the_same_extra_cannot_remove_it(self):
        records, reviewed = self.population()
        alt_hash = "b" * 64
        reviewed[alt_hash] = {**reviewed[self.archive_hash], "sha256": "c" * 64}
        with patch("getittaxed.local_models._REVIEWED_WINDOWS_RUNTIME_EXTRAS", reviewed):
            with self.assertRaisesRegex(LocalModelError, "exact file receipt"):
                _prepare_windows_runtime(self.root, records, alt_hash, self.host)
            self.assertTrue((self.root / self.foreign_path).exists())
            self.assertEqual(len(records), 2)
            self.assertFalse(_prepare_windows_runtime(self.root, records, self.archive_hash,
                             {**self.host, "native_arch": "x64"})["removed_unused_foreign_files"])
            self.assertTrue((self.root / self.foreign_path).exists())
            self.assertEqual(len(records), 2)

    def test_reviewed_04024_rejects_an_earlier_dll_from_the_same_location(self):
        # Reusing a receipt from 0.40.23 must fail before removal.
        self.foreign_path = "lib/ollama/cuda_v13/vcruntime140_1.dll"
        records, _ = self.population()
        records[1]["sha256"] = "6eb05d3990e95ce45f48e9e93651b064686c28d96a3fa1d3c466389994d3b9ce"
        archive = "e10e01b07c6d50cd744e3e4c8d0cd9e03ffc0b5e4c3c0ef810d82c6f072b7e6e"
        with self.assertRaisesRegex(LocalModelError, "exact file receipt"):
            _prepare_windows_runtime(self.root, records, archive, self.host)
        self.assertTrue((self.root / self.foreign_path).exists())
        self.assertEqual(len(records), 2)

    def test_direct_or_delayed_users_prevent_foreign_file_removal(self):
        for delayed in (False, True):
            with self.subTest(delayed=delayed):
                options = {"delayed" if delayed else "imports": ["VCRUNTIME140_1.dll"]}
                records, reviewed = self.population(**options)
                with patch("getittaxed.local_models._REVIEWED_WINDOWS_RUNTIME_EXTRAS", reviewed):
                    with self.assertRaisesRegex(LocalModelError, "still imported"):
                        _prepare_windows_runtime(self.root, records, self.archive_hash, self.host)
                self.assertTrue((self.root / self.foreign_path).exists())
                self.assertEqual(len(records), 2)


if __name__ == "__main__":
    unittest.main()
