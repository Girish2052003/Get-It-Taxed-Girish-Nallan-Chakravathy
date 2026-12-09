"""Create a deterministic file manifest. Signing is a separate private-publisher step."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("root")
parser.add_argument("--version", required=True)
parser.add_argument("--platform", choices=("win-x64", "win-arm64"), default="win-x64")
args = parser.parse_args()
root = Path(args.root)
marker = root / "app/engine/getittaxed/release-platform.txt"
if not marker.is_file() or marker.read_text(encoding="ascii").strip() != args.platform:
    raise ValueError("The package must carry an immutable matching release-platform marker before signing.")
files = {}
for path in sorted((root / "app").rglob("*")):
    if path.is_file():
        with path.open("rb") as handle:
            files[path.relative_to(root).as_posix()] = hashlib.file_digest(handle, "sha256").hexdigest()
manifest = {"version": args.version, "platform": args.platform, "min_engine_version": "0.3.0" if args.platform == "win-arm64" else "0.1.0", "created_at": datetime.now(timezone.utc).isoformat(),
            "release_notes": f"Get It Taxed {args.version}. See the bundled docs/RELEASE-NOTES.md and docs/RELEASE-VALIDATION.md for changes, measured acceptance and remaining limitations.", "files": files}
(root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
print(f"Manifest contains {len(files)} hashed application files.")
