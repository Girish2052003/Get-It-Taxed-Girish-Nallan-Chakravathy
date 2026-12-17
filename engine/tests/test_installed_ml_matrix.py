"""Synthetic receipt comparisons. These fixtures never install or run optional packages."""
from copy import deepcopy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import verify_v07_ml as ml


HEAD = "c" * 40
BASE = "https://example.invalid/packages"
SOURCE = dict(application_version=ml.CANDIDATE, source_commit=HEAD, source_dirty=False, source_hash_format="utf8-lf",
              source_sha256={"engine/getittaxed/intelligence/registry.py": "4"*64})
STAGE = dict(SOURCE, kind=ml.builder.KIND, schema=1, policy_sha256=ml.builder.source_text_digest(ml.builder.POLICY),
             model_policy_sha256=ml.builder.source_text_digest(ml.builder.MODEL_POLICY))
CLOSURE = "BinaryUnavailable: No complete compatible binary-wheel closure exists under the selected version policy."


def synthetic_model():
    policy = ml.load_model_policy()["models"][0]
    files = {k: {"bytes": f["bytes"], "sha256": f["sha256"]} for k, f in policy["files"].items()}
    digest = ml.content_fingerprint(files)
    name = ml.model_filename(policy)
    return dict(kind="model_asset", platform="any", filename=name, url=BASE + "/" + name, id=ml.model_id(policy),
                algorithms=["sentence_transformer"], provenance=policy["provenance"], bytes=12345, sha256="d"*64,
                file_count=len(files), extracted_bytes=sum(f["bytes"] for f in files.values()), content_sha256=digest,
                publisher={k: policy[k] for k in ("repository", "revision")},
                verification=dict(format_admission_passed=True, publisher_files_checked=len(files), archive_sha256="d"*64,
                                  content_sha256=digest, functional_status="requires_native_library_and_worker_check",
                                  semantic_quality_verified=False, financial_quality_verified=False))


def synthetic_pack(platform, group, policy, model):
    neural = group["needs_model_asset"]
    names = ["sentence_transformer"] if neural else group["algorithms"]
    filename = f"GetItTaxed-optional-ml-{platform}-cp312-{group['id']}.gitml"
    sha = hashlib.sha256(filename.encode()).hexdigest()
    wheels, output, dists = [], [], []
    for req in group["requirements"]:
        name, version = req.split("==")
        dist = dict(name=name, version=version)
        dists.append(dist)
        if name == "torch":
            pin = policy["cpu_wheels"][platform + "/cp312"]
            wheels.append(dict(dist, **{k: pin[k] for k in ("sha256", "url", "licence")}))
        else:
            file = name.replace("-", "_") + "-" + version + "-py3-none-any.whl"
            wheels.append(dict(dist, sha256="6"*64, url="https://files.pythonhosted.org/" + file))
    for name in names:
        row = dict(id=name, status="ok", scores=2 if neural else 80, fit_executed=not neural,
                   score_kind=ml.SCORES[name], duration_ms=110)
        if neural:
            row.update(pretrained_asset_used=True, functional_probe_passed=True, observed_scores=[0.6, 0.1])
        output.append(row)
    verification = dict(passed=True, archive_sha256=sha, network_used=False, child_process_used=True,
                        parent_optional_modules_absent=True, population_unchanged_after_execution=True,
                        semantic_quality_verified=False, financial_quality_verified=False,
                        distributions=deepcopy(dists), algorithms=output, model_assets=[])
    record = dict(verification=verification, kind="library_pack", platform=platform, algorithms=names,
                  python=dict(ml.PYTHON), group_id=group["id"], capabilities=group["capabilities"], distributions=dists,
                  bytes=120, expanded_bytes=150, sha256=sha, id=f"{group['id']}-{platform}-cp312",
                  filename=filename, url=BASE + "/" + filename, provenance=dict(source_builds=0, wheels=wheels,
                  mode="pypi_binary_wheels" + ("_with_pinned_official_cpu_torch" if neural else "")))
    if neural:
        record.update(required_model_assets=[model["id"]], cpu_torch_wheel=policy["cpu_wheels"][platform + "/cp312"])
        verification["model_assets"].append(dict(algorithm_id="sentence_transformer", id=model["id"],
            archive_sha256=model["sha256"], content_sha256=model["content_sha256"],
            model_policy_sha256=STAGE["model_policy_sha256"], functional_probe_passed=True,
            probe_kind="authored_retrieval_smoke", semantic_quality_verified=False, financial_quality_verified=False))
    return record


