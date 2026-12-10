#!/usr/bin/env python3
"""Reproducible optional adapter and admitted-pack API checks; never downloads.

Use an isolated development environment for ``adapters``. Use the application's
clean Python environment for ``pack``. Generated neural fixtures have seeded
random weights: they prove API execution, not language or financial quality.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import math
import os
import platform
import random
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
sys.dont_write_bytecode = True


def training_rows(count=80):
    return [{"x": {"signal": float(i % 2), "other": ((i * 13) % 29) / 29,
                    "independent": ((i * 7) % 19) / 19}, "y": i % 2, "group": "synthetic-" + str(i // 8)}
            for i in range(count)]


def payload_for(identifier):
    rows = training_rows()
    if identifier in {"robust_covariance", "one_class_svm"}:
        generator = random.Random(17)
        rows = [{"x": {"x": generator.gauss(0, 1), "y": generator.gauss(0, 1), "z": generator.gauss(0, 1)}} for _ in rows]
    return {"query": "inventory evidence", "query_features": rows[1]["x"],
            "items": [{"id": str(i), "text": "" if identifier in {"robust_covariance", "one_class_svm"} else "inventory evidence" if i % 2 else "travel document", "features": row["x"]}
                      for i, row in enumerate(rows)],
            "values": [0.] * 80 + [1.] * 80}


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def base_receipt():
    source_files = [*sorted((ROOT / "engine/getittaxed/intelligence/algorithms").glob("*.py")),
                    ROOT / "engine/getittaxed/intelligence/library_packs.py", ROOT / "engine/getittaxed/intelligence/runtime.py",
                    ROOT / "scripts/build_ml_library_pack.py", Path(__file__).resolve()]
    return {"schema": 1, "executed_at_utc": datetime.now(timezone.utc).isoformat(),
            "python": platform.python_version(), "platform": platform.platform(),
            "fixture_data": "synthetic only; no user or company records", "network_used": False,
            "source_sha256": {str(path.relative_to(ROOT)): digest(path) for path in source_files}}


def checked(output, count=None):
    if output.get("status") != "ok" or not output.get("scores"):
        raise AssertionError(output)
    if not all(math.isfinite(value) for value in output["scores"]):
        raise AssertionError("Non-finite adapter output")
    if count is not None and len(output["scores"]) != count:
        raise AssertionError("Wrong adapter output population")
    json.dumps(output, allow_nan=False)
    return {"status": output["status"], "scores": len(output["scores"]), "score_kind": output["score_kind"]}


def tiny_neural_assets(directory):
    import torch
    from transformers import BertConfig, BertModel, BertForSequenceClassification, BertForTokenClassification, BertTokenizer
    from sentence_transformers import SentenceTransformer, models
    torch.manual_seed(17)
    torch.set_num_threads(1)
    vocabulary = {token: i for i, token in enumerate([
        "[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", "inventory", "evidence", "travel", "document",
        "north", "company", "invoice", "stock", "varasto", "todiste", "quantity", "amount", "purchase",
    ])}
    tokenizer = BertTokenizer(vocab=vocabulary, model_max_length=128)
    options = dict(vocab_size=len(vocabulary), hidden_size=16, num_hidden_layers=1,
                   num_attention_heads=2, intermediate_size=32, max_position_embeddings=128)
    base = directory / "base"
    BertModel(BertConfig(**options)).save_pretrained(base, safe_serialization=True)
    tokenizer.save_pretrained(base)
    transformer = models.Transformer(str(base), max_seq_length=128,
                                     model_kwargs={"local_files_only": True, "use_safetensors": True})
    sentence = SentenceTransformer(modules=[transformer, models.Pooling(16)], device="cpu")
    sentence_path = directory / "sentence"
    sentence.save_pretrained(str(sentence_path), safe_serialization=True)
    paths = {"sentence_transformer": sentence_path}
    for mode, count in (("cross_encoder", 1), ("sequence_classifier", 2), ("named_entity_recognition", 3)):
        labels = {0: "O", 1: "B-ORG", 2: "I-ORG"} if mode == "named_entity_recognition" else {i: str(i) for i in range(count)}
        config = BertConfig(**options, num_labels=count, id2label=labels, label2id={v: k for k, v in labels.items()})
        kind = BertForTokenClassification if mode == "named_entity_recognition" else BertForSequenceClassification
        path = directory / mode
        kind(config).save_pretrained(path, safe_serialization=True)
        tokenizer.save_pretrained(path)
        paths[mode] = path
    return paths


def verify_adapters():
    from getittaxed.intelligence.algorithms import get_algorithms
    output = base_receipt()
    output.update({"kind": "optional-adapter-api-execution", "semantic_quality_verified": False,
                   "financial_quality_verified": False, "neural_fixture": "seeded random tiny BERT; no pretrained knowledge or downloaded weights"})
    names = ["numpy", "scipy", "scikit-learn", "lightgbm", "xgboost-cpu", "catboost", "river", "hdbscan",
             "hnswlib", "sklearn-crfsuite", "python-crfsuite", "torch", "sentence-transformers", "transformers", "safetensors", "tokenizers"]
    output["versions"] = {name: importlib.metadata.version(name) for name in names}
    results = []
    with tempfile.TemporaryDirectory(prefix="getittaxed-neural-api-") as directory:
        assets = tiny_neural_assets(Path(directory))
        for algorithm in get_algorithms():
            if algorithm.spec.backend != "optional":
                continue
            identifier = algorithm.spec.id
            config = {"n_estimators": 12, "iterations": 20, "max_items": 256}
            payload = payload_for(identifier)
            if identifier in assets:
                config["local_asset"] = {"path": str(assets[identifier])}
                payload = {"query": "inventory evidence", "items": [{"id": "a", "text": "inventory evidence"}, {"id": "b", "text": "travel document"}]}
            available = algorithm.availability(config)
            if not available["available"]:
                raise AssertionError({"algorithm": identifier, **available})
            started = time.monotonic()
            state = algorithm.fit(training_rows(), config=config) if algorithm.spec.supervised else None
            if state is not None:
                state = json.loads(json.dumps(state, allow_nan=False))
            result = algorithm.run(payload, state=state, config=config)
            count = 2 if identifier in assets else 160 if identifier == "adwin" else 80
            record = {"algorithm": identifier, **checked(result, count), "fit_executed": state is not None,
                      "milliseconds": round((time.monotonic() - started) * 1000, 3)}
            if identifier == "sentence_transformer":
                pairs = algorithm.run({"items": [{"id": "a"}, {"id": "b"}], "pairs": [["north company", "north company"], ["varasto todiste", "inventory evidence"]]}, config=config)
                record["shared_siamese_pair_execution"] = checked(pairs, 2)
                if abs(pairs["scores"][0] - 1) > 1e-5:
                    raise AssertionError("Shared encoder did not preserve identical-vector cosine")
                record["multilingual_quality_verified"] = False
            if identifier in assets:
                overlong = algorithm.run({"query": "inventory evidence", "items": [{"id": "long", "text": "inventory " * 140}]}, config=config)
                if overlong.get("status") != "insufficient_data" or "truncated" not in overlong.get("abstention_reason", ""):
                    raise AssertionError("A neural adapter silently truncated its current evidence")
                record["overlong_text_abstained_without_truncation"] = True
            results.append(record)
    output["results"] = results
    output["passed"] = len(results)
    return output


def verify_pack(archive):
    from getittaxed.intelligence.algorithms.optional import Boosting
    from getittaxed.intelligence.library_packs import LibraryPacks
    from getittaxed.intelligence.runtime import LocalExecutor
    if importlib.util.find_spec("lightgbm") is not None or importlib.util.find_spec("numpy") is not None:
        raise AssertionError("Pack proof must run inside the clean application Python environment")
    output = base_receipt()
    output.update({"kind": "admitted-native-library-pack-worker-execution", "source_archive_sha256": digest(archive),
                   "parent_initially_has_numpy_or_lightgbm": False})
    with tempfile.TemporaryDirectory(prefix="getittaxed-real-pack-") as directory:
        packs = LibraryPacks(directory)
        receipt = packs.import_pack(archive, expected_sha256=digest(archive))
        paths = packs.paths()
        algorithm = Boosting("lightgbm")
        config = {"_dependency_paths": paths, "n_estimators": 16, "max_memory_mb": 1024}
        if not algorithm.availability(config)["available"]:
            raise AssertionError("The admitted optional library was not discovered")
        executor = LocalExecutor(dependency_paths=packs.paths)
        try:
            state = executor.execute(algorithm, "fit", training_rows(), config=config, timeout_ms=30000)
            state = json.loads(json.dumps(state, allow_nan=False))
            prediction = executor.execute(algorithm, "run", {"items": [{"features": {"signal": 0., "other": .371, "independent": .421}},
                                                                         {"features": {"signal": 1., "other": .371, "independent": .421}}]},
                                          state=state, config=config, timeout_ms=30000)
            checked(prediction, 2)
            if prediction["labels"] != ["0", "1"] or prediction["scores"][0] >= prediction["scores"][1]:
                raise AssertionError("Admitted native learner did not predict the unseen labelled examples")
            if importlib.util.find_spec("lightgbm") is not None or "lightgbm" in sys.modules:
                raise AssertionError("The optional library escaped its local worker into the parent")
            if packs.status()["packs"][0]["state"] != "ready":
                raise AssertionError("The optional worker changed the admitted file population")
            output.update({"distributions": receipt["distributions"], "archive_files": receipt["files"], "expanded_bytes": receipt["bytes"],
                           "provenance": receipt["provenance"], "algorithm": "lightgbm", "training_examples": len(state["examples"]),
                           "prediction": prediction, "child_process_used": executor.process.pid != os.getpid(),
                           "parent_import_path_unchanged": True, "population_unchanged_after_native_execution": True})
            target = Path(paths[0]) / "lightgbm/__init__.py"
            target.write_bytes(target.read_bytes() + b"\n# intentional validation mutation\n")
            if packs.paths():
                raise AssertionError("Changed native library pack remained admitted")
            try:
                executor.execute(algorithm, "run", {"items": []}, config=config)
            except ValueError as exc:
                if "no longer admitted" not in str(exc):
                    raise
            else:
                raise AssertionError("Worker accepted a changed dependency pack")
            output.update({"mutation_rejected_before_execution": True, "worker_closed_after_mutation": executor.process is None, "passed": True})
        finally:
            executor.close()
    return output


def verify_boundaries():
    from getittaxed.intelligence.algorithms.common import query_groups, sequence_groups
    from getittaxed.intelligence.algorithms.optional import Boosting, CRF
    output = base_receipt()
    output["kind"] = "native-nested-query-and-sequence-execution"
    output["versions"] = {name: importlib.metadata.version(name) for name in ("lightgbm", "sklearn-crfsuite", "python-crfsuite")}
    rows = [{"x": {"signal": relevance}, "y": relevance, "group": "audit-" + str(audit), "metadata": {"query_id": task}}
            for audit in range(4) for task in ("a", "b") for relevance in (1, 2, 10)]
    ranker = Boosting("lambdamart")
    state = ranker.fit(rows, config={"n_estimators": 16})
    prediction = ranker.run({"items": [{"features": {"signal": relevance}} for relevance in (1, 2, 10)]}, state=state, config={"n_estimators": 16})
    checked(prediction, 3)
    if not prediction["scores"][0] < prediction["scores"][1] < prediction["scores"][2]:
        raise AssertionError("Native LambdaMART did not preserve numeric relevance order")
    output["lambdamart"] = {"query_groups": len(query_groups(rows)), "audit_groups": 4, "scores": prediction["scores"], "numeric_relevance_order_preserved": True}
    declarations = [("a", 1, "header"), ("a", 2, "record"), ("a", 4, "header"), ("b", 1, "header"), ("b", 2, "record")]
    rows = [{"x": {"header_signal": int(label == "header")}, "y": label, "group": "audit-" + str(audit),
             "metadata": {"sequence_id": table, "sequence_position": position}}
            for audit in range(4) for table, position, label in declarations]
    crf = CRF()
    prediction = crf.run({"items": [{"features": {"header_signal": 1}}, {"features": {"header_signal": 0}}]}, state=crf.fit(rows))
    checked(prediction, 2)
    if prediction["labels"] != ["header", "record"]:
        raise AssertionError("Native CRF did not learn the explicit row-role features")
    output["conditional_random_field"] = {"contiguous_sequences": len(sequence_groups(rows)), "audit_groups": 4, "labels": prediction["labels"]}
    output["passed"] = 2
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("adapters", "pack", "boundaries"))
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "pack" and args.archive is None:
        parser.error("pack mode requires --archive")
    receipt = verify_adapters() if args.mode == "adapters" else verify_boundaries() if args.mode == "boundaries" else verify_pack(args.archive)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"mode": args.mode, "passed": receipt["passed"], "receipt": str(args.output)}))


if __name__ == "__main__":
    main()
