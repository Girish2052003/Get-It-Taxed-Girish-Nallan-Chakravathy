"""An upgrade rehearsal must never announce an unaccepted release."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from scripts.release_readiness_090 import LIVE, TARGETS, assess, review


class ReleaseReadiness(unittest.TestCase):
    def setUp(self):
        self.source = "e" * 40
        self.matrix = dict(commit=self.source, version="0.9.0", run=12,
                           native=dict.fromkeys(TARGETS, {}),
                           installers=dict.fromkeys(("x64-native","arm64-native","arm64-compatible-x64")),
                           master_summary={"PASS (declared scope)": 530}, amendment_summary={"PASS (declared scope)":145},
                           control_coverage={t:dict(discovered=4, registered=4, route=3, desktop_only=1,
                                                    discoverable=3, checked=3) for t in TARGETS})
        self.trial = dict(commit=self.source, run=12, verified_financial_reconciliation_sha256="a"*64,
                          chatgpt_desktop={t:dict(client="ChatGPT Desktop", client_version="test",
                                                 simulated=False, evidence_sha256="b"*64,
                                                 observations=dict.fromkeys(LIVE, True)) for t in TARGETS})

    def test_incomplete_or_simulated_observations_and_unchecked_routes_hold_distribution(self):
        self.assertTrue(review(self.matrix, self.source, self.trial)["ready"])
        self.assertFalse(review(self.matrix, self.source)["ready"])
        for target in TARGETS:
            for field, value in (("simulated", True), ("client", "Protocol probe"), ("observations", {}),
                                 ("client_version", ""), ("evidence_sha256", None)):
                trial = deepcopy(self.trial)
                trial["chatgpt_desktop"][target][field] = value
                self.assertFalse(review(self.matrix, self.source, trial)["ready"])
            matrix = deepcopy(self.matrix)
            matrix["control_coverage"][target]["checked"] -= 1
            self.assertFalse(review(matrix, self.source, self.trial)["ready"])
        self.matrix["master_summary"] = {"PASS (declared scope)":529, "PARTIAL":1}
        self.assertFalse(review(self.matrix, self.source, self.trial)["ready"])
        with self.assertRaises(ValueError):
            review(self.matrix, self.source, dict(self.trial, run=13))

    def test_native_checks_require_distinct_supported_postconditions(self):
        target = "win-x64"
        self.matrix["control_coverage"][target]["checked"] -= 1
        trial = dict(native_checks=["guide.ask"], additional=["guide.ask"], combined_checked=3, pending=[])
        self.matrix["native_control"] = {target:trial}
        self.assertTrue(review(self.matrix, self.source, self.trial)["ready"])
        for change in (dict(additional=["guide.ask", "guide.ask"]), dict(pending=["guide.ask"]),
                       dict(additional=["models.test"]), dict(combined_checked=2)):
            self.matrix["native_control"][target] = {**trial, **change}
            self.assertFalse(review(self.matrix, self.source, self.trial)["ready"])

    def test_assessment_is_bound_to_draft_and_each_publication_step_is_gated(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            data = json.dumps(self.matrix).encode()
            (folder/"installed-assessment.json").write_bytes(data)
            (folder/"BUILD-RECEIPT.txt").write_text(f"Source commit: {self.source}\nInstalled assessment SHA256: {hashlib.sha256(data).hexdigest()}\n")
            self.assertFalse(assess(folder, folder/"missing.json")["ready"])
            (folder/"installed-assessment.json").write_bytes(data+b" ")
            with self.assertRaises(ValueError):
                assess(folder, folder/"missing.json")
        workflow = (Path(__file__).resolve().parents[2]/".github/workflows/publish-update.yml").read_text()
        for marker in ('gh release upload ', 'gh release edit ', 'git push --force-with-lease'):
            before = workflow.split(marker)[0]
            self.assertIn(marker, workflow)
            self.assertIn("steps.readiness.outputs.ready == 'true'", before.rsplit("- name:", 1)[-1])
