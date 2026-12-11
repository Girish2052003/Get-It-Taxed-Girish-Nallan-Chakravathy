#!/usr/bin/env python3
"""Exercise once-authorized provisioning with actual release model/library bytes.

Transport and eligible idle telemetry are controlled local fixtures. Downloads,
manifest admission, policy/budgets, configuration, isolated native inference and
qualification are the real application code. No user data or live provider is
used, and no real-world semantic or financial quality is asserted.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "scripts"))


def verify_provisioning(native, native_directory, model_source, model_directory):
    import httpx
    from getittaxed.intelligence import IntelligenceService
    from getittaxed.intelligence.alia.lifecycle import read_private_json
    from getittaxed.intelligence.alia.policy import PolicyStore
    from getittaxed.intelligence.alia.provisioning import AutonomousProvisioning, catalogue_snapshot
    from getittaxed.intelligence.provisioning import MLProvisioner
    if any(importlib.util.find_spec(name) is not None or name in sys.modules for name in ("torch", "sentence_transformers")):
        raise ValueError("The provisioning check requires an application parent without optional neural libraries.")
    if native.get("algorithms") != ["sentence_transformer"] or model_source.get("algorithms") != ["sentence_transformer"]:
        raise ValueError("This native provisioning acceptance is scoped to the pinned sentence encoder.")
    files = {native["url"]: Path(native_directory) / native["filename"],
             model_source["url"]: Path(model_directory) / model_source["filename"]}
    requests = []
    class ArchiveStream(httpx.SyncByteStream):
        def __init__(self, path):
            self.path = path

        def __iter__(self):
            with self.path.open("rb") as incoming:
                for block in iter(lambda: incoming.read(1024 * 1024), b""):
                    yield block

    def respond(request):
        path = files.get(str(request.url))
        if request.method != "GET" or path is None:
            raise AssertionError("Provisioning requested an undeclared archive or operation.")
        requests.append({"filename": path.name, "bytes": path.stat().st_size})
        return httpx.Response(200, headers={"Content-Length": str(path.stat().st_size)}, stream=ArchiveStream(path))

    library_fields = ("id", "kind", "title", "url", "sha256", "bytes", "platform", "python", "algorithms", "distributions")
    model_fields = ("id", "kind", "title", "url", "sha256", "bytes", "platform", "algorithms", "extracted_bytes",
                    "file_count", "content_sha256", "provenance")
    sources = [{key: copy.deepcopy(item[key]) for key in fields if key in item}
               for item, fields in ((native, library_fields), (model_source, model_fields))]
    started = time.monotonic()
    client = httpx.Client
    eligible = {"cpu_percent": 2., "available_bytes": 8 * 1024**3, "on_ac": True,
                "battery_percent": None, "battery_present": False}
    with tempfile.TemporaryDirectory(prefix="pretrained-provisioning-") as temporary:
        service = IntelligenceService(Path(temporary) / "application")
        settings = {"network_mode": "online"}
        manager = MLProvisioner(service, lambda: settings)
        policy = PolicyStore(service.store.data_dir)
        automatic = AutonomousProvisioning(service, lambda: settings, policy, manager=manager)
        try:
            original = service.config()
            manager.configure(sources)
            policy.configure({"autonomous_provisioning": True}, consent=True, service=service,
                             catalogue_sha256=catalogue_snapshot(service.store.data_dir)["sha256"])
            with patch("getittaxed.intelligence.provisioning.httpx.Client",
                       side_effect=lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs)):
                first = automatic.tick(resources=eligible)
                pending = service.config()["local_assets"].get("sentence_transformer", {})
                if first.get("kind") != "model_asset" or first.get("state") != "completed" or pending.get("functional_evaluation", {}).get("passed"):
                    raise AssertionError({"model_admission": first, "qualification": pending.get("functional_evaluation")})
                second = automatic.tick(resources=eligible)
                if second.get("kind") != "library_pack" or second.get("state") != "completed":
                    raise AssertionError({"library_admission": second, "job": manager.status()["job"]})
                final = automatic.tick(resources=eligible)
                if final.get("downloads_started") != 0:
                    raise AssertionError("Already admitted model/library bytes were downloaded again.")
            current = service.config()
            asset = current["local_assets"]["sentence_transformer"]
            qualification = asset.get("functional_evaluation", {})
            available = service.registry.get("sentence_transformer").availability(service.registry.parameters("sentence_transformer", current))
            if (not qualification.get("passed") or qualification.get("correct") != 3 or qualification.get("probes") != 3
                    or qualification.get("asset_sha256") != model_source["content_sha256"] or not available["available"]):
                raise AssertionError({"qualification": qualification, "availability": available})
            if any(current[key] != original[key] for key in ("max_runtime_ms", "training_timeout_ms", "max_memory_mb")):
                raise AssertionError("Model installation enlarged the saved audit, training or memory limits.")
            def ordinary_request():
                # Exercise the actual orchestrator with a transient selector
                # fixture so a cheaper bundled method cannot mask the encoder.
                selected = copy.deepcopy(service.config())
                selected["selection_mode"] = "single"
                selected["disabled_algorithms"] = [row["id"] for row in service.registry.catalogue(selected)
                                                   if row["id"] != "sentence_transformer"]
                company = "generated-pretrained-acceptance"
                snapshot = {"config": selected, "scope": service.store.scope(company, selected), "model_ids": {}}
                before = time.monotonic()
                result = service.request("semantic_similarity", {"query": "the structure of a spreadsheet", "items": [
                    {"id": "related", "text": "a table with named columns"},
                    {"id": "unrelated", "text": "a recipe for baking bread"}]}, company=company, snapshot=snapshot)
                elapsed = (time.monotonic() - before) * 1000
                return result, {"status": result["status"], "algorithms": result["algorithms"],
                    "request_budget_ms": selected["max_runtime_ms"], "duration_ms": result["duration_ms"], "wall_ms": round(elapsed, 3),
                    "cache_retained": bool(result.get("results") and result["results"][0]["output"].get("details", {}).get("model_cache_retained"))}
            result, ordinary_before = ordinary_request()
            if (ordinary_before["status"] != "executed" or ordinary_before["algorithms"] != ["sentence_transformer"]
                    or ordinary_before["duration_ms"] > original["max_runtime_ms"]
                    or ordinary_before["wall_ms"] > original["max_runtime_ms"] or not ordinary_before["cache_retained"]):
                raise AssertionError({"ordinary_budget": ordinary_before, "errors": result.get("errors")})
            service.executor.close()
            parameters = service.registry.parameters("sentence_transformer", service.config())
            readiness = service.executor.asset_readiness(service.registry.get("sentence_transformer"), parameters)
            cold_result, _ = ordinary_request()
            if (readiness["state"] != "cold_budget_unavailable" or cold_result["status"] != "fallback"
                    or service.executor.process is not None
                    or not any(row.get("state") == "cold_budget_unavailable" for row in cold_result.get("errors", []))):
                raise AssertionError({"cold_readiness": readiness, "request": cold_result})
            cold = {**readiness, "worker_started": False, "request_status": cold_result["status"]}
            # Revoking future downloads must not revoke local inference.
            settings["network_mode"] = "offline"
            policy.configure({"autonomous_provisioning": False, "proactive": False})
            if automatic.tick(resources=eligible).get("state") != "deferred" or service.executor.process is not None:
                raise AssertionError("Revoked proactive permission did not stop local model preparation.")
            policy.configure({"proactive": True})
            with patch("getittaxed.intelligence.provisioning.httpx.Client", side_effect=AssertionError("Offline rewarming cannot open a network client")):
                rewarm = automatic.tick(resources=eligible)
            if (rewarm.get("kind") != "model_warm" or rewarm.get("state") != "completed"
                    or rewarm.get("downloads_started") != 0 or rewarm.get("network_used") is not False):
                raise AssertionError({"authorized_idle_rewarm": rewarm})
            rewarm.update(while_offline=True, autonomous_downloads_enabled=False)
            result, ordinary_after = ordinary_request()
            if (ordinary_after["status"] != "executed" or ordinary_after["algorithms"] != ["sentence_transformer"]
                    or ordinary_after["duration_ms"] > original["max_runtime_ms"]
                    or ordinary_after["wall_ms"] > original["max_runtime_ms"] or not ordinary_after["cache_retained"]):
                raise AssertionError({"ordinary_budget_after_restart": ordinary_after, "errors": result.get("errors")})
            limit_keys = ("max_runtime_ms", "training_timeout_ms", "max_memory_mb")
            saved_limits_before = {key: original[key] for key in limit_keys}
            saved = service.config()
            saved_limits_after = {key: saved[key] for key in limit_keys}
            if saved_limits_before != saved_limits_after:
                raise AssertionError("Local warming changed the saved audit, training or memory limits.")
            if any(importlib.util.find_spec(name) is not None or name in sys.modules for name in ("torch", "sentence_transformers")):
                raise AssertionError("A neural library escaped the isolated worker into the application parent.")
            operations = read_private_json(automatic.path)["operations"]
            if len(requests) != 2 or sum(row["bytes"] for row in operations) != sum(path.stat().st_size for path in files.values()):
                raise AssertionError("The authorized archive budget did not account for the complete actual population.")
            return {"passed": True, "kind": "once_authorized_pretrained_provisioning", "runtime": native["platform"],
                "library_archive_sha256": native["sha256"], "model_archive_sha256": model_source["sha256"],
                "model_content_sha256": model_source["content_sha256"], "requests": requests,
                "model_before_libraries_was_unqualified": True, "qualification": qualification,
                "child_process_used": service.executor.process is not None and service.executor.process.pid != os.getpid(),
                "parent_neural_modules_absent": True, "saved_limits_unchanged": True, "repeated_downloads": 0,
                "saved_limits_before": saved_limits_before, "saved_limits_after": saved_limits_after,
                "ordinary_request_before_restart": ordinary_before, "cold_after_restart": cold,
                "idle_rewarm": rewarm, "ordinary_request_after_restart": ordinary_after,
                "revoked_proactive_permission_blocks_warm": True,
                "network_used": False, "transport_fixture": "streams actual adjacent release archives through HTTPX MockTransport",
                "resource_observation_fixture": eligible, "real_hardware_idle_detection_tested": False,
                "semantic_quality_verified": False, "financial_quality_verified": False,
                "duration_ms": round((time.monotonic() - started) * 1000, 3)}
        finally:
            automatic.close()
            service.close()


def main():
    import build_optional_ml_catalogue as builder
    from optional_ml_models import read_model_catalogue
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-catalogue", type=Path, required=True)
    parser.add_argument("--model-catalogue", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    catalogue = builder.strict_json(args.native_catalogue.read_bytes())
    current_source = builder.source_identity()
    if any(catalogue.get(key) != current_source[key] for key in ("application_version", "source_hash_format", "source_sha256")):
        raise ValueError("The staged native artifacts belong to different application implementation bytes.")
    _, models = read_model_catalogue(args.model_catalogue, expected_source=catalogue)
    native = next((pack for pack in catalogue["packs"] if pack.get("algorithms") == ["sentence_transformer"]), None)
    if native is None:
        raise ValueError("This native stage did not qualify the pinned sentence encoder.")
    builder.validate_pack_record(native, catalogue, args.native_catalogue.parent)
    receipt = verify_provisioning(native, args.native_catalogue.parent, models["sentence_transformer"]["source"], args.model_catalogue.parent)
    receipt["source_identity"] = current_source
    receipt["artifact_source_commit"] = catalogue["source_commit"]
    receipt["acceptance_script_sha256"] = builder.source_text_digest(Path(__file__))
    builder.write_json(args.output, receipt)
    print(json.dumps({"passed": receipt["passed"], "receipt": str(args.output), "duration_ms": receipt["duration_ms"]}))


if __name__ == "__main__":
    main()
