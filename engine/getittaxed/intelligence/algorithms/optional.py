"""Executable optional adapters. Nothing here installs code or downloads models.

Optional fitted libraries are reconstructed from bounded, validated JSON training
examples. This avoids pickle/joblib and cross-version executable model imports;
its extra fitting cost is included in the observed latency and selection budget.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import threading
from importlib.machinery import PathFinder
import math
from pathlib import Path

from ..contracts import Algorithm, AlgorithmSpec
from .. import acceleration
from ..file_changes import current_change_guard, guard_unchanged
from ..library_packs import linked
from .common import abstain, bound, features, items, matrix, number, params, query_groups, result, sequence_groups, training
from .reliability import stream
from .supervised import CLASSIFY, RANK, classify_output
from .unsupervised import rows_from

_ASSET_CACHE = {}
_ASSET_GUARDS = {}
_ASSET_LOCK = threading.RLock()
_NEURAL_MODEL_CACHE = {}
_NEURAL_MODEL_LOCK = threading.RLock()


def _asset_cleanup_identities(value, *, resolve_paths):
    supplied = Path(value)
    identities = {Path(os.path.abspath(supplied))}
    if resolve_paths:
        try:
            if not any(linked(candidate) for candidate in (*reversed(supplied.parents), supplied)):
                identities.add(supplied.resolve())
        except (OSError, ValueError, RuntimeError):
            # Missing/replaced paths still own their original lexical handles.
            pass
    return identities


def discard_local_asset_cache(paths=(), *, under=None, resolve_paths=True):
    """Release owned asset handles on configuration removal or shutdown."""
    roots = set()
    for path in paths:
        if isinstance(path, str) and path:
            roots.update(_asset_cleanup_identities(path, resolve_paths=resolve_paths))
    parents = _asset_cleanup_identities(under, resolve_paths=resolve_paths) if under is not None else set()
    with _ASSET_LOCK:
        for key in list(set(_ASSET_CACHE) | set(_ASSET_GUARDS)):
            identities = {Path(key[0])}
            guard = _ASSET_GUARDS.get(key)
            captured = getattr(guard, "identity", None)
            if isinstance(captured, tuple) and captured and isinstance(captured[0], str):
                # The native guard retains the admitted spelling, which can
                # differ from Windows' canonical short-name/case expansion.
                identities.update(_asset_cleanup_identities(captured[0], resolve_paths=False))
            if identities & roots or any(path.is_relative_to(parent) for path in identities for parent in parents):
                guard = _ASSET_GUARDS.pop(key, None)
                if guard is not None:
                    guard.close()
                _ASSET_CACHE.pop(key, None)


def discard_replaced_asset_caches(previous, current):
    retained = {asset.get("path") for asset in current.values() if isinstance(asset, dict)}
    discard_local_asset_cache([asset.get("path") for asset in previous.values()
        if isinstance(asset, dict) and asset.get("path") not in retained])


def retained_neural_model(mode, root, trust, config, loader, *, device="cpu"):
    """Retain one immutable model, never caller text, embeddings or decisions.

    Full asset validation happens before this helper on every request. The
    process boundary releases all cached weights when admission changes,
    resource limits interrupt work, or the worker closes.
    """
    asset = (config or {}).get("local_asset") or {}
    pinned = (isinstance(asset, dict) and asset.get("sha256") and asset.get("files")
              and trust == "content_hashes_verified")
    key = (mode, str(root.resolve()), asset["sha256"], device) if pinned else None
    with _NEURAL_MODEL_LOCK:
        if key is not None and _NEURAL_MODEL_CACHE.get("key") == key:
            return _NEURAL_MODEL_CACHE["model"], True
        previous_key = _NEURAL_MODEL_CACHE.get("key")
        _NEURAL_MODEL_CACHE.clear()
        # These optional CPU probes share one bounded local worker. Avoid
        # unconstrained native thread pools competing with foreground work.
        import torch
        if previous_key is not None:
            acceleration.release_accelerator(torch, {"device": previous_key[-1]})
        torch.set_num_threads(1)
        model = loader()
        if key is not None:
            _NEURAL_MODEL_CACHE.update(key=key, model=model)
        return model, bool(key is not None)


def dependencies(names, config=None):
    missing = []
    for name in names:
        try:
            found = importlib.util.find_spec(name)
        except (ImportError, ModuleNotFoundError, ValueError):
            found = None
        if found is None:
            roots = (config or {}).get("_dependency_paths", [])
            if not isinstance(roots, list) or any(not isinstance(p, str) or not Path(p).is_absolute() for p in roots):
                raise ValueError("Admitted dependency roots must be absolute paths supplied by the runtime")
            # PathFinder with an explicit search path does not change sys.path,
            # import the package, or process .pth startup code in the parent.
            found = PathFinder.find_spec(name, roots) if roots else None
        if found is None:
            missing.append(name)
    return missing


class AssetAdmissionChanged(ValueError):
    """The observed guard changed or signalled after a complete hash proof."""


def local_asset(config, *, check_cancel=None):
    for attempt in range(2):
        try:
            return _local_asset(config, check_cancel=check_cancel)
        except Exception as error:
            asset = params(config).get("local_asset")
            path = asset.get("path") if isinstance(asset, dict) else asset
            if isinstance(path, str) and path and Path(path).is_absolute():
                # A rejected root/ancestor may now redirect to an unrelated
                # model. Discard its original proof without following the link.
                discard_local_asset_cache([path], resolve_paths=False)
            if not isinstance(error, AssetAdmissionChanged) or attempt:
                raise
            # A delayed Windows metadata notification cannot authorize cache
            # reuse. One new guard and complete population/hash pass may prove
            # the same pinned bytes; repeated signals still fail closed.


def _local_asset(config, *, check_cancel=None):
    asset = params(config).get("local_asset")
    path = asset.get("path") if isinstance(asset, dict) else asset
    if not isinstance(path, str) or not path or not Path(path).is_absolute():
        raise ValueError("An explicitly configured absolute local model directory is required")
    root = Path(path)
    if not root.is_dir():
        raise ValueError("The local model directory is missing or linked")
    # Inspect the supplied spelling before resolve() chooses a cache identity.
    # Windows junctions/reparse points are not necessarily is_symlink(), and
    # an ancestor link must not disappear during path normalization.
    if any(linked(candidate) for candidate in (*reversed(root.parents), root)):
        raise ValueError("Local model paths must not contain links, junctions or reparse points")
    files = []
    for candidate in root.rglob("*"):
        if check_cancel:
            check_cancel()
        if linked(candidate):
            raise ValueError("Local model assets must not contain links, junctions or reparse points")
        if candidate.is_file():
            files.append(candidate)
    if len(files) > bound(config, "max_asset_files", 10000):
        raise ValueError("The local model asset exceeds its file budget")
    if any(linked(p) for p in root.rglob("*")):
        raise ValueError("Local model assets must not contain links")
    pin = asset.get("files") if isinstance(asset, dict) else None
    expected = asset.get("sha256") if isinstance(asset, dict) else None
    if expected is not None and (not isinstance(expected, str) or len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected.lower())):
        raise ValueError("The local asset SHA-256 commitment is invalid")
    if pin:
        actual = {p.relative_to(root).as_posix() for p in files}
        if actual != set(pin):
            raise ValueError("Local model file population differs from its admitted commitment")
    if pin or expected:
        fingerprint = tuple((p.relative_to(root).as_posix(), s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode)
                            for p in sorted(files) for s in [p.stat()])
        key = (str(root.resolve()), json.dumps(pin, sort_keys=True), expected)
        with _ASSET_LOCK:
            if key not in _ASSET_GUARDS and len(_ASSET_GUARDS) >= 32:
                for discarded in _ASSET_GUARDS.values():
                    discarded.close()
                _ASSET_GUARDS.clear()
                _ASSET_CACHE.clear()
            guard, reusable = current_change_guard(root, _ASSET_GUARDS.get(key), required=os.name == "nt")
            if guard is None:
                _ASSET_GUARDS.pop(key, None)
            else:
                _ASSET_GUARDS[key] = guard
            if not reusable:
                _ASSET_CACHE.pop(key, None)
            if _ASSET_CACHE.get(key) == fingerprint:
                return root, "content_hashes_verified"
        actual_hashes = {}
        for path in files:
            name = path.relative_to(root).as_posix()
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    if check_cancel:
                        check_cancel()
                    digest.update(block)
            actual_hashes[name] = digest.hexdigest()
            if pin and digest.hexdigest() != pin[name]:
                raise ValueError("A local model file differs from its admitted hash")
        commitment = hashlib.sha256(json.dumps(actual_hashes, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()
        if expected and commitment != expected.lower():
            raise ValueError("The local model directory differs from its aggregate SHA-256 commitment")
        current_files = sorted(p for p in root.rglob("*") if p.is_file())
        current_fingerprint = tuple((p.relative_to(root).as_posix(), s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode)
                                    for p in current_files for s in [p.stat()])
        changed = (current_fingerprint != fingerprint or any(linked(p) for p in root.rglob("*"))
                   or any(linked(p) for p in (*reversed(root.parents), root)))
        with _ASSET_LOCK:
            # The completed hashes belong to this exact guard. A concurrent
            # admission must not pair them with a replacement guard that did
            # not observe the same interval. Validate and publish atomically.
            notified = not changed and (_ASSET_GUARDS.get(key) is not guard or not guard_unchanged(guard))
            if changed or notified:
                _ASSET_CACHE.pop(key, None)
                discarded = _ASSET_GUARDS.pop(key, None)
                if discarded is not None:
                    discarded.close()
                if notified:
                    wait = getattr(guard, "last_wait_result", None)
                    detail = " (notification wait result " + str(wait) + ")" if wait is not None else ""
                    raise AssetAdmissionChanged("The local model directory changed while its hashes were checked" + detail)
                raise ValueError("The local model directory changed while its hashes were checked")
            if len(_ASSET_CACHE) >= 32:
                _ASSET_CACHE.clear()
                for discarded in _ASSET_GUARDS.values():
                    if discarded is not guard:
                        discarded.close()
                _ASSET_GUARDS.clear()
                if guard is not None:
                    _ASSET_GUARDS[key] = guard
            if os.name != "nt" or guard is not None:
                _ASSET_CACHE[key] = fingerprint
    return root, "content_hashes_verified" if pin or expected else "locally_provided_unpinned"


class OptionalAlgorithm(Algorithm):
    requires = ()
    needs_asset = False

    def availability(self, config=None):
        missing = dependencies(self.requires, config)
        if missing:
            return {"available": False, "reason": "Optional local libraries are absent: " + ", ".join(missing)}
        if self.needs_asset:
            try:
                _, trust = local_asset(config)
            except (OSError, ValueError) as exc:
                return {"available": False, "reason": str(exc)}
            return {"available": True, "reason": "Local libraries and model directory are present", "asset_trust": trust}
        return {"available": True, "reason": "Required optional local libraries are installed"}

    def require(self, config):
        available = self.availability(config)
        if not available["available"]:
            raise ValueError(available["reason"])


class Boosting(OptionalAlgorithm):
    def __init__(self, mode):
        self.mode = mode
        # These adapters call the libraries' sklearn interfaces, whose wheels
        # do not necessarily declare scikit-learn as a core dependency.
        self.requires = ("lightgbm", "sklearn") if mode in {"lightgbm", "lambdamart"} else ("xgboost", "sklearn") if mode == "xgboost" else (mode,)
        self.spec = AlgorithmSpec(mode, "retrieval" if mode == "lambdamart" else "document",
                                  ("retrieval_ranking",) + RANK if mode == "lambdamart" else CLASSIFY,
                                  supervised=True, min_samples=4, backend="optional", complexity=5,
                                  target_kind="ranking" if mode == "lambdamart" else "classification",
                                  description="Native library gradient-boosted trees" if mode != "lambdamart" else "LightGBM LambdaMART with genuine query groups")

    def build(self, samples, config):
        data, names = matrix(samples, config=config)
        classes = sorted({str(s["y"]) for s in samples})
        labels = [classes.index(str(s["y"])) for s in samples]
        if len(classes) < 2 or not names:
            raise ValueError("Boosting needs features and at least two observed label values")
        rounds = bound(config, "n_estimators", 24, high=500)
        if self.mode in {"lightgbm", "lambdamart"}:
            import lightgbm
            options = {"n_estimators": rounds, "n_jobs": 1, "random_state": 17, "verbosity": -1, "min_child_samples": 1}
            if self.mode == "lambdamart":
                groups = query_groups(samples)
                relevance = sorted({number(sample["y"]) for sample in samples})
                labels = [relevance.index(number(sample["y"])) for sample in samples]
                if not any(len({labels[i] for i in group}) > 1 for group in groups):
                    raise ValueError("LambdaMART needs different relevance labels within the same audit query")
                order = [i for group in groups for i in group]
                model = lightgbm.LGBMRanker(objective="lambdarank", label_gain=list(range(len(relevance))), **options)
                model.fit([data[i] for i in order], [labels[i] for i in order], group=[len(group) for group in groups])
                return model, names, classes
            model = lightgbm.LGBMClassifier(**options)
        elif self.mode == "xgboost":
            import xgboost
            model = xgboost.XGBClassifier(n_estimators=rounds, max_depth=bound(config, "max_depth", 4, high=16), n_jobs=1, random_state=17, verbosity=0)
        else:
            import catboost
            model = catboost.CatBoostClassifier(iterations=rounds, depth=bound(config, "max_depth", 4, high=16), thread_count=1, random_seed=17, verbose=False, allow_writing_files=False)
        model.fit(data, labels)
        return model, names, classes

    def fit(self, samples, *, config=None, previous=None):
        self.require(config)
        samples = training(samples, config)
        self.build(samples, config)
        return {"examples": copy.deepcopy(samples), "samples": len(samples), "state_format": "validated_examples_replay"}

    def run(self, payload, *, state=None, config=None):
        self.require(config)
        if not state or not state.get("examples"):
            return abstain("This boosting model requires labelled training examples")
        model, names, classes = self.build(state["examples"], config)
        data, _ = matrix(items(payload, config), names, config)
        if not data:
            return abstain()
        if self.mode == "lambdamart":
            return result([float(x) for x in model.predict(data)], "lambdamart_rank_score")
        return classify_output(model.predict_proba(data).tolist(), classes)


class RiverOnline(OptionalAlgorithm):
    requires = ("river",)

    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "continual", CLASSIFY, supervised=True, online=True, min_samples=4,
                                  backend="optional", complexity=4, description="River " + mode.replace("_", " ") + " learned with predict/learn-one semantics")

    def build(self, samples, config):
        from river import ensemble, forest, tree
        if self.mode == "hoeffding_tree":
            model = tree.HoeffdingTreeClassifier(grace_period=bound(config, "grace_period", 20))
        elif self.mode == "adaptive_random_forest":
            model = forest.ARFClassifier(n_models=bound(config, "n_trees", 5, high=64), seed=17, grace_period=bound(config, "grace_period", 20))
        else:
            model = ensemble.BaggingClassifier(model=tree.HoeffdingTreeClassifier(grace_period=bound(config, "grace_period", 20)), n_models=bound(config, "n_trees", 5, high=64), seed=17)
        for sample in samples:
            model.learn_one(features(sample), str(sample["y"]))
        return model

    def fit(self, samples, *, config=None, previous=None):
        self.require(config)
        samples = list((previous or {}).get("examples", [])) + training(samples, config)
        samples = training(samples, config)
        self.build(samples, config)
        return {"examples": copy.deepcopy(samples), "samples": len(samples), "classes": sorted({str(s["y"]) for s in samples}), "state_format": "validated_examples_replay"}

    def run(self, payload, *, state=None, config=None):
        self.require(config)
        if not state or not state.get("examples"):
            return abstain()
        model = self.build(state["examples"], config)
        probabilities = []
        for row in items(payload, config):
            p = model.predict_proba_one(features(row))
            probabilities.append([float(p.get(label, 0)) for label in state["classes"]])
        return classify_output(probabilities, state["classes"])


class RiverUnsupervised(OptionalAlgorithm):
    requires = ("river",)

    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "analytics" if mode == "half_space_trees" else "reliability",
                                  ("anomaly_detection",) if mode == "half_space_trees" else ("reliability", "temporal_change"),
                                  input_kind="items" if mode == "half_space_trees" else "values", online=True,
                                  target_kind="diagnostic",
                                  backend="optional", complexity=3, description="River online half-space mass trees" if mode == "half_space_trees" else "River adaptive-window drift detection")

    def run(self, payload, *, state=None, config=None):
        self.require(config)
        if self.mode == "adwin":
            from river import drift
            model = drift.ADWIN(delta=number(params(config).get("delta", .002)))
            scores, changes = [], []
            for i, value in enumerate(stream(payload, config)):
                model.update(value)
                scores.append(float(model.drift_detected))
                if model.drift_detected:
                    changes.append(i)
            return result(scores, "adwin_change_indicator", details={"change_indices": changes})
        from river import anomaly
        data, names = matrix(rows_from(payload, config), config=config)
        if len(data) < 4 or not names:
            return abstain("Half-space trees require numeric reference observations")
        lows = [min(row[j] for row in data) for j in range(len(names))]
        spans = [max(1e-8, max(row[j] for row in data) - lows[j]) for j in range(len(names))]
        rows = [{key: (row[j] - lows[j]) / spans[j] for j, key in enumerate(names)} for row in data]
        model = anomaly.HalfSpaceTrees(n_trees=bound(config, "n_trees", 10, high=128), height=bound(config, "height", 6, high=12), window_size=max(2, min(len(data) // 2, 250)), seed=17)
        for row in rows:
            model.learn_one(row)
        return result([float(model.score_one(row)) for row in rows], "half_space_anomaly")


class SklearnAnomaly(OptionalAlgorithm):
    requires = ("sklearn", "numpy")

    def __init__(self, mode):
        self.mode = mode
        self.spec = AlgorithmSpec(mode, "analytics", ("anomaly_detection",), backend="optional", complexity=4,
                                  description="Kernel one-class support-vector machine" if mode == "one_class_svm" else "Minimum-covariance-determinant robust Mahalanobis distance")

    def run(self, payload, *, state=None, config=None):
        self.require(config)
        data, names = matrix(rows_from(payload, config), config=config)
        if not names or len(data) < max(4, len(names) + 2):
            return abstain("The estimator needs more observations than numeric dimensions")
        from sklearn.preprocessing import StandardScaler
        normalized = StandardScaler().fit_transform(data)
        if self.mode == "one_class_svm":
            from sklearn.svm import OneClassSVM
            model = OneClassSVM(nu=number(params(config).get("nu", .1)), gamma="scale").fit(normalized)
            scores = -model.decision_function(normalized)
        else:
            from sklearn.covariance import MinCovDet
            model = MinCovDet(random_state=17).fit(normalized)
            scores = model.mahalanobis(normalized)
        return result([float(x) for x in scores], "one_class_anomaly_margin" if self.mode == "one_class_svm" else "robust_mahalanobis_squared")


class HDBSCAN(OptionalAlgorithm):
    requires = ("hdbscan", "numpy")
    spec = AlgorithmSpec("hdbscan", "patterns", ("pattern_discovery",), backend="optional", complexity=4,
                         description="Hierarchical density-based cluster selection and outlier scoring")

    def run(self, payload, *, state=None, config=None):
        self.require(config)
        import hdbscan
        import numpy as np
        data, names = matrix(rows_from(payload, config), config=config)
        if len(data) < 4 or not names:
            return abstain("Hierarchical density learning needs at least four numeric observations")
        model = hdbscan.HDBSCAN(min_cluster_size=min(len(data) - 1, bound(config, "min_cluster_size", 5)), core_dist_n_jobs=1).fit(np.asarray(data, dtype=float))
        return result([float(x) for x in model.outlier_scores_], "hierarchical_density_outlier", labels=model.labels_.tolist())


class HNSW(OptionalAlgorithm):
    requires = ("hnswlib", "numpy")
    spec = AlgorithmSpec("hnsw", "retrieval", ("retrieval_ranking", "semantic_similarity"), backend="optional", complexity=3,
                         description="Hierarchical navigable small-world nearest-neighbor index over admitted vectors")

    def run(self, payload, *, state=None, config=None):
        self.require(config)
        import hnswlib
        import numpy as np
        current = items(payload, config)
        data, names = matrix(current, config=config)
        query = payload.get("query_features")
        if not data or not names or not isinstance(query, dict):
            return abstain("HNSW requires numeric candidate vectors and query_features in the same feature space")
        q, _ = matrix([{"features": query}], names, config)
        if not any(q[0]) or any(not any(row) for row in data):
            return abstain("Cosine indexing requires nonzero vectors")
        index = hnswlib.Index(space="cosine", dim=len(names))
        index.init_index(max_elements=len(data), ef_construction=100, M=16, random_seed=17)
        index.set_num_threads(1)
        index.add_items(np.asarray(data, dtype=np.float32), np.arange(len(data)))
        count = min(len(data), bound(config, "neighbors", 32))
        index.set_ef(max(count, 64))
        ids, distances = index.knn_query(np.asarray(q, dtype=np.float32), k=count)
        scores = [-1.] * len(data)
        for identifier, value in zip(ids[0], distances[0]):
            scores[int(identifier)] = 1 - float(value)
        return result(scores, "approximate_cosine", details={"retrieved_indices": ids[0].tolist(), "unretrieved_score": -1})


class CRF(OptionalAlgorithm):
    requires = ("sklearn_crfsuite",)
    spec = AlgorithmSpec("conditional_random_field", "spreadsheet", ("spreadsheet_structure",), input_kind="sequence", supervised=True,
                         min_samples=4, backend="optional", complexity=4, description="Linear-chain CRF fitted to grouped labelled row sequences")

    def build(self, samples, config):
        import sklearn_crfsuite
        groups = [[samples[index] for index in group] for group in sequence_groups(samples)]
        model = sklearn_crfsuite.CRF(algorithm="lbfgs", max_iterations=bound(config, "iterations", 40, high=300), all_possible_transitions=True)
        model.fit([[features(s) for s in group] for group in groups], [[str(s["y"]) for s in group] for group in groups])
        return model

    def fit(self, samples, *, config=None, previous=None):
        self.require(config)
        samples = training(samples, config)
        self.build(samples, config)
        return {"examples": copy.deepcopy(samples), "samples": len(samples), "state_format": "validated_examples_replay"}

    def run(self, payload, *, state=None, config=None):
        self.require(config)
        if not state or not state.get("examples"):
            return abstain()
        model = self.build(state["examples"], config)
        rows = [features(s) for s in items(payload, config)]
        labels = model.predict_single(rows)
        probabilities = model.predict_marginals_single(rows)
        classes = list(model.classes_)
        return result([float(p[label]) for p, label in zip(probabilities, labels)], "crf_state_probability_uncalibrated", labels=list(labels),
                      details={"classes": classes, "class_scores": [[float(p.get(label, 0)) for label in classes] for p in probabilities]})


class NeuralText(OptionalAlgorithm):
    needs_asset = True

    def __init__(self, mode):
        self.mode = mode
        self.requires = ("sentence_transformers", "torch") if mode in {"sentence_transformer", "cross_encoder"} else ("transformers", "torch", "safetensors")
        self.spec = AlgorithmSpec(mode, "semantic" if mode != "sequence_classifier" else "spreadsheet",
                                  ("semantic_similarity", "retrieval_ranking", "entity_resolution") if mode in {"sentence_transformer", "cross_encoder"} else (("semantic_similarity", "entity_resolution") if mode == "named_entity_recognition" else ("document_classification", "spreadsheet_structure")),
                                  backend="optional", complexity=8, description={
                                      "sentence_transformer": "Local Sentence Transformer shared Siamese encoder; multilingual only when the admitted model supports it",
                                      "cross_encoder": "Local cross-encoder joint pair scoring",
                                      "named_entity_recognition": "Local pretrained token-classification entity recognition",
                                      "sequence_classifier": "Local pretrained transformer sequence classification",
                                  }[mode])

    def availability(self, config=None):
        available = super().availability(config)
        if available["available"]:
            root, _ = local_asset(config)
            asset = (config or {}).get("local_asset") or {}
            if isinstance(asset, dict) and asset.get("archive_sha256") and asset.get("catalogue_source_id"):
                qualification = asset.get("functional_evaluation", {})
                qualified = (qualification.get("passed") is True and qualification.get("asset_sha256") == asset.get("sha256"))
                if not qualified and (config or {}).get("_asset_qualification") != asset.get("sha256"):
                    return {"available": False, "reason": "The reviewed model data awaits a passing bounded local functional check",
                            "functional_evaluation_status": qualification.get("status", "not_evaluated")}
            if not any(root.rglob("*.safetensors")):
                return {"available": False, "reason": "Neural assets require local safetensors weights; unsafe pickle weights are not admitted"}
            if any(p.suffix.lower() in {".bin", ".pt", ".pth", ".pickle", ".pkl", ".joblib"} for p in root.rglob("*") if p.is_file()):
                return {"available": False, "reason": "The neural asset contains an unsafe executable/pickle weight format"}
            modules = root / "modules.json"
            if modules.is_file():
                import json
                allowed = {"sentence_transformers.models." + name for name in ("Transformer", "Pooling", "Normalize", "Dense", "WeightedLayerPooling")}
                # Sentence Transformers 6 writes the same built-in classes at
                # their new module locations. No wildcard/custom module import.
                allowed.update({"sentence_transformers.base.modules.transformer.Transformer",
                                "sentence_transformers.base.modules.dense.Dense",
                                "sentence_transformers.base.modules.normalize.Normalize",
                                "sentence_transformers.sentence_transformer.modules.pooling.Pooling",
                                "sentence_transformers.sentence_transformer.modules.weighted_layer_pooling.WeightedLayerPooling"})
                try:
                    records = json.loads(modules.read_text(encoding="utf-8"))
                    if not isinstance(records, list) or any(not isinstance(r, dict) or r.get("type") not in allowed for r in records):
                        return {"available": False, "reason": "The sentence model requests an unadmitted custom executable module"}
                    for record in records:
                        relative = record.get("path", "")
                        if not isinstance(relative, str) or "\\" in relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
                            return {"available": False, "reason": "The sentence model module path escapes the admitted local asset"}
                except (OSError, ValueError, TypeError):
                    return {"available": False, "reason": "The sentence model module list is invalid"}
        return available

    @staticmethod
    def within_token_budget(model, texts, config, *, pairs=None):
        tokenizer = getattr(model, "tokenizer", None)
        if tokenizer is None:
            raise ValueError("This local neural model has no supported text tokenizer")
        maximum = bound(config, "max_tokens", 512, high=4096)
        for observed in (getattr(model, "max_seq_length", None), getattr(tokenizer, "model_max_length", None)):
            if isinstance(observed, int) and 0 < observed < 1000000:
                maximum = min(maximum, observed)
        if pairs is None:
            encoded = tokenizer(texts, truncation=False, padding=False)
        else:
            encoded = tokenizer([p[0] for p in pairs], [p[1] for p in pairs], truncation=False, padding=False)
        return all(len(ids) <= maximum for ids in encoded["input_ids"])

    def run(self, payload, *, state=None, config=None):
        self.require(config)
        root, trust = local_asset(config)
        current = items(payload, config)
        texts = [str(x.get("text", "")) for x in current]
        pairs = payload.get("pairs") if self.mode in {"sentence_transformer", "cross_encoder"} else None
        if pairs is not None:
            if not isinstance(pairs, list) or len(pairs) > bound(config, "max_items", 2048):
                raise ValueError("The neural pair budget was exceeded")
            if any(not isinstance(p, dict) and (not isinstance(p, (list, tuple)) or len(p) != 2) for p in pairs):
                raise ValueError("Each neural pair needs exactly two text inputs")
            pairs = [[str(p.get("left", "")), str(p.get("right", ""))] if isinstance(p, dict) else [str(p[0]), str(p[1])] for p in pairs]
            texts = [text for pair in pairs for text in pair]
        if not texts:
            return abstain("The local neural model needs text items")
        query = str(payload.get("query", ""))
        if sum(map(len, texts)) + (len(query) if pairs is None else 0) > bound(config, "max_text_characters", 100000, high=1000000):
            raise ValueError("The local neural text budget was exceeded")
        # Optional imports occur only during actual execution in the isolated
        # worker, after ordinary library and model integrity admission above.
        import torch
        weight_bytes = sum(path.stat().st_size for path in root.rglob("*.safetensors"))
        decision = acceleration.select_accelerator(torch, config or {}, weight_bytes=weight_bytes,
            item_count=len(texts) + int(pairs is None), max_tokens=bound(config, "max_tokens", 512, high=4096))
        try:
            output = self._run_on_device(root, trust, config, texts, pairs, query, decision["device"])
            if output.get("status") == "ok":
                decision = acceleration.verify_execution(torch, decision)
        except Exception as error:
            if decision["device"] == "cpu" or not acceleration.recoverable_device_error(error):
                raise
            # Drop traceback-owned tensors as well as cached weights before
            # releasing GPU allocator blocks and making one bounded CPU try.
            error_type = type(error).__name__
            error.__traceback__ = None
            with _NEURAL_MODEL_LOCK:
                _NEURAL_MODEL_CACHE.clear()
            acceleration.release_accelerator(torch, decision)
            attempted_device = decision["device"]
            # A fallback is another load: recheck current model integrity.
            root, trust = local_asset(config)
            output = self._run_on_device(root, trust, config, texts, pairs, query, "cpu")
            decision = acceleration.cpu_decision("device_execution_failed", attempted_device=attempted_device,
                                                  error_type=error_type)
        output.setdefault("details", {})["acceleration"] = decision
        return output

    def _run_on_device(self, root, trust, config, texts, pairs, query, device):
        if self.mode == "sentence_transformer":
            def load_sentence():
                from sentence_transformers import SentenceTransformer
                return SentenceTransformer(str(root), device=device, local_files_only=True, trust_remote_code=False,
                                           model_kwargs={"use_safetensors": True, "local_files_only": True})
            model, retained = retained_neural_model(self.mode, root, trust, config, load_sentence, device=device)
            encoded_texts = texts if pairs is not None else [query, *texts]
            if not self.within_token_budget(model, encoded_texts, config):
                return abstain("The local neural input exceeds its explicit token budget; no text was silently truncated")
            if pairs is not None:
                vectors = model.encode(texts, prompt="", normalize_embeddings=True, show_progress_bar=False,
                                       device=device, batch_size=bound(config, "batch_size", 32, high=32))
                return result([float((vectors[2 * i] * vectors[2 * i + 1]).sum()) for i in range(len(pairs))],
                              "shared_encoder_pair_cosine", details={"asset_trust": trust, "architecture": "shared_weight_siamese_encoder", "semantic_quality_verified": False,
                                                                    "model_cache_retained": retained})
            vectors = model.encode(encoded_texts, prompt="", normalize_embeddings=True, show_progress_bar=False,
                                   device=device, batch_size=bound(config, "batch_size", 32, high=32))
            scores = [float((v * vectors[0]).sum()) for v in vectors[1:]]
            return result(scores, "neural_embedding_cosine", details={"asset_trust": trust, "model_path": str(root), "model_cache_retained": retained})
        if self.mode == "cross_encoder":
            def load_cross_encoder():
                from sentence_transformers import CrossEncoder
                return CrossEncoder(str(root), device=device, local_files_only=True, trust_remote_code=False,
                                    model_kwargs={"use_safetensors": True, "local_files_only": True})
            model, retained = retained_neural_model(self.mode, root, trust, config, load_cross_encoder, device=device)
            pair_inputs = pairs if pairs is not None else [[query, text] for text in texts]
            if not self.within_token_budget(model, texts, config, pairs=pair_inputs):
                return abstain("The local neural input exceeds its explicit token budget; no text was silently truncated")
            predictions = model.predict(pair_inputs, show_progress_bar=False,
                                        batch_size=bound(config, "batch_size", 32, high=32))
            if len(predictions.shape) != 1:
                return abstain("This cross-encoder needs an explicitly supported scalar relevance head")
            return result([float(x) for x in predictions], "cross_encoder_model_score", details={"asset_trust": trust, "model_cache_retained": retained})
        from transformers import AutoModelForSequenceClassification, AutoModelForTokenClassification, AutoTokenizer
        import torch
        def load_classifier():
            tokenizer = AutoTokenizer.from_pretrained(str(root), local_files_only=True, trust_remote_code=False)
            kind = AutoModelForTokenClassification if self.mode == "named_entity_recognition" else AutoModelForSequenceClassification
            model = kind.from_pretrained(str(root), local_files_only=True, trust_remote_code=False, use_safetensors=True)
            if device != "cpu":
                model.to(device)
            return tokenizer, model
        (tokenizer, model), retained = retained_neural_model(self.mode, root, trust, config, load_classifier, device=device)
        model.eval()
        maximum = bound(config, "max_tokens", 512, high=4096)
        for observed in (getattr(model.config, "max_position_embeddings", None), getattr(tokenizer, "model_max_length", None)):
            if isinstance(observed, int) and 0 < observed < 1000000:
                maximum = min(maximum, observed)
        labels, scores, entities = [], [], []
        # GPU admission estimates a maximum batch of 32. Enforce that bound
        # for classifier tensors too, while retaining the existing CPU path.
        batch_size = bound(config, "batch_size", 32, high=32) if device != "cpu" else len(texts)
        for start in range(0, len(texts), batch_size):
            batch = texts[start:start + batch_size]
            encoded_cpu = tokenizer(batch, padding=True, truncation=False, return_tensors="pt")
            if int(encoded_cpu["input_ids"].shape[1]) > maximum:
                return abstain("The local neural input exceeds its explicit token budget; no text was silently truncated")
            encoded = ({name: tensor.to(device) for name, tensor in encoded_cpu.items()}
                       if device != "cpu" else encoded_cpu)
            with torch.no_grad():
                probabilities = torch.softmax(model(**encoded).logits, dim=-1).cpu()
            if self.mode == "sequence_classifier":
                confidence, classes = probabilities.max(dim=-1)
                scores.extend(confidence.tolist())
                labels.extend(model.config.id2label[int(k)] for k in classes)
            else:
                for i in range(len(batch)):
                    row_labels, row_entities, row_scores = [], [], []
                    for j, token in enumerate(encoded_cpu["input_ids"][i].tolist()):
                        if not int(encoded_cpu["attention_mask"][i][j]) or token in tokenizer.all_special_ids:
                            continue
                        confidence, index = probabilities[i][j].max(dim=-1)
                        label = model.config.id2label[int(index)]
                        row_labels.append(label)
                        row_scores.append(float(confidence))
                        if label != "O":
                            row_entities.append({"token": tokenizer.convert_ids_to_tokens(token), "label": label, "score": float(confidence)})
                    labels.append(row_labels)
                    scores.append(sum(row_scores) / len(row_scores) if row_scores else 0.)
                    entities.append(row_entities)
            del encoded, probabilities
        if self.mode == "sequence_classifier":
            return result(scores, "neural_class_probability_uncalibrated", labels=labels,
                          details={"asset_trust": trust, "model_cache_retained": retained})
        return result(scores, "token_label_confidence_uncalibrated", labels=labels,
                      details={"entities": entities, "asset_trust": trust, "model_cache_retained": retained})
