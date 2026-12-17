"""Create a deterministic file manifest. Signing is a separate private-publisher step."""
import argparse
import hashlib
import json
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed.architecture import CANDIDATE_PLATFORMS, SUPPORTED_PLATFORMS, validate_payload_platform
from getittaxed.updates import executable_files, required_release_files
from published_release_history import minimum_client

parser = argparse.ArgumentParser()
parser.add_argument("root")
parser.add_argument("--version", required=True)
parser.add_argument("--platform", choices=sorted(SUPPORTED_PLATFORMS | CANDIDATE_PLATFORMS), default="win-x64")
parser.add_argument("--preparation-only", action="store_true")
args = parser.parse_args()
if args.preparation_only != (args.platform in CANDIDATE_PLATFORMS):
    parser.error("Candidate platform manifests require the explicit preparation-only flag.")
root = Path(args.root)
marker = root / "app/engine/getittaxed/release-platform.txt"
if not marker.is_file() or marker.read_text(encoding="ascii").strip() != args.platform:
    raise ValueError("The package must carry a matching release-platform marker before signing.")
files = {}
executables = []
for path in sorted((root / "app").rglob("*")):
    if path.is_symlink() or not (path.is_file() or path.is_dir()):
        raise ValueError("Application packages contain only regular files and directories.")
    if path.is_file():
        name = path.relative_to(root).as_posix()
        with path.open("rb") as handle:
            files[name] = hashlib.file_digest(handle, "sha256").hexdigest()
        if not args.platform.startswith("win-"):
            mode = stat.S_IMODE(path.stat().st_mode)
            if mode not in (0o644, 0o755):
                raise ValueError("Normalize POSIX application permissions to 0644/0755 before creating the manifest.")
            if mode == 0o755:
                executables.append(name)
if not required_release_files(args.platform, allow_preparation=args.preparation_only) <= files.keys():
    raise ValueError("The application is missing required private runtime or desktop files.")
validate_payload_platform(args.platform, lambda name: (root / "app" / name).open("rb"), True, allow_preparation=args.preparation_only)
minimum_engine = minimum_client(args.version, args.platform)
manifest = {"version": args.version, "platform": args.platform, "min_engine_version": minimum_engine, "created_at": datetime.now(timezone.utc).isoformat(),
            "release_notes": f"Get It Taxed {args.version}. See the bundled docs/RELEASE-NOTES.md and docs/RELEASE-VALIDATION.md for changes, measured acceptance and remaining limitations.", "files": files}
if not args.platform.startswith("win-"):
    manifest["executable_files"] = executables
    executable_files(manifest, allow_preparation=args.preparation_only)
(root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
print(f"Manifest contains {len(files)} hashed application files.")
