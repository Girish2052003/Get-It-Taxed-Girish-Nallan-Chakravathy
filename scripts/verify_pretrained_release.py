"""Require actual provisioning evidence wherever a native neural pack is offered."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from build_optional_ml_catalogue import source_text_digest


def finite_duration(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def verify_runtime_budget(receipt):
    limits = {"max_runtime_ms": 1200, "training_timeout_ms": 5000, "max_memory_mb": 1024}
    if receipt.get("saved_limits_before") != limits or receipt.get("saved_limits_after") != limits:
        raise ValueError("Provisioning must preserve the actual ordinary audit, training and memory limits")
    for key in ("ordinary_request_before_restart", "ordinary_request_after_restart"):
        request = receipt.get(key, {})
        if (request.get("status") != "executed" or request.get("algorithms") != ["sentence_transformer"]
                or request.get("cache_retained") is not True or request.get("request_budget_ms") != limits["max_runtime_ms"]
                or any(not finite_duration(request.get(field)) or request[field] > limits["max_runtime_ms"]
                       for field in ("duration_ms", "wall_ms"))):
            raise ValueError("Actual warm inference must fit the unchanged ordinary request budget before and after restart")
    cold = receipt.get("cold_after_restart", {})
    if (cold.get("state") != "cold_budget_unavailable" or cold.get("worker_started") is not False
            or cold.get("request_status") != "fallback" or cold.get("ordinary_request_eligible") is not False
            or cold.get("warm") is not False or cold.get("request_budget_ms") != limits["max_runtime_ms"]
            or not finite_duration(cold.get("observed_cold_ms")) or cold["observed_cold_ms"] <= limits["max_runtime_ms"]):
        raise ValueError("An over-budget cold model must defer before starting an ordinary request worker")
    warm = receipt.get("idle_rewarm", {})
    readiness = warm.get("runtime_readiness", {})
    if (warm.get("state") != "completed" or warm.get("kind") != "model_warm"
            or warm.get("algorithm_id") != "sentence_transformer" or warm.get("downloads_started") != 0
            or warm.get("network_used") is not False or warm.get("while_offline") is not True
            or warm.get("autonomous_downloads_enabled") is not False or warm.get("qualification_budget_ms") != 30000
            or readiness.get("state") != "warm" or readiness.get("warm") is not True
            or readiness.get("ordinary_request_eligible") is not True
            or receipt.get("revoked_proactive_permission_blocks_warm") is not True):
        raise ValueError("Restart preparation needs bounded, authorized local-only rewarming with no repeated download")


def validate(catalogue, directory, *, script=None):
    directory = Path(directory)
    script = Path(script) if script else Path(__file__).with_name("verify_pretrained_provisioning.py")
    models = [pack for pack in catalogue["packs"] if pack.get("kind") == "model_asset"
              and pack.get("algorithms") == ["sentence_transformer"]]
    if len(models) != 1:
        raise ValueError("Exactly one pinned sentence encoder asset is required")
    model = models[0]
    receipts = []
    for runtime in catalogue["runtimes"]:
        platform = runtime["platform"]
        offered = [pack for pack in catalogue["packs"] if pack.get("kind") == "library_pack"
                   and pack.get("platform") == platform and pack.get("algorithms") == ["sentence_transformer"]]
        if len(offered) > 1:
            raise ValueError("The runtime repeats a sentence encoder library choice")
        path = directory / ("pretrained-provisioning-" + platform + ".json")
        receipt = json.loads(path.read_text(encoding="utf-8-sig"))
        if not offered:
            if receipt.get("status") != "unavailable" or receipt.get("passed") is not None or receipt.get("runtime") != platform:
                raise ValueError("An unavailable native model must not claim successful provisioning")
            receipts.append(path)
            continue
        library = offered[0]
        source = receipt.get("source_identity", {})
        qualification = receipt.get("qualification", {})
        if (receipt.get("passed") is not True or receipt.get("kind") != "once_authorized_pretrained_provisioning"
                or receipt.get("runtime") != platform or receipt.get("library_archive_sha256") != library["sha256"]
                or receipt.get("model_archive_sha256") != model["sha256"]
                or receipt.get("model_content_sha256") != model["content_sha256"]
                or qualification.get("passed") is not True or qualification.get("probes") != 3 or qualification.get("correct") != 3
                or qualification.get("asset_sha256") != model["content_sha256"]
                or any(receipt.get(key) is not True for key in ("model_before_libraries_was_unqualified", "child_process_used",
                                                               "parent_neural_modules_absent", "saved_limits_unchanged"))
                or receipt.get("repeated_downloads") != 0 or receipt.get("network_used") is not False
                or receipt.get("real_hardware_idle_detection_tested") is not False
                or receipt.get("semantic_quality_verified") is not False or receipt.get("financial_quality_verified") is not False):
            raise ValueError("A qualified native pack lacks complete actual bounded provisioning and inference evidence")
        if (source.get("source_dirty") is not False
                or any(source.get(key) != catalogue.get(key) for key in ("application_version", "source_commit", "source_hash_format", "source_sha256"))
                or receipt.get("acceptance_script_sha256") != source_text_digest(script)):
            raise ValueError("Provisioning evidence belongs to different source or acceptance code")
        requests = receipt.get("requests", [])
        if requests != [{"filename": model["filename"], "bytes": model["bytes"]},
                        {"filename": library["filename"], "bytes": library["bytes"]}]:
            raise ValueError("Provisioning did not account for both complete authorized archive streams")
        verify_runtime_budget(receipt)
        receipts.append(path)
    return receipts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    paths = validate(json.loads(args.catalogue.read_text()), args.directory)
    print(json.dumps({"native_receipts": len(paths), "validated": True}))
