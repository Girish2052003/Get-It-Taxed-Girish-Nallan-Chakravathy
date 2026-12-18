"""Lossless inventory packing and pre-index reservation checks on synthetic inputs."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from openpyxl import Workbook

from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.contracts import PlanError, canonical, fingerprint
from getittaxed.planning import (PlanningBudgetInsufficient, PlanningContractIncompatible,
                                 TemplatePlanner, inventory_inputs)
from getittaxed.planning_context import PlanningDocuments, expand_sheet_entry, wire_size
from getittaxed import planning_selection, service
from getittaxed.providers import ProviderGateway


def settings(**overrides):
    profile = {"id": "local", "protocol": "openai_responses", "model": "fixture",
               "base_url": "http://127.0.0.1:11111/v1", "max_output_tokens": 32768}
    return {**copy.deepcopy(DEFAULTS), "planning_page_selection": "automatic",
            "profiles": [profile], "roles": dict.fromkeys(("planner", "verifier", "repair"), "local"),
            **overrides}


def wide_layout(n=1800):
    # The first six full-width ranges fit the explicit geometry limit.
    areas = [f"B{i}:XFD{i}" for i in range(1, n + 1)]
    sheets = [{"name": "Records", "cells": [{"address": "A1", "value": "List records."}],
               "merged_ranges": areas, "symbolic_ranges": [
                   {"range": area, "category": "merged"} for area in areas[6:]]}]
    return {"sha256": fingerprint(sheets), "sheets": sheets}


def decode(documents):
    return [(page["name"], original) for batch in inventory_inputs(documents)
            for page in batch["workbook"] for record in page["entries"]
            for original in expand_sheet_entry(record)]


class InventoryPreflight(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_underfunded_nine_batches_fit_the_same_budget_without_dropping_evidence_or_review(self):
        template, config = wide_layout(), settings()
        before = copy.deepcopy((template, config))
        sent = []
        def answer(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": []})
            body = json.loads(request.content)
            self.assertEqual(32768, body["max_output_tokens"])
            payload = json.loads(body["input"])
            sent.append(payload)
            response = ({"accepted": True, "issues": []} if "proposal" in payload else
                        {"requirements": [], "scope": {}, "issues": []})
            return httpx.Response(200, json={"status": "completed", "output": [
                {"type": "message", "status": "completed", "content": [
                    {"type": "output_text", "text": json.dumps(response)}]}]})
        gateway = ProviderGateway(config, transport=httpx.MockTransport(answer))
        legacy = PlanningDocuments(template, {}, compact_inventory=True)
        self.assertEqual(len(list(inventory_inputs(legacy))), 9)
        commitment = {"template_sha256": template["sha256"]}
        selection = planning_selection.retained_planning_selection(gateway, template, self.root, commitment)
        self.assertEqual(selection["status"], "unknown")
        planner = TemplatePlanner(gateway, self.root)
        planner.inventory_requirements(template)
        self.assertEqual(canonical(decode(legacy)), canonical(decode(planner.documents)))
        self.assertEqual(before, (template, config))
        batches = list(inventory_inputs(planner.documents))
        self.assertLess(len(batches), 9)
        self.assertEqual(len(sent), 3 * len(batches))
        self.assertLessEqual(gateway.budget.snapshot()["reserved_tokens"], 1_000_000)
        for i, batch in enumerate(batches):
            first, review, blind = sent[3*i:3*i+3]
            self.assertEqual(first["input"], batch)
            self.assertEqual(review["requirements_and_evidence"], batch)
            self.assertEqual(blind["input"], {**batch, "inventory_origin": "blind_verifier"})
            self.assertNotIn("proposal", blind)
        # Reopening with a larger routing allowance must not repage accepted work.
        spent = gateway.budget.snapshot()
        config["profiles"][0]["max_output_tokens"] = 1024
        self.assertEqual(selection, planning_selection.retained_planning_selection(
            gateway, template, self.root, commitment))
        TemplatePlanner(gateway, self.root).inventory_requirements(template)
        self.assertEqual(spent, gateway.budget.snapshot())

    def test_impossible_run_does_not_index_or_contact_the_provider(self):
        source = self.root / "source"
        source.mkdir()
        (source / "rows.csv").write_text("Item,Value\nOne,1\n", encoding="utf-8")
        path = self.root / "input.xlsx"
        book = Workbook()
        for row in range(1, 120):
            book.active[f"A{row}"] = "Read all rows including duplicates " * 12 + str(row)
        book.save(path)
        app = service.Application(self.root / "app")
        self.addCleanup(app.shutdown)
        app.store.save(settings(max_tokens_per_run=2_000_000, max_run_cost_usd="0.05",
                                max_usd_per_million_tokens="1"))
        with patch.object(app, "_launch"):
            run = app.start({"execution_mode": "agentic", "template_path": str(path),
                             "source_path": str(source), "output_dir": str(self.root / "reports")})["run_id"]
        initial = copy.deepcopy(app.record(run)["settings"])
        directory = app._run_path(run)
        with patch.object(service, "index_sources") as index, patch.object(ProviderGateway, "_http") as outbound:
            for _ in range(2):
                app._run(run, threading.Event())
                index.assert_not_called()
                outbound.assert_not_called()
                record = app.record(run)
                self.assertEqual(record["status"], "waiting", record["issues"])
                issue = record["issues"][0]
                self.assertEqual(issue["category"], "planning_budget_insufficient")
                self.assertEqual(issue["remaining_reserved_tokens"], 50000)
                self.assertGreater(issue["minimum_inventory_reserved_tokens"], 50000)
                self.assertEqual(record["settings"], initial)
                self.assertFalse(record.get("source_capture"))
                self.assertEqual(issue["used_model_requests"], 0)
                for name in ("model-budget.sqlite", "planning-checkpoints.json", "source-inventory.json",
                             "input-commitment.json", "planning-page-selection.json"):
                    self.assertFalse((directory / name).exists(), name)

    def test_exact_native_count_projection_matches_adaptive_dispatch_and_replay(self):
        template = wide_layout(850)
        # An allowance of 11 forces a smaller representation before measurement.
        config = settings(max_tool_calls=11, max_tokens_per_run=5_000_000)
        config["profiles"][0]["capabilities"] = {"max_input_tokens": 70000}
        counts = []
        def endpoint(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": []})
            self.assertTrue(request.url.path.endswith("/responses/input_tokens"))
            counts.append(json.loads(request.content))
            return httpx.Response(200, json={"input_tokens": 2000})

        gateway = ProviderGateway(config, transport=httpx.MockTransport(endpoint))
        commitment = {"template_sha256": template["sha256"]}
        selection = planning_selection.retained_planning_selection(gateway, template, self.root, commitment)
        self.assertTrue(selection["dense_inventory"])
        self.assertEqual(selection["status"], "measured")
        planner = TemplatePlanner(gateway, self.root)
        planner._prepare(template, {})
        batches = list(inventory_inputs(planner.documents))
        envelopes = list(planning_selection._initial_inventory_envelopes(
            template, 11000, compact_inventory=True, dense_inventory=True))
        self.assertEqual(len(envelopes), len(counts))
        for (role, n, system, payload, schema), counted in zip(envelopes, counts, strict=True):
            batch = batches[n-1]
            self.assertEqual(payload["input"], batch if role == "planner"
                             else {**batch, "inventory_origin": "blind_verifier"})
            body = gateway.prepare_json_request(role, system, payload, schema)["body"]
            self.assertEqual(counted, {k: v for k, v in body.items() if k not in ("store", "max_output_tokens")})
        self.assertEqual(len(counts), gateway.budget.snapshot()["calls"])
        self.assertLessEqual(len(counts) + 3*len(batches), config["max_tool_calls"])
        with patch("getittaxed.planning.READ_LANGUAGE", "Different retrieval rules"), self.assertRaises(
                PlanningContractIncompatible):
            planning_selection.retained_planning_selection(gateway, template, self.root, commitment)
        self.assertEqual(len(envelopes), gateway.budget.snapshot()["calls"])

    def test_legacy_and_manual_layout_retained_without_upgrade_and_no_ledger_rewrite(self):
        template = wide_layout()
        chosen = {"template_sha256": template["sha256"], "status": "unknown", "compact_inventory": True,
                  "selected_page_bytes": 11000}
        path = self.root / "planning-page-selection.json"
        atomic_json(path, chosen)
        from getittaxed.updates import sha256_file
        commitment = {"planning_selection_sha256": sha256_file(path)}
        before = path.read_bytes()
        gateway = ProviderGateway(settings())
        self.assertEqual(chosen, planning_selection.retained_planning_selection(gateway, template, self.root, commitment))
        with self.assertRaises(PlanningBudgetInsufficient) as paused:
            TemplatePlanner(gateway, self.root).inventory_requirements(template)
        self.assertEqual(paused.exception.details["minimum_inventory_requests"], 27)
        self.assertEqual(before, path.read_bytes())
        self.assertEqual(gateway.budget.snapshot()["calls"], 0)

        manual = settings(planning_page_selection="manual")
        directory = self.root / "manual"
        directory.mkdir()
        with self.assertRaises(PlanningBudgetInsufficient):
            planning_selection.preflight_inventory_budget(manual, template, directory)
        receipt = json.loads((directory / "inventory-capacity.json").read_text())
        self.assertEqual(len(receipt["candidate_layouts"]), 1)
        self.assertFalse(receipt["candidate_layouts"][0]["dense_inventory"])
        ledger = directory / "model-budget.sqlite"
        ledger.write_bytes(b"existing-ledger")
        planning_selection.preflight_inventory_budget(manual, template, directory)
        self.assertEqual(ledger.read_bytes(), b"existing-ledger")

    def test_fresh_projection_floor_at_the_boundary_and_under_declared_limits(self):
        config, template = settings(planning_page_selection="manual"), wide_layout(750)
        calls, reserved = planning_selection._fresh_floor(config, template, 11000, dense=False, cancel=None)
        for dc in (-1, 0, 1):
            for dt in (-1, 0, 1):
                config.update(max_tool_calls=calls + dc, max_tokens_per_run=reserved + dt)
                with self.subTest(dc=dc, dt=dt):
                    if dc < 0 or dt < 0:
                        with self.assertRaises(PlanningBudgetInsufficient) as paused:
                            planning_selection.preflight_inventory_budget(config, template, self.root)
                        self.assertEqual(paused.exception.details["minimum_inventory_requests"], calls)
                        self.assertEqual(paused.exception.details["minimum_inventory_reserved_tokens"], reserved)
                    else:
                        planning_selection.preflight_inventory_budget(config, template, self.root)
        self.assertFalse((self.root / "model-budget.sqlite").exists())

    def test_bounded_all_possible_automatic_outcomes_never_deny_affordable_inventory(self):
        from itertools import product
        # The three possible sizes are 8192, 4096 and 2048. For each, consider
        # every product of below, equal, above and unknown for both resources.
        settings_by_size = settings(planning_page_bytes=8192, max_tool_calls=6, max_tokens_per_run=100)
        limits = list(product((3, 6, 9), (50, 100, 150))) + [None]
        calls = 0
        with patch.object(planning_selection, "atomic_json"), patch.object(
                planning_selection, "_initial_layout") as layouts:
            for outcome in product(limits, repeat=3):
                layouts.side_effect = [PlanError("no certain projection") if pair is None else
                                       (False, pair) for pair in outcome]
                denied = False
                try:
                    planning_selection.preflight_inventory_budget(settings_by_size, {"sha256": "a"*64}, self.root)
                except PlanningBudgetInsufficient as exc:
                    denied = True
                    self.assertTrue(all(pair is not None and (pair[0] > 6 or pair[1] > 100)
                                        for pair in outcome))
                    self.assertEqual(exc.details["minimum_inventory_requests"], min(x[0] for x in outcome))
                    self.assertEqual(exc.details["minimum_inventory_reserved_tokens"], min(x[1] for x in outcome))
                self.assertEqual(denied, (all(pair and pair[0] > 6 for pair in outcome)
                                          or all(pair and pair[1] > 100 for pair in outcome)))
                calls += 1
        self.assertEqual(calls, 1000)

    def test_dense_shape_order_types_page_limits_and_citation_visibility(self):
        from getittaxed.planning_context import entry_count, inventory_window
        cells = [{"address": f"A{i}", "value": f"Å  成績 {i}\n", "formula": None} for i in range(1, 90)]
        validations = [{"range": f"B{i}", "type": "list", "custom": [i % 2, {"test": val}]}
                       for i, val in enumerate([False, 0, 0.0, -0.0, True, 1, 1.0] * 5, 1)]
        sheets = [{"name": "First", "cells": cells, "data_validations": validations,
                   "instructions": [{"kind": "comment", "cell": f"B{i}", "text": f"Literal {i}  x"}
                                    for i in range(1, 20)],
                   "referenced_ranges": [f"B{i}:E{i}" for i in range(1, 100)]}]
        template = {"sha256": fingerprint(sheets), "sheets": sheets}
        expected = canonical(decode(PlanningDocuments(template, {}, 11000)))
        for limit in (2048, 2051, 3072, 4096, 11000, 22000, 65536):
            docs = PlanningDocuments(template, {}, limit, compact_inventory=True, dense_inventory=True)
            self.assertEqual(canonical(decode(docs)), expected)
            pages = docs.docs["sheet:First"]
            self.assertTrue(all(wire_size(page) <= limit for page in pages))
            page = docs.read("sheet:First")
            records = [r for entry in page["entries"] for r in expand_sheet_entry(entry)]
            self.assertEqual(entry_count(page), len(records))
            for bound in range(1, len(records)):
                left = inventory_window(page, 0, bound)
                right = inventory_window(page, bound, len(records))
                decoded = [r for part in (left, right) for e in part["entries"] for r in expand_sheet_entry(e)]
                self.assertEqual(canonical(decoded), canonical(records))
            if len(records) > 2:
                ref = {"requirements": [{"refs": [{"ref_id": records[1]["ref_id"]}]}], "scope": {}}
                docs.resolve_inventory_references(ref, [inventory_window(page, 0, 2)], [])
                with self.assertRaisesRegex(PlanError, "complete original"):
                    docs.resolve_inventory_references(ref, [inventory_window(page, 2, len(records))], [])


if __name__ == "__main__":
    unittest.main()
