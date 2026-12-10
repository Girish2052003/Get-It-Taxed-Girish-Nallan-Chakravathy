import builtins
import copy
import errno
import hashlib
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack, closing, redirect_stdout

from getittaxed import sources
from getittaxed.catalog_proof import verify_catalog
from getittaxed.relations import verify_table
from getittaxed.source_store import BACKEND, ShardWriter, member_key, read_catalog, publish_content
from getittaxed.workbooks import digest_file


class SourceRowStore(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.folder = self.root / "SOURCE"
        self.folder.mkdir()
        self.cache = self.root / "cache"

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, name, amount):
        path = self.folder / name
        path.write_text(f"Record ID,Amount\n{name},{amount}\n", encoding="utf-8")
        return path

    def records(self, table):
        return list(sources.iter_records({"tables": [table]}, table["id"]))

    def authored_body(self, table):
        rows = self.records(table)
        self.assertEqual([1, 2], [row["row"] for row in rows])
        self.assertEqual({"Record ID": "Record ID", "Amount": "Amount"}, rows[0]["values"])
        self.assertEqual("ambiguous_header", rows[0]["evidence"]["row_role"])
        return rows[1]

    def test_distinct_sources_share_storage_without_crossing_namespaces(self):
        for index in range(10):
            self.write(f"source-{index}.csv", f"{index}.25")
        inventory = sources.index_sources(self.folder, self.cache)
        self.assertEqual(inventory["errors"], [])
        self.assertEqual(len(inventory["tables"]), 10)
        self.assertEqual(len({t["data_path"] for t in inventory["tables"]}), 1)
        self.assertEqual(len({t["index_member"] for t in inventory["tables"]}), 10)
        checked = {}
        files = {f["path"]: f for f in inventory["files"]}
        for table in inventory["tables"]:
            self.assertEqual(table["table_no"], 0)
            row = self.authored_body(table)
            self.assertEqual(row["values"]["Record ID"], table["path"])
            self.assertEqual(row["evidence"]["path"], table["path"])
            self.assertEqual(len(read_catalog(table)), 1)
            verify_table(table, files, checked)
        verify_catalog(inventory)
        total = sum(path.stat().st_size for path in (self.cache / "shards").iterdir())
        self.assertLess(total, 100_000, "Small distinct sources must not allocate one large native database each")

    def test_identical_contents_keep_distinct_physical_transaction_populations(self):
        first = self.write("a.csv", "12.30")
        (self.folder / "b.csv").write_bytes(first.read_bytes())
        inventory = sources.index_sources(self.folder, self.cache)
        first, second = inventory["tables"]
        self.assertEqual(first["index_member"], second["index_member"])
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual([self.authored_body(table)["evidence"]["path"] for table in inventory["tables"]], ["a.csv", "b.csv"])
        verify_catalog(inventory)

    def test_new_and_changed_sources_preserve_prior_run_bytes_and_values(self):
        self.write("a.csv", "10.00")
        old = sources.index_sources(self.folder, self.cache)
        old_table = old["tables"][0]
        before = Path(old_table["data_path"]).read_bytes()
        self.write("a.csv", "35.00")
        self.write("b.csv", "25.00")
        current = sources.index_sources(self.folder, self.cache)
        self.assertEqual(Path(old_table["data_path"]).read_bytes(), before)
        self.assertEqual(self.authored_body(old_table)["values"]["Amount"], "10.00")
        self.assertEqual([self.authored_body(t)["values"]["Amount"] for t in current["tables"]], ["35.00", "25.00"])
        self.assertNotEqual(old_table["index_member"], current["tables"][0]["index_member"])
        verify_catalog(old)
        verify_catalog(current)

    def test_cross_source_member_or_backend_downgrade_is_rejected(self):
        self.write("a.csv", "11.00")
        self.write("b.csv", "29.00")
        inventory = sources.index_sources(self.folder, self.cache)
        for mutation in ("member", "backend", "ordinal", "version"):
            changed = copy.deepcopy(inventory)
            first, second = changed["tables"]
            if mutation == "member":
                first["index_member"] = second["index_member"]
            elif mutation == "backend":
                for key in ("index_member", "index_backend", "index_version"):
                    first.pop(key)
            elif mutation == "ordinal":
                first["table_no"] = 1
            else:
                first["index_version"] = "different-reader"
            with self.subTest(mutation=mutation), self.assertRaises((ValueError, AssertionError)):
                verify_catalog(changed)

    def test_incomplete_file_extraction_rolls_back_its_member_only(self):
        self.write("a.csv", "11.00")
        self.write("b.csv", "29.00")
        original = sources._tables

        def interrupted(path, fmt):
            tables = original(path, fmt)
            for sheet, columns, metadata, rows in tables:
                if b"b.csv" not in path.read_bytes():
                    yield sheet, columns, metadata, rows
                    continue

                def bad_rows():
                    yield next(rows)
                    raise ValueError("Synthetic interrupted source extraction")

                yield sheet, columns, metadata, bad_rows()

        with patch.object(sources, "_tables", side_effect=interrupted):
            inventory = sources.index_sources(self.folder, self.cache)
        self.assertEqual(len(inventory["tables"]), 1)
        self.assertEqual(inventory["tables"][0]["path"], "a.csv")
        self.assertEqual(inventory["errors"][0]["category"], "processing_failure")
        with closing(sqlite3.connect(inventory["tables"][0]["data_path"])) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM members").fetchone()[0], 1)
        verify_catalog(inventory)

    def test_failed_publication_never_returns_a_partially_bound_inventory(self):
        self.write("a.csv", "11.00")
        # Snapshot publication also uses the native rename, so fail only the completed
        # shard transition and allow the ordinary retained source snapshot.
        from getittaxed import source_store
        operation = "rename" if source_store._WINDOWS else "replace"
        original = getattr(source_store.os, operation)

        def fail_shard(source, target):
            if Path(target).parent.name == "shards":
                raise OSError("Synthetic shard publication failure")
            return original(source, target)

        with patch.object(source_store.os, operation, side_effect=fail_shard):
            with self.assertRaisesRegex(OSError, "shard publication failure"):
                sources.index_sources(self.folder, self.cache)
        with closing(sqlite3.connect(self.cache / "source-index-locations.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM locations").fetchone()[0], 0)
        recovered = sources.index_sources(self.folder, self.cache)
        self.assertEqual(recovered["errors"], [])
        verify_catalog(recovered)

    def test_published_but_unregistered_shard_is_not_trusted_as_a_cache_hit(self):
        self.write("a.csv", "11.00")
        self.cache.mkdir()
        path = self.folder / "a.csv"
        sha = digest_file(path)
        writer = ShardWriter(self.cache, sources.INDEX_VERSION)
        original = writer.lookup

        class FailLookupCommit:
            def execute(self, *args, **kwargs):
                return original.execute(*args, **kwargs)

            def executemany(self, *args, **kwargs):
                raise OSError("Synthetic lookup publication failure")

            def close(self):
                original.close()

        writer.lookup = FailLookupCommit()
        with self.assertRaisesRegex(OSError, "lookup publication failure"):
            with writer:
                writer.add(sha, ".csv", sources._tables(path, ".csv"))
        self.assertEqual(len(list((self.cache / "shards").glob("*.sqlite3"))), 1)
        with ShardWriter(self.cache, sources.INDEX_VERSION) as fresh:
            self.assertIsNone(fresh.find(sha, ".csv"))
        recovered = sources.index_sources(self.folder, self.cache)
        verify_catalog(recovered)

    def test_concurrent_scans_publish_valid_independent_inventories(self):
        for index in range(6):
            self.write(f"source-{index}.csv", str(index + 1))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: sources.index_sources(self.folder, self.cache), range(2)))
        for inventory in results:
            self.assertEqual(inventory["errors"], [])
            self.assertEqual(len(inventory["tables"]), 6)
            verify_catalog(inventory)
        self.assertEqual(results[0]["sha256"], results[1]["sha256"])

    def test_windows_concurrent_publication_preserves_the_open_winner(self):
        from getittaxed import source_store
        staged = [self.root / "first-staged", self.root / "second-staged"]
        for path in staged:
            path.write_bytes(b"Current exact evidence\n")
        target = self.root / "retained.source"
        digest = digest_file(staged[0])
        absent = threading.Barrier(2)
        publication = threading.Lock()
        original = source_store.os.rename
        winners = []

        with ExitStack() as readers:
            def no_replace(source, destination):
                # Both publishers passed the absent-target check. Model the
                # Windows atomic no-replace contract on every test platform,
                # keeping the winner open while the second publisher arrives.
                absent.wait(timeout=5)
                with publication:
                    if Path(destination).exists():
                        raise FileExistsError(errno.EEXIST, "Concurrent publisher won", str(destination))
                    original(source, destination)
                    readers.enter_context(Path(destination).open("rb"))
                    winners.append(Path(destination).stat())

            with patch.object(source_store, "_WINDOWS", True), \
                    patch.object(source_store.os, "rename", side_effect=no_replace) as renamed, \
                    patch.object(source_store.os, "replace", side_effect=AssertionError("A Windows cache winner must not be replaced")):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    list(pool.map(lambda path: publish_content(path, target, digest), staged))
            self.assertEqual(renamed.call_count, 2)
            self.assertEqual(len(winners), 1)
            self.assertEqual((winners[0].st_dev, winners[0].st_ino), (target.stat().st_dev, target.stat().st_ino))
            self.assertEqual(digest, digest_file(target))
            self.assertEqual(sum(path.exists() for path in staged), 1)

    def test_windows_snapshot_read_retries_transient_denial_and_checks_all_bytes(self):
        from getittaxed import source_store
        source = self.write("a.csv", "12.30")
        captured = sources.index_sources(self.folder, self.cache)
        snapshot = Path(captured["files"][0]["snapshot_path"])
        original = Path.open
        denied = []

        def overlapped_read(path, *args, **kwargs):
            if path == snapshot and args == ("rb",) and len(denied) < 2:
                denied.append(path)
                # CPython's Windows CRT open reports sharing denial as EACCES
                # without necessarily attaching a Win32 error number.
                raise PermissionError(errno.EACCES, "Publication handle still closing", str(path))
            return original(path, *args, **kwargs)

        with patch.object(source_store, "_WINDOWS", True), patch.object(Path, "open", new=overlapped_read), \
                patch.object(source_store.time, "sleep") as slept:
            inventory = sources.index_sources(self.folder, self.cache)
        self.assertEqual(len(denied), 2)
        self.assertEqual(slept.call_count, 2)
        self.assertEqual(inventory["errors"], [])
        self.assertEqual("12.30", self.authored_body(inventory["tables"][0])["values"]["Amount"])
        self.assertEqual(digest_file(source), inventory["files"][0]["sha256"])
        verify_catalog(inventory)

        denied.clear()
        snapshot.write_bytes(b"Changed retained bytes\n")
        with patch.object(source_store, "_WINDOWS", True), patch.object(Path, "open", new=overlapped_read), \
                patch.object(source_store.time, "sleep"):
            rejected = sources.index_sources(self.folder, self.cache)
        self.assertEqual(len(denied), 2)
        self.assertEqual(rejected["tables"], [])
        self.assertEqual(rejected["errors"][0]["category"], "processing_failure")
        self.assertIn("snapshot failed integrity check", rejected["errors"][0]["message"])

    def test_cache_read_retry_preserves_persistent_and_unrelated_failures(self):
        from getittaxed import source_store
        target = self.root / "retained.source"
        target.write_bytes(b"Current exact evidence\n")
        persistent = PermissionError(errno.EACCES, "Persistent permission denial", str(target))
        with patch.object(source_store, "_WINDOWS", True), patch.object(Path, "open", side_effect=persistent) as opened, \
                patch.object(source_store.time, "monotonic", side_effect=[0., .25, .5, .75, 1.]), \
                patch.object(source_store.time, "sleep") as slept:
            with self.assertRaises(PermissionError) as raised:
                source_store.content_digest(target)
        self.assertIs(raised.exception, persistent)
        self.assertEqual(opened.call_count, 4)
        self.assertEqual(slept.call_count, 3)

        unrelated = PermissionError(errno.EACCES, "Unrelated Windows denial", str(target))
        unrelated.winerror = 1314
        for windows, failure in ((False, persistent), (True, unrelated),
                                 (True, FileNotFoundError(errno.ENOENT, "Missing cache", str(target)))):
            with self.subTest(windows=windows, failure=type(failure).__name__), \
                    patch.object(source_store, "_WINDOWS", windows), patch.object(Path, "open", side_effect=failure) as opened, \
                    patch.object(source_store.time, "sleep") as slept:
                with self.assertRaises(type(failure)) as raised:
                    source_store.content_digest(target)
                self.assertIs(raised.exception, failure)
                self.assertEqual(opened.call_count, 1)
                slept.assert_not_called()

    def test_windows_publication_race_accepts_only_an_identical_completed_file(self):
        staged = self.root / "staged"
        target = self.root / "captured"
        staged.write_bytes(b"Current exact evidence\n")
        digest = digest_file(staged)
        from getittaxed import source_store
        operation = "rename" if source_store._WINDOWS else "replace"

        def won(source, destination):
            Path(destination).write_bytes(Path(source).read_bytes())
            raise PermissionError("Synthetic Windows open-reader replacement denial")

        with patch.object(source_store.os, operation, side_effect=won):
            publish_content(staged, target, digest)
        self.assertEqual(target.read_bytes(), staged.read_bytes())
        target.unlink()

        def corrupted(source, destination):
            Path(destination).write_bytes(b"Different evidence")
            raise PermissionError("Synthetic Windows open-reader replacement denial")

        with patch.object(source_store.os, operation, side_effect=corrupted), self.assertRaisesRegex(ValueError, "content hash"):
            publish_content(staged, target, digest)
        self.assertEqual(b"Different evidence", target.read_bytes())
        target.unlink()
        with patch.object(source_store.os, operation, side_effect=PermissionError("No winner")), self.assertRaisesRegex(PermissionError, "No winner"):
            publish_content(staged, target, digest)

    def test_source_scan_reconciles_a_snapshot_won_by_another_reader(self):
        source = self.write("a.csv", "12.30")
        from getittaxed import source_store
        operation = "rename" if source_store._WINDOWS else "replace"
        original = getattr(source_store.os, operation)

        def simultaneous(source_path, target_path):
            if Path(target_path).suffix == ".source":
                Path(target_path).write_bytes(Path(source_path).read_bytes())
                raise PermissionError("Synthetic concurrent reader owns the exact published snapshot")
            return original(source_path, target_path)

        with patch.object(source_store.os, operation, side_effect=simultaneous):
            inventory = sources.index_sources(self.folder, self.cache)
        self.assertEqual([], inventory["errors"])
        self.assertEqual("12.30", self.authored_body(inventory["tables"][0])["values"]["Amount"])
        self.assertEqual(digest_file(source), inventory["files"][0]["sha256"])
        verify_catalog(inventory)

    def test_new_indexing_does_not_import_legacy_native_database(self):
        self.write("a.csv", "12.30")
        original = builtins.__import__

        def guarded(name, *args, **kwargs):
            if name == "duckdb":
                raise AssertionError("New source indexing must not require DuckDB")
            return original(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=guarded):
            inventory = sources.index_sources(self.folder, self.cache)
            self.assertEqual(self.authored_body(inventory["tables"][0])["values"]["Amount"], "12.30")
            verify_catalog(inventory)

    def test_application_health_check_does_not_require_legacy_native_database(self):
        from getittaxed.__main__ import main
        original = builtins.__import__

        def guarded(name, *args, **kwargs):
            if name == "duckdb":
                raise AssertionError("Current application health must not require the legacy index reader")
            return original(name, *args, **kwargs)

        output = io.StringIO()
        with patch("builtins.__import__", side_effect=guarded), redirect_stdout(output):
            self.assertEqual(main(["self-test"]), 0)
        result = json.loads(output.getvalue())
        self.assertTrue(result["ok"])
        self.assertEqual(result["source_index_backend"], BACKEND)

    def test_legacy_duckdb_inventory_remains_readable_and_verifiable(self):
        try:
            import duckdb
        except ImportError:
            self.skipTest("Legacy DuckDB reader is not installed on this native platform")
        source = self.write("legacy.csv", "12.30")
        sha = digest_file(source)
        database = self.root / "legacy.duckdb"
        description = {"sheet": "Data", "columns": ["Record ID", "Amount"], "metadata": {}, "row_count": 1}
        with duckdb.connect(str(database)) as db:
            db.execute("CREATE TABLE records(table_no INTEGER,row_no BIGINT,payload VARCHAR,location VARCHAR)")
            db.execute("CREATE TABLE structural AS SELECT * FROM records WHERE FALSE")
            db.execute("CREATE TABLE catalog(table_no INTEGER,details VARCHAR)")
            db.execute("INSERT INTO catalog VALUES(0,?)", [sources.encoded(description)])
            db.execute("INSERT INTO records VALUES(0,2,?,?)", [sources.encoded({"Record ID": "001", "Amount": "12.30"}), "{}"])
        identity = hashlib.sha256(sources.encoded([source.name, sha, 0]).encode()).hexdigest()
        file = {"path": source.name, "sha256": sha, "snapshot_path": str(source), "status": "indexed", "table_ids": [identity]}
        table = {**description, "id": identity, "path": source.name, "sha256": sha, "table_no": 0,
                 "data_path": str(database), "index_sha256": digest_file(database)}
        inventory = {"index_version": "v10", "files": [file], "tables": [table], "errors": []}
        inventory["sha256"] = sources.inventory_fingerprint(inventory["files"], [], "v10")
        self.assertEqual(self.records(table)[0]["values"], {"Record ID": "001", "Amount": "12.30"})
        verify_catalog(inventory)
        verify_table(table, {source.name: file}, {})


if __name__ == "__main__":
    unittest.main()
