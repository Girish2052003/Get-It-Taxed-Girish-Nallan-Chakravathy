"""Opt-in postcondition checks for scripts.verify_managed_runtime on Windows.

The caller has already authenticated a disposable runtime, imported and removed
the pinned test GGUF, closed its manager and checked the port. No stand-alone
entry point accepts an arbitrary application profile. This checks Control.call,
not the ChatGPT UI, the transport, audit quality or a remote provider.
"""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import tempfile
import time

from getittaxed.architecture import architecture_info
from getittaxed.control_catalog import OPERATIONS
from getittaxed.control_service import Control
from getittaxed.service import Application
from scripts.verify_managed_runtime_posix import TEST_MODEL, sha256
from scripts.windows_process_probe import ObservedProcess, observe_descendant_processes


MODEL = "getittaxed-paired-validation:qwen3-0.6b"
REQUIRED = frozenset({
    "models.local.start", "models.local.status", "models.local.cancel",
    "models.local.import", "models.local.use", "models.local.stop",
    "models.local.delete", "models.list", "models.catalog", "models.capabilities",
    "models.test", "guide.ask",
})


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def offline(settings):
    require(settings.get("network_mode") == "offline" and settings.get("allow_remote_ai") is False,
            "The synthetic profile must remain offline with remote AI disabled.")


def mentions_history(answer):
    return isinstance(answer, str) and re.search(r"\bhistory\b", answer, re.IGNORECASE) is not None


def closed(port):
    with socket.socket() as test:
        test.settimeout(.5)
        return test.connect_ex(("127.0.0.1", port)) != 0


RUNTIME_OPERATIONS = {"models.local.runtime.install", "models.local.runtime.download", "models.local.runtime.import"}


def prepare_runtime(data_dir, manager, remaining):
    """Use the ordinary paired controller on this gate's fresh Windows installation.

    Retain one previously verified archive for the offline restore. The workflow
    supplies only the metadata token to the manager, never to the paired client.
    """
    require(not (data_dir / "audit.db").exists() and not manager.state.get("runtime"),
            "The native installation check requires a fresh disposable profile.")
    with tempfile.TemporaryDirectory(prefix="runtime-input-", dir=data_dir.parent) as temp:
        archive = Path(temp).resolve() / "publisher.zip"
        app = Application(data_dir, recover=False)
        app.local_models.close()
        app.local_models = manager
        control = Control(app, {"confirmed": True, "full_control": True, "share_results": True,
                                "autonomous": True, "source_path": str(archive.parent)},
                          lambda: not manager.closed and remaining() > 0, lambda *_: False)
        proof = {}

        def admit(action, **params):
            operation = "models.local.runtime." + action
            ticket = control.call("execute", {"operation": operation, "parameters": params})
            manager.thread.join(timeout=remaining())
            status = manager.status(probe=False)
            job = status["job"]
            require(job["id"] == ticket["job_id"] and job["state"] == "completed",
                    "Native paired runtime " + action + " did not finish: " + job["state"])
            runtime = status["runtime"]
            require(runtime["origin"] == "official Ollama release" and runtime["publisher_checksum_supplied"]
                    and runtime["archive_sha256"] == sha256(archive) and runtime["files"],
                    "Publisher provenance was lost after runtime " + action)
            root = Path(runtime["directory"]).resolve()
            require(root.parent == (manager.directory / "runtimes").resolve()
                    and root == Path(runtime["directory"]) and not root.is_symlink(),
                    "Unexpected fixture installation directory.")
            for row in runtime["files"]:
                file = (root / row["path"]).resolve()
                require(file.is_relative_to(root) and sha256(file) == row["sha256"],
                        "Installed image differs from the accepted runtime.")
            proof[operation] = {"archive_sha256":runtime["archive_sha256"], "verified_files":len(runtime["files"])}
            return runtime

        # Observe the actual authenticated client download. Do not supply
        # transport responses or alter the archive, origin or checksum.
        original = manager._download
        def retain(url, target, expected, *args, **kwargs):
            result = original(url, target, expected, *args, **kwargs)
            os.link(target, archive)
            return result
        try:
            manager._download = retain
            try:
                first = admit("install")
            finally:
                del manager._download
            # This runner owns the new, closed fixture. Exercise recovery
            # after loss of those files and avoid keeping three GPU runtimes.
            shutil.rmtree(first["directory"])
            second = admit("download", url=first["archive_url"], sha256=first["archive_sha256"])
            require(first["archive_url"] == second["archive_url"], "The approved release URL changed.")
            shutil.rmtree(second["directory"])
            third = admit("import", path=str(archive), sha256=first["archive_sha256"])
            require(third["archive_url"] == first["archive_url"] and third["files"] == first["files"],
                    "The restored runtime differs from its original measured files.")
            return proof
        finally:
            app.shutdown()


