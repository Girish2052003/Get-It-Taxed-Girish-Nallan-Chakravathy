"""Independent output inventory, bounded context, and persistent repair regressions."""

import copy
import csv
import json
import os
import tempfile
import unittest
from pathlib import Path

from getittaxed.contracts import PlanError, fingerprint
from getittaxed.execution import execute_task, verify_task
from getittaxed.planning import PlanningPaused, TemplatePlanner, normalize_scope
from getittaxed.planning_context import (
    REQUEST_BYTES,
    PlanningDocuments,
    sheet_records,
)
from getittaxed.providers import Budget, ProviderUnavailable
from getittaxed.requirements import (
    instruction_id,
    make_manifest,
    requirement_gate_issues,
    validate_requirement_manifest,
)
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template
from openpyxl import Workbook
from openpyxl.styles import PatternFill
from openpyxl.utils.cell import get_column_letter, range_boundaries


def ref(sheet, cell):
    return {"sheet": sheet, "cell": cell}


def cell(address, value, **attrs):
    return {
        "address": address,
        "value": value,
        "formula": None,
        "style": 0,
        "data_type": "n",
        "kind": "blank" if value is None else "value",
        **attrs,
    }


def make_template(sheets):
    return {"sha256": fingerprint(sheets), "sheets": sheets}


class Gateway:
    def __init__(self, answer):
        self.answer = answer
        self.budget = Budget()
        self.sizes = []
        self.calls = []

    def request_json(self, role, system, user, schema):
        prompt = (
            system
            + "\nReturn only a JSON value conforming to this schema:\n"
            + json.dumps(schema)
            + json.dumps(user, ensure_ascii=False)
        )
        self.sizes.append(len(prompt.encode("utf-8")))
        self.budget.reserve(prompt, 8192)
        self.calls.append((role, user))
        return copy.deepcopy(self.answer(role, user))


