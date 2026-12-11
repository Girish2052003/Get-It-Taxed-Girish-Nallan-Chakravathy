"""Exercise the real optional native Ollama runtime and one tiny test-only model.

This is a lifecycle/protocol/inference gate, not financial-audit acceptance. It
uses the application manager, official checksum-bound runtime, actual server and
runner process observations, a pinned public GGUF and one provider JSON request.
No customer data, authored audit plan, product model default or cloud AI is used.
"""
from __future__ import annotations

import argparse
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed.architecture import architecture_info, binary_identity, matching_environment
from getittaxed.config import DEFAULTS, SettingsStore
from getittaxed.local_models import LocalModelManager
from getittaxed.providers import ProviderGateway


TEST_MODEL = {
    "repository": "Qwen/Qwen3-0.6B-GGUF",
    "revision": "23749fefcc72300e3a2ad315e1317431b06b590a",
    "filename": "Qwen3-0.6B-Q8_0.gguf",
    "url": "https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/resolve/23749fefcc72300e3a2ad315e1317431b06b590a/Qwen3-0.6B-Q8_0.gguf",
    "sha256": "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031",
    "bytes": 639446688,
    "test_only": True,
    "app_default": False,
}
PROCESS_SOURCES = {
    "linux": "https://docs.kernel.org/filesystems/proc.html",
    "macos_architecture": "https://github.com/apple/darwin-xnu/blob/main/bsd/sys/proc_info.h",
    "macos_libproc": "https://github.com/apple-oss-distributions/xnu/blob/main/libsyscall/wrappers/libproc/libproc.c",
}


def sha256(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def runtime_failure_diagnostic(directory):
    """Bounded log evidence for this isolated, keyless, synthetic CI gate only."""
    directory = Path(directory).resolve()
    path = directory / "runtime.log"
    if not path.exists():
        return {"present": False}
    if path.is_symlink() or not path.is_file():
        return {"present": True, "error": "The diagnostic log is not an ordinary owned file."}
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - 16384))
            tail = handle.read(16384)
        return {"present": True, "file_bytes": size, "tail_bytes": len(tail), "truncated": size > len(tail),
                "tail_sha256": hashlib.sha256(tail).hexdigest(),
                "tail": tail.decode("utf-8", errors="replace").replace(str(directory.parent), "<isolated-test-data>"),
                "scope": "Official runtime log from a fresh synthetic test folder; no customer audit or credentials used."}
    except OSError as exc:
        return {"present": True, "error_type": type(exc).__name__}


def _libproc():
    library = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    library.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    library.proc_pidinfo.restype = ctypes.c_int
    library.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    library.proc_pidpath.restype = ctypes.c_int
    library.proc_listchildpids.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    library.proc_listchildpids.restype = ctypes.c_int
    return library


def measured_process(pid, expected_executable, host=None):
    """Measure the executed process and bind it to its authenticated file.

    PROC_PIDARCHINFO is an Apple private libproc flavor (19), not a portable API
    promise. Unsupported/short results fail this native acceptance gate. On
    Linux /proc/PID/exe identifies the actual executable, including an emulator
    if one was used; its inode and bytes must match the admitted runtime file.
    """
    host = architecture_info() if host is None else host
    if type(pid) is not int or pid <= 0:
        raise ValueError("An actual live process identifier is required.")
    native = host.get("native_arch")
    if native not in {"x64", "arm64"}:
        raise RuntimeError("The native host architecture is unknown.")
    expected = Path(expected_executable).resolve()
    if host["system"] == "Linux":
        observed = Path("/proc") / str(pid) / "exe"
        with observed.open("rb") as handle:
            kind, architectures = binary_identity(handle)
            if kind != "ELF" or len(architectures) != 1:
                raise RuntimeError("The running process is not an identifiable native ELF executable.")
            actual = next(iter(architectures))
            expected_stat, observed_stat = expected.stat(), os.fstat(handle.fileno())
            if (expected_stat.st_dev, expected_stat.st_ino) != (observed_stat.st_dev, observed_stat.st_ino):
                raise RuntimeError("The running process is not the admitted runtime executable; an interpreter or emulator is not native evidence.")
            handle.seek(0)
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        source = "/proc/PID/exe actual ELF, inode and SHA-256"
    elif host["system"] == "Darwin":
        library = _libproc()
        class Architecture(ctypes.Structure):
            _fields_ = [("cpu_type", ctypes.c_int32), ("cpu_subtype", ctypes.c_int32)]
        value = Architecture()
        received = library.proc_pidinfo(pid, 19, 0, ctypes.byref(value), ctypes.sizeof(value))
        if received != ctypes.sizeof(value):
            raise RuntimeError("Apple libproc did not return the actual process architecture; native acceptance is unproven.")
        actual = {0x01000007: "x64", 0x0100000C: "arm64"}.get(value.cpu_type, "unknown")
        path_buffer = ctypes.create_string_buffer(4096)
        length = library.proc_pidpath(pid, path_buffer, len(path_buffer))
        if not 0 < length < len(path_buffer):
            raise RuntimeError("Apple libproc did not identify the running executable.")
        observed = Path(os.fsdecode(path_buffer.value)).resolve()
        if not observed.samefile(expected):
            raise RuntimeError("The running macOS process differs from the admitted runtime executable.")
        kind, architectures = binary_identity(observed)
        if kind != "Mach-O" or actual not in architectures:
            raise RuntimeError("The measured process architecture is absent from its authenticated executable.")
        digest = sha256(observed)
        source = "libproc proc_pidinfo(PROC_PIDARCHINFO=19) and proc_pidpath; authenticated executable SHA-256"
    else:
        raise RuntimeError("This native runtime gate supports Linux and macOS only.")
    if digest != sha256(expected):
        raise RuntimeError("The running executable bytes differ from the admitted runtime.")
    if actual not in {"x64", "arm64"}:
        raise RuntimeError("The actual process architecture is unknown.")
    return {"native_arch": native, "process_arch": actual, "emulated": None if host["system"] == "Linux" else actual != native,
            "executable_sha256": digest, "source": source}


