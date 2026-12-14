"""Automatic evidence paging is measured before checkpoint identities exist."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from getittaxed.config import ConfigurationError, DEFAULTS, SettingsStore, atomic_json
from getittaxed.providers import ProviderGateway, ProviderUnavailable
from getittaxed.shared_budget import SharedBudget


def template():
    return {"sha256": "a" * 64, "metadata": {}, "sheets": [{"name": "Current audit", "cells": [
        {"address": f"A{i}", "value": "Current rule " + str(i) + " " + "αβγ" * 40, "formula": None, "kind": "text"}
        for i in range(1, 180)], "merged_ranges": [], "instructions": []}]}


def settings():
    profile = {"id": "local", "protocol": "openai_chat", "model": "user-alias", "base_url": "http://127.0.0.1:11111/v1",
               "max_output_tokens": 701, "capabilities": {"structured_output": True}}
    return {**copy.deepcopy(DEFAULTS), "planning_page_selection": "automatic", "max_tool_calls": 1000,
            "max_tokens_per_run": 100000000, "profiles": [profile], "roles": {"planner": "local", "verifier": "local"}}


class ContextSelectionTests(unittest.TestCase):
    def test_new_installations_choose_automatic_but_legacy_settings_keep_manual_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(directory)
            self.assertEqual(store.get().get("planning_page_selection"), "automatic")
            atomic_json(store.path, {"version": 1})
            self.assertEqual(store.get()["planning_page_selection"], "manual")
            saved = store.save({**DEFAULTS, "planning_page_selection": "automatic"})
            self.assertEqual(saved["planning_page_selection"], "automatic")
            with self.assertRaises(ConfigurationError):
                store.save({**DEFAULTS, "planning_page_selection": "guess_by_model_name"})

    def gateway(self, selected, sent, *, context=4000, unknown=False, budget=None):
        def endpoint(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"id": "user-alias", "owned_by": "llamacpp", "meta": {"n_ctx": context}}]})
            if unknown:
                return httpx.Response(404, json={"error": "unsupported"})
            body = json.loads(request.content); sent.append(body)
            # The fake server is the test oracle. Production never uses this
            # ratio; it accepts only a count returned by the selected endpoint.
            size = len(body["messages"][1]["content"].encode())
            return httpx.Response(200, json={"input_tokens": 1200 + size // 4})
        return ProviderGateway(selected, budget=budget, transport=httpx.MockTransport(endpoint))

    def test_selects_smaller_pages_by_counting_every_initial_request_and_preserves_input(self):
        from getittaxed.planning_selection import initial_inventory_requests, recommend_planning_pages
        data, selected, sent = template(), settings(), []
        before = copy.deepcopy(data)
        gateway = self.gateway(selected, sent)
        result = recommend_planning_pages(gateway, data)
        self.assertEqual(result["status"], "measured")
        self.assertLess(result["selected_page_bytes"], selected["planning_page_bytes"])
        expected = list(initial_inventory_requests(gateway, data, result["selected_page_bytes"]))
        checked = result["checked_requests"]
        self.assertEqual(len(checked), len(expected))
        self.assertTrue(all(row["input_tokens"] <= row["input_capacity"] for row in checked))
        self.assertTrue(all(request["body"] in sent for _, _, request in expected))
        self.assertEqual(data, before)
        self.assertEqual(selected["planning_page_bytes"], 11000)
        self.assertGreater(gateway.budget.snapshot()["calls"], len(checked))

    def test_manual_unknown_and_impossible_fit_are_distinct(self):
        from getittaxed.planning_selection import recommend_planning_pages
        selected = settings(); selected["planning_page_selection"] = "manual"
        no_io = ProviderGateway(selected, transport=httpx.MockTransport(lambda r: self.fail("manual mode must not contact a model")))
        self.assertEqual(recommend_planning_pages(no_io, template())["status"], "manual")
        selected["planning_page_selection"] = "automatic"
        unknown = self.gateway(selected, [], unknown=True)
        result = recommend_planning_pages(unknown, template())
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["selected_page_bytes"], 11000)
        self.assertEqual(unknown.budget.snapshot()["calls"], 1)
        impossible = self.gateway(selected, [], context=1000)
        with self.assertRaisesRegex(ProviderUnavailable, "context"):
            recommend_planning_pages(impossible, template())

    def test_unavailable_followup_count_cannot_restore_a_page_already_known_to_exceed_context(self):
        from getittaxed.planning_selection import recommend_planning_pages
        sent = []
        def endpoint(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"id": "user-alias", "owned_by": "llamacpp", "meta": {"n_ctx": 4000}}]})
            sent.append(request.content)
            return httpx.Response(200, json={"input_tokens": 5000}) if len(sent) == 1 else httpx.Response(404)
        gateway = ProviderGateway(settings(), transport=httpx.MockTransport(endpoint))
        with self.assertRaisesRegex(ProviderUnavailable, "already exceeded"):
            recommend_planning_pages(gateway, template())
        self.assertEqual(gateway.budget.snapshot()["calls"], 2)

    def test_counted_inventory_envelope_is_actual_first_planner_and_blind_request(self):
        from getittaxed.planning import TemplatePlanner, PlanningPaused
        from getittaxed.planning_selection import initial_inventory_requests
        data, selected = template(), settings()
        selected["planning_page_bytes"] = 4096
        gateway = ProviderGateway(selected)
        expected = list(initial_inventory_requests(gateway, data, 4096))
        with tempfile.TemporaryDirectory() as directory:
            planner = TemplatePlanner(gateway, directory)
            planner._prepare(data, {})
            for role, _, request in expected[:2]:
                captured = []
                def stop(role, system, user, schema, **kwargs):
                    captured.append(gateway.prepare_json_request(role, system, user, schema, **kwargs))
                    raise ProviderUnavailable("stop before inference")
                from getittaxed.planning import inventory_inputs, INVENTORY_LANGUAGE, BLIND_INVENTORY_LANGUAGE, INVENTORY_SCHEMA
                original = next(inventory_inputs(planner.documents))
                system = INVENTORY_LANGUAGE
                if role == "verifier":
                    original = {**original, "inventory_origin": "blind_verifier"}
                    system += BLIND_INVENTORY_LANGUAGE
                with patch.object(gateway, "request_json", side_effect=stop):
                    with self.assertRaises(PlanningPaused):
                        planner._checked_request("test:" + role, system, original, INVENTORY_SCHEMA, proposal_role=role, review_role=None)
                self.assertEqual(captured[0]["body"], request["body"])

    def test_committed_choice_is_reused_and_tampering_never_resets_existing_attempts(self):
        from getittaxed.planning_selection import retained_planning_selection
        selected, data, sent = settings(), template(), []
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            commitment = {"template_sha256": data["sha256"], "inventory_file_sha256": "source-snapshot"}
            atomic_json(directory / "input-commitment.json", commitment)
            budget = SharedBudget(directory / "model-budget.sqlite", 1000, 100000000)
            gateway = self.gateway(selected, sent, budget=budget)
            result = retained_planning_selection(gateway, data, directory, commitment)
            calls = budget.snapshot()["calls"]
            atomic_json(directory / "planning-checkpoints.json", {"inventory:page:1": {"attempts": 3, "fingerprint": "preserved"}})
            original = (directory / "planning-checkpoints.json").read_bytes()
            switched = copy.deepcopy(selected); switched["profiles"][0]["model"] = "another-selected-model"
            resumed = ProviderGateway(switched, budget=budget, transport=httpx.MockTransport(lambda r: self.fail("resume and model switches must reuse the layout")))
            self.assertEqual(retained_planning_selection(resumed, data, directory, commitment), result)
            self.assertEqual(budget.snapshot()["calls"], calls)
            path = directory / "planning-page-selection.json"
            changed = json.loads(path.read_text()); changed["selected_page_bytes"] += 1
            atomic_json(path, changed)
            with self.assertRaisesRegex(ValueError, "integrity"):
                retained_planning_selection(resumed, data, directory, commitment)
            self.assertEqual((directory / "planning-checkpoints.json").read_bytes(), original)
            self.assertEqual(budget.snapshot()["calls"], calls)

    def test_legacy_checkpoint_retains_layout_without_network_or_added_commitment(self):
        from getittaxed.planning_selection import retained_planning_selection
        selected, data = settings(), template()
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            atomic_json(directory / "planning-checkpoints.json", {"inventory:page:1": {"attempts": 2}})
            gateway = ProviderGateway(selected, transport=httpx.MockTransport(lambda r: self.fail("legacy layout cannot change")))
            commitment = {"template_sha256": data["sha256"]}
            result = retained_planning_selection(gateway, data, directory, commitment)
            self.assertEqual(result["status"], "legacy_layout")
            self.assertEqual(result["selected_page_bytes"], 11000)
            self.assertNotIn("planning_selection_sha256", commitment)

    def test_real_service_applies_and_retains_selection_before_inventory_attempt(self):
        from openpyxl import Workbook
        from getittaxed import service
        captured = []
        selected = settings(); selected["roles"]["repair"] = "local"
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            source = directory / "SOURCE"; source.mkdir()
            (source / "current.csv").write_text("Company,Amount\nCurrent,1\n")
            book = Workbook()
            for sheet in template()["sheets"]:
                for cell in sheet["cells"]:
                    book.active[cell["address"]] = cell["value"]
            path = directory / "template.xlsx"; book.save(path)
            app = service.Application(directory / "app"); self.addCleanup(app.shutdown)
            app.store.save(selected)
            with patch.object(app, "_launch"):
                run = app.start({"execution_mode": "agentic", "template_path": str(path), "source_path": str(source), "output_dir": str(directory / "reports")})["run_id"]
            def factory(settings, credentials=None, **kwargs):
                return self.gateway(settings, [], budget=kwargs.get("budget"))
            def pause(planner, current, inventory):
                captured.append(copy.deepcopy(planner.gateway.settings))
                raise ProviderUnavailable("stop after actual preflight")
            with patch.object(service, "ProviderGateway", side_effect=factory), patch.object(service.TemplatePlanner, "build", pause):
                app._run(run, threading.Event())
                before = SharedBudget(app._run_path(run) / "model-budget.sqlite", 1000, 100000000).snapshot()
                app._run(run, threading.Event())
            self.assertEqual(app.record(run)["status"], "waiting")
            self.assertEqual(captured[0]["planning_page_bytes"], captured[1]["planning_page_bytes"])
            self.assertLess(captured[0]["planning_page_bytes"], 11000)
            self.assertEqual(app.record(run)["settings"]["planning_page_bytes"], 11000)
            self.assertEqual(SharedBudget(app._run_path(run) / "model-budget.sqlite", 1000, 100000000).snapshot(), before)
            self.assertFalse((app._run_path(run) / "planning-checkpoints.json").exists())


if __name__ == "__main__":
    unittest.main()
