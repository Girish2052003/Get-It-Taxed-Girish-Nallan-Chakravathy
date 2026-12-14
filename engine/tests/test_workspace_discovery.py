"""Public synthetic fixtures. Tests exercise the installed service API and same-name multiple roots."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from getittaxed.service import Application
from getittaxed.workspace_discovery import index_roots
from getittaxed import sources
from getittaxed.workspace import interpret


class WorkspaceDiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = Application(self.root / "private")
        self.addCleanup(self.app.shutdown)
        self.call = self.app.dispatch

    def test_conflicting_masters_need_review(self):
        params = {"directory": str(self.root)}
        self.assertEqual(self.call("workspace.discover", params)["status"], "missing")
        for name in ("renamed.xlsx", "~$active.xlsx", "irrelevant.txt"):
            (self.root / name).touch()
        self.assertEqual(self.call("workspace.discover", params)["status"], "ready")
        (self.root / "移転.xlsm").touch()
        result = self.call("workspace.discover", params)
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual([x["name"] for x in result["templates"]], ["renamed.xlsx", "移転.xlsm"])

    def test_readiness_distinguishes_unavailable_and_unsupported(self):
        data = self.call("workspace.capabilities", {"queries": ["FUTURE_FORMULA"]})
        states = {v["name"]: v["status"] for v in data["operations"]}
        self.assertEqual(states["planner"], "unavailable")
        self.assertEqual(states["FUTURE_FORMULA"], "unsupported")
        self.assertEqual(states["SUM"], "usable")
        self.assertEqual(states["neural"], "experimental")

    def test_multiple_roots_identical_bytes_archive_and_hidden_files(self):
        roots = [self.root / d for d in ("first", "second")]
        for root in roots:
            root.mkdir()
            (root / "same.csv").write_text("Size,Shade\n10,Blue\n")
            (root / ".other.csv").write_text("Shade,Size\nRed,20\n")
        with zipfile.ZipFile(roots[1] / "extra.zip", "w") as archive:
            archive.writestr("same.csv", "Size,Shade\n40,Green\n")
        inventory = index_roots(roots, self.root / "cache", include_hidden=False)
        self.assertEqual(inventory["errors"], [])
        # Windows temporary paths may use short names. The manifest commits
        # the resolved names, which must each identify the exact input folder.
        expected = {f"R{i}": str(path.resolve(strict=True)) for i, path in enumerate(roots, 1)}
        self.assertEqual(inventory["roots"], expected)
        for i, path in enumerate(roots, 1):
            self.assertTrue(path.samefile(inventory["roots"][f"R{i}"]))
        self.assertEqual(inventory["root"], expected["R1"])
        self.assertEqual(inventory["excluded_hidden"], ["R1/.other.csv", "R2/.other.csv"])
        self.assertEqual({t["path"] for t in inventory["tables"]},
                         {"R1/same.csv", "R2/same.csv", "R2/extra.zip!/same.csv"})
        self.assertEqual(len({t["id"] for t in inventory["tables"]}), 3)
        sources.verify_inventory_integrity(inventory, require_current_reader=True)
        self.assertEqual(len(index_roots(roots, self.root / "again")["tables"]), 5)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            index_roots([*roots, roots[0]], self.root / "invalid")
        with self.assertRaisesRegex(ValueError, "output folder"):
            self.call("audit.start", dict(template_path="t.xlsx", source_path=str(roots[0]),
                                          extra_source_paths=[str(roots[1])], output_dir=str(roots[1] / "out")))

    def test_names_with_parent_segments_cannot_duplicate_or_redirect_a_root(self):
        base = self.root / "documents"
        child = base / "child"
        child.mkdir(parents=True)
        (base / "source.csv").write_text("Units,Group\n18,D\n", encoding="utf-8")
        alias = child / ".."
        indexed = index_roots([alias], self.root / "index")
        self.assertEqual(indexed["roots"], {"R1": str(base.resolve(strict=True))})
        self.assertTrue(base.samefile(indexed["root"]))
        self.assertEqual([f["path"] for f in indexed["files"]], ["source.csv"])
        with self.assertRaisesRegex(ValueError, "overlapping"):
            index_roots([base, alias], self.root / "invalid")
        with self.assertRaisesRegex(ValueError, "outside"):
            index_roots([base], alias / "new-cache")
        self.assertFalse((base / "new-cache").exists())

    def test_settings_validate_and_export_no_private_fields(self):
        p = {"mode": "deterministic"}
        self.assertNotIn("planner_profile", self.call("workspace.settings", p)["effective"])
        for bad in [{"horizon": True}, {"planner_profile": "x"}, {"api_key": "test"}, {"theme": "unknown"}]:
            with self.assertRaises(ValueError):
                self.call("workspace.save", {**p, "values": bad})
        self.call("workspace.save", {**p, "values": {"horizon": 1200, "remember_history": True}})
        dest = self.root / "profile.json"
        self.call("workspace.settings", {**p, "export_path": str(dest)})
        self.assertEqual(json.loads(dest.read_bytes())["values"], {"horizon": 1200})
        with self.assertRaises(FileExistsError):
            self.call("workspace.settings", {**p, "export_path": str(dest)})
        self.call("workspace.reset", p)
        self.assertEqual(self.call("workspace.save", {**p, "import_path": str(dest)})["effective"]["horizon"], 1200)
        dest.write_text(dest.read_text().replace("1200", "1201"))
        with self.assertRaises(ValueError):
            self.call("workspace.save", {**p, "import_path": str(dest)})

    def test_forecast_recognition_and_no_inference_for_deterministic(self):
        with patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError), \
             patch.object(self.app.store.credentials, "get", side_effect=AssertionError):
            self.assertEqual(self.call("workspace.run", {"prompt": "help"})["mode"], "deterministic")
            self.assertEqual(interpret("Forecast the next 100 years by [Station]"), (
                "forecast", {"frequency": "yearly", "horizon": 100, "dimension": "Station"}))
            self.assertEqual(interpret("What if units decrease by 20%?")[1]["scenario_pct"], "-20")
            with self.assertRaisesRegex(ValueError, "secrets"):
                self.call("workspace.run", {"prompt": "password goes here"})

    def test_mode_profile_actually_controls_audit_without_changing_shared_limits(self):
        self.call("workspace.save", {"mode": "deterministic", "values": {"max_workers": 2,
                  "worker_selection": "manual", "run_timeout_seconds": 367, "include_hidden_sources": False}})
        with patch.object(self.app, "_launch"):
            run = self.app.start(dict(template_path="a.xlsx", source_path="data", output_dir="outputs",
                                      execution_mode="deterministic"))
        record = self.app.record(run["run_id"])
        self.assertEqual(record["settings"]["max_workers"], 2)
        self.assertEqual(record["settings"]["run_timeout_seconds"], 367)
        self.assertIs(record["include_hidden_sources"], False)
        self.assertEqual(self.app.store.public_config()["run_timeout_seconds"], 7200)

    def test_scoped_clarification_is_reviewed_and_preserves_original(self):
        from openpyxl import Workbook, load_workbook
        src, dst = self.root / "source.xlsx", self.root / "revision.xlsx"
        book = Workbook()
        book.active["A1"] = "Write sum of Amt"
        book.active["B1"] = "=1+2"
        book.save(src)
        before = src.read_bytes()
        args = dict(template_path=str(src), sheet="Sheet", cell="A1", instruction="Write sum of Net Amount")
        first = self.call("workspace.clarify", args)
        self.assertEqual(first["original"], "Write sum of Amt")
        self.assertNotEqual(first["before"], first["after"])
        args.update(confirmed=True, review_sha256=first["review_sha256"], export_path=str(dst))
        self.assertFalse(dst.exists())
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("workspace.clarify", {**args, "instruction": "Write sum of Gross Amount"})
        with self.assertRaisesRegex(ValueError, "Formulas"):
            self.call("workspace.clarify", {**args, "cell": "B1"})
        self.call("workspace.clarify", args)
        self.assertEqual(src.read_bytes(), before)
        self.assertEqual(load_workbook(dst).active["A1"].value, args["instruction"])
        self.assertEqual(load_workbook(dst).active["B1"].value, "=1+2")
        with self.assertRaises(ValueError):
            self.call("workspace.clarify", args)
        dst.unlink()
        book.active["C1"] = "Different context"
        book.save(src)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("workspace.clarify", args)
