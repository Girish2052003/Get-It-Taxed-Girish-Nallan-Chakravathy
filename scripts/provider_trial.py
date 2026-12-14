"""One real loopback llama.cpp trial against a separate, fixed R11 checkout.

No caller-supplied server, prompts, model files, plans or client data are accepted.
Only the application's built-in synthetic financial acceptance run is measured.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

R11 = "3eb3f30149700798e212e35a6c8051597cd58eca"
BUNDLE = "7a220ca23b800641a3fa4d523cff05b24a591140567987b0d604c8de24e1e87d"
ARCHIVE = "59087e9af2e630a53bc41949c297b69a34d8c2b5aa6b60e1aa1fe11804d0a76b"
SERVER = "fda6b60b616156b6a8c8b1c151de6388121932b241bbd18f47e2fcfdbd9de141"
# Immutable Qwen release. Checked against the Git LFS pointer and the
# revision-specific download metadata. The downloaded bytes must match too.
STOCK_MODEL = {
    "repository": "Qwen/Qwen3-8B-GGUF", "revision": "7c41481f57cb95916b40956ab2f0b139b296d974",
    "filename": "Qwen3-8B-Q4_K_M.gguf",
    "url": "https://huggingface.co/Qwen/Qwen3-8B-GGUF/resolve/7c41481f57cb95916b40956ab2f0b139b296d974/Qwen3-8B-Q4_K_M.gguf",
    "sha256": "d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785",
    "bytes": 5027783488, "test_only": True, "app_default": False,
}
HOST = "127.0.0.1"
ROLES = dict.fromkeys(("planner", "verifier", "repair"), "trial")
INFERENCE = {
    "protocol": "openai_chat", "temperature": 0, "max_output_tokens": 8192,
    "token_limit_parameter": "max_tokens", "timeout_seconds": 720,
    "capabilities": {"structured_output": True, "reasoning_efforts": []},
    "extra_body": {"seed": 42, "chat_template_kwargs": {"enable_thinking": False}},
}
NATIVE = ["-ngl", "0", "-np", "1", "-t", "4", "-c", "32768", "--jinja", "--reasoning", "off"]


class Rejection(Exception):
    """Fixed diagnostic codes only."""


def check(ok, code):
    if not ok:
        raise Rejection(code)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def clean_subject(project):
    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=project, text=True).strip()

    check(git("rev-parse", "HEAD") == R11 and not git("status", "--porcelain"), "wrong_or_dirty_subject")


def runtime_pins(project):
    def saved(name):
        return json.loads((project / "docs" / "validation" / name).read_text())["runtime"]

    archive = saved("local-inference-0.3.0.json")
    binary = saved("local-decoder-contract-0.3.0.json")
    check(archive["binary_tag"] == binary["tag"] == "b12977"
          and archive["sha256"] == ARCHIVE and binary["binary_sha256"]["llama-server"] == SERVER
          and binary["commit"] == "1579b0254", "runtime_pins")
    return archive, binary


def download(url, path, size, expected):
    subprocess.run(["/usr/bin/curl", "-q", "--fail", "--silent", "--location", "--proto", "=https",
                    "--proto-redir", "=https", "--max-redirs", "10", "--retry", "2", "--max-time", "420",
                    "--max-filesize", str(size), "-o", str(path), url], check=True, timeout=520)
    check(path.stat().st_size == size and digest(path) == expected, "download_integrity")


def setup(root, result):
    archive, binary = result["archive"], result["runtime"]
    path = root / "runtime.tar.gz"
    result["phase"] = "download_runtime"
    download(archive["source_url"], path, archive["bytes"], ARCHIVE)
    result["verified_runtime_archive_sha256"] = ARCHIVE
    result["phase"] = "verify_runtime"
    runtime = root / "runtime"
    runtime.mkdir()
    with tarfile.open(path, "r:gz") as bundle:
        bundle.extractall(runtime, filter="data")
    exe, = runtime.rglob("llama-server")
    for filename, pin in binary["binary_sha256"].items():
        target, = runtime.rglob(filename)
        check(digest(target) == pin, "native_runtime_hash")
    env = {**os.environ, "LD_LIBRARY_PATH": str(exe.parent)}
    version = subprocess.run([str(exe), "--version"], env=env, capture_output=True, text=True,
                             timeout=30, check=True)
    check("build 12977, commit 1579b0254" in version.stdout + version.stderr, "server_version")
    result["native_build_verified"] = True
    result["phase"] = "download_weights"
    model = result["model"]
    weights = root / model["filename"]
    download(model["url"], weights, model["bytes"], model["sha256"])
    result["verified_gguf_blob_sha256"] = model["sha256"]
    return exe, weights, env


def request(port, path):
    conn = http.client.HTTPConnection(HOST, port, timeout=5)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status == 200:
            return json.loads(response.read(1_000_000))
        return {}
    finally:
        conn.close()


def wait_ready(server, port):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        check(server.poll() is None, "native_process_exited")
        try:
            if request(port, "/health").get("status") == "ok":
                return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(.5)
    raise Rejection("native_health_timeout")


def listener_owned(pid, port):
    sockets = set()
    for fd in (Path("/proc") / str(pid) / "fd").iterdir():
        try:
            sockets.add(os.readlink(fd))
        except FileNotFoundError:
            pass
    for line in Path("/proc/net/tcp").read_text().splitlines()[1:]:
        fields = line.split()
        if (fields[1] == f"0100007F:{port:04X}" and fields[3] == "0A"
                and f"socket:[{fields[9]}]" in sockets):
            return True
    return False


def observe(server, port, exe, weights, alias, host):
    from scripts.verify_managed_runtime_posix import measured_process

    check(server.poll() is None and listener_owned(server.pid, port), "unowned_listener")
    identity = measured_process(server.pid, exe, host)
    check(identity["process_arch"] == "x64" and identity["executable_sha256"] == SERVER, "wrong_live_executable")
    mapped = Path(f"/proc/{server.pid}/maps").read_text().splitlines()
    info = weights.stat()
    # Check the model's actual kernel mapping, not just the requested name.
    check(any(line.endswith(" " + str(weights)) and int(line.split()[4]) == info.st_ino
              for line in mapped), "model_not_mapped")
    check([entry["id"] for entry in request(port, "/v1/models")["data"]] == [alias], "wrong_served_alias")
    return {**identity, "loopback_listener_owned": True, "gguf_inode_mapped": True, "alias": alias}


def bind(app, alias, port):
    from getittaxed.config import DEFAULTS
    from scripts.financial_local_model import LIMITS

    profile = {"id": "trial", "name": "Local CPU trial", "model": alias,
               "base_url": f"http://{HOST}:{port}/v1", **INFERENCE}
    app.store.save({**DEFAULTS, **LIMITS, "network_mode": "offline", "allow_remote_ai": False,
                    "profiles": [profile], "roles": ROLES})
    expected = app.store.get()
    saved, = expected["profiles"]
    check(expected["roles"] == ROLES and not saved["has_api_key"]
          and expected["network_mode"] == "offline" and not expected["allow_remote_ai"]
          and all(saved[k] == v for k, v in profile.items())
          and all(expected[k] == v for k, v in LIMITS.items()), "profile_not_bound")
    return expected


def financial(app, expected, result):
    from scripts.financial_local_model import LIMITS, audit_evidence, score_saved

    result["phase"] = "stock_financial_audit"
    run_id = app.dispatch("models.acceptance.start", {})["run_id"]
    deadline = time.monotonic() + LIMITS["run_timeout_seconds"] + 45
    while app.dispatch("audit.status", {"run_id": run_id})["invocation_active"]:
        if time.monotonic() >= deadline:
            app.cancel(run_id)
            raise Rejection("audit_supervisor_timeout")
        time.sleep(.5)
    result["phase"] = "independent_saved_report_checks"
    audit = result["audit"] = audit_evidence(app, run_id)
    record = app.record(run_id)
    check(audit["independent_check"] == score_saved(record), "saved_scores_changed")
    check(all(record["settings"][k] == expected[k] for k in ("roles", "profiles", "network_mode",
                                                           "allow_remote_ai", *LIMITS))
          and not record["configuration_revisions"] and app.store.get() == expected, "profile_changed")
    result["bound_profile"] = True
    result["model_response_observed"] = any(
        item["protocol"] == "openai_chat" and item["usage"].get("output_tokens", 0) > 0
        for item in audit["responses"])


def gates(result):
    # R11's accepted() checks the Ollama protocol. Keep each financial gate and
    # require the actual Chat Completions protocol for this independent server.
    from scripts.financial_local_model import LIMITS

    audit = result["audit"]
    events = audit["responses"]
    completed = {e["role"] for e in events if e["protocol"] == "openai_chat"
                 and e["completion_state"] == "complete" and e["usage"].get("output_tokens", 0) > 0}
    charges = audit["audit_budget"]
    stages = {p["phase"].split(":page:")[0] for p in audit["planning_attempts"]
              if p["accepted"] and not p["in_flight"] and 1 <= p["attempts"] <= 4}
    return {
        "runtime": bool(result["owned_runtime_stopped"] and result["native_build_verified"]
                        and result["server_before"] == result["server_after"]
                        and result["verified_runtime_archive_sha256"] == ARCHIVE
                        and result["verified_gguf_blob_sha256"] == result["model"]["sha256"]),
        "binding": bool(result["bound_profile"] and result["subject_unchanged"]),
        "status": audit["status"] == "verified",
        "saved_workbooks": audit["independent_check"]["passed"] is True,
        "stages": {"inventory", "inventory:blind", "plan"} <= stages,
        "chat": {"planner", "verifier"} <= completed and all(e["protocol"] == "openai_chat" for e in events),
        "budget": (charges.get("max_calls") == LIMITS["max_tool_calls"]
                   and charges.get("max_tokens") == LIMITS["max_tokens_per_run"]
                   and 0 < len(events) <= charges.get("calls", 0) <= LIMITS["max_tool_calls"]
                   and 0 < charges.get("reserved_tokens", 0) <= LIMITS["max_tokens_per_run"]),
    }


def exercise(root, alias, result, check_only):
    from getittaxed.service import Application

    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    app = Application(root / "state")
    server = None
    try:
        expected = bind(app, alias, port)
        if check_only:
            result["phase"] = "offline_profile_checked"
            return
        exe, weights, env = setup(root, result)
        result["phase"] = "launch_native_provider"
        server = subprocess.Popen([str(exe), "--host", HOST, "--port", str(port),
                                   "--alias", alias, "-m", str(weights), *NATIVE],
                                  cwd=root, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_ready(server, port)
        result["phase"] = "bind_native_provider"
        result["server_before"] = observe(server, port, exe, weights, alias, result["host"])
        financial(app, expected, result)
        result["phase"] = "verify_live_provider"
        result["server_after"] = observe(server, port, exe, weights, alias, result["host"])
        check(digest(weights) == result["model"]["sha256"], "changed_weights")
    finally:
        try:
            app.shutdown()
        finally:
            if server is not None:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)
                with socket.socket() as probe:
                    probe.settimeout(1)
                    result["owned_runtime_stopped"] = (server.poll() is not None and not app.active
                                                       and probe.connect_ex((HOST, port)) != 0)


def run(args, result):
    project = args.project.resolve(strict=True)
    clean_subject(project)
    sys.path[:0] = [str(project), str(project / "engine")]
    from scripts.source_identity import capture, require_current

    identity = capture(project)
    check(identity["git_head"] == R11 and identity["bundle_sha256"] == BUNDLE, "subject_bundle_mismatch")
    result["source"] = {key: identity[key] for key in ("git_head", "bundle_sha256")}
    result["archive"], result["runtime"] = runtime_pins(project)
    from getittaxed.architecture import architecture_info, matching_environment
    from scripts.financial_local_model import LIMITS
    import getittaxed.service
    import scripts.financial_local_model

    for module in (getittaxed.service, scripts.financial_local_model):
        check(Path(module.__file__).resolve().is_relative_to(project), "wrong_application_module")
    host = result["host"] = architecture_info()
    check(host["system"] == "Linux" and matching_environment(host, "linux-x64"), "linux_x64_required")
    result.update(model=STOCK_MODEL, limits=LIMITS, inference=INFERENCE, native_args=NATIVE)
    with tempfile.TemporaryDirectory(prefix="live-provider-") as directory:
        os.environ.clear()
        os.environ.update(PATH=os.defpath, LANG="C.UTF-8", HOME=directory, TMPDIR=directory,
                          PYTHONPATH=str(project / "engine"), PYTHONDONTWRITEBYTECODE="1",
                          LD_LIBRARY_PATH=str(Path(sys.base_prefix) / "lib"), OMP_NUM_THREADS="4")
        tempfile.tempdir = directory
        try:
            exercise(Path(directory), args.model, result, args.check_only)
        finally:
            clean_subject(project)
            require_current(identity, commit=R11, root=project)
            result["subject_unchanged"] = True
    if not args.check_only:
        result["gates"] = gates(result)
        result["financial_acceptance"] = all(result["gates"].values())
        result["phase"] = "evaluated"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("qwen3-8b",), required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if args.output.suffix != ".json" or args.output.resolve().is_relative_to(args.project.resolve()):
        parser.error("Choose a fresh JSON result outside the measured checkout.")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    started = time.monotonic()
    result = {"schema": 1, "requirement": "GIT-440", "kind": "standalone_llama_cpp_openai_chat",
              "started_utc": datetime.now(timezone.utc).isoformat(), "synthetic_only": True,
              "check_only": args.check_only, "financial_acceptance": False, "phase": "preflight",
              "harness_sha256": digest(Path(__file__))}
    ref = os.environ.get("GITHUB_SHA", "")
    if re.fullmatch(r"[a-f0-9]{40}", ref):
        result["diagnostic_commit"] = ref
    with args.output.open("x", encoding="utf-8") as output:
        try:
            run(args, result)
        except Rejection as error:
            result["error"] = str(error)
        except Exception as error:
            result["error_type"] = type(error).__name__
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        json.dump(result, output, ensure_ascii=True, indent=2)
        output.write("\n")
    print(json.dumps({key: result[key] for key in ("phase", "check_only", "model_response_observed",
                     "financial_acceptance", "gates", "error", "error_type") if key in result}))
    passed = result["financial_acceptance"] or (args.check_only and result.get("subject_unchanged")
                                              and result["phase"] == "offline_profile_checked")
    return 0 if passed and "error" not in result and "error_type" not in result else 1


if __name__ == "__main__":
    sys.exit(main())
