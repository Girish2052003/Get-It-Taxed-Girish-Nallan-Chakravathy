"""First-row uncertainty stays visible in new and retained source populations."""

import csv
import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution, sources, workbooks
from getittaxed.catalog_proof import verify_catalog
from getittaxed.source_store import ShardWriter
from engine.tests.test_source_xlsb import formula, package, real, row, sheet, text


class SourceHeaderCompatibilityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # Match the real indexer's canonical root, including Windows 8.3
        # temporary-directory aliases, in these hand-built historical shards.
        self.root = Path(temporary.name).resolve()
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()
        self.cache = self.root / "cache"
        self.template = self.root / "template.xlsx"
        book = Workbook()
        book.active.title = "Report"
        book.active["A1"] = "Count the source transactions."
        book.save(self.template)

    def source(self, rows, suffix=".xlsx", *, native=False):
        for existing in self.incoming.iterdir():
            existing.unlink()
        path = self.incoming / ("export" + suffix)
        if suffix == ".csv":
            with path.open("w", encoding="utf-8", newline="") as handle:
                csv.writer(handle).writerows(rows)
        elif suffix == ".xlsb":
            body = b""
            for number, values in enumerate(rows):
                body += row(number, 0, len(values) - 1)
                for column, value in enumerate(values):
                    if value is None:
                        continue
                    if isinstance(value, str) and value.startswith("="):
                        body += formula(9, column, struct.pack("<d", 777))
                    elif isinstance(value, (int, float)):
                        body += real(column, value)
                    else:
                        body += text(column, value)
            package(path, [sheet(body)])
        else:
            book = Workbook()
            book.active.title = "Entries"
            for values in rows:
                book.active.append(values)
            if native:
                book.active.add_table(Table(displayName="DeclaredRows", ref=f"A1:B{len(rows)}"))
            book.save(path)
        return path

    def index(self):
        inventory = sources.index_sources(self.incoming, self.cache)
        self.assertEqual([], inventory["errors"], inventory["errors"])
        verify_catalog(inventory)
        return inventory, inventory["tables"][0]

    def task_context(self, inventory, table):
        task = {"id": "count", "sheet": "Report", "target": "B1", "kind": "aggregate", "depends_on": [],
                "requirement_refs": [{"sheet": "Report", "cell": "A1", "text": "Count the source transactions."}],
                "operation": {"table_id": table["id"], "aggregate": "count"}}
        context = {"inventory": inventory, "scope": {}, "template_path": str(self.template), "upstream": {}}
        return task, context

    def assert_unresolved(self, inventory, table, category):
        task, context = self.task_context(inventory, table)
        result = execution.execute_task(task, context)
        self.assertEqual("unresolved", result["status"], result)
        self.assertEqual(category, result["category"], result)
        self.assertEqual([], result["writes"])
        self.assertFalse(execution.verify_task(task, result, context)["passed"])
        # An independently submitted cached partial count must fail as well.
        receipt = {"status": "computed", "value": "1", "evidence": {},
                   "writes": [{"sheet": "Report", "cell": "B1", "value": "1", "kind": "value", "value_type": "decimal"}]}
        proof = execution.verify_task(task, receipt, context)
        self.assertFalse(proof["passed"], proof)
        return proof

    def legacy(self, path, *, version, header_row, header_values, records,
               header_evidence=None, preamble=(), columns=None):
        """Literal former-reader rows in a genuine authenticated retained shard."""
        sha = workbooks.digest_file(path)
        columns = columns or [value if value is not None else f"Column {workbooks.address(1, i + 1)[:-1]}"
                              for i, value in enumerate(header_values)]
        metadata = {"format": path.suffix[1:], "record_type": "table", "header_row": header_row,
                    "header_values": header_values, "header_evidence": header_evidence or {},
                    "preamble": list(preamble), "column_positions": {name: i + 1 for i, name in enumerate(columns)},
                    "generated_headings": [], "structural_counts": {}, "ambiguous_structure_count": 0}
        name = None if path.suffix == ".csv" else "Entries 1" if path.suffix == ".xlsb" else "Entries"
        with ShardWriter(self.cache, version) as writer:
            member = writer.add(sha, path.suffix, iter([(name, columns, metadata, iter(
                (number, dict(zip(columns, values)), extra) for number, values, extra in records))]))
        snapshot = self.cache / (sha + ".source")
        snapshot.write_bytes(path.read_bytes())
        tables = []
        for number, descriptor in member.details:
            ident = hashlib.sha256(sources.encoded([path.name, sha, number]).encode()).hexdigest()
            table = {**descriptor, "id": ident, "path": path.name, "sha256": sha, "table_no": number}
            member.bind(table)
            tables.append(table)
        files = [{"path": path.name, "sha256": sha, "status": "indexed", "error": None,
                  "snapshot_path": str(snapshot), "table_ids": [table["id"] for table in tables]}]
        inventory = {"root": str(self.incoming), "index_version": version, "files": files, "tables": tables,
                     "errors": [], "sha256": sources.inventory_fingerprint(files, [], version)}
        verify_catalog(inventory)
        return inventory, tables[0]

    def test_unavailable_first_record_is_preserved_in_ooxml_and_binary_workbooks(self):
        for suffix, unavailable in ((".xlsx", "=UNKNOWN()"), (".xlsx", "#N/A"), (".xlsb", "=UNKNOWN()")):
            with self.subTest(suffix=suffix, unavailable=unavailable):
                self.source([["T-1", unavailable], ["T-2", 20]], suffix)
                inventory, table = self.index()
                records = list(sources.iter_records(inventory, table["id"]))
                self.assertEqual([1, 2], [record["row"] for record in records])
                self.assertIsNone(table["metadata"]["header_row"])
                self.assertEqual("ambiguous_header", records[0]["evidence"]["row_role"])
                self.assertIn("Column B", records[0]["evidence"]["unavailable_fields"])
                self.assertEqual("B1", records[0]["evidence"]["unavailable_fields"]["Column B"]["cell"])
                self.assert_unresolved(inventory, table, "ambiguous")

    def test_unavailable_preamble_before_a_later_header_remains_unresolved(self):
        for prefix in (["T-1", "=UNKNOWN()"], [None, "=UNKNOWN()"], ["T-1", "#N/A"]):
            with self.subTest(prefix=prefix):
                self.source([prefix, ["Identifier", "Amount"], ["T-2", 20]])
                inventory, table = self.index()
                records = list(sources.iter_records(inventory, table["id"]))
                self.assertEqual([1, 2, 3], [record["row"] for record in records])
                self.assertIsNone(table["metadata"]["header_row"])
                self.assertEqual("B1", records[0]["evidence"]["unavailable_fields"]["Column B"]["cell"])
                self.assert_unresolved(inventory, table, "ambiguous")

    def test_unavailable_first_multi_cell_candidate_after_title_keeps_physical_roles(self):
        self.source([["Export title"], ["T-1", "=UNKNOWN()"], ["T-2", 20]])
        inventory, table = self.index()
        records = list(sources.iter_records(inventory, table["id"]))
        self.assertEqual([1, 2, 3], [record["row"] for record in records])
        self.assertEqual(2, table["metadata"]["header_candidate"]["row"])
        self.assertEqual(["ambiguous_section", "ambiguous_header"],
                         [record["evidence"].get("row_role") for record in records[:2]])
        self.assert_unresolved(inventory, table, "ambiguous")

    def test_retained_v15_omission_cannot_reuse_a_partial_verified_count(self):
        for suffix in (".xlsx", ".xlsb"):
            with self.subTest(suffix=suffix):
                path = self.source([["T-1", "=UNKNOWN()"], ["T-2", "=UNKNOWN()"]], suffix)
                legacy, table = self.legacy(path, version="v15", header_row=1, header_values=["T-1", None],
                                           header_evidence={"unavailable_cells": {"B1": "=UNKNOWN()"}},
                                           records=[(2, ["T-2", None], {"unavailable_cells": {"B2": "=UNKNOWN()"},
                                              "unavailable_fields": {"Column B": {"cell": "B2", "category": "unsupported", "detail": "=UNKNOWN()"}}})])
                original = sources.encoded(legacy)
                artifact_bytes = {p: Path(p).read_bytes() for p in (table["data_path"], legacy["files"][0]["snapshot_path"])}
                self.assertEqual([2], [record["row"] for record in sources.iter_records(legacy, table["id"])])
                sources.verify_inventory_integrity(legacy)
                with self.assertRaises(sources.SourceCompatibilityError) as caught:
                    sources.verify_inventory_integrity(legacy, require_current_reader=True)
                self.assertEqual("inferred_header_boundary", caught.exception.details["dependency"]["feature"])
                self.assertEqual("v15", caught.exception.details["recorded_index_version"])
                proof = self.assert_unresolved(legacy, table, "source_population_incompatible")
                self.assertIn("new audit", proof["reason"])
                self.assertEqual(original, sources.encoded(legacy))
                for filename, contents in artifact_bytes.items():
                    self.assertEqual(contents, Path(filename).read_bytes())
                verify_catalog(legacy)
                current, current_table = self.index()
                self.assertEqual("v18", current["index_version"])
                self.assertNotEqual(table["data_path"], current_table["data_path"])
                self.assertEqual([1, 2], [record["row"] for record in sources.iter_records(current, current_table["id"])])

    def test_retained_mixed_headers_and_title_candidates_use_current_boundary_rules(self):
        for suffix in (".csv", ".xlsx"):
            for title in (False, True):
                with self.subTest(suffix=suffix, title=title):
                    rows = ([["Export title"]] if title else []) + [["T-1", "12.50"], ["T-2", "7.50"]]
                    path = self.source(rows, suffix)
                    header = ["Export title"] if title else ["T-1", "12.50"]
                    body = [(2, ["T-1", "12.50"], {}), (3, ["T-2", "7.50"], {})] if title else [(2, ["T-2", "7.50"], {})]
                    inventory, table = self.legacy(path, version="v14", header_row=1, header_values=header,
                                                   columns=["Export title", "Column B"] if title else None, records=body)
                    sources.verify_inventory_integrity(inventory)
                    self.assert_unresolved(inventory, table, "source_population_incompatible")

    def test_retained_v15_unavailable_preamble_is_checked_before_valid_header(self):
        path = self.source([["T-1", "=UNKNOWN()"], ["Identifier", "Amount"], ["T-2", 20]])
        inventory, table = self.legacy(path, version="v15", header_row=2, header_values=["Identifier", "Amount"],
                                      preamble=[{"row": 1, "values": ["T-1", None], "unavailable_cells": {"B1": "=UNKNOWN()"}}],
                                      records=[(3, ["T-2", "20"], {})])
        self.assert_unresolved(inventory, table, "source_population_incompatible")

    def test_versionless_historical_header_keeps_readback_but_cannot_verify_current_count(self):
        try:
            import duckdb
        except ImportError:
            self.skipTest("Legacy DuckDB reader is not installed on this native platform")
        path = self.source([["T-1", "12.50"], ["T-2", "7.50"]], ".csv")
        inventory, table = self.legacy(path, version="v12", header_row=1, header_values=["T-1", "12.50"],
                                       records=[(2, ["T-2", "7.50"], {})])
        database = self.cache / "legacy.duckdb"
        with duckdb.connect(str(database)) as connection:
            connection.execute("CREATE TABLE records(table_no INTEGER,row_no BIGINT,payload VARCHAR,location VARCHAR)")
            connection.execute("CREATE TABLE structural AS SELECT * FROM records WHERE FALSE")
            connection.execute("CREATE TABLE catalog(table_no INTEGER,details VARCHAR)")
            descriptor = {key: table[key] for key in ("sheet", "columns", "metadata", "row_count")}
            connection.execute("INSERT INTO catalog VALUES(?,?)", [table["table_no"], sources.encoded(descriptor)])
            connection.execute("INSERT INTO records VALUES(?,?,?,?)",
                               [table["table_no"], 2, sources.encoded({"T-1": "T-2", "12.50": "7.50"}), "{}"])
        for key in ("index_backend", "index_member", "index_version"):
            table.pop(key)
        table.update(data_path=str(database), index_sha256=workbooks.digest_file(database))
        inventory.pop("index_version")
        inventory["sha256"] = sources.inventory_fingerprint(inventory["files"], [])
        original = sources.encoded(inventory)
        verify_catalog(inventory)
        self.assertEqual([2], [record["row"] for record in sources.iter_records(inventory, table["id"])])
        self.assert_unresolved(inventory, table, "source_population_incompatible")
        self.assertEqual(original, sources.encoded(inventory))
        verify_catalog(inventory)

    def test_retained_single_column_header_is_rejected_without_scanning_body(self):
        path = self.source([["Identifier"]] + [[f"entry-{i}"] for i in range(1000)], ".csv")
        inventory, _ = self.legacy(path, version="v15", header_row=1, header_values=["Identifier"],
            records=[(i + 2, [f"entry-{i}"], {}) for i in range(1000)])
        original_reader, inspected = sources.iter_records, []
        def bounded_records(*args):
            for record in original_reader(*args):
                inspected.append(record["row"])
                if len(inspected) > 63:
                    raise AssertionError("Compatibility rescanned beyond the original 64-row heading window")
                yield record
        with patch.object(sources, "iter_records", bounded_records), self.assertRaises(sources.SourceCompatibilityError):
            sources.verify_inventory_integrity(inventory, require_current_reader=True)
        self.assertEqual([], inspected)

    def test_inferred_legacy_headers_require_new_capture_but_native_declarations_remain_valid(self):
        for suffix, native, heading in ((".csv", False, ["Identifier", "Amount"]),
                                        (".xlsx", False, ["Identifier", "Amount"]),
                                        (".xlsx", True, ["Identifier", "2030"])):
            with self.subTest(suffix=suffix, native=native):
                path = self.source([heading, ["T-1", 10], ["T-2", 20]], suffix, native=native)
                if native:
                    # The intrinsic table declaration has the same row contract.
                    with patch.object(sources, "INDEX_VERSION", "v15"):
                        inventory, table = self.index()
                else:
                    inventory, table = self.legacy(path, version="v15", header_row=1, header_values=heading,
                        records=[(2, ["T-1", "10"], {}), (3, ["T-2", "20"], {})])
                original = sources.encoded(inventory)
                if native:
                    sources.verify_inventory_integrity(inventory, require_current_reader=True)
                else:
                    with self.assertRaises(sources.SourceCompatibilityError):
                        sources.verify_inventory_integrity(inventory, require_current_reader=True)
                if native:
                    task, context = self.task_context(inventory, table)
                    result = execution.execute_task(task, context)
                    self.assertEqual("2", result["value"], result)
                    self.assertTrue(execution.verify_task(task, result, context)["passed"])
                else:
                    self.assertEqual([2, 3], [r["row"] for r in sources.iter_records(inventory, table["id"])])
                    self.assert_unresolved(inventory, table, "source_population_incompatible")
                self.assertEqual(original, sources.encoded(inventory))

    def test_two_text_labels_with_a_header_error_keep_the_entire_candidate_unresolved(self):
        path = self.source([["Identifier", "Amount", "=UNKNOWN()"], ["T-1", 10, 4], ["T-2", 20, 5]])
        current, current_table = self.index()
        self.assertIsNone(current_table["metadata"]["header_row"])
        self.assertEqual([1, 2, 3], [r["row"] for r in sources.iter_records(current, current_table["id"])])
        self.assertIn("C1", current_table["metadata"]["header_evidence"]["unavailable_cells"])
        self.assert_unresolved(current, current_table, "ambiguous")
        for version in ("v15", "v16", "v17"):
            with self.subTest(version=version):
                inventory, table = self.legacy(path, version=version, header_row=1,
                    header_values=["Identifier", "Amount", None],
                    header_evidence={"unavailable_cells": {"C1": "=UNKNOWN()"}},
                    records=[(2, ["T-1", "10", "4"], {}), (3, ["T-2", "20", "5"], {})])
                self.assertEqual([2, 3], [r["row"] for r in sources.iter_records(inventory, table["id"])])
                self.assert_unresolved(inventory, table, "source_population_incompatible")

    def test_multiple_text_values_and_repeated_unavailable_shape_do_not_prove_a_header(self):
        for suffix in (".xlsx", ".xlsb"):
            for later_transition in (False, True):
                with self.subTest(suffix=suffix, later_transition=later_transition):
                    rows = [["T-1", "West", "=UNKNOWN()"], ["T-2", "East", "=UNKNOWN()"]]
                    if later_transition:
                        rows.append(["T-3", 20, "=UNKNOWN()"])
                    self.source(rows, suffix)
                    inventory, table = self.index()
                    records = list(sources.iter_records(inventory, table["id"]))
                    self.assertEqual(list(range(1, len(rows) + 1)), [record["row"] for record in records])
                    self.assertIsNone(table["metadata"]["header_row"])
                    self.assertEqual("ambiguous_header", records[0]["evidence"]["row_role"])
                    self.assertEqual("C1", records[0]["evidence"]["unavailable_fields"]["Column C"]["cell"])
                    self.assert_unresolved(inventory, table, "ambiguous")

    def test_retained_v15_multiple_text_values_need_the_same_header_boundary_evidence(self):
        for suffix in (".xlsx", ".xlsb"):
            for later_transition in (False, True):
                with self.subTest(suffix=suffix, later_transition=later_transition):
                    rows = [["T-1", "West", "=UNKNOWN()"], ["T-2", "East", "=UNKNOWN()"]]
                    records = [(2, ["T-2", "East", None], {"unavailable_cells": {"C2": "=UNKNOWN()"},
                        "unavailable_fields": {"Column C": {"cell": "C2", "category": "unsupported", "detail": "=UNKNOWN()"}}})]
                    if later_transition:
                        rows.append(["T-3", 20, "=UNKNOWN()"])
                        records.append((3, ["T-3", "20", None], {"unavailable_cells": {"C3": "=UNKNOWN()"},
                            "unavailable_fields": {"Column C": {"cell": "C3", "category": "unsupported", "detail": "=UNKNOWN()"}}}))
                    path = self.source(rows, suffix)
                    inventory, table = self.legacy(path, version="v15", header_row=1,
                        header_values=["T-1", "West", None], header_evidence={"unavailable_cells": {"C1": "=UNKNOWN()"}},
                        records=records)
                    self.assert_unresolved(inventory, table, "source_population_incompatible")
                    verify_catalog(inventory)

    def test_multi_label_unavailable_only_row_cannot_certify_an_empty_population(self):
        self.source([["T-1", "West", "=UNKNOWN()"]])
        inventory, table = self.index()
        self.assertEqual([1], [record["row"] for record in sources.iter_records(inventory, table["id"])])
        self.assert_unresolved(inventory, table, "ambiguous")

    def test_numeric_merged_hierarchy_does_not_authorize_an_unavailable_header(self):
        path = self.source([["Export"], ["2025", None, "2026"],
                            ["Transaction", "Rate", "%", "=UNKNOWN()"], ["Item", "low", "percent", "result"]])
        book = load_workbook(path)
        book.active.merge_cells("A1:D1")
        book.active.merge_cells("A2:B2")
        book.active.merge_cells("C2:D2")
        book.save(path)
        current, current_table = self.index()
        self.assertIsNone(current_table["metadata"]["header_row"])
        self.assertEqual(3, current_table["metadata"]["header_candidate"]["row"])
        self.assertEqual([1, 2, 3, 4], [r["row"] for r in sources.iter_records(current, current_table["id"])])
        self.assert_unresolved(current, current_table, "ambiguous")
        for version in ("v15", "v16", "v17"):
            with self.subTest(version=version):
                inventory, table = self.legacy(path, version=version, header_row=3,
                    header_values=["Transaction", "Rate", "%", None],
                    header_evidence={"unavailable_cells": {"D3": "=UNKNOWN()"}},
                    preamble=[{"row": 1, "values": ["Export"], "horizontal_merges": ["A1:D1"]},
                              {"row": 2, "values": ["2025", None, "2026"], "horizontal_merges": ["A2:B2", "C2:D2"]}],
                    records=[(4, ["Item", "low", "percent", "result"], {})])
                self.assertEqual([4], [r["row"] for r in sources.iter_records(inventory, table["id"])])
                self.assert_unresolved(inventory, table, "source_population_incompatible")


if __name__ == "__main__":
    unittest.main()
