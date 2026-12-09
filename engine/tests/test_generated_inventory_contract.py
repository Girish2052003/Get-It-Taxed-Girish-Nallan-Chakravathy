"""Generated inventory syntax follows this workbook; semantic checks stay separate."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import (
    BLIND_INVENTORY_LANGUAGE, INVENTORY_LANGUAGE, INVENTORY_SCHEMA,
    PlanningContractIncompatible, PlanningPaused, TemplatePlanner, inventory_inputs,
    validate_inventory_proposal,
)
from getittaxed.planning_context import PlanningDocuments
from getittaxed.planning_selection import initial_inventory_requests
from getittaxed.providers import ProviderError, ProviderGateway, ProviderUnavailable, _validate_shape
from getittaxed.requirements import evidence_index, instruction_id
from getittaxed.shared_budget import SharedBudget


def current_template(extra_cells=0):
    sheets = [
        {"name": "Current settings Ω", "cells": [
            {"address": "A1", "value": "Company identity"},
            {"address": "B1", "value": "Cedar Cooperative"},
            {"address": "A2", "value": "Requested period"},
            {"address": "B2", "value": "2026-02-01 to 2026-04-30"},
        ]},
        {"name": "Changed outputs 海", "cells": [
            {"address": "A1", "value": "Count the transactions; publish into C7."},
            {"address": "A2", "value": "Transaction identifier"},
            *[{"address": f"D{number + 1}", "value": f"Additional original clause {number}."}
              for number in range(extra_cells)],
        ], "instructions": [{"kind": "header_footer", "part": "oddHeader",
                              "text": "Report the current transaction population."}]},
    ]
    return {"sha256": fingerprint(sheets), "sheets": sheets}


class GeneratedInventoryContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.template = current_template()
        self.documents = PlanningDocuments(self.template, {}, limit=2048)
        self.pages = [self.documents.read(name, page)
                      for name in sorted(self.documents.template_documents)
                      for page in range(1, len(self.documents.docs[name]) + 1)]
        self.ids = {(page["document"].removeprefix("sheet:"), record["cell"]["address"]): record["ref_id"]
                    for page in self.pages for record in page["entries"] if "cell" in record}
        self.good = {"requirements": [{"sheet": "Changed outputs 海", "target": "C7", "metric": "count",
                     "description": "The requested current count",
                     "refs": [{"ref_id": self.ids["Changed outputs 海", "A1"]}]}],
                     "scope": {}, "issues": []}

    def gateway(self, responses, *, structured=False, budget=None):
        received = []
        answers = iter(responses)

        def responder(request):
            received.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
                "content": json.dumps(next(answers))}}]})

        profile = {"id": "selected", "protocol": "openai_chat", "model": "user-selected",
                   "base_url": "http://127.0.0.1:11111/v1", "max_output_tokens": 701,
                   "capabilities": {"structured_output": structured}}
        settings = {**copy.deepcopy(DEFAULTS), "planning_page_bytes": 2048,
                    "profiles": [profile], "roles": {"planner": "selected", "verifier": "selected"}}
        return ProviderGateway(settings, budget=budget, transport=httpx.MockTransport(responder)), received

    def ask(self, answers, *, pages=None, structured=False):
        gateway, received = self.gateway(answers, structured=structured)
        planner = TemplatePlanner(gateway, self.root)
        planner._prepare(self.template, {})
        result = planner._ask("planner", INVENTORY_LANGUAGE,
                              {"input": {"phase": "inventory", "workbook": self.pages if pages is None else pages,
                                         "sheet_index": planner.documents.directory("workbook-index")},
                               "previous_failure": None, "attempt": 1}, INVENTORY_SCHEMA, {})
        return result, received

    def test_actual_generation_rejects_nonexistent_worksheet_even_without_decoder_enforcement(self):
        for structured in (False, True):
            for name in ("An absent accounting sheet", "changed outputs 海", "Changed outputs 海 "):
                answer = copy.deepcopy(self.good)
                answer["requirements"][0]["sheet"] = name
                # Imported contracts still defer exact current names to local
                # grounding. The generated contract must reject them earlier.
                _validate_shape(answer, INVENTORY_SCHEMA)
                with self.subTest(structured=structured, sheet=name), self.assertRaises(ProviderError):
                    self.ask([answer], structured=structured)

    def test_generation_uses_handles_in_every_citation_position(self):
        legacy = {"sheet": "Changed outputs 海", "cell": "A1"}
        confused = {"sheet": "Changed outputs 海", "instruction_id": self.ids["Changed outputs 海", "A1"]}
        for reference in (legacy, confused):
            proposals = []
            requirement = copy.deepcopy(self.good)
            requirement["requirements"][0]["refs"] = [reference]
            proposals.append(requirement)
            table = copy.deepcopy(self.good)
            table["requirements"][0].update(metric="table", output_columns=[{
                "heading": "Transaction identifier", "role": "value", "refs": [reference]}])
            proposals.append(table)
            for key in ("requirement_refs", "period_refs"):
                scope = copy.deepcopy(self.good)
                scope["scope"] = {"metadata": {key: [reference]}}
                proposals.extend([scope, {**scope, "scope": {"companies": [scope["scope"]]}}])
            for number, answer in enumerate(proposals):
                _validate_shape(answer, INVENTORY_SCHEMA)
                with self.subTest(reference=reference, position=number), self.assertRaises(ProviderError):
                    self.ask([answer])

    def test_configuration_only_page_allows_empty_requirements_and_grounded_optional_scope(self):
        settings_pages = [page for page in self.pages if page["document"] == "sheet:Current settings Ω"]
        answer = {"requirements": [], "scope": {"company": "Cedar Cooperative",
                  "period_start": "2026-02-01", "period_end": "2026-04-30", "metadata": {
                      "requirement_refs": [{"ref_id": self.ids["Current settings Ω", "B1"]}],
                      "period_refs": [{"ref_id": self.ids["Current settings Ω", "B2"]}]}}, "issues": []}
        resolved, _ = self.ask([answer], pages=settings_pages)
        validate_inventory_proposal(self.template, resolved, evidence_index(self.template))
        self.assertEqual(resolved["requirements"], [])
        self.assertEqual(resolved["scope"]["metadata"]["period_refs"][0]["cell"], "B2")
        empty, _ = self.ask([{"requirements": [], "scope": {}, "issues": []}], pages=settings_pages)
        validate_inventory_proposal(self.template, empty, evidence_index(self.template))
        self.assertIn('"requirements":[]', INVENTORY_LANGUAGE)
        self.assertNotIn("Legacy {sheet,cell", INVENTORY_LANGUAGE)

    def test_current_cross_sheet_output_and_retrieved_citation_are_allowed_but_unseen_is_not(self):
        settings_pages = [page for page in self.pages if page["document"] == "sheet:Current settings Ω"]
        with self.assertRaisesRegex(PlanError, "complete original template record"):
            self.ask([self.good], pages=settings_pages)
        read = {"read": {"document": "sheet:Changed outputs 海", "page": 1}, "notes": "Read the requested output instructions."}
        resolved, received = self.ask([read, self.good], pages=settings_pages, structured=True)
        validate_inventory_proposal(self.template, resolved, evidence_index(self.template))
        self.assertEqual(resolved["requirements"][0]["sheet"], "Changed outputs 海")
        self.assertEqual(resolved["requirements"][0]["refs"][0]["cell"], "A1")
        for body in received:
            generated = body["response_format"]["json_schema"]["schema"]["anyOf"][0]
            for alternative in generated["properties"]["requirements"]["items"]["oneOf"]:
                self.assertEqual(set(alternative["properties"]["sheet"]["enum"]),
                                 {sheet["name"] for sheet in self.template["sheets"]})

    def test_legacy_imported_cell_and_instruction_citations_still_ground_without_generation(self):
        note = self.template["sheets"][1]["instructions"][0]
        answer = copy.deepcopy(self.good)
        answer["requirements"][0]["refs"] = [
            {"sheet": "Changed outputs 海", "cell": "A1"},
            {"sheet": "Changed outputs 海", "instruction_id": instruction_id(note), "text": note["text"]},
        ]
        _validate_shape(answer, INVENTORY_SCHEMA)
        resolved = self.documents.resolve_inventory_references(answer, [], [])
        self.assertEqual(resolved, answer)
        validate_inventory_proposal(self.template, resolved, evidence_index(self.template))

    def test_unanchored_instruction_uses_its_own_handle_and_cannot_override_original_text(self):
        record = next(record for page in self.pages for record in page["entries"] if "instructions" in record)
        answer = copy.deepcopy(self.good)
        answer["requirements"][0]["refs"].append({"ref_id": record["ref_id"]})
        resolved, _ = self.ask([answer])
        expected = self.template["sheets"][1]["instructions"][0]
        self.assertIn({"sheet": "Changed outputs 海", "instruction_id": instruction_id(expected),
                       "text": expected["text"]}, resolved["requirements"][0]["refs"])
        validate_inventory_proposal(self.template, resolved, evidence_index(self.template))
        for field in ("cell", "instruction_id", "text", "sheet"):
            altered = copy.deepcopy(answer)
            altered["requirements"][0]["refs"][-1][field] = "A substituted location or wording"
            with self.subTest(field=field), self.assertRaises(ProviderError):
                self.ask([altered])

    def test_correctly_formed_delivered_scope_handle_does_not_replace_date_grounding(self):
        answer = {"requirements": [], "scope": {"period_start": "2026-02-01", "period_end": "2026-04-30",
                  "metadata": {"period_refs": [{"ref_id": self.ids["Current settings Ω", "A2"]}]}}, "issues": []}
        resolved, _ = self.ask([answer])
        with self.assertRaisesRegex(PlanError, "period"):
            validate_inventory_proposal(self.template, resolved, evidence_index(self.template))

    def test_measured_initial_envelope_matches_dispatch_with_multiple_sheets_and_instructions(self):
        gateway, _ = self.gateway([], structured=True)
        planner = TemplatePlanner(gateway, self.root)
        planner._prepare(self.template, {})
        inputs = list(inventory_inputs(planner.documents))
        for role, number, expected in initial_inventory_requests(gateway, self.template, 2048):
            actual = []

            def capture(role, system, user, schema, **kwargs):
                actual.append(gateway.prepare_json_request(role, system, user, schema, **kwargs))
                raise ProviderUnavailable("Stop after actual request preparation.")

            data, language = inputs[number - 1], INVENTORY_LANGUAGE
            if role == "verifier":
                data = {**data, "inventory_origin": "blind_verifier"}
                language += BLIND_INVENTORY_LANGUAGE
            with patch.object(gateway, "request_json", side_effect=capture), self.assertRaises(PlanningPaused):
                planner._checked_request(f"measured:{role}:{number}", language, data, INVENTORY_SCHEMA,
                                         proposal_role=role, review_role=None)
            self.assertEqual(actual[0]["body"], expected["body"])

    def test_schema_does_not_enumerate_every_reference_in_large_unseen_workbooks(self):
        gateway, _ = self.gateway([])
        small = next(initial_inventory_requests(gateway, self.template, 2048))[2]
        large = next(initial_inventory_requests(gateway, current_template(2000), 2048))[2]
        # Repeated, reference-bound worksheet contents affect pages, not an
        # unbounded enum in every request. Delivery is checked by the resolver.
        self.assertEqual(small["body"]["messages"][0], large["body"]["messages"][0])
        self.assertNotIn(self.ids["Changed outputs 海", "A1"], small["body"]["messages"][0]["content"])

    def test_changed_generation_contract_preserves_retained_primary_blind_attempts_and_paid_budget(self):
        budget = SharedBudget(self.root / "model-budget.sqlite", 30, 1000000)
        budget.reserve("An earlier paid request", 701)
        gateway, received = self.gateway([], budget=budget)
        planner = TemplatePlanner(gateway, self.root)
        planner._prepare(self.template, {})
        original = next(inventory_inputs(planner.documents))
        old_language = INVENTORY_LANGUAGE + "\nEarlier captured response contract."
        states = {}
        for key, language, data, attempts, in_flight in (
            ("inventory:page:1", old_language, original, 4, False),
            ("inventory:blind:page:1", old_language + BLIND_INVENTORY_LANGUAGE,
             {**original, "inventory_origin": "blind_verifier"}, 2, True),
        ):
            states[key] = {"attempts": attempts, "in_flight": in_flight, "failure": "Retained earlier rejection",
                           "fingerprint": fingerprint([planner.input_identity, language, data, INVENTORY_SCHEMA])}
        atomic_json(planner.state_path, states)
        original_checkpoint = planner.state_path.read_bytes()
        original_budget = budget.snapshot()
        for _ in range(2):
            with self.assertRaises(PlanningContractIncompatible):
                TemplatePlanner(gateway, self.root).inventory_requirements(self.template)
            self.assertEqual(planner.state_path.read_bytes(), original_checkpoint)
            self.assertEqual(budget.snapshot(), original_budget)
        self.assertEqual(received, [])

    def test_wire_only_change_cannot_reuse_or_reset_a_pending_inventory_checkpoint(self):
        gateway, received = self.gateway([])
        planner = TemplatePlanner(gateway, self.root)
        planner._prepare(self.template, {})
        data = next(inventory_inputs(planner.documents))
        with patch.object(gateway, "request_json", side_effect=ProviderUnavailable("Temporarily unavailable")):
            with self.assertRaises(PlanningPaused):
                planner._checked_request("inventory:page:1", INVENTORY_LANGUAGE, data, INVENTORY_SCHEMA)
        before = planner.state_path.read_bytes()
        budget = gateway.budget.snapshot()
        current_schema = planner._inventory_request_schema()
        changed_schema = {**current_schema, "description": "Changed generation contract with unchanged wording."}
        with patch.object(TemplatePlanner, "_inventory_request_schema", return_value=changed_schema):
            with self.assertRaises(PlanningContractIncompatible):
                TemplatePlanner(gateway, self.root).inventory_requirements(self.template)
        self.assertEqual(planner.state_path.read_bytes(), before)
        self.assertEqual(gateway.budget.snapshot(), budget)
        self.assertEqual(received, [])


if __name__ == "__main__":
    unittest.main()
