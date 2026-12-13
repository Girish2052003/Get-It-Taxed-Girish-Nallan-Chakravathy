"""Actual archived evidence, full-population reconstruction and hostile containers."""
import copy
import io
import json
import stat
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed.catalog_proof import verify_catalog
from getittaxed.execution import execute_task, verify_task
from getittaxed import source_archives as archives
from getittaxed import sources
from getittaxed.sources import index_sources, inventory_fingerprint, iter_records, verify_inventory_integrity


class ArchiveEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.cache = self.root / "cache"
        self.payload = json.dumps([{"Id": "001", "Amount": "1.25"}, {"Id": "002", "Amount": "9.75"}]).encode()

    def scan(self):
        return index_sources(self.source, self.cache)

    def zip(self, name="exports.zip", members=None):
        path = self.source / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
            for key, value in members or [("branch/rows.json", self.payload)]:
                bundle.writestr(key, value)
        return path

    def test_nested_archive_values_use_original_member_bytes_and_independent_financial_check(self):
        inner = io.BytesIO()
        with tarfile.open(fileobj=inner, mode="w:gz") as bundle:
            item = tarfile.TarInfo("current/rows.json")
            item.size = len(self.payload)
            bundle.addfile(item, io.BytesIO(self.payload))
        self.zip(members=[("exports.tar.gz", inner.getvalue())])
        inventory = self.scan()
        self.assertEqual([], inventory["errors"])
        self.assertEqual(["exports.zip", "exports.zip!/exports.tar.gz", "exports.zip!/exports.tar.gz!/current/rows.json"],
                         [entry["path"] for entry in inventory["files"]])
        verify_catalog(inventory)
        workbook = Workbook()
        workbook.active["A1"] = "Total Amount from the complete current population."
        template = self.root / "template.xlsx"
        workbook.save(template)
        workbook.close()
        task = {"id": "total", "sheet": "Sheet", "target": "B1", "kind": "aggregate", "depends_on": [],
                "requirement_refs": [{"sheet": "Sheet", "cell": "A1", "text": "Total Amount from the complete current population."}],
                "operation": {"type": "aggregate", "aggregate": "sum", "field": "Amount", "table_id": inventory["tables"][0]["id"]}}
        context = {"inventory": inventory, "scope": {}, "template_path": str(template), "upstream": {}, "run_dir": str(self.root)}
        result = execute_task(task, context)
        self.assertEqual("computed", result["status"], result)
        self.assertEqual("11", result["value"])
        self.assertTrue(verify_task(task, result, context)["passed"])
        self.assertTrue(all("!/" in row["evidence"]["path"] for row in iter_records(inventory, inventory["tables"][0]["id"])))

    def test_inventory_cannot_omit_a_whole_archive_member_even_after_rehash(self):
        self.zip(members=[("one.json", self.payload), ("two.json", self.payload)])
        inventory = self.scan()
        removed = inventory["files"].pop()
        inventory["tables"] = [table for table in inventory["tables"] if table["path"] != removed["path"]]
        inventory["files"][0]["archive_members"].pop()
        inventory["sha256"] = inventory_fingerprint(inventory["files"], inventory["errors"], inventory["index_version"])
        with self.assertRaisesRegex(ValueError, "Archive member|Archive lost"):
            verify_catalog(inventory)

    def test_changed_parent_or_child_ancestry_is_not_accepted(self):
        self.zip()
        inventory = self.scan()
        changed = copy.deepcopy(inventory)
        changed["files"][1]["archive_parent_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "ancestry"):
            verify_inventory_integrity(changed)
        snapshot = Path(inventory["files"][0]["snapshot_path"])
        snapshot.write_bytes(snapshot.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "integrity"):
            verify_inventory_integrity(inventory)

    def test_unsafe_names_links_case_collisions_and_encryption_do_not_leak_a_prefix_population(self):
        cases = [[("good.json", self.payload), ("../escape.json", self.payload)],
                 [("/absolute.json", self.payload)], [("dir\\escape.json", self.payload)],
                 [("same.json", self.payload), ("SAME.json", self.payload)], [("a?.json", self.payload)]]
        link = zipfile.ZipInfo("linked.json")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        cases.append([(link, b"outside.json")])
        for i, members in enumerate(cases):
            with self.subTest(case=i):
                requested_name = members[0][0]
                if isinstance(requested_name, str) and "\\" in requested_name:
                    # Windows ZipInfo construction changes backslashes to
                    # slashes. Inject the hostile bytes into both real header
                    # names, so this fixture reaches the reader unchanged.
                    self.assertEqual(1, len(members))
                    safe_name = requested_name.replace("\\", "/")
                    path = self.zip(members=[(safe_name, members[0][1])])
                    raw = bytearray(path.read_bytes())
                    hostile = requested_name.encode("ascii")
                    for signature, fixed_size, length_offset in ((b"PK\x03\x04", 30, 26),
                                                                 (b"PK\x01\x02", 46, 28)):
                        header = raw.index(signature)
                        length = int.from_bytes(raw[header + length_offset:header + length_offset + 2], "little")
                        self.assertEqual(len(hostile), length)
                        start = header + fixed_size
                        self.assertEqual(safe_name.encode("ascii"), raw[start:start + length])
                        raw[start:start + length] = hostile
                        self.assertEqual(hostile, raw[start:start + length])
                    path.write_bytes(raw)
                    with zipfile.ZipFile(path) as bundle:
                        self.assertEqual(requested_name, bundle.infolist()[0].orig_filename)
                else:
                    path = self.zip(members=members)
                inventory = self.scan()
                self.assertEqual("processing_failure", inventory["files"][0]["status"], inventory)
                if isinstance(requested_name, str) and "\\" in requested_name:
                    self.assertIn("unsafe", inventory["errors"][0]["message"])
                self.assertEqual([], inventory["tables"])
                self.assertEqual(1, len(inventory["files"]))
                self.assertFalse((self.root / "escape.json").exists())
                path.unlink()
        path = self.zip()
        raw = bytearray(path.read_bytes())
        # Set the actual ZIP encrypted bit in both metadata records.
        local, central = raw.index(b"PK\x03\x04"), raw.index(b"PK\x01\x02")
        raw[local + 6] |= 1
        raw[central + 8] |= 1
        path.write_bytes(raw)
        inventory = self.scan()
        self.assertIn("Encrypted", inventory["errors"][0]["message"])

    def test_member_count_expansion_and_nesting_limits_are_explicit_failures(self):
        path = self.zip(members=[("a.json", self.payload), ("b.json", self.payload)])
        with patch.dict(archives.LIMITS, members=1):
            inventory = self.scan()
        self.assertEqual([], inventory["tables"])
        self.assertIn("bounds", inventory["errors"][0]["message"])
        path.unlink()
        self.zip(members=[("large.txt", b"0" * 10000)])
        with patch.dict(archives.LIMITS, ratio=2):
            inventory = self.scan()
        self.assertIn("ratio", inventory["errors"][0]["message"])
        (self.source / "exports.zip").unlink()
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as bundle:
            bundle.writestr("rows.json", self.payload)
        self.zip(members=[("inner.zip", inner.getvalue())])
        with patch.dict(archives.LIMITS, depth=1):
            inventory = self.scan()
        self.assertEqual([], inventory["tables"])
        self.assertTrue(any("depth" in issue["message"] for issue in inventory["errors"]))

    def test_slow_row_indexing_does_not_spend_archive_decoder_time(self):
        self.zip("first.zip", [("a.json", self.payload), ("b.json", self.payload)])
        self.zip("second.zip", [("c.json", self.payload)])
        clock = [0.0]
        budget = archives.ArchiveBudget(started=0.0)
        build = sources._build_index

        def delayed(*args):
            # The decoder has returned all siblings and closed the container
            # before the first expensive workbook/record conversion.
            self.assertEqual(2, budget.members)
            clock[0] += budget.limits["seconds"] + 1
            return build(*args)

        with patch.object(archives, "time") as timer, patch.object(sources, "ArchiveBudget", return_value=budget), \
                patch.object(sources, "_build_index", side_effect=delayed):
            timer.monotonic.side_effect = lambda: clock[0]
            inventory = self.scan()
        self.assertGreater(clock[0], budget.limits["seconds"])
        self.assertEqual([], inventory["errors"])
        self.assertEqual(3, len(inventory["tables"]))
        self.assertEqual(3, budget.members)
        verify_inventory_integrity(inventory, require_current_reader=True)

    def test_decoder_time_accumulates_across_archives_and_rejects_late_close(self):
        self.zip("first.zip")
        self.zip("second.zip")
        clock = [0.0]
        budget = archives.ArchiveBudget(started=0.0)
        decoder = sources.archive_members

        def slow_close(*args):
            yield from decoder(*args)
            # Include final CRC/decoder shutdown time, even after the last byte.
            clock[0] += budget.limits["seconds"] * .6

        with patch.object(archives, "time") as timer, patch.object(sources, "ArchiveBudget", return_value=budget), \
                patch.object(sources, "archive_members", side_effect=slow_close):
            timer.monotonic.side_effect = lambda: clock[0]
            inventory = self.scan()
        self.assertEqual(2, budget.members)
        self.assertEqual(1, len(inventory["errors"]))
        self.assertIn("time limit", inventory["errors"][0]["message"])
        self.assertEqual(1, len(inventory["tables"]))
        self.assertEqual([], inventory["files"][-1]["archive_members"])

    def test_late_container_failure_never_offers_a_prefix_to_indexing(self):
        self.zip(members=[("good.json", self.payload), ("../escape.json", self.payload)])
        with patch.object(sources, "_build_index") as build:
            inventory = self.scan()
        build.assert_not_called()
        self.assertEqual("processing_failure", inventory["files"][0]["status"])
        self.assertFalse(inventory["tables"])

    def test_only_complete_archived_population_can_publish_a_verified_workbook(self):
        from scripts.universal_acceptance import challenge, configure, host, run_audit, run_case

        case = challenge(self.root / "example", 99, "base")
        raw = next(case["source"].rglob("*.json"))
        with zipfile.ZipFile(case["source"] / "records.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(raw, "nested/" + raw.name)
        raw.unlink()
        with host(self.root / "state") as call:
            configure(call)
            run_case(call, case, self.root / "complete")
            (case["source"] / "incomplete.zip").write_bytes(b"truncated")
            record = run_audit(call, case, self.root / "incomplete", "deterministic")
            self.assertNotEqual("verified", record["status"])
            self.assertTrue(any("incomplete.zip" in issue["reason"] for issue in record["issues"]
                                if issue["category"] == "source_processing"), record["issues"])

    def test_tar_links_and_hidden_concatenated_members_are_not_ignored(self):
        path = self.source / "export.tar"
        with tarfile.open(path, "w") as bundle:
            link = tarfile.TarInfo("linked")
            link.type, link.linkname = tarfile.SYMTYPE, "../../external.json"
            bundle.addfile(link)
        self.assertEqual("processing_failure", self.scan()["files"][0]["status"])
        first, second = io.BytesIO(), io.BytesIO()
        for stream, name in ((first, "one.json"), (second, "hidden.json")):
            with tarfile.open(fileobj=stream, mode="w") as bundle:
                item = tarfile.TarInfo(name)
                item.size = len(self.payload)
                bundle.addfile(item, io.BytesIO(self.payload))
        path.write_bytes(first.getvalue() + second.getvalue())
        inventory = self.scan()
        self.assertEqual([], inventory["tables"])
        self.assertIn("trailing", inventory["errors"][0]["message"])

    def test_historical_unsupported_archive_requires_new_scan_for_current_execution(self):
        self.zip()
        inventory = self.scan()
        inventory.pop("archive_contract")
        inventory["files"] = inventory["files"][:1]
        parent = inventory["files"][0]
        for key in ("archive_contract", "archive_members", "archive_depth"):
            parent.pop(key)
        parent.update(status="unsupported", error="Unsupported format .zip")
        inventory["tables"] = []
        inventory["errors"] = [{"path": parent["path"], "category": "unsupported", "message": parent["error"]}]
        inventory["sha256"] = inventory_fingerprint(inventory["files"], inventory["errors"], inventory["index_version"])
        verify_inventory_integrity(inventory)
        with self.assertRaisesRegex(ValueError, "archive_member_population"):
            verify_inventory_integrity(inventory, require_current_reader=True)


if __name__ == "__main__":
    unittest.main()
