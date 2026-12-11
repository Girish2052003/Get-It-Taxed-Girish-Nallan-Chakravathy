"""Measured accelerator admission inside the already isolated local ML worker.

No optional runtime is imported here. The neural adapter supplies its admitted
PyTorch module, after library/model integrity checks. Unknown or incompatible
hardware retains CPU execution. These observations never authorize money values.
"""
from __future__ import annotations

import math
import time

MIB = 1024**2
# Missing fields in an old model or retained run must preserve its CPU backend.
POLICY_DEFAULTS = {"neural_acceleration": False, "max_vram_mb": 1024,
                   "vram_reserve_mb": 256, "gpu_min_batch_items": 4}
RESOURCE_POLICY_KEYS = ("resource_adaptation", "max_memory_mb", "memory_reserve_mb",
                        "background_max_cpu_percent", "background_min_battery_percent")


class AcceleratorResourceError(RuntimeError):
    """The selected device no longer meets its admitted resource budget."""


def resource_observation(config):
    from .background import ResourceProbe
    from .resources import resources
    # Existing OS power and RAM probes retain their explicit unknown states.
    # GPU work is foreground inference, not another background scheduler.
    global _probe
    if _probe is None:
        _probe = ResourceProbe()
    return {**resources(config), **_probe(config)}


_probe = None


def _quantity(value):
    return value if type(value) in {int, float} and math.isfinite(value) and value >= 0 else None


def cpu_decision(reason, **observations):
    return {"device": "cpu", "status": "cpu", "reason": reason,
            "native_operation_verified": False, "inference_verified": False,
            "financial_authority": False, **observations}


def select_accelerator(torch, config, *, weight_bytes, item_count, max_tokens):
    """Choose one measured device; never pool separate GPU memory capacities.

    Weight/workspace estimates are admission estimates. The native allocator
    cap, after-call reserve checks and outer process deadline remain mandatory.
    """
    if config.get("neural_acceleration", False) is not True or not config.get("resource_adaptation", True):
        return cpu_decision("policy_cpu")
    if torch is None:
        return cpu_decision("runtime_unavailable")
    if item_count < config.get("gpu_min_batch_items", POLICY_DEFAULTS["gpu_min_batch_items"]):
        return cpu_decision("below_workload_threshold", item_count=item_count)
    observed = resource_observation(config)
    available = _quantity(observed.get("available_bytes"))
    if available is None:
        return cpu_decision("memory_observation_unavailable")
    reserve = config.get("memory_reserve_mb", 256) * MIB
    host_budget = min(config.get("max_memory_mb", 1024) * MIB, max(0, available - reserve))
    if host_budget < max(64 * MIB, weight_bytes * 2):
        return cpu_decision("memory_headroom", available_bytes=int(available))
    cpu = _quantity(observed.get("cpu_percent"))
    if cpu is None:
        return cpu_decision("cpu_observation_unavailable")
    if cpu >= config.get("background_max_cpu_percent", 85):
        return cpu_decision("cpu_pressure")
    if observed.get("on_ac") is not True:
        battery = _quantity(observed.get("battery_percent"))
        if observed.get("battery_present") is not False and battery is None:
            return cpu_decision("power_observation_unavailable")
        if battery is not None and battery <= config.get("background_min_battery_percent", 20):
            return cpu_decision("battery_reserve")
    vram_reserve = config.get("vram_reserve_mb", POLICY_DEFAULTS["vram_reserve_mb"]) * MIB
    maximum = config.get("max_vram_mb", POLICY_DEFAULTS["max_vram_mb"]) * MIB
    estimate = max(64 * MIB, weight_bytes * 2 + min(item_count, 32) * max_tokens**2 * 16)
    try:
        if not torch.cuda.is_available():
            return cpu_decision("compatible_accelerator_unavailable")
        count = torch.cuda.device_count()
        if type(count) is not int or not 1 <= count <= 64:
            return cpu_decision("accelerator_population_unavailable")
        candidates = []
        for index in range(count):
            free, total = torch.cuda.mem_get_info(index)
            if type(free) is not int or type(total) is not int or not 0 <= free <= total or total <= 0:
                continue
            budget = min(maximum, max(0, free - vram_reserve))
            allocated = torch.cuda.memory_allocated(index)
            if budget >= estimate and type(allocated) is int and 0 <= allocated <= budget:
                candidates.append((budget, -index, free, total))
        if not candidates:
            return cpu_decision("vram_headroom", estimated_working_bytes=estimate)
        budget, negative_index, free, total = max(candidates)
        index, device = -negative_index, "cuda:" + str(-negative_index)
        # A tiny successful native operation establishes execution capability,
        # not model accuracy or future performance. All calls are worker-bounded.
        torch.cuda.set_per_process_memory_fraction(budget / total, index)
        started = time.monotonic()
        sample = torch.ones((2, 2), device=device, dtype=torch.float32)
        product = sample @ sample
        torch.cuda.synchronize(index)
        correct = product.cpu().tolist() == [[2., 2.], [2., 2.]]
        del product, sample
        if not correct:
            return cpu_decision("native_operation_failed")
        torch.cuda.reset_peak_memory_stats(index)
        return {"device": device, "status": "admitted", "reason": "measured_compatible_device",
                "backend": "rocm" if getattr(getattr(torch, "version", None), "hip", None) else "cuda",
                "native_operation_verified": True, "native_operation_ms": (time.monotonic() - started) * 1000,
                "inference_verified": False, "allocator_budget_bytes": int(budget),
                "free_bytes_before": free, "total_device_bytes": total, "vram_reserve_bytes": vram_reserve,
                "estimated_working_bytes": estimate, "item_count": item_count,
                "guard": "PyTorch allocator cap plus measured VRAM reserve; outer deadline and host RAM guard retained",
                "financial_authority": False}
    except (RuntimeError, OSError, AttributeError, TypeError, ValueError):
        return cpu_decision("accelerator_probe_failed")


def verify_execution(torch, decision):
    """Accept device execution only after synchronization and resource checks."""
    if decision["device"] == "cpu":
        return dict(decision)
    index = int(decision["device"].split(":")[1])
    torch.cuda.synchronize(index)
    free, total = torch.cuda.mem_get_info(index)
    peak = torch.cuda.max_memory_allocated(index)
    if (type(free) is not int or type(total) is not int or type(peak) is not int
            or total != decision["total_device_bytes"] or not 0 <= free <= total or peak < 0
            or free < decision["vram_reserve_bytes"]
            or peak > decision["allocator_budget_bytes"]):
        raise AcceleratorResourceError("The local accelerator exceeded its admitted memory budget or reserve.")
    return {**decision, "inference_verified": True, "free_bytes_after": free, "peak_allocated_bytes": peak}


def recoverable_device_error(error):
    if isinstance(error, AcceleratorResourceError):
        return True
    if not isinstance(error, RuntimeError):
        return False
    message = str(error).casefold()
    return any(marker in message for marker in ("cuda error:", "cuda out of memory", "hip error:",
                                               "hip out of memory", "cublas_status", "cudnn_status"))


def release_accelerator(torch, decision):
    """Release unused allocator blocks after model references have been dropped."""
    if decision.get("device", "cpu").startswith("cuda:"):
        try:
            with torch.cuda.device(int(decision["device"].split(":")[1])):
                torch.cuda.empty_cache()
        except (RuntimeError, OSError, AttributeError):
            # A failed device context must not prevent a bounded CPU attempt.
            pass
