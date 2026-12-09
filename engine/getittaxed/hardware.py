"""Read available resources and advise concurrency without changing user settings.

This is a conservative starting point, not a workload/model benchmark. Linux
observations include visible cgroup ancestors; Windows uses the native physical
memory and process-affinity APIs. Unobservable limits remain explicitly unknown.
"""
from __future__ import annotations

import ctypes
import copy
from datetime import datetime, timezone
import math
import os
import re
import shutil
import sys
from pathlib import Path, PurePosixPath


GIB = 1024 ** 3


def _read(path: Path) -> str | None:
    try:
        with path.open("r", encoding="utf-8", errors="strict") as stream:
            value = stream.read(1024 * 1024 + 1)
        return value if len(value) <= 1024 * 1024 else None
    except (OSError, UnicodeError):
        return None


def _integer(value, *, positive=False) -> int | None:
    try:
        number = int(value)
        return number if number >= (1 if positive else 0) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _cpu_set_count(value: str | None) -> int | None:
    """Count unioned kernel CPU ranges without constructing an enormous set."""
    if not value or not value.strip():
        return None
    ranges = []
    for token in value.strip().split(","):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", token.strip())
        if not match:
            return None
        first = int(match[1])
        last = int(match[2]) if match[2] is not None else first
        if last < first:
            return None
        ranges.append((first, last))
    count, end = 0, -1
    for first, last in sorted(ranges):
        count += max(0, last - max(first, end + 1) + 1)
        end = max(end, last)
    return count or None


def _unescape_mount(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)


def _cgroup_locations(proc: Path):
    memberships = {}
    for line in (_read(proc / "self" / "cgroup") or "").splitlines():
        fields = line.split(":", 2)
        if len(fields) == 3:
            for controller in fields[1].split(","):
                memberships[controller] = fields[2]
    locations = []
    hidden_ancestors = False
    for line in (_read(proc / "self" / "mountinfo") or "").splitlines():
        try:
            before, after = line.split(" - ", 1)
            fields, filesystem = before.split(), after.split()
            if len(fields) < 6 or len(filesystem) < 3 or filesystem[0] not in {"cgroup", "cgroup2"}:
                continue
            root = PurePosixPath(_unescape_mount(fields[3]))
            mount = Path(_unescape_mount(fields[4]))
            version = 2 if filesystem[0] == "cgroup2" else 1
            controllers = {"cpu", "memory", "cpuset"} if version == 2 else set(filesystem[2].split(",")) & {"cpu", "memory", "cpuset"}
            for controller in sorted(controllers):
                membership = memberships.get("" if version == 2 else controller)
                if membership is None:
                    continue
                group = PurePosixPath(membership)
                if not group.is_absolute() or ".." in group.parts or not root.is_absolute():
                    continue
                if group == PurePosixPath("/"):
                    relative = PurePosixPath(".")  # Root of a cgroup namespace.
                else:
                    try:
                        relative = group.relative_to(root)
                    except ValueError:
                        continue
                leaf = mount.joinpath(*relative.parts)
                locations.append((controller, version, leaf, mount))
                hidden_ancestors = hidden_ancestors or root != PurePosixPath("/")
        except (ValueError, IndexError):
            continue
    return locations, hidden_ancestors


def _ancestors(leaf: Path, mount: Path):
    """Only inspect the process's visible hierarchy, never sibling groups."""
    current = leaf
    while True:
        yield current
        if current == mount:
            return
        if current == current.parent:
            return
        current = current.parent


