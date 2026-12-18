"""Stage or recheck the Windows 0.9.2 patch. Never signs or publishes a package."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from acceptance_artifacts import (installed_alia_source, native_receipts, sha256,
                                  verify_engine_population)
from getittaxed.control_catalog import OPERATIONS
from prepare_signed_release import verify_receipt
from verify_candidate_transition import review_trial
from verify_installer_architecture import checked_windows_assembly, inspect_portable
from verify_v07_matrix import (CANDIDATE, WINDOWS, check_installers, check_payloads, check_update,
                               demand, fields, installed)
from verify_windows_090 import INSTALLED

VERSION = "0.9.2"
ARCHES = ("x64", "arm64")
OLDER = "x64-nt10-20348"
CASES = (*WINDOWS, OLDER)
SETUP = f"GetItTaxed-{VERSION}-Setup.exe"
ALIAS = "GetItTaxed-Setup.exe"
PATCH = "patch-validation.json"
SCOPE = ("Windows x64 and ARM64, four installer cases, connection controls, background behavior and isolated recovery. "
         "Production signing, live ChatGPT connections and financial acceptance are separate.")
# Require the 0.9.1 regression checks alongside the new installed 0.9.2 controls.
# A previous build or a static UI inventory cannot substitute for either host.
PATCH_CHECKS = (
    "windows_form_bindings.taskbar_minimize_restore",
    "windows_form_bindings.page_back_navigation",
    "windows_form_bindings.page_back_update_guard",
    "windows_form_bindings.live_activity.assistant_live_evidence",
    "windows_form_bindings.live_activity.assistant_access_editor",
    "windows_form_bindings.live_activity.assistant_inline_connections",
    "windows_form_bindings.live_activity.assistant_background_controls",
    "windows_form_bindings.live_activity.assistant_user_duration",
    "windows_form_bindings.live_activity.account_pin_isolation",
    "windows_form_bindings.hidden_startup_restore",
    "windows_form_bindings.taskbar_background_fallback",
    "windows_form_bindings.background_preference_roundtrip",
    "windows_form_bindings.taskbar_restore_hidden",
    "windows_form_bindings.background_exit_guards",
    "text_selection.drag_range", "text_selection.reverse_drag", "text_selection.binding_preserved",
    "text_selection.stale_cleared", "text_selection.native_controls_unchanged",
)
EVIDENCE = ("native-architecture", "installed-native-architecture", "update-validation",
            "runtime-preparation", "crt-bundle-validation", "portable-integrity")


def read(path):
    return json.loads(path.read_bytes())


def package(arch):
    return f"GetItTaxed-{VERSION}-Windows-{arch}"


def host(record, source, run):
    fields(record, source=source, run=str(run))
    demand(record.get("os") and str(record.get("build", "")).isdigit(), "Missing Windows host identity")


def interactive(record, platform, portable):
    fields(record["result"], passed=True, platform=platform, version=VERSION, same_version=True,
           published_upgrade=False, desktop_ready=True, committed=True, normal_desktop_close=True)
    levels = record["result"]["visible_progress"]
    demand(all(type(n) is int and 0 <= n <= 100 for n in levels)
           and 100 in levels and any(90 <= n < 100 for n in levels), "Missing launcher progress")
    check = record["portable"]
    fields(check, **{k: portable[k] for k in ("platform", "version", "archive_sha256", "manifest_sha256",
                                            "launcher_sha256", "application_files")})
    demand(check["inspected_binaries"] > 0, "Interactive test did not inspect the packaged application")


def installers(records, assembly, portables, source, run):
    demand(set(records) == set(CASES), "Wrong Windows installer cases")
    check_payloads("win", assembly["input_portable_commitments"], portables)
    for case, record in records.items():
        host(record["host"], source, run)
        if case == OLDER:
            demand(str(record["host"]["build"]) == "20348", "Older kernel was not exercised")
        fields(record["result"], **assembly)

    # Reuse the full selection, runtime, DPAPI, reinstall and migration checks.
    # Run the x64 case on both Windows kernels against the very same setup.
    for x64 in ("x64-native", OLDER):
        def evidence(folder, filename):
            name = folder.removeprefix("Universal-installer-evidence-")
            return records[x64 if name == "x64-native" else name]["result"]
        check_installers(evidence, portables)


def validate(release, report, repository):
    demand(CANDIDATE == VERSION, "Patch gate can only release 0.9.2")
    source, run = report["source"], report["run"]
    demand(re.fullmatch("[a-f0-9]{40}", source) and type(run) is int and run > 0, "Invalid source identity")
    fields(report, schema=1, version=VERSION, repository=repository, scope=SCOPE,
           full_financial_assessment_rerun=False,
           historical_assessment=f"https://github.com/{repository}/actions/runs/50048322291")
    demand(set(report["native"]) == set(ARCHES), "Expected both native Windows packages")
    portables = {}
    routes = sum(op.effect != "local" for op in OPERATIONS.values())
    for arch in ARCHES:
        platform = "win-" + arch
        item = report["native"][arch]
        host(item["host"], source, run)
        fields(item["host"], arch=arch)
        portable = inspect_portable(release / (package(arch) + ".zip"), platform, VERSION)
        portables[platform] = portable
        demand(portable == item["portable"], "Native portable differs from its test receipt")
        fields(item["runtime"], passed=True, platform=platform, native_execution=True)
        installed(platform, item["desktop"], item["installed"], portable, {})
        fields(item["desktop"]["windows_form_bindings"]["workspace"]["responsive_layout"], guided_pages=11)
        # A runner without the optional Evergreen Runtime can verify the package
        # and account pin. Its receipt must distinguish that from a live WebView.
        demand(item["desktop"]["windows_form_bindings"].get("notification_icon_callbacks") in ("verified", "taskbar_fallback"),
               f"Missing Windows background restoration evidence on {platform}")
        activity = item["desktop"]["windows_form_bindings"]["live_activity"]
        demand(type(activity.get("embedded_webview_probe")) is bool,
               f"Missing WebView2 runtime observation on {platform}")
        previous_checks = ("windows_form_bindings." + name for group in INSTALLED.values() for name in group.split())
        for check in (*previous_checks, *PATCH_CHECKS):
            value = item["desktop"]
            for key in check.split("."):
                value = value.get(key) if isinstance(value, dict) else None
            demand(value is True, f"Failed installed desktop check {platform} {check}")
        update = check_update(platform, item["update"])
        fields(update, launcher_sha256=portable["launcher_sha256"])
        interactive(item["interactive"], platform, portable)
        review_trial(item["transition"], platform, portable["archive_sha256"], routes, version=VERSION)
        fields(item, installer_sha256=sha256(release / (package(arch) + "-Setup.exe")))
    assembly = checked_windows_assembly(release / SETUP)
    demand(assembly["setup_sha256"] == sha256(release / ALIAS), "Universal installer alias differs")
    installers(report["installers"], assembly, portables, source, run)


def binaries():
    return {SETUP, ALIAS} | {package(arch) + ext for arch in ARCHES for ext in (".zip", "-Setup.exe")}


def receipt(report, release):
    repo = report["repository"]
    return (f"Product: Get It Taxed\nVersion: {VERSION}\nSource commit: {report['source']}\n"
            f"Build and acceptance workflow: https://github.com/{repo}/actions/runs/{report['run']}\n"
            f"Scope: {SCOPE}\nBinary hashes: SHA256SUMS.txt\n"
            f"Patch validation SHA256: {sha256(release / PATCH)}\n"
            f"Binary hash list SHA256: {sha256(release / 'SHA256SUMS.txt')}\n")


def verify(release, repository):
    report = read(release / PATCH)
    demand((release / "BUILD-RECEIPT.txt").read_text() == receipt(report, release),
           "Build receipt does not identify this exact patch and evidence")
    hashes = verify_receipt(release, repository, VERSION, report["source"])
    demand({name for name in hashes if not name.endswith((".gitml", ".gitmodel"))} == binaries(),
           "Unexpected release binaries")
    for name in binaries():
        demand(sha256(release / name) == hashes[name], "Staged bytes changed for " + name)
    validate(release, report, repository)


def stage(incoming, release, source, run, repository):
    report = dict(schema=1, version=VERSION, source=source, run=run, repository=repository, scope=SCOPE,
                  full_financial_assessment_rerun=False,
                  historical_assessment=f"https://github.com/{repository}/actions/runs/50048322291",
                  native={}, installers={})
    for arch in ARCHES:
        folder = incoming / ("Windows-validation-evidence-" + arch)
        for ext in (".zip", "-Setup.exe"):
            shutil.copyfile(incoming / ("GetItTaxed-Windows-" + arch) / (package(arch) + ext),
                            release / (package(arch) + ext))
        engine = verify_engine_population(release / (package(arch) + ".zip"), ROOT, source, VERSION, stamped=False)
        native_receipts(folder, "win-" + arch, VERSION,
                        expected_alia_source=installed_alia_source(ROOT, source, engine))
        for name in EVIDENCE:
            shutil.copyfile(folder / (name + ".json"), release / f"{name}-{arch}.json")
        managed = folder / "managed-runtime-validation.json"
        if managed.is_file():
            shutil.copyfile(managed, release / f"managed-runtime-validation-{arch}.json")
        desktop = folder / "installed-demo/desktop-integration.json"
        shutil.copyfile(desktop, release / f"desktop-learning-win-{arch}.json")
        shutil.copyfile(folder / "alia-installed.json", release / f"alia-installed-win-{arch}.json")
        probe = incoming / ("Interactive-update-evidence-" + arch)
        if (probe / "tested").is_dir():
            probe /= "tested"
        report["native"][arch] = {
            "host": read(folder / "build-host.json"), "desktop": read(desktop),
            "runtime": read(folder / "native-architecture.json"),
            "installed": read(folder / "installed-native-architecture.json"),
            "portable": read(folder / "portable-integrity.json"),
            "installer_sha256": sha256(release / (package(arch) + "-Setup.exe")),
            "update": read(folder / "update-validation.json"),
            "transition": read(incoming / ("Transition-validation-evidence-" + arch) / "candidate-transition.json"),
            "interactive": {"result": read(probe / f"interactive-{arch}.json"), "portable": read(probe / "portable.json")}}
    for name in (SETUP, "universal-build.json"):
        shutil.copyfile(incoming / "GetItTaxed-Universal" / name, release / name)
    shutil.copyfile(release / SETUP, release / ALIAS)
    for case in CASES:
        directory = incoming / ("Universal-installer-evidence-" + case)
        path = directory / f"universal-{case}.json"
        shutil.copyfile(path, release / path.name)
        report["installers"][case] = {"host": read(directory / "install-host.json"), "result": read(path)}
    catalogue = read(release / "ML-Catalogue.json")
    fields(catalogue, application_version=VERSION, source_commit=source, source_dirty=False)
    packs = {item["filename"]: item["sha256"] for item in catalogue["packs"]}
    demand(packs and len(packs) == len(catalogue["packs"]) and all(
        Path(name).name == name and name.endswith((".gitml", ".gitmodel")) for name in packs),
        "Unexpected or missing ML supplements")
    assets = {path.name: sha256(path) for path in release.glob("GetItTaxed-*") if path.is_file()}
    demand(set(assets) == binaries() | set(packs) and all(assets[name] == value for name, value in packs.items()),
           "Release assets do not match tested native and optional packages")
    (release / PATCH).write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n")
    (release / "SHA256SUMS.txt").write_text("".join(f"{value}  {name}\n" for name, value in sorted(assets.items())))
    (release / "BUILD-RECEIPT.txt").write_text(receipt(report, release))
    verify(release, repository)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for command in (stage, verify):
        sub = commands.add_parser(command.__name__)
        sub.set_defaults(action=command)
        sub.add_argument("--release", required=True, type=Path)
        sub.add_argument("--repository", required=True)
        if command is stage:
            sub.add_argument("--incoming", required=True, type=Path)
            sub.add_argument("--source", required=True)
            sub.add_argument("--run", required=True, type=int)
    args = vars(parser.parse_args())
    args.pop("action")(**args)
