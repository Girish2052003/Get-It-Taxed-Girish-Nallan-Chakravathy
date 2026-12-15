"""Captured page sizes change transport load without discarding audit evidence."""

import copy
import json
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

from getittaxed.config import ConfigurationError, DEFAULTS, SettingsStore
from getittaxed.contracts import fingerprint
from getittaxed.planning import PlanningPaused, TemplatePlanner
from getittaxed.planning_context import REQUEST_BYTES, request_bytes, wire_size
from getittaxed.providers import ProviderUnavailable
from getittaxed.repair_context import RepairDocuments, paged_request
from getittaxed.runtime_configuration import make_revision, require_same_limits, validate_history


class InventoryTransport:
    """Record actual delivered pages; this does not assert financial interpretation."""

    def __init__(self, settings, *, interrupt=False):
        self.settings = copy.deepcopy(settings)
        self.calls = []
        self.interrupt = interrupt

    def request_json(self, role, system, user, schema):
        self.calls.append(copy.deepcopy(user))
        if self.interrupt:
            self.interrupt = False
            raise ProviderUnavailable("The selected endpoint disconnected")
        if "proposal" in user:
            return {"accepted": True, "issues": []}
        return {"requirements": [], "scope": {}, "issues": []}


def restored_records(records):
    """Reassemble independently by original offsets and verify each record hash."""
    complete, groups = [], defaultdict(dict)
    for record in records:
        if "json_fragment" not in record:
            complete.append(record)
        else:
            groups[record["record_id"]][record["offset"]] = record
    for identity, pieces in groups.items():
        text, offset, finished = "", 0, False
        for start, piece in sorted(pieces.items()):
            if finished or start != offset:
                raise AssertionError("Evidence fragments were omitted or reordered")
            text += piece["json_fragment"]
            offset += len(piece["json_fragment"])
            finished = piece["final"]
        if not finished:
            raise AssertionError("The final evidence fragment was omitted")
        value = json.loads(text)
        if fingerprint(value) != identity:
            raise AssertionError("Reconstructed evidence differs from its original commitment")
        complete.append(value)
    return complete