def _linux_resources(proc: Path = Path("/proc")) -> dict:
    memory_sources, cpu_sources, warnings = [], [], []
    meminfo = _read(proc / "meminfo") or ""
    fields = {match[1]: int(match[2]) * 1024 for match in
              re.finditer(r"^(MemTotal|MemAvailable):\s+(\d+)\s+kB\s*$", meminfo, re.MULTILINE)}
    host_total, host_available = fields.get("MemTotal"), fields.get("MemAvailable")
    if host_total is not None or host_available is not None:
        memory_sources.append("Linux /proc/meminfo")
    if host_available is None:
        warnings.append("Available physical memory is unknown; MemAvailable could not be read.")
    quotas, sets, limits, headroom = [], [], [], []
    missing_usage = False
    locations, hidden_ancestors = _cgroup_locations(proc)
    observed_controller = False
    for controller, version, leaf, mount in locations:
        for directory in _ancestors(leaf, mount):
            if controller == "cpu":
                if version == 2:
                    value = _read(directory / "cpu.max")
                    if value is None:
                        continue
                    observed_controller = True
                    items = value.split()
                    quota = _integer(items[0], positive=True) if len(items) == 2 else None
                    period = _integer(items[1], positive=True) if len(items) == 2 else None
                else:
                    value = _read(directory / "cpu.cfs_quota_us")
                    if value is None:
                        continue
                    observed_controller = True
                    quota = _integer(value, positive=True)
                    period = _integer(_read(directory / "cpu.cfs_period_us"), positive=True)
                if quota is not None and period is not None:
                    quotas.append(quota / period)
                    cpu_sources.append(f"Linux cgroup v{version} CPU quota")
            elif controller == "cpuset":
                value = _read(directory / ("cpuset.cpus.effective" if version == 2 else "cpuset.cpus"))
                if value is not None:
                    observed_controller = True
                count = _cpu_set_count(value)
                if count is not None:
                    sets.append(count)
                    cpu_sources.append(f"Linux cgroup v{version} CPU set")
            elif controller == "memory":
                value = _read(directory / ("memory.max" if version == 2 else "memory.limit_in_bytes"))
                if value is None:
                    continue
                observed_controller = True
                limit = _integer(value)
                if limit is None or (version == 1 and limit >= 1 << 60):
                    continue  # 'max' / the v1 unlimited sentinel are not capacity.
                limits.append(limit)
                usage = _integer(_read(directory / ("memory.current" if version == 2 else "memory.usage_in_bytes")))
                memory_sources.append(f"Linux cgroup v{version} memory limit and usage")
                if usage is None:
                    missing_usage = True
                else:
                    headroom.append(max(0, limit - usage))
    if not observed_controller:
        warnings.append("Linux cgroup resource limits were not observable; only accessible host and affinity measurements are used.")
    if hidden_ancestors:
        warnings.append("Ancestor cgroup limits outside the visible namespace could not be measured.")
    if missing_usage:
        warnings.append("A memory limit was observed but its current usage is unknown; available memory cannot be established.")
    total_candidates = ([host_total] if host_total is not None else []) + limits
    available = None if host_available is None or missing_usage else min([host_available] + headroom)
    total = min(total_candidates) if total_candidates else None
    if total is not None and available is not None:
        available = min(total, available)
    return {
        "cpu": {"quota_cores": min(quotas) if quotas else None,
                "cpuset_count": min(sets) if sets else None, "sources": sorted(set(cpu_sources))},
        "memory": {"total_bytes": total, "available_bytes": available,
                   "host_total_bytes": host_total, "host_available_bytes": host_available,
                   "limit_bytes": min(limits) if limits else None, "sources": sorted(set(memory_sources))},
        "warnings": warnings,
    }


def _windows_resources() -> dict:
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                    ("total_phys", ctypes.c_uint64), ("avail_phys", ctypes.c_uint64),
                    ("total_page", ctypes.c_uint64), ("avail_page", ctypes.c_uint64),
                    ("total_virtual", ctypes.c_uint64), ("avail_virtual", ctypes.c_uint64),
                    ("avail_extended", ctypes.c_uint64)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MemoryStatus)]
    kernel.GlobalMemoryStatusEx.restype = ctypes.c_int
    memory = MemoryStatus()
    memory.length = ctypes.sizeof(memory)
    valid_memory = bool(kernel.GlobalMemoryStatusEx(ctypes.byref(memory)))
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.GetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
    kernel.GetProcessAffinityMask.restype = ctypes.c_int
    process, system = ctypes.c_size_t(), ctypes.c_size_t()
    valid_affinity = bool(kernel.GetProcessAffinityMask(kernel.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(system)))
    affinity = process.value.bit_count() if valid_affinity and process.value else None
    total, available = (int(memory.total_phys), int(memory.avail_phys)) if valid_memory else (None, None)
    warnings = ["Windows job CPU and memory limits and model memory use are not measured."]
    if affinity is None:
        warnings.append("Process CPU affinity is unknown; the reported logical CPU count may include unavailable processors.")
    if not valid_memory:
        warnings.append("Available physical memory is unknown; Windows did not return memory status.")
    return {
        "cpu": {"affinity_count": affinity, "quota_cores": None, "cpuset_count": None,
                "sources": ["Windows GetProcessAffinityMask"] if affinity is not None else []},
        "memory": {"total_bytes": total, "available_bytes": available,
                   "host_total_bytes": total, "host_available_bytes": available, "limit_bytes": None,
                   "sources": ["Windows GlobalMemoryStatusEx"] if valid_memory else []},
        "warnings": warnings,
    }


