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
from urllib.parse import unquote, urlsplit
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
from optional_ml_models import (POLICY as MODEL_POLICY, build_model_catalogue, load_model_policy,
    read_model_catalogue, validate_model_record)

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
    for field in ("constraints", "neural_constraints"):
        constraints = value.get(field, [])
        if not isinstance(constraints, list) or len(constraints) > 200:
            raise ValueError("Optional dependency constraints must be a bounded list.")
        for entry in constraints:
            pinned_requirement(entry)
    cpu_wheels = value.get("cpu_wheels", {})
    if not isinstance(cpu_wheels, dict) or len(cpu_wheels) > 40:
        raise ValueError("The CPU wheel policy must have a bounded native population.")
    for runtime, wheel in cpu_wheels.items():
        if not re.fullmatch(r"(?:win-(?:x86|x64|arm64)|linux-(?:x64|arm64))/cp[0-9]{2,3}", runtime):
            raise ValueError("Each CPU wheel must identify its native platform and CPython ABI.")
        if (not isinstance(wheel, dict) or set(wheel) != {"requirement", "url", "sha256", "licence"}
                or not wheel["requirement"].startswith("torch==") or not wheel["requirement"].endswith("+cpu")
                or wheel["requirement"] != value["modules"].get("torch", {}).get("requirement")
                or not SHA256.fullmatch(str(wheel["sha256"])) or wheel["licence"] != "BSD-3-Clause"):
            raise ValueError("A CPU wheel needs its exact PyTorch version, publisher hash and declared licence.")
        parsed = urlsplit(release_base(wheel["url"]))
        if (parsed.hostname not in {"download.pytorch.org", "download-r2.pytorch.org"}
                or not parsed.path.startswith("/whl/cpu/torch-") or not parsed.path.endswith(".whl")
                or "+cpu-" not in unquote(parsed.path) or "-" + runtime.split("/")[1] + "-" not in parsed.path):
            raise ValueError("PyTorch CPU wheels must come from the exact official CPU wheel origin and ABI.")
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
        group["default"] = group["policy_complete"] and all(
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
               ROOT / "scripts/build_ml_model_asset.py", ROOT / "scripts/optional_ml_models.py", MODEL_POLICY, POLICY,
               ROOT / "scripts/verify_pretrained_provisioning.py",
               ROOT / "engine/getittaxed/intelligence/model_assets.py", ROOT / "engine/getittaxed/intelligence/provisioning.py",
               ROOT / "engine/getittaxed/intelligence/registry.py", ROOT / "engine/getittaxed/intelligence/service.py",
               ROOT / "engine/getittaxed/intelligence/file_changes.py", ROOT / "engine/getittaxed/paths.py",
               ROOT / "engine/getittaxed/intelligence/alia/bootstrap.py", ROOT / "engine/getittaxed/intelligence/alia/cognitive.py",
               ROOT / "engine/getittaxed/intelligence/alia/provisioning.py", ROOT / "engine/getittaxed/intelligence/alia/policy.py",
               ROOT / "engine/getittaxed/intelligence/alia/supervisor.py", ROOT / "engine/getittaxed/intelligence/orchestrator.py",
               ROOT / "engine/getittaxed/intelligence/library_packs.py", ROOT / "engine/getittaxed/intelligence/runtime.py",
               *sorted((ROOT / "engine/getittaxed/intelligence/algorithms").glob("*.py"))]
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "engine", "scripts", "packaging", ".github",
                            ".gitattributes", "pyproject.toml"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return {"application_version": __version__, "source_commit": commit, "source_dirty": bool(dirty),
            "source_hash_format": "utf8-lf",
            "source_sha256": {path.relative_to(ROOT).as_posix(): source_text_digest(path) for path in sources}}


