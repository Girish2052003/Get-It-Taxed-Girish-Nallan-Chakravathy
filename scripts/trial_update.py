"""Rehearse a signed patch upgrade on a disposable Windows Actions runner.

Run at the repository root with its usual Windows verification dependencies.

    python -B scripts/trial_update.py portable.zip trial.gitu feed.json evidence.json --platform win-x64 --base 0.9.1 --target 0.9.2
    python -B scripts/trial_update.py arm.zip arm.gitu arm.json arm-result.json --platform win-arm64 --base 0.9.2 --target 0.9.3

Supply an individual signed envelope or the full platform feed. Only the installed
engine's HTTP transport is simulated. The subsequent launcher and WPF run normally.
The trial does not publish an update or establish public download availability.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def stage(root, package, feed, platform, base, target):
    # This process runs only under the freshly extracted private interpreter.
    import httpx
    import getittaxed
    from getittaxed.automatic_updates import PublisherChannel
    from getittaxed.update_trust import STABLE_UPDATE_FEED

    engine = root / "app/engine"
    require((engine / "python.exe").samefile(sys.executable)
            and (engine / "getittaxed/__init__.py").samefile(getittaxed.__file__)
            and getittaxed.__version__ == base, "Wrong private interpreter or initial engine")
    wire = feed.read_bytes()
    catalogue = json.loads(wire)
    wrapped = "releases" not in catalogue
    if wrapped:
        # Keep the entire signed envelope intact, including its original formatting.
        wire = b'{"releases":{"' + platform.encode("ascii") + b'":' + wire + b'}}'
    envelope = json.loads(wire)["releases"][platform]
    release = envelope["release"]
    require(release["version"] == target and release["platform"] == platform,
            "The supplied envelope must target the requested trial and architecture")

    def chunks():
        with package.open("rb") as source:
            while chunk := source.read(256 * 1024):
                yield chunk

    requests = []

    def respond(request):
        require(request.method == "GET" and "range" not in request.headers, "Unexpected request")
        if str(request.url) == STABLE_UPDATE_FEED:
            requests.append("feed")
            return httpx.Response(200, content=wire, headers={"Content-Type": "application/json"})
        if str(request.url) == release["download_url"]:
            requests.append("package")
            return httpx.Response(200, content=chunks(),
                                  headers={"Content-Length": str(package.stat().st_size)})
        raise RuntimeError("The installed updater requested a different URL")

    # Preserve the built-in release key, channel URL, root discovery, platform,
    # retry policy, signature verification, staging and activation journal.
    channel = PublisherChannel(root.parent / "data")
    require(channel._root().samefile(root), "Engine resolved a different installation")
    client = channel._client
    channel._client = lambda **kw: client(transport=httpx.MockTransport(respond), **kw)
    events = []
    channel.progress = events.append
    discovered = channel.discover()
    require(discovered["available"] and not discovered["recovery_hold"]
            and discovered["version"] == target and discovered["platform"] == platform,
            "Automatic discovery did not offer the trial")
    fetched = channel.fetch()
    require(fetched["ready"] and fetched["version"] == target and fetched["platform"] == platform,
            "The updater did not accept the signed package")
    verified, cache = channel.pending
    require(verified["verified"] and digest(Path(cache)) == release["sha256"] == digest(package),
            "Cached package differs from the signed delivery bytes")
    result = channel.stage_pending()
    require(result["restart_required"] and result["version"] == target
            and (root / "GetItTaxed.Launcher.exe").samefile(result["activation_executable"]),
            "Wrong activation handoff")
    require(requests == ["feed", "feed", "package"], "Expected fresh discovery, fetch and download")
    journal = read(root / "update-transaction.json")
    require(journal["state"] == "prepared" and journal["operation"] == "install"
            and journal["platform"] == platform
            and sorted(journal["wait_pids"]) == sorted([os.getpid(), os.getppid()]),
            "Unexpected transaction or non-disposable activation owner")
    require(all(event["event"] == "updates.progress" for event in events), "Unexpected event")
    phases = list(dict.fromkeys(event["data"]["stage"] for event in events))
    levels = [event["data"]["percent"] for event in events]
    require(phases == ["check", "download", "verify", "ready", "inspect", "stage", "backup", "activate"]
            and levels == sorted(levels) and levels[0] == 0 and levels[-1] == 90
            and any(2 < level < 52 for level in levels), "Missing or regressing update progress")
    evidence = {"engine_version": getittaxed.__version__, "platform": platform,
                "feed_url": STABLE_UPDATE_FEED, "transport": "httpx.MockTransport",
                "requests": requests, "envelope_wrapped": wrapped, "feed_sha256": digest(feed),
                "package_sha256": verified["sha256"], "signed_release_verified": True,
                "package_verified": True, "discovered": discovered, "fetched": fetched,
                "staged_version": result["version"], "progress_events": events}
    (root.parent / "staged.json").write_text(json.dumps(evidence), encoding="utf-8")
    print("Private engine staged", target, "with", len(events), "events", phases, flush=True)


def verify(args):
    base, target = args.base, args.target
    sys.path.insert(0, str(Path.cwd() / "scripts"))
    from verify_installer_architecture import prepare_portable
    from verify_interactive_windows_update import observe
    from getittaxed import __version__
    from published_release_history import PUBLISHED_CLIENTS
    from release_trust import acceptance_version, upgrade_matrix

    portable, package, feed = [p.resolve(strict=True) for p in (args.portable, args.package, args.feed)]
    require(args.evidence.resolve() not in (portable, package, feed), "Evidence cannot replace an input")
    if base == __version__:
        require(target == acceptance_version(base), "The successor must be acceptance-only")
    else:
        require(target == __version__ and any(
            (case["from_version"], case["platform"]) == (base, args.platform)
            for case in upgrade_matrix(target)["include"]), "Unexpected published update path")
        require(digest(portable) == PUBLISHED_CLIENTS[base][args.platform]["sha256"],
                "Visible update requires the exact published client")
    with tempfile.TemporaryDirectory(prefix="gt-") as directory:
        work = Path(directory).resolve()
        root, home = work / "p", work / "h"
        home.mkdir()
        (work / "data").mkdir()
        env = dict(os.environ, USERPROFILE=str(home), LOCALAPPDATA=str(home), APPDATA=str(home))
        for key in ("PYTHONSTARTUP", "PYTHONHOME", "PYTHONPATH", "GETITTAXED_UPDATE_RESULT",
                    "GETITTAXED_UPDATE_READY", "GETITTAXED_UPDATE_TARGET"):
            env.pop(key, None)
        prepared = prepare_portable(portable, root, args.platform, base)
        python = root / "app/engine/python.exe"
        # The updater journals its own PID and its parent's. Both short-lived
        # processes must exit before the unmodified launcher waits for them.
        relay = ("import subprocess,sys;"
                 "sys.exit(subprocess.run(sys.argv[1:],timeout=900).returncode)")
        subprocess.run([sys.executable, "-I", "-B", "-c", relay, python, "-B", "-X", "utf8",
                        Path(__file__).resolve(), "--stage", root, package, feed, args.platform, base, target],
                       check=True, env=env, cwd=root, timeout=960)
        staged = read(work / "staged.json")
        with zipfile.ZipFile(package) as archive:
            signed = json.loads(archive.read("manifest.json"))
        require(signed == read(root / ".update-staging/app/installed-release.json"),
                "Staged receipt differs from the signed package")
        log = root / "update-recovery.log"
        try:
            levels = observe(root, env)
        finally:
            if log.is_file():
                print(log.read_text(encoding="utf-8-sig")[-1200:], flush=True)
        record = log.read_text(encoding="utf-8-sig")
        require("Restarted desktop confirmed settings and engine for version " + target in record
                and "Update committed after desktop/private-engine health verification. Version " + target in record
                and not (root / "update-transaction.json").exists(), "Desktop confirmation or commit missing")
        require(digest(root / "GetItTaxed.Launcher.exe") == prepared["launcher_sha256"],
                "The stable launcher changed during the trial")
        receipt = read(root / "app/installed-release.json")
        rollback = read(root / "rollback/installed-release.json")
        require(receipt == signed and receipt["version"] == target and receipt["platform"] == args.platform
                and rollback["version"] == base and rollback["platform"] == args.platform
                and rollback["files"] == read(root / "manifest.json")["files"], "Wrong release or recovery copy")
        for folder, manifest in (("app", receipt), ("rollback", rollback)):
            for name, expected in manifest["files"].items():
                require(digest(root / folder / Path(name).relative_to("app")) == expected,
                        f"Unexpected bytes in {folder} for {name}")
        version = subprocess.check_output([python, "-B", "-c", "import getittaxed; print(getittaxed.__version__)"],
                                          env=env, cwd=root, timeout=30, text=True).strip()
        require(version == target, "The committed private engine reports the wrong version")
        report = {"passed": True, "platform": args.platform, "from_version": base, "to_version": version,
                  "trial_only": True, "published_upgrade": False, "live_delivery_tested": False,
                  "portable": prepared, "publisher_channel": staged, "visible_progress": levels,
                  "desktop_ready": True, "committed": True, "normal_desktop_close": True,
                  "installed_files_verified": len(receipt["files"]),
                  "rollback_files_verified": len(rollback["files"]), "stable_launcher_unchanged": True}
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Passed signed trial", args.platform, base, "->", target, args.evidence)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--stage"]:
        require(os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true", "Windows CI only")
        stage(*map(Path, sys.argv[2:5]), sys.argv[5], sys.argv[6], sys.argv[7])
    else:
        parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        for name in ("portable", "package", "feed", "evidence"):
            parser.add_argument(name, type=Path)
        parser.add_argument("--base", required=True)
        parser.add_argument("--target", required=True)
        parser.add_argument("--platform", required=True, choices=["win-x64", "win-arm64"])
        arguments = parser.parse_args()
        require(os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true", "Windows CI only")
        verify(arguments)