def _macos_sysctl(name):
    library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    library.sysctlbyname.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]
    library.sysctlbyname.restype = ctypes.c_int
    size = ctypes.c_size_t()
    key = name.encode("ascii")
    if library.sysctlbyname(key, None, ctypes.byref(size), None, 0) != 0 or not 1 <= size.value <= 4096:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if library.sysctlbyname(key, buffer, ctypes.byref(size), None, 0) != 0:
        return None
    return bytes(buffer.raw[:size.value])


def _macos_resources() -> dict:
    from .hardware_devices import bounded_command
    raw = _macos_sysctl("hw.memsize")
    total = int.from_bytes(raw, sys.byteorder) if raw is not None and len(raw) in {4, 8} else None
    text, error = bounded_command(["/usr/bin/vm_stat"], timeout=3)
    match = re.search(r"page size of (\d+) bytes", text or "")
    page_size = int(match[1]) if match else None
    counts = {match[1].strip(): int(match[2]) for match in re.finditer(r"^([^:\n]+):\s*(\d+)\.\s*$", text or "", re.MULTILINE)}
    free = counts.get("Pages free")
    available = free * page_size if free is not None and page_size else None
    if total is not None and available is not None and available > total:
        available = None
    sources = (["macOS sysctl hw.memsize"] if total is not None else []) + (["macOS vm_stat free pages"] if available is not None else [])
    warnings = ["macOS available memory uses currently free pages as a conservative lower bound; reclaimability of inactive or compressed pages is not assumed.",
                "macOS per-process CPU and memory resource limits are not measured."]
    if error or available is None:
        warnings.append("Available physical memory remains unknown because macOS VM counters could not be read.")
    return {"cpu": {}, "memory": {"total_bytes": total, "available_bytes": available,
                                    "host_total_bytes": total, "host_available_bytes": available,
                                    "limit_bytes": None, "available_basis": "free_pages_lower_bound" if available is not None else "unknown",
                                    "sources": sources}, "warnings": warnings}


def _measure_resources() -> dict:
    logical = _integer(os.cpu_count(), positive=True)
    cpu = {"logical_count": logical, "affinity_count": None, "quota_cores": None,
           "cpuset_count": None, "available_cores": None, "sources": ["os.cpu_count"] if logical else []}
    memory = {"total_bytes": None, "available_bytes": None, "host_total_bytes": None,
              "host_available_bytes": None, "limit_bytes": None, "sources": []}
    warnings = []
    if hasattr(os, "sched_getaffinity"):
        try:
            cpu["affinity_count"] = len(os.sched_getaffinity(0)) or None
            if cpu["affinity_count"] is not None:
                cpu["sources"].append("os.sched_getaffinity")
        except OSError:
            warnings.append("Process CPU affinity could not be measured.")
    try:
        if sys.platform.startswith("linux"):
            observed = _linux_resources()
        elif os.name == "nt":
            observed = _windows_resources()
        elif sys.platform == "darwin":
            observed = _macos_resources()
        else:
            observed = {"cpu": {}, "memory": {}, "warnings": ["Physical memory measurement is unavailable on this operating system."]}
        cpu_sources = cpu["sources"] + observed["cpu"].get("sources", [])
        cpu.update(observed["cpu"])
        cpu["sources"] = list(dict.fromkeys(cpu_sources))
        memory.update(observed["memory"])
        warnings.extend(observed["warnings"])
    except (OSError, ValueError, AttributeError, OverflowError):
        warnings.append("Some operating-system resource measurements failed and remain unknown.")
    candidates = [cpu[key] for key in ("logical_count", "affinity_count", "quota_cores", "cpuset_count") if cpu[key] is not None]
    cpu["available_cores"] = min(candidates) if candidates else None
    return {"cpu": cpu, "memory": memory, "warnings": warnings}


