"""Measured local headroom and a sampled worker-memory guard."""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from pathlib import Path

_cache = None
_cache_time = 0.
_lock = threading.Lock()


def resources(config):
    global _cache, _cache_time
    with _lock:
        if _cache is None or time.monotonic() - _cache_time > 5:
            from ..hardware import recommend_workers
            try:
                measured = recommend_workers()
                _cache = {"available_cores": measured["cpu"].get("available_cores"),
                          "available_bytes": measured["memory"].get("available_bytes"),
                          "warnings": measured.get("warnings", [])}
            except Exception:
                _cache = {"available_cores": None, "available_bytes": None,
                          "warnings": ["Hardware headroom was not observable."]}
            _cache_time = time.monotonic()
        observed = dict(_cache)
    budget = int(config.get("max_memory_mb", 1024)) * 1024 * 1024
    available = observed["available_bytes"]
    if config.get("resource_adaptation", True) and available is not None:
        budget = min(budget, max(0, int(available) - int(config.get("memory_reserve_mb", 256)) * 1024 * 1024))
    return {**observed, "worker_memory_budget_bytes": budget,
            "memory_guard": "sampled process resident memory; transient peaks and child libraries may not be observed",
            "automatic": config.get("resource_adaptation", True)}


def process_rss(pid):
    try:
        if sys.platform.startswith("linux"):
            with (Path("/proc") / str(pid) / "status").open() as stream:
                for line in stream:
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1]) * 1024
        elif os.name == "nt":
            from ctypes import wintypes
            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            *[(name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                              "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]]
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            handle = kernel.OpenProcess(0x0400 | 0x0010, False, pid)
            if handle:
                try:
                    value = Counters(); value.cb = ctypes.sizeof(value)
                    if psapi.GetProcessMemoryInfo(handle, ctypes.byref(value), value.cb):
                        return int(value.WorkingSetSize)
                finally:
                    kernel.CloseHandle(handle)
    except (OSError, ValueError, AttributeError):
        pass
    return None
