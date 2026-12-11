#!/usr/bin/env python3
"""Package an existing reviewed safetensors model for the ALIA catalogue.

No download, model execution or quality claim is made. Prepare a complete local
model/tokenizer folder containing only admitted data files. The generated entry
can be included in the existing trusted catalogue's sources/packs list after
the archive is hosted at the exact declared HTTPS URL.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from getittaxed.audit_memory import checked_path
from getittaxed.config import atomic_json
from getittaxed.intelligence.library_packs import MAX_ARCHIVE_BYTES, file_digest, linked, signature
from getittaxed.intelligence.model_assets import (ALGORITHMS, KIND, MAX_BYTES, MAX_FILES,
    content_fingerprint, data_name, declared_provenance, validate_manifest, validate_metadata)
from getittaxed.intelligence.provisioning import MLProvisioner


def build_asset(root, output, *, algorithm_id, provenance, source_id, title, url):
    root = checked_path(root, directory=True)
    output = checked_path(output, must_exist=False)
    if algorithm_id not in ALGORITHMS:
        raise ValueError("Choose a supported local neural asset algorithm.")
    if not isinstance(source_id, str) or not 1 <= len(source_id) <= 100 or not isinstance(title, str) or not 1 <= len(title) <= 200:
        raise ValueError("Use a unique short catalogue identity and title.")
    declared_provenance(provenance)
    MLProvisioner._url(url)
    if output.is_relative_to(root):
        raise ValueError("Write the archive outside the input model directory.")
    files, total = {}, 0
    for path in sorted(root.rglob("*")):
        if linked(path) or not (path.is_dir() or stat.S_ISREG(path.stat().st_mode)):
            raise ValueError("The prepared model must not contain links or special files.")
        if path.is_file():
            name = data_name(path.relative_to(root).as_posix())
            size = path.stat().st_size
            total += size
            if len(files) >= MAX_FILES or total > MAX_BYTES:
                raise ValueError("The prepared model exceeds the data archive budget.")
            files[name] = {"sha256": file_digest(path), "bytes": size}
    validate_metadata(root)
    entry = {"kind": "model_asset", "id": source_id, "title": title, "url": url,
             "platform": "any", "algorithms": [algorithm_id], "extracted_bytes": total,
             "file_count": len(files), "content_sha256": content_fingerprint(files), "provenance": provenance}
    manifest = {"schema": 1, "kind": KIND, "algorithm_id": algorithm_id,
                "provenance": provenance, "files": files, "content_sha256": entry["content_sha256"]}
    validate_manifest(manifest, entry)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="model-archive-", dir=output.parent) as directory:
        staged = Path(directory) / "model.zip"
        with zipfile.ZipFile(staged, "w", allowZip64=True) as archive:
            metadata = zipfile.ZipInfo("manifest.json")
            metadata.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(metadata, json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8"))
            for name, commitment in files.items():
                entry_info = zipfile.ZipInfo("model/" + name)
                entry_info.external_attr = (stat.S_IFREG | 0o600) << 16
                entry_info.compress_type = zipfile.ZIP_STORED
                content, size = hashlib.sha256(), 0
                with (root / name).open("rb") as incoming, archive.open(entry_info, "w", force_zip64=commitment["bytes"] >= 2 * 1024**3) as outgoing:
                    before = signature(os.fstat(incoming.fileno()))
                    for block in iter(lambda: incoming.read(1024 * 1024), b""):
                        size += len(block)
                        if size > commitment["bytes"]:
                            raise ValueError("A model file grew while it was packaged.")
                        content.update(block)
                        outgoing.write(block)
                    if before != signature(os.fstat(incoming.fileno())) or size != commitment["bytes"] or content.hexdigest() != commitment["sha256"]:
                        raise ValueError("A model file changed while it was packaged.")
                if staged.stat().st_size > MAX_ARCHIVE_BYTES:
                    raise ValueError("The model archive exceeds its compressed byte budget.")
        if staged.stat().st_size > MAX_ARCHIVE_BYTES:
            raise ValueError("The model archive exceeds its compressed byte budget.")
        entry.update(bytes=staged.stat().st_size, sha256=file_digest(staged))
        staged.replace(output)
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--entry", type=Path, required=True)
    parser.add_argument("--algorithm", choices=sorted(ALGORITHMS), required=True)
    parser.add_argument("--id", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--url", required=True, help="Exact HTTPS URL where these archive bytes will be hosted")
    parser.add_argument("--source-url", required=True, help="Declared public model source; no credentials or private query")
    parser.add_argument("--licence", required=True)
    args = parser.parse_args()
    entry = build_asset(args.model, args.output, algorithm_id=args.algorithm,
        provenance={"source": args.source_url, "licence": args.licence}, source_id=args.id, title=args.title, url=args.url)
    atomic_json(args.entry, {"sources": [entry]})
    print(json.dumps({"archive_sha256": entry["sha256"], "content_sha256": entry["content_sha256"],
                      "bytes": entry["bytes"], "files": entry["file_count"], "functional_quality_established": False}, indent=2))


if __name__ == "__main__":
    main()
