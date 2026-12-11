#!/usr/bin/env python3
"""Package an already installed, trusted ML environment for explicit offline use.

No package is downloaded or installed by this script. Run on the actual target
OS/architecture and CPython major/minor. Use --distribution repeatedly to take
the selected libraries and their installed dependency closure from supplied
site-packages directories. --whole-directory is for a deliberately prepared,
reviewed directory. Startup .pth files and outside-directory console scripts are
not admitted; omissions are reported in the manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import stat
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from getittaxed.intelligence.library_packs import KIND, MAX_BYTES, MAX_FILES, canonical_name, file_digest, linked, native_identity, runtime_identity


def normalized(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def selected_files(roots, requested):
    try:
        from packaging.requirements import Requirement
        from packaging.markers import default_environment
    except ImportError as exc:
        raise RuntimeError("The development-only library pack builder needs the packaging module") from exc
    available = {}
    for distribution in importlib.metadata.distributions(path=[str(root) for root in roots]):
        name = distribution.metadata.get("Name")
        if name:
            available.setdefault(normalized(name), distribution)
    pending = [Requirement(value) for value in requested]
    selected, examined_extras = {}, {}
    while pending:
        requirement = pending.pop(0)
        key = normalized(requirement.name)
        distribution = available.get(key)
        if distribution is None:
            raise ValueError("An installed dependency is missing from the supplied directories: " + requirement.name)
        if requirement.specifier and not requirement.specifier.contains(distribution.version, prereleases=True):
            raise ValueError("An installed dependency does not satisfy its required version: " + str(requirement))
        extras = set(requirement.extras)
        if key in selected and extras <= examined_extras[key]:
            continue
        selected[key] = distribution
        examined_extras.setdefault(key, set()).update(extras)
        if len(selected) > 1000:
            raise ValueError("The dependency closure exceeds its distribution budget")
        for expression in distribution.requires or []:
            dependency = Requirement(expression)
            environments = [dict(default_environment(), extra=extra) for extra in {"", *examined_extras[key]}]
            if dependency.marker is None or any(dependency.marker.evaluate(environment) for environment in environments):
                pending.append(dependency)
    files, omitted = {}, []
    records = []
    for key, distribution in sorted(selected.items()):
        records.append({"name": distribution.metadata["Name"], "version": distribution.version})
        if distribution.files is None:
            raise ValueError("An installed library has no auditable file record: " + key)
        for relative in distribution.files:
            path = Path(distribution.locate_file(relative))
            if "__pycache__" in path.parts or path.suffix.lower() in {".pyc", ".pyo"}:
                continue
            containing = next((root for root in roots if path.is_relative_to(root)), None)
            if containing is None or ".." in relative.parts:
                omitted.append({"distribution": key, "file": str(relative), "reason": "console_or_other_file_outside_site_packages"})
                continue
            parent = path.parent
            while parent != containing:
                if linked(parent):
                    raise ValueError("A selected library has a linked parent directory")
                parent = parent.parent
            name = path.relative_to(containing).as_posix()
            if path.suffix.casefold() == ".pth":
                omitted.append({"distribution": key, "file": name, "reason": "automatic_startup_path_or_code_is_not_admitted"})
                continue
            if key == "setuptools" and re.fullmatch(r"setuptools/(?:cli|gui)(?:-32|-64|-arm64)?\.exe", name):
                # Setuptools bundles launcher templates for every Windows
                # architecture even in its universal wheel. They generate
                # console scripts during installation; the isolated inference
                # worker neither installs packages nor creates these scripts.
                omitted.append({"distribution": key, "file": name, "reason": "nonruntime_setuptools_script_launcher"})
                continue
            canonical_name(name)
            if linked(path) or not path.is_file():
                raise ValueError("A selected library file is linked or missing: " + name)
            if name in files and file_digest(path) != file_digest(files[name]):
                raise ValueError("Selected distributions contain conflicting file bytes: " + name)
            files[name] = path
    return files, records, omitted


def write_pack(files, output, distributions=None, omitted=None):
    output = Path(output)
    if output.exists():
        raise FileExistsError("The library pack output already exists")
    identity = runtime_identity()
    if not files or len(files) > MAX_FILES:
        raise ValueError("The library pack needs a bounded nonempty file population")
    records, folded, total = {}, set(), 0
    for name, path in sorted(files.items()):
        canonical_name(name)
        if name.casefold() in folded or linked(path) or not stat.S_ISREG(path.stat().st_mode):
            raise ValueError("A selected library path collides, is linked or is not regular")
        folded.add(name.casefold())
        size = path.stat().st_size
        total += size
        if total > MAX_BYTES:
            raise ValueError("The library pack exceeds its file-byte budget")
        native_identity(path, identity["platform"])
        records[name] = {"sha256": file_digest(path), "bytes": size, "executable": bool(path.stat().st_mode & 0o111)}
    manifest = {"schema": 1, "kind": KIND, **identity, "files": records,
                "distributions": distributions or [], "omitted_startup_or_console_files": omitted or []}
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, sort_keys=True, separators=(",", ":")))
            for name, path in sorted(files.items()):
                commitment = records[name]
                info = zipfile.ZipInfo("site-packages/" + name)
                info.create_system = 3
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IFREG | (0o755 if commitment["executable"] else 0o644)) << 16
                digest, written = hashlib.sha256(), 0
                with path.open("rb") as source, archive.open(info, "w", force_zip64=True) as target:
                    for block in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(block)
                        written += len(block)
                        target.write(block)
                if written != commitment["bytes"] or digest.hexdigest() != commitment["sha256"]:
                    raise ValueError("A source library changed while the archive was being built")
        return {"path": str(output.resolve()), "sha256": file_digest(output), "platform": identity["platform"], "python": identity["python"],
                "files": len(records), "bytes": total, "distributions": distributions or [], "omitted": len(omitted or [])}
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def build_pack(site_packages, output, distributions=None):
    roots = [Path(value).absolute() for value in site_packages]
    if any(not root.is_dir() or linked(root) for root in roots):
        raise ValueError("A source site-packages directory is missing or linked")
    if distributions:
        files, metadata, omitted = selected_files(roots, distributions)
    else:
        files, metadata, omitted = {}, [], []
        for root in roots:
            for directory, subdirs, filenames in os.walk(root, followlinks=False):
                parent = Path(directory)
                subdirs[:] = [name for name in subdirs if name != "__pycache__"]
                if any(linked(parent / name) for name in subdirs):
                    raise ValueError("A source library directory is linked")
                for name in filenames:
                    path = parent / name
                    if path.suffix in {".pyc", ".pyo"}:
                        continue
                    relative = path.relative_to(root).as_posix()
                    if relative in files:
                        raise ValueError("Source library directories have colliding paths")
                    files[relative] = path
    return write_pack(files, output, metadata, omitted)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-packages", action="append", required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--distribution", action="append")
    selection.add_argument("--whole-directory", action="store_true")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    print(json.dumps(build_pack(args.site_packages, args.output, args.distribution), indent=2))


if __name__ == "__main__":
    main()
