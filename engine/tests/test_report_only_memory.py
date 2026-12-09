"""A historical report is a reviewable example, never a fabricated audit pair."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed.audit_memory import MemoryStore
from getittaxed.contracts import canonical
from getittaxed.workbooks import digest_file, inspect_template


class ReportOnlyMemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.memory = MemoryStore(self.root / "state")
        self.company = "Synthetic Juniper Trading"
        self.report = self.root / "previous-report.xlsx"
        book = Workbook()
        book.active.title = "Prior review"
        book.active["A1"] = "Previously accepted requirement: amounts above 37"
        book.active["B2"] = 813579.42
        book.active["C2"] = "=B2*37"
        book.active["A7"] = (
            "- Accordingly, Synthetic Juniper Trading recorded 813579.42 in the previous source records.\n"
            "- The supporting evidence indicates a variance and requires further review."
        )
        book.save(self.report)
        self.historical_template = self.root / "historical-master.xlsx"
        book.active["B2"] = 0
        book.active["A7"] = ""
        book.save(self.historical_template)
        self.current = self.root / "current-master.xlsx"
        book.active.title = "Current review"
        book.active["A1"] = "Use the current amount and threshold of 91"
        book.active["B2"] = 0
        book.active["C2"] = "=B2*91"
        book.active["A7"] = ""
        book.save(self.current)
        book.close()

    def import_report(self, **params):
        return self.memory.dispatch("memory.import_history", {
            "company": self.company, "report_paths": [str(self.report)], **params})

    def retrieve(self, memory=None, company=None):
        return (memory or self.memory).retrieve(inspect_template(self.current),
            {"sha256": "a" * 64, "tables": [{"columns": ["Current product", "Current amount"]}]},
            {"company": company or self.company})["hints"]

    def test_report_only_import_is_pending_and_missing_context_stays_missing_after_approval(self):
        with patch("getittaxed.sources.index_sources", side_effect=AssertionError("No historical SOURCE was supplied")):
            imported = self.import_report()
        self.assertEqual("pending", imported["trust"])
        episode = self.memory.get(imported["id"])
        context = {"template": "not_provided", "source": "not_provided"}
        self.assertEqual(context, episode["provenance"]["historical_context"])
        for absent in ("template_sha256", "pattern_sha256", "source_sha256", "source_file_count"):
            self.assertNotIn(absent, episode["provenance"])
        self.assertEqual(["report"], [a["role"] for a in episode["provenance"]["artifacts"]])
        artifact = episode["provenance"]["artifacts"][0]
        self.assertEqual(digest_file(self.report), digest_file(self.memory.artifact_path(artifact["sha256"])))
        self.assertNotIn("changed_cells", episode["payload"]["summary"])
        self.assertNotIn("source_tables", episode["payload"]["summary"])
        self.assertEqual(1, episode["payload"]["summary"]["formula_cells"])
        self.assertFalse(episode["payload"]["independently_verified"])
        self.assertEqual([], self.retrieve())
        self.assertTrue(imported["candidate_ids"])
        self.assertFalse(any(self.memory.get(i)["layer"] == "semantic" for i in imported["candidate_ids"]))

        self.memory.approve(imported["id"])
        reopened = MemoryStore(self.root / "state")
        hints = self.retrieve(reopened)
        self.assertTrue(any(h["pattern"].get("kind") == "historical_report_pattern" for h in hints))
        styles = [h["pattern"]["style"] for h in hints if "style" in h["pattern"]]
        self.assertTrue(any(style["layout"] == "bullets" for style in styles))
        self.assertTrue(all(h["historical_context"] == context for h in hints))
        self.assertTrue(all(h["trust"] == "user_approved" and h["pattern"]["fresh_binding_required"] for h in hints))
        for secret in (self.company, "813579.42", '"37"', '"91"', "previous-report", "Prior review", "Accordingly", "B2"):
            self.assertNotIn(secret, canonical(hints))
        self.assertEqual([], self.retrieve(reopened, "Synthetic Aspen Trading"))
        self.assertFalse(reopened.get(imported["id"])["payload"]["independently_verified"])
        self.memory.invalidate(imported["id"])
        self.assertEqual([], self.retrieve(reopened))

    def test_optional_template_and_source_keep_separate_provenance_and_mapping_limits(self):
        historical_source = self.root / "old-source"
        historical_source.mkdir()
        (historical_source / "records.csv").write_text("Company,Amount\nSynthetic Juniper Trading,813579.42\n", encoding="utf-8")
        template_only = self.import_report(template_path=str(self.historical_template))
        source_only = self.import_report(source_path=str(historical_source))
        for imported, provided in ((template_only, "template"), (source_only, "source")):
            episode = self.memory.get(imported["id"])
            context = episode["provenance"]["historical_context"]
            self.assertEqual("provided", context[provided])
            self.assertEqual("not_provided", context["source" if provided == "template" else "template"])
            self.assertFalse(any(self.memory.get(i)["layer"] == "semantic" for i in imported["candidate_ids"]))
        self.assertEqual(1, self.memory.get(source_only["id"])["payload"]["summary"]["source_tables"])
        self.assertIn("changed_cells", self.memory.get(template_only["id"])["payload"]["summary"])

    def test_backup_restore_and_global_promotion_retain_the_missing_context_limit(self):
        imported = self.import_report()
        self.memory.approve(imported["id"])
        method = next(i for i in imported["candidate_ids"]
                      if self.memory.get(i)["payload"]["pattern"].get("kind") == "historical_report_pattern")
        promoted = self.memory.approve(method, "global")
        global_hint = next(h for h in self.retrieve(company="Another synthetic company") if h["id"] == promoted["id"])
        self.assertEqual({"template": "not_provided", "source": "not_provided"}, global_hint["historical_context"])
        package = self.root / "backup.gtmemory"
        self.memory.export(package)
        restored = MemoryStore(self.root / "restored")
        restored.import_package(package)
        self.assertEqual([], self.retrieve(restored))
        restored_episode = next(e for e in restored.list()["entries"] if e["layer"] == "episodic")
        restored.approve(restored_episode["id"])
        hints = self.retrieve(restored)
        self.assertTrue(hints)
        self.assertTrue(all(h["historical_context"]["source"] == "not_provided" for h in hints))
        self.assertTrue(all(h["scope"] == "company" for h in hints), "Imported global methods need separate approval")

    def test_missing_context_cannot_be_forged_into_a_source_commitment_in_backup(self):
        imported = self.import_report()
        provenance = self.memory.get(imported["id"])["provenance"]
        for edits in ({"source_sha256": "a" * 64}, {"template_sha256": "b" * 64},
                      {"historical_context": {"template": "not_provided", "source": "provided"}},
                      {"historical_context": {"template": "not_provided", "source": []}},
                      {"historical_context": {"template": "not_provided", "source": "not_provided", "verified": True}}):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.memory._validate_provenance({**copy.deepcopy(provenance), **edits})
        package = self.root / "forged.gtmemory"
        self.memory.export(package)
        with zipfile.ZipFile(package) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(parts["memory.json"])
        for entry in manifest["entries"]:
            entry["provenance"]["historical_context"]["source"] = "provided"
        parts["memory.json"] = canonical(manifest).encode("utf-8")
        with zipfile.ZipFile(package, "w") as archive:
            for name, value in parts.items():
                archive.writestr(name, value)
        restored = MemoryStore(self.root / "rejected")
        with self.assertRaises(ValueError):
            restored.import_package(package)
        self.assertEqual(0, restored.status()["entries"])
        self.assertEqual(0, restored.status()["artifact_bytes"])

    def test_invalid_optional_inputs_and_bad_report_leave_no_partial_memory(self):
        for params in ({"template_path": str(self.root / "absent.xlsx")},
                       {"source_path": str(self.root / "absent-source")},
                       {"template_path": 0}, {"source_path": False}, {"report_paths": []}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.import_report(**params)
            self.assertEqual(0, self.memory.status()["entries"])
            self.assertEqual(0, self.memory.status()["artifact_bytes"])
        bad = self.root / "bad.xlsx"
        bad.write_bytes(b"not an OOXML archive")
        with self.assertRaises(zipfile.BadZipFile):
            self.import_report(report_paths=[str(self.report), str(bad)])
        self.assertEqual(0, self.memory.status()["entries"])
        self.assertEqual(0, self.memory.status()["artifact_bytes"])
        self.assertEqual([], list(self.memory.artifacts.iterdir()))

    def test_report_without_reusable_patterns_retains_evidence_without_inventing_candidates(self):
        plain = self.root / "plain-report.xlsx"
        book = Workbook()
        book.active["A1"] = "Amount"
        book.active["B2"] = 813579.42
        book.save(plain)
        book.close()
        imported = self.import_report(report_paths=[str(plain)], template_path="", source_path=None)
        self.assertEqual([], imported["candidate_ids"])
        self.assertEqual(1, self.memory.status()["entries"])
        self.assertEqual({"formula_cells": 0, "report_count": 1}, self.memory.get(imported["id"])["payload"]["summary"])
        self.memory.approve(imported["id"])
        self.assertEqual([], self.retrieve())

    def test_formula_free_current_requirements_can_consider_an_approved_report_method(self):
        imported = self.import_report()
        template = inspect_template(self.current)
        for sheet in template["sheets"]:
            sheet["cells"] = [cell for cell in sheet["cells"] if not cell.get("formula")]
        inventory = {"sha256": "a" * 64, "tables": [{"columns": ["Current product", "Current amount"]}]}
        scope = {"company": self.company}
        self.assertEqual([], self.memory.retrieve(template, inventory, scope)["hints"])
        self.memory.approve(imported["id"])

        def methods(current, sources=inventory, company_scope=scope):
            return [hint for hint in self.memory.retrieve(current, sources, company_scope)["hints"]
                    if hint["pattern"].get("kind") == "historical_report_pattern"]

        candidates = methods(template)
        self.assertTrue(candidates)
        self.assertTrue(all(hint["relevance"] == "current_context_method_candidate" for hint in candidates))
        self.assertTrue(all(hint["applicability"] == "not_established" for hint in candidates))
        self.assertTrue(all(hint["historical_context"] == {"template": "not_provided", "source": "not_provided"}
                            for hint in candidates))
        self.assertEqual([], methods(template, {"tables": []}))
        self.assertEqual([], methods(template, company_scope={"company": "Another synthetic company"}))
        no_instructions = {**template, "sheets": [{"name": "Current", "cells": [], "instructions": []}]}
        self.assertEqual([], methods(no_instructions))
        comments = {**template, "sheets": [{"name": "Current", "cells": [], "instructions": [
            {"text": "Calculate the current variance from the current source population."}]}]}
        self.assertTrue(methods(comments), "Current requirement text may be in workbook instruction objects")
        for old_value in ("813579.42", '"37"', "B2", "Prior review", self.company):
            self.assertNotIn(old_value, canonical(candidates))

    def test_later_style_approvals_do_not_crowd_out_an_equally_relevant_method(self):
        book = load_workbook(self.report)
        row = 10
        for layout in ("paragraph", "bullets", "numbered"):
            for formal in (False, True):
                for sentences in (1, 2):
                    text = ("Accordingly, current records establish a documented variance for further review."
                            if formal else "The current records establish a documented result for further review.")
                    if sentences == 2:
                        text += " Additional supporting documents remain available for the independent review."
                    if layout == "bullets":
                        text = "- " + text
                    elif layout == "numbered":
                        text = "1. " + text
                    book.active.cell(row, 1, text)
                    row += 1
        book.save(self.report)
        book.close()
        imported = self.import_report()
        styles = [identity for identity in imported["candidate_ids"]
                  if "style" in self.memory.get(identity)["payload"]["pattern"]]
        self.assertGreaterEqual(len(styles), 8)
        self.memory.approve(imported["id"])
        for identity in styles:
            self.memory.approve(identity)  # Actual later approvals, not a forged database rank.
        hints = self.retrieve()
        self.assertTrue(any(h["pattern"].get("kind") == "historical_report_pattern" for h in hints))
        self.assertTrue(any("style" in h["pattern"] for h in hints), "Available style guidance still has a place")
        self.assertLessEqual(len(hints), 8)
        self.assertEqual([], self.retrieve(company="Another synthetic company"))


if __name__ == "__main__":
    unittest.main()