class PlanningPageSettings(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        cells = [{"address": f"A{number}", "value": f"Original {number}: " + "Ω வரி  " * 24,
                  "formula": None, "style": number % 3, "kind": "value", "data_type": "s"}
                 for number in range(1, 21)]
        cells += [{"address": "B7", "value": "Long original evidence\n" + "éΩ" * 2400,
                   "formula": None, "style": 8, "kind": "value", "data_type": "s"},
                  {"address": "C8", "value": None, "formula": "=A1+A2", "style": 2,
                   "kind": "formula", "data_type": "f"}]
        cells += [{"address": f"D{number}", "value": None, "formula": None,
                   "style": 9, "kind": "blank", "data_type": "n", "number_format": "0.00%",
                   "number_format_id": 10, "number_format_status": "resolved", "number_format_source": "cell"}
                  for number in range(1, 18)]
        cells[0].update(number_format="#,##0.00;[Red](#,##0.00)", number_format_id=164,
                        number_format_status="resolved", number_format_source="column")
        sheets = [{"name": "Current wording Ω", "cells": cells, "state": "visible",
                   "merged_ranges": ["E1:F1"], "dimensions": "A1:F20",
                   "instructions": [{"kind": "comment", "cell": "A2", "text": "Preserve  two spaces\nand this instruction."}]}]
        self.template = {"sha256": fingerprint(sheets), "sheets": sheets, "metadata": {}}

    def collect(self, settings, directory, template=None):
        gateway = InventoryTransport(settings)
        planner = TemplatePlanner(gateway, directory)
        planner.inventory_requirements(template or self.template)
        batches = [call["input"]["workbook"] for call in gateway.calls
                   if "input" in call and call["input"].get("inventory_origin") != "blind_verifier"]
        records = [entry for batch in batches for page in batch for entry in page["entries"]]
        return gateway, batches, restored_records(records)

    def test_settings_persist_the_page_size_and_reject_invalid_resource_values(self):
        store = SettingsStore(self.root / "settings")
        self.assertEqual(store.get().get("planning_page_bytes"), 11000)
        saved = store.save({**DEFAULTS, "planning_page_bytes": 4096})
        self.assertEqual(saved["planning_page_bytes"], 4096)
        self.assertEqual(SettingsStore(self.root / "settings").get()["planning_page_bytes"], 4096)
        for invalid in (False, 0, 2047, 65537, "4096", 4096.0):
            with self.subTest(value=invalid), self.assertRaises(ConfigurationError):
                store.save({**DEFAULTS, "planning_page_bytes": invalid})
        self.assertEqual(store.get()["planning_page_bytes"], 4096)

    def test_explicit_larger_pages_retain_the_legacy_envelope_and_full_originals(self):
        store = SettingsStore(self.root / "settings")
        selected = store.save({**DEFAULTS, "planning_page_bytes": 65536})
        self.assertEqual(selected["planning_page_bytes"], 65536)
        self.assertEqual(request_bytes(22000), REQUEST_BYTES)
        self.assertEqual(request_bytes(65536), 262144)
        changed = copy.deepcopy(self.template)
        changed["sheets"][0]["cells"] = [
            {"address": f"A{i}", "value": "Line 海 " * 400 + str(i)} for i in range(1, 44)]
        changed["sha256"] = fingerprint(changed["sheets"])
        _, before, originals = self.collect({"planning_page_bytes": 22000}, self.root / "before", changed)
        _, after, expanded = self.collect(selected, self.root / "after", changed)
        self.assertEqual(originals, expanded)
        self.assertGreater(len(before), len(after))
        self.assertGreater(max(map(wire_size, after)), REQUEST_BYTES)
        self.assertTrue(all(wire_size(page["entries"]) <= 65536 for group in after for page in group))

    def test_explicit_large_repair_evidence_is_delivered_under_the_same_ceiling(self):
        task = {"sheet": "Schedule", "target": "B7", "depends_on": [], "operation": {},
                "requirement_refs": [{"text": "海" * 21000}]}
        context = {"scope": {}, "inventory": {}, "settings": {"planning_page_bytes": 65536}}
        docs = RepairDocuments(task, context)
        calls = []

        class Gateway:
            def request_json(self, role, system, user, schema, **options):
                calls.append(user)
                return {"ok": True}

        paged_request(Gateway(), "repair", "Review", docs.input, {"properties": {}},
                      docs, {}, lambda: None, "test")
        self.assertEqual(len(calls), 1)
        evidence = calls[0]["retrieved_documents"][0]["entries"]
        self.assertEqual(evidence[-1]["value"], task["requirement_refs"][0]["text"])
        self.assertGreater(wire_size(evidence), REQUEST_BYTES // 2)

    def test_smaller_pages_deliver_every_exact_cell_note_formula_and_geometry_record(self):
        _, old_batches, old_records = self.collect({}, self.root / "default")
        _, small_batches, small_records = self.collect({"planning_page_bytes": 2048}, self.root / "small")
        self.assertGreater(len(small_batches), len(old_batches))
        self.assertLess(max(len(json.dumps(batch).encode()) for batch in small_batches),
                        max(len(json.dumps(batch).encode()) for batch in old_batches))
        self.assertEqual(sorted(old_records, key=fingerprint), sorted(small_records, key=fingerprint))
        actual = {entry["cell"]["address"]: entry["cell"] for entry in small_records if "cell" in entry}
        expected = {cell["address"]: cell for cell in self.template["sheets"][0]["cells"]
                    if cell["value"] is not None or cell["formula"]}
        self.assertEqual(actual, expected)
        self.assertTrue(any("instructions" in entry for entry in small_records))
        self.assertTrue(any("blank_areas" in entry for entry in small_records))
        self.assertTrue(any("merged_ranges" in entry for entry in small_records))

    def test_mutated_wording_and_new_sheet_reach_the_model_without_stale_pages(self):
        changed = copy.deepcopy(self.template)
        changed["sheets"][0]["cells"][0]["value"] = "Use the current threshold > 57, not the previous wording."
        changed["sheets"].append({"name": "New schedule", "cells": [
            {"address": "J41", "value": "Current new requirement", "formula": None, "style": 4}]})
        changed["sha256"] = fingerprint(changed["sheets"])
        _, batches, records = self.collect({"planning_page_bytes": 2048}, self.root / "changed", changed)
        self.assertEqual({page["name"] for batch in batches for page in batch}, {"Current wording Ω", "New schedule"})
        cells = [record["cell"] for record in records if "cell" in record]
        self.assertIn(changed["sheets"][0]["cells"][0], cells)
        self.assertIn(changed["sheets"][1]["cells"][0], cells)
        self.assertNotIn(self.template["sheets"][0]["cells"][0], cells)

    def test_legacy_absent_default_resumes_without_new_fingerprints_or_attempts(self):
        directory = self.root / "resumed"
        old = TemplatePlanner(InventoryTransport({}, interrupt=True), directory)
        with self.assertRaises(PlanningPaused):
            old.inventory_requirements(self.template)
        before = json.loads((directory / "planning-checkpoints.json").read_text())
        self.assertEqual(before["inventory:page:1"]["attempts"], 1)
        fresh = InventoryTransport({"planning_page_bytes": 11000})
        TemplatePlanner(fresh, directory).inventory_requirements(self.template)
        after = json.loads((directory / "planning-checkpoints.json").read_text())
        self.assertEqual(before["inventory:page:1"]["fingerprint"], after["inventory:page:1"]["fingerprint"])
        self.assertEqual(after["inventory:page:1"]["attempts"], 1)
        self.assertTrue(after["inventory:page:1"]["accepted"])
        repeated = InventoryTransport({})
        TemplatePlanner(repeated, directory).inventory_requirements(self.template)
        self.assertEqual(repeated.calls, [])
        self.assertEqual(after, json.loads((directory / "planning-checkpoints.json").read_text()))

    def test_model_switch_accepts_legacy_default_but_cannot_replace_the_page_layout(self):
        original = copy.deepcopy(DEFAULTS)
        original.pop("planning_page_bytes", None)
        updated = {**copy.deepcopy(original), "planning_page_bytes": 11000,
                   "profiles": [{"id": "new-model"}], "roles": {"planner": "new-model"}}
        require_same_limits(original, updated)
        record = {"settings": original}
        revision = make_revision(record, updated, "2026-12-09T00:00:00+00:00")
        record.update(initial_execution_settings=original, settings=updated, configuration_revisions=[revision])
        self.assertEqual(validate_history(record), original)
        with self.assertRaisesRegex(ValueError, "limits|budgets"):
            require_same_limits(updated, {**updated, "planning_page_bytes": 4096})
        directory = self.root / "committed"
        self.collect({}, directory)
        before = (directory / "planning-checkpoints.json").read_bytes()
        with self.assertRaisesRegex(PlanningPaused, "planning contract"):
            self.collect({"planning_page_bytes": 2048}, directory)
        self.assertEqual((directory / "planning-checkpoints.json").read_bytes(), before)

    def test_repair_retrieval_uses_the_captured_page_size_without_losing_receipts(self):
        receipt = {"value": "literal Ω\n" * 1700, "writes": [], "evidence": {}}
        task = {"sheet": "Current", "target": "A1", "requirement_refs": [], "depends_on": ["Upstream!B1"],
                "operation": {"type": "expression", "expression": "amount", "variables": {"amount": "Upstream!B1"}}}
        context = {"settings": {"planning_page_bytes": 2048}, "scope": {}, "inventory": {},
                   "upstream": {"Upstream!B1": receipt}}
        documents = RepairDocuments(task, context)
        name = next(name for name in documents.values if name.endswith(":value"))
        pages, number = [], 1
        while True:
            page = documents.read(name, number)
            pages.append(page)
            if not page["has_more"]:
                break
            number += 1
        self.assertTrue(all(len(json.dumps(page["entries"], ensure_ascii=False).encode()) <= 2048 for page in pages))
        self.assertEqual(restored_records([entry for page in pages for entry in page["entries"]]),
                         [{"path": [], "value": receipt["value"]}])


if __name__ == "__main__":
    unittest.main()