def _cpu_identity():
    """Use returned OS values, not a model-name lookup table."""
    if sys.platform.startswith("linux"):
        text = _read(Path("/proc/cpuinfo")) or ""
        name = re.search(r"^(?:model name|Hardware)\s*:\s*(.+)$", text, re.MULTILINE)
        observed_flags = [set(value.split()) for value in
                          re.findall(r"^(?:flags|Features)\s*:\s*([^\n]*)$", text, re.MULTILINE)]
        processors = [block for block in re.split(r"\n\s*\n", text)
                      if re.search(r"^processor\s*:\s*\d+\s*$", block, re.MULTILINE)]
        complete = bool(processors) and all(len(re.findall(r"^(?:flags|Features)\s*:", block, re.MULTILINE)) == 1 for block in processors)
        # A first-core feature can be absent on another heterogeneous core.
        # A core with missing feature metadata is not evidence of support.
        flags = sorted(set.intersection(*observed_flags)) if complete and observed_flags else []
        return {"name": name[1].strip() if name else None,
                "instruction_features": flags, "feature_observation_count": len(observed_flags),
                "processor_observation_count": len(processors), "feature_observations_complete": complete,
                "identity_source": "Linux /proc/cpuinfo"}
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                name = winreg.QueryValueEx(key, "ProcessorNameString")[0]
            return {"name": name.strip() if isinstance(name, str) else None,
                    "instruction_features": [], "identity_source": "Windows hardware registry"}
        except OSError:
            pass
    elif sys.platform == "darwin":
        try:
            raw = _macos_sysctl("machdep.cpu.brand_string")
            return {"name": raw.rstrip(b"\0").decode("utf-8", "strict") if raw else None,
                    "instruction_features": [], "identity_source": "macOS sysctl machdep.cpu.brand_string"}
        except (OSError, UnicodeError):
            pass
    return {"name": None, "instruction_features": [], "identity_source": "unknown"}


def discover_hardware(storage_path=None):
    """Read hardware and its observation limits without changing any setting."""
    from .architecture import architecture_info
    from .hardware_devices import discover_devices
    from .platform_support import discover_platform
    observed = _measure_resources()
    observed["cpu"].update(_cpu_identity())
    path = Path(storage_path).expanduser().resolve() if storage_path is not None else Path.cwd()
    while not path.exists() and path != path.parent:
        path = path.parent
    storage = {"status": "unknown", "path": str(path), "total_bytes": None, "used_bytes": None,
               "available_bytes": None, "source": "shutil.disk_usage"}
    try:
        usage = shutil.disk_usage(path)
        storage.update(status="observed", total_bytes=usage.total, used_bytes=usage.used, available_bytes=usage.free)
    except OSError:
        observed["warnings"].append("Available storage could not be measured for the selected data directory.")
    gpu = discover_devices()
    observed["warnings"].extend(gpu["warnings"])
    acceleration = [{"backend": "CPU", "status": "processor_observed" if observed["cpu"].get("available_cores") else "unknown",
                     "inference_verified": False, "source": "Operating-system CPU observations"}]
    for device in gpu["devices"]:
        acceleration.extend({**entry, "device_id": device["id"]} for entry in device.get("acceleration", []))
    identity = architecture_info()
    operating_system = discover_platform(identity)
    observed["warnings"].extend(operating_system.get("warnings", []))
    return {"version": 1, "measured_at": datetime.now(timezone.utc).isoformat(), "platform": identity,
            "operating_system": operating_system, "compatibility": operating_system["application_payload"],
            **observed, "storage": storage, "gpu": gpu, "acceleration": acceleration,
            "note": "Hardware observations and driver/API availability are not a benchmark or proof of model compatibility."}


