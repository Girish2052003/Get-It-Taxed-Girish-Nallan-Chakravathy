"""Reference selection never supplies financial meaning or relaxes grounding."""

import copy
import itertools
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import INVENTORY_LANGUAGE, READ_SCHEMA, PlanningPaused, TemplatePlanner, normalize_scope
from getittaxed.planning_context import PlanningDocuments
from getittaxed.planning_schemas import INVENTORY_SCHEMA, REFERENCE, inventory_request_schema
from getittaxed.providers import ProviderError, ProviderUnavailable, _portable_schema, _validate_shape
from getittaxed.requirements import evidence_index, grounded_refs, instruction_id, make_manifest


def template(cells=None, instructions=None):
    sheets = [{"name": "Unfamiliar schedule Ω", "cells": cells or [
        {"address": "B2", "value": "Meridian Cooperative", "formula": None},
        {"address": "D7", "value": "Include units > 13; report the selected count.", "formula": None},
        {"address": "F9", "value": "Original label: café\n第二行", "formula": None},
        {"address": "G11", "value": "", "formula": "=SUM(1,2)"},
    ], "instructions": instructions or []}]
    return {"sha256": fingerprint(sheets), "sheets": sheets}


def pages(documents):
    return [documents.read(name, n) for name in sorted(documents.template_documents)
            for n in range(1, len(documents.docs[name]) + 1)]


def record_for(documents, address):
    return next(record for page in pages(documents) for record in page["entries"]
                if record.get("cell", {}).get("address") == address)


def proposal(refs, scope=None):
    return {"requirements": [{"sheet": "Unfamiliar schedule Ω", "target": "K19", "metric": "count",
                               "description": "Compute the currently requested count.", "refs": refs}],
            "scope": scope or {}, "issues": []}