def install_wheels(requirements, constraints, directory, *, cpu_wheel=None):
    """Use pip only as a binary resolver; no source archives or build hooks."""
    target, report = directory / "site-packages", directory / "pip-report.json"
    constraint_path, log_path = directory / "constraints.txt", directory / "pip.log"
    constraint_path.write_text("\n".join(constraints) + "\n", encoding="utf-8")
    selected = list(requirements)
    if cpu_wheel is not None:
        selected = [requirement for requirement in selected if not requirement.startswith("torch==")]
        selected.append("torch @ " + cpu_wheel["url"] + "#sha256=" + cpu_wheel["sha256"])
    args = [sys.executable, "-m", "pip", "--isolated", "install", "--only-binary=:all:", "--ignore-installed",
            "--no-compile", "--disable-pip-version-check", "--no-cache-dir", "--no-warn-script-location",
            "--index-url", "https://pypi.org/simple", "--target", str(target), "--report", str(report),
            "--constraint", str(constraint_path), *selected]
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
        exact_cpu = (cpu_wheel is not None and metadata.get("name", "").casefold() == "torch"
            and metadata.get("version") == cpu_wheel["requirement"].split("==")[1]
            and unquote(download.get("url", "")) == unquote(cpu_wheel["url"]) and sha256 == cpu_wheel["sha256"])
        if (parsed.scheme != "https" or not parsed.path.endswith(".whl") or item.get("is_yanked")
                or not SHA256.fullmatch(str(sha256 or ""))
                or not (exact_cpu or parsed.hostname == "files.pythonhosted.org" and not item.get("is_direct"))):
            raise ValueError("The dependency resolver did not prove a non-yanked PyPI binary wheel and its SHA-256.")
        normalized = re.sub(r"[-_.]+", "-", metadata["name"]).casefold()
        if cpu_wheel is not None and normalized == "torch" and not exact_cpu:
            raise ValueError("PyTorch must match its exact pinned official CPU wheel origin and SHA-256.")
        if cpu_wheel is not None and (normalized.startswith(("nvidia-", "cuda-", "cupy")) or normalized in {"triton", "pytorch-triton"}):
            raise ValueError("The CPU neural closure unexpectedly requires a GPU runtime distribution.")
        wheel = {"name": metadata["name"], "version": metadata["version"], "url": download["url"], "sha256": sha256}
        if exact_cpu:
            wheel["licence"] = cpu_wheel["licence"]
        wheels.append(wheel)
    if not wheels or len(wheels) > 1000:
        raise ValueError("The binary dependency closure is empty or exceeds its budget.")
    if cpu_wheel is not None and not any(wheel["name"].casefold() == "torch" for wheel in wheels):
        raise ValueError("The CPU closure does not include its pinned official PyTorch wheel.")
    return [target], {"mode": "pypi_binary_wheels_with_pinned_official_cpu_torch" if cpu_wheel else "pypi_binary_wheels",
                      "source_builds": 0, "wheels": wheels}


