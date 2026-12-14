import copy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from verify_v07_requirements import (FAIL, GAP, PARTIAL, PASS, UNTESTED, WAIT, REGISTER, assess,
                                     bind_suite, load, verify_register)


class ExpandedAcceptance(unittest.TestCase):
    def test_exact_crosswalk_retains_all_prior_gates(self):
        register = load(REGISTER)
        rows, prior = verify_register(register)
        self.assertEqual((len(rows), len(prior)), (540, 145))
        self.assertFalse(any(assess(r, {})["status"] == PASS for r in rows))
        for mutate in (lambda r: r["requirements"].pop(), lambda r: r["prior_links"].pop("ALIA-01"),
                       lambda r: r["requirements"][0].update(requirement="Weaker wording"),
                       lambda r: r["requirements"][0].update(coverage="direct"),
                       lambda r: r["requirements"][0].update(test_refs=[])):
            bad = copy.deepcopy(register)
            mutate(bad)
            with self.assertRaises(ValueError):
                verify_register(bad)

    def test_pass_requires_all_scoped_tests_and_never_promotes_a_gap(self):
        row = dict(id="synthetic", requirement="observed contract", test_refs=["a", "b"], coverage="direct")
        for scope, results, expected in (
                ("direct", {}, UNTESTED), ("direct", {"a": "passed"}, PARTIAL),
                ("direct", {"a": "passed", "b": "skipped"}, PARTIAL),
                ("direct", {"a": "passed", "b": "error"}, FAIL),
                ("direct", {"a": "passed", "b": "passed"}, PASS),
                ("external", {"a": "passed", "b": "passed"}, WAIT),
                ("gap", {"a": "passed", "b": "passed"}, GAP),
                ("partial", {"a": "passed", "b": "passed"}, PARTIAL)):
            self.assertEqual(expected, assess(dict(row, coverage=scope), results)["status"])

    def test_stale_repeated_omitted_and_skipped_tests_cannot_be_substituted(self):
        source = {"git_head": "a" * 40, "files_sha256": {"fixture": "b" * 64}}
        receipt = {"schema_version": 1, "suite": "complete_engine_discovery", "status": "passed",
                   "records_complete": True, "source_unchanged": True, "tests_run": 2, "skipped": 1,
                   "source": source, "tests": [{"id": "a", "status": "passed"}, {"id": "b", "status": "skipped"}]}
        self.assertEqual("skipped", bind_suite(receipt, source, {"a", "b"})["b"])
        for mutate in (lambda r: r.update(source_unchanged=False),
                       lambda r: r["source"].update(git_head="c" * 40),
                       lambda r: r["source"]["files_sha256"].clear(),
                       lambda r: r["tests"][1].update(id="a"),
                       lambda r: r["tests"][1].update(id="unrelated"),
                       lambda r: r["tests"][1].update(status="passed"),
                       lambda r: r["tests"].pop()):
            bad = copy.deepcopy(receipt)
            mutate(bad)
            with self.assertRaises(ValueError):
                bind_suite(bad, source, {"a", "b"})