def provisioned(platform, model, library):
    limits = dict(max_runtime_ms=1200, training_timeout_ms=5000, max_memory_mb=1024)
    warm = dict(status="executed", algorithms=["sentence_transformer"], cache_retained=True,
                request_budget_ms=1200, duration_ms=140, wall_ms=151)
    budget = dict(qualification_budget_ms=30000, request_elapsed_ms=[3500.0, 130.0, 140.0],
                  request_budgets_ms=[29999, 26498, 26367], cold_start_ms=3500.0, elapsed_ms=3777)
    return dict(source_identity=dict(SOURCE), artifact_source_commit=HEAD, repeated_downloads=0, runtime=platform,
        acceptance_script_sha256=ml.builder.source_text_digest(ml.builder.ROOT / "scripts/verify_pretrained_provisioning.py"),
        passed=True, kind="once_authorized_pretrained_provisioning", network_used=False, duration_ms=5100,
        library_archive_sha256=library["sha256"], model_archive_sha256=model["sha256"],
        model_content_sha256=model["content_sha256"], revoked_proactive_permission_blocks_warm=True,
        qualification=dict(budget, status="evaluated", benchmark_kind="authored_local_retrieval_smoke_check",
             passed=True, started_warm=False, financial_authority=False, semantic_quality_established=False,
             probe_sha256=ml.PROBES, correct=3, probes=3, asset_sha256=model["content_sha256"]),
        transport_fixture="streams actual adjacent release archives through HTTPX MockTransport",
        requests=[{"filename": item["filename"], "bytes": item["bytes"]} for item in (model, library)],
        model_before_libraries_was_unqualified=True, child_process_used=True, parent_neural_modules_absent=True,
        saved_limits_unchanged=True, saved_limits_before=dict(limits), saved_limits_after=dict(limits),
        ordinary_request_before_restart=dict(warm), ordinary_request_after_restart=dict(warm),
        cold_after_restart=dict(state="cold_budget_unavailable", worker_started=False, observed_cold_ms=3500.0,
            request_status="fallback", ordinary_request_eligible=False, warm=False, request_budget_ms=1200),
        idle_rewarm=dict(state="completed", kind="model_warm", algorithm_id="sentence_transformer",
            downloads_started=0, network_used=False, while_offline=True, autonomous_downloads_enabled=False,
            qualification_budget_ms=30000, runtime_readiness=dict(state="warm", warm=True, ordinary_request_eligible=True)),
        real_hardware_idle_detection_tested=False, financial_quality_verified=False, semantic_quality_verified=False)


def fixtures():
    model = synthetic_model()
    data = {("ML-receipts-model-assets", "optional-ml-catalogue-model-assets.json"):
            dict(STAGE, packs=[model], unavailable=[], stage="model_assets")}
    policy = ml.builder.load_policy(ml.builder.POLICY)
    for platform in sorted(ml.PLATFORMS):
        native = dict(STAGE, runtime=dict(platform=platform, python=dict(ml.PYTHON)), packs=[], unavailable=[])
        receipt = dict(passed=None, status="unavailable", runtime=platform, reason="Unsupported binary fixture.")
        for group in ml.builder.registry_groups(policy):
            if platform == "win-x64" and {"lightgbm", "sentence_transformer"}.intersection(group["algorithms"]):
                pack = synthetic_pack(platform, group, policy, model)
                native["packs"].append(pack)
                if group["needs_model_asset"]:
                    receipt = provisioned(platform, model, pack)
            for name in group["algorithms"]:
                if any(name in p["algorithms"] for p in native["packs"]):
                    continue
                selected = group["default"] and (not group["needs_model_asset"] or name == "sentence_transformer")
                native["unavailable"].append(dict(platform=platform, algorithms=[name], group_id=group["id"],
                    status="unsupported_binary" if selected else "not_selected",
                    reason=CLOSURE if selected else "Excluded by synthetic fixture policy."))
        data[("ML-receipts-" + platform, "optional-ml-catalogue-" + platform + "-cp312.json")] = native
        data[("ML-receipts-" + platform, "pretrained-provisioning-" + platform + ".json")] = receipt
    return data