def child_processes(pid, system):
    if system == "Linux":
        # A Go server may create its runner on any OS thread. Enumerate each
        # task's kernel child list, not just the main thread's list.
        children = set()
        tasks = list((Path("/proc") / str(pid) / "task").iterdir())
        if len(tasks) > 1024:
            raise RuntimeError("Runtime thread observation exceeded its bound.")
        missing_live_task_children = False
        for task in tasks:
            try:
                data = (task / "children").read_text(encoding="ascii")
            except FileNotFoundError:
                # Some kernels omit this optional interface. A live task with
                # no children file needs the documented PPid status fallback.
                missing_live_task_children |= task.exists()
                continue
            if len(data) > 65536:
                raise RuntimeError("Runtime child observation exceeded its bound.")
            children.update(int(value) for value in data.split())
        if missing_live_task_children:
            observed = 0
            for entry in Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                observed += 1
                if observed > 100000:
                    raise RuntimeError("The process-parent observation exceeded its bound.")
                try:
                    with (entry / "status").open("r", encoding="ascii") as handle:
                        status = handle.read(65537)
                except FileNotFoundError:
                    continue
                if len(status) > 65536:
                    raise RuntimeError("Process status exceeded its observation bound.")
                parents = [line.split(":", 1)[1].strip() for line in status.splitlines() if line.startswith("PPid:")]
                if parents == [str(pid)]:
                    children.add(int(entry.name))
        return sorted(children)
    if system == "Darwin":
        children = (ctypes.c_int * 1024)()
        received = _libproc().proc_listchildpids(pid, children, ctypes.sizeof(children))
        # Unlike proc_listpids, Apple's wrapper returns the number of PIDs,
        # already divided by sizeof(int). A full buffer remains ambiguous and
        # must fail rather than conceal potentially omitted runner processes.
        if received < 0 or received >= len(children):
            raise RuntimeError("Apple libproc did not provide a complete bounded runtime child inventory.")
        return [children[index] for index in range(received) if children[index] > 0]
    raise RuntimeError("Unsupported process observation platform.")


def _process_executable(pid, system):
    if system == "Linux":
        return (Path("/proc") / str(pid) / "exe").resolve(strict=True)
    buffer = ctypes.create_string_buffer(4096)
    count = _libproc().proc_pidpath(pid, buffer, len(buffer))
    if not 0 < count < len(buffer):
        raise RuntimeError("The inference runner's executable path could not be observed.")
    return Path(os.fsdecode(buffer.value)).resolve(strict=True)