def verify_pack(path, identities, *, model_catalogue=None, model_policy_path=MODEL_POLICY):
    """Runs only in the clean verification interpreter; no downloads."""
    from getittaxed.intelligence.library_packs import LibraryPacks
    from getittaxed.intelligence.runtime import LocalExecutor
    from verify_optional_ml import training_rows, payload_for, checked
    adapters = {adapter.spec.id: adapter for adapter in get_algorithms()}
    if not identities or len(identities) != len(set(identities)):
        raise ValueError("A pack verification needs distinct registered optional algorithms.")
    selected = [adapters[identity] for identity in identities]
    if any(adapter.spec.backend != "optional" for adapter in selected):
        raise ValueError("An optional pack verification can only advertise registered optional algorithms.")
    neural = [adapter for adapter in selected if getattr(adapter, "needs_asset", False)]
    if neural and model_catalogue is None:
        raise ValueError("A neural library pack requires its exact pinned publisher model catalogue.")
    modules = sorted({name for adapter in selected for name in adapter.requires})
    if any(importlib.util.find_spec(name) is not None for name in modules):
        raise ValueError("Use a clean verification interpreter without these optional modules; an installed library could mask a broken pack.")
    output = {"passed": False, "archive_sha256": file_digest(path), "network_used": False,
              "semantic_quality_verified": False, "financial_quality_verified": False,
              "parent_optional_modules_absent": True, "fixture_data": "authored API probes; pinned pretrained weights for neural adapters",
              "model_assets": [], "algorithms": []}
    with tempfile.TemporaryDirectory(prefix="optional-pack-check-") as temporary:
        packs = LibraryPacks(temporary)
        admitted = packs.import_pack(path, expected_sha256=output["archive_sha256"])
        paths = packs.paths()
        executor = LocalExecutor(dependency_paths=packs.paths)
        try:
            assets = {}
            if neural:
                _, assets = read_model_catalogue(model_catalogue, policy_path=model_policy_path,
                                                admission_root=Path(temporary) / "model-data")
            for adapter in selected:
                config = {"_dependency_paths": paths, "n_estimators": 12, "iterations": 20, "max_items": 256, "max_memory_mb": 2048}
                if getattr(adapter, "needs_asset", False):
                    if adapter.spec.id not in assets:
                        raise ValueError("The neural adapter has no pinned publisher model for native verification: " + adapter.spec.id)
                    config["local_asset"] = assets[adapter.spec.id]["asset"]
                    config["_asset_qualification"] = config["local_asset"]["sha256"]
                if not adapter.availability(config)["available"]:
                    raise ValueError("The admitted pack does not provide " + adapter.spec.id)
                payload = ({"query": "the structure of a spreadsheet", "items": [
                    {"id": "related", "text": "a table with named columns"},
                    {"id": "unrelated", "text": "a recipe for baking bread"}]} if adapter in neural else payload_for(adapter.spec.id))
                started = time.monotonic()
                state = executor.execute(adapter, "fit", training_rows(), config=config, timeout_ms=60000) if adapter.spec.supervised else None
                result = executor.execute(adapter, "run", payload, state=state, config=config, timeout_ms=60000)
                count = len(payload["values"] if adapter.spec.input_kind == "values" else payload["items"])
                record = {"id": adapter.spec.id, **checked(result, count), "fit_executed": state is not None,
                          "duration_ms": round((time.monotonic() - started) * 1000, 3)}
                if adapter in neural:
                    if result["scores"][0] <= result["scores"][1]:
                        raise ValueError("The publisher encoder failed its declared authored retrieval smoke probe.")
                    asset = assets[adapter.spec.id]
                    output["model_assets"].append({"algorithm_id": adapter.spec.id, "id": asset["source"]["id"],
                        "archive_sha256": asset["source"]["sha256"], "content_sha256": asset["source"]["content_sha256"],
                        "model_policy_sha256": source_text_digest(model_policy_path), "functional_probe_passed": True,
                        "probe_kind": "authored_retrieval_smoke", "semantic_quality_verified": False, "financial_quality_verified": False})
                    record.update(pretrained_asset_used=True, functional_probe_passed=True,
                                  observed_scores=[float(value) for value in result["scores"]])
                output["algorithms"].append(record)
            output["child_process_used"] = executor.process.pid != os.getpid()
            if any(importlib.util.find_spec(name) is not None or name in sys.modules for name in modules):
                raise ValueError("An optional module escaped its worker into the parent.")
            if any(pack["state"] != "ready" for pack in packs.status()["packs"]):
                raise ValueError("Native execution modified an admitted pack.")
            if neural:
                from getittaxed.intelligence.algorithms.optional import local_asset
                for asset in assets.values():
                    local_asset({"local_asset": asset["asset"]})
            output.update(passed=True, population_unchanged_after_execution=True, distributions=admitted["distributions"])
        finally:
            executor.close()
    return output


