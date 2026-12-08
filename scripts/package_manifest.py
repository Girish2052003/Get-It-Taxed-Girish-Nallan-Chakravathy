"""Create a deterministic file manifest. Signing is a separate private-publisher step."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("root")
parser.add_argument("--version", required=True)
args = parser.parse_args()
root = Path(args.root)
files = {}
for path in sorted((root / "app").rglob("*")):
    if path.is_file():
        with path.open("rb") as handle:
            files[path.relative_to(root).as_posix()] = hashlib.file_digest(handle, "sha256").hexdigest()
manifest = {"version": args.version, "platform": "win-x64", "min_engine_version": "0.1.0", "created_at": datetime.now(timezone.utc).isoformat(),
            "release_notes": "Get It Taxed corrective release: source population reconciliation, independent requirement inventory, grouped output, calendar and formula support, bounded publication repair and signed online updates. See the acceptance evidence for validated scope.", "files": files}
(root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
print(f"Manifest contains {len(files)} hashed application files.")
