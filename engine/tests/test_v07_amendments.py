import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.workspace_catalog import _SECTIONS

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import verify_v07_requirements as verifier


class AmendmentTests(unittest.TestCase):
    def test_exact_additions_and_runtime_catalog(self):
        data = verifier.load(verifier.ADDITIONS)
        rows = verifier.verify_additions(data)
        self.assertEqual(len(rows), 135)
        self.assertEqual(data["settings_categories"], [title for title, _, _ in _SECTIONS][:50])
        self.assertEqual(len(data["settings_categories"]), 50)
        self.assertFalse(any(verifier.assess(r, {})["status"] == verifier.PASS for r in rows))
        for mutate in (lambda d: d["requirements"].pop(), lambda d: d["settings_categories"].reverse(),
                       lambda d: d["requirements"][0].update(requirement="Weaker wording"),
                       lambda d: d["requirements"][-1].update(coverage="direct")):
            edited = copy.deepcopy(data)
            mutate(edited)
            with self.assertRaises(ValueError):
                verifier.verify_additions(edited)

    def test_passing_master_alone_cannot_authorize_release(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as output:
            report = {"master_complete": True, "amendments_complete": False, "tests_run": 1,
                      "summary": {}, "amendment_summary": {}, "nonpassing_tests": {}}
            with patch.object(verifier, "reconcile", return_value=report), patch.object(
                    sys, "argv", ["verify", "--inventory-only", "--require-complete", "--output", output + "/status.json"]):
                self.assertEqual(verifier.main(), 2)
