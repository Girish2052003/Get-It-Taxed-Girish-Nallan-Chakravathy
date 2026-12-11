"""Offline library admission: real import, exact population and adversarial ZIPs."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from getittaxed.intelligence.library_packs import KIND, LibraryPacks, runtime_identity
from getittaxed.intelligence import library_packs
from getittaxed.intelligence.algorithms.optional import dependencies, local_asset

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_ml_library_pack", ROOT / "scripts/build_ml_library_pack.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def archive(path, contents, *, extra=None, identity=None, mutation=None):
    identity = identity or runtime_identity()
    records = {name: {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "executable": False} for name, data in contents.items()}
    manifest = {"schema": 1, "kind": KIND, **identity, "files": records, "distributions": []}
    if mutation:
        mutation(manifest)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(path, "w") as out:
            out.writestr("manifest.json", json.dumps(manifest))
            for name, data in contents.items():
                out.writestr("site-packages/" + name, data)
            for info, data in extra or []:
                out.writestr(info, data)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class LibraryPackTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.packs = LibraryPacks(self.root / "data")

    def tearDown(self):
        self.packs.close()
        self.temporary.cleanup()

    def test_builder_import_and_real_subprocess_execution(self):
        source = self.root / "prepared"
        (source / "synthetic_ml").mkdir(parents=True)
        (source / "synthetic_ml/__init__.py").write_text("def score(values):\n    return sum(x*x for x in values)\n")
        path = self.root / "test.gitml"
        built = builder.build_pack([source], path)
        receipt = self.packs.import_pack(path, built["sha256"])
        self.assertEqual(receipt["state"], "ready")
        self.assertEqual(receipt["provenance"], "expected_sha256_verified")
        original = list(sys.path)
        self.assertEqual(dependencies(["synthetic_ml"], {"_dependency_paths": self.packs.paths()}), [])
        self.assertEqual(sys.path, original)
        code = "import sys;sys.path.extend(__import__('json').loads(sys.argv[1]));from synthetic_ml import score;print(score([3,4]))"
        process = subprocess.run([sys.executable, "-B", "-c", code, json.dumps(self.packs.paths())], capture_output=True, text=True, check=True)
        self.assertEqual(process.stdout.strip(), "25")
        self.assertEqual(self.packs.paths(), [receipt["site_packages"]])
        self.assertEqual(self.packs.import_pack(path)["id"], receipt["id"])

    def test_unchanged_pack_uses_stat_cache_and_mutation_is_rejected(self):
        path = self.root / "test.gitml"
        archive(path, {"probe.py": b"VALUE=1\n"})
        receipt = self.packs.import_pack(path)
        with patch("getittaxed.intelligence.library_packs.file_digest", side_effect=AssertionError("unchanged bytes rehashed")), \
                patch("getittaxed.intelligence.library_packs.validate_manifest", side_effect=AssertionError("unchanged manifest revalidated")):
            self.assertEqual(len(self.packs.paths()), 1)
            returned = self.packs.status()["packs"][0]
            returned["distributions"].append({"name": "untrusted caller mutation", "version": "0"})
            returned["python"]["minor"] = 0
            subsequent = self.packs.status()["packs"][0]
            self.assertEqual(subsequent["distributions"], [])
            self.assertEqual(subsequent["python"], runtime_identity()["python"])
        (Path(receipt["site_packages"]) / "probe.py").write_text("VALUE=2\n")
        self.assertEqual(self.packs.paths(), [])
        self.assertEqual(self.packs.status()["packs"][0]["state"], "invalid")

    def test_metadata_replacement_cannot_reuse_cache_by_restoring_mtime(self):
        for filename in ("manifest.json", "receipt.json"):
            with self.subTest(filename=filename), tempfile.TemporaryDirectory(dir=self.root) as isolated:
                packs = LibraryPacks(Path(isolated) / "data")
                archive_path = Path(isolated) / "test.gitml"
                archive(archive_path, {"probe.py": b"VALUE=1\n"})
                receipt = packs.import_pack(archive_path)
                path = Path(receipt["site_packages"]).parent / filename
                observed = path.stat()
                text = path.read_text()
                old_hash = hashlib.sha256(b"VALUE=1\n").hexdigest() if filename == "manifest.json" else receipt["archive_sha256"]
                replacement = path.with_suffix(".replacement")
                replacement.write_text(text.replace(old_hash, "0" * 64))
                os.utime(replacement, ns=(observed.st_atime_ns, observed.st_mtime_ns))
                replacement.replace(path)
                self.assertEqual(packs.paths(), [])

    def test_late_directory_link_invalidates_complete_population(self):
        archive_path = self.root / "test.gitml"
        archive(archive_path, {"package/probe.py": b"VALUE=1\n"})
        receipt = self.packs.import_pack(archive_path)
        payload = Path(receipt["site_packages"])
        (payload / "package").rename(payload / "moved-package")
        try:
            (payload / "package").symlink_to(payload / "moved-package", target_is_directory=True)
        except OSError:
            self.skipTest("This OS user cannot create directory links")
        self.assertEqual(self.packs.paths(), [])

    def test_windows_enumeration_metadata_cannot_replace_current_file_identity(self):
        path = self.root / "windows-metadata.gitml"
        archive(path, {"package/probe.py": b"VALUE=1\n"})
        native_scandir, observed_pass = os.scandir, 0

        @contextmanager
        def stale_enumeration(directory):
            # Windows directory listings omit file identity and can retain
            # stale NTFS metadata. The filesystem itself is unchanged here.
            nonlocal observed_pass
            observed_pass += 1
            with native_scandir(directory) as entries:
                values = []
                for entry in entries:
                    current = entry.stat(follow_symlinks=False)
                    cached = SimpleNamespace(st_dev=0, st_ino=0, st_size=current.st_size,
                        st_mtime_ns=current.st_mtime_ns - observed_pass, st_ctime_ns=0,
                        st_mode=current.st_mode, st_file_attributes=getattr(current, "st_file_attributes", 0))
                    values.append(SimpleNamespace(name=entry.name, path=entry.path,
                        stat=lambda *, follow_symlinks=False, value=cached: value))
                yield values

        windows = SimpleNamespace(**vars(os))
        windows.name, windows.scandir = "nt", stale_enumeration
        with patch.object(library_packs, "os", windows):
            receipt = self.packs.import_pack(path)
            payload = Path(receipt["site_packages"])
            _, before = self.packs._population(payload)
            _, after = self.packs._population(payload)
            self.assertEqual(before, after)
            self.assertEqual(before["package/probe.py"], library_packs.signature((payload / "package/probe.py").lstat()))
            self.assertEqual(self.packs.paths(), [str(payload)])
            (payload / "package/probe.py").write_bytes(b"VALUE=2\n")
            self.assertEqual(self.packs.paths(), [])

    def test_extra_files_and_changed_manifest_are_rejected(self):
        path = self.root / "test.gitml"
        archive(path, {"probe.py": b"VALUE=1\n"})
        receipt = self.packs.import_pack(path)
        (Path(receipt["site_packages"]) / "extra.py").write_text("VALUE=2")
        self.assertEqual(self.packs.paths(), [])
        (Path(receipt["site_packages"]) / "extra.py").unlink()
        manifest = Path(receipt["site_packages"]).parent / "manifest.json"
        manifest.write_text(manifest.read_text() + " ")
        self.assertEqual(self.packs.paths(), [])

    def test_ambiguous_manifest_and_invalid_receipt_are_rejected(self):
        path = self.root / "test.gitml"
        archive(path, {"probe.py": b"VALUE=1\n"})
        with zipfile.ZipFile(path) as incoming:
            manifest = incoming.read("manifest.json").replace(b'"schema": 1', b'"schema": 1, "schema": 1')
        with zipfile.ZipFile(path, "w") as outgoing:
            outgoing.writestr("manifest.json", manifest)
            outgoing.writestr("site-packages/probe.py", b"VALUE=1\n")
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            self.packs.import_pack(path)
        archive(path, {"probe.py": b"VALUE=1\n"})
        receipt = self.packs.import_pack(path)
        (Path(receipt["site_packages"]).parent / "receipt.json").write_text("[]")
        self.assertEqual(self.packs.paths(), [])
        self.assertEqual(self.packs.status()["packs"][0]["state"], "invalid")

    def test_wrong_archive_hash_or_member_hash_never_admitted(self):
        path = self.root / "test.gitml"
        archive(path, {"probe.py": b"VALUE=1\n"})
        with self.assertRaisesRegex(ValueError, "expected SHA-256"):
            self.packs.import_pack(path, "0" * 64)
        archive(path, {"probe.py": b"VALUE=1\n"}, mutation=lambda m: m["files"]["probe.py"].update(sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "SHA-256 commitment"):
            self.packs.import_pack(path)
        self.assertEqual(self.packs.status()["packs"], [])

    def test_traversal_startup_files_case_collisions_and_duplicates_rejected(self):
        cases = [({"../outside.py": b"x"}, None), ({"boot.pth": b"import dangerous"}, None),
                 ({"SITECUSTOMIZE.PY": b"x"}, None), ({"GetItTaxed/__init__.py": b"x"}, None),
                 ({"case.py": b"x", "CASE.py": b"y"}, None),
                 ({"same.py": b"x"}, [("site-packages/same.py", b"x")]),
                 ({"safe.py": b"x"}, [("unexpected.py", b"x")])]
        for i, (files, extra) in enumerate(cases):
            with self.subTest(case=i):
                path = self.root / f"bad-{i}.gitml"
                archive(path, files, extra=extra)
                with self.assertRaises(ValueError):
                    self.packs.import_pack(path)
        self.assertFalse((self.root / "outside.py").exists())
        self.assertEqual(self.packs.status()["packs"], [])

    def test_zip_links_and_special_files_rejected(self):
        for kind in (stat.S_IFLNK, stat.S_IFIFO):
            info = zipfile.ZipInfo("site-packages/link")
            info.create_system = 3
            info.external_attr = (kind | 0o777) << 16
            path = self.root / f"special-{kind}.zip"
            archive(path, {"safe.py": b"x"}, extra=[(info, b"outside")])
            with self.assertRaisesRegex(ValueError, "special"):
                self.packs.import_pack(path)

    def test_foreign_abi_and_native_architecture_rejected(self):
        path = self.root / "abi.gitml"
        identity = runtime_identity()
        identity["python"]["minor"] += 1
        archive(path, {"safe.py": b"x"}, identity=identity)
        with self.assertRaisesRegex(ValueError, "Python ABI"):
            self.packs.import_pack(path)
        if sys.platform.startswith("linux"):
            header = bytearray(64)
            header[:7] = b"\x7fELF\x02\x01\x01"
            struct.pack_into("<H", header, 18, 183 if runtime_identity()["platform"] == "linux-x64" else 62)
            archive(path, {"foreign.so": bytes(header)})
            with self.assertRaisesRegex(ValueError, "architecture"):
                self.packs.import_pack(path)
        self.assertEqual(self.packs.status()["packs"], [])

    def test_missing_pack_is_rejected_before_execution(self):
        with self.assertRaisesRegex(FileNotFoundError, "unavailable"):
            self.packs.import_pack(self.root / "absent.gitml")

    def test_aggregate_asset_hash_and_cache(self):
        model = self.root / "model"
        model.mkdir()
        (model / "weights.safetensors").write_bytes(b"synthetic bytes")
        files = {"weights.safetensors": hashlib.sha256(b"synthetic bytes").hexdigest()}
        expected = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        config = {"local_asset": {"path": str(model), "sha256": expected}}
        self.assertEqual(local_asset(config)[1], "content_hashes_verified")
        self.assertEqual(local_asset(config)[1], "content_hashes_verified")
        (model / "weights.safetensors").write_bytes(b"changed bytes")
        with self.assertRaisesRegex(ValueError, "aggregate SHA-256"):
            local_asset(config)


if __name__ == "__main__":
    unittest.main()
