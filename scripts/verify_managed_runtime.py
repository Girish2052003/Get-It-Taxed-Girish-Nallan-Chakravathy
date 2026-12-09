"""Install and exercise the real optional native Ollama server on Windows.

No model weights are downloaded and no inference result is claimed. This gate
uses the application manager, real official archive, actual HTTP health API and
Windows process architecture APIs. Its isolated runtime data is removed on exit.
"""
from __future__ import annotations

import argparse
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed.architecture import architecture_info
from getittaxed.config import DEFAULTS, SettingsStore
from getittaxed.local_models import LocalModelManager


def measured_process(pid):
    """Measure the actual server process, independent of its PE filename."""
    if os.name != "nt":
        raise RuntimeError("Native server execution acceptance requires Windows.")
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.IsWow64Process2.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT), ctypes.POINTER(wintypes.USHORT)]
    kernel.IsWow64Process2.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        process, native = wintypes.USHORT(), wintypes.USHORT()
        if not kernel.IsWow64Process2(handle, ctypes.byref(process), ctypes.byref(native)):
            raise ctypes.WinError(ctypes.get_last_error())
        names = {0x8664: "x64", 0xAA64: "arm64", 0x14C: "x86"}
        return {"native_arch": names.get(native.value, "unknown"),
                "process_arch": names.get(process.value or native.value, "unknown"),
                "emulated": process.value != 0, "source": "IsWow64Process2(server process handle)"}
    finally:
        kernel.CloseHandle(handle)


def verify(data_dir, evidence, timeout_seconds=1200):
    data_dir, evidence = Path(data_dir).resolve(), Path(evidence).resolve()
    if evidence.is_relative_to(data_dir):
        raise ValueError("Evidence must be outside the temporary runtime data directory.")
    if data_dir.exists():
        raise ValueError("Managed runtime validation requires a new isolated data directory.")
    observed = architecture_info()
    architecture = observed["native_arch"]
    if observed["system"] != "Windows" or architecture not in {"x64", "arm64"} or observed["process_arch"] != architecture or observed["emulated"] is not False:
        raise RuntimeError("This acceptance gate requires a measured native Windows x64 or ARM64 host; emulation is not native evidence.")
    began = time.monotonic()
    deadline = began + timeout_seconds
    receipt = {"schema": 1, "passed": False, "platform": "win-" + architecture,
               "started_at": datetime.now(timezone.utc).isoformat(), "host": observed,
               "kind": "real official managed runtime lifecycle; no model inference",
               "model_weights_downloaded": False, "inference_tested": False, "checks": []}
    manager = None
    owned_directory = False
    last_progress = 0.0

    def emit(event):
        nonlocal last_progress
        now = time.monotonic()
        if now - last_progress >= 10:
            data = event.get("data", {})
            print(json.dumps({"action": data.get("action"), "progress": data.get("progress", {}).get("message"),
                              "elapsed_seconds": round(now - began, 1)}), flush=True)
            last_progress = now

    def run_job(action, params):
        manager.dispatch("models.local." + action, params)
        while time.monotonic() < deadline:
            state = manager.status(probe=False)["job"]
            if state["state"] != "running":
                if manager.thread:
                    manager.thread.join(timeout=min(2, max(.01, deadline - time.monotonic())))
                if state["state"] != "completed":
                    raise RuntimeError("Managed " + action + " failed: " + state.get("error", state["state"]))
                return state.get("result")
            threading.Event().wait(.2)
        manager.dispatch("models.local.cancel", {})
        raise TimeoutError("Official managed runtime validation exceeded its time budget.")

    def check_serving():
        state = manager.status()
        if not state["managed_running"] or not state["reachable"] or not manager.process:
            raise AssertionError("The actual managed server did not become reachable.")
        if state["models"]:
            raise AssertionError("A fresh isolated server unexpectedly exposed model weights.")
        process = measured_process(manager.process.pid)
        if process["native_arch"] != architecture or process["process_arch"] != architecture or process["emulated"] is not False:
            raise AssertionError("The actual model server did not execute natively on the selected architecture.")
        tag = state["runtime"].get("release_tag", "")
        if not tag or state["server_version"] != tag.removeprefix("v"):
            raise AssertionError("The running server version differs from the selected official release.")
        return {"server_version": state["server_version"], "process": process, "models_count": len(state["models"])}

    try:
        data_dir.mkdir(parents=True, exist_ok=False)
        owned_directory = True
        store = SettingsStore(data_dir)
        store.save({**DEFAULTS, "network_mode": "online", "allow_remote_ai": False})
        manager = LocalModelManager(data_dir, store.get, emit=emit, settings_saver=store.save)
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            endpoint = "http://127.0.0.1:" + str(available.getsockname()[1])
        manager.configure_endpoint(endpoint)
        run_job("runtime.install", {})
        runtime = manager.status(probe=False)["runtime"]
        receipt["runtime"] = {key: runtime[key] for key in (
            "archive_sha256", "archive_url", "release_tag", "publisher_checksum_supplied",
            "architecture", "architecture_validation", "preparation")}
        receipt["runtime"]["retained_files"] = len(runtime["files"])
        receipt["checks"].append("Official archive downloaded, publisher digest checked, native executable/library headers admitted")
        # Exercise serving with offline application policy after the one explicit
        # provisioning download. The server still receives OLLAMA_NO_CLOUD=1.
        store.save({**store.get(), "network_mode": "offline", "allow_remote_ai": False})
        run_job("start", {})
        first_process = manager.process
        receipt["first_start"] = check_serving()
        receipt["checks"].append("Real server started natively; version and empty model inventory checked over loopback HTTP")
        manager.stop()
        if first_process.poll() is None or manager.status()["reachable"]:
            raise AssertionError("Explicit stop did not terminate the owned real server.")
        receipt["checks"].append("Explicit stop terminated the owned serving process")
        manager.close()
        manager = LocalModelManager(data_dir, store.get, emit=emit, settings_saver=store.save)
        run_job("start", {})
        second_process = manager.process
        receipt["restart"] = check_serving()
        manager.close()
        if second_process.poll() is None or manager.process is not None:
            raise AssertionError("Application shutdown did not terminate the restarted server.")
        receipt["checks"].append("A reopened manager restarted the persisted runtime; application shutdown terminated it")
        receipt["passed"] = True
    except Exception as exc:
        receipt["error"] = str(exc)
    finally:
        if manager:
            manager.close()
            if manager.thread and manager.thread.is_alive():
                manager.thread.join(timeout=45)
            if manager.thread and manager.thread.is_alive():
                receipt.update(passed=False, cleanup_error="Provisioning did not stop in time; runtime folder retained")
        if owned_directory and not receipt.get("cleanup_error"):
            try:
                shutil.rmtree(data_dir)
                receipt["isolated_runtime_removed"] = True
            except OSError as exc:
                receipt.update(passed=False, cleanup_error=str(exc))
        receipt["elapsed_seconds"] = round(time.monotonic() - began, 2)
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=1200)
    args = parser.parse_args()
    if not 60 <= args.timeout_seconds <= 3600:
        parser.error("The runtime acceptance budget must be between 60 and 3600 seconds.")
    receipt = verify(args.data_dir, args.evidence, args.timeout_seconds)
    print(json.dumps(receipt), flush=True)
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
