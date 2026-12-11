"""Exercise ALIA through the actual isolated ML worker, never a fake provider."""
from __future__ import annotations

import os
import tempfile
import unittest

from getittaxed.intelligence.runtime import LocalExecutor
from getittaxed.intelligence.registry import AlgorithmRegistry
from getittaxed.intelligence.selftest import self_test


class AdvancedWorkerIntegration(unittest.TestCase):
    def test_new_statistical_methods_execute_in_the_real_worker(self):
        registry = AlgorithmRegistry()
        executor = LocalExecutor()
        self.addCleanup(executor.close)
        population = [{"x": {"signal": index % 2, "previous_action": "navigate_audit", "page": "audit"},
                       "y": index % 2, "group": str(index // 4)} for index in range(24)]
        for identity in ("few_shot_prototypes", "markov_workflow", "task_similarity_portfolio", "bayesian_bootstrap_ensemble"):
            with self.subTest(algorithm=identity):
                adapter = registry.get(identity)
                state = executor.execute(adapter, "fit", population, config={"resource_adaptation": False}, timeout_ms=5000)
                output = executor.execute(adapter, "run", {"items": [{"features": row["x"]} for row in population[:2]]},
                                          state=state, config={"resource_adaptation": False}, timeout_ms=5000)
                self.assertEqual(output["status"], "ok")
                self.assertEqual(len(output["scores"]), 2)
        profile = executor.execute(registry.get("matrix_profile"), "run", {"values": [0., 1., 0., -1.] * 10},
                                   config={"resource_adaptation": False}, timeout_ms=5000)
        self.assertEqual(profile["status"], "ok")
        robust = executor.execute(registry.get("robust_pca"), "run", {"items": [
            {"features": {"x": i % 5, "y": i % 5 + (20 if i == 29 else 0)}} for i in range(30)]},
            config={"resource_adaptation": False}, timeout_ms=5000)
        self.assertTrue(robust["details"]["converged"])
        self.assertTrue(executor.process.is_alive())
        self.assertNotEqual(executor.process.pid, os.getpid())

    def test_installed_runtime_selftest_proves_shared_intelligence_in_all_modes(self):
        output = self_test()
        self.assertTrue(output["ok"])
        self.assertEqual(set(output["shared_mode_intelligence"]), {"deterministic", "hybrid", "agentic"})
        self.assertEqual(set(output["advanced_methods_exercised"]), {"matrix_profile", "markov_workflow"})
        self.assertGreaterEqual(output["available_algorithms"], 51)


if __name__ == "__main__":
    unittest.main()