def recommend_local_models(models, hardware=None, *, running_models=None):
    """Rank actual catalogue metadata by transparent resource-fit estimates.

    This function never chooses/downloads a model or infers reasoning quality,
    context requirements, GPU compatibility or capabilities from its name.
    """
    if not isinstance(models, list) or running_models is not None and not isinstance(running_models, list):
        raise ValueError("Model recommendations require actual model metadata lists.")
    observed = discover_hardware() if hardware is None else copy.deepcopy(hardware)
    memory = observed.get("memory", {})
    available = memory.get("available_bytes")
    available = available if type(available) is int and available >= 0 else None
    memory_headroom = max(0, available - GIB) if available is not None else None
    devices = [item for item in observed.get("gpu", {}).get("devices", []) if item.get("software") is not True]
    # Never add distinct-device or unified memory to system RAM. Multi-device
    # offloading and runtime-specific sharding have not been established here.
    gpu_headroom = [(item.get("id"), item.get("memory_available_bytes")) for item in devices
                    if item.get("unified_memory") is not True and type(item.get("memory_available_bytes")) is int
                    and item["memory_available_bytes"] >= 0]
    candidates, issues, identities = [], [], set()
    running = [item for item in running_models or [] if isinstance(item, dict)]
    for index, item in enumerate(models):
        if not isinstance(item, dict):
            issues.append({"index": index, "reason": "Model metadata is not an object."})
            continue
        identity = item.get("name") or item.get("model") or item.get("id")
        if not isinstance(identity, str) or not identity.strip():
            issues.append({"index": index, "reason": "Model metadata has no usable identifier."})
            continue
        if identity in identities:
            issues.append({"index": index, "reason": "The catalogue repeats a model identifier."})
            continue
        identities.add(identity)
        size = item.get("size")
        size = size if type(size) is int and size > 0 else None
        estimate = (size * 5 + 3) // 4 + GIB // 2 if size is not None else None
        loaded = [entry for entry in running if (item.get("digest") and entry.get("digest") == item["digest"])
                  or not item.get("digest") and (entry.get("name") or entry.get("model")) == identity]
        allocation = loaded[0] if len(loaded) == 1 else None
        details = item.get("details") if isinstance(item.get("details"), dict) else {}
        candidate = {"id": identity, "size_bytes": size, "estimated_memory_bytes": estimate,
                     "estimate_basis": "catalogue size × 1.25 + 512 MiB; context/KV-cache demand remains unknown" if size is not None else "unknown model size",
                     "details": {key: copy.deepcopy(details[key]) for key in ("format", "parameter_size", "quantization_level", "family") if key in details},
                     "assessment": "unknown", "matching_gpu": None, "warnings": [],
                     "compatibility": "not_established", "audit_quality": "not_tested"}
        if allocation:
            candidate["assessment"] = "already_loaded"
            candidate["runtime_observation"] = {key: allocation.get(key) for key in ("size", "size_vram", "context_length", "expires_at")}
            candidate["warnings"].append("The local server reports this model loaded; a different context or concurrent requests may require more memory.")
        elif estimate is not None:
            fit_gpu = [entry for entry in gpu_headroom if estimate <= max(0, entry[1] - GIB // 2)]
            if fit_gpu:
                candidate.update(assessment="estimated_gpu_fit", matching_gpu=max(fit_gpu, key=lambda entry: entry[1])[0])
                candidate["warnings"].append("Measured VRAM can hold this size estimate; driver and model/runtime compatibility still require an actual inference test.")
            elif memory_headroom is not None and estimate <= memory_headroom:
                candidate["assessment"] = "estimated_ram_fit"
            elif memory_headroom is not None:
                candidate["assessment"] = "exceeds_observed_headroom"
                candidate["warnings"].append("The estimate exceeds currently observed host memory headroom; unmeasured reclaimable memory or offloading is not assumed.")
        else:
            candidate["warnings"].append("No model size was returned; capacity cannot be inferred from its identifier or parameter-count label.")
        if item.get("installed") is False:
            free_disk = observed.get("storage", {}).get("available_bytes")
            candidate["download_storage_fit"] = (size + GIB <= free_disk) if size is not None and type(free_disk) is int else None
            if candidate["download_storage_fit"] is False:
                candidate["warnings"].append("Observed free storage is below the model size plus a 1 GiB reserve.")
        candidates.append(candidate)
    order = {"already_loaded": 0, "estimated_gpu_fit": 1, "estimated_ram_fit": 2, "unknown": 3, "exceeds_observed_headroom": 4}
    candidates.sort(key=lambda entry: (order[entry["assessment"]], entry["estimated_memory_bytes"] or math.inf, entry["id"]))
    recommended = next((entry["id"] for entry in candidates if order[entry["assessment"]] < 3 and entry.get("download_storage_fit") is not False), None)
    return {"version": 1, "measured_at": observed.get("measured_at"), "hardware": observed,
            "recommended_model": recommended, "candidates": candidates, "complete": not issues, "issues": issues,
            "assumptions": {"model_size_numerator": 5, "model_size_denominator": 4, "fixed_overhead_bytes": GIB // 2,
                            "host_reserve_bytes": GIB, "gpu_reserve_bytes": GIB // 2},
            "ranking_basis": "Observed loaded state, estimated single-device/host capacity, then lower memory demand. No model-name, reasoning-quality or universal compatibility ranking.",
            "manual_override": True, "settings_changed": False}


def recommend_workers(settings=None) -> dict:
    """Return measured capacity and transparent advice; never save settings.

    The 1 GiB reserve and 1 GiB/worker budget are stated planning assumptions.
    They do not measure actual audit task or local-model working sets. Missing
    CPU or available-memory data selects one worker rather than invented data.
    """
    observed = _measure_resources()
    cpu, memory = observed["cpu"], observed["memory"]
    warnings = list(observed.get("warnings", []))
    cores, available = cpu.get("available_cores"), memory.get("available_bytes")
    cpu_workers = max(1, math.floor(cores)) if cores is not None and math.isfinite(cores) and cores > 0 else None
    memory_workers = max(0, (available - GIB) // GIB) if available is not None else None
    if cpu_workers is None or memory_workers is None:
        recommendation = 1
        warnings.append("CPU capacity or available memory is unknown; begin with one worker.")
    else:
        recommendation = max(1, min(cpu_workers, memory_workers))
    if memory_workers == 0:
        warnings.append("Available memory is below the assumed reserve plus one worker; close other applications or use a lighter workload before starting.")
    if cores is not None and 0 < cores < 1:
        warnings.append("The measured CPU quota is less than one core; one worker may be throttled.")
    current = settings.get("max_workers") if isinstance(settings, dict) else None
    if isinstance(current, bool) or not isinstance(current, int) or current < 1:
        current = None
    reasons = ["Allow 1 GiB per worker after reserving 1 GiB of currently available memory.",
               "Use the smaller observed CPU and memory bound; your saved worker choice is unchanged.",
               "This estimate does not benchmark audit tasks or model memory; recheck it when the workload or other running applications change."]
    return {"version": 1, "recommended_workers": recommendation, "current_workers": current,
            "cpu": cpu, "memory": memory,
            "assumptions": {"memory_per_worker_bytes": GIB, "reserve_memory_bytes": GIB},
            "bounds": {"cpu_workers": cpu_workers, "memory_workers": memory_workers},
            "reasons": reasons, "warnings": list(dict.fromkeys(warnings)), "gpu": {"status": "not_measured"}}


def select_execution_workers(settings):
    """Capture a fresh recommendation once, without changing saved preferences.

    A resumed audit keeps this committed choice. Resource observations can change
    continuously, but cannot quietly extend an existing audit's execution budget.
    """
    result = copy.deepcopy(settings)
    mode = result.get("worker_selection", "manual")
    if mode == "manual":
        return result, {"mode": "manual", "selected_workers": result["max_workers"]}
    if mode != "automatic":
        raise ValueError("Worker selection must be automatic or manual")
    recommendation = recommend_workers(settings)
    selected = recommendation.get("recommended_workers")
    if type(selected) is not int or selected < 1:
        raise ValueError("Hardware measurement returned an invalid worker recommendation")
    result["max_workers"] = selected
    return result, {"mode": mode, "selected_workers": selected,
                    "measured_at": datetime.now(timezone.utc).isoformat(),
                    "recommendation": recommendation}
