"""Exercise the real optional native Windows runtime and one test-only model.

This verifies provisioning, one structured JSON response, native server/runner
identity, model deletion and owned-process cleanup. It is not financial-audit
acceptance or an AI-quality test. The pinned small model is never an app default.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from getittaxed.architecture import architecture_info
from getittaxed.config import DEFAULTS, SettingsStore
from getittaxed.local_models import LocalModelManager
from getittaxed.providers import ProviderGateway
from scripts.verify_managed_runtime_posix import TEST_MODEL, runtime_failure_diagnostic, sha256
from scripts.windows_process_probe import (ObservedProcess, SOURCES, observe_descendant_processes,
                                           system_directory, verify_console_host)


def measured_process(pid, expected_executable, host=None):
    """Measure the actual running image, independent of its PE filename."""
    with ObservedProcess(pid) as process:
        return process.measure(expected_executable, architecture_info() if host is None else host)


def controller_execution(observed, allow_wow64=False):
    if observed.get("system") == "Windows" and observed.get("native_arch") in {"x64", "arm64"}:
        if observed.get("process_arch") == observed["native_arch"] and observed.get("emulated") is False:
            return "native"
        if (allow_wow64 and observed.get("native_arch") == "x64"
                and observed.get("process_arch") == "x86" and observed.get("emulated") is True):
            return "wow64_compatibility"
    raise RuntimeError("This gate requires a measured native Windows x64/ARM64 controller or explicitly allowed x86-on-x64 controller; the inference server must still execute natively.")


def verify(data_dir, evidence, timeout_seconds=1800, model_file=None, *, release_metadata_token=None, allow_wow64_controller=False, paired_control=False):
    data_dir, evidence = Path(data_dir).resolve(), Path(evidence).resolve()
    if evidence.is_relative_to(data_dir) or data_dir.exists():
        raise ValueError("Choose a new isolated runtime directory and an evidence path outside it.")
    if model_file is not None and Path(model_file).resolve().is_relative_to(data_dir):
        raise ValueError("A supplied verified model cache must be outside the removable test directory.")
    began, observed = time.monotonic(), architecture_info()
    deadline = began + timeout_seconds
    architecture = observed["native_arch"]
    receipt = {"schema": 2, "passed": False, "platform": observed.get("native_platform"),
               "started_at": datetime.now(timezone.utc).isoformat(), "host": observed,
               "controller_platform": observed.get("process_platform"),
               "native_runtime_platform": observed.get("native_platform"),
               "native_32bit_os_inference_tested": False,
               "kind": "real official managed native Windows runtime and one test-only JSON inference",
               "model": TEST_MODEL, "inference_tested": False, "inference_requests": 0,
               "financial_acceptance": False, "audit_quality_tested": False, "authored_audit_plan_used": False,
               "customer_data_used": False, "product_defaults_changed": False,
               "process_measurement_sources": SOURCES, "checks": []}
    manager, owned_directory, timer, port = None, False, None, None
    owned_servers, server_handles, runner_handles, helper_handles, child_handles = [], [], [], [], []
    previous_environment = {}
    last_progress = 0.0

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

    def open_manager(store):
        nonlocal manager, timer
        if timer:
            timer.cancel()
        manager = LocalModelManager(data_dir, store.get, emit=emit, settings_saver=store.save,
                                    release_metadata_token=release_metadata_token)
        timer = threading.Timer(remaining(), manager.cancelled.set)
        timer.daemon = True
        timer.start()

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
        process = ObservedProcess(manager.process.pid)
        server_handles.append(process)
        owned_servers.append(manager.process)
        measurement = process.measure(Path(runtime["directory"]) / runtime["executable"], observed)
        expected_digest = next(item["sha256"] for item in runtime["files"] if item["path"] == runtime["executable"])
        if measurement["executable_sha256"] != expected_digest:
            raise AssertionError("The running server differs from its authenticated installation receipt.")
        if measurement["process_arch"] != architecture or measurement["emulated"] is not False:
            raise AssertionError("The actual managed server is not executing natively.")
        tag = runtime.get("release_tag", "")
        if not tag or state["server_version"] != tag.removeprefix("v"):
            raise AssertionError("The live server version differs from the installed official release.")
        return {"server_version": state["server_version"], "process": measurement, "models_count": len(state["models"])}

    def closed_port():
        if port is None:
            return True
        with socket.socket() as probe:
            probe.settimeout(.5)
            return probe.connect_ex(("127.0.0.1", port)) != 0

    def require_exited(handles, description):
        until = min(deadline, time.monotonic() + 10)
        while any(process.alive() for process in handles) and time.monotonic() < until:
            threading.Event().wait(.1)
        if any(process.alive() for process in handles):
            raise AssertionError(description + " remained alive after owned runtime shutdown.")

    try:
        receipt["controller_execution_mode"] = controller_execution(observed, allow_wow64_controller)
        data_dir.mkdir(parents=True, exist_ok=False)
        owned_directory = True
        # Test-process-only limits. These do not modify product defaults.
        for key, value in {"OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
                           "OLLAMA_CONTEXT_LENGTH": "1024", "OMP_NUM_THREADS": "2"}.items():
            previous_environment[key] = os.environ.get(key)
            os.environ[key] = value
        store = SettingsStore(data_dir)
        store.save({**DEFAULTS, "network_mode": "online", "allow_remote_ai": False,
                    "worker_selection": "manual", "max_workers": 1})
        open_manager(store)
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        manager.configure_endpoint("http://127.0.0.1:" + str(port))
        if paired_control:
            from scripts.paired_ollama import prepare_runtime
            receipt["paired_installation"] = prepare_runtime(data_dir, manager, remaining)
            open_manager(store)
        else:
            run_job("runtime.install", {})
        runtime = manager.status(probe=False)["runtime"]
        receipt["runtime"] = {key: runtime[key] for key in (
            "archive_sha256", "archive_url", "release_tag", "publisher_checksum_supplied",
            "architecture", "platform", "architecture_validation", "preparation")}
        receipt["runtime"]["retained_files"] = len(runtime["files"])
        receipt["runtime"]["release_lookup"] = runtime.get("release_lookup")
        checked("Official archive downloaded, publisher SHA-256 verified and native executable population admitted")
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
        receipt["first_start"] = check_serving()
        if receipt["first_start"]["models_count"] != 0:
            raise AssertionError("The isolated server unexpectedly exposed existing model weights.")
        manager.stop()
        require_exited(server_handles, "The first native server")
        if owned_servers[-1].poll() is None or not closed_port():
            raise AssertionError("Explicit stop did not terminate the owned server and close its port.")
        checked("Real native server version and empty inventory observed; explicit stop closed its port")
        manager.close()
        open_manager(store)
        run_job("start", {})
        receipt["restart"] = check_serving()
        checked("A reopened manager started the persisted authenticated runtime natively")
        model_name = "getittaxed-runtime-validation:qwen3-0.6b"
        imported = run_job("import", {"paths": [str(model_path)], "model": model_name})
        if imported.get("method") != "gguf_import" or imported["files"][0]["sha256"] != TEST_MODEL["sha256"]:
            raise AssertionError("The actual GGUF import receipt does not match the pinned test model.")
        blob = data_dir / "local-models" / "models" / "blobs" / ("sha256-" + TEST_MODEL["sha256"])
        if not blob.is_file() or sha256(blob) != TEST_MODEL["sha256"]:
            raise AssertionError("The actual server did not retain the admitted GGUF blob bytes.")
        installed = next(item for item in manager.status()["models"] if item.get("name") == model_name)
        receipt["model_manifest_digest"] = installed.get("digest")
        checked("Real GGUF blob/create/list APIs installed the exact model bytes")
        manager.dispatch("models.local.use", {"model": model_name})
        settings = store.get()
        identity = settings["roles"]["planner"]
        if set(settings["roles"].values()) != {identity}:
            raise AssertionError("Model selection did not assign all synthetic test roles.")
        profile = next(item for item in settings["profiles"] if item["id"] == identity)
        if (profile.get("model") != model_name or profile.get("protocol") != "ollama"
                or profile.get("managed_local") is not True or profile.get("has_api_key")):
            raise AssertionError("The selected managed profile differs from the actual keyless installed model.")
        # Keep this test model available during bounded Windows trust checks;
        # its exact loaded digest and retained runner are checked again at stop.
        profile.update(max_output_tokens=128, timeout_seconds=max(1, min(120, remaining())), temperature=0,
                       extra_body={"think": False, "keep_alive": 300,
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
        receipt["inference_settings"] = {"cpu_threads": 2, "requested_gpu_layers": 0, "context_tokens": 1024,
                                         "maximum_output_tokens": 128, "requested_keep_alive_seconds": 300}
        loaded = manager._http("GET", "/api/ps").get("models", [])
        if len(loaded) != 1 or loaded[0].get("name") != model_name or loaded[0].get("digest") != installed.get("digest"):
            raise AssertionError("The runtime did not report the same exact installed test model loaded after inference.")
        receipt["loaded_model"] = {key: loaded[0].get(key) for key in ("name", "digest", "size", "size_vram", "context_length")}
        runtime_root = Path(runtime["directory"]).resolve()
        files = {item["path"].casefold(): item for item in runtime["files"]}
        runner_records, helper_records = [], []
        receipt["inference_runner_processes"] = runner_records
        receipt["os_helper_processes"] = helper_records
        native_system_directory = system_directory()
        children = observe_descendant_processes(server_handles[-1])
        child_handles.extend(child["process"] for child in children)
        for child in children:
            process = child["process"]
            admitted = False
            child_observation = {"direct_server_child": child["parent_pid"] == manager.process.pid,
                                 "admitted": False,
                                 "ownership": {"created_filetime": str(process.created),
                                               "parent_created_filetime": str(child["parent_created_filetime"]),
                                               "snapshot_before_filetime": str(child["snapshot_before_filetime"]),
                                               "parent_lifetime_verified": True}}
            receipt.setdefault("child_process_observations", []).append(child_observation)
            try:
                executable = process.image_path()
                child_observation["image_name"] = executable.name
                child_observation["inside_admitted_runtime"] = executable.is_relative_to(runtime_root)
                windows_directory = native_system_directory.parent
                if executable.is_relative_to(windows_directory):
                    # Diagnostic classification only. An OS-looking filename
                    # does not authenticate or admit this process.
                    child_observation["windows_relative_path"] = executable.relative_to(windows_directory).as_posix()
                measurement = process.measure(executable, observed)
                child_observation["process"] = measurement
                if not executable.is_relative_to(runtime_root):
                    signature_observation = {}
                    child_observation["os_helper_verification"] = signature_observation
                    verify_console_host(process, observed, measurement, timeout_seconds=remaining(),
                                        observation=signature_observation)
                    helper_handles.append(process)
                    admitted = True
                    child_observation.update(admitted=True, kind="windows_console_host")
                    helper_records.append({"executable": signature_observation["executable"],
                                           "process": measurement, "signature": signature_observation})
                    continue
                relative = executable.relative_to(runtime_root).as_posix()
                child_observation["runtime_relative_path"] = relative
                record = files.get(relative.casefold())
                if not record or measurement["executable_sha256"] != record["sha256"] or measurement["emulated"] is not False or measurement["process_arch"] != architecture:
                    raise AssertionError("The observed inference runner is not the authenticated native executable.")
                runner_handles.append(process)
                admitted = True
                child_observation["admitted"] = True
                runner_records.append({"executable": relative, **measurement})
            finally:
                if not admitted:
                    process.close()
        if not runner_records:
            raise AssertionError("No live native GGUF inference runner was observed; native runner acceptance is unproven.")
        checked("One actual structured JSON inference passed through the adapter; loaded model and native runner measured",
                requests=1, native_runners=len(runner_records), authenticated_os_console_helpers=len(helper_records))
        # Stop with the model still loaded. Windows may deny deletion of mapped
        # GGUF files, and this sequence also exercises real owned runner cleanup.
        loaded_before_stop = manager._http("GET", "/api/ps").get("models", [])
        if (len(loaded_before_stop) != 1 or loaded_before_stop[0].get("name") != model_name
                or loaded_before_stop[0].get("digest") != installed.get("digest")
                or not all(process.alive() for process in runner_handles)):
            raise AssertionError("The exact test model and native runner did not remain loaded until explicit stop.")
        receipt["loaded_model_before_stop"] = {key: loaded_before_stop[0].get(key)
                                               for key in ("name", "digest", "size", "size_vram", "context_length")}
        manager.stop()
        require_exited([*server_handles, *runner_handles, *helper_handles], "An owned native server, loaded inference runner or OS console helper")
        if owned_servers[-1].poll() is None or not closed_port():
            raise AssertionError("Stopping the loaded runtime did not terminate its server and close the port.")
        checked("Explicit stop terminated the loaded native runner, owned server and authenticated OS console helpers; retained process handles and closed port verified")
        manager.close()
        open_manager(store)
        run_job("start", {})
        receipt["restart_after_inference"] = check_serving()
        persisted = manager.status()["models"]
        if len(persisted) != 1 or persisted[0].get("name") != model_name or persisted[0].get("digest") != installed.get("digest"):
            raise AssertionError("The exact imported model did not survive reopening the manager.")
        if manager._http("GET", "/api/ps").get("models"):
            raise AssertionError("Reopening without an inference request unexpectedly loaded a model.")
        checked("The imported model and authenticated runtime persisted across a fresh manager and native server")
        settings = store.get()
        settings["profiles"] = [item for item in settings["profiles"] if item["id"] != identity]
        settings["roles"] = {role: value for role, value in settings["roles"].items() if value != identity}
        store.save(settings)
        run_job("delete", {"model": model_name})
        if manager.status()["models"] or manager._http("HEAD", "/api/blobs/sha256:" + TEST_MODEL["sha256"])["exists"] or blob.exists():
            raise AssertionError("The vendor delete API did not remove the isolated model and GGUF blob.")
        checked("Test-only model unselected and deleted through the vendor API; inventory and GGUF blob absence verified")
        manager.close()
        require_exited([*server_handles, *runner_handles, *helper_handles], "An owned native runtime process or authenticated OS console helper")
        if owned_servers[-1].poll() is None or manager.process is not None or not closed_port():
            raise AssertionError("Application shutdown did not terminate the restarted server and close its port.")
        checked("Application shutdown terminated every observed owned process and closed its loopback port")
        if paired_control:
            from scripts.paired_ollama import verify_paired
            extra = receipt["paired_control"] = {"passed": False}
            verify_paired(data_dir, model_path, port, runtime["archive_sha256"], remaining, extra,
                          prepared=receipt["paired_installation"])
            receipt["connection_and_guide_inference_requests"] = receipt["inference_requests"] + extra["inference_responses"]
            checked("Paired control postconditions verified on native Ollama",
                    operations=len(extra["verified"]), additional_inferences=extra["inference_responses"])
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
                    raise RuntimeError("Provisioning did not stop in time; runtime folder retained")
            except Exception as exc:
                receipt.update(passed=False, cleanup_error=str(exc))
        try:
            # taskkill can return before every terminating child has signalled
            # its retained process handle. Observe the same bounded exit window
            # on failed gates before diagnosing an orphan or emergency cleanup.
            try:
                require_exited([*server_handles, *runner_handles, *helper_handles], "An observed runtime process or OS console helper during cleanup")
            except AssertionError as exc:
                receipt.update(passed=False, cleanup_error=str(exc))
            receipt["owned_servers_exited"] = all(process.poll() is not None for process in owned_servers)
            receipt["owned_runners_exited"] = all(not process.alive() for process in runner_handles)
            receipt["owned_os_helpers_exited"] = all(not process.alive() for process in helper_handles)
            if not receipt["owned_servers_exited"] or not receipt["owned_runners_exited"] or not receipt["owned_os_helpers_exited"]:
                receipt.update(passed=False, cleanup_error="An owned server, loaded runner or authenticated OS console helper remained alive; runtime folder retained")
                # This cannot turn a failed product cleanup into a passing gate.
                # Only previously authenticated children have retained handles
                # with termination rights; a recycled PID is never targeted.
                for process in [*runner_handles, *helper_handles]:
                    if process.alive():
                        receipt["emergency_child_cleanup_used"] = True
                        process.emergency_terminate()
        except Exception as exc:
            receipt.update(passed=False, cleanup_error=str(exc))
        finally:
            # child_handles also includes any opened observations not yet
            # admitted when another child failed. They are closed, never
            # terminated; only authenticated owned helpers/runners may be.
            for process in [*server_handles, *child_handles]:
                process.close()
        if manager and not receipt["passed"]:
            receipt["runtime_failure_diagnostics"] = runtime_failure_diagnostic(manager.directory)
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
    parser.add_argument("--model-file", type=Path, help="Optional cache of the exact official test GGUF; checksum and length are still verified.")
    parser.add_argument("--allow-wow64-controller", action="store_true", help="Test an x86 control process on x64 Windows while still requiring native x64 inference processes")
    parser.add_argument("--paired-control", action="store_true",
                        help="Also test paired Control calls with the same disposable native Windows runtime.")
    args = parser.parse_args()
    if args.paired_control and args.allow_wow64_controller:
        parser.error("Paired control requires a native 64-bit Windows controller.")
    if not 120 <= args.timeout_seconds <= 3600:
        parser.error("The native runtime acceptance budget must be between 120 and 3600 seconds.")
    # Read-only workflow token, removed before any runtime or verifier child.
    # Ordinary application startup never reads this test-harness variable.
    metadata_token = os.environ.pop("GETITTAXED_TEST_GITHUB_TOKEN", None) or None
    receipt = verify(args.data_dir, args.evidence, args.timeout_seconds, args.model_file,
                     release_metadata_token=metadata_token, allow_wow64_controller=args.allow_wow64_controller,
                     paired_control=args.paired_control)
    print(json.dumps(receipt), flush=True)
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
