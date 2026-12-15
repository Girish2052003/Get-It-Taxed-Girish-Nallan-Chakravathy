"""Synthetic nested archive and extracted-folder financial acceptance."""
import json
from pathlib import Path
import struct
import tempfile
import time
import unittest
import zipfile
import zlib

from openpyxl import Workbook, load_workbook

from getittaxed.catalog_proof import verify_catalog
from getittaxed.service import Application
from getittaxed.sources import index_sources, inventory_fingerprint, verify_inventory_integrity
from getittaxed.workspace_discovery import index_roots


def rar_bytes(name, data):
    # RAR 4 stored member. Paths on the wire use backslashes, rarfile
    # returns slashes, and the native Windows selector expects backslashes.
    def header(kind, flags, body):
        payload = struct.pack("<BHH", kind, flags, 7 + len(body)) + body
        return struct.pack("<H", zlib.crc32(payload) & 65535) + payload

    label = name.replace("/", "\\").encode("ascii")
    info = struct.pack("<IIBIIBBHI", len(data), len(data), 2, zlib.crc32(data),
                       0x50210000, 20, 0x30, len(label), 32)
    return (b"Rar!\x1a\x07\x00" + header(0x73, 0, bytes(6)) +
            header(0x74, 0x8000, info + label) + data + header(0x7b, 0, b""))


class ExtractedCopies(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        self.member = "Set A/Another level/Transactions.json"
        self.raw = self.source / self.member
        self.raw.parent.mkdir(parents=True)
        self.data = json.dumps([{"Amount": "4.50"}, {"Amount": "2.25"}, {"Amount": "4.50"}]).encode()
        self.raw.write_bytes(self.data)
        self.cache = self.root / "cache"

    def bundle(self, name=None):
        with zipfile.ZipFile(self.source / "Set A.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(name or self.member, self.data)

    def test_saved_excel_values_from_both_representations(self):
        self.bundle()
        self.assert_saved_totals()

    def assert_saved_totals(self):
        template = self.root / "master.xlsx"
        book = Workbook()
        book.active["A1"] = "Write sum of Amount in B5"
        book.active["A2"] = "Write count of rows in B6"
        book.save(template)
        app = Application(self.root / "app")
        try:
            run = app.start(dict(template_path=str(template), source_path=str(self.source),
                                 output_dir=str(self.root / "out"), execution_mode="deterministic",
                                 guided_output=True))["run_id"]
            until = time.monotonic() + 90
            while run in app.active and time.monotonic() < until:
                time.sleep(.05)
            record = app.record(run)
            self.assertEqual("verified", record["status"], str(record.get("issues"))[:500])
            self.assertEqual(1, record["summary"]["source_tables"])
            delivered = load_workbook(record["result_workbook"], data_only=True)
            self.assertEqual([11.25, 3], [delivered["Sheet"][cell].value for cell in ("B5", "B6")])
            delivered.close()
        finally:
            app.shutdown()

    def test_root_relative_and_explicit_directory_paths_are_proved_across_roots(self):
        self.bundle(self.member.split("/", 1)[1])
        more = self.root / "other"
        more.mkdir()
        (more / self.raw.name).write_bytes(self.data)
        inventory = index_roots([self.source, more], self.cache)
        self.assertEqual(2, len(inventory["tables"]))
        self.assertTrue(inventory["files"][0]["extracted_copy"])
        verify_inventory_integrity(inventory, require_current_reader=True)
        inventory["files"][1]["path"] = "R1/elsewhere.json"
        inventory["sha256"] = inventory_fingerprint(inventory["files"], inventory["errors"], inventory["index_version"])
        inventory["tables"][0]["path"] = "R1/elsewhere.json"
        with self.assertRaisesRegex(ValueError, "extracted copy"):
            verify_inventory_integrity(inventory)

    def test_changed_or_partial_extraction_blocks_totals(self):
        self.bundle()
        self.raw.write_bytes(b'[{"Amount":"999.99"}]')
        inventory = index_sources(self.source, self.cache)
        self.assertEqual("processing_failure", inventory["files"][0]["status"])
        self.assertIn("one complete copy", inventory["errors"][0]["message"])
        verify_catalog(inventory)
        self.raw.write_bytes(self.data)
        with zipfile.ZipFile(self.source / "Set A.zip", "a") as archive:
            archive.writestr("Set A/missing.json", self.data)
        inventory = index_sources(self.source, self.cache)
        self.assertEqual("processing_failure", inventory["files"][0]["status"])
        self.assertEqual(1, len(inventory["tables"]))

    def test_same_bytes_in_distinct_locations_are_not_deduplicated(self):
        self.bundle("transactions.json")
        inventory = index_sources(self.source, self.cache)
        verify_catalog(inventory)
        self.assertEqual(2, len(inventory["tables"]))

    def bundled_rar(self):
        archive = self.source / "Set A.rar"
        archive.write_bytes(rar_bytes(self.member, self.data))
        self.raw.unlink()
        inventory = index_sources(self.source, self.cache)
        self.assertEqual([], inventory["errors"])
        self.assertEqual("Set A.rar!/" + self.member, inventory["tables"][0]["path"])
        verify_catalog(inventory)
        self.raw.write_bytes(self.data)
        self.assert_saved_totals()


if __name__ == "__main__":
    # Run explicitly with each packaged Windows interpreter and its own decoder.
    import multiprocessing
    multiprocessing.freeze_support()
    result = unittest.TextTestRunner(verbosity=2).run(ExtractedCopies("bundled_rar"))
    raise SystemExit(0 if result.wasSuccessful() else 1)
