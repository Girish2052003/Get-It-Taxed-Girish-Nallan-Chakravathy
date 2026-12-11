"""Manifest-bound model data archives; no libraries, executable modules or pickle.

The reviewed catalogue commits the complete compressed archive, extracted file
population, content fingerprint and declared provenance. Admission establishes
those bytes, not pretrained quality or financial authority. Optional inference
continues to use the existing isolated, local-only neural adapters.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
from urllib.parse import urlsplit
import zipfile

from ..paths import normalize_system_path
from .library_packs import MAX_ARCHIVE_BYTES, SHA256, canonical_name, linked, signature, strict_json
from .store import now


KIND = "get-it-taxed-model-asset"
MAX_FILES, MAX_BYTES, MAX_METADATA_BYTES = 10000, 64 * 1024**3, 8 * 1024**2
ALGORITHMS = frozenset({"sentence_transformer", "cross_encoder", "sequence_classifier", "named_entity_recognition"})
DATA_SUFFIXES = frozenset({".json", ".safetensors", ".txt", ".model", ".vocab", ".merges", ".spm", ".bpe", ".tiktoken", ".md", ".rst"})
MODULE_TYPES = {"sentence_transformers.models." + name for name in ("Transformer", "Pooling", "Normalize", "Dense", "WeightedLayerPooling")}
MODULE_TYPES.update({"sentence_transformers.base.modules.transformer.Transformer",
                     "sentence_transformers.base.modules.dense.Dense",
                     "sentence_transformers.base.modules.normalize.Normalize",
                     "sentence_transformers.sentence_transformer.modules.pooling.Pooling",
                     "sentence_transformers.sentence_transformer.modules.weighted_layer_pooling.WeightedLayerPooling"})
ACTIVATIONS = {"torch.nn.modules.activation." + name for name in ("Tanh", "ReLU", "GELU", "Sigmoid", "SiLU")}
ACTIVATIONS.update({"torch.nn.modules.linear.Identity"})


def checked_path(value, *, directory=False, must_exist=True):
    """Keep model admission independent of workbook/parser dependencies.

    Check every supplied ancestor before resolving Windows short-name aliases;
    normalization must not turn a filesystem link into authorization.
    """
    if not isinstance(value, (str, Path)) or not str(value) or "\0" in str(value):
        raise ValueError("A local model file or folder path is required.")
    supplied = Path(value)
    if ".." in supplied.parts:
        raise ValueError("Model paths cannot traverse parent directories.")
    path = normalize_system_path(supplied)
    for candidate in [*reversed(path.parents), path]:
        if candidate.is_symlink() or candidate.exists() and linked(candidate):
            raise ValueError("Model paths cannot contain links, junctions or reparse points.")
    if must_exist and not (path.is_dir() if directory else path.is_file()):
        raise ValueError("The model input is not a readable regular " + ("folder." if directory else "file."))
    if path.exists() and not directory and not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Model inputs must be regular files.")
    return path.resolve(strict=must_exist)


def declared_provenance(value, *, authority="reviewed_catalogue"):
    if not isinstance(value, dict) or set(value) != {"source", "licence"}:
        raise ValueError("Model provenance requires a declared source and licence.")
    source, licence = value["source"], value["licence"]
    if (not isinstance(source, str) or len(source) > 2048 or any(ord(char) < 32 for char in source)
            or not isinstance(licence, str) or not licence.strip() or len(licence) > 512
            or any(ord(char) < 32 for char in licence)):
        raise ValueError("Use a bounded public model source and licence description.")
    parsed = urlsplit(source)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment):
        raise ValueError("Use the public HTTPS model source without credentials, private queries or fragments.")
    return {"source": source, "licence": licence, "authority": authority}


def content_fingerprint(files):
    hashes = {name: value["sha256"] if isinstance(value, dict) else value for name, value in files.items()}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()


def data_name(value):
    name = canonical_name(value)
    path = PurePosixPath(name)
    if (any(part.startswith(".") for part in path.parts)
            or (path.suffix.lower() not in DATA_SUFFIXES and path.name.upper() not in {"LICENSE", "LICENCE", "NOTICE", "README", "VOCAB", "MERGES"})):
        raise ValueError("Model archives may contain only safe tensor, tokenizer, configuration and licence data.")
    return name


def validate_manifest(manifest, source):
    if (not isinstance(manifest, dict) or set(manifest) != {"schema", "kind", "algorithm_id", "provenance", "files", "content_sha256"}
            or type(manifest["schema"]) is not int or manifest["schema"] != 1 or manifest["kind"] != KIND
            or manifest["algorithm_id"] not in ALGORITHMS or source["algorithms"] != [manifest["algorithm_id"]]):
        raise ValueError("The model archive manifest does not match its admitted algorithm contract.")
    declared_provenance(manifest["provenance"])
    if manifest["provenance"] != source["provenance"]:
        raise ValueError("The model archive provenance differs from the reviewed catalogue.")
    files = manifest["files"]
    if not isinstance(files, dict) or not 1 <= len(files) <= MAX_FILES or len(files) != source["file_count"]:
        raise ValueError("The model archive file population exceeds its reviewed budget.")
    folded, total = set(), 0
    for name, record in files.items():
        data_name(name)
        if name.casefold() in folded:
            raise ValueError("The model archive contains colliding paths.")
        folded.add(name.casefold())
        if (not isinstance(record, dict) or set(record) != {"sha256", "bytes"}
                or not SHA256.fullmatch(str(record["sha256"])) or type(record["bytes"]) is not int
                or not 0 <= record["bytes"] <= MAX_BYTES):
            raise ValueError("A model file has an invalid hash or byte commitment.")
        total += record["bytes"]
    if total != source["extracted_bytes"] or total > MAX_BYTES:
        raise ValueError("The extracted model exceeds its exact reviewed byte population.")
    if (not any(name.endswith(".safetensors") for name in files)
            or manifest["content_sha256"] != content_fingerprint(files)
            or manifest["content_sha256"] != source["content_sha256"]):
        raise ValueError("The model requires safe tensor weights and its exact reviewed content fingerprint.")
    return total


def validate_metadata(root, *, check_cancel=lambda: None):
    """Reject custom model code even when its optional libraries are absent."""
    for path in root.rglob("*.json"):
        check_cancel()
        if path.stat().st_size > MAX_METADATA_BYTES:
            raise ValueError("Model configuration exceeds the metadata budget.")
        value = strict_json(path.read_bytes())
        pending = [value]
        while pending:
            check_cancel()
            current = pending.pop()
            if isinstance(current, dict):
                if current.get("auto_map") or current.get("trust_remote_code") is True:
                    raise ValueError("Model archives cannot request remote or custom executable code.")
                if "activation_function" in current and current["activation_function"] not in ACTIVATIONS:
                    raise ValueError("The dense model requests an unadmitted executable activation.")
                if current.get("local_files_only") is False or current.get("use_safetensors") is False:
                    raise ValueError("Model metadata cannot disable local-only safe tensor loading.")
                pending.extend(current.values())
            elif isinstance(current, list):
                pending.extend(current)
        if path.name == "modules.json":
            if not isinstance(value, list) or not value or len(value) > 128:
                raise ValueError("The sentence model module list is invalid.")
            for record in value:
                if not isinstance(record, dict) or record.get("type") not in MODULE_TYPES:
                    raise ValueError("The sentence model requests an unadmitted executable module.")
                relative = record.get("path", "")
                if not isinstance(relative, str) or relative and canonical_name(relative) != relative:
                    raise ValueError("The sentence model module path escapes its admitted data.")


class ModelAssets:
    def __init__(self, data_dir):
        self.root = checked_path(Path(data_dir) / "intelligence" / "model-assets", directory=True, must_exist=False)
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)

    def _existing(self, destination, source, check_cancel):
        receipt_path = checked_path(destination / "receipt.json")
        if receipt_path.stat().st_size > MAX_METADATA_BYTES:
            raise ValueError("The admitted model receipt exceeds its metadata budget.")
        receipt = strict_json(receipt_path.read_bytes())
        if (not isinstance(receipt, dict) or receipt.get("archive_sha256") != source["sha256"]
                or receipt.get("sha256") != source["content_sha256"] or receipt.get("algorithm_id") != source["algorithms"][0]
                or receipt.get("provenance") != declared_provenance(source["provenance"])
                or len(receipt.get("files", {})) != source["file_count"] or receipt.get("bytes") != source["extracted_bytes"]):
            raise ValueError("The retained model receipt differs from the reviewed catalogue.")
        asset = {key: copy.deepcopy(receipt[key]) for key in ("sha256", "files", "archive_sha256", "provenance", "catalogue_source_id")}
        asset["path"] = str(checked_path(destination / "model", directory=True))
        for path in Path(asset["path"]).rglob("*"):
            check_cancel()
            if linked(path) or not (path.is_dir() or stat.S_ISREG(path.stat().st_mode)):
                raise ValueError("The admitted model data contains a filesystem link or special file.")
            if path.is_file():
                data_name(path.relative_to(asset["path"]).as_posix())
        from .algorithms.optional import local_asset
        local_asset({"local_asset": asset}, check_cancel=check_cancel)
        validate_metadata(Path(asset["path"]), check_cancel=check_cancel)
        return asset

    def import_archive(self, path, source, *, check_cancel=lambda: None):
        """Freeze, check and atomically admit precisely one reviewed data archive."""
        check_cancel()
        path = checked_path(path)
        if not path.is_file() or linked(path) or path.stat().st_size != source["bytes"]:
            raise ValueError("The model archive differs from its reviewed compressed byte population.")
        destination = checked_path(self.root / source["sha256"], directory=True, must_exist=False)
        with tempfile.TemporaryDirectory(prefix=".import-", dir=self.root) as temporary:
            temporary = Path(temporary)
            snapshot = temporary / "snapshot.zip"
            content, count = hashlib.sha256(), 0
            with path.open("rb") as incoming, snapshot.open("xb") as outgoing:
                before = signature(os.fstat(incoming.fileno()))
                for block in iter(lambda: incoming.read(1024 * 1024), b""):
                    check_cancel()
                    count += len(block)
                    if count > min(source["bytes"], MAX_ARCHIVE_BYTES):
                        raise ValueError("The model archive exceeds its reviewed download budget.")
                    outgoing.write(block)
                    content.update(block)
                if signature(os.fstat(incoming.fileno())) != before:
                    raise ValueError("The model archive changed during capture.")
            if count != source["bytes"] or content.hexdigest() != source["sha256"]:
                raise ValueError("The model archive does not match its reviewed SHA-256 and size.")
            if destination.exists():
                return self._existing(destination, source, check_cancel)
            stage = temporary / "stage"
            payload = stage / "model"
            payload.mkdir(parents=True, mode=0o700)
            with zipfile.ZipFile(snapshot) as archive:
                entries, folded = {}, set()
                for entry in archive.infolist():
                    check_cancel()
                    name = entry.filename
                    mode = entry.external_attr >> 16
                    if (entry.is_dir() or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                            or mode & 0o7111 or entry.flag_bits & 1 or entry.orig_filename != name):
                        raise ValueError("Model archives cannot contain links, executables, privileged, special or encrypted entries.")
                    if name in entries or name.casefold() in folded:
                        raise ValueError("The model archive contains duplicate or colliding paths.")
                    folded.add(name.casefold())
                    if name != "manifest.json":
                        if not name.startswith("model/"):
                            raise ValueError("The model archive contains an undeclared root.")
                        data_name(name[len("model/"):])
                    entries[name] = entry
                    if len(entries) > min(MAX_FILES, source["file_count"]) + 1:
                        raise ValueError("The model archive exceeds its reviewed file population.")
                if "manifest.json" not in entries or entries["manifest.json"].file_size > MAX_METADATA_BYTES:
                    raise ValueError("The model archive has no bounded manifest.")
                manifest = strict_json(archive.read("manifest.json"))
                total = validate_manifest(manifest, source)
                if set(entries) != {"manifest.json"} | {"model/" + name for name in manifest["files"]}:
                    raise ValueError("The model archive population differs from its manifest.")
                if shutil.disk_usage(self.root).free < total + 64 * 1024**2:
                    raise ValueError("There is insufficient free space for the reviewed model data.")
                for name, commitment in manifest["files"].items():
                    check_cancel()
                    entry = entries["model/" + name]
                    if entry.file_size != commitment["bytes"]:
                        raise ValueError("A model member size differs from its manifest.")
                    target = payload.joinpath(*PurePosixPath(name).parts)
                    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                    content, written = hashlib.sha256(), 0
                    with archive.open(entry) as incoming, target.open("xb") as outgoing:
                        for block in iter(lambda: incoming.read(1024 * 1024), b""):
                            check_cancel()
                            written += len(block)
                            if written > commitment["bytes"]:
                                raise ValueError("A model member expands beyond its reviewed byte budget.")
                            outgoing.write(block)
                            content.update(block)
                    if written != commitment["bytes"] or content.hexdigest() != commitment["sha256"]:
                        raise ValueError("A model member differs from its reviewed file commitment.")
                    target.chmod(0o600)
            validate_metadata(payload, check_cancel=check_cancel)
            receipt = {"schema": 1, "kind": KIND, "algorithm_id": manifest["algorithm_id"],
                       "archive_sha256": source["sha256"], "sha256": manifest["content_sha256"],
                       "files": {name: row["sha256"] for name, row in manifest["files"].items()}, "bytes": total,
                       "catalogue_source_id": source["id"], "provenance": declared_provenance(source["provenance"]),
                       "admitted_at": now(), "functional_quality_established": False, "financial_authority": False}
            (stage / "receipt.json").write_text(json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8")
            (stage / "receipt.json").chmod(0o600)
            check_cancel()
            stage.rename(destination)
        return self._existing(destination, source, check_cancel)