def verify(data_dir, evidence, timeout_seconds=1800, model_file=None, *, release_metadata_token=None):
    data_dir, evidence = Path(data_dir).resolve(), Path(evidence).resolve()
    if evidence.is_relative_to(data_dir) or data_dir.exists():
        raise ValueError("Choose a new isolated runtime directory and an evidence path outside it.")
    if model_file is not None and Path(model_file).resolve().is_relative_to(data_dir):
        raise ValueError("A supplied verified model cache must be outside the removable test directory.")
    began, observed = time.monotonic(), architecture_info()
    deadline = began + timeout_seconds
    architecture = observed["native_arch"]
    receipt = {"schema": 1, "passed": False, "platform": observed.get("native_platform"),
               "started_at": datetime.now(timezone.utc).isoformat(), "host": observed,
               "kind": "real official managed native runtime and one test-only JSON inference",
               "model": TEST_MODEL, "inference_tested": False, "inference_requests": 0,
               "financial_acceptance": False, "audit_quality_tested": False, "authored_audit_plan_used": False,
               "customer_data_used": False, "product_defaults_changed": False,
               "process_measurement_sources": PROCESS_SOURCES, "checks": []}
    manager, owned_directory, timer = None, False, None
    owned_processes = []
    last_progress = 0.0
    previous_environment = {}

    def checked(message, **details):
        receipt["checks"].append({"action": message, **details})
        print(json.dumps({"action": message, "elapsed_seconds": round(time.monotonic() - began, 2), **details}), flush=True)

    def emit(event):
        nonlocal last_progress
        if time.monotonic() - last_progress >= 10:
            data = event.get("data", {})
            print(json.dumps({"action": data.get("action"), "progress": data.get("progress", {}).get("message"),
                              "elapsed_seconds": round(time.monotonic() - began, 1)}), flush=True)
            last_progress = time.monotonic()

    def remaining():
        value = deadline - time.monotonic()
        if value <= 0:
            raise TimeoutError("The native runtime validation deadline was reached.")
        return value

    def run_job(action, params):
        remaining()
        manager.dispatch("models.local." + action, params)
        while time.monotonic() < deadline:
            state = manager.status(probe=False)["job"]
            if state["state"] != "running":
                if manager.thread:
                    manager.thread.join(timeout=min(2, remaining()))
                if action == "start":
                    receipt.setdefault("startup_attempts", []).append({key: state.get(key) for key in
                        ("state", "progress", "started_at", "finished_at")})
                if state["state"] != "completed":
                    receipt["failed_job"] = {key: state.get(key) for key in ("action", "state", "error", "error_type", "progress", "runtime_selection", "started_at", "finished_at")}
                    raise RuntimeError("Managed " + action + " failed: " + state.get("error", state["state"]))
                return state.get("result", {})
            threading.Event().wait(.2)
        manager.dispatch("models.local.cancel", {})
        raise TimeoutError("The native runtime validation deadline was reached.")

    def check_serving():
        state = manager.status()
        if not state["managed_running"] or not state["reachable"] or not manager.process:
            raise AssertionError("The actual managed server did not become reachable.")
        runtime = state["runtime"]
        process = measured_process(manager.process.pid, Path(runtime["directory"]) / runtime["executable"], observed)
        expected_digest = next(item["sha256"] for item in runtime["files"] if item["path"] == runtime["executable"])
        if process["executable_sha256"] != expected_digest:
            raise AssertionError("The running server differs from its authenticated installation receipt.")
        if process["process_arch"] != architecture:
            raise AssertionError("The actual managed server does not match the selected execution ABI.")
        tag = runtime.get("release_tag", "")
        if not tag or state["server_version"] != tag.removeprefix("v"):
            raise AssertionError("The live server version differs from the installed official release.")
        return {"server_version": state["server_version"], "process": process, "models_count": len(state["models"])}

    def closed_port():
        with socket.socket() as probe:
            probe.settimeout(.5)
            return probe.connect_ex(("127.0.0.1", port)) != 0

    try:
        target = observed.get("native_platform")
        if observed["system"] not in {"Linux", "Darwin"} or architecture not in {"x64", "arm64"} or not target or not matching_environment(observed, target):
            raise RuntimeError("This gate requires a measured native Linux/macOS x64 or ARM64 host; emulation or unknown identity cannot pass.")
        data_dir.mkdir(parents=True, exist_ok=False)
        owned_directory = True
        # Test-process-only limits. They never become application defaults.
        for key, value in {"OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
                           "OLLAMA_CONTEXT_LENGTH": "1024", "OMP_NUM_THREADS": "2"}.items():
            previous_environment[key] = os.environ.get(key)
            os.environ[key] = value
        store = SettingsStore(data_dir)
        store.save({**DEFAULTS, "network_mode": "online", "allow_remote_ai": False,
                    "worker_selection": "manual", "max_workers": 1})
        manager = LocalModelManager(data_dir, store.get, emit=emit, settings_saver=store.save,
                                    release_metadata_token=release_metadata_token)
        timer = threading.Timer(remaining(), manager.cancelled.set)
        timer.daemon = True
        timer.start()
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        manager.configure_endpoint("http://127.0.0.1:" + str(port))
        run_job("runtime.install", {})
        runtime = manager.status(probe=False)["runtime"]
        receipt["runtime"] = {key: runtime[key] for key in (
            "archive_sha256", "archive_url", "release_tag", "publisher_checksum_supplied",
            "architecture", "platform", "architecture_validation", "preparation")}
        receipt["runtime"]["retained_files"] = len(runtime["files"])
        receipt["runtime"]["release_lookup"] = runtime.get("release_lookup")
        checked("Official native archive downloaded, publisher SHA-256 verified and complete extracted population admitted")
        model_path = Path(model_file).resolve() if model_file is not None else data_dir / TEST_MODEL["filename"]
        receipt["model_weights_downloaded"] = model_file is None
        if model_file is None:
            manager._download(TEST_MODEL["url"], model_path, TEST_MODEL["sha256"], max_bytes=1024**3)
        if model_path.stat().st_size != TEST_MODEL["bytes"] or sha256(model_path) != TEST_MODEL["sha256"]:
            raise AssertionError("The test GGUF does not match the pinned official repository revision and bytes.")
        checked("Official test-only GGUF identity verified", model_bytes=TEST_MODEL["bytes"])
        store.save({**store.get(), "network_mode": "offline", "allow_remote_ai": False})
        receipt["inference_network_policy"] = "offline; numeric loopback only; managed server OLLAMA_NO_CLOUD=1"
        run_job("start", {})
        owned_processes.append(manager.process)
        receipt["first_start"] = check_serving()
        if receipt["first_start"]["models_count"] != 0:
            raise AssertionError("The new isolated server unexpectedly exposed existing model weights.")
        manager.stop()
        if owned_processes[-1].poll() is None or not closed_port():
            raise AssertionError("Explicit stop did not terminate the owned server and close its port.")
        checked("Real native server version and empty inventory observed; explicit stop closed its port")
        manager.close()
        manager = LocalModelManager(data_dir, store.get, emit=emit, settings_saver=store.save,
                                    release_metadata_token=release_metadata_token)
        if timer:
            timer.cancel()
        timer = threading.Timer(remaining(), manager.cancelled.set)
        timer.daemon = True
        timer.start()
        run_job("start", {})
        owned_processes.append(manager.process)
        receipt["restart"] = check_serving()
        checked("Reopened manager started the persisted authenticated runtime natively")
        model_name = "getittaxed-runtime-validation:qwen3-0.6b"
        imported = run_job("import", {"paths": [str(model_path)], "model": model_name})
        if imported.get("method") != "gguf_import" or imported["files"][0]["sha256"] != TEST_MODEL["sha256"]:
            raise AssertionError("The actual GGUF import receipt does not match the pinned test model.")
        blob = data_dir / "local-models" / "models" / "blobs" / ("sha256-" + TEST_MODEL["sha256"])
        if not blob.is_file() or sha256(blob) != TEST_MODEL["sha256"]:
            raise AssertionError("The actual server did not retain the admitted GGUF blob bytes.")
        models = manager.status()["models"]
        installed = next(item for item in models if item.get("name") == model_name)
        receipt["model_manifest_digest"] = installed.get("digest")
        checked("Real GGUF blob/create/list APIs installed the exact model bytes")
        manager.dispatch("models.local.use", {"model": model_name})
        settings = store.get()
        identity = settings["roles"]["planner"]
        if set(settings["roles"].values()) != {identity}:
            raise AssertionError("Model selection did not assign all synthetic test roles.")
        profile = next(item for item in settings["profiles"] if item["id"] == identity)
        if profile.get("model") != model_name or profile.get("protocol") != "ollama" or profile.get("managed_local") is not True:
            raise AssertionError("The selected managed profile differs from the actual installed model.")
        profile.update(max_output_tokens=128, timeout_seconds=max(1, min(120, remaining())), temperature=0,
                       extra_body={"think": False, "keep_alive": 60,
                                   "options": {"num_ctx": 1024, "num_thread": 2, "num_gpu": 0}})
        settings["profiles"] = [profile if item["id"] == identity else item for item in settings["profiles"]]
        store.save(settings)
        gateway = ProviderGateway(store.get())
        if not any(item["id"] == model_name for item in gateway.list_models(profile)["models"]):
            raise AssertionError("The actual provider model catalogue omitted the installed test model.")
        receipt["inference_requests"] = 1
        receipt["connection_result"] = gateway.test(profile)
        remaining()
        receipt["provider_budget"] = gateway.budget.snapshot()
        receipt["inference_tested"] = True
        receipt["inference_settings"] = {"cpu_threads": 2, "requested_gpu_layers": 0, "context_tokens": 1024, "maximum_output_tokens": 128}
        runner_records = []
        runtime_root = Path(runtime["directory"]).resolve()
        file_receipts = {item["path"]: item for item in runtime["files"]}
        for pid in child_processes(manager.process.pid, observed["system"]):
            executable = _process_executable(pid, observed["system"])
            if not executable.is_relative_to(runtime_root):
                raise AssertionError("The managed server spawned an unadmitted inference executable.")
            relative = executable.relative_to(runtime_root).as_posix()
            record = file_receipts.get(relative)
            measured = measured_process(pid, executable, observed)
            if not record or measured["executable_sha256"] != record["sha256"] or measured["process_arch"] != architecture:
                raise AssertionError("The observed inference runner is not the authenticated native executable.")
            runner_records.append({"executable": relative, **measured})
        if not runner_records:
            raise AssertionError("No live native GGUF inference runner could be observed after generation; native runner acceptance is unproven.")
        receipt["inference_runner_processes"] = runner_records
        checked("One actual structured JSON inference passed through the provider adapter; native runner process measured", requests=1, native_runners=len(runner_records))
        settings = store.get()
        settings["profiles"] = [item for item in settings["profiles"] if item["id"] != identity]
        settings["roles"] = {role: value for role, value in settings["roles"].items() if value != identity}
        store.save(settings)
        run_job("delete", {"model": model_name})
        if manager.status()["models"] or manager._http("HEAD", "/api/blobs/sha256:" + TEST_MODEL["sha256"])["exists"] or blob.exists():
            raise AssertionError("The actual vendor delete API did not remove the isolated model and blob.")
        checked("Test-only model unselected and deleted through the vendor API; inventory and GGUF blob absence verified")
        manager.close()
        if owned_processes[-1].poll() is None or manager.process is not None or not closed_port():
            raise AssertionError("Application shutdown did not terminate the restarted server and close its port.")
        checked("Application shutdown terminated the real restarted server and closed its loopback port")
        receipt["passed"] = True
    except Exception as exc:
        receipt["error"] = str(exc)
    finally:
        if timer:
            timer.cancel()
        if manager:
            try:
                manager.close()
                if manager.thread and manager.thread.is_alive():
                    manager.thread.join(timeout=45)
                if manager.thread and manager.thread.is_alive():
                    receipt.update(passed=False, cleanup_error="Provisioning did not stop in time; runtime folder retained")
            except Exception as exc:
                receipt.update(passed=False, cleanup_error=str(exc))
            if not receipt["passed"]:
                receipt["runtime_failure_diagnostics"] = runtime_failure_diagnostic(manager.directory)
        receipt["owned_servers_exited"] = all(process.poll() is not None for process in owned_processes)
        if not receipt["owned_servers_exited"]:
            receipt.update(passed=False, cleanup_error="An owned server remained alive; runtime folder retained")
        if owned_directory and not receipt.get("cleanup_error"):
            try:
                shutil.rmtree(data_dir)
                receipt["isolated_runtime_removed"] = True
            except OSError as exc:
                receipt.update(passed=False, cleanup_error=str(exc))
        for key, value in previous_environment.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        receipt["elapsed_seconds"] = round(time.monotonic() - began, 2)
        receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=1800)
    parser.add_argument("--model-file", type=Path, help="Optional existing cache of the exact pinned official test GGUF; checksum and length are still verified.")
    args = parser.parse_args()
    if not 120 <= args.timeout_seconds <= 3600:
        parser.error("The native runtime acceptance budget must be between 120 and 3600 seconds.")
    # Read-only workflow token, removed before any runtime child is launched.
    # It never becomes an application setting or local-model credential.
    metadata_token = os.environ.pop("GETITTAXED_TEST_GITHUB_TOKEN", None) or None
    receipt = verify(args.data_dir, args.evidence, args.timeout_seconds, args.model_file,
                     release_metadata_token=metadata_token)
    print(json.dumps(receipt), flush=True)
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
