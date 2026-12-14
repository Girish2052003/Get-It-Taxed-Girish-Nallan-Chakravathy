"""Large evidence indexes retain all links without rendering discarded summaries."""
import html
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.service import Application


class EvidenceIndexStreamTests(unittest.TestCase):
    def test_large_evidence_preserves_all_escaped_source_links_and_limits_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            count = 250
            files = [{"snapshot_path": str(root / f"{n}.xlsx"), "path": f"<source-{n}>.xlsx",
                      "sha256": f"{n:064x}", "table_ids": [str(n)]} for n in range(count)]
            evidence = {"inputs": [{"id": str(n), "info": "x" * 1000} for n in range(count)],
                        "selected_rows": list(range(count))}
            output = root / "index.html"
            plan = {"tasks": [{"id": "count", "sheet": "A&B", "target": "B2"}]}
            outcome = {"results": {"count": {"evidence": evidence}}, "issues": []}
            original = json.JSONEncoder.iterencode
            visited = []
            def observe(encoder, value, *args, **kwargs):
                for part in original(encoder, value, *args, **kwargs):
                    if isinstance(value, dict) and "inputs" in value:
                        visited.append(len(part))
                    yield part
            with patch.object(json.JSONEncoder, "iterencode", observe):
                Application._write_evidence_index(output, "ledger&record.json", plan, outcome, [], {"files": files})
            page = output.read_text(encoding="utf-8")
            self.assertLess(sum(visited), 18000)
            self.assertEqual(page.count("<li>"), count)
            for item in files:
                self.assertIn(html.escape(item["path"]), page)
                self.assertIn(item["sha256"], page)
            self.assertIn("A&amp;B!B2", page)
            self.assertIn('href="ledger&amp;record.json"', page)
            self.assertIn("Detailed evidence is retained", page)
            self.assertIn("'inputs': 250", html.unescape(page))

    def test_failed_stream_does_not_replace_previous_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "index.html"
            output.write_text("previous verified index", encoding="utf-8")
            plan = {"tasks": [{"id": "sum", "sheet": "Sales", "target": "C3"}]}
            outcome = {"results": {"sum": {"evidence": {"table_id": "file"}}}, "issues": []}
            with self.assertRaises(ValueError):
                Application._write_evidence_index(output, "ledger.json", plan, outcome, [],
                    {"files": [{"table_ids": ["file"], "snapshot_path": "relative.xlsx"}]})
            self.assertEqual(output.read_text(encoding="utf-8"), "previous verified index")
