"""Exercise the published online feed through the selected published Windows client."""

import argparse
import hashlib
import json
import os
import subprocess
import zipfile
from pathlib import Path


from published_release_history import PUBLISHED_PORTABLES, require_newer_release


def sha256_file(path):
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_portable", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("feed")
    parser.add_argument("expected_version")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--from-version", choices=sorted(PUBLISHED_PORTABLES), default="0.1.0")
    args = parser.parse_args()
    require_newer_release(args.expected_version, [args.from_version])
    old_hash = PUBLISHED_PORTABLES[args.from_version]
    if os.name != "nt":
        raise RuntimeError("The online delivery gate requires native Windows.")
    if sha256_file(args.old_portable) != old_hash:
        raise RuntimeError("The original published portable bytes changed.")
    root = args.workspace.resolve()
    root.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(args.old_portable) as package:
        for name in package.namelist():
            if not (root / name).resolve().is_relative_to(root):
                raise RuntimeError("The original archive has an unsafe member.")
        package.extractall(root)
    program = '''import json,sys
from pathlib import Path
from getittaxed import __version__
from getittaxed.updates import UpdateManager,sha256_file
assert __version__ == sys.argv[4]
settings={'network_mode':'online','allow_remote_ai':False,'updates':{'manifest_url':sys.argv[2]}}
manager=UpdateManager(sys.argv[1],settings)
feed=manager.check()
assert feed['available'] and feed['verified'] and feed['version']==sys.argv[3]
download=manager.download()
digest=sha256_file(download['package_path'])
assert digest==feed['sha256'] and download['version']==sys.argv[3]
print(json.dumps({'passed':True,'client_version':__version__,'release_version':feed['version'],
 'feed_url':sys.argv[2],'download_url':feed['download_url'],'sha256':digest,
 'download_bytes':Path(download['package_path']).stat().st_size,
 'checks':['Original published Windows client authenticated the live public feed',
 'Client followed the real public HTTPS download and independently checked its signed hash',
 'Client authenticated the package manifest and every application file before accepting the download']}))'''
    completed = subprocess.run(
        [str(root / "app/engine/python.exe"), "-B", "-c", program,
         str(root / "online-data"), args.feed, args.expected_version, args.from_version],
        capture_output=True, text=True, timeout=300,
    )
    if completed.returncode:
        raise RuntimeError("The original update client failed: " + completed.stderr[-4000:])
    result = json.loads(completed.stdout.strip().splitlines()[-1])
    if not result.get("passed"):
        raise RuntimeError("The original client did not verify online delivery.")
    result["old_portable_sha256"] = old_hash
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
