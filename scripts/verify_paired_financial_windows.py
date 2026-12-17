"""Optional synthetic Qwen3 4B financial trial through paired Windows Control.

Run in its own CI process. Only official provisioning is online. No endpoint,
weights, plan, API credential, workbook or existing application profile can
be chosen. This receipt never substitutes for the native smoke, a ChatGPT
Desktop session, a customer audit or a release assessment.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from getittaxed.architecture import architecture_info
from getittaxed.config import DEFAULTS
from getittaxed.local_models import LocalModelManager
from getittaxed.service import Application
from scripts.financial_local_model import (INFERENCE, LIMITS as BASE_LIMITS, MODELS, DiagnosticError,
                                           accepted, audit_evidence, require)
from scripts.paired_ollama import Trial, closed, offline
from scripts.source_identity import capture, require_current, sha256
from scripts.verify_managed_runtime import controller_execution
from scripts.windows_process_probe import SOURCES, observe_descendant_processes, verify_console_host


PIN = MODELS["qwen3-4b"]
MODEL = "getittaxed-paired-financial:qwen3-4b"
# Give the larger model the application's normal full-run window. The
# unchanged per-request, task, call, token and repair ceilings still apply.
LIMITS = {**BASE_LIMITS, "run_timeout_seconds": max(BASE_LIMITS["run_timeout_seconds"],
                                                  DEFAULTS["run_timeout_seconds"])}
MAX_TRIAL_SECONDS = 8100
INSTALL = "models.local.runtime.install"
SAMPLE = "models.acceptance.start"
REQUIRED = {INSTALL, "models.local.start", "models.local.import", "models.local.use",
            "models.local.status", SAMPLE, "run.details", "history.list", "models.local.stop"}


@contextmanager
def vendor_home(root):
    """Keep vendor state in this one disposable process, even on failure."""
    options = INFERENCE["extra_body"]["options"]
    values = {"HOME": str(root), "USERPROFILE": str(root), "OLLAMA_NO_CLOUD": "1",
              "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
              "OLLAMA_CONTEXT_LENGTH": str(options["num_ctx"]), "OMP_NUM_THREADS": str(options["num_thread"])}
    before = {name: os.environ.get(name) for name in values}
    try:
        os.environ.update(values)
        yield
    finally:
        for name, previous in before.items():
            if previous is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = previous


def provision(trial, model_path, host, result):
    """Use the authenticated installer. Only this step can contact the Internet."""
    manager, store = trial.manager, trial.app.store
    settings = store.get()
    require(not settings["profiles"] and not settings["roles"] and not settings["allow_remote_ai"]
            and not manager.state.get("runtime"), "profile_not_empty")
    result["phase"] = "install_official_runtime"
    # Trial.call enforces offline mode. Keep the online exception limited to
    # the paired installer, with its normal publisher checksum checks.
    ticket = trial.control.call("execute", {"operation": INSTALL, "parameters": {}})
    trial.receipt["calls"].append(INSTALL)
    manager.thread.join(timeout=trial.remaining())
    state = manager.status(probe=False)
    job = state["job"]
    require(not manager.thread.is_alive() and job["id"] == ticket["job_id"]
            and job["action"] == "runtime.install" and job["state"] == "completed"
            and not job.get("cleanup_error"), "runtime_install_failed")
    runtime = state["runtime"]
    require(runtime["origin"] == "official Ollama release" and runtime["publisher_checksum_supplied"] is True
            and runtime["platform"] == host["native_platform"] and runtime["files"]
            and re.fullmatch("[a-f0-9]{64}", runtime["archive_sha256"]), "runtime_provenance_failed")
    result["runtime"] = {k: runtime[k] for k in ("release_tag", "archive_sha256", "platform",
                                                "publisher_checksum_supplied", "origin")}
    trial.checked(INSTALL, **result["runtime"])
    result["phase"] = "download_pinned_gguf"
    manager._download(PIN["url"], model_path, PIN["sha256"], max_bytes=PIN["bytes"])
    require(model_path.stat().st_size == PIN["bytes"] and sha256(model_path) == PIN["sha256"],
            "gguf_pin_mismatch")
    offline(store.save({**settings, "network_mode": "offline", "allow_remote_ai": False}))
    return runtime


def validate_profile(settings, port):
    offline(settings)
    profile, = settings["profiles"]
    require(profile["model"] == MODEL and profile["managed_local"] is True
            and profile["protocol"] == "ollama" and profile["base_url"] == f"http://127.0.0.1:{port}"
            and "api_key" not in profile and profile["has_api_key"] is False
            and profile["credential_state"] == "missing"
            and settings["roles"] == dict.fromkeys(("planner", "verifier", "repair"), profile["id"]),
            "unapproved_provider")


def import_and_select(trial, model_path, port, result):
    result["phase"] = "import_pinned_gguf"
    imported = trial.job("import", model=MODEL, path=str(model_path))
    row, = trial.call("models.local.status")["models"]
    blob = trial.manager.directory / "models" / "blobs" / ("sha256-" + PIN["sha256"])
    expected = {"bytes": PIN["bytes"], "sha256": PIN["sha256"], "name": PIN["filename"]}
    require(imported["method"] == "gguf_import" and imported["model"] == row["name"] == MODEL
            and imported["files"] == [expected]
            and blob.is_file() and sha256(blob) == PIN["sha256"]
            and re.fullmatch("[a-f0-9]{64}", row["digest"]), "managed_model_mismatch")
    result["manifest_digest"] = row["digest"]
    trial.checked("models.local.import", blob_sha256=PIN["sha256"], model_digest=row["digest"])
    trial.call("models.local.use", model=MODEL)
    validate_profile(trial.app.store.get(), port)
    trial.checked("models.local.use", model=MODEL, managed_keyless_loopback=True)
    require(not trial.manager._http("GET", "/api/ps")["models"], "unexpected_prior_inference")


def collect_sample(trial, result):
    """Reconcile the paired result with the one run and its on-disk evidence."""
    result["phase"] = "paired_financial_sample"
    require(not trial.call("history.list")["runs"], "unexpected_audit_history")
    trial.sample(run_seconds=LIMITS["run_timeout_seconds"])
    saved, = trial.call("history.list")["runs"]
    audit = result["audit"] = audit_evidence(trial.app, saved["run_id"])
    sample = trial.receipt["sample"]
    result["bound_profile"] = sample.get("profile_match") is True
    require(sample["budget_seconds"] == LIMITS["run_timeout_seconds"]
            and saved["status"] == audit["status"] == sample["status"]
            and sample.get("independent_check") == audit["independent_check"]
            and sample.get("observed_responses") == len(audit["responses"])
            and trial.receipt["calls"].count(SAMPLE) == 1, "paired_result_mismatch")


def observe_loaded(trial, stack, server, runtime, host, result):
    result["phase"] = "verify_native_runner"
    loaded, = trial.manager._http("GET", "/api/ps")["models"]
    require(loaded["name"] == MODEL and loaded["digest"] == result["manifest_digest"]
            and trial.manager.process.pid == server.pid and server.alive(), "loaded_model_mismatch")
    result["loaded_model"] = {key: loaded.get(key) for key in ("name", "digest", "size", "context_length")}
    children = [stack.enter_context(item["process"]) for item in observe_descendant_processes(server)]
    root = Path(runtime["directory"]).resolve()
    files = {f["path"].casefold(): f["sha256"] for f in runtime["files"]}
    runners = result["native_runners"] = []
    helpers = result["os_helpers"] = []
    for process in children:
        image = process.image_path()
        measurement = process.measure(image, host)
        if not image.is_relative_to(root):
            observation = {}
            verify_console_host(process, host, measurement, timeout_seconds=trial.remaining(),
                                observation=observation)
            helpers.append({"image": image.name, "signature": observation, "process": measurement})
            continue
        relative = image.relative_to(root).as_posix()
        require(measurement["emulated"] is False and measurement["process_arch"] == host["native_arch"]
                and measurement["executable_sha256"] == files.get(relative.casefold()),
                "unverified_runtime_child")
        runners.append({"image": relative, **measurement})
    require(runners, "missing_native_inference_runner")
    return children


def claim_supported(result):
    paired = result["paired_control"]
    return bool(result["isolated_runtime_removed"] and result["owned_runtime_stopped"]
                and REQUIRED <= set(paired["calls"]) and REQUIRED <= set(paired["completed"])
                and paired["sample"]["passed"] is True and result["audit"]["responses"]
                and all(row["protocol"] == "ollama" for row in result["audit"]["responses"])
                and accepted(result))


def exercise(app, source, port, host, remaining, result):
    trial = Trial(app, source, remaining, result["paired_control"])
    model_path = source / PIN["filename"]
    runtime = provision(trial, model_path, host, result)
    result["phase"] = "start_managed_server"
    with ExitStack() as stack:
        server, models = trial.start(stack, host, port, runtime)
        result["server"] = trial.receipt["verified"]["models.local.start"]
        require(not models, "unexpected_existing_models")
        import_and_select(trial, model_path, port, result)
        collect_sample(trial, result)
        children = observe_loaded(trial, stack, server, runtime, host, result)
        result["phase"] = "stop_and_check_history"
        trial.stop(port, [server, *children])
    entries = trial.call("control.log", limit=200)["entries"]
    trial.receipt["completed"] = sorted({row["operation"] for row in entries if row["event"] == "completed"})
    trial.receipt["inference_responses"] = len(result["audit"]["responses"])


def run(result, timeout, token):
    host = architecture_info()
    require(os.name == "nt" and controller_execution(host) == "native", "requires_native_windows_x64_or_arm64")
    result.update(host=host, platform=host["native_platform"], controller_execution_mode="native")
    identity = capture()
    commit = os.environ.get("GITHUB_SHA", identity["git_head"])
    require(identity["git_head"] == commit, "source_commit_mismatch")
    result.update(commit=commit, source_bundle_sha256=identity["bundle_sha256"], run=os.environ.get("GITHUB_RUN_ID"))
    deadline = time.monotonic() + timeout

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("Financial trial deadline reached.")
        return seconds

    with tempfile.TemporaryDirectory(prefix="paired-financial-") as directory, vendor_home(directory):
        root = Path(directory).resolve()
        source = root / "input"
        source.mkdir()
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        app = Application(root / "state", recover=False)
        try:
            app.store.save({**DEFAULTS, **LIMITS, "network_mode": "online", "allow_remote_ai": False})
            if token:
                previous = app.local_models
                previous.close()
                app.local_models = LocalModelManager(app.data_dir, app.store.get, emit=app.emit,
                    settings_saver=app.store.save, ownership_factory=previous.ownership_factory,
                    release_metadata_token=token)
            manager = app.local_models
            manager.configure_endpoint(f"http://127.0.0.1:{port}")
            timer = threading.Timer(remaining(), manager.cancelled.set)
            timer.daemon = True
            timer.start()
            try:
                exercise(app, source, port, host, remaining, result)
            finally:
                timer.cancel()
        finally:
            app.shutdown()
            worker = app.local_models.thread
            if worker and worker.is_alive():
                worker.join(timeout=45)
            result["owned_runtime_stopped"] = bool(not app.active and app.local_models.process is None
                and closed(port) and (not worker or not worker.is_alive())
                and result["paired_control"].get("verified", {}).get("models.local.stop", {}).get("port_closed"))
    result["isolated_runtime_removed"] = not root.exists()
    remaining()
    require_current(identity, commit=commit)
    result["phase"] = "evaluated"
    paired = result["paired_control"]
    result["passed"] = paired["passed"] = claim_supported(result)
    if result["passed"]:
        paired["stage"] = "complete"
        paired["verified"][SAMPLE] = {key: paired["sample"][key] for key in
                                      ("mode", "status", "completed_roles", "verified_cells", "reports")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=MAX_TRIAL_SECONDS,
                        help="Outer deadline including provisioning and cleanup, in seconds.")
    args = parser.parse_args()
    if not 120 <= args.timeout_seconds <= MAX_TRIAL_SECONDS or args.evidence.suffix != ".json":
        parser.error(f"Choose a fresh JSON receipt and a budget of 120 to {MAX_TRIAL_SECONDS} seconds.")
    token = os.environ.pop("GETITTAXED_TEST_GITHUB_TOKEN", None) or None
    result = {"schema": 1, "kind": "optional_paired_native_windows_financial_qwen3_4b",
              "entry_point": "Control.call", "operation": SAMPLE, "desktop_transport_tested": False,
              "synthetic_only": True, "chatgpt_ui_tested": False, "customer_financial_acceptance": False,
              "product_defaults_changed": False, "remote_ai_allowed": False, "authored_audit_plan_used": False,
              "model": PIN, "limits": LIMITS, "inference_settings": INFERENCE,
              "outer_timeout_seconds": args.timeout_seconds,
              "process_measurement_sources": SOURCES, "passed": False, "phase": "preflight",
              "started_utc": datetime.now(timezone.utc).isoformat(), "paired_control": {"passed": False}}
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    with args.evidence.open("x", encoding="utf-8") as output:
        try:
            run(result, args.timeout_seconds, token)
        except DiagnosticError as error:
            result["error"] = str(error)
        except Exception as error:
            # Do not export arbitrary messages, endpoints, prompts or credential data.
            result["error_type"] = type(error).__name__
        finally:
            result["finished_utc"] = datetime.now(timezone.utc).isoformat()
            json.dump(result, output, indent=2, sort_keys=True, allow_nan=False)
            output.write("\n")
    print(json.dumps({key: result[key] for key in ("platform", "phase", "passed", "error", "error_type")
                      if key in result}), flush=True)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
