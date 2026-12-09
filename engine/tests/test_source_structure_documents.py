"""Models can inspect original headings before proposing section bindings."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed import sources
from getittaxed.planning_context import PlanningDocuments, wire_size
from getittaxed.contracts import PlanError, fingerprint


def restore(entries):
    values, fragments = [], {}
    for item in entries:
        if "json_fragment" not in item:
            values.append(item)
        else:
            fragments.setdefault(item["record_id"], []).append(item)
    for identity, pieces in fragments.items():
        text, next_offset = "", 0
        for piece in sorted(pieces, key=lambda value: value["offset"]):
            if piece["offset"] != next_offset:
                raise AssertionError("Source structure was omitted")
            text += piece["json_fragment"]; next_offset += len(piece["json_fragment"])
        value = json.loads(text)
        if fingerprint(value) != identity:
            raise AssertionError("Source structure changed during paging")
        values.append(value)
    return values


class SourceStructureDocuments(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); incoming = self.root / "SOURCE"; incoming.mkdir()
        book = Workbook(); page = book.active; page.title = "Arbitrary export"
        page.append(["Current report"]); page.append(["Reference", "Units", "Amount"])
        self.labels = []
        for index in range(12):
            label = "NAME : " + str(index) + " Ω " + "Current  literal\n" * (220 if index == 5 else 1)
            self.labels.append(label)
            page.append([label]); row = page.max_row
            if index != 8:
                page.merge_cells(start_row=row, start_column=1, end_row=row, end_column=3)
            page.append(["transaction " + str(index), index + 1, str(index + 2)])
        book.save(incoming / "unfixed.xlsx")
        self.inventory = sources.index_sources(incoming, self.root / "cache")
        self.table = self.inventory["tables"][0]
        self.template = {"sha256": "a" * 64, "sheets": [], "metadata": {}}

    def read_all(self, documents, name):
        first = documents.read(name)
        return restore([entry for number in range(1, first["pages"] + 1)
                        for entry in documents.read(name, number)["entries"]])

    def test_table_links_to_lazy_lossless_original_structure_and_uncertain_headings(self):
        original = copy.deepcopy(self.inventory)
        with patch.object(sources, "iter_structural_records", wraps=sources.iter_structural_records) as rows:
            documents = PlanningDocuments(self.template, self.inventory, 2048, lazy_table_details=True)
            self.assertEqual(rows.call_count, 0)
            table = self.read_all(documents, "table:" + self.table["id"])
            link = next(item["value"] for item in table if item.get("key") == "structure_document")
            self.assertEqual(rows.call_count, 0)
            entries = self.read_all(documents, link["document"])
            self.assertEqual(rows.call_count, 1)
            self.assertGreater(documents.read(link["document"])["pages"], 1)
        records = [item["source_record"] for item in entries]
        self.assertEqual({item["row"] for item in records}, {1, 2, *range(3, 27, 2)})
        self.assertEqual([item["values"]["Reference"] for item in sorted(records, key=lambda value: value["row"])],
                         ["Current report", "Reference", *self.labels])
        for item in entries:
            record = item["source_record"]
            self.assertEqual(item["physical_cells"]["Reference"], "A" + str(record["row"]))
            self.assertEqual(item["table_id"], self.table["id"])
            self.assertEqual(record["evidence"]["sha256"], self.table["sha256"])
            self.assertNotEqual(record["evidence"].get("row_role"), "detail")
        uncertain = next(item for item in records if item["row"] == 19)
        self.assertEqual(uncertain["evidence"]["row_role"], "ambiguous_section")
        self.assertEqual(original, self.inventory)
        self.assertTrue(all(wire_size(page) <= 2048 for page in documents.docs[link["document"]]))

    def test_modified_index_is_not_admitted_as_original_structural_evidence(self):
        documents = PlanningDocuments(self.template, self.inventory)
        table = self.read_all(documents, "table:" + self.table["id"])
        name = next(item["value"]["document"] for item in table if item.get("key") == "structure_document")
        path = Path(self.table["data_path"])
        with path.open("ab") as stream:
            stream.write(b"tampered-after-inventory")
        with self.assertRaisesRegex(ValueError, "hash|integrity"):
            documents.read(name)

    def test_planner_retrieval_and_repair_documents_deliver_the_same_original_headings(self):
        from getittaxed.planning import TemplatePlanner, REVIEW_SCHEMA
        from getittaxed.repair_context import RepairDocuments
        name, delivered = "source-structure:" + self.table["id"], []
        class Reader:
            settings = {"planning_page_bytes": 2048}
            def request_json(self, role, system, data, schema):
                page = data.get("retrieved")
                if page is None:
                    return {"read": {"document": name, "page": 1}, "notes": "Inspect current source headings"}
                delivered.extend(page["entries"])
                if page["page"] < page["pages"]:
                    return {"read": {"document": name, "page": page["page"] + 1}, "notes": "Continue reading original headings"}
                return {"accepted": True, "issues": []}
        planner = TemplatePlanner(Reader(), self.root / "run")
        planner._prepare(self.template, self.inventory)
        result = planner._ask("verifier", "Inspect the current headings.", {"input": {}}, REVIEW_SCHEMA, {})
        self.assertTrue(result["accepted"])
        planner_records = restore(delivered)
        task = {"sheet": "Output", "target": "A1", "requirement_refs": [], "depends_on": [], "operation": {}}
        repair = RepairDocuments(task, {"inventory": self.inventory, "scope": {}, "settings": Reader.settings})
        first = repair.read(name, 1)
        repair_records = restore([entry for page in range(1, first["pages"] + 1) for entry in repair.read(name, page)["entries"]])
        self.assertEqual(planner_records, repair_records)
        self.assertEqual({item["source_record"]["values"]["Reference"] for item in planner_records},
                         {"Current report", "Reference", *self.labels})


if __name__ == "__main__":
    unittest.main()
