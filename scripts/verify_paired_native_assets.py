"""Offline Windows smoke check after exact native and model packs are built.

Run only on the matching builder when its validated native catalog includes
sentence_transformer. No public downloads, user profiles or startup changes.
The only write outside the disposable installation is the requested receipt.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile


def require(condition, message):
    if not condition:
        raise AssertionError(message)


@contextmanager
def isolated_home(folder):
    keys = ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        for key in keys:
            os.environ[key] = str(folder)
        require(Path.home().samefile(folder), "The temporary pairing must stay inside the test profile.")
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def request(client, operation, **params):
    from getittaxed.control_catalog import OPERATIONS
    tool = "query" if OPERATIONS[operation].effect_for(params) == "read" else "execute"
    reply = client.call(tool, {"operation": operation, "parameters": params})
    if "json_text" not in reply:
        return reply
    pieces = [reply["json_text"]]
    while reply["next_offset"] is not None:
        reply = client.call("fragment", {"receipt": reply["receipt"], "offset": reply["next_offset"]})
        pieces.append(reply["json_text"])
    return json.loads("".join(pieces))


def paired_client(app, allowed):
    from getittaxed.assistant_connection import _authorized, _read_selection, _selection
    from getittaxed.control_service import Control
    status = app.dispatch("assistant.pair", dict(full_control=True, share_results=True, confirmed=True,
        template_path="", source_path="", output_dir="", first_row_headings=False))
    require(status["connected"] and status["autonomous"], "Disposable authorization was not issued.")
    path = _selection(app.data_dir)
    original = _read_selection(path)
    grant = json.loads(original)

    def approved():
        return _read_selection(path) == original and _authorized(grant, app.memory._namespace())

    def review(op, params):
        # The test owner approves exactly the native pack and the model tree
        # previously validated with the build's pinned artifact policy.
        return op.name in allowed and params == allowed[op.name]

    return Control(app, grant, approved, review)


def verify(app, native_file, native, model):
    source, asset = model["source"], model["asset"]
    algorithm = "sentence_transformer"
    library_params = {"path": str(native_file), "sha256": native["sha256"]}
    asset_params = {"path": asset["path"], "algorithm_id": algorithm, "consent": True,
                    "sha256": source["content_sha256"], "provenance": source["provenance"]}
    client = paired_client(app, {"intelligence.runtime.import": library_params,
                                 "intelligence.provisioning.asset": asset_params})
    require(app.store.get()["network_mode"] == "offline", "Use an isolated offline application.")
    # No pre-existing library install or neural module is allowed to supply
    # the result. Trust is established only through the local catalog editor.
    require(not request(client, "intelligence.runtime.status")["packs"], "Expected an empty worker environment.")
    fields = ("id", "kind", "title", "url", "sha256", "bytes", "platform", "python", "algorithms", "distributions")
    app.dispatch("intelligence.provisioning.configure", {
        "sources": [{key: native[key] for key in fields if key in native}]})
    request(client, "intelligence.runtime.import", **library_params)
    installed = request(client, "intelligence.runtime.status")["packs"]
    require(len(installed) == 1 and installed[0]["id"] == native["sha256"] and installed[0]["state"] == "ready",
            "The validated native library was not installed.")
    # Match the existing bounded release model qualification budget. The
    # temporary profile is deleted and real user budgets remain unchanged.
    request(client, "intelligence.configure", config={"training_timeout_ms": 30000})
    require(app.intelligence.config()["training_timeout_ms"] == 30000, "Training budget was not applied.")
    job = request(client, "intelligence.provisioning.asset", **asset_params)
    app.ml_provisioner.thread.join(timeout=120)
    done = request(client, "intelligence.provisioning.status")["job"]
    require(done["id"] == job["job_id"] and done["state"] == "completed" and
            done["result"]["sha256"] == source["content_sha256"], "The model was not admitted.")
    evaluation = request(client, "intelligence.alia.asset.evaluate", algorithm_id=algorithm)
    require(evaluation["status"] == "evaluated" and evaluation["passed"] is True
            and evaluation["probes"] == evaluation["correct"] == 3
            and evaluation["asset_sha256"] == source["content_sha256"]
            and evaluation["financial_authority"] is False
            and evaluation["semantic_quality_established"] is False,
            "The admitted encoder failed the bounded local retrieval probes.")
    events = request(client, "intelligence.events")["events"]
    observations = [e for e in events if e["kind"] == "alia_asset_evaluation"]
    require(len(observations) == 1 and all(observations[0][key] == evaluation[key] for key in (
        "probe_sha256", "asset_sha256", "passed", "probes", "correct", "algorithm_id")),
        "The evaluation must also be present in the scoped learning ledger.")
    worker = app.intelligence.executor.process
    require(worker is not None and worker.is_alive() and worker.pid != os.getpid(),
            "Native inference must run in an isolated worker.")
    require(not any(name in sys.modules for name in ("torch", "sentence_transformers")),
            "An optional library escaped into the parent.")
    return {"operation": "intelligence.alia.asset.evaluate", "transport": "paired Control.call",
            "runtime": native["platform"], "worker_isolated": True, "offline": True,
            "archive_sha256": native["sha256"], "qualification": evaluation, "ledger_match": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-catalogue", required=True, type=Path)
    parser.add_argument("--model-catalogue", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "engine"), str(root / "scripts")]
    import build_optional_ml_catalogue as builder
    from getittaxed.intelligence.library_packs import runtime_identity
    from getittaxed.service import Application
    from optional_ml_models import read_model_catalogue

    require(not args.output.exists(), "Use a fresh receipt path.")
    require(not any(importlib.util.find_spec(m) for m in ("torch", "sentence_transformers")),
            "Use the normal clean Windows builder Python, outside the optional pack.")
    directory = args.native_catalogue.resolve().parent
    catalog = builder.strict_json(args.native_catalogue.read_bytes())
    current = builder.source_identity()
    require(all(catalog.get(k) == current[k] for k in (
        "application_version", "source_commit", "source_hash_format", "source_sha256")),
        "The native catalog differs from the current source.")
    native, = [pack for pack in catalog["packs"] if pack["algorithms"] == ["sentence_transformer"]]
    require(native["platform"] == runtime_identity()["platform"], "Run on the actual native target.")
    builder.validate_pack_record(native, catalog, directory)
    with tempfile.TemporaryDirectory(prefix="paired-ml-") as temp, isolated_home(Path(temp).resolve()):
        home = Path(temp).resolve()
        _, models = read_model_catalogue(args.model_catalogue, expected_source=catalog, admission_root=home / "input")
        app = Application(home / "user", recover=False)
        try:
            receipt = verify(app, directory / native["filename"], native, models["sentence_transformer"])
        finally:
            app.shutdown()
    receipt.update(source_commit=current["source_commit"], run=os.environ.get("GITHUB_RUN_ID"), passed=True)
    builder.write_json(args.output, receipt)
    print(json.dumps({"passed": True, "receipt": str(args.output), "runtime": receipt["runtime"]}))


if __name__ == "__main__":
    main()