def smoke_in_clean_python(archive, algorithms, directory, interpreter=None, *, model_catalogue=None, model_policy_path=MODEL_POLICY):
    if interpreter is None:
        environment = directory / "verification-python"
        venv.EnvBuilder(with_pip=False).create(environment)
        interpreter = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    receipt = directory / "verification.json"
    command = [str(interpreter), "-I", str(Path(__file__).resolve()), "--verify-pack", str(archive),
               "--algorithms", *algorithms, "--output", str(receipt)]
    if model_catalogue is not None:
        command.extend(["--model-catalogue", str(Path(model_catalogue).resolve()), "--model-policy", str(Path(model_policy_path).resolve())])
    environment = dict(os.environ, OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", TOKENIZERS_PARALLELISM="false")
    result = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=max(180, 125 * len(algorithms)))
    if result.returncode:
        raise RuntimeError("The native pack worker check failed. " + (result.stderr or result.stdout)[-2000:])
    return strict_json(receipt.read_text(encoding="utf-8"))


def build_catalogue(output, base_url, *, policy_path=POLICY, selected=(), installed=(), smoke_python=None,
                    model_catalogue=None, model_policy_path=MODEL_POLICY):
    policy = load_policy(policy_path)
    base_url, runtime = release_base(base_url), runtime_identity()
    source = source_identity()
    model_assets = {}
    if model_catalogue is not None:
        _, model_assets = read_model_catalogue(model_catalogue, policy_path=model_policy_path, expected_source=source)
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
                 "model_policy_sha256": source_text_digest(model_policy_path),
                 "packs": [], "unavailable": []}
    for group in groups:
        group = dict(group)
        group_pins = sorted(set(dependency_pins + (policy.get("neural_constraints", []) if group["needs_model_asset"] else [])))
        explicit = bool(requested.intersection([group["id"], *group["algorithms"], *group["library_names"]]))
        reason, unavailable_status, cpu_wheel = None, "not_selected", None
        if not group["policy_complete"]:
            reason = "The maintainer policy has not supplied every required distribution/version mapping."
        elif (requested and not explicit) or (not requested and not group["default"]):
            reason = "This library group is outside the selected small CPU pack build."
        elif group["needs_model_asset"]:
            eligible = [identity for identity in group["algorithms"] if identity in model_assets]
            if not eligible:
                reason = "No pinned publisher model catalogue was supplied for these neural adapters."
            else:
                absent = sorted(set(group["algorithms"]) - set(eligible))
                if absent:
                    catalogue["unavailable"].append({"group_id": group["id"], "platform": runtime["platform"],
                        "algorithms": absent, "reason": "No pinned publisher model exists for this adapter; library presence is not model support.",
                        "status": "not_selected"})
                group["algorithms"] = eligible
                cpu_wheel = policy.get("cpu_wheels", {}).get(runtime["platform"] + "/" + runtime["python"]["abi"])
                if cpu_wheel is None:
                    reason, unavailable_status = "No exact official CPU PyTorch wheel is pinned for this platform/ABI.", "unsupported_binary"
        if reason:
            catalogue["unavailable"].append({"group_id": group["id"], "platform": runtime["platform"],
                "algorithms": group["algorithms"], "reason": reason, "status": unavailable_status})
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
                    if cpu_wheel is not None:
                        roots, provenance = install_wheels(group["requirements"], group_pins, directory, cpu_wheel=cpu_wheel)
                    else:
                        roots, provenance = install_wheels(group["requirements"], dependency_pins, directory)
                receipt = build_pack(roots, archive, group["requirements"])
                # Installed-environment mode still obeys every applicable pin.
                normalized = lambda name: re.sub(r"[-_.]+", "-", name).lower()
                constraints = {normalized(value.split("==", 1)[0]): value.split("==", 1)[1]
                    for value in group_pins}
                for distribution in receipt["distributions"]:
                    name = normalized(distribution["name"])
                    if name in constraints and constraints[name] != distribution["version"]:
                        raise ValueError("The trusted environment violates a pinned dependency: " + name)
                if group["needs_model_asset"]:
                    verification = smoke_in_clean_python(archive, group["algorithms"], directory, smoke_python,
                        model_catalogue=model_catalogue, model_policy_path=model_policy_path)
                else:
                    verification = smoke_in_clean_python(archive, group["algorithms"], directory, smoke_python)
                if verification.get("passed") is not True or verification.get("archive_sha256") != receipt["sha256"]:
                    raise ValueError("The successful smoke receipt does not identify this exact archive.")
                pack = {"kind": "library_pack", "id": f"{group['id']}-{runtime['platform']}-{suffix}", "group_id": group["id"],
                    "title": " + ".join(group["library_names"]) + " local CPU algorithms", "filename": filename,
                    "url": base_url + "/" + filename, "sha256": receipt["sha256"], "bytes": archive.stat().st_size,
                    "expanded_bytes": receipt["bytes"], "platform": runtime["platform"], "python": runtime["python"],
                    "distributions": receipt["distributions"], "algorithms": group["algorithms"],
                    "capabilities": group["capabilities"], "provenance": provenance, "verification": verification}
                if group["needs_model_asset"]:
                    pack["required_model_assets"] = [model_assets[identity]["source"]["id"] for identity in group["algorithms"]]
                    pack["cpu_torch_wheel"] = cpu_wheel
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