class InstalledMLMatrix(unittest.TestCase):
    def setUp(self):
        self.data = fixtures()
        self.target = self.data["ML-receipts-win-x64", "optional-ml-catalogue-win-x64-cp312.json"]
        self.probe = self.data["ML-receipts-win-x64", "pretrained-provisioning-win-x64.json"]
        self.boost, self.encoder = self.target["packs"]

    def review(self):
        with patch.object(ml.builder, "source_identity", return_value=SOURCE), \
             patch.object(ml, "installed_source", return_value=dict(source_commit=HEAD, source_hash_format="utf8-lf",
                          engine_sha256=SOURCE["source_sha256"])), \
             patch.object(ml, "check_installed", return_value=dict(execution_mode="fixture")) as installed:
            result = ml.verify_ml(lambda d, f: self.data[d, f], HEAD)
            self.assertEqual(installed.call_count, len(ml.PLATFORMS))
            self.assertEqual(set(result["platforms"]), ml.PLATFORMS)
            return result

    def reject(self, item, field, wrong):
        with patch.dict(item, {field: wrong}), self.assertRaises(ValueError):
            self.review()

    def test_exact_registry_and_explicit_unavailable_targets(self):
        self.assertEqual(ml.PLATFORMS, {"win-x64", "win-arm64"})
        out = self.review()
        self.assertEqual((out["bundled_retained"], out["optional_retained"]), (51, 18))
        self.assertEqual(out["fit_predict_platforms"], ["win-x64"])
        self.assertEqual(out["encoder_platforms"], ["win-x64"])
        self.assertEqual(out["platforms"]["win-arm64"]["executed"], {})
        self.assertEqual(len(out["platforms"]["win-arm64"]["unavailable"]), 18)
        self.assertEqual(out["platforms"]["win-x64"]["executed"]["lightgbm"]["scores"], 80)
        adapters = ml.builder.get_algorithms()
        with patch.object(ml.builder, "get_algorithms", return_value=adapters[1:]), self.assertRaises(ValueError):
            ml.registry()

    def test_missing_duplicate_unavailable_and_stale_target_receipts_fail(self):
        self.reject(self.target, "source_dirty", True)
        self.reject(self.target, "source_commit", "f"*40)
        self.reject(self.target, "model_policy_sha256", "d"*64)
        self.reject(self.target, "unavailable", self.target["unavailable"][1:])
        self.reject(self.target, "unavailable", self.target["unavailable"] * 2)
        self.reject(self.target["unavailable"][0], "status", "failed")
        self.reject(self.target, "packs", self.target["packs"] * 2)
        self.reject(self.data["ML-receipts-win-arm64", "pretrained-provisioning-win-arm64.json"], "passed", True)
        for rid in sorted(ml.PLATFORMS):
            with self.subTest(rid=rid), patch.dict(self.data):
                del self.data["ML-receipts-"+rid, "optional-ml-catalogue-"+rid+"-cp312.json"]
                with self.assertRaises(ValueError):
                    self.review()

    def test_historical_five_platform_ml_receipts(self):
        with patch.object(ml, "PLATFORMS", ml.PLATFORMS | {"win-x86", "linux-x64", "linux-arm64"}):
            self.data = fixtures()
            self.assertEqual(len(self.review()["platforms"]), 5)
            del self.data["ML-receipts-linux-x64", "optional-ml-catalogue-linux-x64-cp312.json"]
            with self.assertRaises(ValueError):
                self.review()

    def test_admission_without_actual_supervised_fit_and_complete_scores_fails(self):
        trial = self.boost["verification"]["algorithms"][1]
        for field, value in (("fit_executed", 1), ("fit_executed", False), ("duration_ms", float("nan")),
                             ("scores", 79), ("scores", True), ("score_kind", "unverified")):
            self.reject(trial, field, value)
        self.reject(self.boost["verification"], "archive_sha256", "1"*64)
        self.reject(self.boost["verification"], "network_used", True)
        self.reject(self.boost["python"], "abi", "cp311")
        self.reject(self.boost["provenance"], "source_builds", False)
        self.reject(self.boost["provenance"]["wheels"][0], "version", "1.0")
        self.reject(self.boost["provenance"]["wheels"][0], "url", "https://example.invalid/script.py")
        for suffix in ("cp312-cp312-win_arm64", "cp313-cp313-win_amd64", "py3-none-linux_x86_64"):
            self.reject(self.boost["provenance"]["wheels"][0], "url",
                        "https://files.pythonhosted.org/lightgbm-4.7.0-" + suffix + ".whl")

    def test_neural_support_requires_bound_weights_correct_order_and_restart_budget(self):
        trial = self.encoder["verification"]["algorithms"][0]
        for scores in ([0.1, 0.5], [0.2, 0.2], [True, False], [float("inf"), 0.1]):
            self.reject(trial, "observed_scores", scores)
        self.reject(self.encoder, "cpu_torch_wheel", {})
        self.reject(self.encoder["verification"]["model_assets"][0], "content_sha256", "9"*64)
        self.reject(self.probe, "model_content_sha256", "0"*64)
        self.reject(self.probe["qualification"], "probe_sha256", "1"*64)
        self.reject(self.probe["qualification"], "request_elapsed_ms", [3600, 2, 3])
        self.reject(self.probe["qualification"], "correct", 2)
        self.reject(self.probe["requests"][1], "bytes", 119)
        self.reject(self.probe["ordinary_request_after_restart"], "wall_ms", 1201)
        self.reject(self.probe["idle_rewarm"], "network_used", True)