class Compiler(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def inputs(self, sheet_name="Totals", setting_sheet="Other section", field="Weight", threshold="8", op=">"):
        sources = self.root / ("sources-" + field)
        sources.mkdir(exist_ok=True)
        for part in range(2):
            with (sources / f"part{part}.csv").open("w") as out:
                rows = csv.writer(out)
                rows.writerows(
                    [
                        [field, "Customer", "Unit", "Day"],
                        ["8", "Zephyr", "U1", "2024-12-01"],
                        ["9", "Zephyr", "U1", "2024-12-02"],
                    ]
                )
        inventory = index_sources(sources, self.root / "cache")
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = sheet_name
        sheet["A1"] = "Count applicable records"
        sheet["C4"].fill = PatternFill("solid", fgColor="FFFFFF")
        rules = workbook.create_sheet(setting_sheet)
        rules["D6"] = f"Include records with {field} {op} {threshold}."
        rules["E12"] = "Zephyr (aliases: ZR). Unit North includes U1."
        rules["H19"] = "Audit period December 2024 to January 2025."
        path = self.root / (sheet_name + ".xlsx")
        workbook.save(path)
        workbook.close()
        template = inspect_template(path)
        req = {
            "sheet": sheet_name,
            "target": "C4",
            "metric": "count",
            "description": "Count the selected population.",
            "refs": [ref(sheet_name, "A1"), ref(setting_sheet, "D6")],
            "predicates": [{"op": "gt" if op == ">" else "ge", "value": threshold, "field": field}],
        }
        scope = {
            "company": "Zephyr",
            "aliases": ["ZR"],
            "branches": ["North"],
            "metadata": {
                "requirement_refs": [ref(setting_sheet, "E12")],
                "period_refs": [ref(setting_sheet, "H19")],
                "branch_aliases": {"North": ["U1"]},
            },
        }
        return template, inventory, req, scope

    def responder(self, req, scope, field, *, omit=0, disconnect=False):
        count = 0
        interrupted = False

        def respond(role, body):
            nonlocal count, interrupted
            if "proposal" in body:
                if disconnect and (body["requirements_and_evidence"]["phase"] == "plan") and not interrupted:
                    interrupted = True
                    raise ProviderUnavailable("test endpoint unavailable")
                return {"accepted": True, "issues": []}
            data = body["input"]
            if data["phase"] == "inventory":
                return {"requirements": [req], "scope": scope, "issues": []}
            count += 1
            r = data["requirements"][0]
            key = r["sheet"] + "!" + r["target"]
            if count <= omit:
                return {
                    "cells": [{"sheet": r["sheet"], "cell": r["target"], "kind": "blank", "reason": "Formatting"}],
                    "tasks": [],
                    "issues": [],
                }
            family = data["sources"]["family_index"]["entries"][0]["family_id"]
            clause = {**r["predicates"][0], "field": field}
            task = {
                "id": key,
                "sheet": r["sheet"],
                "target": r["target"],
                "kind": "aggregate",
                "depends_on": [],
                "requirement_ids": [r["id"]],
                "requirement_refs": [],
                "operation": {
                    "type": "aggregate",
                    "aggregate": "count",
                    "relation": {"type": "family", "family_id": family},
                    "scope_fields": {"company": "Customer", "branch": "Unit", "date": "Day"},
                    "filters": [clause],
                },
            }
            return {
                "cells": [
                    {
                        "sheet": r["sheet"],
                        "cell": r["target"],
                        "kind": "output",
                        "task_id": key,
                        "reason": "Requested count",
                    }
                ],
                "tasks": [task],
                "issues": [],
            }

        return respond

    def test_dropped_blank_count_repaired_and_executed_across_all_sources(self):
        template, inventory, req, scope = self.inputs()
        gateway = Gateway(self.responder(req, scope, "Weight", omit=1))
        planner = TemplatePlanner(gateway, self.root)
        plan = planner.build(template, inventory)
        self.assertEqual(len(plan["tasks"]), 1)
        self.assertFalse(plan["issues"])
        self.assertEqual(planner.state["plan:page:1"]["attempts"], 2)
        self.assertEqual(plan["scope"]["period_start"], "2024-12-01")
        self.assertEqual(plan["scope"]["period_end"], "2025-01-31")
        self.assertEqual(plan["scope"]["metadata"]["branch_aliases"], {"North": ["U1"]})
        self.assertEqual(
            plan["requirement_manifest"], json.loads((self.root / "requirement-manifest.json").read_text())
        )
        task = plan["tasks"][0]
        scope = {**plan["scope"], "branch": "North", "branch_aliases": ["U1"]}
        context = {"scope": scope, "inventory": inventory, "template_path": template["path"], "upstream": {}}
        result = execute_task(task, context)
        self.assertEqual(result["value"], "2", result)
        self.assertTrue(verify_task(task, result, context)["passed"])
        for tamper in ("owner", "metric", "predicate", "field", "citation", "manifest"):
            changed = copy.deepcopy(plan)
            if tamper == "owner":
                changed["tasks"].clear()
            elif tamper == "metric":
                changed["tasks"][0]["operation"]["aggregate"] = "sum"
            elif tamper == "predicate":
                changed["tasks"][0]["operation"]["filters"][0]["op"] = "ge"
            elif tamper == "field":
                changed["tasks"][0]["operation"]["filters"][0]["field"] = "Customer"
            elif tamper == "citation":
                changed["tasks"][0]["requirement_refs"].pop()
            else:
                changed.pop("requirement_manifest")
            self.assertTrue(requirement_gate_issues(changed, template), tamper)

    def test_renamed_moved_scope_alias_period_changed_schema_and_threshold(self):
        template, inventory, req, scope = self.inputs("Renamed output", "Scope in back", "Mass", "9", ">=")
        gateway = Gateway(self.responder(req, scope, "Mass"))
        plan = TemplatePlanner(gateway, self.root).build(template, inventory)
        self.assertEqual(plan["tasks"][0]["operation"]["filters"], [{"field": "Mass", "op": "ge", "value": "9"}])
        self.assertEqual(
            {r["sheet"] for r in plan["tasks"][0]["requirement_refs"]}, {"Renamed output", "Scope in back"}
        )
        template["sha256"] = "f" * 64
        self.assertTrue(requirement_gate_issues(plan, template))

    def test_semantic_review_interruption_resumes_without_new_proposal(self):
        template, inventory, req, scope = self.inputs()
        gateway = Gateway(self.responder(req, scope, "Weight", disconnect=True))
        with self.assertRaises(PlanningPaused):
            TemplatePlanner(gateway, self.root).build(template, inventory)
        self.assertTrue((self.root / "requirement-manifest.json").is_file())
        plan = TemplatePlanner(gateway, self.root).build(template, inventory)
        self.assertFalse(requirement_gate_issues(plan, template))
        proposals = [body for role, body in gateway.calls if role == "planner"]
        self.assertEqual(len(proposals), 2)
        self.assertEqual(
            json.loads((self.root / "planning-checkpoints.json").read_text())["plan:page:1"]["attempts"], 1
        )

    def test_four_omissions_leave_task_and_stop_after_restart(self):
        template, inventory, req, scope = self.inputs()
        gateway = Gateway(self.responder(req, scope, "Weight", omit=8))
        for _ in range(2):
            plan = TemplatePlanner(gateway, self.root).build(template, inventory)
            self.assertEqual(plan["tasks"][0]["kind"], "unresolved")
            self.assertEqual(plan["tasks"][0]["target"], "C4")
            self.assertTrue(plan["issues"])
        self.assertEqual(sum(r == "planner" and b["input"]["phase"] == "plan" for r, b in gateway.calls), 4)

    def test_lossless_blank_attributes_and_unbounded_sheet_directory(self):
        sheets = []
        for i in range(117):
            cells = [cell("C2", "Read this section", data_type="s", kind="value")]
            cells.extend(
                cell(f"{get_column_letter(c)}{r}", None, style=(c // 2), referenced=(r % 9 == 0))
                for r in range(3, 25)
                for c in range(1, 9)
            )
            sheet = {"name": f"Section {i}", "cells": cells}
            sheets.append(sheet)
        stored = {
            c["address"]: {k: v for k, v in c.items() if k != "address"}
            for c in sheets[0]["cells"]
            if c["value"] is None
        }
        rebuilt = {}
        for record in sheet_records(sheets[0]):
            for area in record.get("blank_areas", []):
                c1, r1, c2, r2 = range_boundaries(area)
                for r in range(r1, r2 + 1):
                    for c in range(c1, c2 + 1):
                        self.assertNotIn(f"{get_column_letter(c)}{r}", rebuilt)
                        rebuilt[f"{get_column_letter(c)}{r}"] = record["attributes"]
        self.assertEqual(stored, rebuilt)
        docs = PlanningDocuments(make_template(sheets), {})
        self.assertEqual(
            {entry["name"] for batch in docs.workbook_pages() for entry in batch}, {s["name"] for s in sheets}
        )

    def test_source_paging_and_actual_retrieval(self):
        tables = [
            {
                "id": f"t{i}",
                "columns": [f"Column {i}"],
                "path": f"p{i}",
                "sheet": "Data",
                "row_count": i,
                "metadata": {"unit": f"U{i}"},
            }
            for i in range(701)
        ]
        inventory = {"tables": tables}
        template = make_template([{"name": "Results", "cells": [cell("A1", "Independently identify a source.")]}])
        docs = PlanningDocuments(template, inventory)
        first = docs.sources()["family_index"]
        self.assertGreater(first["pages"], 1)
        descriptors = [
            entry for i in range(1, first["pages"] + 1) for entry in docs.read("source-families", i)["entries"]
        ]
        self.assertEqual({d["table_id"] for d in descriptors}, {t["id"] for t in tables})
        self.assertEqual(docs.read("table:t700")["entries"][-1], {"key": "metadata", "value": {"unit": "U700"}})

        def respond(role, data):
            if "proposal" in data:
                return {"accepted": True, "issues": []}
            if "retrieved" not in data:
                return {"read": {"document": "table:t700", "page": 1}, "notes": "Look for the source unit."}
            self.assertEqual(data["retrieved"]["document"], "table:t700")
            return {"requirements": [], "scope": {}, "issues": []}

        gateway = Gateway(respond)
        plan = TemplatePlanner(gateway, self.root).build(template, inventory)
        self.assertFalse(plan["issues"])
        self.assertLess(max(gateway.sizes), REQUEST_BYTES)

    def test_alias_must_be_a_whole_identity(self):
        evidence = {("Rules", "A1"): ["Company is Polar."]}
        scope = {"company": "Polar", "aliases": ["ola"], "metadata": {"requirement_refs": [ref("Rules", "A1")]}}
        with self.assertRaises(PlanError):
            normalize_scope(scope, evidence)
        scope["aliases"] = ["P."]
        evidence["Rules", "A1"] = ["Company Polar, alias P. in this export."]
        self.assertEqual(normalize_scope(scope, evidence)["aliases"], ["P."])

    def test_explicit_destination_survives_empty_interpreter_and_manifest_tamper(self):
        template = make_template(
            [
                {
                    "name": "Q",
                    "cells": [
                        cell("A1", "Report the count of selected records in C7."),
                        cell("A2", "Never report the count of rejected records in B9."),
                    ],
                }
            ]
        )
        manifest = make_manifest(template, [])
        self.assertEqual([(r["metric"], r["target"]) for r in manifest["requirements"]], [("count", "C7")])
        tampered = {**manifest, "requirements": []}
        tampered["sha256"] = fingerprint({k: v for k, v in tampered.items() if k != "sha256"})
        with self.assertRaises(PlanError):
            validate_requirement_manifest(tampered, template)

    def test_unanchored_scope_and_large_citations_fully_exposed_to_both_roles(self):
        note = {"kind": "header_footer", "text": "Coverage period Nov 2024 to Jan 2025.", "part": "sheet.xml"}
        long = "Prior clause. " * 920 + "Final relevant clause."
        template = make_template(
            [
                {"name": "Rules", "instructions": [note], "cells": [cell("A1", long)]},
                {"name": "Totals", "cells": [cell("C2", None)]},
            ]
        )
        inventory = {"tables": [{"id": "data", "path": "synthetic", "columns": ["Measure"]}]}
        req = {
            "sheet": "Totals",
            "target": "C2",
            "metric": "count",
            "description": "Count.",
            "refs": [ref("Rules", "A1")],
        }
        period = {"sheet": "Rules", "instruction_id": instruction_id(note)}

        def answer(role, body):
            page = body.get("retrieved", {})
            if page and page["page"] < page["pages"]:
                return {"read": {"document": page["document"], "page": page["page"] + 1},
                        "notes": "Retain the original requirement and continue through all citation fragments."}
            if "proposal" in body:
                return {"accepted": True, "issues": []}
            data = body["input"]
            if data["phase"] == "inventory":
                return {"requirements": [req], "scope": {"metadata": {"period_refs": [period]}}, "issues": []}
            r = data["requirements"][0]
            self.assertIn("document", r)
            return {
                "tasks": [
                    {
                        "id": "Totals!C2",
                        "sheet": "Totals",
                        "target": "C2",
                        "kind": "aggregate",
                        "depends_on": [],
                        "operation": {"type": "aggregate", "aggregate": "count", "table_id": "data"},
                        "requirement_ids": [r["id"]],
                        "requirement_refs": [],
                    }
                ],
                "cells": [
                    {"sheet": "Totals", "cell": "C2", "kind": "output", "task_id": "Totals!C2", "reason": "Count."}
                ],
                "issues": [],
            }

        gw = Gateway(answer)
        plan = TemplatePlanner(gw, self.root).build(template, inventory)
        self.assertFalse(plan["issues"])
        self.assertEqual(plan["tasks"][0]["requirement_refs"][0]["text"], long)
        self.assertEqual(plan["scope"]["period_start"], "2024-11-01")
        for role in ("planner", "verifier"):
            pages = [b["retrieved"] for r, b in gw.calls if r == role and "retrieved" in b]
            self.assertGreater(len(pages), 1)
            self.assertEqual({p["page"] for p in pages}, set(range(1, pages[0]["pages"] + 1)))

    def test_graph_repair_or_exhaustion_preserves_mandatory_owners(self):
        for succeed in (True, False):
            with self.subTest(succeed=succeed):
                run = self.root / str(succeed)
                template = make_template(
                    [
                        {
                            "name": "Analysis",
                            "cells": [cell("A1", "First value"), cell("A2", "Interpret the first value.")],
                        }
                    ]
                )
                inventory = {"tables": [{"id": "data", "path": "synthetic", "columns": ["Measure"]}]}

                def respond(role, body):
                    if "proposal" in body:
                        return {"accepted": True, "issues": []}
                    data = body["input"]
                    if data["phase"] == "inventory":
                        return {
                            "requirements": [
                                {
                                    "sheet": "Analysis",
                                    "target": "B1",
                                    "metric": "count",
                                    "description": "Count.",
                                    "refs": [ref("Analysis", "A1")],
                                },
                                {
                                    "sheet": "Analysis",
                                    "target": "B2",
                                    "metric": "observation",
                                    "description": "State the result.",
                                    "refs": [ref("Analysis", "A2")],
                                },
                            ],
                            "scope": {},
                            "issues": [],
                        }
                    if data["phase"] == "graph":
                        ident = "Analysis!B1" if succeed else "removed"
                        return {
                            "repairs": [{"id": "Analysis!B2", "depends_on": [ident], "variables": {"v": ident}}]
                        }
                    tasks, cells = [], []
                    for r in data["requirements"]:
                        kind = "aggregate" if r["metric"] == "count" else "observation"
                        op = (
                            {"type": "aggregate", "aggregate": "count", "table_id": "data"}
                            if kind == "aggregate"
                            else {"type": "observation", "text": "Value {v}", "variables": {"v": "deleted"}}
                        )
                        ident = r["sheet"] + "!" + r["target"]
                        tasks.append(
                            {
                                "id": ident,
                                "sheet": r["sheet"],
                                "target": r["target"],
                                "kind": kind,
                                "depends_on": [] if kind == "aggregate" else ["deleted"],
                                "requirement_refs": r["refs"],
                                "operation": op,
                            }
                        )
                        cells.append(
                            {
                                "sheet": r["sheet"],
                                "cell": r["target"],
                                "kind": "output",
                                "task_id": ident,
                                "reason": "Independent owner.",
                            }
                        )
                    return {"tasks": tasks, "cells": cells, "issues": []}

                gw = Gateway(respond)
                for _ in range(2):
                    plan = TemplatePlanner(gw, run).build(template, inventory)
                    self.assertEqual(len(plan["tasks"]), 2)
                    self.assertEqual(bool(plan["issues"]), not succeed)
                    self.assertEqual(plan["tasks"][1]["depends_on"], ["Analysis!B1" if succeed else "deleted"])
                repairs = [b for role, b in gw.calls if role == "planner" and b["input"]["phase"] == "graph"]
                self.assertEqual(len(repairs), 1 if succeed else 3)

    def test_failed_output_leaves_independently_reviewed_peer_intact(self):
        template, inventory, req, scope = self.inputs()
        base = self.responder(req, scope, "Weight")

        def respond(role, data):
            result = base(role, data)
            if role == "planner" and data["input"]["phase"] == "inventory":
                result["requirements"].append({**req, "target": "D4", "description": "Second count."})
            return result

        gateway = Gateway(respond)
        plan = TemplatePlanner(gateway, self.root).build(template, inventory)
        self.assertEqual(
            [(t["target"], t["kind"]) for t in plan["tasks"]], [("C4", "aggregate"), ("D4", "unresolved")]
        )
        self.assertFalse(requirement_gate_issues(plan, template))

    def test_many_sections_and_partitions_complete_normal_planning(self):
        sheets = [
            {"name": f"Page {n}", "cells": [cell("A1", "Count selected units."), cell("B1", None)]}
            for n in range(117)
        ]
        template = make_template(sheets)
        inventory = {"tables": [{"id": f"p{n}", "path": f"p{n}.csv", "columns": ["Units"]} for n in range(801)]}

        def answer(role, body):
            if "proposal" in body:
                return {"accepted": True, "issues": []}
            data = body["input"]
            if data["phase"] == "inventory":
                return {
                    "scope": {},
                    "issues": [],
                    "requirements": [
                        {
                            "sheet": p["name"],
                            "target": "B1",
                            "metric": "count",
                            "description": "Count units.",
                            "refs": [ref(p["name"], "A1")],
                        }
                        for p in data["workbook"]
                    ],
                }
            family = data["sources"]["family_index"]["entries"][0]
            self.assertEqual(family["members"], 801)
            tasks, cells = [], []
            for r in data["requirements"]:
                owner = r["sheet"] + "!B1"
                tasks.append(
                    {
                        "id": owner,
                        "sheet": r["sheet"],
                        "target": "B1",
                        "kind": "aggregate",
                        "depends_on": [],
                        "requirement_ids": [r["id"]],
                        "requirement_refs": [],
                        "operation": {
                            "type": "aggregate",
                            "relation": {"type": "family", "family_id": family["family_id"]},
                            "aggregate": "count",
                        },
                    }
                )
                cells.append(
                    {"sheet": r["sheet"], "cell": "B1", "kind": "output", "reason": "Count.", "task_id": owner}
                )
            return {"tasks": tasks, "cells": cells, "issues": []}

        gateway = Gateway(answer)
        plan = TemplatePlanner(gateway, self.root).build(template, inventory)
        self.assertFalse(plan["issues"])
        self.assertEqual(len(plan["tasks"]), 117)
        self.assertLess(max(gateway.sizes), REQUEST_BYTES)

    @unittest.skipUnless(
        os.environ.get("GIT_TAXED_PRIVATE_TEMPLATE"), "optional private template envelope measurement"
    )
    def test_private_master_budget(self):
        template = inspect_template(os.environ["GIT_TAXED_PRIVATE_TEMPLATE"])
        self.assertGreater(sum(len(s["cells"]) for s in template["sheets"]), 65000)
        inventory = {"tables": [{"id": "sample", "path": "synthetic", "columns": ["Measure"], "metadata": {}}]}
        # A workload double deliberately requests one operation per worksheet.
        # This measures full input + output + verification traffic, not the
        # financial meaning of any private workbook cell.
        by_name = {}
        for sheet in template["sheets"]:
            citation = next((c for c in sheet["cells"] if c.get("value") and not c.get("formula")), None)
            target = next((c for c in sheet["cells"] if c.get("value") is None and not c.get("formula")), None)
            if citation and target:
                by_name[sheet["name"]] = {
                    "sheet": sheet["name"],
                    "target": target["address"],
                    "metric": "count",
                    "description": "Synthetic sizing operation.",
                    "refs": [ref(sheet["name"], citation["address"])],
                }

        def answer(role, data):
            if "proposal" in data:
                return {"accepted": True, "issues": []}
            part = data["input"]
            if part["phase"] == "inventory":
                names = {p["name"] for p in part["workbook"]}
                return {"scope": {}, "requirements": [by_name[n] for n in names if n in by_name], "issues": []}
            tasks, cells = [], []
            for req in part["requirements"]:
                ident = req["sheet"] + "!" + req["target"]
                tasks.append(
                    {
                        "id": ident,
                        "sheet": req["sheet"],
                        "target": req["target"],
                        "kind": "aggregate",
                        "depends_on": [],
                        "operation": {"type": "aggregate", "aggregate": "count", "table_id": "sample"},
                        "requirement_refs": [],
                        "requirement_ids": [req["id"]],
                    }
                )
                cells.append(
                    {
                        "sheet": req["sheet"],
                        "cell": req["target"],
                        "kind": "output",
                        "task_id": ident,
                        "reason": "Sizing operation.",
                    }
                )
            return {"cells": cells, "tasks": tasks, "issues": []}

        gw = Gateway(answer)
        plan = TemplatePlanner(gw, self.root).build(template, inventory)
        self.assertEqual(sum(t["kind"] == "aggregate" for t in plan["tasks"]), len(by_name))
        self.assertFalse(plan["issues"])
        self.assertLess(max(gw.sizes), REQUEST_BYTES)
        print(
            "Private envelope",
            len(template["sheets"]),
            len(plan["cells"]),
            len(gw.sizes),
            max(gw.sizes),
            gw.budget.snapshot()["reserved_tokens"],
        )
