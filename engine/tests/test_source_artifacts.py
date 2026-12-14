"""Generated deliveries and SQLite stores are not a second input population."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
import zipfile

from openpyxl import Workbook

from getittaxed import sources
from scripts.universal_acceptance import configure, host, run_audit, save_template


class ArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        base = Path(temp.name)
        fresh = base / "facts"
        fresh.mkdir()
        (fresh / "records.json").write_text('[{"Amount":"20.25"},{"Amount":"19.75"}]', encoding="utf-8")
        book = Workbook()
        book.active["A1"] = "Write sum of Amount in C4"
        master = base / "master.xlsx"
        save_template(book, master)
        with host(base / "state") as call:
            configure(call)
            record = run_audit(call, {"source": fresh, "template": master}, base / "publication", "deterministic")
        if record["status"] != "verified":
            raise AssertionError(record["status"])
        cls.report = Path(record["reports"][0])
        cls.cache = base / "retained-cache"
        sources.index_sources(fresh, cls.cache)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "incoming"
        self.src.mkdir()
        self.fresh = self.src / "fresh.json"
        self.fresh.write_text('[{"Amount":"3.25"}]', encoding="utf-8")

    def index(self, **kw):
        inventory = sources.index_sources(self.src, self.src / "active-cache", **kw)
        sources.verify_inventory_integrity(inventory, require_current_reader=True)
        self.files = {f["path"]: f for f in inventory["files"]}
        self.tables = {t["path"] for t in inventory["tables"]}
        return inventory

    def test_prior_delivery_and_cache_mixed_with_new_inputs(self):
        delivery = self.src / "not a special path"
        shutil.copytree(self.report.parent, delivery)
        copy = self.src / "prior database"
        shutil.copytree(self.cache, copy)
        for directory in (delivery, copy, copy / "shards"):
            shutil.copyfile(self.fresh, directory / "actual.json")
        before = {p: p.read_bytes() for p in self.src.rglob("*") if p.is_file()}
        inventory = self.index()
        self.assertEqual([], inventory["errors"])
        self.assertEqual({"fresh.json", "not a special path/actual.json", "prior database/actual.json",
                          "prior database/shards/actual.json"}, self.tables)
        self.assertTrue(all(not name.startswith("active-cache/") for name in self.files))
        for path, data in before.items():
            entry = self.files[path.relative_to(self.src).as_posix()]
            self.assertEqual(data, path.read_bytes())
            self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"])
            if path.name not in ("fresh.json", "actual.json"):
                self.assertEqual("non_source", entry["status"], entry["path"])
                self.assertEqual([], entry["table_ids"])
                self.assertIn("generated_artifact", entry)
                self.assertIn("identified_by_sha256", entry)
        self.assertEqual(4, len(inventory["tables"]))

    def test_exact_opt_in_keeps_normal_reader_and_snapshot_checks(self):
        shutil.copytree(self.report.parent, self.src / "prior")
        key = "prior/" + self.report.name
        inventory = self.index(generated_evidence=[key])
        self.assertEqual({"fresh.json", key}, self.tables)
        self.assertTrue(self.files[key]["explicit_evidence"])
        self.assertEqual("audit_report", self.files[key]["generated_artifact"])
        self.assertEqual("non_source", self.files["prior/run-manifest.json"]["status"])
        Path(self.files[key]["snapshot_path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "integrity"):
            sources.verify_inventory_integrity(inventory)
        with self.assertRaisesRegex(ValueError, "exact relative"):
            self.index(generated_evidence=["../" + self.report.name])

    def test_altered_report_is_visible_and_quarantined(self):
        shutil.copytree(self.report.parent, self.src / "previous")
        key = "previous/" + self.report.name
        (self.src / key).write_bytes(self.report.read_bytes() + b"changed")
        inventory = self.index()
        self.assertEqual({"fresh.json"}, self.tables)
        self.assertEqual("ambiguous", self.files[key]["status"])
        self.assertIn("SHA-256 differs", self.files[key]["error"])
        self.assertEqual([key], [e["path"] for e in inventory["errors"]])

    def test_similar_names_and_unrelated_sidecars_still_admitted(self):
        fake = self.src / "previous-cache"
        fake.mkdir()
        # The SQLite context manager commits the transaction but leaves the file open.
        with closing(sqlite3.connect(fake / "source-index-locations.sqlite3")) as db, db:
            db.execute("create table locations (group_id text, result text)")
            db.execute("insert into locations values ('t','4')")
        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("select 1")
        for name in ("run-manifest.json", "audit-plan.json", "Report status.json", "source-inventory.json"):
            (fake / name).write_text(json.dumps([{"Amount":"6"}]), encoding="utf-8")
        book = Workbook()
        book.active.append(["Part", "Units"])
        book.active.append(["A", 2])
        book.save(fake / "001-Output-VERIFIED.xlsx")
        real = self.src / "delivery"
        shutil.copytree(self.report.parent, real)
        shutil.copyfile(self.fresh, real / "Report status.json")
        self.index()
        self.assertTrue({"previous-cache/" + p.name for p in fake.iterdir()} <= self.tables, self.tables)
        self.assertIn("delivery/Report status.json", self.tables)

    def test_archive_members_identified_even_if_manifest_comes_last(self):
        with zipfile.ZipFile(self.src / "evidence.zip", "w") as archive:
            for path in sorted(self.report.parent.iterdir(), key=lambda p:p.name == "run-manifest.json"):
                archive.write(path, "old/" + path.name)
            archive.write(self.fresh, "old/current.json")
            for path in self.cache.rglob("*"):
                if path.is_file():
                    archive.write(path, "cache/" + path.relative_to(self.cache).as_posix())
        inv = self.index()
        self.assertEqual([], inv["errors"])
        self.assertEqual({"fresh.json", "evidence.zip!/old/current.json"}, self.tables)
        self.assertEqual("archive", self.files["evidence.zip"]["status"])
        self.assertEqual("audit_report", self.files["evidence.zip!/old/" + self.report.name]["generated_artifact"])

    def test_second_service_run_excludes_prior_delivery(self):
        from openpyxl import load_workbook
        shutil.copytree(self.report.parent, self.src / "old reports")
        shutil.copytree(self.cache, self.src / "old database")
        template = self.root / "master.xlsx"
        book = Workbook()
        book.active["A1"] = "Write sum of Amount in C4"
        save_template(book, template)
        with host(self.root / "state") as call:
            configure(call)
            record = run_audit(call, {"source": self.src, "template": template},
                               self.root / "reports", "deterministic")
        self.assertEqual("verified", record["status"], record.get("issues"))
        report = Path(record["reports"][0])
        saved = load_workbook(report, data_only=True)
        try:
            self.assertEqual(3.25, saved.active["C4"].value)
        finally:
            saved.close()
        inv = json.loads((report.parent / "source-inventory.json").read_text(encoding="utf-8"))
        self.assertEqual(["fresh.json"], [t["path"] for t in inv["tables"]])
        self.assertIn("cache_shard", {entry.get("generated_artifact") for entry in inv["files"]})

    def test_tampered_prior_cache_and_renamed_shard(self):
        db = self.src / "archive"
        shutil.copytree(self.cache, db)
        snapshot = next(db.glob("*.source"))
        snapshot.write_bytes(b"edited")
        source = next((db / "shards").glob("*.sqlite3"))
        source.rename(self.src / "saved.db")
        inv = self.index()
        self.assertEqual("cache_shard", self.files["saved.db"]["generated_artifact"])
        self.assertEqual("non_source", self.files["saved.db"]["status"])
        self.assertEqual("ambiguous", self.files["archive/" + snapshot.name]["status"])
        self.assertEqual({"fresh.json"}, self.tables)
        self.assertEqual(1, len(inv["errors"]))

    def test_prior_reader_cannot_reuse_accidentally_indexed_reports(self):
        from unittest.mock import patch
        shutil.copytree(self.report.parent, self.src / "old")
        with patch("getittaxed.source_artifacts.GeneratedArtifacts.classify", return_value=False), \
                patch.object(sources, "INDEX_VERSION", "v18"):
            inventory = sources.index_sources(self.src, self.root / "archive-cache")
        sources.verify_inventory_integrity(inventory)
        with self.assertRaises(sources.SourceCompatibilityError) as raised:
            sources.verify_inventory_integrity(inventory, require_current_reader=True)
        self.assertEqual("generated_input_population", raised.exception.details["dependency"]["feature"])
