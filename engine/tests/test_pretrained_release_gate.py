"""Release metadata cannot turn an unavailable or unqualified pack into a pass."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from verify_pretrained_release import validate
from build_optional_ml_catalogue import source_text_digest


class PretrainedReleaseGateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = {"application_version": "0.6.0", "source_commit": "a" * 40, "source_dirty": False,
                       "source_hash_format": "utf8-lf", "source_sha256": {"synthetic.py": "b" * 64}}
        self.model = {"kind": "model_asset", "algorithms": ["sentence_transformer"], "sha256": "c" * 64,
                      "content_sha256": "d" * 64, "filename": "synthetic.gitmodel", "bytes": 100}
        self.library = {"kind": "library_pack", "algorithms": ["sentence_transformer"], "sha256": "e" * 64,
                        "filename": "synthetic.gitml", "bytes": 200, "platform": "linux-x64"}
        self.catalogue = {**self.source, "packs": [self.model, self.library],
                          "runtimes": [{"platform": "linux-x64"}, {"platform": "win-x86"}]}
        self.receipt = {"passed": True, "kind": "once_authorized_pretrained_provisioning", "runtime": "linux-x64",
            "library_archive_sha256": self.library["sha256"], "model_archive_sha256": self.model["sha256"],
            "model_content_sha256": self.model["content_sha256"],
            "qualification": {"passed": True, "correct": 3, "probes": 3, "asset_sha256": self.model["content_sha256"]},
            **dict.fromkeys(("model_before_libraries_was_unqualified", "child_process_used", "parent_neural_modules_absent", "saved_limits_unchanged"), True),
            **dict.fromkeys(("network_used", "real_hardware_idle_detection_tested", "semantic_quality_verified", "financial_quality_verified"), False),
            "repeated_downloads": 0, "source_identity": self.source,
            "acceptance_script_sha256": source_text_digest(ROOT / "scripts/verify_pretrained_provisioning.py"),
            "requests": [{"filename": item["filename"], "bytes": item["bytes"]} for item in (self.model, self.library)]}
        limits = {"max_runtime_ms": 1200, "training_timeout_ms": 5000, "max_memory_mb": 1024}
        self.receipt.update(saved_limits_before=dict(limits), saved_limits_after=dict(limits),
            revoked_proactive_permission_blocks_warm=True,
            ordinary_request_before_restart={"status": "executed", "algorithms": ["sentence_transformer"],
                "cache_retained": True, "request_budget_ms": 1200, "duration_ms": 300, "wall_ms": 500},
            ordinary_request_after_restart={"status": "executed", "algorithms": ["sentence_transformer"],
                "cache_retained": True, "request_budget_ms": 1200, "duration_ms": 400, "wall_ms": 600},
            cold_after_restart={"state": "cold_budget_unavailable", "worker_started": False,
                "request_status": "fallback", "ordinary_request_eligible": False, "warm": False,
                "request_budget_ms": 1200, "observed_cold_ms": 5000},
            idle_rewarm={"state": "completed", "kind": "model_warm", "algorithm_id": "sentence_transformer",
                "downloads_started": 0, "network_used": False, "while_offline": True,
                "autonomous_downloads_enabled": False, "qualification_budget_ms": 30000,
                "runtime_readiness": {"state": "warm", "warm": True, "ordinary_request_eligible": True}})
        self.path = self.root / "pretrained-provisioning-linux-x64.json"
        self.path.write_text(json.dumps(self.receipt))
        self.unavailable = self.root / "pretrained-provisioning-win-x86.json"
        self.unavailable.write_text(json.dumps({"status": "unavailable", "passed": None, "runtime": "win-x86"}))

    def test_exact_qualified_and_explicit_unavailable_receipts_are_distinct(self):
        self.assertEqual(2, len(validate(self.catalogue, self.root)))
        self.unavailable.write_text(json.dumps({"status": "unavailable", "passed": True, "runtime": "win-x86"}))
        with self.assertRaisesRegex(ValueError, "must not claim"):
            validate(self.catalogue, self.root)

    def test_failed_or_stale_real_provisioning_cannot_be_promoted_by_a_boolean(self):
        for mutate in (lambda r: r["qualification"].update(passed=False),
                       lambda r: r.update(library_archive_sha256="f" * 64),
                       lambda r: r.update(child_process_used=False),
                       lambda r: r.update(saved_limits_unchanged=False),
                       lambda r: r.update(acceptance_script_sha256="0" * 64),
                       lambda r: r["source_identity"].update(source_commit="f" * 40),
                       lambda r: r["requests"][1].update(bytes=1)):
            value = copy.deepcopy(self.receipt)
            mutate(value)
            self.path.write_text(json.dumps(value))
            with self.assertRaises(ValueError):
                validate(self.catalogue, self.root)

    def test_missing_receipt_and_repeated_native_pack_are_rejected(self):
        duplicate = copy.deepcopy(self.catalogue)
        duplicate["packs"].append(self.library)
        with self.assertRaisesRegex(ValueError, "repeats"):
            validate(duplicate, self.root)
        self.path.unlink()
        with self.assertRaises(FileNotFoundError):
            validate(self.catalogue, self.root)

    def test_warm_latency_restart_and_local_only_permission_claims_need_raw_observations(self):
        for mutate in (lambda r: r["ordinary_request_before_restart"].update(wall_ms=1201),
                       lambda r: r["ordinary_request_after_restart"].update(duration_ms=float("nan")),
                       lambda r: r["ordinary_request_after_restart"].update(cache_retained=False),
                       lambda r: r["cold_after_restart"].update(worker_started=True),
                       lambda r: r["cold_after_restart"].update(observed_cold_ms=1200),
                       lambda r: r["idle_rewarm"].update(network_used=True),
                       lambda r: r["idle_rewarm"].update(downloads_started=1),
                       lambda r: r["saved_limits_after"].update(max_runtime_ms=5000),
                       lambda r: r.update(revoked_proactive_permission_blocks_warm=False)):
            value = copy.deepcopy(self.receipt)
            mutate(value)
            self.path.write_text(json.dumps(value))
            with self.assertRaises(ValueError):
                validate(self.catalogue, self.root)


if __name__ == "__main__":
    unittest.main()
