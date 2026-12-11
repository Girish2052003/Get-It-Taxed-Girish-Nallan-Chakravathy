"""Residency/budget contracts, using no neural weights or optional libraries."""
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from getittaxed.intelligence.algorithms import optional
from getittaxed.intelligence.runtime import ColdAssetUnavailable, LocalExecutor


class NeuralWorkerCache(unittest.TestCase):
    def test_one_model_cache_uses_content_and_path_pins_without_input_or_output_retention(self):
        optional._NEURAL_MODEL_CACHE.clear()
        self.addCleanup(optional._NEURAL_MODEL_CACHE.clear)
        loaded, threads = [], []
        def load():
            value = object()
            loaded.append(value)
            return value
        config = {"local_asset": {"sha256": "a" * 64, "files": {"model.safetensors": "b" * 64}}}
        with tempfile.TemporaryDirectory() as temporary, patch.dict("sys.modules", {"torch": SimpleNamespace(set_num_threads=threads.append)}):
            root = Path(temporary)
            first, retained = optional.retained_neural_model("sentence_transformer", root, "content_hashes_verified", config, load)
            second, _ = optional.retained_neural_model("sentence_transformer", root, "content_hashes_verified", config, load)
            self.assertTrue(retained)
            self.assertIs(first, second)
            self.assertEqual(1, len(loaded))
            changed = copy.deepcopy(config)
            changed["local_asset"]["sha256"] = "c" * 64
            third, _ = optional.retained_neural_model("sentence_transformer", root, "content_hashes_verified", changed, load)
            self.assertIsNot(first, third)
            self.assertEqual({"key", "model"}, set(optional._NEURAL_MODEL_CACHE))
            self.assertEqual(2, len(loaded))
            fourth, _ = optional.retained_neural_model("sentence_transformer", root, "locally_provided_unpinned", {}, load)
            fifth, _ = optional.retained_neural_model("sentence_transformer", root, "locally_provided_unpinned", {}, load)
            self.assertIsNot(fourth, fifth)
            self.assertFalse(optional._NEURAL_MODEL_CACHE)
            self.assertTrue(all(value == 1 for value in threads))

    def test_measured_cold_asset_defers_before_worker_start_and_pin_change_cannot_claim_residency(self):
        with tempfile.TemporaryDirectory() as temporary:
            adapter = SimpleNamespace(spec=SimpleNamespace(id="sentence_transformer"), needs_asset=True)
            config = {"_dependency_paths": [], "max_runtime_ms": 1200, "local_asset": {
                "path": temporary, "sha256": "a" * 64, "files": {"model.safetensors": "b" * 64},
                "functional_evaluation": {"passed": True, "cold_start_ms": 7000}}}
            executor = LocalExecutor()
            self.addCleanup(executor.close)
            with patch.object(executor, "_start") as start:
                with self.assertRaisesRegex(ColdAssetUnavailable, "unchanged 1200 ms"):
                    executor.execute(adapter, "run", {"items": []}, config=config, timeout_ms=1200)
                start.assert_not_called()
            self.assertIsNone(executor.process)
            self.assertEqual("cold_budget_unavailable", executor.asset_readiness(adapter, config)["state"])
            process = SimpleNamespace(is_alive=lambda: True)
            executor.process, executor.runtime_roots = process, ()
            executor.resident_asset = executor._asset_key(adapter, config)
            try:
                self.assertEqual("warm", executor.asset_readiness(adapter, config)["state"])
                changed = copy.deepcopy(config)
                changed["local_asset"]["sha256"] = "c" * 64
                self.assertFalse(executor.asset_readiness(adapter, changed)["warm"])
            finally:
                executor.process = None
            executor.close()
            self.assertIsNone(executor.resident_asset)

    def test_removed_runtime_is_closed_before_current_asset_cold_deferral(self):
        with tempfile.TemporaryDirectory() as temporary:
            adapter = SimpleNamespace(spec=SimpleNamespace(id="sentence_transformer"), needs_asset=True)
            config = {"_dependency_paths": [], "local_asset": {"path": temporary, "sha256": "a" * 64,
                "files": {"model.safetensors": "b" * 64}, "functional_evaluation": {"cold_start_ms": 7000}}}
            executor = LocalExecutor(dependency_paths=lambda: [])
            self.addCleanup(executor.close)
            executor.runtime_roots = (str(Path(temporary) / "removed-pack"),)
            executor.resident_asset = executor._asset_key(adapter, config)
            with patch.object(executor, "close", wraps=executor.close) as close, patch.object(executor, "_start") as start:
                with self.assertRaises(ColdAssetUnavailable):
                    executor.execute_current(adapter, "run", {"items": []}, config=config, timeout_ms=1200)
                close.assert_called_once()
                start.assert_not_called()
            self.assertIsNone(executor.runtime_roots)
            self.assertIsNone(executor.resident_asset)


if __name__ == "__main__":
    unittest.main()
