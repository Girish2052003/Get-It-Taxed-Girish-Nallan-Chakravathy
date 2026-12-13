"""Portable audit export verification, including the actual stdio service."""
from __future__ import annotations

import csv
import json
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree
import zipfile

from pypdf import PdfReader

from getittaxed import audit_exports
from scripts.universal_acceptance import challenge, configure, host, run_audit


class AuditExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_completed_workbook_parity_consent_and_tampering(self):
        case = challenge(self.root / "fixture", 85, "base")
        with host(self.root / "state") as call:
            configure(call)
            record = run_audit(call, case, self.root / "reports", "deterministic")
            self.assertEqual(record["status"], "verified", record["issues"])
            report = Path(record["reports"][0])
            digest = sha256(report.read_bytes()).hexdigest()
            request = {"run_id": record["run_id"], "report_path": str(report)}
            pending = self.root / "pending.json"
            with self.assertRaisesRegex(ValueError, "confirm"):
                call("audit.export", **request, output_path=str(pending))
            self.assertFalse(pending.exists())
            request["confirmed"] = True
            for ext in ("json", "csv", "docx", "pdf"):
                path = self.root / ("results." + ext)
                result = call("audit.export", **request, output_path=str(path))
                self.assertEqual(sha256(path.read_bytes()).hexdigest(), result["sha256"])
                self.assertEqual(result["report_sha256"], digest)
                self.assertEqual(result["cells"], 3)
                self.assertTrue(result["verified"])
                self.assertEqual(result["format"], ext)
                with self.assertRaisesRegex(ValueError, "new file"):
                    call("audit.export", **request, output_path=str(path))
            exported = json.loads((self.root / "results.json").read_text(encoding="utf-8"))
            scope, rows = exported["scope"], exported["cells"]
            self.assertEqual(scope["report_sha256"], digest)
            self.assertEqual(scope["period_start"], "1926-01-01")
            self.assertEqual(scope["period_end"], "2126-12-31")
            self.assertEqual(scope["run_id"], record["run_id"])
            self.assertEqual({row["cell"]: row["value"] for row in rows}, case["expected"])
            self.assertEqual(next(row["formula"] for row in rows if row["cell"] == "N8"), "=I36*2")
            with (self.root / "results.csv").open("r", encoding="utf-8-sig", newline="") as src:
                parsed = [{k: json.loads(v) for k, v in row.items()} for row in csv.DictReader(src)]
            self.assertEqual(parsed, [{**row, **scope} for row in rows])
            with zipfile.ZipFile(self.root / "results.docx") as docx:
                text = " ".join(ElementTree.fromstring(docx.read("word/document.xml")).itertext())
                self.assertNotIn("External", docx.read("_rels/.rels").decode())
            with (self.root / "results.pdf").open("rb") as src:
                pdf = PdfReader(src, strict=True)
                pdf_text = "\n".join(page.extract_text() for page in pdf.pages)
            for blob in (text, pdf_text):
                for token in (scope["company"], scope["branch"], case["sheet"], *case["expected"],
                              *case["expected"].values(), "=I36*2", digest):
                    self.assertIn(token, blob)
            with self.assertRaisesRegex(ValueError, "Supported"):
                call("audit.export", **request, output_path=str(self.root / "wrong.exe"))
            with self.assertRaisesRegex(ValueError, "new file"):
                call("audit.export", **request, output_path=str(case["source"] / "test.csv"))
            with self.assertRaisesRegex(ValueError, "published workbook"):
                call("audit.export", **{**request, "report_path": str(case["template"])}, output_path=str(pending))
            self.assertEqual(digest, sha256(report.read_bytes()).hexdigest())
            branch = record["completed_branches"][0]
            ledger = report.parent / branch["accountability"]["name"]
            contents = ledger.read_bytes()
            ledger.write_bytes(contents + b" ")
            with self.assertRaisesRegex(ValueError, "changed"):
                call("audit.export", **request, output_path=str(pending))
            ledger.write_bytes(contents)
            report.write_bytes(report.read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "publication receipt"):
                call("audit.export", **request, output_path=str(pending))
            self.assertFalse(pending.exists())

    def test_authorized_split_preserves_complete_cells_references_and_formula_text(self):
        from openpyxl import load_workbook
        case = challenge(self.root / "fixture", 118, "base")
        with host(self.root / "state") as call:
            configure(call)
            record = run_audit(call, case, self.root / "reports", "deterministic")
            path = self.root / "parts.xlsx"
            args = {"run_id": record["run_id"], "report_path": record["reports"][0],
                    "confirmed": True, "output_path": str(path)}
            for layout in [None, {"split": False, "rows_per_part": 2}, {"split": True, "rows_per_part": True},
                           {"split": True, "rows_per_part": 1048576}]:
                with self.assertRaisesRegex(ValueError, "split layout"):
                    call("audit.export", **args, layout=layout)
                self.assertFalse(path.exists())
            saved = call("audit.export", **args, layout={"split": True, "rows_per_part": 2})
            self.assertEqual(saved["parts"], ["Results", "Results 2"])
            book = load_workbook(path)
            rows = []
            for sh in book:
                self.assertFalse(any(c.data_type == "f" for row in sh for c in row))
                it = sh.values
                header = next(it)
                rows.extend(dict(zip(header, row)) for row in it)
            self.assertEqual([x["Ordinal"] for x in rows], ["1", "2", "3"])
            from decimal import Decimal
            self.assertEqual({x["Cell"]: Decimal(x["Value"]) for x in rows},
                             {k: Decimal(v) for k,v in case["expected"].items()})
            original = self.root / "register.json"
            call("audit.export", **{**args, "output_path": str(original)})
            raw = json.loads(original.read_text(encoding="utf-8"))
            self.assertEqual([(x["Cell"], x["Value"], x["Formula"]) for x in rows],
                             [(x["cell"], x["value"], x["formula"]) for x in raw["cells"]])
            self.assertEqual({x["Report sha256"] for x in rows}, {saved["report_sha256"]})
            self.assertEqual(next(x["Formula"] for x in rows if x["Cell"] == "N8"), "="+case["targets"][0]+"*2")

    def test_quoted_text_and_unicode_survive_or_fail_explicitly(self):
        data = {"scope": {"company": "அறம்", "branch": "B"}, "cells": [
            {"sheet": "தமிழ்", "cell": "D3", "value": "=1+2", "task_id": "@example", "status": "verified",
             "formula": None, "storage_type": "inlineStr", "number_format": "General"}]}
        audit_exports._docx(self.root / "test.docx", data)
        audit_exports._csv(self.root / "test.csv", data)
        with (self.root / "test.csv").open(encoding="utf-8-sig", newline="") as src:
            row = next(csv.DictReader(src))
            self.assertFalse(any(value.startswith(("=", "+", "-", "@")) for value in row.values()))
            self.assertEqual(json.loads(row["value"]), "=1+2")
            self.assertEqual(json.loads(row["company"]), "அறம்")
        with self.assertRaisesRegex(ValueError, "DOCX"):
            audit_exports._pdf(self.root / "test.pdf", data)
        self.assertFalse((self.root / "test.pdf").exists())

    def test_no_missing_rows_at_pdf_page_boundaries(self):
        data = {"scope": {"company": "Testing", "branch": "B"}, "cells": [
            {"sheet": "One", "cell": f"C{i}", "value": str(i+20), "task_id": f"check-{i}",
             "status": "verified", "formula": None, "storage_type": "n", "number_format": "General"}
            for i in range(1, 1003)]}
        path = self.root / "multipage.pdf"
        audit_exports._pdf(path, data)
        with path.open("rb") as src:
            book = PdfReader(src, strict=True)
            self.assertGreater(len(book.pages), 4)
            names = [line for p in book.pages for line in p.extract_text().splitlines() if line.startswith("Task  ")]
            self.assertEqual(names, [f'Task  "check-{i}"' for i in range(1, 1003)])

    def test_text_validation_cannot_share_writer_omissions(self):
        from unittest.mock import patch
        data = {"scope": {"company": "A / B"}, "cells": [
            {"sheet": "A  /  B", "cell": "D3", "value": "quoted  /  value", "task_id": "T", "status": "verified",
             "formula": None, "storage_type": "inlineStr", "number_format": "General"}]}
        lines = list(audit_exports._lines(data))
        audit_exports._verify_text(lines, data)
        with patch.object(audit_exports, "_lines", return_value=lines[:-1]):
            with self.assertRaisesRegex(ValueError, "missing"):
                audit_exports._docx(self.root / "missing.docx", data)
            with self.assertRaisesRegex(ValueError, "missing"):
                audit_exports._pdf(self.root / "missing.pdf", data)
