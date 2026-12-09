"""Exercise the published online feed through an exact recorded native client."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path


from published_release_history import PUBLISHED_CLIENTS, PUBLISHED_PORTABLES, require_newer_release
from verify_native_distribution import execution_mode, private_interpreter, require_host_family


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
    parser.add_argument("--platform", default="win-x64")
    args = parser.parse_args()
    require_newer_release(args.expected_version, [args.from_version])
    portable = PUBLISHED_CLIENTS.get(args.from_version, {}).get(args.platform)
    if portable is None:
        raise ValueError("The specified native client has no actual recorded published portable.")
    old_hash = portable["sha256"]
    require_host_family(args.platform)
    if args.platform.startswith("win-"):
        from windows_runtime import native_process, require_execution
        require_execution(native_process(), args.platform.removeprefix("win-"))
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
        from getittaxed.architecture import architecture_info
        execution_mode(architecture_info(), args.platform)
    if sha256_file(args.old_portable) != old_hash:
        raise RuntimeError("The original published portable bytes changed.")
    root = args.workspace.resolve()
    if args.from_version not in {"0.1.0", "0.2.0"}:
        if args.platform.startswith("win-"):
            from verify_installer_architecture import prepare_portable
        else:
            from posix_portable import prepare_portable
        prepare_portable(args.old_portable, root, args.platform, args.from_version)
    else:
        root.mkdir(parents=True, exist_ok=False)
        with zipfile.ZipFile(args.old_portable) as package:
            for name in package.namelist():
                if not (root / name).resolve().is_relative_to(root):
                    raise RuntimeError("The original archive has an unsafe member.")
            package.extractall(root)
    program = '''import json,sys
from pathlib import Path
from getittaxed import __version__
import getittaxed.updates as updates
from getittaxed.updates import UpdateManager,sha256_file
assert __version__ == sys.argv[4]
assert Path(updates.__file__).resolve().is_relative_to(Path(sys.argv[6]).resolve())
runtime=None
if __version__ not in ('0.1.0','0.2.0'):
 from getittaxed.architecture import architecture_info,installed_platform
 runtime=architecture_info()
 assert installed_platform()==sys.argv[5]
 assert runtime['native_platform']==sys.argv[5] and runtime['process_platform']==sys.argv[5] and runtime['emulated'] is False
settings={'network_mode':'online','allow_remote_ai':False,'updates':{'manifest_url':sys.argv[2]}}
manager=UpdateManager(sys.argv[1],settings)
feed=manager.check()
assert feed['available'] and feed['verified'] and feed['version']==sys.argv[3]
if runtime is not None: assert feed['platform']==sys.argv[5]
download=manager.download()
digest=sha256_file(download['package_path'])
assert digest==feed['sha256'] and download['version']==sys.argv[3]
print(json.dumps({'passed':True,'client_version':__version__,'release_version':feed['version'],
 'platform':sys.argv[5],'runtime_architecture':runtime,'private_engine_origin_verified':True,
 'feed_url':sys.argv[2],'download_url':feed['download_url'],'sha256':digest,
 'download_bytes':Path(download['package_path']).stat().st_size,
 'checks':['Original published native client authenticated the live public feed',
 'Client followed the real public HTTPS download and independently checked its signed hash',
 'Client authenticated the package manifest and every application file before accepting the download']}))'''
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
        environment.pop(key, None)
    completed = subprocess.run(
        [str(private_interpreter(root, args.platform)), *([] if args.platform.startswith("win-") else ["-I"]), "-B", "-c", program,
         str(root / "online-data"), args.feed, args.expected_version, args.from_version, args.platform,
         str(root / "app/engine/getittaxed")],
        capture_output=True, text=True, timeout=600, env=environment,
    )
    if completed.returncode:
        raise RuntimeError("The original update client failed: " + completed.stderr[-4000:])
    result = json.loads(completed.stdout.strip().splitlines()[-1])
    if (result.get("passed") is not True or result.get("client_version") != args.from_version
            or result.get("release_version") != args.expected_version or result.get("platform") != args.platform
            or result.get("private_engine_origin_verified") is not True):
        raise RuntimeError("The original client did not verify online delivery.")
    if args.from_version not in {"0.1.0", "0.2.0"}:
        execution_mode(result.get("runtime_architecture", {}), args.platform)
    result["old_portable_sha256"] = old_hash
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
