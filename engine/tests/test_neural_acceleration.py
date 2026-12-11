"""Bounded local accelerator admission; fake GPUs never claim native acceptance."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence import acceleration
from getittaxed.intelligence.algorithms import optional
from getittaxed.intelligence.contracts import Algorithm, AlgorithmSpec
from getittaxed.intelligence.registry import AlgorithmRegistry
from getittaxed.intelligence.runtime import LocalExecutor
from getittaxed.intelligence.store import DEFAULTS, validate_config

MIB = 1024**2
HEALTHY = {"available_bytes": 8 * 1024**3, "worker_memory_budget_bytes": 1024 * MIB,
           "on_ac": True, "battery_present": False, "battery_percent": None, "cpu_percent": 20}


class TensorFixture:
    def __init__(self, value):
        self.value = value

    def __matmul__(self, other):
        return TensorFixture([[sum(a * b for a, b in zip(row, column))
                               for column in zip(*other.value)] for row in self.value])

    def cpu(self):
        return self

    def tolist(self):
        return self.value


class TorchFixture:
    """Only the tested native API contract; no real GPU is represented."""
    float32 = "float32"

    def __init__(self, devices=((4 * 1024**3, 8 * 1024**3),)):
        self.devices = list(devices)
        self.fractions, self.verified, self.cleared = [], [], 0
        self.peak = 32 * MIB
        self.version = SimpleNamespace(hip=None)
        self.cuda = SimpleNamespace(is_available=lambda: bool(self.devices),
            device_count=lambda: len(self.devices), mem_get_info=lambda index: self.devices[index],
            set_per_process_memory_fraction=lambda fraction, index: self.fractions.append((fraction, index)),
            reset_peak_memory_stats=lambda index: None, max_memory_allocated=lambda index: self.peak,
            memory_allocated=lambda index: 0, synchronize=self.verified.append,
            device=lambda index: nullcontext(), empty_cache=self.clear)

    def clear(self):
        self.cleared += 1

    def ones(self, shape, *, device, dtype):
        if shape != (2, 2):
            raise AssertionError("Unexpected accelerator probe allocation")
        return TensorFixture([[1., 1.], [1., 1.]])

    def set_num_threads(self, count):
        pass

    def no_grad(self):
        return nullcontext()

    def softmax(self, logits, dim):
        # Adapter contract fixture already supplies probabilities. This is
        # not a neural-model quality or native numerical benchmark.
        return logits


class ArrayFixture:
    """Minimal device-carrying tensor contract for real adapter control flow."""
    def __init__(self, value, device="cpu"):
        self.value, self.device = value, device

    @property
    def shape(self):
        return (len(self.value),) + (ArrayFixture(self.value[0]).shape if self.value and isinstance(self.value[0], list) else ())

    def __getitem__(self, index):
        item = self.value[index]
        return ArrayFixture(item, self.device) if isinstance(item, list) else item

    def __iter__(self):
        return (self[index] for index in range(len(self.value)))

    def __mul__(self, other):
        return ArrayFixture([left * right for left, right in zip(self.value, other.value)], self.device)

    def sum(self):
        return sum(self.value)

    def max(self, dim):
        if self.value and isinstance(self.value[0], list):
            pairs = [ArrayFixture(row, self.device).max(dim) for row in self.value]
            return ArrayFixture([pair[0] for pair in pairs]), ArrayFixture([pair[1] for pair in pairs])
        maximum = max(self.value)
        return maximum, self.value.index(maximum)

    def to(self, device):
        return ArrayFixture(self.value, device)

    def cpu(self):
        return self.to("cpu")

    def tolist(self):
        return self.value


class CpuFallbackProbe(Algorithm):
    spec = AlgorithmSpec("cpu_acceleration_probe", "semantic", ("semantic_similarity",))

    def run(self, payload, *, state=None, config=None):
        selected = acceleration.select_accelerator(None, config or {}, weight_bytes=0,
                                                   item_count=4, max_tokens=8)
        return {"scores": [sum(row) for row in payload["values"]], "details": {"acceleration": selected}}


class AcceleratorAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.config = {**DEFAULTS, "neural_acceleration": True}

    def select(self, torch=None, observation=None, **changes):
        with patch.object(acceleration, "resource_observation", return_value=HEALTHY if observation is None else observation):
            return acceleration.select_accelerator(torch or TorchFixture(), {**self.config, **changes},
                weight_bytes=16 * MIB, item_count=8, max_tokens=128)

    def test_available_device_requires_native_operation_and_individual_memory_budget(self):
        torch = TorchFixture(((100 * MIB, 8 * 1024**3), (3 * 1024**3, 4 * 1024**3)))
        selected = self.select(torch)
        self.assertEqual("cuda:1", selected["device"])
        self.assertTrue(selected["native_operation_verified"])
        self.assertEqual([1], torch.verified)
        self.assertEqual(1, len(torch.fractions))
        self.assertLessEqual(selected["allocator_budget_bytes"], self.config["max_vram_mb"] * MIB)
        self.assertEqual(selected["allocator_budget_bytes"] / (4 * 1024**3), torch.fractions[0][0])
        self.assertFalse(selected["financial_authority"])
        measured = acceleration.verify_execution(torch, selected)
        self.assertTrue(measured["inference_verified"])
        self.assertEqual(32 * MIB, measured["peak_allocated_bytes"])

    def test_cpu_policy_and_small_workload_do_not_probe_native_gpu(self):
        exploding = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: (_ for _ in ()).throw(AssertionError("GPU probe forbidden"))))
        self.assertEqual("policy_cpu", self.select(exploding, neural_acceleration=False)["reason"])
        self.assertEqual("below_workload_threshold", self.select(exploding, gpu_min_batch_items=9)["reason"])

    def test_missing_unknown_or_low_resources_keep_cpu_route(self):
        cases = [("cpu_pressure", {**HEALTHY, "cpu_percent": 100}),
                 ("cpu_observation_unavailable", {**HEALTHY, "cpu_percent": None}),
                 ("memory_headroom", {**HEALTHY, "available_bytes": 0}),
                 ("memory_observation_unavailable", {**HEALTHY, "available_bytes": None}),
                 ("battery_reserve", {**HEALTHY, "on_ac": False, "battery_present": True, "battery_percent": 5}),
                 ("power_observation_unavailable", {**HEALTHY, "on_ac": None, "battery_present": None, "battery_percent": None})]
        for reason, observed in cases:
            with self.subTest(reason=reason):
                selected = self.select(observation=observed)
                self.assertEqual("cpu", selected["device"])
                self.assertEqual(reason, selected["reason"])
        self.assertEqual("compatible_accelerator_unavailable", self.select(TorchFixture(()))["reason"])
        self.assertEqual("vram_headroom", self.select(TorchFixture(((64 * MIB, 128 * MIB),)))["reason"])

    def test_bad_native_result_and_driver_error_cannot_establish_acceleration(self):
        broken = TorchFixture()
        broken.ones = lambda *args, **kwargs: TensorFixture([[0., 0.], [0., 0.]])
        self.assertEqual("native_operation_failed", self.select(broken)["reason"])
        unavailable = TorchFixture()
        unavailable.cuda.mem_get_info = lambda index: (_ for _ in ()).throw(RuntimeError("CUDA error: unavailable"))
        self.assertEqual("accelerator_probe_failed", self.select(unavailable)["reason"])

    def test_post_inference_memory_pressure_invalidates_result(self):
        torch = TorchFixture()
        selected = self.select(torch)
        torch.peak = selected["allocator_budget_bytes"] + 1
        with self.assertRaises(acceleration.AcceleratorResourceError):
            acceleration.verify_execution(torch, selected)
        torch.peak = 1
        torch.devices[0] = (0, 8 * 1024**3)
        with self.assertRaises(acceleration.AcceleratorResourceError):
            acceleration.verify_execution(torch, selected)

    def test_only_device_failures_are_eligible_for_cpu_retry(self):
        self.assertTrue(acceleration.recoverable_device_error(RuntimeError("CUDA error: device lost")))
        self.assertTrue(acceleration.recoverable_device_error(acceleration.AcceleratorResourceError("reserve")))
        for error in (ValueError("asset integrity failed"), OSError("missing model"),
                      RuntimeError("checkpoint tensor dimensions do not match")):
            self.assertFalse(acceleration.recoverable_device_error(error))

    def test_actual_spawned_cpu_fallback_runs_without_optional_runtime(self):
        executor = LocalExecutor()
        self.addCleanup(executor.close)
        result = executor.execute(CpuFallbackProbe(), "run", {"values": [[1, 2, 3], [4, 5]]},
            config={**self.config, "_dependency_paths": []}, timeout_ms=3000)
        self.assertEqual([6, 9], result["scores"])
        self.assertEqual("cpu", result["details"]["acceleration"]["device"])
        self.assertEqual("runtime_unavailable", result["details"]["acceleration"]["reason"])


class AcceleratorContractTests(unittest.TestCase):
    def test_adapter_routes_selected_device_and_retries_only_device_failures_on_cpu(self):
        adapter = optional.NeuralText("sentence_transformer")
        torch = TorchFixture()
        selected = {"device": "cuda:0", "status": "admitted", "native_operation_verified": True,
                    "inference_verified": False, "financial_authority": False}
        for error in (None, RuntimeError("CUDA error: device lost"), ValueError("bad model integrity")):
            attempted = []
            def infer(root, trust, config, texts, pairs, query, device):
                attempted.append(device)
                if error is not None and device != "cpu":
                    raise error
                return {"status": "ok", "scores": [.7], "details": {"asset_trust": trust}}
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as temporary, \
                    patch.object(adapter, "require"), \
                    patch.object(optional, "local_asset", return_value=(Path(temporary), "content_hashes_verified")), \
                    patch.object(adapter, "_run_on_device", side_effect=infer, create=True), \
                    patch.dict("sys.modules", {"torch": torch}), \
                    patch.object(acceleration, "select_accelerator", return_value=selected), \
                    patch.object(acceleration, "verify_execution", side_effect=lambda module, value: {**value, "inference_verified": True}):
                if isinstance(error, ValueError):
                    with self.assertRaisesRegex(ValueError, "bad model integrity"):
                        adapter.run({"query": "stock", "items": [{"text": "stock evidence"}]})
                    self.assertEqual(["cuda:0"], attempted)
                else:
                    output = adapter.run({"query": "stock", "items": [{"text": "stock evidence"}]})
                    self.assertEqual(["cuda:0"] if error is None else ["cuda:0", "cpu"], attempted)
                    self.assertEqual("cuda:0" if error is None else "cpu", output["details"]["acceleration"]["device"])

    def test_sentence_and_cross_encoder_constructors_use_the_admitted_device(self):
        for mode in ("sentence_transformer", "cross_encoder"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                observed = {}
                def constructor(root, **kwargs):
                    observed.update(kwargs)
                    return SimpleNamespace(tokenizer=lambda texts, *args, **kwargs: {"input_ids": [[1, 2]] * len(texts)},
                        encode=lambda texts, **kwargs: observed.update(encode=kwargs) or [ArrayFixture([1., 0.])] * len(texts),
                        predict=lambda pairs, **kwargs: observed.update(predict=kwargs) or ArrayFixture([.75] * len(pairs)))
                modules = {"torch": TorchFixture(), "sentence_transformers": SimpleNamespace(
                    SentenceTransformer=constructor, CrossEncoder=constructor)}
                adapter = optional.NeuralText(mode)
                with patch.object(adapter, "require"), patch.object(optional, "local_asset", return_value=(Path(temporary), "locally_provided_unpinned")), \
                        patch.dict("sys.modules", modules), patch.object(acceleration, "resource_observation", return_value=HEALTHY):
                    output = adapter.run({"query": "Evidence", "items": [{"text": "Source " + str(i)} for i in range(5)]},
                        config={**DEFAULTS, "max_tokens": 8})
                self.assertEqual("cuda:0", observed["device"])
                self.assertTrue(observed["local_files_only"])
                self.assertFalse(observed["trust_remote_code"])
                operation = observed["encode" if mode == "sentence_transformer" else "predict"]
                self.assertLessEqual(operation["batch_size"], 32)
                if mode == "sentence_transformer":
                    self.assertEqual("cuda:0", operation["device"])
                self.assertEqual(5, len(output["scores"]))
                self.assertTrue(output["details"]["acceleration"]["inference_verified"])

    def test_classifier_model_and_inputs_use_the_device_with_bounded_gpu_batches(self):
        for mode in ("sequence_classifier", "named_entity_recognition"):
            for enabled in (True, False):
                with self.subTest(mode=mode, enabled=enabled), tempfile.TemporaryDirectory() as temporary:
                    observed = {"batches": [], "model_device": "cpu", "load": []}
                    device = "cuda:0" if enabled else "cpu"
                    class Classifier:
                        config = SimpleNamespace(max_position_embeddings=8, id2label={0: "O", 1: "EVIDENCE"})
                        def to(self, selected):
                            observed["model_device"] = selected
                            return self
                        def eval(self):
                            pass
                        def __call__(self, **encoded):
                            if any(tensor.device != device for tensor in encoded.values()):
                                raise AssertionError("Input tensors did not reach the selected device")
                            count = encoded["input_ids"].shape[0]
                            observed["batches"].append(count)
                            row = [[.25, .75], [.25, .75]] if mode == "named_entity_recognition" else [.25, .75]
                            return SimpleNamespace(logits=ArrayFixture([row] * count, device))
                    class Tokenizer:
                        model_max_length, all_special_ids = 8, []
                        def __call__(self, texts, **kwargs):
                            return {"input_ids": ArrayFixture([[1, 2]] * len(texts)),
                                    "attention_mask": ArrayFixture([[1, 1]] * len(texts))}
                        def convert_ids_to_tokens(self, token):
                            return "token" + str(token)
                    def load(root, **kwargs):
                        observed["load"].append(kwargs)
                        return Classifier()
                    classifier = SimpleNamespace(from_pretrained=load)
                    modules = {"torch": TorchFixture(), "transformers": SimpleNamespace(
                        AutoModelForSequenceClassification=classifier, AutoModelForTokenClassification=classifier,
                        AutoTokenizer=SimpleNamespace(from_pretrained=lambda *args, **kwargs: Tokenizer()))}
                    adapter = optional.NeuralText(mode)
                    with patch.object(adapter, "require"), patch.object(optional, "local_asset", return_value=(Path(temporary), "locally_provided_unpinned")), \
                            patch.dict("sys.modules", modules), patch.object(acceleration, "resource_observation", return_value=HEALTHY):
                        output = adapter.run({"items": [{"text": "Source " + str(i)} for i in range(35)]},
                            config={**DEFAULTS, "neural_acceleration": enabled, "max_tokens": 8})
                    self.assertEqual(device, observed["model_device"])
                    self.assertEqual([32, 3] if enabled else [35], observed["batches"])
                    self.assertTrue(all(settings["local_files_only"] and settings["use_safetensors"] and not settings["trust_remote_code"]
                                        for settings in observed["load"]))
                    self.assertEqual([.75] * 35, output["scores"])
                    self.assertEqual(35, len(output["labels"]))
                    self.assertEqual(enabled, output["details"]["acceleration"]["inference_verified"])

    def test_abstention_does_not_claim_verified_neural_inference(self):
        adapter = optional.NeuralText("sentence_transformer")
        decision = {"device": "cuda:0", "inference_verified": False}
        with tempfile.TemporaryDirectory() as temporary, patch.object(adapter, "require"), \
                patch.object(optional, "local_asset", return_value=(Path(temporary), "locally_provided_unpinned")), \
                patch.dict("sys.modules", {"torch": TorchFixture()}), \
                patch.object(acceleration, "select_accelerator", return_value=decision), \
                patch.object(acceleration, "verify_execution") as verify, \
                patch.object(adapter, "_run_on_device", return_value={"status": "insufficient_data", "scores": []}):
            output = adapter.run({"items": [{"text": "Source"}]})
        verify.assert_not_called()
        self.assertFalse(output["details"]["acceleration"]["inference_verified"])

    def test_saved_settings_validate_resource_choices_and_reject_algorithm_override(self):
        config = validate_config({"neural_acceleration": True, "max_vram_mb": 1536,
                                  "vram_reserve_mb": 384, "gpu_min_batch_items": 2})
        self.assertEqual(1536, config["max_vram_mb"])
        for updates in ({"neural_acceleration": "yes"}, {"max_vram_mb": 0},
                        {"vram_reserve_mb": -1}, {"gpu_min_batch_items": 0},
                        {"algorithm_parameters": {"sentence_transformer": {"max_vram_mb": 9999}}}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                validate_config(updates)

    def test_saved_resource_authority_overrides_model_and_strategy_settings(self):
        registry = AlgorithmRegistry()
        attempts = {"max_memory_mb": 65536, "memory_reserve_mb": 0, "resource_adaptation": False,
                    "background_max_cpu_percent": 100, "background_min_battery_percent": 0,
                    "neural_acceleration": True, "max_vram_mb": 65536, "vram_reserve_mb": 0}
        config = {**DEFAULTS, "neural_acceleration": False,
                  "algorithm_parameters": {"sentence_transformer": attempts}}
        for parameters in (registry.parameters("sentence_transformer", config),
                           registry.execution_parameters("sentence_transformer", config, attempts)):
            for key in attempts:
                self.assertEqual(config[key], parameters[key], key)

    def test_legacy_parameters_and_deterministic_pin_keep_cpu_without_mutating_saved_settings(self):
        registry = AlgorithmRegistry()
        legacy = copy.deepcopy(DEFAULTS)
        for key in acceleration.POLICY_DEFAULTS:
            legacy.pop(key, None)
        params = registry.execution_parameters("sentence_transformer", legacy,
            {"neural_acceleration": True, "max_vram_mb": 65536})
        self.assertFalse(params["neural_acceleration"])
        with tempfile.TemporaryDirectory() as temporary:
            service = IntelligenceService(temporary)
            self.addCleanup(service.close)
            service.store.configure({"neural_acceleration": True})
            run = Path(temporary) / "runs" / ("a" * 32)
            run.mkdir(parents=True)
            (run / "run.json").write_text(json.dumps({"intelligence_contract": 1,
                "intelligence_config": service.config(), "execution_mode": "deterministic", "execution_mode_contract": 1}))
            pinned = service.pin(run.name)
            self.assertFalse(pinned["config"]["neural_acceleration"])
            self.assertTrue(service.config()["neural_acceleration"])

    def test_cached_weights_cannot_cross_device_boundary(self):
        optional._NEURAL_MODEL_CACHE.clear()
        self.addCleanup(optional._NEURAL_MODEL_CACHE.clear)
        torch = SimpleNamespace(set_num_threads=lambda count: None)
        config = {"local_asset": {"sha256": "a" * 64, "files": {"model.safetensors": "b" * 64}}}
        with tempfile.TemporaryDirectory() as temporary, patch.dict("sys.modules", {"torch": torch}):
            first, _ = optional.retained_neural_model("sentence_transformer", Path(temporary), "content_hashes_verified", config, object, device="cpu")
            second, _ = optional.retained_neural_model("sentence_transformer", Path(temporary), "content_hashes_verified", config, object, device="cuda:0")
            third, _ = optional.retained_neural_model("sentence_transformer", Path(temporary), "content_hashes_verified", config, object, device="cuda:0")
        self.assertIsNot(first, second)
        self.assertIs(second, third)


if __name__ == "__main__":
    unittest.main()
