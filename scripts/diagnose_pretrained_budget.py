"""Time one unchanged pretrained provisioning probe using existing native packs.

This is diagnostic evidence, not release acceptance. Inclusive nested timings
overlap; process CPU is for all parent threads and excludes the isolated worker.
No additional admission/resource calls, requests, retries or budget changes are
introduced. The existing probe still owns every assertion and its cleanup.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import struct
import sys
import threading
import time
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "scripts"))
SOURCE_COMMIT = "36e1b8e2f9175c13fbadf29d42d54ccf6c65fdb4"
SOURCE_RUN = 48824056440
ARTIFACTS = {
    "Optional-ML-win-x64": (16546007631, 506795246, "0920d502afc0786d02157f1a73f4b0cbbb910f9983aa63825178260acaf3b91b"),
    "Optional-ML-model-assets": (16544585190, 63907196, "ef70d44d5f88445ad661c5752f8e59337fddf726efe405b5769451a8deead02c"),
}
MAX_EVENTS = 512
MAX_JSON = 2 * 1024 * 1024
LIMITS = ("max_runtime_ms", "training_timeout_ms", "max_memory_mb")


def demand(value, reason):
    if not value:
        raise ValueError(reason)


def selected(value, fields):
    """Only named scalar observations; never copy payloads, settings or models."""
    return {key: value[key] if not isinstance(value[key], str) else value[key][:256]
            for key in fields if key in value and (value[key] is None or type(value[key]) in (bool, int, float, str))}


def read_json(path):
    from build_optional_ml_catalogue import strict_json
    with path.open("rb") as incoming:
        data = incoming.read(MAX_JSON + 1)
    demand(len(data) <= MAX_JSON, "Diagnostic metadata exceeds two MiB.")
    return strict_json(data), hashlib.sha256(data).hexdigest()


class ProbeTimings:
    """Bounded observations around the specific parent-side cost seams."""

    def __init__(self):
        self.started = time.perf_counter_ns()
        self.local = threading.local()
        self.lock = threading.RLock()
        self.sequence = self.requests = self.dropped = 0
        self.totals, self.first_request_totals = {}, {}
        self.events, self.stages, self.errors, self.services = [], [], [], []

    def failure(self, error):
        with self.lock:
            if len(self.errors) < 16:
                self.errors.append(type(error).__name__)

    def observe(self, phase, args, kwargs, result):
        details = {}
        if phase == "libraries.population" and result is not None:
            # len() only: retain exactly the returned mappings, without walking
            # them again or touching any file during the diagnostic observation.
            details = {"population_entries": len(result[0]), "fingerprint_entries": len(result[1])}
        elif phase in {"executor.execute", "executor.execute_current", "executor.start"}:
            details["timeout_ms_received"] = (args[3] if phase == "executor.start" and len(args) > 3 else
                                               kwargs.get("timeout_ms", 15000 if phase == "executor.start" else 1200))
            if phase != "executor.start":
                details["algorithm"] = args[1].spec.id
                details["action"] = args[2]
                details["limits_received"] = selected(kwargs.get("config") or {}, LIMITS)
        elif phase == "service.request":
            details["saved_request_limits"] = selected((kwargs.get("snapshot") or {}).get("config", {}), LIMITS)
            if isinstance(result, dict):
                details.update(selected(result, ("status", "duration_ms")))
                details["algorithms"] = list(result.get("algorithms", []))[:16]
                details["errors"] = [selected(item, ("algorithm_id", "state", "reason"))
                                     for item in result.get("errors", [])[:16] if isinstance(item, dict)]
                outputs = result.get("results") or []
                details["cache_retained"] = bool(outputs and outputs[0].get("output", {}).get("details", {}).get("model_cache_retained"))
        elif phase == "alia.tick" and isinstance(result, dict):
            details = selected(result, ("kind", "state", "downloads_started", "network_used"))
        elif phase == "model.qualification" and isinstance(result, dict):
            details = selected(result, ("status", "passed", "correct", "probes", "elapsed_ms", "qualification_budget_ms"))
        elif phase.endswith(".resources") and isinstance(result, dict):
            details = selected(result, ("worker_memory_budget_bytes", "available_bytes", "available_cores"))
        elif phase == "service.close":
            service = args[0]
            self.services.append(service)
            details = {"worker_reference_cleared": service.executor.process is None,
                       "connection_reference_cleared": service.executor.connection is None,
                       "library_guard_count": len(service.library_packs._change_guards)}
        return details

    def wrap(self, owner, name, phase):
        original = getattr(owner, name)

        def timed(*args, **kwargs):
            stack = getattr(self.local, "stack", [])
            previous_request = getattr(self.local, "request", 0)
            with self.lock:
                self.sequence += 1
                identity = self.sequence
                if phase == "service.request":
                    self.requests += 1
                    self.local.request = self.requests
            request = getattr(self.local, "request", 0)
            parent = stack[-1] if stack else None
            self.local.stack = [*stack, identity]
            result, outcome = None, "returned"
            started, cpu_started = time.perf_counter_ns(), time.process_time_ns()
            try:
                result = original(*args, **kwargs)
                return result
            except BaseException as error:
                outcome = type(error).__name__
                raise
            finally:
                elapsed, cpu = time.perf_counter_ns() - started, time.process_time_ns() - cpu_started
                try:
                    details = self.observe(phase, args, kwargs, result)
                    row = {"id": identity, "parent_id": parent, "phase": phase, "request": request,
                           "start_ms": round((started - self.started) / 1e6, 3),
                           "wall_ms": round(elapsed / 1e6, 3), "parent_cpu_ms": round(cpu / 1e6, 3),
                           "outcome": outcome, **details}
                    with self.lock:
                        for totals in (self.totals, self.first_request_totals) if request == 1 else (self.totals,):
                            total = totals.setdefault(phase, {"calls": 0, "wall_ms": 0., "parent_cpu_ms": 0., "max_wall_ms": 0.})
                            total["calls"] += 1
                            total["wall_ms"] += elapsed / 1e6
                            total["parent_cpu_ms"] += cpu / 1e6
                            total["max_wall_ms"] = max(total["max_wall_ms"], elapsed / 1e6)
                        if request == 1:
                            if len(self.events) < MAX_EVENTS:
                                self.events.append(row)
                            else:
                                self.dropped += 1
                        if phase in {"service.request", "alia.tick", "model.qualification", "service.close", "alia.close", "probe"}:
                            if len(self.stages) < 32:
                                self.stages.append(row)
                except Exception as error:
                    # Observation errors never interrupt the real operation or
                    # its original finally/cleanup, and remain a diagnostic gap.
                    self.failure(error)
                finally:
                    self.local.stack = stack
                    self.local.request = previous_request
        return patch.object(owner, name, timed)

    def install(self, stack):
        import verify_pretrained_provisioning as probe
        from getittaxed.intelligence import library_packs, orchestrator, runtime
        from getittaxed.intelligence.alia.provisioning import AutonomousProvisioning
        from getittaxed.intelligence.provisioning import MLProvisioner
        from getittaxed.intelligence.registry import AlgorithmRegistry
        from getittaxed.intelligence.service import IntelligenceService
        from getittaxed.intelligence.store import LearningStore
        bindings = [(probe, "verify_provisioning", "probe")]
        for owner, prefix, names in (
            (library_packs.LibraryPacks, "libraries", {"paths": "paths", "status": "status", "_check": "check",
                "_checked": "checked", "_population": "population", "import_pack": "import_pack"}),
            (AlgorithmRegistry, "registry", {"catalogue": "catalogue", "execution_parameters": "execution_parameters"}),
            (runtime.LocalExecutor, "executor", {"execute": "execute", "execute_current": "execute_current",
                "asset_readiness": "readiness", "_start": "start"}),
            (orchestrator.Orchestrator, "orchestrator", {"request": "request"}),
            (IntelligenceService, "service", {"request": "request", "config": "config", "close": "close"}),
            (LearningStore, "store", {name: name for name in ("config", "scope", "champions", "model", "performance", "observe_performance", "add_event")}),
            (AutonomousProvisioning, "alia", {"tick": "tick", "close": "close"}),
            (MLProvisioner, "model", {"_evaluate_asset": "qualification"}),
            (runtime, "runtime", {"resources": "resources", "process_rss": "process_rss"}),
            (orchestrator, "orchestrator", {"resources": "resources"}),
        ):
            bindings.extend((owner, name, prefix + "." + label) for name, label in names.items())
        for owner, name, phase in bindings:
            stack.enter_context(self.wrap(owner, name, phase))

    def report(self):
        return {"scope": "parent_process_only", "timings_are_inclusive_and_overlap": True,
                "process_cpu_includes_all_parent_threads": True, "worker_cpu_or_inference_timing_observed": False,
                "instrumentation_has_nonzero_overhead": True,
                "ordinary_request_count": self.requests, "phase_totals": self.totals,
                "first_ordinary_request": {"phase_totals": self.first_request_totals,
                    "events": sorted(self.events, key=lambda row: row["id"]), "dropped_events": self.dropped},
                "stages": self.stages, "observation_errors": self.errors,
                "cleanup": {"service_close_calls_observed": len(self.services),
                    "synthetic_temporary_directories_removed": [not service.store.data_dir.parent.exists() for service in self.services],
                    "independent_os_process_cleanup_tested": False}}


def main():
    import build_optional_ml_catalogue as builder
    import verify_pretrained_provisioning as probe
    from windows_runtime import native_process, require_native
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-catalogue", type=Path, required=True)
    parser.add_argument("--model-catalogue", type=Path, required=True)
    parser.add_argument("--provenance", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    timings = ProbeTimings()
    receipt = {"schema_version": 1, "kind": "pretrained_budget_diagnostic", "diagnostic_only": True,
               "release_acceptance": False, "probe_invocations": 0, "retries": 0,
               "original_assertions_and_budgets_unchanged": True, "artifact_run_id": SOURCE_RUN,
               "artifact_source_commit": SOURCE_COMMIT, "original_probe_outcome": None}
    original_failed = False
    try:
        native = native_process()
        require_native(native, "x64")
        demand(native["python_version"] == "3.12.10" and struct.calcsize("P") == 8 and sys.implementation.name == "cpython",
               "The diagnostic requires the original native x64 CPython 3.12.10 ABI.")
        receipt["native_process"] = native
        source = builder.source_identity()
        receipt["source_identity"] = source
        demand(not source["source_dirty"] and len(source["source_sha256"]) == 33,
               "A clean checkout with all 33 original implementation commitments is required.")
        receipt["diagnostic_sha256"] = {name: builder.source_text_digest(ROOT / name) for name in (
            "scripts/diagnose_pretrained_budget.py", ".github/workflows/pretrained-budget-diagnostic.yml")}
        provenance, provenance_hash = read_json(args.provenance)
        demand(provenance.get("source_run_id") == SOURCE_RUN and provenance.get("source_commit") == SOURCE_COMMIT
               and provenance.get("diagnostic_source_commit") == source["source_commit"], "Artifact/run provenance differs.")
        artifacts = provenance.get("artifacts", [])
        demand(len(artifacts) == 2 and {item.get("name") for item in artifacts} == set(ARTIFACTS), "Exact source artifacts are required.")
        for item in artifacts:
            identity, size, digest = ARTIFACTS[item["name"]]
            demand(item.get("id") == identity and item.get("size_in_bytes") == size and item.get("digest") == "sha256:" + digest,
                   "An authenticated source artifact commitment differs.")
        receipt.update(artifact_provenance=provenance, provenance_sha256=provenance_hash)
        receipt["inputs"] = {}
        for label, path in (("native", args.native_catalogue), ("model", args.model_catalogue)):
            catalogue, digest = read_json(path)
            demand(catalogue.get("source_commit") == SOURCE_COMMIT and all(catalogue.get(key) == source[key]
                   for key in ("application_version", "source_hash_format", "source_sha256")),
                   "Reused artifacts differ from the unchanged application implementation.")
            packs = [item for item in catalogue["packs"] if item.get("algorithms") == ["sentence_transformer"]]
            demand(len(packs) == 1, "Exactly one pinned sentence encoder archive is required per source catalogue.")
            receipt["inputs"][label] = {"catalogue_sha256": digest, "archive": selected(packs[0], (
                "id", "kind", "filename", "sha256", "bytes", "platform", "python", "content_sha256", "file_count", "extracted_bytes"))}
        original_output = args.output.with_name("original-provisioning.json")
        with ExitStack() as stack:
            timings.install(stack)
            stack.enter_context(patch.object(sys, "argv", [str(ROOT / "scripts/verify_pretrained_provisioning.py"),
                "--native-catalogue", str(args.native_catalogue), "--model-catalogue", str(args.model_catalogue),
                "--output", str(original_output)]))
            receipt["probe_invocations"] = 1
            probe.main()
        receipt["original_probe_outcome"] = {"passed": True, "exit_code": 0}
    except BaseException as error:
        original_failed = True
        receipt["original_probe_outcome"] = {"passed": False if receipt["probe_invocations"] else None,
            "exit_code": error.code if isinstance(error, SystemExit) and type(error.code) is int else 1,
            "exception_type": type(error).__name__, "message": str(error)[:8192],
            "frames": [{"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
                       for frame in traceback.extract_tb(error.__traceback__)[-16:]]}
        raise
    finally:
        try:
            receipt["timings"] = timings.report()
            after = builder.source_identity()
            receipt["source_unchanged_after_probe"] = after == receipt.get("source_identity")
            receipt["diagnostic_complete"] = (receipt["probe_invocations"] == 1 and not timings.errors
                                                and timings.dropped == 0 and receipt["source_unchanged_after_probe"])
            args.output.parent.mkdir(parents=True, exist_ok=True)
            encoded = json.dumps(receipt, indent=2, allow_nan=False).encode("utf-8") + b"\n"
            demand(len(encoded) <= MAX_JSON, "The bounded diagnostic receipt exceeded two MiB.")
            args.output.write_bytes(encoded)
            print(json.dumps({"diagnostic_only": True, "original_probe_outcome": receipt["original_probe_outcome"],
                              "diagnostic_complete": receipt["diagnostic_complete"], "receipt": str(args.output)}))
        except Exception as error:
            print("Diagnostic receipt failure: " + type(error).__name__, file=sys.stderr)
            if not original_failed:
                raise
    demand(receipt["diagnostic_complete"], "The original probe passed but its diagnostic evidence is incomplete.")


if __name__ == "__main__":
    main()