class Trial:
    def __init__(self, app, source, remaining, receipt):
        self.app, self.manager = app, app.local_models
        self.remaining, self.receipt = remaining, receipt
        self.receipt.update(passed=False, calls=[], verified={}, delete_approvals=0, inference_responses=0)
        self.control = Control(app, {"confirmed": True, "full_control": True, "share_results": True,
            "autonomous": True, "source_path": str(source)}, self.active, self.confirm)

    def active(self):
        return not self.manager.closed and self.remaining() > 0

    def confirm(self, op, params):
        if (op.name != "models.local.delete" or params != {"model": MODEL}
                or self.receipt["delete_approvals"] or self.app.store.get()["profiles"]):
            return False
        self.receipt["delete_approvals"] += 1
        return True

    def call(self, operation, **params):
        offline(self.app.store.get())
        self.receipt["stage"] = operation
        tool = "query" if OPERATIONS[operation].effect_for(params) == "read" else "execute"
        result = self.control.call(tool, {"operation": operation, "parameters": params})
        if "json_text" in result:
            parts = [result["json_text"]]
            while result["next_offset"] is not None:
                result = self.control.call("fragment",
                    {"receipt": result["receipt"], "offset": result["next_offset"]})
                parts.append(result["json_text"])
            result = json.loads("".join(parts))
        self.receipt["calls"].append(operation)
        return result

    def checked(self, name, **evidence):
        require(name in self.receipt["calls"] and evidence, "Missing a completed Control call or evidence.")
        self.receipt["verified"][name] = evidence

    def finish_job(self, job_id, action, state="completed"):
        worker = self.manager.thread
        worker.join(timeout=self.remaining())
        if worker.is_alive():
            raise TimeoutError("Paired runtime job did not stop within the fixture deadline.")
        job = self.call("models.local.snapshot")["job"]
        self.receipt["stage"] = "models.local." + action
        require(job["id"] == job_id and job["action"] == action and job["state"] == state
                and "cleanup_error" not in job, f"Unexpected {action} outcome: {job['state']}.")
        return job.get("result", {})

    def job(self, action, **params):
        response = self.call("models.local." + action, **params)
        return self.finish_job(response["job_id"], action)

    def cancel_import(self, model_file):
        # The real RLock establishes a reproducible ordering. The worker starts
        # normally but cannot pass its first ownership check before cancellation.
        with self.manager.lock:
            start = self.call("models.local.import", model=MODEL, path=str(model_file))
            ack = self.call("models.local.cancel")
        require(ack["cancel_requested"] is True, "The queued import was not cancelled.")
        self.finish_job(start["job_id"], "import", "cancelled")
        require(not self.call("models.local.snapshot")["imports"], "A cancelled import was committed.")
        self.checked("models.local.cancel", state="cancelled", import_receipts=0)

    def select(self, endpoint):
        self.call("models.local.use", model=MODEL)
        settings = self.app.store.get()
        offline(settings)
        profile, = settings["profiles"]
        require(profile["model"] == MODEL and profile["base_url"] == endpoint and
                profile["protocol"] == "ollama" and profile["managed_local"] is True and
                profile["has_api_key"] is False and
                settings["roles"] == dict.fromkeys(("planner", "verifier", "repair"), profile["id"]),
                "The installed model was not persisted as the sole keyless loopback provider.")
        self.checked("models.local.use", roles=sorted(settings["roles"]), managed_local=True)
        return self.tune(settings, profile)

    def tune(self, settings, profile):
        # Identical local test limits to the native smoke. Never edit product defaults.
        profile.update(max_output_tokens=128, timeout_seconds=min(120, self.remaining()), temperature=0,
                       extra_body={"think": False, "keep_alive": 300,
                                   "options": {"num_ctx": 1024, "num_thread": 2, "num_gpu": 0}})
        self.app.store.save(settings)
        public, = self.call("settings.get")["settings"]["profiles"]
        require(public == profile and "api_key" not in public and public["has_api_key"] is False
                and public["credential_state"] == "missing",
                "The saved keyless profile changed during Control redaction.")
        return public

    def provider(self, profile, digest):
        identity = profile["id"]
        listed = self.call("models.list", profile=profile)
        require([m["id"] for m in listed["models"]] == [MODEL], "Unexpected provider inventory.")
        self.checked("models.list", installed=MODEL)
        catalog = self.call("models.catalog", profile_id=identity, refresh=True)
        require(catalog["complete"] is True and not catalog["cached"] and not catalog["stale"]
                and [m["id"] for m in catalog["models"]] == [MODEL], "Fresh catalog did not match the model.")
        self.checked("models.catalog", installed=MODEL, complete=True, cached=False)
        facts = self.call("models.capabilities", profile_id=identity, refresh=True, probe=False)
        context = facts["capabilities"]["max_context_tokens"]
        metadata = self.manager._http("POST", "/api/show", body={"model": MODEL})["model_info"]
        values = [v for k, v in metadata.items() if k.endswith(".context_length")]
        require(facts["model"] == MODEL and not facts["cached"] and not facts["stale"]
                and not facts.get("metadata_error") and type(context) is int and context > 0
                and values == [context], "Fresh capabilities did not match the native metadata.")
        self.checked("models.capabilities", context_tokens=context, independently_read=True)
        require(not self.manager._http("GET", "/api/ps")["models"], "Unexpected preloaded model.")
        result = self.call("models.test", profile=profile)
        require(result.get("ok") is True and result["model"] == MODEL and result["protocol"] == "ollama",
                "The local model did not return the required JSON connection result.")
        self.loaded(digest)
        self.receipt["inference_responses"] += 1
        self.checked("models.test", schema_accepted=True, loaded_model_digest=digest)
        answer = self.call("guide.ask", profile=identity, endpoint=profile["base_url"], model=MODEL,
            topic="Navigation", question="Which page lists my previous audits?",
            instructions="The History page lists previous audits. Answer in one short sentence.")["answer"]
        self.loaded(digest)
        self.receipt["inference_responses"] += 1
        require(mentions_history(answer),
                "The guide did not identify History as requested.")
        self.checked("guide.ask", expected_page="History", mentions_expected_page=True,
                     response_sha256=hashlib.sha256(answer.encode()).hexdigest())

    def loaded(self, digest):
        items = self.manager._http("GET", "/api/ps")["models"]
        require([(row["name"], row["digest"]) for row in items] == [(MODEL, digest)],
                "The live runtime did not retain the imported manifest for inference.")

    def start(self, stack, host, port, runtime):
        self.job("start", deadline_seconds=self.remaining())
        inventory = self.call("models.local.status")
        require(inventory["reachable"] and inventory["managed_running"]
                and inventory["server_version"] == runtime["release_tag"].removeprefix("v")
                and inventory["endpoint"] == f"http://127.0.0.1:{port}",
                "Wrong managed server identity.")
        observed = stack.enter_context(ObservedProcess(self.manager.process.pid))
        image = Path(runtime["directory"]) / runtime["executable"]
        measurement = observed.measure(image, host)
        expected = next(f["sha256"] for f in runtime["files"] if f["path"] == runtime["executable"])
        require(not measurement["emulated"] and measurement["executable_sha256"] == expected,
                "The managed server differs from the native authenticated image.")
        self.checked("models.local.start", **measurement)
        require(inventory["models"] == self.manager._http("GET", "/api/tags")["models"],
                "The managed inventory differs from the live server.")
        self.checked("models.local.status", version=inventory["server_version"], inventory_matches=True)
        return observed, inventory["models"]

    def stop(self, port, processes):
        server = self.manager.process
        state = self.call("models.local.stop")
        until = time.monotonic() + min(10, self.remaining())
        while any(p.alive() for p in processes) and time.monotonic() < until:
            time.sleep(.1)
        require(not state["managed_running"] and self.manager.process is None and server.poll() is not None
                and not any(p.alive() for p in processes) and closed(port),
                "An observed inference process or owned port survived explicit stop.")
        self.checked("models.local.stop", port_closed=True, retained_processes_exited=len(processes))

    def sample(self, *, run_seconds=None):
        # A real model may be unable to solve this task. Preserve every partial
        # outcome. Never count the returned run ID as a solved audit.
        from scripts.financial_local_model import LIMITS, INFERENCE, audit_evidence
        from getittaxed.config import DEFAULTS
        limits = LIMITS.copy()
        if run_seconds is not None:
            maximum = max(limits["run_timeout_seconds"], DEFAULTS["run_timeout_seconds"])
            if type(run_seconds) is not int or not 1 <= run_seconds <= maximum:
                raise ValueError(f"Choose a sample run budget of 1 to {maximum} whole seconds.")
            limits["run_timeout_seconds"] = run_seconds
        result = self.receipt["sample"] = {"passed": False, "status": "unavailable",
                                         "budget_seconds": limits["run_timeout_seconds"]}
        before = self.app.store.get()
        try:
            settings = self.app.store.get()
            profile, = settings["profiles"]
            settings.update(limits)
            profile.update(INFERENCE)
            settings = self.app.store.save(settings)
            offline(settings)
            run = self.call("models.acceptance.start")["run_id"]
            deadline = time.monotonic() + min(self.remaining(), limits["run_timeout_seconds"] + 45)
            while run in self.app.active and time.monotonic() < deadline:
                time.sleep(.5)
            if run in self.app.active:
                result["supervisor_timeout"] = True
                self.call("audit.cancel", run_id=run)
                deadline = time.monotonic() + min(self.remaining(), 60)
                while run in self.app.active and time.monotonic() < deadline:
                    time.sleep(.2)
            report = self.call("run.details", run_id=run)
            result.update(status=report["status"], verified_cells=report["summary"].get("verified_cells", 0),
                          reports=len(report.get("reports", [])), mode=report.get("execution_mode"))
            audit = audit_evidence(self.app, run)
            live = self.app.record(run)
            matched = all(live["settings"][k] == settings[k] for k in (
                "roles", "profiles", "network_mode", "allow_remote_ai", *limits))
            responses = audit["responses"]
            roles = sorted({row["role"] for row in responses if row["protocol"] == "ollama"
                     and row["completion_state"] == "complete" and row["usage"].get("output_tokens", 0) > 0})
            result.update(elapsed_seconds=audit["elapsed_seconds"], issues=audit["issue_categories"],
                          planning=audit["planning_attempts"], independent_check=audit["independent_check"],
                          completed_roles=roles, observed_responses=len(responses), profile_match=matched)
            result["passed"] = (matched and not live.get("configuration_revisions")
                                and {"planner", "verifier"} <= set(roles) and audit["independent_check"]["passed"]
                                and not result.get("supervisor_timeout")
                                and report["run_id"] == run and report["invocation_active"] is False
                                and result["mode"] == "agentic" and result["status"] == "verified"
                                and result["verified_cells"] == 20 and result["reports"] == 2)
        except Exception as exc:
            result.update(passed=False, error_type=type(exc).__name__)
        finally:
            require(not self.app.active, "The model sample did not stop safely.")
            self.app.store.save(before)

    def registry_download(self):
        # This separate download only inspects the resulting registry entry.
        # Never run the downloaded model. Inference uses only the pinned fixture.
        name = "qwen3:0.6b"
        result = self.receipt["registry_download"] = {"passed": False, "model": name}
        settings = self.app.store.get()
        offline(settings)
        require(not settings["profiles"], "Expected an empty provider profile.")
        try:
            self.app.store.save({**settings, "network_mode":"online"})
            operation = "models.local.pull"
            ticket = self.control.call("execute", {"operation":operation, "parameters":{"model":name}})
            self.manager.thread.join(timeout=min(self.remaining(), 180))
            if self.manager.thread.is_alive():
                self.control.call("execute", {"operation":"models.local.cancel"})
                self.manager.thread.join(timeout=min(self.remaining(), 70))
            job = self.manager.status(probe=False)["job"]
            result["state"] = job["state"]
            if job["state"] != "completed":
                result["error_type"] = job.get("error_type")
            if job["id"] == ticket["job_id"] and job["state"] == "completed":
                row, = self.manager._http("GET", "/api/tags")["models"]
                digest = job["result"]["digest"]
                require(row["name"] == name == job["result"]["model"] and row["digest"] == digest
                        and re.fullmatch("[0-9a-f]{64}", digest), "Pulled manifest mismatch.")
                result.update(passed=True, model_digest=digest)
        except Exception as exc:
            result.update(passed=False, error_type=type(exc).__name__)
        finally:
            require(not self.manager.is_busy, "The model download did not stop safely.")
            self.app.store.save(settings)

    def exercise(self, stack, host, port, runtime, model_file):
        server, models = self.start(stack, host, port, runtime)
        require(not models, "The disposable runtime already has models.")
        self.cancel_import(model_file)
        imported = self.job("import", model=MODEL, path=str(model_file))
        blob = self.manager.directory / "models" / "blobs" / ("sha256-" + TEST_MODEL["sha256"])
        installed, = self.call("models.local.status")["models"]
        require(imported["method"] == "gguf_import" and imported["model"] == installed["name"] == MODEL
                and installed["digest"] and imported["files"][0]["sha256"] == sha256(blob) == TEST_MODEL["sha256"],
                "The managed import differs from the test-only GGUF.")
        digest = installed["digest"]
        self.checked("models.local.import", model_digest=digest, blob_sha256=TEST_MODEL["sha256"])
        profile = self.select(f"http://127.0.0.1:{port}")
        self.provider(profile, digest)
        children = [stack.enter_context(item["process"]) for item in observe_descendant_processes(server)]
        directory = Path(runtime["directory"]).resolve()
        admitted = {f["path"].casefold(): f["sha256"] for f in runtime["files"]}
        runners = []
        for child in children:
            image = child.image_path()
            if image.is_relative_to(directory):
                measurement = child.measure(image, host)
                expected = admitted.get(image.relative_to(directory).as_posix().casefold())
                require(not measurement["emulated"] and measurement["executable_sha256"] == expected,
                        "A native inference runner differs from the admitted image.")
                runners.append(measurement)
        require(runners, "No retained native inference runner was observed.")
        self.receipt["runners"] = runners
        # Windows can deny deletion while the runner maps the weights.
        self.sample()
        self.stop(port, [server, *children])
        server, models = self.start(stack, host, port, runtime)
        require([(m["name"], m["digest"]) for m in models] == [(MODEL, digest)],
                "The actual model changed after restart.")
        self.app.store.save({**self.app.store.get(), "profiles": [], "roles": {}})
        deleted = self.job("delete", model=MODEL)
        require(deleted["deleted"] == MODEL and self.receipt["delete_approvals"] == 1
                and not self.call("models.local.status")["models"] and not blob.exists()
                and not self.manager._http("HEAD", "/api/blobs/sha256:" + TEST_MODEL["sha256"])["exists"],
                "Approved removal did not clear the disposable model and its blob.")
        self.checked("models.local.delete", absent_from_inventory=True, blob_removed=True)
        self.registry_download()
        self.stop(port, [server])
        entries = self.call("control.log", limit=200)["entries"]
        completed = {e["operation"] for e in entries if e["event"] == "completed"}
        require(REQUIRED == set(self.receipt["verified"]) and REQUIRED <= completed,
                "The operation receipt or the application activity history is incomplete.")


