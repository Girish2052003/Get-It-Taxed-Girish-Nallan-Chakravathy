"""Exact-source Windows diagnostic for quiet host learning and the native GUI.

This never publishes a package or substitutes for the release's installed gates.
Only fresh synthetic workspaces are used. The first host request waits with its
input pipe open and without a polling request that could accidentally unblock a
child which inherited that pipe.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
MAX_MESSAGE_BYTES = 2 * 1024 * 1024
MAX_LOG_BYTES = 256 * 1024


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def error_receipt(error):
    # These probes contain synthetic data only. Do not retain raw child stderr.
    return {"type": type(error).__name__, "message": str(error)[:2000]}


class Log:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.bytes = 0
        self.lock = threading.Lock()

    def __call__(self, event, **values):
        line = json.dumps({"at": datetime.now(timezone.utc).isoformat(), "event": event, **values},
                          sort_keys=True, ensure_ascii=True) + "\n"
        encoded = line.encode("utf-8")
        with self.lock:
            if self.bytes + len(encoded) <= MAX_LOG_BYTES:
                with self.path.open("ab") as stream:
                    stream.write(encoded)
                self.bytes += len(encoded)


def source_identity(expected_sha):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True, timeout=10).strip()
    head = git("rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", expected_sha):
        raise ValueError("The requested source commit must be a complete Git SHA.")
    dirty = git("status", "--porcelain", "--", "engine", "desktop", "scripts", "packaging",
                ".github", ".gitattributes", "pyproject.toml")
    files = {path.relative_to(ROOT / "engine/getittaxed").as_posix(): sha256(path)
             for path in sorted((ROOT / "engine/getittaxed").rglob("*.py"))}
    return {"git_head": head, "git_tree": git("rev-parse", "HEAD^{tree}"),
              "matches_expected_commit": head == expected_sha,
              "source_dirty": bool(dirty), "hash_format": "raw-file-bytes",
              "engine_files_sha256": files, "harness_sha256": sha256(__file__)}


def validate_package(package, source, expected_platform):
    engine = package / "app/engine"
    files = {path.relative_to(engine / "getittaxed").as_posix(): sha256(path)
             for path in sorted((engine / "getittaxed").rglob("*.py"))}
    if files != source["engine_files_sha256"]:
        raise ValueError("The bundled engine's exact Python file population differs from the checkout.")
    if (engine / "getittaxed/release-platform.txt").read_text(encoding="ascii").strip() != expected_platform:
        raise ValueError("The bundled platform marker does not match the diagnostic matrix.")
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("platform") != expected_platform:
        raise ValueError("The package manifest does not match the diagnostic matrix.")
    anchors = ("app/engine/python.exe", "app/GetItTaxed.Desktop.exe", "app/GetItTaxed.Desktop.dll")
    for name in anchors:
        if manifest.get("files", {}).get(name) != sha256(package / name):
            raise ValueError("A packaged runtime or desktop anchor differs from its manifest.")
    return {"platform": expected_platform, "version": manifest["version"],
            "engine_source_population_matches": True, "manifest_sha256": sha256(manifest_path),
            "launcher_sha256": sha256(package / "GetItTaxed.Launcher.exe"),
            "anchors": {name: manifest["files"][name] for name in anchors}}


def stop_owned_process(process, log):
    if process.poll() is not None:
        return
    log("process_cleanup", pid=process.pid)
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                       creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    else:
        import signal
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def require_learning(value, expected_algorithms=None):
    checks = value.get("checks")
    algorithms = value.get("algorithms_executed")
    if (value.get("status") != "passed" or value.get("synthetic") is not True
            or value.get("client_training_changed") is not False
            or not isinstance(checks, dict) or not checks or any(passed is not True for passed in checks.values())
            or not isinstance(algorithms, list) or not algorithms or len(set(algorithms)) != len(algorithms)
            or len(value.get("domains", [])) != 12):
        raise ValueError("The full isolated learning lifecycle did not pass all its declared checks.")
    if expected_algorithms is not None and set(algorithms) != set(expected_algorithms):
        raise ValueError("The learning probe did not execute the complete bundled algorithm catalogue.")


def quiet_host(python, engine, workspace, timeout, log, expected_version=None):
    workspace.mkdir(parents=True, exist_ok=False)
    result = {"passed": False, "stdin_kept_open": False,
              "requests_during_demo_wait": 0, "raw_stderr_retained": False}
    process = None
    messages = queue.Queue(maxsize=64)
    reader_errors = []
    stderr = {"bytes": 0, "sha256": hashlib.sha256()}
    threads = []
    sent_requests = 0
    started = time.monotonic()
    try:
        process = subprocess.Popen([str(python), "-B", "-X", "utf8", "-u", "-m", "getittaxed",
                                    "host", "--data-dir", str(workspace)], cwd=engine,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8", errors="strict",
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                                   start_new_session=os.name != "nt")
        log("quiet_host_started", pid=process.pid, input="open-pipe", background_requests=False)

        def read_stdout():
            try:
                while True:
                    line = process.stdout.readline(MAX_MESSAGE_BYTES + 1)
                    if not line:
                        break
                    if len(line.encode("utf-8")) > MAX_MESSAGE_BYTES or not line.endswith("\n"):
                        raise ValueError("The host emitted an oversized or incomplete protocol line.")
                    value = json.loads(line)
                    if not isinstance(value, dict):
                        raise ValueError("The host emitted a non-object protocol message.")
                    messages.put(value, timeout=.5)
            except Exception as error:
                reader_errors.append(error_receipt(error))

        def drain_stderr():
            try:
                while chunk := process.stderr.read(4096):
                    encoded = chunk.encode("utf-8")
                    stderr["bytes"] += len(encoded)
                    stderr["sha256"].update(encoded)
            except Exception as error:
                reader_errors.append({"stream": "stderr", "type": type(error).__name__})

        threads = [threading.Thread(target=target, daemon=True) for target in (read_stdout, drain_stderr)]
        for thread in threads:
            thread.start()

        def request(identity, method, deadline_seconds):
            nonlocal sent_requests
            process.stdin.write(json.dumps({"id": identity, "method": method, "params": {}}) + "\n")
            process.stdin.flush()
            sent_requests += 1
            log("request_sent", id=identity, method=method)
            deadline = time.monotonic() + deadline_seconds
            while time.monotonic() < deadline:
                if reader_errors:
                    raise ValueError("The host protocol reader failed: " + json.dumps(reader_errors))
                try:
                    message = messages.get(timeout=min(.1, max(.001, deadline - time.monotonic())))
                except queue.Empty:
                    if process.poll() is not None:
                        raise RuntimeError("The host exited before answering its request.")
                    continue
                if message.get("id") != identity:
                    log("other_message", response_id=message.get("id"), protocol_event=message.get("event"))
                    continue
                log("response_received", id=identity, ok=message.get("ok"))
                if message.get("ok") is not True or not isinstance(message.get("result"), dict):
                    error = message.get("error", {})
                    raise RuntimeError(str(error.get("code", "host_error")) + ": " + str(error.get("message", "No result"))[:1600])
                return message["result"]
            raise TimeoutError("The quiet host did not answer " + method + " within its bounded deadline.")

        try:
            # Do not send hello, status, a newline, or an activity heartbeat here.
            result["learning"] = request("quiet-learning", "intelligence.demo", timeout)
            require_learning(result["learning"])
            result["learning_passed_before_next_input"] = True
        except Exception as error:
            result["learning_error"] = error_receipt(error)
            log("quiet_learning_failed", **result["learning_error"])
        result["stdin_open_after_demo_wait"] = not process.stdin.closed
        result["stdin_kept_open"] = result["stdin_open_after_demo_wait"]
        result["requests_during_demo_wait"] = sent_requests
        try:
            result["hello_after_learning"] = request("transport-after-learning", "hello", 20)
            if result["hello_after_learning"].get("protocol") != 1:
                raise ValueError("The host returned an incompatible protocol after learning.")
            if expected_version is not None and result["hello_after_learning"].get("version") != expected_version:
                raise ValueError("The host version does not match the checked package manifest.")
            result["transport_survived"] = True
            catalogue = request("catalogue-after-learning", "intelligence.algorithms", 30)
            builtin = [item["id"] for item in catalogue.get("algorithms", []) if item.get("backend") == "builtin"]
            result["bundled_algorithms"] = builtin
            if result.get("learning_passed_before_next_input"):
                require_learning(result["learning"], builtin)
                result["complete_catalogue_executed"] = True
        except Exception as error:
            result["transport_error"] = error_receipt(error)
            log("after_learning_transport_failed", **result["transport_error"])
        process.stdin.close()
        try:
            result["host_exit_code"] = process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            result["shutdown_error"] = {"type": "TimeoutError", "message": "The host did not stop after protocol input closed."}
        result["passed"] = (result.get("learning_passed_before_next_input") is True
                            and result["stdin_kept_open"] and result["requests_during_demo_wait"] == 1
                            and result.get("transport_survived") is True
                            and result.get("complete_catalogue_executed") is True
                            and result.get("host_exit_code") == 0)
    except Exception as error:
        result["error"] = error_receipt(error)
        log("quiet_host_failed", **result["error"])
    finally:
        if process is not None:
            try:
                stop_owned_process(process, log)
            except Exception as error:
                result["cleanup_error"] = error_receipt(error)
                result["passed"] = False
        for thread in threads:
            thread.join(timeout=1)
        result["reader_errors"] = reader_errors
        result["stderr"] = {"bytes": stderr["bytes"], "sha256": stderr["sha256"].hexdigest()}
        result["duration_seconds"] = round(time.monotonic() - started, 3)
        result["stream_readers_stopped"] = all(not thread.is_alive() for thread in threads)
        if reader_errors or not result["stream_readers_stopped"]:
            result["passed"] = False
        if process is not None:
            # Closing a stream while another thread owns its blocking read can
            # itself hang. A failed drain remains an explicit diagnostic failure.
            streams = [process.stdin]
            streams.extend(stream for stream, thread in zip((process.stdout, process.stderr), threads)
                           if not thread.is_alive())
            for stream in streams:
                if stream is not None and not stream.closed:
                    stream.close()
    return result


def native_gui(package, workspace, timeout, log, expected_algorithms):
    workspace.mkdir(parents=True, exist_ok=False)
    result = {"passed": False, "real_packaged_launcher": True, "synthetic_only": True}
    process = None
    started = time.monotonic()
    try:
        process = subprocess.Popen([str(package / "GetItTaxed.Launcher.exe"), "--integration-test", str(workspace)],
                                   cwd=package, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        log("native_gui_started", pid=process.pid)
        result["exit_code"] = process.wait(timeout=timeout)
        failure = workspace / "desktop-health-failed.txt"
        if failure.exists():
            with failure.open("r", encoding="utf-8") as stream:
                result["failure"] = stream.read(4096)
        receipt = workspace / "desktop-integration.json"
        if result["exit_code"] != 0 or not receipt.is_file() or failure.exists():
            raise RuntimeError("The packaged native GUI integration did not pass; inspect its retained failure receipt.")
        if receipt.stat().st_size > MAX_MESSAGE_BYTES:
            raise ValueError("The native GUI receipt exceeds the diagnostic size budget.")
        value = json.loads(receipt.read_text(encoding="utf-8"))
        bindings = value.get("windows_form_bindings", {})
        learning = bindings.get("learning", {})
        adaptive = bindings.get("adaptive_workspace", {})
        if (value.get("private_engine_handshake") is not True
                or bindings.get("displayed_native_wpf_window") is not True
                or bindings.get("rejected_completed_recheck_refreshes_current_reports") is not True
                or learning.get("statistical_model_learning_tested") is not True
                or adaptive.get("passed") is not True):
            raise ValueError("The GUI receipt did not establish the History, full learning, and adaptive workspace gates.")
        require_learning(learning.get("isolated_fit_predict_evaluate_promote_rollback", {}), expected_algorithms)
        result.update(passed=True, desktop_receipt_sha256=sha256(receipt),
                      history_recheck_passed=True, full_learning_passed=True, adaptive_workspace_passed=True,
                      desktop_architecture=value.get("desktop_architecture"))
    except Exception as error:
        result["error"] = error_receipt(error)
        log("native_gui_failed", **result["error"])
    finally:
        if process is not None:
            try:
                stop_owned_process(process, log)
            except Exception as error:
                result["cleanup_error"] = error_receipt(error)
                result["passed"] = False
        result["duration_seconds"] = round(time.monotonic() - started, 3)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-root", type=Path, default=ROOT / "artifacts/package")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-source-sha", required=True)
    parser.add_argument("--expected-platform", choices=("win-x64", "win-arm64", "win-x86"), required=True)
    parser.add_argument("--capture-source-only", action="store_true")
    parser.add_argument("--host-timeout", type=int, default=180)
    parser.add_argument("--gui-timeout", type=int, default=300)
    args = parser.parse_args(argv)
    if not 30 <= args.host_timeout <= 600 or not 60 <= args.gui_timeout <= 600:
        parser.error("Host and GUI timeouts must remain within their declared diagnostic bounds.")
    output, package = args.output.resolve(), args.package_root.resolve()
    output.mkdir(parents=True, exist_ok=True)
    log = Log(output / "diagnostic.log.jsonl")
    receipt = {"schema": 1, "kind": "windows-quiet-learning-and-native-gui-diagnostic", "passed": False,
               "publishes_release": False, "release_gates_replaced": False,
               "started_at": datetime.now(timezone.utc).isoformat(), "platform": args.expected_platform,
               "expected_source_sha": args.expected_source_sha}
    destination = output / ("source.json" if args.capture_source_only else "diagnostic.json")
    write_json(destination, receipt)
    try:
        receipt["source"] = source_identity(args.expected_source_sha)
        if not receipt["source"]["matches_expected_commit"] or receipt["source"]["source_dirty"]:
            raise ValueError("The diagnostic requires the exact requested commit with a clean source checkout; generated artifacts are excluded.")
        if args.capture_source_only:
            receipt["source_verified"] = True
            log("source_recorded", commit=args.expected_source_sha)
            return 0
        if os.name != "nt":
            raise RuntimeError("The full native GUI diagnostic must run on its declared Windows runner.")
        receipt["package"] = validate_package(package, receipt["source"], args.expected_platform)
        write_json(destination, receipt)
        receipt["quiet_host"] = quiet_host(package / "app/engine/python.exe", package / "app/engine",
                                           output / "host", args.host_timeout, log, receipt["package"]["version"])
        write_json(destination, receipt)
        # The GUI runs independently even if the quiet-host case fails, so a
        # single diagnostic preserves both outcomes without changing either gate.
        receipt["native_gui"] = native_gui(package, output / "gui", args.gui_timeout, log,
                                           receipt["quiet_host"].get("bundled_algorithms"))
        receipt["passed"] = receipt["quiet_host"]["passed"] and receipt["native_gui"]["passed"]
        return 0 if receipt["passed"] else 1
    except Exception as error:
        receipt["error"] = error_receipt(error)
        log("diagnostic_failed", **receipt["error"])
        return 1
    finally:
        receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
        write_json(destination, receipt)
        print(json.dumps({"receipt": str(destination), "passed": receipt["passed"],
                          "source_only": args.capture_source_only}, sort_keys=True))


if __name__ == "__main__":
    raise SystemExit(main())
