"""Pinned publisher data stage shared by the existing optional ML builder.

Only release builders fetch these files. Application installation consumes the
reviewed archive through MLProvisioner and never resolves a model repository.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from getittaxed.intelligence.library_packs import MAX_ARCHIVE_BYTES, SHA256, file_digest, linked, strict_json
from getittaxed.intelligence.model_assets import (ALGORITHMS, MAX_BYTES, MAX_FILES, ModelAssets,
    content_fingerprint, data_name, declared_provenance)

POLICY = Path(__file__).resolve().with_name("optional_ml_model_policy.json")
KIND = "get-it-taxed-optional-ml-catalogue"


def https_url(value):
    parsed = urlsplit(value) if isinstance(value, str) else None
    if (not parsed or len(value) > 2048 or any(ord(char) < 32 for char in value)
            or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment):
        raise ValueError("Publisher files need bounded public HTTPS URLs without credentials, queries or fragments.")
    return value


def policy_digest(path):
    return hashlib.sha256(Path(path).read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def load_model_policy(path=POLICY):
    path = Path(path)
    if path.stat().st_size > 8 * 1024**2:
        raise ValueError("The publisher model policy exceeds its metadata budget.")
    value = strict_json(path.read_bytes())
    if (not isinstance(value, dict) or value.get("schema") != 1 or value.get("kind") != "get-it-taxed-model-asset-policy"
            or not isinstance(value.get("models"), list) or not 1 <= len(value["models"]) <= 20):
        raise ValueError("A versioned nonempty bounded publisher model policy is required.")
    identities, algorithms = set(), set()
    for model in value["models"]:
        if (not isinstance(model, dict) or set(model) != {"id", "title", "algorithm_id", "repository", "revision", "provenance", "files"}
                or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}", str(model.get("id", "")))
                or not isinstance(model["title"], str) or not 1 <= len(model["title"]) <= 200
                or model["algorithm_id"] not in ALGORITHMS or model["id"] in identities
                or model["algorithm_id"] in algorithms
                or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", str(model["repository"]))
                or not re.fullmatch(r"[a-f0-9]{40}", str(model["revision"]))):
            raise ValueError("Every model needs a unique supported adapter and immutable publisher revision.")
        identities.add(model["id"])
        algorithms.add(model["algorithm_id"])
        declared_provenance(model["provenance"])
        files = model["files"]
        if not isinstance(files, dict) or not 1 <= len(files) <= MAX_FILES:
            raise ValueError("The publisher file population is empty or unbounded.")
        folded, total = set(), 0
        for name, commitment in files.items():
            data_name(name)
            if name.casefold() in folded or not isinstance(commitment, dict) or set(commitment) != {"sha256", "bytes", "url"}:
                raise ValueError("The publisher file paths or commitments collide.")
            folded.add(name.casefold())
            if (not SHA256.fullmatch(str(commitment["sha256"])) or type(commitment["bytes"]) is not int
                    or not 0 <= commitment["bytes"] <= MAX_ARCHIVE_BYTES):
                raise ValueError("Every publisher file needs exact bounded bytes and SHA-256.")
            https_url(commitment["url"])
            total += commitment["bytes"]
        if total > min(MAX_BYTES, MAX_ARCHIVE_BYTES - 8 * 1024**2) or not any(name.endswith(".safetensors") for name in files):
            raise ValueError("The pinned model must fit the bounded safe tensor archive.")
        if not any(Path(name).name.upper().startswith(("LICENSE", "LICENCE")) for name in files):
            raise ValueError("The redistributed model must include its declared licence text.")
    return value


class HttpsRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        # Publisher storage redirects may contain a short-lived signed query;
        # they may not downgrade transport or supply user information.
        parsed = urlsplit(new_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("A publisher model redirect left public HTTPS transport.")
        return super().redirect_request(request, response, code, message, headers, new_url)


def copy_committed(incoming, destination, commitment):
    content, count = hashlib.sha256(), 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as outgoing:
            while True:
                block = incoming.read(min(1024 * 1024, commitment["bytes"] - count + 1))
                if not block:
                    break
                count += len(block)
                if count > commitment["bytes"]:
                    raise ValueError("The publisher download exceeds its exact pinned byte budget.")
                content.update(block)
                outgoing.write(block)
        if count != commitment["bytes"] or content.hexdigest() != commitment["sha256"]:
            raise ValueError("The publisher model file differs from its pinned bytes or SHA-256.")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def prepare_model(model, directory, *, cache=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    opener = build_opener(HttpsRedirect())
    for name, commitment in sorted(model["files"].items()):
        target = directory / name
        if cache is not None:
            cached = Path(cache) / model["id"] / name
            if not cached.is_file() or linked(cached) or any(linked(parent) for parent in cached.parents):
                raise ValueError("A pinned model cache entry is absent, linked or not a regular file.")
            with cached.open("rb") as incoming:
                copy_committed(incoming, target, commitment)
        else:
            request = Request(commitment["url"], headers={"User-Agent": "GetItTaxed-release-model-builder/1"})
            with opener.open(request, timeout=120) as incoming:
                declared = incoming.headers.get("Content-Length")
                if declared is not None and (not declared.isdecimal() or int(declared) != commitment["bytes"]):
                    raise ValueError("The publisher response differs from the pinned file size.")
                copy_committed(incoming, target, commitment)
    return directory


def model_filename(model):
    return f"GetItTaxed-model-{model['id']}-{model['revision'][:12]}.gitmodel"


def model_id(model):
    return model["id"] + "-" + model["revision"][:12]


def validate_model_record(pack, directory, policy, *, admission_root=None):
    model = next((item for item in policy["models"] if model_id(item) == pack.get("id")), None)
    if model is None:
        raise ValueError("The release model is absent from the pinned publisher policy.")
    filename = model_filename(model)
    files = {name: {"bytes": item["bytes"], "sha256": item["sha256"]} for name, item in model["files"].items()}
    expected = {"kind": "model_asset", "filename": filename, "platform": "any", "algorithms": [model["algorithm_id"]],
                "provenance": model["provenance"], "file_count": len(files),
                "extracted_bytes": sum(item["bytes"] for item in files.values()), "content_sha256": content_fingerprint(files)}
    if any(pack.get(key) != value for key, value in expected.items()):
        raise ValueError("The model catalogue differs from its immutable publisher population or provenance.")
    https_url(pack.get("url"))
    if urlsplit(pack["url"]).path.rsplit("/", 1)[-1] != filename:
        raise ValueError("The model URL does not identify its exact release archive filename.")
    if (not SHA256.fullmatch(str(pack.get("sha256", ""))) or type(pack.get("bytes")) is not int
            or not 1 <= pack["bytes"] <= MAX_ARCHIVE_BYTES):
        raise ValueError("The model archive lacks an exact bounded hash and size.")
    verification = pack.get("verification", {})
    if (verification.get("format_admission_passed") is not True or verification.get("publisher_files_checked") != len(files)
            or verification.get("archive_sha256") != pack["sha256"] or verification.get("content_sha256") != pack["content_sha256"]
            or verification.get("semantic_quality_verified") is not False or verification.get("financial_quality_verified") is not False):
        raise ValueError("The model archive lacks its bounded format and publisher commitment receipt.")
    archive = Path(directory) / filename
    if linked(archive) or not archive.is_file() or archive.stat().st_size != pack["bytes"] or file_digest(archive) != pack["sha256"]:
        raise ValueError("The model archive bytes differ from the release catalogue.")
    if admission_root is not None:
        asset = ModelAssets(admission_root).import_archive(archive, pack)
        if asset["files"] != {name: item["sha256"] for name, item in files.items()}:
            raise ValueError("The admitted model's file population differs from the publisher policy.")
        return asset
    with tempfile.TemporaryDirectory(prefix="release-model-verify-") as temporary:
        validate_model_record(pack, directory, policy, admission_root=temporary)
    return None


def read_model_catalogue(path, *, policy_path=POLICY, expected_source=None, admission_root=None):
    path = Path(path)
    if path.stat().st_size > 16 * 1024**2:
        raise ValueError("The portable model catalogue exceeds its metadata budget.")
    catalogue = strict_json(path.read_bytes())
    if (catalogue.get("schema") != 1 or catalogue.get("kind") != KIND or catalogue.get("stage") != "model_assets"
            or catalogue.get("model_policy_sha256") != policy_digest(policy_path)):
        raise ValueError("The portable model catalogue has a different publisher policy or contract.")
    if expected_source is not None and any(catalogue.get(key) != expected_source[key] for key in (
            "application_version", "source_commit", "source_hash_format", "source_sha256")):
        raise ValueError("The model and native libraries must come from the same exact application source.")
    policy = load_model_policy(policy_path)
    packs = catalogue.get("packs")
    if (not isinstance(packs, list) or len(packs) != len(policy["models"])
            or {pack.get("id") for pack in packs} != {model_id(model) for model in policy["models"]}
            or catalogue.get("unavailable") != []):
        raise ValueError("The portable catalogue must contain every pinned publisher model exactly once.")
    assets = {}
    for pack in packs:
        asset = validate_model_record(pack, path.parent, policy, admission_root=admission_root)
        assets[pack["algorithms"][0]] = {"source": pack, "asset": asset}
    return catalogue, assets


def build_model_catalogue(output, base_url, *, source, library_policy_sha256, model_policy_path=POLICY, cache=None):
    # Keep optional application dependencies out of the clean worker verifier.
    from build_ml_model_asset import build_asset
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    https_url(base_url)
    policy = load_model_policy(model_policy_path)
    catalogue = {"schema": 1, "kind": KIND, "stage": "model_assets", **source,
                 "policy_sha256": library_policy_sha256, "model_policy_sha256": policy_digest(model_policy_path),
                 "packs": [], "unavailable": []}
    for model in policy["models"]:
        filename = model_filename(model)
        archive = output / filename
        if archive.exists():
            raise FileExistsError("Do not overwrite a previously built model archive: " + str(archive))
        try:
            with tempfile.TemporaryDirectory(prefix="pinned-model-build-") as temporary:
                root = prepare_model(model, Path(temporary) / "model", cache=cache)
                pack = build_asset(root, archive, algorithm_id=model["algorithm_id"], provenance=model["provenance"],
                    source_id=model_id(model), title=model["title"], url=base_url.rstrip("/") + "/" + filename)
                pack.update(filename=filename, publisher={"repository": model["repository"], "revision": model["revision"]},
                    verification={"format_admission_passed": True, "publisher_files_checked": len(model["files"]),
                        "archive_sha256": pack["sha256"], "content_sha256": pack["content_sha256"],
                        "semantic_quality_verified": False, "financial_quality_verified": False,
                        "functional_status": "requires_native_library_and_worker_check", "network_used": cache is None})
                validate_model_record(pack, output, policy, admission_root=Path(temporary) / "admission")
                catalogue["packs"].append(pack)
        except BaseException:
            archive.unlink(missing_ok=True)
            raise
    destination = output / "optional-ml-catalogue-model-assets.json"
    destination.write_text(json.dumps(catalogue, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return destination, catalogue
