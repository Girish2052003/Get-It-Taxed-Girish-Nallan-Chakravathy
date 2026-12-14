"""Cross-check hosted JSON receipts for the installed registry and optional CPU workers.

The publisher gate still needs the actual libraries and weights. Optional worker
checks ran in isolated interpreters with deliberate provisioning, not the desktop.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote, urlsplit

import build_optional_ml_catalogue as builder
from getittaxed.intelligence.library_packs import MAX_BYTES
from getittaxed.intelligence.registry import AlgorithmRegistry
from optional_ml_models import content_fingerprint, load_model_policy, model_filename, model_id
from verify_alia_installation import source_identity as installed_source, validate_result
from verify_pretrained_release import validate as validate_pretrained
from verify_v06_requirements import CANDIDATE, PLATFORMS, demand, finite_measurement, positive_integer

# Retain the actual baseline identities, so replacing an adapter and keeping
# the population size cannot establish retention.
BUNDLED = frozenset("""
active_learning apriori autoencoder bayesian_bootstrap_ensemble bayesian_optimization bm25 change_point
conformal_prediction content_recommendation contextual_bandit cusum dbscan ddm decision_tree ensemble_selection
ewma extra_trees fellegi_sunter few_shot_prototypes fp_growth ftrl gaussian_mixture hidden_markov hungarian
isolation_forest isotonic_regression jaro_winkler kmeans latent_semantic levenshtein linear_svm
local_outlier_factor lsh markov_workflow matrix_profile minhash naive_bayes online_sgd page_hinkley
pairwise_ranker passive_aggressive platt_scaling quantile_regression random_forest robust_pca rrf
seasonal_decomposition task_similarity_portfolio tfidf thompson_sampling ucb
""".split())
SCORES = {
    **dict.fromkeys(("lightgbm", "xgboost", "catboost", "online_bagging", "hoeffding_tree", "adaptive_random_forest"),
                    "model_probability_uncalibrated"),
    "lambdamart": "lambdamart_rank_score", "half_space_trees": "half_space_anomaly", "adwin": "adwin_change_indicator",
    "one_class_svm": "one_class_anomaly_margin", "robust_covariance": "robust_mahalanobis_squared",
    "hdbscan": "hierarchical_density_outlier", "hnsw": "approximate_cosine",
    "conditional_random_field": "crf_state_probability_uncalibrated", "sentence_transformer": "neural_embedding_cosine",
    "cross_encoder": "cross_encoder_model_score", "named_entity_recognition": "token_label_confidence_uncalibrated",
    "sequence_classifier": "neural_class_probability_uncalibrated",
}
# Authored three-query retrieval probe in intelligence/alia/bootstrap.py.
PROBES = "90b3191958c1c28197b13130fe3d21455ae0b3ad3871ddc091b7a6d4a62bd05c"
PYTHON = dict(implementation="cpython", major=3, minor=12, abi="cp312")


def fields(item, **expected):
    demand(isinstance(item, dict), "Expected an ML receipt object")
    for key, value in expected.items():
        demand(key in item and type(item[key]) is type(value) and item[key] == value, "Invalid ML field " + key)


def digest(value):
    demand(isinstance(value, str) and builder.SHA256.fullmatch(value), "Missing ML commitment")
    return value


def registry():
    candidates = builder.get_algorithms()
    registered = AlgorithmRegistry(candidates)
    algorithms = {adapter.spec.id: registered.get(adapter.spec.id) for adapter in candidates}
    demand(BUNDLED <= {k for k, a in algorithms.items() if a.spec.backend == "builtin"}
           and set(SCORES) == {k for k, a in algorithms.items() if a.spec.backend == "optional"},
           "The application changed a required adapter or added an unreviewed optional adapter")
    return algorithms


def check_stage(data, source):
    fields(data, schema=1, kind=builder.KIND, **source, policy_sha256=builder.source_text_digest(builder.POLICY),
           model_policy_sha256=builder.source_text_digest(builder.MODEL_POLICY))
    for key in ("packs", "unavailable"):
        demand(isinstance(data.get(key), list) and len(data[key]) <= 100, "Invalid ML evidence population")


def check_file(pack, name):
    fields(pack, filename=name)
    url = builder.release_base(pack["url"])
    demand(url.endswith("/" + name) and url == pack["url"], "Misidentified ML archive URL")
    digest(pack["sha256"])
    demand(positive_integer(pack["bytes"]) and pack["bytes"] <= builder.MAX_ARCHIVE_BYTES, "Invalid ML archive size")
    return url.rsplit("/", 1)[0]


def check_model(stage):
    fields(stage, stage="model_assets", unavailable=[])
    models = load_model_policy()["models"]
    demand(len(models) == len(stage["packs"]) == 1, "Expected the published encoder only")
    model, pack = models[0], stage["packs"][0]
    files = {path: {"bytes": record["bytes"], "sha256": record["sha256"]} for path, record in model["files"].items()}
    fields(pack, kind="model_asset", platform="any", id=model_id(model), algorithms=[model["algorithm_id"]],
           provenance=model["provenance"], file_count=len(files), extracted_bytes=sum(r["bytes"] for r in files.values()),
           publisher={k: model[k] for k in ("repository", "revision")}, content_sha256=content_fingerprint(files))
    fields(pack["verification"], format_admission_passed=True, publisher_files_checked=len(files),
           archive_sha256=pack["sha256"], content_sha256=pack["content_sha256"],
           functional_status="requires_native_library_and_worker_check",
           semantic_quality_verified=False, financial_quality_verified=False)
    return pack, check_file(pack, model_filename(model))


def normal(value):
    return re.sub("[-_.]+", "-", value).casefold()


def check_wheel(wheel, platform):
    """Compare the recorded wheel tags with the target, independent of the verifier host."""
    from packaging.tags import compatible_tags, cpython_tags
    from packaging.utils import parse_wheel_filename

    filename = unquote(urlsplit(wheel["url"]).path.rsplit("/", 1)[-1])
    name, version, _, tags = parse_wheel_filename(filename)
    demand(name == normal(wheel["name"]) and str(version) == wheel["version"], "Wheel filename and metadata disagree")
    if platform.startswith("win-"):
        targets = [{"win-x64": "win_amd64", "win-arm64": "win_arm64", "win-x86": "win32"}[platform]]
    else:
        arch = {"linux-x64": "x86_64", "linux-arm64": "aarch64"}[platform]
        targets = [tag.platform for tag in tags if re.fullmatch(r"(linux|manylinux[0-9_]+)_" + arch, tag.platform)]
    # Supplying no platforms to packaging would select the verifier's own host.
    targets = targets or ["any"]
    py = (PYTHON["major"], PYTHON["minor"])
    accepted = set(cpython_tags(python_version=py, abis=["cp312"], platforms=targets))
    accepted.update(compatible_tags(python_version=py, interpreter="cp312", platforms=targets))
    demand(not accepted.isdisjoint(tags), "Wheel targets a different processor or Python ABI")


def check_dependencies(pack, group, policy):
    neural = group["needs_model_asset"]
    provenance = pack["provenance"]
    fields(provenance, mode="pypi_binary_wheels" + ("_with_pinned_official_cpu_torch" if neural else ""),
           source_builds=0)
    wheels = provenance["wheels"]
    distributions = pack["distributions"]
    demand(isinstance(wheels, list) and isinstance(distributions, list) and 0 < len(wheels) <= 1000,
           "Missing compatible binary wheels")
    versions = {normal(r["name"]): r["version"] for r in distributions}
    demand(len(versions) == len(distributions) == len(wheels) == len({normal(w["name"]) for w in wheels}),
           "Unexpected or duplicated native distributions")
    pins = [r["requirement"] for r in policy["modules"].values()] + policy["constraints"]
    if neural:
        pins += policy["neural_constraints"]
    expected = {normal(p.split("==")[0]): p.split("==")[1] for p in pins}
    for req in group["requirements"]:
        name, version = req.split("==")
        demand(versions.get(normal(name)) == version, "Required native dependency missing")
    for wheel in wheels:
        check_wheel(wheel, pack["platform"])
        name = normal(wheel["name"])
        digest(wheel["sha256"])
        version = wheel["version"]
        demand(isinstance(version, str) and version and versions.get(name) == version == expected.get(name, version),
               "Native dependency version mismatch")
        url = urlsplit(wheel["url"])
        if neural and name == "torch":
            pin = policy["cpu_wheels"][pack["platform"] + "/cp312"]
            fields(pack, cpu_torch_wheel=pin)
            demand(wheel["sha256"] == pin["sha256"] and unquote(wheel["url"]) == unquote(pin["url"])
                   and wheel["licence"] == pin["licence"], "Unqualified Torch distribution")
        else:
            demand(url.scheme == "https" and url.netloc == "files.pythonhosted.org" and url.path.endswith(".whl")
                   and not url.query and not url.fragment, "Unverified binary dependency origin")
        demand(not name.startswith(("nvidia-", "cuda-", "cupy")) and name not in ("triton", "pytorch-triton"),
               "GPU dependencies in a CPU pack")


def check_execution(row, adapter):
    key = adapter.spec.id
    neural = getattr(adapter, "needs_asset", False)
    count = 2 if neural else 160 if adapter.spec.input_kind == "values" else 80
    fields(row, id=key, status="ok", scores=count, score_kind=SCORES[key], fit_executed=adapter.spec.supervised)
    demand(finite_measurement(row["duration_ms"]), "Missing or non-finite worker duration")
    if neural:
        fields(row, pretrained_asset_used=True, functional_probe_passed=True)
        scores = row["observed_scores"]
        demand(isinstance(scores, list) and len(scores) == 2 and all(type(x) in (float, int) for x in scores)
               and -1 <= scores[1] < scores[0] <= 1, "Encoder retrieval order or range mismatch")
    else:
        demand("pretrained_asset_used" not in row and "functional_probe_passed" not in row,
               "Unexpected pretrained inference claim")
    return {k: row[k] for k in ("fit_executed", "scores", "score_kind", "duration_ms")}


def check_pack(pack, platform, group, policy, adapters, model, base):
    suffix = f"{platform}-cp312"
    fields(pack, kind="library_pack", platform=platform, python=PYTHON, id=f"{group['id']}-{suffix}",
           group_id=group["id"], capabilities=group["capabilities"])
    builder.checked_python(pack["python"])
    demand(check_file(pack, f"GetItTaxed-optional-ml-{suffix}-{group['id']}.gitml") == base, "ML release URL mismatch")
    demand(positive_integer(pack["expanded_bytes"]) and pack["expanded_bytes"] <= MAX_BYTES, "Invalid expanded size")
    check_dependencies(pack, group, policy)
    verified = pack["verification"]
    fields(verified, passed=True, archive_sha256=pack["sha256"], network_used=False,
           child_process_used=True, parent_optional_modules_absent=True, population_unchanged_after_execution=True,
           semantic_quality_verified=False, financial_quality_verified=False, distributions=pack["distributions"])
    algorithms = [k for k in group["algorithms"] if not group["needs_model_asset"] or k in model["algorithms"]]
    demand(group["default"] and algorithms and algorithms == pack["algorithms"]
           and algorithms == [item["id"] for item in verified["algorithms"]], "Unadmitted or unevaluated optional adapter")
    assets = []
    if group["needs_model_asset"]:
        fields(pack, required_model_assets=[model["id"]])
        assets.append(dict(algorithm_id="sentence_transformer", id=model["id"], archive_sha256=model["sha256"],
                           content_sha256=model["content_sha256"], model_policy_sha256=builder.source_text_digest(builder.MODEL_POLICY),
                           functional_probe_passed=True, probe_kind="authored_retrieval_smoke",
                           semantic_quality_verified=False, financial_quality_verified=False))
    demand(json.dumps(verified["model_assets"], sort_keys=True) == json.dumps(assets, sort_keys=True), "Incorrect executed assets")
    return {r["id"]: check_execution(r, adapters[r["id"]]) for r in verified["algorithms"]}


def qualification(record, platform, source, model, eligible):
    if not eligible:
        fields(record, status="unavailable", runtime=platform, passed=None)
        demand(isinstance(record.get("reason"), str) and record["reason"].strip()
               and set(record) == {"status", "runtime", "passed", "reason"}, "Unsupported model claimed execution")
        return {"status": "unavailable"}
    fields(record, artifact_source_commit=source["source_commit"], source_identity=source, runtime=platform,
           repeated_downloads=0, transport_fixture="streams actual adjacent release archives through HTTPX MockTransport")
    measured = record["qualification"]
    fields(measured, benchmark_kind="authored_local_retrieval_smoke_check", status="evaluated", probe_sha256=PROBES,
           passed=True, probes=3, correct=3, qualification_budget_ms=30000, financial_authority=False,
           semantic_quality_established=False, started_warm=False, asset_sha256=model["content_sha256"])
    elapsed, budgets = measured["request_elapsed_ms"], measured["request_budgets_ms"]
    demand(isinstance(elapsed, list) and isinstance(budgets, list) and len(elapsed) == len(budgets) == 3
           and all(positive_integer(b) and b <= 30000 and finite_measurement(t) and t <= b
                   for b, t in zip(budgets, elapsed))
           and budgets == sorted(budgets, reverse=True), "Unmeasured or over-budget pretrained probe")
    duration, cold = measured["elapsed_ms"], measured["cold_start_ms"]
    demand(finite_measurement(record["duration_ms"], positive=True) and finite_measurement(duration, positive=True)
           and sum(elapsed) <= duration + 0.003 and duration <= min(record["duration_ms"], 30000)
           and cold == elapsed[0] == record["cold_after_restart"]["observed_cold_ms"],
           "Inconsistent measured inference durations")
    return {"status": "qualified", "probes": measured["correct"], "cold_start_ms": cold,
            "elapsed_ms": duration, "before_restart_ms": record["ordinary_request_before_restart"]["wall_ms"],
            "after_restart_ms": record["ordinary_request_after_restart"]["wall_ms"]}


def dispositions(entries, platform, groups, executions, model):
    unavailable = {}
    for entry in entries:
        fields(entry, platform=platform)
        group = groups[entry["group_id"]]
        reason, identifiers = entry["reason"], entry["algorithms"]
        demand(isinstance(reason, str) and reason.strip() and isinstance(identifiers, list) and identifiers,
               "An unqualified dependency needs an explicit disposition")
        for key in identifiers:
            demand(key in group["algorithms"] and key not in unavailable and key not in executions,
                   "Overlapping or misassigned optional adapter")
            selected = group["default"] and (not group["needs_model_asset"] or key in model["algorithms"])
            status = "unsupported_binary" if selected else "not_selected"
            fields(entry, status=status)
            if selected:
                demand(reason.startswith("BinaryUnavailable: No complete compatible binary-wheel closure")
                       or (group["needs_model_asset"] and platform == "win-x86"
                           and reason == "No exact official CPU PyTorch wheel is pinned for this platform/ABI."),
                       "Failed attempts are not evidence of binary incompatibility")
            unavailable[key] = status
    demand(executions.keys() | unavailable.keys() == SCORES.keys(), "Unaccounted optional adapter")
    return unavailable


def check_target(native, receipt, platform, source, policy, adapters, model, base):
    check_stage(native, source)
    fields(native["runtime"], platform=platform, python=PYTHON)
    builder.checked_python(native["runtime"]["python"])
    groups = {item["id"]: item for item in builder.registry_groups(policy, algorithms=adapters.values())}
    executed, archives = {}, {}
    for pack in native["packs"]:
        group = groups[pack["group_id"]]
        checked = check_pack(pack, platform, group, policy, adapters, model, base)
        demand(not executed.keys() & checked.keys(), "Repeated optional execution")
        executed.update(checked)
        archives[pack["id"]] = pack["sha256"]
    unavailable = dispositions(native["unavailable"], platform, groups, executed, model)
    pretrained = qualification(receipt, platform, source, model, "sentence_transformer" in executed)
    # Reuse the release's qualification and budget gate on the exact metadata.
    # No archive content is loaded or executed by this receipt comparison.
    with tempfile.TemporaryDirectory() as raw:
        path = Path(raw) / ("pretrained-provisioning-" + platform + ".json")
        path.write_text(json.dumps(receipt, allow_nan=False), encoding="utf-8")
        validate_pretrained({**source, "runtimes": [native["runtime"]], "packs": [model, *native["packs"]]}, raw)
    return {"executed": executed, "unavailable": unavailable, "pretrained": pretrained, "archive_sha256": archives}


def check_installed(read, platform, expected):
    folder = ("Windows-validation-evidence-" + platform[4:] if platform.startswith("win-")
              else "POSIX-validation-evidence-" + platform)
    actual = read(folder, "alia-installed.json")
    validate_result(actual, platform, CANDIDATE, expected_source=expected)
    return {"execution_mode": actual["execution_mode"], "private_runtime_sha256": actual["private_runtime_sha256"]}


def verify_ml(read, sha):
    """Read each complete per-job population through the caller's artifact commitment function."""
    source = builder.source_identity()
    installed = installed_source()
    fields(source, source_commit=sha, source_dirty=False, source_hash_format="utf8-lf", application_version=CANDIDATE)
    fields(installed, source_commit=sha, source_hash_format="utf8-lf")
    demand(all(installed["engine_sha256"].get(k) == v for k, v in source["source_sha256"].items()
               if k.startswith("engine/")), "ML worker sources differ from the installed engine")
    try:
        policy = builder.load_policy(builder.POLICY)
        adapters = registry()
        stage = read("ML-receipts-model-assets", "optional-ml-catalogue-model-assets.json")
        check_stage(stage, source)
        model, base = check_model(stage)
        platforms = {}
        seen = {model["sha256"]}
        for rid in sorted(PLATFORMS):
            folder = "ML-receipts-" + rid
            native = read(folder, "optional-ml-catalogue-" + rid + "-cp312.json")
            provisioned = read(folder, "pretrained-provisioning-" + rid + ".json")
            data = check_target(native, provisioned, rid, source, policy, adapters, model, base)
            data.update(check_installed(read, rid, installed))
            for checksum in data["archive_sha256"].values():
                demand(checksum not in seen, "Duplicate archive across distinct optional identities")
                seen.add(checksum)
            platforms[rid] = data
    except (AttributeError, KeyError, TypeError, IndexError, OverflowError) as error:
        raise ValueError("Malformed ML qualification receipt") from error
    fits = [k for k, row in platforms.items() if {"lambdamart", "lightgbm"} <= row["executed"].keys()]
    encoders = [k for k, row in platforms.items() if row["pretrained"]["status"] == "qualified"]
    demand(fits and encoders, "No supervised LightGBM execution or no qualified local encoder")
    return {"bundled_retained": len(BUNDLED), "optional_retained": len(SCORES), "platforms": platforms,
            "encoder_platforms": encoders, "fit_predict_platforms": fits, "model_content_sha256": model["content_sha256"],
            "limits": [
                "The installed lifecycle binds engine code and the private runtime. Separate CPython workers ran optional packs.",
                "Only the listed optional adapters executed. The baseline does not select XGBoost, CatBoost or trained classifiers or rankers.",
                "Provisioning streamed actual archives through a simulated transport. Idle conditions were simulated.",
                "These receipts establish synthetic execution. Semantic quality, financial accuracy and release archive admission require separate checks."]}
