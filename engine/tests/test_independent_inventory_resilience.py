"""Finite regressions for independently reviewed, partial and paged inventories."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import TemplatePlanner
from getittaxed.planning_context import wire_size
from getittaxed.planning_recovery import recover_interpretation
from getittaxed.requirements import make_manifest, reconciled_inventory, task_satisfies_requirement, validate_requirement_manifest


def workbook(cells):
    sheets = [{"name": "Current", "cells": [{"address": key, "value": value}
                                            for key, value in cells]}]
    return {"sheets": sheets, "sha256": fingerprint(sheets)}


def req(target, metric, cell="A1", **extra):
    return {"sheet": "Current", "target": target, "metric": metric,
            "description": "Complete the current request", "refs": [{"sheet": "Current", "cell": cell}],
            **extra}


class IndependentInventoryResilience(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_conflicting_blind_layout_retains_both_citations_and_peer(self):
        template = workbook([("A1", "List item or account"), ("A2", "Count entries"), ("B9", 777), ("F9", "Fixed caption")])
        peer = req("D8", "count", "A2")
        class Gateway:
            def request_json(self, role, system, user, schema):
                if "proposal" in user:
                    return {"accepted": True, "issues": []}
                if user["input"]["phase"] == "plan":
                    assigned = user["input"]["requirements"]
                    if [r["target"] for r in assigned] != ["D8"]:
                        raise AssertionError("A conflicting target was assigned for financial planning")
                    return {"cells": [{"sheet": "Current", "cell": "D8", "kind": "output", "task_id": "n",
                                       "reason": "Current count"}],
                            "tasks": [{"sheet": "Current", "target": "D8", "id": "n", "depends_on": [],
                                       "kind": "aggregate", "operation": {"type": "aggregate", "aggregate": "count",
                                                                          "table_id": "records"},
                                       "requirement_ids": [assigned[0]["id"]]}], "issues": []}
                heading = "item" if role == "planner" else "account"
                table = req("B8", "table", output_columns=[{"heading": heading, "role": "value",
                                                            "refs": [{"sheet": "Current", "cell": "A1"}]}])
                return {"scope": {}, "issues": [], "requirements": [table, peer]}
        planner = TemplatePlanner(Gateway(), self.directory)
        inventory = {"tables": [{"id": "records", "path": "rows.csv", "columns": ["Value"]}]}
        plan = planner.build(template, inventory)
        self.assertEqual({"B8": "unresolved", "D8": "aggregate"}, {t["target"]: t["kind"] for t in plan["tasks"]})
        cells = {c["cell"]: c for c in plan["cells"]}
        self.assertTrue(cells["B9"]["classification_unknown"])
        self.assertEqual("static", cells["F9"]["kind"])
        manifest, issues = plan["requirement_manifest"], plan["issues"]
        validate_requirement_manifest(manifest, template)
        conflict = next(issue for issue in issues if issue.get("category") == "inventory_conflict")
        self.assertEqual({d["output_columns"][0]["heading"] for d in conflict["declarations"]}, {"item", "account"})
        self.assertEqual({r["target"] for r in manifest["requirements"]}, {"D8", "B8"})
        (self.directory / "requirement-manifest.json").unlink()
        recovered = recover_interpretation(planner, template, inventory, self.directory, "later failure")
        self.assertEqual({task["target"] for task in recovered["tasks"]}, {"D8", "B8"})

    def test_matching_layouts_keep_distinct_grounded_header_citations(self):
        template = workbook([("A1", "List item"), ("A2", "For each item provide its value")])
        declarations = [req("D9", "table", output_columns=[{"heading": "item", "role": "value",
                         "refs": [{"sheet": "Current", "cell": cell}]}]) for cell in ("A1", "A2")]
        manifest = reconciled_inventory(template, declarations, [])
        validate_requirement_manifest(manifest, template)
        self.assertEqual([], manifest["issues"])
        column, = manifest["requirements"][0]["output_columns"]
        self.assertEqual(["A1", "A2"], [ref["cell"] for ref in column["refs"]])

    def test_distinct_grounded_predicates_remain_alternatives_even_with_the_same_header(self):
        template = workbook([("A1", "List item where Amount > 10"),
                             ("A2", "List item where Amount > 20"), ("D1", "item")])
        for same_header in (True, False):
            with self.subTest(same_header=same_header):
                declarations = []
                for address, amount in (("A1", "10"), ("A2", "20")):
                    declarations.append(req("D9", "table", address,
                        description=f"Current output where Amount > {amount}",
                        predicates=[{"op": "gt", "field": "Amount", "value": amount}],
                        output_columns=[{"heading": "item", "role": "value",
                                         "refs": [{"sheet": "Current", "cell": "D1" if same_header else address}]}]))
                manifest = reconciled_inventory(template, declarations, [])
                validate_requirement_manifest(manifest, template)
                table, = manifest["requirements"]
                self.assertIn("columns_unresolved", table)
                self.assertFalse(table.get("predicates"))
                narrowed = {"sheet": "Current", "target": "D9", "kind": "table", "requirement_refs": table["refs"],
                            "operation": {"type": "table", "columns": [{"heading": "item", "field": "Item"}],
                                          "filters": [d["predicates"][0] for d in declarations]}}
                self.assertFalse(task_satisfies_requirement(narrowed, table))
                issue, = manifest["issues"]
                self.assertEqual(["10", "20"], [d["predicates"][0]["value"] for d in issue["declarations"]])
                self.assertEqual([d["description"] for d in declarations],
                                 [d["description"] for d in issue["declarations"]])

    def test_strict_import_inventory_rejects_equivalent_layouts_with_conflicting_populations(self):
        template = workbook([("A1", "List item where Amount > 10"), ("A2", "List item where Amount > 20"),
                             ("D1", "item"), ("D2", "item")])
        declarations = [req("D9", "table", instruction, predicates=[{"field": "Amount", "op": "gt", "value": value}],
                            output_columns=[{"heading": "item", "role": "value",
                                             "refs": [{"sheet": "Current", "cell": heading}]}])
                        for instruction, value, heading in (("A1", "10", "D1"), ("A2", "20", "D2"))]

        class Gateway:
            def request_json(self, role, system, user, schema):
                if "proposal" in user:
                    return {"accepted": True, "issues": []}
                selected = declarations[0 if role == "planner" else 1]
                return {"requirements": [copy.deepcopy(selected)], "scope": {}, "issues": []}

        planner = TemplatePlanner(Gateway(), self.directory)
        with self.assertRaisesRegex(PlanError, "Conflicting table population"):
            planner.inventory_requirements(template)
        self.assertFalse((self.directory / "requirement-manifest.json").exists())
        self.assertEqual(2, len(planner.reviewed_inventory["requirements"]))

        equivalent = copy.deepcopy(declarations[1])
        equivalent["refs"] = declarations[0]["refs"]
        equivalent["predicates"] = [{"field": "amount", "op": "gt", "value": "10.0", "value_type": "decimal"}]
        merged, = make_manifest(template, [declarations[0], equivalent])["requirements"]
        self.assertEqual(declarations[0]["predicates"], merged["predicates"])
        self.assertEqual({"D1", "D2"}, {ref["cell"] for ref in merged["output_columns"][0]["refs"]})

    def test_one_role_can_report_conflicting_layouts_and_an_independent_peer(self):
        template = workbook([("A1", "List item or account"), ("A2", "Count entries")])
        alternatives = [req("D9", "table", output_columns=[{"heading": heading, "role": "value",
                            "refs": [{"sheet": "Current", "cell": "A1"}]}]) for heading in ("item", "account")]
        candidate = {"requirements": [*alternatives, req("D8", "count", "A2")], "scope": {}, "issues": []}
        class Gateway:
            def request_json(self, role, system, user, schema):
                if "proposal" in user:
                    return {"accepted": True, "issues": []}
                return copy.deepcopy(candidate) if role == "planner" else {"requirements": [], "scope": {}, "issues": []}
        with self.assertRaisesRegex(PlanError, "Conflicting output column inventories"):
            make_manifest(template, candidate["requirements"])
        planner = TemplatePlanner(Gateway(), self.directory)
        manifest, _, issues = planner.inventory_requirements(template, allow_partial=True)
        self.assertEqual([(r["target"], r["metric"]) for r in manifest["requirements"]], [("D9","table"), ("D8","count")])
        self.assertEqual(["inventory_conflict"], [issue["category"] for issue in issues])
        self.assertEqual({"item","account"}, {d["output_columns"][0]["heading"] for d in issues[0]["declarations"]})
        self.assertEqual(1, planner.state["inventory:page:1"]["attempts"])
        self.assertTrue(planner.state["inventory:page:1"]["accepted"])
        from getittaxed.planning import InventoryValidationError, validate_inventory_proposal
        from getittaxed.requirements import evidence_index
        invalid = copy.deepcopy(candidate)
        invalid["requirements"].append(req("D7", "sum", "A99"))
        with self.assertRaises(InventoryValidationError) as rejected:
            validate_inventory_proposal(template, invalid, evidence_index(template), allow_partial=True)
        self.assertTrue(any(i["path"] == "requirements[3]" for i in rejected.exception.issues))

    def test_exhausted_page_does_not_consume_blind_or_later_page_budgets_on_resume(self):
        template = workbook([(f"A{n}", "Current request " + ("x" * 290)) for n in range(1, 21)])
        calls = []
        class Gateway:
            settings = {"planning_page_bytes": 2048}
            def request_json(self, role, system, user, schema):
                if "proposal" in user:
                    return {"accepted": True, "issues": []}
                batch = user["input"]["workbook"]
                first = batch[0]["page"]
                calls.append((role, first))
                if first == 1 and role == "planner":
                    raise PlanError("invalid first inventory")
                return {"requirements": [req("D9", "count")] if first > 1 else [], "scope": {}, "issues": []}
        planner = TemplatePlanner(Gateway(), self.directory)
        manifest, _, issues = planner.inventory_requirements(template, allow_partial=True)
        self.assertIn("D9", [r["target"] for r in manifest["requirements"]])
        self.assertTrue(any(i["category"] == "inventory_page_unresolved" for i in issues))
        self.assertIn(("verifier", 1), calls)
        self.assertEqual(calls.count(("planner", 1)), 4)
        before = list(calls)
        again = TemplatePlanner(Gateway(), self.directory)
        self.assertEqual(manifest, again.inventory_requirements(template, allow_partial=True)[0])
        self.assertEqual(before, calls)
        plan = recover_interpretation(again, template, {"tables": []}, self.directory, "later failure")
        self.assertTrue(next(c for c in plan["cells"] if c["cell"] == "A1")["classification_unknown"])

    def test_durable_budget_denial_keeps_exhausted_candidate_for_subset_review_on_resume(self):
        from getittaxed.providers import ProviderBudgetExhausted
        from getittaxed.shared_budget import SharedBudget

        template = workbook([("A1", "Count all current records"), ("A2", "Count the second population")])
        inventory = {"tables": [{"id": "records", "path": "rows.csv", "columns": ["Value"]}]}
        sent = []
        ledger = self.directory / "budget.sqlite"

        class Gateway:
            def __init__(self):
                self.budget = SharedBudget(ledger, 7, 100000)

            def request_json(self, role, system, user, schema):
                self.budget.reserve("request", 0)
                sent.append(role)
                if "proposal" in user:
                    return {"accepted": True, "issues": []}
                if user["input"]["phase"] == "inventory":
                    return {"requirements": [req("D8", "count"), req("D9", "count", "A2")],
                            "scope": {}, "issues": []}
                assigned = next(r for r in user["input"]["requirements"] if r["target"] == "D8")
                return {"cells": [{"sheet": "Current", "cell": "D8", "kind": "output", "task_id": "n",
                                   "reason": "Current count"}],
                        "tasks": [{"sheet": "Current", "target": "D8", "id": "n", "depends_on": [],
                                   "kind": "aggregate", "operation": {"type": "aggregate", "aggregate": "count",
                                                                      "table_id": "records"},
                                   "requirement_ids": [assigned["id"]]}], "issues": []}

        for _ in range(2):
            gateway = Gateway()
            with self.assertRaises(ProviderBudgetExhausted) as denied:
                TemplatePlanner(gateway, self.directory).build(template, inventory)
            self.assertEqual("subset_review", denied.exception.details["phase"])
            self.assertFalse(denied.exception.details["request_sent"])
            saved = json.loads((self.directory / "planning-checkpoints.json").read_text())["plan:page:1"]
            self.assertEqual("model_budget_exhausted", saved["waiting_category"])
            self.assertEqual(4, saved["attempts"])
            self.assertEqual("D8", saved["last_candidate"]["tasks"][0]["target"])
            self.assertNotIn("subset_accepted", saved)
            self.assertEqual(7, gateway.budget.snapshot()["calls"])
            self.assertEqual(7, len(sent))

    def test_oversized_target_delivers_all_requirements_to_both_roles(self):
        template = workbook([("A1", "Capture the current result")])
        entries = [req("D9", metric, description="r" * 595) for metric in ("sum", "count", "min", "max", "average")]
        manifest = make_manifest(template, entries)
        pages = {"planner": {}, "verifier": {}}
        class Gateway:
            settings = {"planning_page_bytes": 2048}
            def request_json(self, role, system, user, schema):
                retrieved = user.get("retrieved", {})
                if retrieved:
                    pages[role][retrieved["page"]] = copy.deepcopy(retrieved["entries"])
                    if retrieved["page"] < retrieved["pages"]:
                        return {"read": {"document": retrieved["document"], "page": retrieved["page"] + 1}}
                if "proposal" in user:
                    return {"accepted": True, "issues": []}
                return {"cells": [{"sheet": "Current", "cell": "D9", "kind": "unresolved", "task_id": "r", "reason": "Ambiguous"}],
                        "issues": [], "tasks": [{"id": "r", "sheet": "Current", "target": "D9",
                        "kind": "unresolved", "depends_on": [], "requirement_ids": [r["id"] for r in manifest["requirements"]],
                        "operation": {"type": "unresolved", "reason": "Ambiguous", "category": "contradictory"}}]}
        planner = TemplatePlanner(Gateway(), self.directory)
        with patch.object(planner, "inventory_requirements", return_value=(manifest, {}, [])):
            plan = planner.build(template, {"tables": []})
        self.assertEqual(["D9"], [t["target"] for t in plan["tasks"]])
        self.assertGreater(len(pages["planner"]), 1)
        self.assertEqual(pages["planner"], pages["verifier"])
        for requirement in manifest["requirements"]:
            self.assertIn(requirement["id"], json.dumps(pages["planner"]))
        self.assertTrue(all(wire_size(entries) <= 2048 for entries in pages["planner"].values()))

    def test_application_retains_recovered_sum_as_provisional_while_inventory_is_partial(self):
        import threading
        from openpyxl import Workbook, load_workbook
        from getittaxed.providers import ProviderGateway
        from getittaxed.service import Application

        master = self.directory / "template.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Current"
        sheet["A1"] = "Compute total from all source records."
        sheet["B2"] = 777
        sheet["A3"] = "Describe any other required outputs."
        book.save(master)
        source = self.directory / "source"
        source.mkdir()
        (source / "records.json").write_text(json.dumps([
            {"Item": "a", "Charge": "1.05"}, {"Item": "b", "Charge": "2.25"},
        ]), encoding="utf-8")
        app = Application(self.directory / "app")
        settings = app.store.get()
        settings["profiles"] = [{"id": "test", "protocol": "openai_chat", "model": "fixture",
                                 "base_url": "http://127.0.0.1:19000"}]
        settings["roles"] = {role: "test" for role in ("planner", "verifier", "repair")}
        settings["repair_limit"] = 0
        app.store.save(settings)

        def response(gateway, role, system, user, schema):
            if "proposal" in user:
                return {"accepted": True, "issues": []}
            data = user["input"]
            if data["phase"] == "inventory":
                if role == "planner":
                    raise PlanError("Planner could not read this request.")
                return {"scope": {}, "issues": [], "requirements": [req("B2", "sum")]}
            family, = data["sources"]["family_index"]["entries"]
            return {"tasks": [{"id": "r", "target": "B2", "sheet": "Current", "kind": "aggregate",
                               "operation": {"type": "aggregate", "aggregate": "sum", "field": "Charge",
                                             "table_id": family["table_id"]},
                               "depends_on": [], "requirement_ids": [data["requirements"][0]["id"]]}],
                    "cells": [{"sheet": "Current", "cell": "B2", "kind": "output", "task_id": "r",
                               "reason": "Current sum"}], "issues": []}

        with patch.object(app, "_launch"), patch.object(ProviderGateway, "request_json", response):
            run = app.start({"execution_mode": "agentic", "template_path": str(master), "source_path": str(source),
                             "output_dir": str(self.directory / "reports")})["run_id"]
            app._run(run, threading.Event())
        record = app.record(run)
        self.assertEqual("partial", record["status"], record)
        self.assertTrue(any(i["category"] == "inventory_page_unresolved" for i in record["issues"]))
        report, = record["reports"]
        saved = load_workbook(report, data_only=True)
        self.addCleanup(saved.close)
        self.assertIsNone(saved["Current"]["B2"].value)
        self.assertEqual(sheet["A3"].value, saved["Current"]["A3"].value)
        ledger = json.loads(next(Path(record["output_dir"]).glob("*-accountability.json")).read_text())
        statuses = {c["cell"]: c["status"] for c in ledger["cells"]}
        self.assertEqual("unresolved", statuses["A3"])
        self.assertEqual("unresolved", statuses["B2"])
        self.assertEqual("3.3", ledger["tasks"]["results"]["Current!B2"]["value"])
        self.assertEqual("provisional", ledger["publication"]["candidate_receipt_status"])
        self.assertEqual(0, ledger["summary"]["verified_cells"])