def verify_paired(data_dir, model_path, port, archive_sha256, remaining, receipt, *, prepared=None):
    """Run only inside the opt-in native gate, after its first successful shutdown."""
    host = architecture_info()
    require(os.name == "nt" and host["system"] == "Windows" and host["native_arch"] in {"x64", "arm64"}
            and host["process_arch"] == host["native_arch"] and host["emulated"] is False,
            "Paired native validation requires native Windows x64 or ARM64.")
    data_dir, model_path = Path(data_dir).resolve(), Path(model_path).resolve()
    require((not (data_dir / "audit.db").exists() or set(prepared or {}) == RUNTIME_OPERATIONS)
            and (data_dir / "settings.json").is_file()
            and closed(port), "Expected an unused smoke profile and a closed test port.")
    receipt.update(kind="native Windows Control.call via offline managed Ollama", passed=False,
                   commit=os.environ.get("GITHUB_SHA"), run=os.environ.get("GITHUB_RUN_ID"),
                   platform=host["native_platform"], financial_acceptance=False, chatgpt_ui_tested=False)
    with tempfile.TemporaryDirectory(prefix="paired-gguf-", dir=data_dir.parent) as temp, ExitStack() as stack:
        source = Path(temp).resolve()
        model = source / TEST_MODEL["filename"]
        # Private installation paths cannot be selected in chat. Give Control
        # only a sibling folder containing a fresh copy of the exact fixture.
        require(model_path.stat().st_size == TEST_MODEL["bytes"], "Unexpected test model size.")
        shutil.copyfile(model_path, model)
        require(sha256(model) == TEST_MODEL["sha256"], "Unexpected test model checksum.")
        app = Application(data_dir, recover=False)
        trial = Trial(app, source, remaining, receipt)
        try:
            settings = app.store.get()
            offline(settings)
            snapshot = trial.call("models.local.snapshot")
            runtime = snapshot["runtime"]
            require(not settings["profiles"] and not settings["roles"] and not snapshot["imports"]
                    and snapshot["endpoint"] == f"http://127.0.0.1:{port}"
                    and runtime["publisher_checksum_supplied"] is True
                    and runtime["origin"] == "official Ollama release"
                    and runtime["archive_sha256"] == archive_sha256
                    and runtime["platform"] == host["native_platform"],
                    "Expected the exact empty official smoke runtime.")
            trial.exercise(stack, host, port, runtime, model)
        finally:
            app.shutdown()
            worker = app.local_models.thread
            if worker and worker.is_alive():
                worker.join(timeout=45)
            require((not worker or not worker.is_alive()) and app.local_models.process is None and closed(port),
                    "The paired fixture failed to close its runtime.")
    remaining()
    receipt.update(stage="complete", passed=True)