def validate_pack_record(pack, catalogue, directory, *, policy_path=POLICY):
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
    neural_ids = {adapter.spec.id for adapter in get_algorithms() if getattr(adapter, "needs_asset", False)}.intersection(algorithms)
    if neural_ids:
        models = verification.get("model_assets", [])
        if (not isinstance(models, list) or {model.get("algorithm_id") for model in models} != neural_ids
                or len(models) != len(neural_ids) or sorted(pack.get("required_model_assets", [])) != sorted(model.get("id", "") for model in models)):
            raise ValueError("Every advertised neural adapter needs its exact executed publisher model.")
        for model in models:
            if (model.get("functional_probe_passed") is not True or model.get("semantic_quality_verified") is not False
                    or model.get("financial_quality_verified") is not False
                    or not SHA256.fullmatch(str(model.get("archive_sha256", "")))
                    or not SHA256.fullmatch(str(model.get("content_sha256", "")))
                    or model.get("model_policy_sha256") != catalogue.get("model_policy_sha256")):
                raise ValueError("The neural archive lacks a bounded executed pretrained-model receipt.")
        wheel = pack.get("cpu_torch_wheel", {})
        expected_wheel = load_policy(policy_path).get("cpu_wheels", {}).get(pack["platform"] + "/" + pack["python"]["abi"])
        if wheel != expected_wheel or catalogue.get("policy_sha256") != source_text_digest(policy_path):
            raise ValueError("The neural pack must match this runtime's exact official CPU wheel policy.")
        if wheel.get("requirement") not in {"torch==" + item["version"] for item in pack["distributions"] if item["name"].casefold() == "torch"}:
            raise ValueError("The neural pack did not include its exact declared CPU PyTorch distribution.")
        if pack.get("provenance", {}).get("mode") == "pypi_binary_wheels_with_pinned_official_cpu_torch":
            recorded = [item for item in pack["provenance"].get("wheels", []) if item["name"].casefold() == "torch"]
            if (len(recorded) != 1 or recorded[0].get("sha256") != wheel.get("sha256")
                    or unquote(recorded[0].get("url", "")) != unquote(wheel.get("url", ""))):
                raise ValueError("The neural dependency closure lacks its exact official CPU wheel receipt.")


