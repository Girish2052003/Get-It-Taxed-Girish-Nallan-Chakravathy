"""Select native CI evidence targets without shrinking automatic release gates.

A manual or explicitly named development Windows/Linux run has the same
installed-application checks as the complete run. It cannot authorize publication
or change the signed platform set.
Only stdlib is used so selection runs before engine/runtime dependencies install.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def select_build_targets(event: str, scope: str = "all", ref: str = "") -> dict:
    if event not in {"push", "pull_request", "workflow_dispatch"}:
        raise ValueError("Unknown build event.")
    if scope not in {"all", "windows-linux"}:
        raise ValueError("Unknown platform scope.")
    priority_development = event == "push" and ref.startswith("refs/heads/build/windows-linux/")
    if scope != "all" and event != "workflow_dispatch" and not priority_development:
        raise ValueError("A reduced target set requires a manual evidence run or an explicit build/windows-linux/ development branch.")

    systems = [("linux", "Linux", {"x64": "ubuntu-24.04", "arm64": "ubuntu-24.04-arm"},
                [("deb", "deb"), ("tar", "tar.gz")], "ubuntu-24.04")]
    if scope == "all":
        systems.append(("osx", "macOS", {"x64": "macos-15-intel", "arm64": "macos-15"},
                        [("pkg", "pkg")], "macos-15"))
    native, assemblies, installers = [], [], []
    for system, label, runners, forms, assembly_runner in systems:
        assemblies.append({"os": system, "label": label, "runner": assembly_runner})
        for architecture, runner in runners.items():
            platform = system + "-" + architecture
            native.append({"platform": platform, "runner": runner, "architecture": architecture})
            for case_suffix, form in forms:
                installers.append({"case": platform + "-" + case_suffix, "os": system,
                                   "platform": platform, "label": label, "form": form, "runner": runner})
    return {"posix": {"include": native}, "universal_posix_build": {"include": assemblies},
            "universal_posix_install": {"include": installers},
            "publication_allowed": scope == "all" and event == "push"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", required=True, choices=("push", "pull_request", "workflow_dispatch"))
    parser.add_argument("--scope", default="all", choices=("all", "windows-linux"))
    parser.add_argument("--ref", default="", help="Actual GitHub event ref; only designated development pushes may reduce targets")
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    try:
        result = select_build_targets(args.event, args.scope, args.ref)
    except ValueError as exc:
        parser.error(str(exc))
    if args.github_output is not None:
        with args.github_output.open("a", encoding="utf-8") as output:
            for name, value in result.items():
                output.write(name + "=" + json.dumps(value, separators=(",", ":")) + "\n")
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