class TemplateReferenceTests(unittest.TestCase):
    def test_inventory_wire_compaction_preserves_closed_final_or_read_contract(self):
        old = {"type": "object", "properties": {**INVENTORY_SCHEMA["properties"], **READ_SCHEMA["properties"]},
               "anyOf": [INVENTORY_SCHEMA, {**READ_SCHEMA, "required": ["read"], "additionalProperties": False}],
               "additionalProperties": False}
        compact = inventory_request_schema(READ_SCHEMA)
        values = {"requirements": [], "scope": {}, "issues": [],
                  "read": {"document": "sheet:Arbitrary", "page": 1}, "notes": "Retain relevant evidence.",
                  "unexpected": "Not part of either contract"}
        for count in range(len(values) + 1):
            for keys in itertools.combinations(values, count):
                candidate = {key: values[key] for key in keys}
                outcomes = []
                for schema in (old, compact, _portable_schema(compact)):
                    try:
                        _validate_shape(candidate, schema)
                        outcomes.append(True)
                    except ProviderError:
                        outcomes.append(False)
                with self.subTest(keys=keys):
                    self.assertEqual(outcomes, [outcomes[0]] * 3)
        self.assertLess(len(json.dumps(compact)), len(json.dumps(old)) * 0.6)

    def test_short_handle_collision_is_rejected_against_full_identity_digest(self):
        with patch("getittaxed.template_references._short_id", return_value="r_" + "A" * 22):
            with self.assertRaisesRegex(PlanError, "identity collision"):
                PlanningDocuments(template(), {})

    def test_source_only_repair_catalogue_does_not_issue_template_ids(self):
        documents = PlanningDocuments({"sheets": []}, {"files": [{"path": "source.csv"}]})
        self.assertEqual(documents.read("source-files")["entries"], [{"path": "source.csv"}])
        with self.assertRaisesRegex(PlanError, "snapshot hash"):
            PlanningDocuments({"sheets": template()["sheets"]}, {})

    def test_exact_value_formula_comment_and_unanchored_references_remain_distinct(self):
        notes = [
            {"kind": "comment", "cell": "F9", "text": "Independent comment: naïve\n第三行"},
            {"kind": "header_footer", "part": "oddHeader", "text": "Distinct unanchored instruction."},
        ]
        source = template(instructions=notes)
        before = copy.deepcopy(source)
        documents = PlanningDocuments(source, {})
        records = [r for page in pages(documents) for r in page["entries"] if "ref_id" in r]
        self.assertEqual(len(records), 6)
        self.assertEqual(len({r["ref_id"] for r in records}), len(records))
        request = proposal([{"ref_id": r["ref_id"]} for r in records])
        result = documents.resolve_inventory_references(request, pages(documents), [])
        refs = result["requirements"][0]["refs"]
        self.assertEqual(grounded_refs(refs, evidence_index(source)), refs)
        self.assertIn({"sheet": source["sheets"][0]["name"], "cell": "F9",
                       "text": "Original label: café\n第二行"}, refs)
        self.assertIn({"sheet": source["sheets"][0]["name"], "cell": "G11", "text": "=SUM(1,2)"}, refs)
        for note in notes:
            self.assertIn({"sheet": source["sheets"][0]["name"], "instruction_id": instruction_id(note),
                           "text": note["text"]}, refs)
        self.assertEqual(source, before, "Rendering must not mutate the retained template inventory.")
        self.assertTrue(all(set(r) == {"ref_id"} for r in request["requirements"][0]["refs"]))
        # Legacy exact refs are unchanged. Omitting text at this ambiguous cell
        # still fails instead of arbitrarily selecting the value or comment.
        legacy = proposal([{"sheet": source["sheets"][0]["name"], "cell": "F9"}])
        self.assertEqual(documents.resolve_inventory_references(legacy, [], []), legacy)
        with self.assertRaises(PlanError):
            make_manifest(source, legacy["requirements"])

    def test_wrong_selected_id_does_not_establish_scope_or_change_a_predicate(self):
        source = template()
        documents = PlanningDocuments(source, {})
        rule = {"ref_id": record_for(documents, "D7")["ref_id"]}
        company = {"ref_id": record_for(documents, "B2")["ref_id"]}
        request = proposal([rule], {"company": "Meridian Cooperative", "metadata": {"requirement_refs": [rule]}})
        result = documents.resolve_inventory_references(request, pages(documents), [])
        with self.assertRaisesRegex(PlanError, r"scope\.company.*scope\.metadata\.requirement_refs"):
            normalize_scope(result["scope"], evidence_index(source))
        request["scope"]["metadata"]["requirement_refs"] = [company]
        request["requirements"][0]["predicates"] = [{"op": "ge", "value": "13", "field": "units"}]
        result = documents.resolve_inventory_references(request, pages(documents), [])
        self.assertEqual(normalize_scope(result["scope"], evidence_index(source))["company"], "Meridian Cooperative")
        with self.assertRaisesRegex(PlanError, "numeric predicate"):
            make_manifest(source, result["requirements"])
        result["requirements"][0]["predicates"][0]["op"] = "gt"
        manifest = make_manifest(source, result["requirements"])
        self.assertEqual(next(r for r in manifest["requirements"] if r["target"] == "K19")["predicates"],
                         [{"op": "gt", "value": "13", "field": "units"}])

    def test_stale_unknown_and_mixed_references_fail_without_finding_a_replacement(self):
        source = template()
        original = PlanningDocuments(source, {})
        ident = record_for(original, "D7")["ref_id"]
        changed = copy.deepcopy(source)
        changed["sheets"][0]["cells"][1]["value"] = "Include units > 29; report the selected count."
        changed["sha256"] = fingerprint(changed["sheets"])
        current = PlanningDocuments(changed, {})
        for reference in ({"ref_id": ident}, {"ref_id": "r_" + "0" * 21 + "A"}):
            with self.subTest(reference=reference):
                with self.assertRaisesRegex(PlanError, "exact template snapshot"):
                    current.resolve_inventory_references(proposal([reference]), pages(current), [])
        for extra in ({"text": "A replacement"}, {"sheet": "Unfamiliar schedule Ω", "cell": "D7"},
                      {"instruction_id": "1" * 64}):
            mixed = {"ref_id": ident, **extra}
            with self.assertRaisesRegex(PlanError, "cannot be combined"):
                original.resolve_inventory_references(proposal([mixed]), pages(original), [])

    def test_unseen_pages_and_source_or_note_copies_cannot_grant_reference_access(self):
        source = template([{"address": f"A{i}", "value": f"Clause {i}. " + "Evidence. " * 20, "formula": None}
                           for i in range(1, 7)])
        documents = PlanningDocuments(source, {}, limit=650)
        all_pages = pages(documents)
        target = next(r for r in all_pages[-1]["entries"] if "ref_id" in r)
        request = proposal([{"ref_id": target["ref_id"]}])
        documents.add("source-files", [target])
        # A copied source record and a notes document are not original workbook
        # delivery, even if they contain byte-identical evidence and a real ID.
        documents.add("working-notes", [target])
        for delivered in ([], [("source-files", 1)], [("working-notes", 1)]):
            with self.assertRaisesRegex(PlanError, "complete original template record"):
                documents.resolve_inventory_references(request, [all_pages[0]], delivered)
        forged = copy.deepcopy(all_pages[0])
        forged["entries"].append(target)
        with self.assertRaisesRegex(PlanError, "differs from the original"):
            documents.resolve_inventory_references(request, [forged], [])
        result = documents.resolve_inventory_references(
            request, [all_pages[0]], [(all_pages[-1]["document"], all_pages[-1]["page"])])
        self.assertEqual(result["requirements"][0]["refs"][0]["text"], target["cell"]["value"])

    def test_fragmented_record_requires_every_original_fragment(self):
        text = "Long original evidence Ω. " * 120 + "Final relevant instruction."
        source = template([{"address": "A1", "value": text, "formula": None}])
        documents = PlanningDocuments(source, {}, limit=800)
        all_pages = pages(documents)
        fragments = [entry for page in all_pages for entry in page["entries"] if "json_fragment" in entry]
        record_id = fragments[0]["record_id"]
        original = json.loads("".join(p["json_fragment"] for p in sorted(fragments, key=lambda p: p["offset"])))
        request = proposal([{"ref_id": original["ref_id"]}])
        self.assertGreater(len(all_pages), 3)
        for partial in ([all_pages[0]], [all_pages[-1]], [all_pages[0], all_pages[-1]]):
            with self.assertRaisesRegex(PlanError, "complete original template record"):
                documents.resolve_inventory_references(request, partial, [])
        record_document = "record:" + record_id
        delivered = [(record_document, n) for n in range(1, len(documents.docs[record_document]) + 1)]
        result = documents.resolve_inventory_references(request, [all_pages[0]], delivered)
        self.assertEqual(result["requirements"][0]["refs"][0]["text"], text)
        # A forged final flag must not make an incomplete record eligible.
        truncated = copy.deepcopy(fragments[:1])
        truncated[0]["final"] = True
        self.assertNotIn(original["ref_id"], documents.references.available(truncated))

    def test_provider_schema_keeps_handle_and_legacy_branches_disjoint(self):
        valid = [{"ref_id": "r_" + "A" * 22}, {"sheet": "A", "cell": "B7"},
                 {"sheet": "A", "instruction_id": "id", "text": "Original"}]
        invalid = [{}, {"ref_id": 7}, {"ref_id": "made-up"},
                   {"ref_id": "r_" + "A" * 22, "text": "Replacement"},
                   {"ref_id": "r_" + "A" * 22, "sheet": "A", "cell": "B7"},
                   {"sheet": "A", "cell": "B7", "instruction_id": "id"}]
        for schema in (REFERENCE, _portable_schema(REFERENCE)):
            for reference in valid:
                _validate_shape(reference, schema)
            for reference in invalid:
                with self.subTest(reference=reference), self.assertRaises(ProviderError):
                    _validate_shape(reference, schema)

    def test_real_planner_expands_before_grounding_review_and_checkpoint_reuse(self):
        source = template()
        calls, owner = [], self

        class Gateway:
            def request_json(self, role, system, body, schema):
                calls.append((role, copy.deepcopy(body)))
                if "proposal" in body:
                    owner.assertNotIn("ref_id", json.dumps(body["proposal"]))
                    refs = body["proposal"]["scope"]["metadata"]["requirement_refs"]
                    owner.assertEqual(refs[0]["text"], "Meridian Cooperative")
                    return {"accepted": True, "issues": []}
                records = [r for page in body["input"]["workbook"] for r in page["entries"] if "ref_id" in r]
                ids = {r["cell"]["address"]: r["ref_id"] for r in records if "cell" in r}
                selected = "D7" if role == "planner" and body["attempt"] == 1 else "B2"
                if role == "planner" and body["attempt"] == 2:
                    owner.assertIn("scope.company", body["previous_failure"])
                return proposal([{"ref_id": ids["D7"]}],
                                {"company": "Meridian Cooperative",
                                 "metadata": {"requirement_refs": [{"ref_id": ids[selected]}]}})

        with tempfile.TemporaryDirectory() as directory:
            planner = TemplatePlanner(Gateway(), directory)
            result = planner.inventory_requirements(source)
            checkpoints = json.loads((Path(directory) / "planning-checkpoints.json").read_text(encoding="utf-8"))
            self.assertEqual(checkpoints["inventory:page:1"]["attempts"], 2)
            self.assertEqual(checkpoints["inventory:blind:page:1"]["attempts"], 1)
            self.assertNotIn("ref_id", json.dumps(checkpoints["inventory:page:1"]["value"]))
            count = len(calls)
            original_read = Path.read_text
            def legacy_windows_default(path, *args, **kwargs):
                # Reproduce a non-UTF-8 Windows account locale on every host.
                # The persisted UTF-8 checkpoint must retain exact Unicode
                # worksheet identities and citations without another model call.
                if not args and "encoding" not in kwargs:
                    kwargs["encoding"] = "cp1252"
                return original_read(path, *args, **kwargs)
            with patch.object(Path, "read_text", legacy_windows_default):
                self.assertEqual(TemplatePlanner(Gateway(), directory).inventory_requirements(source), result)
            self.assertEqual(len(calls), count)

    def test_unseen_id_exhaustion_does_not_reset_attempts_on_restart(self):
        source = template([{"address": f"A{i}", "value": "Current wording " * 25, "formula": None}
                           for i in range(1, 8)])
        docs = PlanningDocuments(source, {}, limit=800)
        all_pages = pages(docs)
        ident = next(r["ref_id"] for r in all_pages[-1]["entries"] if "ref_id" in r)
        calls = []

        class Gateway:
            def request_json(self, *args):
                calls.append(1)
                return proposal([{"ref_id": ident}])

        with tempfile.TemporaryDirectory() as directory:
            for repeat in range(2):
                planner = TemplatePlanner(Gateway(), directory)
                planner._prepare(source, {})
                planner.documents = docs
                data = {"phase": "inventory", "workbook": [all_pages[0]]}
                with self.assertRaisesRegex(PlanError, "unresolved after 4 attempts"):
                    planner._checked_request("inventory:page:1", INVENTORY_LANGUAGE, data, INVENTORY_SCHEMA)
                state = json.loads((Path(directory) / "planning-checkpoints.json").read_text(encoding="utf-8"))["inventory:page:1"]
                self.assertEqual(state["attempts"], 4)
                self.assertFalse(state["in_flight"])
                self.assertNotIn("accepted", state)
                self.assertEqual(len(calls), 4, "Restart cannot refresh an exhausted logical budget.")

    def test_completed_reference_delivery_survives_transport_pause_without_new_attempt(self):
        source = template([{"address": f"A{i}", "value": f"Original clause {i}. " * 20, "formula": None}
                           for i in range(1, 7)])
        docs = PlanningDocuments(source, {}, limit=800)
        all_pages = pages(docs)
        first, last = all_pages[0], all_pages[-1]
        record = next(r for r in last["entries"] if "ref_id" in r)
        calls, owner = [], self

        class Gateway:
            def request_json(self, role, system, body, schema):
                calls.append(copy.deepcopy(body))
                if len(calls) == 1:
                    return {"read": {"document": last["document"], "page": last["page"]}, "notes": "Read original evidence."}
                if len(calls) == 2:
                    owner.assertEqual(body["retrieved"], last)
                    return {"read": {"document": first["document"], "page": first["page"]}, "notes": "Original evidence was read; return to its context."}
                if len(calls) == 3:
                    raise ProviderUnavailable("Synthetic transport interruption after completed retrieval.")
                owner.assertEqual(body["retrieved"], first)
                return proposal([{"ref_id": record["ref_id"]}])

        with tempfile.TemporaryDirectory() as directory:
            data = {"phase": "inventory", "workbook": [first]}
            def invoke():
                planner = TemplatePlanner(Gateway(), directory)
                planner._prepare(source, {})
                planner.documents = docs
                return planner._checked_request(
                    "inventory:page:1", INVENTORY_LANGUAGE, data, INVENTORY_SCHEMA,
                    lambda result: make_manifest(source, result["requirements"]), review_role=None)
            with self.assertRaises(PlanningPaused):
                invoke()
            paused = json.loads((Path(directory) / "planning-checkpoints.json").read_text(encoding="utf-8"))["inventory:page:1"]
            self.assertEqual(paused["attempts"], 1)
            self.assertTrue(paused["in_flight"])
            self.assertIn([last["document"], last["page"]], paused["planner_retrieval"]["delivered"])
            result = invoke()
            self.assertEqual(result["requirements"][0]["refs"][0]["text"], record["cell"]["value"])
            completed = json.loads((Path(directory) / "planning-checkpoints.json").read_text(encoding="utf-8"))["inventory:page:1"]
            self.assertEqual(completed["attempts"], 1)
            self.assertTrue(completed["accepted"])


if __name__ == "__main__":
    unittest.main()
