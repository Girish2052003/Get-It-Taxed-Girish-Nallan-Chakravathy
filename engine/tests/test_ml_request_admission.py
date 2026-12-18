"""One final admission per request, including changes after tentative discovery."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from engine.tests.test_ml_library_packs import archive
from getittaxed.intelligence.algorithms.optional import OptionalAlgorithm
from getittaxed.intelligence.contracts import Algorithm, AlgorithmSpec
from getittaxed.intelligence.service import IntelligenceService


class AdmissionProbe(OptionalAlgorithm):
    requires = ("request_admission_probe",)
    spec = AlgorithmSpec("admission_probe", "retrieval", ("retrieval_ranking",), backend="optional", complexity=0.)

    def run(self, payload, *, state=None, config=None):
        self.require(config)
        from request_admission_probe import rank
        return {"scores": rank(payload["items"])}


class BuiltinProbe(Algorithm):
    spec = AlgorithmSpec("admission_builtin", "retrieval", ("retrieval_ranking",), complexity=0.)

    def run(self, payload, *, state=None, config=None):
        return {"scores": [float(item["features"]["value"]) for item in payload["items"]]}


class RequestAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.service = IntelligenceService(self.root / "data")
        self.addCleanup(self.service.close)
        self.service.registry.register(AdmissionProbe())
        self.service.registry.register(BuiltinProbe())
        self.archive = self.root / "probe.gitml"
        archive(self.archive, {"request_admission_probe/__init__.py":
            b"def rank(items):\n    return [float(item['features']['value']) for item in items]\n"})
        self.receipt = self.service.library_packs.import_pack(self.archive)
        self.payload_root = Path(self.receipt["site_packages"])
        self.payload = {"query": "synthetic probe", "items": [
            {"id": "first", "features": {"value": 1}}, {"id": "second", "features": {"value": 2}}]}
        self.select("admission_probe")

    def select(self, identity):
        self.service.store.configure({"auto_learn": False, "selection_mode": "single", "max_algorithms": 1,
            "max_runtime_ms": 1200, "disabled_algorithms": [key for key in self.service.registry._algorithms if key != identity]})

    def request(self):
        return self.service.request("retrieval_ranking", self.payload, company="synthetic admission")

    def test_warm_request_scans_complete_population_once_and_never_imports_in_parent(self):
        first = self.request()
        self.assertEqual("executed", first["status"], first)
        packs = self.service.library_packs
        with patch.object(packs, "_population", wraps=packs._population) as population:
            result = self.request()
        self.assertEqual("executed", result["status"], result)
        self.assertEqual(["admission_probe"], result["algorithms"])
        self.assertEqual("second", result["ranking"][0])
        self.assertEqual(1, population.call_count)
        self.assertNotIn("request_admission_probe", sys.modules)
        self.assertNotIn(str(self.payload_root), sys.path)

    def test_changed_content_after_selection_is_rejected_before_an_existing_worker_can_use_it(self):
        self.assertEqual("executed", self.request()["status"])
        module = self.payload_root / "request_admission_probe/__init__.py"
        original = self.service.registry.catalogue

        def mutate_after_selection(*args, **kwargs):
            descriptors = original(*args, **kwargs)
            old = module.stat()
            replacement = module.with_suffix(".replacement")
            replacement.write_bytes(module.read_bytes().replace(b"value", b"other"))
            os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
            replacement.replace(module)
            return descriptors

        with patch.object(self.service.registry, "catalogue", side_effect=mutate_after_selection):
            result = self.request()
        self.assertEqual("fallback", result["status"], result)
        self.assertEqual([], self.service.library_packs.paths())
        self.assertEqual((), self.service.executor.runtime_roots)
        self.assertNotIn("request_admission_probe", sys.modules)

    def test_added_file_after_selection_is_rejected_and_public_catalogue_stays_strict(self):
        original = self.service.registry.catalogue

        def add_after_selection(*args, **kwargs):
            descriptors = original(*args, **kwargs)
            (self.payload_root / "unexpected.py").write_text("raise AssertionError('must never import')\n")
            return descriptors

        with patch.object(self.service.registry, "catalogue", side_effect=add_after_selection):
            result = self.request()
        self.assertEqual("fallback", result["status"], result)
        self.assertIn(str(self.payload_root), self.service.library_packs.candidate_paths())
        catalogue = original(self.service.config(), "retrieval_ranking")
        self.assertFalse(next(row for row in catalogue if row["id"] == "admission_probe")["available"])
        self.assertEqual("invalid", self.service.library_packs.status()["packs"][0]["state"])

    def test_invalid_unrelated_candidate_cannot_block_builtin_or_enter_worker(self):
        (self.payload_root / "unexpected.py").write_text("raise AssertionError('must never import')\n")
        self.select("admission_builtin")
        result = self.request()
        self.assertEqual("executed", result["status"], result)
        self.assertEqual(["admission_builtin"], result["algorithms"])
        self.assertEqual((), self.service.executor.runtime_roots)

    def test_incomplete_candidates_cannot_poison_discovery_or_builtin_execution(self):
        packs = self.service.library_packs
        (packs.root / ("a" * 64)).mkdir()
        (packs.root / ("b" * 64)).write_text("not a directory")
        self.assertEqual([str(self.payload_root)], packs.candidate_paths())
        self.select("admission_builtin")
        result = self.request()
        self.assertEqual("executed", result["status"], result)
        self.assertEqual(["admission_builtin"], result["algorithms"])
        self.assertEqual((str(self.payload_root),), self.service.executor.runtime_roots)

    def test_forged_json_flags_and_retained_model_roots_cannot_rebind(self):
        config = {**self.service.config(), "_dependency_paths": [str(self.root / "unreviewed")],
                  "resolve_current_dependencies": True, "_resolve_current_dependencies": True}
        with patch.object(self.service.executor, "_start") as start:
            with self.assertRaisesRegex(ValueError, "no longer admitted"):
                self.service.executor.execute(AdmissionProbe(), "run", self.payload, config=config)
            start.assert_not_called()
        model = {"id": "retained-probe", "parameters": config, "state": {}}
        with patch.object(self.service.orchestrator, "_models", return_value={"admission_probe": model}):
            result = self.request()
        self.assertEqual("fallback", result["status"], result)
        self.assertTrue(any("no longer admitted" in error["reason"] for error in result["errors"]), result)
        self.assertIsNone(self.service.executor.process)
        self.assertEqual([str(self.root / "unreviewed")], config["_dependency_paths"])

    def test_empty_retained_parameters_are_distinct_from_an_untrained_request(self):
        self.select("admission_builtin")
        registry = self.service.registry
        with patch.object(registry, "dependency_paths", side_effect=AssertionError("retained parameters rebound")):
            retained = registry.execution_parameters("admission_builtin", self.service.config(), {})
        self.assertNotIn("_dependency_paths", retained)
        empty_model = {"id": "retained-empty", "parameters": {}, "state": {}}
        # Exercise admission with real workers at both roots. Keep cold Windows
        # process creation outside the request clock for this routing test.
        # test_intelligence_deadlines checks the separate cold-start deadline.
        self.service.executor._start(())
        with patch.object(self.service.orchestrator, "_models", return_value={"admission_builtin": empty_model}), \
                patch.object(self.service.executor, "execute", wraps=self.service.executor.execute) as execute:
            result = self.request()
        self.assertEqual("executed", result["status"], result)
        self.assertNotIn("resolve_current_dependencies", execute.call_args.kwargs)
        self.assertEqual({}, empty_model["parameters"])
        self.assertEqual((), self.service.executor.runtime_roots)
        self.service.executor._start(self.service.library_packs.paths())
        with patch.object(self.service.executor, "execute", wraps=self.service.executor.execute) as execute:
            result = self.request()
        self.assertEqual("executed", result["status"], result)
        self.assertIs(True, execute.call_args.kwargs["resolve_current_dependencies"])
        self.assertEqual((str(self.payload_root),), self.service.executor.runtime_roots)


if __name__ == "__main__":
    unittest.main()