def merge_catalogues(paths, output, *, expected_source=None, model_policy_path=MODEL_POLICY, require_models=False, policy_path=POLICY):
    expected_source = expected_source or source_identity()
    merged = {"schema": 1, "kind": KIND, **expected_source, "created_at": datetime.now(timezone.utc).isoformat(),
              "runtimes": [], "packs": [], "unavailable": []}
    runtimes, identities, names, urls = set(), set(), set(), set()
    model_stage = False
    model_policy = None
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
        if catalogue.get("model_policy_sha256") is not None and catalogue["model_policy_sha256"] != source_text_digest(model_policy_path):
            raise ValueError("Every target must use the exact same pinned publisher model policy.")
        portable = catalogue.get("stage") == "model_assets"
        if portable:
            if model_stage:
                raise ValueError("The portable model catalogue must appear exactly once.")
            read_model_catalogue(path, policy_path=model_policy_path, expected_source=expected_source)
            model_stage, model_policy = True, load_model_policy(model_policy_path)
            merged["model_policy_sha256"] = catalogue["model_policy_sha256"]
        runtime = catalogue.get("runtime", {})
        if not portable:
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
            if not portable:
                if pack.get("kind", "library_pack") != "library_pack":
                    raise ValueError("A native stage cannot advertise portable model data.")
                validate_pack_record(pack, catalogue, path.parent, policy_path=policy_path)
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
    if require_models and not model_stage:
        raise ValueError("The release must include its pinned publisher model asset stage.")
    model_packs = {pack["id"]: pack for pack in merged["packs"] if pack.get("kind") == "model_asset"}
    for pack in merged["packs"]:
        for model in pack.get("verification", {}).get("model_assets", []):
            advertised = model_packs.get(model["id"])
            if (advertised is None or advertised["sha256"] != model["archive_sha256"]
                    or advertised["content_sha256"] != model["content_sha256"]
                    or advertised["algorithms"] != [model["algorithm_id"]]):
                raise ValueError("A native neural library references model bytes absent from the same release catalogue.")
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
    parser.add_argument("--model-assets", action="store_true", help="Build the portable pinned publisher model data stage")
    parser.add_argument("--model-policy", type=Path, default=MODEL_POLICY)
    parser.add_argument("--model-file-cache", type=Path, help="Optional offline <model-id>/<filename> cache; every byte is still checked")
    parser.add_argument("--model-catalogue", type=Path, help="Portable stage and adjacent model archives for native neural inference")
    parser.add_argument("--require-model-assets", action="store_true", help="Reject a release merge without the portable model stage")
    parser.add_argument("--merge", type=Path, nargs="+")
    parser.add_argument("--verify-pack", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--algorithms", nargs="+", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.verify_pack:
        write_json(args.output, verify_pack(args.verify_pack, args.algorithms or [],
            model_catalogue=args.model_catalogue, model_policy_path=args.model_policy))
    elif args.merge:
        value = merge_catalogues(args.merge, args.output, model_policy_path=args.model_policy, require_models=args.require_model_assets,
                                 policy_path=args.policy)
        print(json.dumps({"catalogue": str(args.output), "packs": len(value["packs"]), "runtimes": len(value["runtimes"])}))
    else:
        if not args.release_base_url:
            parser.error("pack building requires --release-base-url for the actual release")
        if args.model_assets:
            destination, value = build_model_catalogue(args.output, release_base(args.release_base_url), source=source_identity(),
                library_policy_sha256=source_text_digest(args.policy), model_policy_path=args.model_policy, cache=args.model_file_cache)
        else:
            destination, value = build_catalogue(args.output, args.release_base_url, policy_path=args.policy, selected=args.group,
                installed=args.trusted_installed_site_packages, smoke_python=args.smoke_python,
                model_catalogue=args.model_catalogue, model_policy_path=args.model_policy)
        failed = [item for item in value["unavailable"] if item["status"] == "failed"]
        print(json.dumps({"catalogue": str(destination), "packs": len(value["packs"]), "unavailable": len(value["unavailable"]), "failed": failed}))
        if failed:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
