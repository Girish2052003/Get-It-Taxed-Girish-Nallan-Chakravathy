#!/usr/bin/env python3
"""Build and execute real native optional-library packs for the release catalogue.

Run on the actual target OS, architecture and CPython. The default installation
uses pinned requirements and binary wheels only, in a disposable directory;
neither app dependencies nor the calling interpreter are modified. A separate
clean no-pip interpreter verifies each admitted pack through the real worker.
Only successful packs acquire download URLs. Unsupported binary targets are
listed explicitly. Other build/verification failures fail this command.

--merge takes the generated per-target JSON files and verifies their adjacent
archive bytes before writing one release catalogue. It never trusts a bare URL
or promotes an archive that did not pass the native API check.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
import venv
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.dont_write_bytecode = True

from getittaxed import __version__
from getittaxed.intelligence.algorithms import get_algorithms
from getittaxed.intelligence.library_packs import (KIND as PACK_KIND, MAX_ARCHIVE_BYTES, MAX_MANIFEST_BYTES,
    SHA256, file_digest, runtime_identity, strict_json)
from getittaxed.intelligence.store import digest
from build_ml_library_pack import build_pack

KIND = "get-it-taxed-optional-ml-catalogue"
PLATFORMS = {"win-x86", "win-x64", "win-arm64", "linux-x64", "linux-arm64"}
POLICY = ROOT / "scripts/optional_ml_policy.json"


class BinaryUnavailable(Exception):
    pass


def load_policy(path):
    value = strict_json(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema") != 1 or not isinstance(value.get("modules"), dict):
        raise ValueError("An explicit versioned optional-library policy is required.")
    if not value["modules"] or len(value["modules"]) > 100:
        raise ValueError("The optional policy must have a bounded module population.")
    for module, item in value["modules"].items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", module) or not isinstance(item, dict) or type(item.get("default")) is not bool:
            raise ValueError("Each optional module needs a distribution and an explicit default choice.")
        pinned_requirement(item.get("requirement"))
    constraints = value.get("constraints", [])
    if not isinstance(constraints, list) or len(constraints) > 200:
        raise ValueError("Optional dependency constraints must be a bounded list.")
    for entry in constraints:
        pinned_requirement(entry)
    return value


def pinned_requirement(value):
    if not isinstance(value, str):
        raise ValueError("Every distribution policy needs an exact version requirement.")
    # Intentionally admit only a small exact-version subset. The installed
    # closure builder subsequently validates full packaging requirements too.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*==(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?", value):
        raise ValueError("Every distribution policy must pin one exact version without a URL, extras or marker.")
    return value


def registry_groups(policy, algorithms=None):
    """Group the real installed registry by required modules, without recipes."""
    groups = {}
    for adapter in algorithms if algorithms is not None else get_algorithms():
        if adapter.spec.backend != "optional":
            continue
        libraries = sorted(set(adapter.requires))
        asset = bool(getattr(adapter, "needs_asset", False))
        identity = digest([libraries, asset])[:16]
        group = groups.setdefault(identity, {"id": identity, "library_names": libraries, "needs_model_asset": asset,
                                            "algorithms": [], "capabilities": set(), "descriptions": []})
        group["algorithms"].append(adapter.spec.id)
        group["capabilities"].update(adapter.spec.capabilities)
        group["descriptions"].append(adapter.spec.description)
    for group in groups.values():
        group["algorithms"].sort()
        group["capabilities"] = sorted(group["capabilities"])
        group["requirements"] = [policy["modules"][name]["requirement"] for name in group["library_names"] if name in policy["modules"]]
        group["policy_complete"] = len(group["requirements"]) == len(group["library_names"])
        group["default"] = not group["needs_model_asset"] and group["policy_complete"] and all(
            policy["modules"][name]["default"] for name in group["library_names"])
    return sorted(groups.values(), key=lambda group: group["library_names"])


def release_base(value):
    parsed = urlsplit(value) if isinstance(value, str) else None
    if not parsed or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Provide the actual HTTPS release asset base URL, without credentials, query or fragment.")
    return value.rstrip("/")


def source_text_digest(path):
    # Native Windows checkouts may use CRLF. Bind actual edited source text,
    # with a declared portable newline contract, rather than checkout bytes.
    return hashlib.sha256(Path(path).read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def source_identity():
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("The pack build must identify its exact source commit.")
    sources = [Path(__file__), ROOT / "scripts/build_ml_library_pack.py", ROOT / "scripts/verify_optional_ml.py",
               ROOT / "engine/getittaxed/intelligence/library_packs.py", ROOT / "engine/getittaxed/intelligence/runtime.py",
               *sorted((ROOT / "engine/getittaxed/intelligence/algorithms").glob("*.py"))]
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "engine", "scripts", "packaging", ".github",
                            ".gitattributes", "pyproject.toml"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return {"application_version": __version__, "source_commit": commit, "source_dirty": bool(dirty),
            "source_hash_format": "utf8-lf",
            "source_sha256": {path.relative_to(ROOT).as_posix(): source_text_digest(path) for path in sources}}


def install_wheels(requirements, constraints, directory):
    """Use pip only as a binary resolver; no source archives or build hooks."""
    target, report = directory / "site-packages", directory / "pip-report.json"
    constraint_path, log_path = directory / "constraints.txt", directory / "pip.log"
    constraint_path.write_text("\n".join(constraints) + "\n", encoding="utf-8")
    args = [sys.executable, "-m", "pip", "--isolated", "install", "--only-binary=:all:", "--ignore-installed",
            "--no-compile", "--disable-pip-version-check", "--no-cache-dir", "--no-warn-script-location",
            "--index-url", "https://pypi.org/simple", "--target", str(target), "--report", str(report),
            "--constraint", str(constraint_path), *requirements]
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PIP_") and key not in {"PYTHONPATH", "PYTHONHOME"}}
    environment["PIP_CONFIG_FILE"] = os.devnull
    with log_path.open("w", encoding="utf-8") as log:
        result = subprocess.run(args, stdout=log, stderr=subprocess.STDOUT, env=environment, timeout=900)
    if result.returncode:
        # A failed index fetch can end with pip's misleading "No matching
        # distribution" summary. A transport/server failure is a failed build,
        # never evidence that this architecture lacks compatible wheels.
        message = log_path.read_text(encoding="utf-8", errors="replace")
        transport = ("retrying", "could not fetch url", "connectionerror", "connection error", "connection refused",
                     "connection reset", "newconnectionerror", "network is unreachable", "name resolution",
                     "sslerror", "ssl error", "certificate_verify_failed", "proxyerror", "proxy error", "timed out",
                     "timeouterror", "readtimeout", "connecttimeout", "client error", "server error", "http error",
                     "403 forbidden", "401 unauthorized", "502 bad gateway", "503 service unavailable", "429 too many")
        if any(needle in message.casefold() for needle in transport):
            raise RuntimeError("The binary package index/download could not be reached reliably. " + message[-1000:])
        if ("No matching distribution found" in message or "Could not find a version that satisfies" in message
                or "no matching distributions available for your environment" in message.casefold()):
            raise BinaryUnavailable("No complete compatible binary-wheel closure exists under the selected version policy. " + message[-1000:])
        raise RuntimeError("The binary-only dependency installation failed. " + message[-1000:])
    resolution = strict_json(report.read_text(encoding="utf-8"))
    wheels = []
    for item in resolution.get("install", []):
        download, metadata = item.get("download_info", {}), item.get("metadata", {})
        parsed = urlsplit(download.get("url", ""))
        sha256 = download.get("archive_info", {}).get("hashes", {}).get("sha256")
        if (parsed.scheme != "https" or parsed.hostname != "files.pythonhosted.org" or not parsed.path.endswith(".whl")
                or not SHA256.fullmatch(str(sha256 or "")) or item.get("is_direct") or item.get("is_yanked")):
            raise ValueError("The dependency resolver did not prove a non-yanked PyPI binary wheel and its SHA-256.")
        wheels.append({"name": metadata["name"], "version": metadata["version"], "url": download["url"], "sha256": sha256})
    if not wheels or len(wheels) > 1000:
        raise ValueError("The binary dependency closure is empty or exceeds its budget.")
    return [target], {"mode": "pypi_binary_wheels", "source_builds": 0, "wheels": wheels}


def verify_pack(path, identities):
    """Runs only in the clean verification interpreter; no downloads."""
    from getittaxed.intelligence.library_packs import LibraryPacks
    from getittaxed.intelligence.runtime import LocalExecutor
    from verify_optional_ml import training_rows, payload_for, checked
    adapters = {adapter.spec.id: adapter for adapter in get_algorithms()}
    if not identities or len(identities) != len(set(identities)):
        raise ValueError("A pack verification needs distinct registered optional algorithms.")
    selected = [adapters[identity] for identity in identities]
    if any(adapter.spec.backend != "optional" or getattr(adapter, "needs_asset", False) for adapter in selected):
        raise ValueError("Automatic catalogue smoke covers local CPU libraries; neural assets need their own explicit check.")
    modules = sorted({name for adapter in selected for name in adapter.requires})
    if any(importlib.util.find_spec(name) is not None for name in modules):
        raise ValueError("Use a clean verification interpreter without these optional modules; an installed library could mask a broken pack.")
    output = {"passed": False, "archive_sha256": file_digest(path), "network_used": False,
              "semantic_quality_verified": False, "financial_quality_verified": False,
              "parent_optional_modules_absent": True, "fixture_data": "synthetic API contract examples", "algorithms": []}
    with tempfile.TemporaryDirectory(prefix="optional-pack-check-") as temporary:
        packs = LibraryPacks(temporary)
        admitted = packs.import_pack(path, expected_sha256=output["archive_sha256"])
        paths = packs.paths()
        executor = LocalExecutor(dependency_paths=packs.paths)
        try:
            for adapter in selected:
                config = {"_dependency_paths": paths, "n_estimators": 12, "iterations": 20, "max_items": 256, "max_memory_mb": 2048}
                if not adapter.availability(config)["available"]:
                    raise ValueError("The admitted pack does not provide " + adapter.spec.id)
                payload = payload_for(adapter.spec.id)
                started = time.monotonic()
                state = executor.execute(adapter, "fit", training_rows(), config=config, timeout_ms=60000) if adapter.spec.supervised else None
                result = executor.execute(adapter, "run", payload, state=state, config=config, timeout_ms=60000)
                count = len(payload["values"] if adapter.spec.input_kind == "values" else payload["items"])
                output["algorithms"].append({"id": adapter.spec.id, **checked(result, count),
                    "fit_executed": state is not None, "duration_ms": round((time.monotonic() - started) * 1000, 3)})
            output["child_process_used"] = executor.process.pid != os.getpid()
            if any(importlib.util.find_spec(name) is not None or name in sys.modules for name in modules):
                raise ValueError("An optional module escaped its worker into the parent.")
            if any(pack["state"] != "ready" for pack in packs.status()["packs"]):
                raise ValueError("Native execution modified an admitted pack.")
            output.update(passed=True, population_unchanged_after_execution=True, distributions=admitted["distributions"])
        finally:
            executor.close()
    return output


def smoke_in_clean_python(archive, algorithms, directory, interpreter=None):
    if interpreter is None:
        environment = directory / "verification-python"
        venv.EnvBuilder(with_pip=False).create(environment)
        interpreter = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    receipt = directory / "verification.json"
    result = subprocess.run([str(interpreter), "-I", str(Path(__file__).resolve()), "--verify-pack", str(archive),
                             "--algorithms", *algorithms, "--output", str(receipt)],
                            capture_output=True, text=True, timeout=max(180, 125 * len(algorithms)))
    if result.returncode:
        raise RuntimeError("The native pack worker check failed. " + (result.stderr or result.stdout)[-2000:])
    return strict_json(receipt.read_text(encoding="utf-8"))


def build_catalogue(output, base_url, *, policy_path=POLICY, selected=(), installed=(), smoke_python=None):
    policy = load_policy(policy_path)
    base_url, runtime = release_base(base_url), runtime_identity()
    source = source_identity()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    groups = registry_groups(policy)
    dependency_pins = sorted(set([item["requirement"] for item in policy["modules"].values()] + policy.get("constraints", [])))
    requested = set(selected)
    known = {value for group in groups for value in [group["id"], *group["algorithms"], *group["library_names"]]}
    if requested - known:
        raise ValueError("Unknown optional group, algorithm or module: " + ", ".join(sorted(requested - known)))
    catalogue = {"schema": 1, "kind": KIND, **source, "runtime": runtime,
                 "created_at": datetime.now(timezone.utc).isoformat(), "policy_sha256": source_text_digest(policy_path),
                 "packs": [], "unavailable": []}
    for group in groups:
        explicit = bool(requested.intersection([group["id"], *group["algorithms"], *group["library_names"]]))
        reason = None
        if group["needs_model_asset"]:
            reason = "Neural adapters require a separately authorized library pack and real local model weights."
        elif not group["policy_complete"]:
            reason = "The maintainer policy has not supplied every required distribution/version mapping."
        elif (requested and not explicit) or (not requested and not group["default"]):
            reason = "This library group is outside the selected small CPU pack build."
        if reason:
            catalogue["unavailable"].append({"group_id": group["id"], "platform": runtime["platform"],
                "algorithms": group["algorithms"], "reason": reason, "status": "not_selected"})
            continue
        suffix = runtime["python"]["abi"]
        filename = f"GetItTaxed-optional-ml-{runtime['platform']}-{suffix}-{group['id']}.gitml"
        archive = output / filename
        if archive.exists():
            raise FileExistsError("Do not overwrite a previously built pack: " + str(archive))
        try:
            with tempfile.TemporaryDirectory(prefix="optional-ml-build-") as temporary:
                directory = Path(temporary)
                if installed:
                    roots = [Path(value).resolve() for value in installed]
                    provenance = {"mode": "explicit_trusted_installed_environment", "source_builds": "not_assessed",
                                  "network_used": False}
                else:
                    roots, provenance = install_wheels(group["requirements"], dependency_pins, directory)
                receipt = build_pack(roots, archive, group["requirements"])
                # Installed-environment mode still obeys every applicable pin.
                normalized = lambda name: re.sub(r"[-_.]+", "-", name).lower()
                constraints = {normalized(value.split("==", 1)[0]): value.split("==", 1)[1]
                               for value in dependency_pins}
                for distribution in receipt["distributions"]:
                    name = normalized(distribution["name"])
                    if name in constraints and constraints[name] != distribution["version"]:
                        raise ValueError("The trusted environment violates a pinned dependency: " + name)
                verification = smoke_in_clean_python(archive, group["algorithms"], directory, smoke_python)
                if verification.get("passed") is not True or verification.get("archive_sha256") != receipt["sha256"]:
                    raise ValueError("The successful smoke receipt does not identify this exact archive.")
                pack = {"id": f"{group['id']}-{runtime['platform']}-{suffix}", "group_id": group["id"],
                    "title": " + ".join(group["library_names"]) + " local CPU algorithms", "filename": filename,
                    "url": base_url + "/" + filename, "sha256": receipt["sha256"], "bytes": archive.stat().st_size,
                    "expanded_bytes": receipt["bytes"], "platform": runtime["platform"], "python": runtime["python"],
                    "distributions": receipt["distributions"], "algorithms": group["algorithms"],
                    "capabilities": group["capabilities"], "provenance": provenance, "verification": verification}
                catalogue["packs"].append(pack)
        except Exception as exc:
            archive.unlink(missing_ok=True)
            catalogue["unavailable"].append({"group_id": group["id"], "platform": runtime["platform"],
                "algorithms": group["algorithms"], "status": "unsupported_binary" if isinstance(exc, BinaryUnavailable) else "failed",
                "reason": type(exc).__name__ + ": " + str(exc)[:2400]})
    destination = output / f"optional-ml-catalogue-{runtime['platform']}-{runtime['python']['abi']}.json"
    write_json(destination, catalogue)
    return destination, catalogue


def checked_python(value):
    if (not isinstance(value, dict) or set(value) != {"implementation", "major", "minor", "abi"}
            or value.get("implementation") != "cpython" or type(value.get("major")) is not int or value["major"] != 3
            or type(value.get("minor")) is not int or not 8 <= value["minor"] <= 30
            or value.get("abi") != f"cp{value['major']}{value['minor']}"):
        raise ValueError("The optional pack must identify its exact CPython ABI.")


def validate_pack_record(pack, catalogue, directory):
    runtime = catalogue["runtime"]
    checked_python(pack.get("python"))
    if pack.get("platform") != runtime["platform"] or pack["python"] != runtime["python"]:
        raise ValueError("A pack cannot claim a different platform/ABI from its native build.")
    filename = pack.get("filename", "")
    if not re.fullmatch(r"GetItTaxed-optional-ml-(?:win-(?:x86|x64|arm64)|linux-(?:x64|arm64))-cp[0-9]{2,3}-[a-f0-9]{16}\.gitml", filename):
        raise ValueError("The optional pack asset name is not a unique safe release filename.")
    if f"-{runtime['platform']}-{runtime['python']['abi']}-" not in filename:
        raise ValueError("The optional pack filename disagrees with its runtime.")
    parsed = urlsplit(pack.get("url", ""))
    release_base(pack.get("url", ""))
    if parsed.path.rsplit("/", 1)[-1] != filename:
        raise ValueError("The pack URL must identify the verified archive filename.")
    if not SHA256.fullmatch(str(pack.get("sha256", ""))) or type(pack.get("bytes")) is not int or not 1 <= pack["bytes"] <= MAX_ARCHIVE_BYTES:
        raise ValueError("The optional pack needs exact bounded archive bytes and SHA-256.")
    verification = pack.get("verification", {})
    if (verification.get("passed") is not True or verification.get("archive_sha256") != pack["sha256"]
            or verification.get("network_used") is not False or verification.get("child_process_used") is not True
            or verification.get("parent_optional_modules_absent") is not True
            or verification.get("population_unchanged_after_execution") is not True):
        raise ValueError("The optional archive has no successful isolated native worker receipt.")
    algorithms = pack.get("algorithms", [])
    executed = verification.get("algorithms", [])
    if (not isinstance(algorithms, list) or not algorithms or len(set(algorithms)) != len(algorithms)
            or sorted(algorithms) != sorted(item.get("id", "") for item in executed)
            or any(item.get("status") != "ok" or type(item.get("scores")) is not int or item["scores"] <= 0 for item in executed)):
        raise ValueError("Every advertised optional algorithm must have executed successfully.")
    path = directory / filename
    if path.is_symlink() or not path.is_file() or path.stat().st_size != pack["bytes"] or file_digest(path) != pack["sha256"]:
        raise ValueError("The catalogue's adjacent optional archive is missing or changed.")
    with zipfile.ZipFile(path) as archive:
        manifest_info = archive.getinfo("manifest.json")
        if manifest_info.file_size > MAX_MANIFEST_BYTES:
            raise ValueError("The optional archive manifest exceeds its budget.")
        manifest = strict_json(archive.read(manifest_info))
    if (manifest.get("schema") != 1 or manifest.get("kind") != PACK_KIND or manifest.get("platform") != pack["platform"]
            or manifest.get("python") != pack["python"] or manifest.get("distributions", []) != pack.get("distributions")):
        raise ValueError("The actual archive manifest disagrees with the catalogue's runtime or distributions.")


def merge_catalogues(paths, output, *, expected_source=None):
    expected_source = expected_source or source_identity()
    merged = {"schema": 1, "kind": KIND, **expected_source, "created_at": datetime.now(timezone.utc).isoformat(),
              "runtimes": [], "packs": [], "unavailable": []}
    runtimes, identities, names, urls = set(), set(), set(), set()
    policy_sha256 = None
    for path in map(Path, paths):
        if path.stat().st_size > 16 * 1024**2:
            raise ValueError("The optional catalogue exceeds its metadata budget.")
        catalogue = strict_json(path.read_text(encoding="utf-8"))
        if catalogue.get("schema") != 1 or catalogue.get("kind") != KIND:
            raise ValueError("Unknown optional catalogue contract.")
        if catalogue.get("source_hash_format") != "utf8-lf" or any(catalogue.get(key) != expected_source[key] for key in ("application_version", "source_commit", "source_sha256", "source_hash_format")):
            raise ValueError("Optional catalogues must come from this same application version and exact source.")
        policy = catalogue.get("policy_sha256")
        if not SHA256.fullmatch(str(policy or "")) or policy_sha256 not in {None, policy}:
            raise ValueError("All optional targets must use the same explicit version policy.")
        policy_sha256 = policy
        runtime = catalogue.get("runtime", {})
        checked_python(runtime.get("python"))
        key = (runtime.get("platform"), runtime["python"]["abi"])
        if key[0] not in PLATFORMS or key in runtimes:
            raise ValueError("A native platform/ABI catalogue must appear exactly once.")
        runtimes.add(key)
        merged["runtimes"].append(runtime)
        packs, unavailable = catalogue.get("packs"), catalogue.get("unavailable")
        if not isinstance(packs, list) or len(packs) > 100 or not isinstance(unavailable, list) or len(unavailable) > 100:
            raise ValueError("Invalid optional catalogue population.")
        for pack in packs:
            validate_pack_record(pack, catalogue, path.parent)
            if not isinstance(pack.get("id"), str) or not pack["id"] or pack["id"] in identities or pack["filename"] in names or pack["url"] in urls:
                raise ValueError("Optional pack identity, filename and URL must be unique.")
            identities.add(pack["id"])
            names.add(pack["filename"])
            urls.add(pack["url"])
            merged["packs"].append(pack)
        for item in unavailable:
            if item.get("platform") != runtime["platform"] or item.get("status") == "failed":
                raise ValueError("An optional native build failed; do not publish its catalogue as supported.")
            merged["unavailable"].append(item)
    if not runtimes:
        raise ValueError("Provide at least one actual native catalogue.")
    merged["policy_sha256"] = policy_sha256
    write_json(output, merged)
    return merged


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release-base-url")
    parser.add_argument("--policy", type=Path, default=POLICY)
    parser.add_argument("--group", action="append", default=[])
    parser.add_argument("--trusted-installed-site-packages", type=Path, action="append", default=[])
    parser.add_argument("--smoke-python", type=Path)
    parser.add_argument("--merge", type=Path, nargs="+")
    parser.add_argument("--verify-pack", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--algorithms", nargs="+", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.verify_pack:
        write_json(args.output, verify_pack(args.verify_pack, args.algorithms or []))
    elif args.merge:
        value = merge_catalogues(args.merge, args.output)
        print(json.dumps({"catalogue": str(args.output), "packs": len(value["packs"]), "runtimes": len(value["runtimes"])}))
    else:
        if not args.release_base_url:
            parser.error("pack building requires --release-base-url for the actual release")
        destination, value = build_catalogue(args.output, args.release_base_url, policy_path=args.policy, selected=args.group,
            installed=args.trusted_installed_site_packages, smoke_python=args.smoke_python)
        failed = [item for item in value["unavailable"] if item["status"] == "failed"]
        print(json.dumps({"catalogue": str(destination), "packs": len(value["packs"]), "unavailable": len(value["unavailable"]), "failed": failed}))
        if failed:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
