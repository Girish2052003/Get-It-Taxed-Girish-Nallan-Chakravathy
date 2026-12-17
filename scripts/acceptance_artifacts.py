"""Bind acceptance-only native artifacts to exact candidate source and version edits."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

from combine_update_feeds import portable_asset
from plugin_assets import PLUGIN_FILES, plugin_population
from release_trust import acceptance_version
from stamp_acceptance_version import VERSION_FILES, transform
from verify_alia_installation import validate_result as validate_installed_alia


def sha256(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def source_bytes(repository, revision, relative):
    return subprocess.check_output(["git", "show", revision + ":" + relative], cwd=repository)


def verify_stamp(stamp, repository, source_commit, production):
    target = acceptance_version(production)
    if (stamp.get("schema") != 1 or stamp.get("source_commit") != source_commit
            or stamp.get("production_version") != production or stamp.get("acceptance_version") != target
            or stamp.get("acceptance_only") is not True or stamp.get("production_publication_allowed") is not False):
        raise ValueError("Acceptance artifacts identify a different candidate, release or publication boundary.")
    expected = []
    for relative in VERSION_FILES:
        before = source_bytes(repository, source_commit, relative)
        expected.append({"path": relative, "before_sha256": hashlib.sha256(before).hexdigest(),
                         "after_sha256": hashlib.sha256(transform(relative, before, production, target)).hexdigest()})
    if stamp.get("changed_files") != expected:
        raise ValueError("Acceptance build changed more than the exact permitted release identity declarations.")
    return expected


def verify_engine_population(portable, repository, source_commit, production, *, stamped=True):
    target = acceptance_version(production)
    tracked = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", source_commit, "engine/getittaxed"],
                                      cwd=repository, text=True).splitlines()
    plugin_population(tracked, production)
    selected = [name for name in tracked if name.endswith(".py") or name in PLUGIN_FILES
                or name == "engine/getittaxed/release-public-key.txt"]
    verified = {}
    with zipfile.ZipFile(portable) as archive:
        expected_names = {"app/" + name for name in selected}
        members = [info.filename for info in archive.infolist() if not info.is_dir()]
        plugin_population(members, production, prefix="app/")
        actual_names = [name for name in members if name.startswith("app/engine/getittaxed/")
                        and (name.endswith(".py") or name.endswith("/release-public-key.txt")
                             or name.removeprefix("app/") in PLUGIN_FILES)]
        if len(actual_names) != len(expected_names) or set(actual_names) != expected_names:
            raise ValueError("Acceptance native application has a different engine source population.")
        for name in selected:
            expected = source_bytes(repository, source_commit, name)
            if stamped and name in VERSION_FILES:
                expected = transform(name, expected, production, target)
            actual = archive.read("app/" + name)
            # The plugin has its own interface version. Never stamp or normalize
            # its templates, including their line endings.
            if name in PLUGIN_FILES:
                if actual != expected:
                    raise ValueError("Plugin bytes differ from the reviewed source: " + name)
                verified[name] = hashlib.sha256(expected).hexdigest()
                continue
            if actual.replace(b"\r\n", b"\n") != expected.replace(b"\r\n", b"\n"):
                raise ValueError("Acceptance native application includes non-version source changes: " + name)
            verified[name] = hashlib.sha256(expected.decode("utf-8").replace("\r\n", "\n")
                                            .replace("\r", "\n").encode("utf-8")).hexdigest()
    return verified


def installed_alia_source(repository, source_commit, verified_engine):
    """Use candidate Git bytes and the independently checked version-only payload.

    The publishing checkout remains at the production version. Reading its
    working tree here would either reject the legitimate acceptance stamp or
    accidentally authorize an unrelated installed engine.
    """
    probe = source_bytes(repository, source_commit, "scripts/verify_alia_installation.py")
    return {"source_commit": source_commit, "source_hash_format": "utf8-lf",
            "engine_sha256": verified_engine,
            "acceptance_script_sha256": hashlib.sha256(probe.decode("utf-8").replace("\r\n", "\n")
                                                       .replace("\r", "\n").encode("utf-8")).hexdigest()}


def native_receipts(directory, platform, version, *, expected_alia_source):
    names = ["native-architecture.json", "installed-native-architecture.json", "portable-integrity.json",
             "update-validation.json", "installed-demo/desktop-integration.json", "alia-installed.json"]
    if platform.startswith("linux-"):
        names += ["posix-build.json", "installer-validation.json"]
    values = {name: json.loads((directory / name).read_text(encoding="utf-8-sig")) for name in names}
    validate_installed_alia(values["alia-installed.json"], platform, version, expected_source=expected_alia_source)
    desktop = values["installed-demo/desktop-integration.json"]
    if (desktop.get("desktop_version") != version or desktop.get("private_engine_handshake") is not True
            or desktop.get("engine_hello", {}).get("version") != version
            or desktop.get("audit", {}).get("status") != "verified"
            or desktop.get("audit", {}).get("summary", {}).get("branches") != 2
            or desktop.get("audit", {}).get("summary", {}).get("repairs") != 0):
        raise ValueError("Acceptance build lacks its actual installed desktop/private-engine audit receipt.")
    update = values["update-validation.json"]
    if update.get("passed") is not True and update.get("status") != "passed":
        raise ValueError("Acceptance build did not complete native update/recovery verification.")
    if platform.startswith("linux-"):
        native = values["posix-build.json"]
        if (native.get("platform") != platform or native.get("version") != version
                or native.get("release_acceptance_complete") is not True
                or native.get("native_desktop_and_installer_gate") is not True
                or values["installer-validation.json"].get("passed") is not True):
            raise ValueError("Acceptance Linux build omitted required native installer gates.")
    else:
        if any(values[name].get("passed") is not True or values[name].get("platform") != platform
               for name in ("native-architecture.json", "installed-native-architecture.json")):
            raise ValueError("Acceptance Windows build lacks actual native architecture measurements.")
    return names


def finalize(directory, repository, stamp_path, platform):
    directory, repository = Path(directory), Path(repository)
    stamp = json.loads(Path(stamp_path).read_text())
    source, production, version = stamp["source_commit"], stamp["production_version"], stamp["acceptance_version"]
    changes = verify_stamp(stamp, repository, source, production)
    changed = set(subprocess.check_output(["git", "diff", "--name-only", source], cwd=repository, text=True).splitlines())
    if changed != set(VERSION_FILES) or any(sha256(repository / item["path"]) != item["after_sha256"] for item in changes):
        raise ValueError("Acceptance build source differs from its isolated version-only stamp.")
    portable = directory / portable_asset(version, platform)
    engine = verify_engine_population(portable, repository, source, production)
    names = native_receipts(directory, platform, version,
                            expected_alia_source=installed_alia_source(repository, source, engine))
    names += [portable.name, "acceptance-version-stamp.json"]
    (directory / "acceptance-version-stamp.json").write_text(json.dumps(stamp, indent=2) + "\n")
    result = {"schema": 1, "platform": platform, "source_commit": source, "production_version": production,
              "acceptance_version": version, "acceptance_only": True, "production_publication_allowed": False,
              "native_packaging_complete": True, "version_only_engine_source_verified": True,
              "files": {name: sha256(directory / name) for name in names}}
    (directory / ("acceptance-build-" + platform + ".json")).write_text(json.dumps(result, indent=2) + "\n")
    return result


def verify(directory, repository, source, production, platform):
    directory, repository = Path(directory), Path(repository)
    result = json.loads((directory / ("acceptance-build-" + platform + ".json")).read_text())
    if (result.get("schema") != 1 or result.get("platform") != platform or result.get("source_commit") != source
            or result.get("production_version") != production or result.get("acceptance_version") != acceptance_version(production)
            or result.get("acceptance_only") is not True or result.get("production_publication_allowed") is not False
            or result.get("native_packaging_complete") is not True or result.get("version_only_engine_source_verified") is not True):
        raise ValueError("Acceptance build receipt does not identify the exact tested candidate and purpose.")
    verify_stamp(json.loads((directory / "acceptance-version-stamp.json").read_text()), repository, source, production)
    engine = verify_engine_population(directory / portable_asset(acceptance_version(production), platform),
                                      repository, source, production)
    names = native_receipts(directory, platform, acceptance_version(production),
                            expected_alia_source=installed_alia_source(repository, source, engine))
    names += [portable_asset(acceptance_version(production), platform), "acceptance-version-stamp.json"]
    if result.get("files") != {name: sha256(directory / name) for name in names}:
        raise ValueError("Acceptance-only artifact bytes differ from their complete native build receipt.")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("finalize", "verify"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--repository", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--stamp", type=Path)
    parser.add_argument("--source-commit")
    parser.add_argument("--production-version")
    parser.add_argument("--platform", required=True)
    args = parser.parse_args()
    if args.action == "finalize":
        if args.stamp is None: parser.error("finalize requires --stamp")
        result = finalize(args.directory, args.repository, args.stamp, args.platform)
    else:
        if not args.source_commit or not args.production_version: parser.error("verify requires --source-commit and --production-version")
        result = verify(args.directory, args.repository, args.source_commit, args.production_version, args.platform)
    print(json.dumps({key: result[key] for key in ("platform", "source_commit", "production_version", "acceptance_version", "acceptance_only")}))
