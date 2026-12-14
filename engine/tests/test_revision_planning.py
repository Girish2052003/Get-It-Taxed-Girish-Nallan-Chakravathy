"""Fresh inputs, independent financial verification and selective recompilation."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from openpyxl import Workbook, load_workbook
from openpyxl.workbook.defined_name import DefinedName

from getittaxed import execution, sources, workbooks
from getittaxed.config import atomic_json
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.deterministic.revisions import RevisionCache, _family
from getittaxed.service import Application


class RevisionPlanning(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.units = self.source / "units.json"
        self.units.write_text('[{"Units": 2}, {"Units": 3}]')
        (self.source / "sales.json").write_text('[{"Sales": 9}]')
        self.path = self.root / "rules.xlsx"
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.sheet = self.book.active
        for address, rule in (("A1", "Write sum of Units in C4"), ("A2", "Write sum of Sales in C5"),
                              ("A3", "Value: C4 + C4 in D5"), ("D6", "=D5*2"), ("E5", "=C5*3")):
            self.sheet[address] = rule
        self.key = os.urandom(32)
        self.namespace = "one"

    def compile(self, *, status="verified", verify=True):
        self.book.save(self.path)
        template = workbooks.inspect_template(self.path)
        ident = uuid.uuid4().hex
        self.run = self.root / "runs" / ident
        inventory = sources.index_sources(self.source, self.run / "sources")
        record = {"run_id": ident, "status": status, "execution_mode": "deterministic",
                  "template_path": str(self.path), "source_path": str(self.source),
                  "intelligence_config": {"user": self.namespace}}
        atomic_json(self.run / "run.json", record)
        planner = DeterministicPlanner(self.run)
        planner.revision = RevisionCache(self.run, record, self.key)
        with patch.object(planner, "compile_task", wraps=planner.compile_task) as compiler:
            plan = planner.build(template, inventory)
        self.compiled = [call.args[0]["target"] for call in compiler.call_args_list]
        atomic_json(self.run / "plan.json", plan)
        self.receipt = json.loads((self.run / "deterministic-revision.json").read_text())
        cold = DeterministicPlanner(self.run / "fresh").build(template, inventory)
        self.assertEqual(cold, plan)
        if not verify:
            return plan
        context = {"inventory": inventory, "scope": plan["scope"], "template_path": str(self.path),
                   "upstream": {}, "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        pending = list(plan["tasks"])
        while pending:
            ready = [task for task in pending if set(task["depends_on"]) <= context["upstream"].keys()]
            self.assertTrue(ready)
            for task in ready:
                result = execution.execute_task(task, context)
                self.assertEqual("computed", result["status"], result)
                checked = execution.verify_task(task, result, context)
                self.assertTrue(checked["passed"], checked)
                context["upstream"][task["id"]] = result
                pending.remove(task)
        return {key: result["value"] for key, result in context["upstream"].items()}

    def test_material_rule_then_source_mutation_only_recompile_descendants(self):
        self.assertEqual("20", self.compile()["Sheet!D6"])
        self.sheet["A1"] = "Write maximum of Units in C4"
        self.assertEqual("12", self.compile()["Sheet!D6"])
        self.assertEqual(["C4", "D5"], self.compiled)
        self.assertEqual(["Sheet!C4"], self.receipt["direct_changes"])
        self.assertEqual(["Sheet!C4", "Sheet!D5", "Sheet!D6"], self.receipt["replanned"])
        self.assertEqual(["Sheet!C5", "Sheet!E5"], self.receipt["reused"])
        self.units.write_text('[{"Units": 2}, {"Units": 14}]')
        self.assertEqual("56", self.compile()["Sheet!D6"])
        self.assertEqual(["C4", "D5"], self.compiled)
        self.assertEqual(["Sheet!C5", "Sheet!E5"], self.receipt["reused"])
        self.assertEqual(0, self.receipt["reused_results"])

    def test_formula_edit_static_input_and_removed_owner(self):
        self.compile()
        self.sheet["B7"] = 4
        self.sheet["D6"] = "=D5*B7"
        self.assertEqual("40", self.compile()["Sheet!D6"])
        self.assertEqual([], self.compiled)
        self.assertEqual(["Sheet!D6"], self.receipt["replanned"])
        self.sheet["B7"] = 9
        self.assertEqual("90", self.compile()["Sheet!D6"])
        self.assertEqual(["Sheet!D6"], self.receipt["replanned"])
        self.sheet["A1"] = None
        self.sheet["C4"] = 7
        self.assertEqual("126", self.compile()["Sheet!D6"])
        self.assertEqual(["Sheet!C4"], self.receipt["removed"])
        self.assertEqual(["D5"], self.compiled)

    def test_bound_cell_value_and_format_invalidate_filter_before_execution(self):
        self.sheet["A1"] = "Write sum of Units where Units > cell K2 in C4"
        self.sheet["K2"] = 1
        self.assertEqual("20", self.compile()["Sheet!D6"])
        self.sheet["K2"] = 2
        self.assertEqual("12", self.compile()["Sheet!D6"])
        self.assertEqual(["C4", "D5"], self.compiled)
        self.sheet["K2"].number_format = "0.00%"
        plan = self.compile(verify=False)
        self.assertEqual("unresolved", next(t["kind"] for t in plan["tasks"] if t["target"] == "C4"))
        self.assertNotIn("Sheet!C4", self.receipt["reused"])

    def test_named_threshold_rebinds_after_edits_moves_and_local_shadowing(self):
        controls = self.book.create_sheet("Owner's settings")
        controls["B4"], controls["D9"] = 1, 2
        self.sheet["A1"] = "Write sum of Units where Units > named cell Floor_Units in C4"
        self.book.defined_names.add(DefinedName("floor_units", attr_text="'Owner''s settings'!$B$4"))
        self.assertEqual("20", self.compile()["Sheet!D6"])
        self.assertEqual("20", self.compile()["Sheet!D6"])
        self.assertIn("Sheet!C4", self.receipt["reused"])
        controls["B4"] = 2
        self.assertEqual("12", self.compile()["Sheet!D6"])
        self.assertEqual(["Sheet!C4", "Sheet!D5", "Sheet!D6"], self.receipt["replanned"])
        controls["D9"] = 1
        self.book.defined_names["floor_units"].attr_text = "'Owner''s settings'!$D$9"
        self.assertEqual("20", self.compile()["Sheet!D6"])
        self.sheet.defined_names.add(DefinedName("Floor_Units", attr_text="'Owner''s settings'!$B$4"))
        self.assertEqual("12", self.compile()["Sheet!D6"])
        self.assertIn("Sheet!C5", self.receipt["reused"])
        task = next(t for t in json.loads((self.run / "plan.json").read_text())["tasks"] if t["target"] == "C4")
        self.assertIn({"sheet": "Owner's settings", "cell": "B4", "text": "2"}, task["requirement_refs"])
        self.assertEqual("Floor_Units", task["deterministic"]["filter_parameters"][0]["name"])
        controls["B4"].number_format = "0.00%"
        self.assertEqual("unresolved", next(t["kind"] for t in self.compile(verify=False)["tasks"] if t["target"] == "C4"))

    def test_named_threshold_rejects_stale_unverifiable_and_output_inputs(self):
        self.sheet["A1"] = "Write sum of Units where Units > named cell UnitGate in C4"
        self.sheet["L2"], self.sheet["L3"], self.sheet["L4"] = 1, "=1+1", "2"
        self.sheet["C5"] = 1
        gate = DefinedName("UnitGate", attr_text="Sheet!$L$2")
        self.book.defined_names.add(gate)
        self.assertEqual("20", self.compile()["Sheet!D6"])
        for raw in ("Sheet!$L$2:$L$3", "Sheet!$L$3", "Sheet!$L$4", "Sheet!L2", "Sheet!$C$5",
                    "UnitGate", "absent", "'[Other.xlsx]Sheet'!$L$2", "1", "Sheet!$L$6"):
            with self.subTest(raw=raw):
                gate.attr_text = raw
                plan = self.compile(verify=False, status="partial")
                task = next(t for t in plan["tasks"] if t["target"] == "C4")
                self.assertEqual("unresolved", task["kind"], task)
                self.assertNotIn("Sheet!C4", self.receipt["reused"])

    def test_changed_parameter_reaches_saved_workbook_and_dependent_formula(self):
        controls = self.book.create_sheet("Limits")
        self.book.defined_names.add(DefinedName("MinimumUnits", attr_text="'Limits'!$F$7"))
        self.sheet["A1"] = "Write sum of Units where Units > named range MinimumUnits in C4"
        self.units.write_text('[{"Units":25},{"Units":50},{"Units":51}]')
        app = Application(self.root / "app")
        self.addCleanup(app.shutdown)
        for threshold, total in ((25, 101), (50, 51)):
            controls["F7"] = threshold
            self.book.save(self.path)
            ident = app.start({"source_path": str(self.source), "template_path": str(self.path),
                               "output_dir": str(self.root / "out"), "execution_mode": "deterministic"})["run_id"]
            deadline = time.monotonic() + 90
            while ident in app.active and time.monotonic() < deadline:
                time.sleep(.025)
            record = app.record(ident)
            self.assertEqual("verified", record["status"], record["issues"])
            report = load_workbook(record["reports"][0], data_only=True)
            try:
                self.assertEqual(threshold, report["Limits"]["F7"].value)
                self.assertEqual(total, report.active["C4"].value)
                self.assertEqual(total * 4, report.active["D6"].value)
            finally:
                report.close()

    def test_formula_cycle_cannot_reuse_old_edges(self):
        self.compile()
        self.sheet["D6"] = "=E5*3"
        self.sheet["E5"] = "=D6*2"
        plan = self.compile(verify=False)
        self.assertEqual({"D6", "E5"}, {t["target"] for t in plan["tasks"] if t["kind"] == "unresolved"})
        self.assertEqual(["Sheet!D6", "Sheet!E5"], self.receipt["replanned"])

    def test_signed_fragment_integrity_session_isolation_and_verified_parent(self):
        self.compile()
        for change in ("fragment", "plan", "namespace", "session", "partial"):
            with self.subTest(change=change):
                if change == "fragment":
                    path = self.run / "revision-fragments.json"
                    data = json.loads(path.read_text())
                    data["nodes"]["Sheet!C4"]["task"]["operation"]["aggregate"] = "max"
                    atomic_json(path, data)
                if change == "plan":
                    atomic_json(self.run / "plan.json", {})
                if change == "namespace":
                    self.namespace = "two"
                if change == "session":
                    self.key = os.urandom(32)
                if change == "partial":
                    self.compile(status="partial")
                self.assertEqual("20", self.compile()["Sheet!D6"])
                self.assertIsNone(self.receipt["parent"])
                self.assertFalse(self.receipt["reused"])

    def test_new_matching_partition_and_duplicate_rebind(self):
        self.compile()
        added = self.source / "more.json"
        added.write_text('[{"Units": 8}]')
        self.assertEqual("52", self.compile()["Sheet!D6"])
        added.write_bytes(self.units.read_bytes())
        plan = self.compile(verify=False)
        self.assertEqual("unresolved", next(t["kind"] for t in plan["tasks"] if t["target"] == "C4"))
        self.assertNotIn("Sheet!C4", self.receipt["reused"])

    def test_only_automatic_worker_recommendations_may_vary_within_a_family(self):
        def family(mode, workers, timeout=30):
            settings = {"worker_selection": mode, "max_workers": workers, "run_timeout_seconds": timeout}
            key = _family({"settings": settings})
            self.assertEqual(workers, settings["max_workers"])
            return key

        self.assertEqual(family("automatic", 1), family("automatic", 2))
        self.assertNotEqual(family("manual", 1), family("manual", 2))
        self.assertNotEqual(family("automatic", 1), family("manual", 1))
        self.assertNotEqual(family("automatic", 1), family("automatic", 1, 60))

    def test_application_worker_reuses_rules_and_verifies_new_saved_amounts(self):
        app = Application(self.root / "app")
        self.addCleanup(app.shutdown)
        app.store.save({**app.store.get(), "worker_selection": "automatic", "adaptive_concurrency": False})
        # Deliberately change the automatic hardware recommendation between
        # revisions, as can happen under real concurrent audit workloads.
        selector = patch("getittaxed.hardware.recommend_workers",
                         side_effect=[{"recommended_workers": 1}, {"recommended_workers": 2}])
        selector.start()
        self.addCleanup(selector.stop)
        self.book.save(self.path)
        for units, expected in ((4, 16), (11, 44)):
            self.units.write_text(json.dumps([{"Units": units}]))
            ident = app.start({"source_path": str(self.source), "template_path": str(self.path),
                               "output_dir": str(self.root / "out"), "execution_mode": "deterministic"})["run_id"]
            deadline = time.monotonic() + 90
            while ident in app.active and time.monotonic() < deadline:
                time.sleep(.025)
            record = app.record(ident)
            self.assertEqual("verified", record["status"], record["issues"])
            self.assertEqual(1 if units == 4 else 2, record["settings"]["max_workers"])
            receipt = json.loads((app._run_path(ident) / "deterministic-revision.json").read_text())
            report = load_workbook(record["reports"][0], data_only=True)
            try:
                self.assertEqual(expected, report.active["D6"].value)
                self.assertEqual(27, report.active["E5"].value)
            finally:
                report.close()
        self.assertEqual(["Sheet!C5", "Sheet!E5"], receipt["reused"], receipt)
