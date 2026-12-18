"""Validate universal payload assembly and actual installed Windows architectures.

Native acceptance runs the installed binaries, including the WPF audit and the
independent workbook oracle. Portable preparation only checks bytes/PE identity;
it never claims that executing an architecture was tested on this build host.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import windows_runtime
from plugin_assets import plugin_population
from published_release_history import version_components, windows64_only
from getittaxed.paths import normalize_system_path

PLATFORMS = ("win-x64", "win-arm64", "win-x86")
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_PORTABLE_BYTES = 8 * 1024 * 1024 * 1024
ROOT_FILES = {"manifest.json", "GetItTaxed.Launcher.exe"}
REQUIRED_FILES = {
    "app/GetItTaxed.Desktop.exe", "app/GetItTaxed.Desktop.dll",
    "app/GetItTaxed.Desktop.runtimeconfig.json", "app/engine/python.exe",
    "app/engine/python312.dll", "app/engine/python312.zip", "app/engine/python312._pth",
    "app/engine/getittaxed/__init__.py", "app/engine/getittaxed/__main__.py",
    "app/engine/getittaxed/service.py", "app/engine/getittaxed/release-platform.txt",
}


def webview_files(platform):
    return {"app/Microsoft.Web.WebView2.Wpf.dll", "app/Microsoft.Web.WebView2.Core.dll",
            "app/licenses/WebView2-LICENSE.txt", "app/licenses/WebView2-NOTICE.txt",
            "app/WebView2Loader.dll", f"app/runtimes/{platform}/native/WebView2Loader.dll"}


def check_webview(files, platform, version):
    if version_components(version) < (0, 9, 2):
        return
    expected = webview_files(platform)
    loaders = {name for name in files if name.casefold().endswith("/webview2loader.dll")}
    if (not expected <= files.keys() or loaders != {name for name in expected if name.endswith("/WebView2Loader.dll")}
            or files["app/WebView2Loader.dll"] != files[f"app/runtimes/{platform}/native/WebView2Loader.dll"]):
        raise ValueError("Incomplete WebView2 package or mismatched native loaders")


def sha256_file(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_member(name):
    if (not isinstance(name, str) or not name or any(ord(char) < 32 for char in name)
            or any(char in name for char in '\\:<>"|?*')):
        raise ValueError("Unsafe portable archive path")
    parts = PurePosixPath(name).parts
    if (name != PurePosixPath(name).as_posix() or name.startswith("/") or not parts
            or any(part in {".", ".."} for part in name.split("/"))):
        raise ValueError("Unsafe portable archive path")
    reserved = {"CON", "PRN", "AUX", "NUL", *("COM" + str(n) for n in range(1, 10)), *("LPT" + str(n) for n in range(1, 10))}
    if any(not part or part.endswith((".", " ")) or part.split(".")[0].upper() in reserved for part in parts):
        raise ValueError("Unsupported Windows archive filename")
    if name not in ROOT_FILES and (len(parts) < 2 or parts[0] != "app"):
        raise ValueError("Portable archives contain only the launcher, manifest, and application subtree")
    return parts


def validate_portable(archive, expected_platform, version):
    """Validate names, declared population, every file hash, and release identity."""
    if expected_platform not in PLATFORMS or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("A concrete supported platform and three-part version are required")
    if expected_platform == "win-x86" and windows64_only(version):
        raise ValueError("New Windows releases cannot include x86 portables")
    entries, seen, size = {}, set(), 0
    for info in archive.infolist():
        name = info.filename.rstrip("/") if info.is_dir() else info.filename
        if name == "app" and info.is_dir():
            parts = ("app",)
        else:
            parts = safe_member(name)
        key = "/".join(parts).casefold()
        if key in seen:
            raise ValueError("Portable archive contains duplicate or case-colliding paths")
        seen.add(key)
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode) or info.flag_bits & 1:
            raise ValueError("Portable archives cannot contain links or encrypted entries")
        if info.is_dir():
            continue
        size += info.file_size
        if size > MAX_PORTABLE_BYTES:
            raise ValueError("Portable exceeds the explicit 8 GiB packaging resource budget")
        entries[name] = info
    if not ROOT_FILES <= entries.keys():
        raise ValueError("Portable is missing its launcher or manifest")
    if entries["manifest.json"].file_size > MAX_MANIFEST_BYTES:
        raise ValueError("Portable manifest exceeds the explicit 16 MiB metadata budget")
    manifest = json.loads(archive.read(entries["manifest.json"]))
    if not isinstance(manifest, dict) or manifest.get("version") != version or manifest.get("platform") != expected_platform:
        raise ValueError("Portable version or platform differs from the requested release")
    files = manifest.get("files")
    if not isinstance(files, dict) or not REQUIRED_FILES <= files.keys():
        raise ValueError("Portable manifest lacks required desktop/private-engine components")
    if set(entries) != set(files) | ROOT_FILES:
        raise ValueError("Portable files differ from the complete manifest population")
    plugin_population(files, version, prefix="app/")
    check_webview(files, expected_platform, version)
    for name, digest in files.items():
        if not isinstance(name, str) or not name.startswith("app/"):
            raise ValueError("Manifest files must belong to the application subtree")
        safe_member(name)
        if name == "app/installed-release.json" or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid portable manifest file or digest")
        with archive.open(entries[name]) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Portable application bytes differ from their manifest")
    marker = archive.read(entries["app/engine/getittaxed/release-platform.txt"]).decode("ascii").strip()
    if marker != expected_platform:
        raise ValueError("Portable platform marker differs from its manifest")
    identity = archive.read(entries["app/engine/getittaxed/__init__.py"]).decode("utf-8-sig")
    match = re.search(r'__version__\s*=\s*["\'](\d+\.\d+\.\d+)["\']', identity)
    if match is None or match.group(1) != version:
        raise ValueError("Portable engine version differs from its release identity")
    return manifest, entries


def no_link_ancestors(path):
    for parent in (path, *path.parents):
        if parent.is_symlink() or (parent.exists() and getattr(parent.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("Packaging paths cannot pass through filesystem links")


def inspect_portable(archive_path, expected_platform, version):
    """Apply the exact consumer contract before a native producer publishes ZIPs."""
    with Path(archive_path).open("rb") as source:
        with zipfile.ZipFile(source) as archive:
            manifest, entries = validate_portable(archive, expected_platform, version)
            manifest_hash = hashlib.sha256(archive.read(entries["manifest.json"])).hexdigest()
            with archive.open(entries["GetItTaxed.Launcher.exe"]) as launcher:
                launcher_hash = hashlib.file_digest(launcher, "sha256").hexdigest()
        source.seek(0)
        archive_hash = hashlib.file_digest(source, "sha256").hexdigest()
    return {"platform": expected_platform, "version": version, "archive_sha256": archive_hash,
            "manifest_sha256": manifest_hash, "launcher_sha256": launcher_hash, "application_files": len(manifest["files"]),
            "exact_archive_population_verified": True, "application_hashes_verified": True,
            "native_execution_tested_by_inspection": False}


def prepare_portable(archive_path, destination, expected_platform, version):
    archive_path, destination = Path(archive_path), normalize_system_path(destination)
    no_link_ancestors(destination)
    if destination.exists():
        raise ValueError("Portable preparation requires a new destination directory")
    # Validate the archive before creating any extraction tree. The freshly
    # created tree is ours to remove if extraction or binary checks then fail.
    with zipfile.ZipFile(archive_path) as archive:
        manifest, entries = validate_portable(archive, expected_platform, version)
        destination.mkdir(parents=True)
        try:
            for name, info in entries.items():
                target = destination.joinpath(*safe_member(name))
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
            binaries = windows_runtime.verify_binary_population(destination, expected_platform.removeprefix("win-"))
        except BaseException:
            shutil.rmtree(destination)
            raise
    return {"platform": expected_platform, "version": version,
            "archive_sha256": sha256_file(archive_path),
            "manifest_sha256": sha256_file(destination / "manifest.json"),
            "launcher_sha256": sha256_file(destination / "GetItTaxed.Launcher.exe"),
            "application_files": len(manifest["files"]), "inspected_binaries": len(binaries),
            "native_execution_tested_by_preparation": False}


def installed_population(root, expected_platform):
    manifest = json.loads((root / "package-manifest.json").read_text(encoding="utf-8"))
    if manifest.get("platform") != expected_platform:
        raise AssertionError("Installer copied a different platform manifest")
    files = manifest["files"]
    if not REQUIRED_FILES <= files.keys():
        raise AssertionError("Installed manifest is incomplete")
    plugin_population(files, manifest["version"], prefix="app/")
    check_webview(files, expected_platform, manifest["version"])
    actual = {"app/" + path.relative_to(root / "app").as_posix()
              for path in (root / "app").rglob("*") if path.is_file()}
    if actual != set(files):
        raise AssertionError("Installed application contains stale, missing, or unlisted files")
    for name, digest in files.items():
        if sha256_file(root.joinpath(*safe_member(name))) != digest:
            raise AssertionError("Installed bytes differ from the selected portable")
    marker = (root / "app/engine/getittaxed/release-platform.txt").read_text(encoding="ascii").strip()
    if marker != expected_platform:
        raise AssertionError("Installed private-engine platform marker is incorrect")
    return manifest


def run_checked(arguments, *, timeout=180, cwd=None):
    result = subprocess.run([str(arg) for arg in arguments], capture_output=True, text=True,
                            timeout=timeout, cwd=cwd, check=False)
    if result.returncode:
        raise AssertionError(f"Validation command failed ({result.returncode}): {result.stdout[-3000:]} {result.stderr[-3000:]}")
    return result


def migration_engine_script(root, script, data_directory, *arguments):
    """Use the currently installed private engine, never the CI host's modules."""
    result = run_checked([root / "app/engine/python.exe", "-B", "-c", script,
                          data_directory, *arguments], timeout=180, cwd=root)
    return json.loads(result.stdout.strip().splitlines()[-1])


MIGRATION_SEED = r'''import json,os,sys
from getittaxed.audit_memory import MemoryStore
from getittaxed.config import SettingsStore
if os.name != 'nt':
    raise RuntimeError('Migration credentials must use real Windows DPAPI.')
store=SettingsStore(sys.argv[1]); settings=store.get()
settings['profiles']=[{'id':'architecture-migration','protocol':'openai_chat',
 'model':'synthetic-migration-fixture','base_url':'http://127.0.0.1:19000',
 'api_key':'synthetic-architecture-migration-token','max_output_tokens':4096,
 'timeout_seconds':73,'temperature':0.2}]
settings['roles']={role:'architecture-migration' for role in ('planner','verifier','repair')}
settings['max_workers']=2
settings['worker_selection']='manual'
settings['network_mode']='offline'
settings['allow_remote_ai']=False
store.save(settings)
memory=MemoryStore(sys.argv[1])
entry=memory.add_mapping(company='Synthetic Architecture Migration Company',
 mapping_kind='field',logical='Quantity',physical='Units')
assert entry['trust']=='user_approved'
print(json.dumps({'memory_id':entry['id']}))
'''


MIGRATION_INSPECT = r'''import hashlib,json,os,sqlite3,sys
from pathlib import Path
from getittaxed.architecture import architecture_info
from getittaxed.audit_memory import MemoryStore
from getittaxed.config import SettingsStore
from getittaxed.catalog_proof import verify_catalog
from getittaxed.sources import iter_records
if os.name != 'nt':
    raise RuntimeError('Migration inspection requires real Windows execution.')
root=Path(sys.argv[1]); store=SettingsStore(root); settings=store.get()
secret='synthetic-architecture-migration-token'
assert store.credentials.get('architecture-migration')==secret
encrypted=(root/'credentials.dpapi').read_bytes()
assert encrypted and secret.encode() not in encrypted
assert secret.encode() not in (root/'settings.json').read_bytes()
with sqlite3.connect(root/'audit.db') as db:
    tasks=db.execute('SELECT run,branch,logical,attempts,state FROM audit_tasks ORDER BY run,branch,logical').fetchall()
assert tasks and any(row[4]=='verified' for row in tasks)
memory=MemoryStore(root); entry=memory.get(sys.argv[2])
assert entry['trust']=='user_approved' and entry['state']=='active'
labels=[{'mapping_kind':'field','logical':'Quantity','physical':'Units','schema_headers':[]}]
assert entry['payload']['labels']==labels
template={'sha256':'a'*64,'sheets':[]}
inventory={'sha256':'b'*64,'tables':[{'columns':['Units']}]}
hints=memory.retrieve(template,inventory,{'company':'Synthetic Architecture Migration Company'})['hints']
selected=[hint for hint in hints if hint['id']==sys.argv[2]]
assert len(selected)==1 and selected[0]['labels']==labels
assert not memory.retrieve(template,inventory,{'company':'Unrelated Synthetic Company'})['hints']
def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
source_rows=[]; backends=set()
for path in sorted(root.rglob('source-inventory.json')):
    inventory=json.loads(path.read_text(encoding='utf-8')); verify_catalog(inventory)
    for table in sorted(inventory['tables'],key=lambda item:item['id']):
        backends.add(table.get('index_backend','legacy_duckdb'))
        rows=list(iter_records(inventory,table['id'])); assert len(rows)==table['row_count']
        source_rows.extend({'table':table['id'],'record':row} for row in rows)
assert source_rows
print(json.dumps({'architecture':architecture_info(),'state':{
 'settings_sha256':digest(settings),'credential_decrypted':True,
 'encrypted_credential_sha256':hashlib.sha256(encrypted).hexdigest(),
 'audit_tasks_sha256':digest(tasks),'audit_task_count':len(tasks),
 'source_population_sha256':digest(source_rows),'source_record_count':len(source_rows),'source_backends':sorted(backends),
 'memory_entry_sha256':digest(entry),'approved_memory_hint_sha256':digest(selected[0]),
 'approved_memory_retrieved':True,'company_isolation_retained':True}}))
'''


LEGACY_MIGRATION_SEED = r'''import hashlib,json,sys
from pathlib import Path
import duckdb
path=Path(sys.argv[1])/'retained-legacy-index.duckdb'
if path.exists(): raise ValueError('Legacy migration fixture must use a new file')
with duckdb.connect(str(path)) as db:
    db.execute('CREATE TABLE records(table_no INTEGER,row_no BIGINT,payload VARCHAR,location VARCHAR)')
    db.execute('CREATE TABLE structural AS SELECT * FROM records WHERE FALSE')
    db.execute('CREATE TABLE catalog(table_no INTEGER,details VARCHAR)')
    db.execute('INSERT INTO catalog VALUES(0,?)',[json.dumps({'sheet':'Synthetic legacy rows','columns':['Amount'],'metadata':{},'row_count':1})])
    db.execute('INSERT INTO records VALUES(0,2,?,?)',[json.dumps({'Amount':'27.40'}),'{}'])
with duckdb.connect(str(path),read_only=True) as db:
    rows=db.execute('SELECT row_no,payload FROM records ORDER BY row_no').fetchall()
assert rows==[(2,json.dumps({'Amount':'27.40'}))]
raw=path.read_bytes(); assert raw[8:12]==b'DUCK'
print(json.dumps({'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'legacy_records_checked':len(rows)}))
'''


def retained_data_files(directory):
    return {path.relative_to(directory).as_posix(): sha256_file(path)
            for path in sorted(directory.rglob("*")) if path.is_file()}


def verify_legacy_rejection(log, application, private_data, application_before, data_before, legacy):
    """Require the specific reader boundary and exact preservation after rejection."""
    if "Retained legacy audit indexes" not in Path(log).read_text(encoding="utf-8-sig"):
        raise AssertionError("The x86 migration failed without its specific historical-reader compatibility check")
    if (retained_data_files(application) != application_before
            or retained_data_files(private_data) != data_before):
        raise AssertionError("A rejected x86 migration changed existing program files or retained private data")
    legacy_path = Path(legacy["path"])
    if (legacy_path != private_data / "retained-legacy-index.duckdb"
            or sha256_file(legacy_path) != legacy["sha256"]
            or type(legacy["legacy_records_checked"]) is not int or legacy["legacy_records_checked"] <= 0):
        raise AssertionError("The retained legacy source fixture changed or lacked observed records")
    return {"legacy_index_sha256": legacy["sha256"],
        "legacy_records_checked": legacy["legacy_records_checked"], "migration_rejected": True,
        "application_files_unchanged": True, "private_files_unchanged": True,
        "legacy_source_commitments_rewritten": False}


def desktop_instance_name(data_directory):
    # Match the actual C# application and compiled Inno helper exactly. Do not
    # uppercase/resolve the directory before hashing the UTF-8 path spelling.
    return "Local\\GetItTaxed.Desktop." + hashlib.sha256(str(data_directory).encode("utf-8")).hexdigest().upper()


def desktop_mutex_present(data_directory):
    if os.name != "nt":
        raise RuntimeError("Desktop coordination observation requires Windows")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenMutexW(0x00100000, False, desktop_instance_name(data_directory))
    if handle:
        if not kernel.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())
        return True
    error = ctypes.get_last_error()
    if error != 2:
        raise ctypes.WinError(error)
    return False


def desktop_windows(pid, *, close=False):
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.EnumWindows.restype = wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.IsWindowVisible.restype = wintypes.BOOL
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.PostMessageW.restype = wintypes.BOOL
    windows, errors = [], []

    def observe(window, unused):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(window):
            windows.append(window)
            if close and not user.PostMessageW(window, 0x0010, 0, 0):  # WM_CLOSE, normal application shutdown.
                errors.append(ctypes.get_last_error())
        return True

    callback = callback_type(observe)
    if not user.EnumWindows(callback, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    if errors:
        raise ctypes.WinError(errors[0])
    return windows


@contextmanager
def active_desktop(root, data_directory):
    """Open and gracefully close only this acceptance run's installed real GUI."""
    if desktop_mutex_present(data_directory):
        raise ValueError("The native acceptance fixture requires no pre-existing desktop for this user")
    process = subprocess.Popen([str(root / "app/GetItTaxed.Desktop.exe")], cwd=root)
    try:
        deadline = time.monotonic() + 40
        while process.poll() is None and time.monotonic() < deadline:
            if desktop_mutex_present(data_directory) and desktop_windows(process.pid):
                break
            time.sleep(0.1)
        else:
            raise AssertionError("The actual installed desktop did not open its window and expected per-user mutex")
        yield process
        if process.poll() is not None:
            raise AssertionError("A refused installation terminated the active desktop")
        if not desktop_windows(process.pid, close=True):
            raise AssertionError("The active desktop lost its owned window before normal close")
        process.wait(timeout=30)
        if process.returncode or desktop_mutex_present(data_directory):
            raise AssertionError("The desktop did not release its instance coordination after normal shutdown")
    finally:
        if process.poll() is None:
            # Failure cleanup is limited to this fixture's still-owned process
            # tree. It cannot turn a failed window/mutex assertion into success.
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True,
                           timeout=15, check=False)
            process.wait(timeout=15)


def installation_execution(native, architecture, expected_platform, x86_included=False):
    expected_arch = expected_platform.removeprefix("win-")
    if expected_platform not in PLATFORMS or native not in {"x86", "x64", "arm64"}:
        raise ValueError("The Windows installation or requested payload is unsupported")
    if expected_arch == "x86" and not x86_included:
        raise ValueError("The expected installer contents do not include x86")
    if architecture == "auto" and expected_arch != native:
        raise ValueError("Automatic installer acceptance must expect the native OS architecture")
    if architecture != "auto" and architecture != expected_arch:
        raise ValueError("Explicit architecture and expected platform disagree")
    if expected_arch == native:
        return "native"
    if (expected_arch, native) == ("x64", "arm64"):
        return "emulated_compatibility"
    if (expected_arch, native) == ("x86", "x64"):
        return "wow64_compatibility"
    raise ValueError("This requested application/Windows architecture pair is unsupported")


def checked_windows_assembly(setup, *, x86_included=False):
    """Bind the exact declared Windows setup to the assembly receipt supplied by the same build."""
    path = setup.with_name("universal-build.json")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError("Missing or invalid universal Windows assembly receipt")
    raw = path.read_bytes()
    receipt = json.loads(raw)
    if (type(receipt.get("schema")) is not int or receipt["schema"] != 1
            or receipt.get("assembly_status") != "compiled" or receipt.get("x86_included") is not x86_included
            or receipt.get("setup_sha256") != sha256_file(setup)):
        raise ValueError("Universal Windows installer differs from the assembly receipt")
    if x86_included and windows64_only(receipt.get("version")):
        raise ValueError("New Windows releases cannot include x86 payloads")
    payloads = receipt.get("payloads")
    expected = set(PLATFORMS) if x86_included else {"win-x64", "win-arm64"}
    if (not isinstance(payloads, list) or len(payloads) != len(expected)
            or {p.get("platform") for p in payloads} != expected):
        raise ValueError("Missing or repeated Windows portable payload")
    for payload in payloads:
        if (payload.get("version") != receipt.get("version") or not payload.get("version")
                or type(payload.get("application_files")) is not int or payload["application_files"] <= 0
                or not all(isinstance(payload.get(key), str) and re.fullmatch("[a-f0-9]{64}", payload[key])
                           for key in ("archive_sha256", "manifest_sha256", "launcher_sha256"))):
            raise ValueError("Invalid Windows portable commitment")
    return {"assembly_receipt_sha256": hashlib.sha256(raw).hexdigest(),
            "input_portable_commitments": {p["platform"]: p for p in payloads},
            "setup_sha256": receipt["setup_sha256"]}


def check_installed_payload(root, manifest, expected):
    # installed_population has already verified every member against this manifest.
    # Compare that exact file and the separate startup program with the selected ZIP.
    if (manifest["version"] != expected["version"] or manifest["platform"] != expected["platform"]
            or len(manifest["files"]) != expected["application_files"]
            or sha256_file(root / "package-manifest.json") != expected["manifest_sha256"]
            or sha256_file(root / "GetItTaxed.Launcher.exe") != expected["launcher_sha256"]):
        raise ValueError("Installed Windows payload differs from the selected universal assembly input")


def verify_installer(setup, destination, evidence, architecture, expected_platform, x86_included=False):
    if os.name != "nt":
        raise RuntimeError("Installed architecture acceptance requires an actual Windows host")
    setup, destination, evidence = Path(setup).resolve(), Path(destination).absolute(), Path(evidence).absolute()
    native = windows_runtime.native_process()["native_arch"]
    expected_arch = expected_platform.removeprefix("win-")
    execution_mode = installation_execution(native, architecture, expected_platform, x86_included)
    assembly = checked_windows_assembly(setup, x86_included=x86_included)
    emulated = execution_mode != "native"
    no_link_ancestors(destination)
    if destination.exists():
        raise ValueError("Installer validation requires a new isolated destination")
    evidence.parent.mkdir(parents=True, exist_ok=True)
    logs = evidence.parent / (evidence.stem + "-logs")
    logs.mkdir(exist_ok=True)
    checks = []

    def checked(arguments, **kwargs):
        try:
            return run_checked(arguments, **kwargs)
        finally:
            # Preserve the launcher's own failure explanation even when a child
            # architecture or desktop probe exits before its success receipt.
            recovery = destination / "update-recovery.log"
            if recovery.is_file():
                shutil.copyfile(recovery, logs / "installed-update-recovery.log")

    def install(choice, target, label, succeeds=True):
        log = logs / (label + ".log")
        result = subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
            "/DIR=" + str(target), "/ARCH=" + choice, "/LOG=" + str(log)], timeout=240, check=False)
        if (result.returncode == 0) != succeeds:
            raise AssertionError(f"Installer {label} returned {result.returncode}; inspect {log.name}")
        return log

    # Compatibility acceptance also exercises a reinstall from the actual
    # native application, not just a clean compatibility-mode copy.
    first_choice = "auto" if emulated else architecture
    first_platform = "win-" + native if emulated else expected_platform
    install(first_choice, destination, "initial-install")
    first_manifest = installed_population(destination, first_platform)
    if assembly:
        check_installed_payload(destination, first_manifest, assembly["input_portable_commitments"][first_platform])
    checks.append("Initial installation exactly matches its selected portable population")
    if emulated:
        checked([sys.executable, Path(__file__).with_name("windows_runtime.py"), "verify",
                     "--architecture", native, "--root", destination, "--evidence", logs / "before-migration.json"])
    # Old native extensions must not survive either repair or architecture
    # migration. An unrelated file at the program ROOT must remain untouched.
    residue = destination / "app/engine/Lib/site-packages/obsolete_native_dependency.pyd"
    residue.write_bytes(b"synthetic obsolete architecture residue")
    untouched = destination / "unrelated-root-file.txt"
    untouched.write_bytes(b"keep unrelated program-root file")
    data_directory = Path(os.environ["LOCALAPPDATA"]) / "GetItTaxed"
    data_directory.mkdir(parents=True, exist_ok=True)
    user_probe = data_directory / ("installer-data-preservation-" + uuid.uuid4().hex + ".txt")
    user_probe.write_bytes(b"keep separate settings-history-memory data")
    migration_data, migration_proof, legacy_migration_guard, desktop_migration_guard = None, None, None, None
    try:
        if emulated:
            # Keep real application state in an isolated private-data child,
            # outside every application subtree the installer may replace.
            candidate = data_directory / ("installer-migration-" + uuid.uuid4().hex)
            no_link_ancestors(candidate)
            candidate.mkdir(exist_ok=False)
            migration_data = candidate
            if migration_data.resolve().is_relative_to(destination.resolve()):
                raise AssertionError("Migration data must be outside the program installation")
            checked([destination / "app/engine/python.exe", "-B", "-m", "getittaxed",
                         "demo", "--data-dir", migration_data], timeout=240, cwd=destination)
            seeded = migration_engine_script(destination, MIGRATION_SEED, migration_data)
            before = migration_engine_script(destination, MIGRATION_INSPECT, migration_data, seeded["memory_id"])
            if (before["architecture"]["native_arch"] != native
                    or before["architecture"]["process_arch"] != native
                    or before["architecture"]["emulated"] is not False):
                raise AssertionError("Migration user state was not created and read by the actual native engine")
            preserved_data = retained_data_files(migration_data)
            if not {"settings.json", "credentials.dpapi", "audit.db", "memory/memory.sqlite3"} <= preserved_data.keys():
                raise AssertionError("Native migration fixture did not create real settings, DPAPI, history and memory files")
            checks.append("Native engine created verified task history, DPAPI credential, settings and approved company memory")
            # Ensure setup never overwrites an application while the desktop is running.
            with active_desktop(destination, data_directory) as desktop_process:
                active_application = retained_data_files(destination)
                active_private = retained_data_files(migration_data)
                active_log = install(architecture, destination, "reject-active-desktop", succeeds=False)
                if "Close Get It Taxed before installing" not in active_log.read_text(encoding="utf-8-sig"):
                    raise AssertionError("The active desktop was not refused by the shared instance coordination gate")
                if desktop_process.poll() is not None:
                    raise AssertionError("The installer stopped an active desktop before checking historical compatibility")
                if (retained_data_files(destination) != active_application
                        or retained_data_files(migration_data) != active_private):
                    raise AssertionError("An active-desktop refusal changed application or retained fixture data")
                desktop_migration_guard = {"actual_installed_gui_opened": True, "visible_owned_window": True,
                    "cross_process_default_directory_identity": True, "migration_rejected": True,
                    "active_gui_preserved": True, "application_files_unchanged": True,
                    "retained_fixture_data_unchanged": True}
            desktop_migration_guard["normal_shutdown_released_coordination"] = True
            checks.append("Migration refused the actual active desktop without closing it or changing retained fixture bytes")
            if expected_platform == "win-x86":
                # The current SQLite migration does not prove that a 32-bit
                # process can load an old 64-bit-only DuckDB row store.
                legacy = migration_engine_script(destination, LEGACY_MIGRATION_SEED, migration_data)
                application_before = retained_data_files(destination)
                blocked_data_before = retained_data_files(migration_data)
                rejected_log = install(architecture, destination, "reject-x86-retained-legacy-index", succeeds=False)
                legacy_migration_guard = verify_legacy_rejection(rejected_log, destination, migration_data,
                    application_before, blocked_data_before, legacy)
                legacy_path = Path(legacy["path"])
                legacy_path.unlink()  # Remove only this generated negative-case fixture.
                if retained_data_files(migration_data) != preserved_data:
                    raise AssertionError("Legacy negative-case cleanup changed unrelated private data")
                checks.append("x86 migration rejected a real retained DuckDB index before changing any program or private-data bytes")
        install(architecture, destination, "reinstall-or-migrate")
        if residue.exists() or untouched.read_bytes() != b"keep unrelated program-root file":
            raise AssertionError("Reinstall did not confine replacement to its owned application subtree")
        if user_probe.read_bytes() != b"keep separate settings-history-memory data":
            raise AssertionError("Installer changed separate user data")
        manifest = installed_population(destination, expected_platform)
        if assembly:
            check_installed_payload(destination, manifest, assembly["input_portable_commitments"][expected_platform])
        checks.append("Reinstall removed stale native extensions and preserved root/user-data sentinels")
        runtime_evidence = logs / "installed-runtime.json"
        runtime_command = [sys.executable, Path(__file__).with_name("windows_runtime.py"), "verify",
                           "--architecture", expected_arch, "--root", destination, "--evidence", runtime_evidence]
        if emulated:
            runtime_command.append("--allow-emulation")
        checked(runtime_command, timeout=180)
        runtime = json.loads(runtime_evidence.read_text(encoding="utf-8"))
        if not runtime.get("passed") or runtime.get("native_execution") != (not emulated):
            raise AssertionError("Runtime architecture evidence mislabeled native/emulated execution")
        checks.append("Installed launcher, Python, native dependencies and local CRT executed with measured architecture")
        if migration_data is not None:
            if retained_data_files(migration_data) != preserved_data:
                raise AssertionError("Architecture migration changed the retained private application files")
            after = migration_engine_script(destination, MIGRATION_INSPECT, migration_data, seeded["memory_id"])
            if (after["architecture"]["native_arch"] != native
                    or after["architecture"]["process_arch"] != expected_arch
                    or after["architecture"]["emulated"] is not True):
                raise AssertionError("Migrated state was not read by the measured compatibility-mode engine")
            if after["state"] != before["state"]:
                raise AssertionError("The migrated engine could not recover identical settings, credentials, task history and approved memory")
            migration_proof = {"source_platform": "win-" + native, "target_platform": expected_platform,
                "private_data_outside_program_tree": True,
                "preserved_file_count": len(preserved_data), "private_files_unchanged": True,
                "credential_backend": "Windows DPAPI", "credential_decrypted_by_both_installed_engines": True,
                "settings_equal": True, "audit_task_count": after["state"]["audit_task_count"],
                "audit_tasks_and_attempt_counts_equal": True, "approved_memory_entry_equal": True,
                "source_populations_equal": True, "source_record_count": after["state"]["source_record_count"],
                "source_backends": after["state"]["source_backends"],
                "approved_memory_hint_retrieved": True, "company_isolation_retained": True,
                "before_process": before["architecture"], "after_process": after["architecture"]}
            checks.append("Migrated engine decrypted the original DPAPI credential and reused identical settings, task history and approved memory")
        engine = destination / "app/engine/python.exe"
        launcher = destination / "GetItTaxed.Launcher.exe"
        checked([engine, "-B", "-m", "getittaxed", "self-test"], cwd=destination)
        checked([launcher, "--smoke-test"], timeout=90, cwd=destination)
        demo = evidence.parent / (evidence.stem + "-desktop-demo")
        if demo.exists():
            raise ValueError("Desktop oracle output must be a new isolated directory")
        checked([launcher, "--integration-test", demo], timeout=300, cwd=destination)
        checked([sys.executable, Path(__file__).with_name("verify_demo.py"), demo], timeout=90)
        desktop = json.loads((demo / "desktop-integration.json").read_text(encoding="utf-8"))
        if desktop.get("desktop_version") != manifest["version"] or not desktop.get("private_engine_handshake"):
            raise AssertionError("Installed desktop/private engine identity or handshake failed")
        desktop_architecture = desktop.get("desktop_architecture", {})
        desktop_mode = windows_runtime.require_execution(desktop_architecture, expected_arch, emulated)
        if desktop_architecture.get("native_arch") != native or desktop_architecture.get("payload_platform") != expected_platform:
            raise AssertionError("The running desktop differs from the selected installation and native Windows host")
        if desktop_mode != runtime["execution_mode"]:
            raise AssertionError("The actual desktop and private Python did not execute in the same application architecture mode")
        checks.append("Installed WPF-to-engine audit produced both branch reports accepted by independent XLSX oracle")

        rejected = ["arm32", "riscv64", "unrecognized"]
        if not x86_included or native == "arm64":
            rejected.append("x86")
        if native == "x64":
            rejected.append("arm64")
        elif native == "x86":
            rejected.extend(("x64", "arm64"))
        for choice in rejected:
            target = destination.parent / (destination.name + "-rejected-" + choice)
            if target.exists():
                raise ValueError("Negative installation target already exists")
            install(choice, target, "reject-" + choice, succeeds=False)
            if (target / "GetItTaxed.Launcher.exe").exists():
                raise AssertionError("An incompatible manual architecture installed application files")
        checks.append("Unsupported and foreign manual architecture choices rejected before installation")

        unowned = destination.parent / (destination.name + "-unowned")
        unowned.mkdir()
        sentinel = unowned / "app/engine/Lib/site-packages/existing_user_file.pyd"
        sentinel.parent.mkdir(parents=True)
        sentinel.write_bytes(b"this is not an owned application directory")
        install(architecture, unowned, "reject-unowned-directory", succeeds=False)
        if sentinel.read_bytes() != b"this is not an owned application directory" or (unowned / "GetItTaxed.Launcher.exe").exists():
            raise AssertionError("Installer modified a non-owned existing directory")
        checks.append("Existing unowned directory rejected without deleting its contents")
    finally:
        user_probe.unlink(missing_ok=True)
        if migration_data is not None and migration_data.exists():
            shutil.rmtree(migration_data)
    result = {"schema": 1, "passed": True, "version": manifest["version"], "platform": expected_platform,
              "requested_architecture": architecture, "native_os_architecture": native,
              "execution_mode": execution_mode, "native_execution": execution_mode == "native",
              "x86_included": x86_included, "rejected_architectures": rejected,
              "architecture_migration_tested": emulated, "setup_sha256": sha256_file(setup),
              "architecture_migration_user_data": migration_proof,
              "legacy_source_migration_guard": legacy_migration_guard,
              "active_desktop_migration_guard": desktop_migration_guard,
              "launcher_sha256": sha256_file(launcher), "checks": checks,
              "engine": runtime["engine"], "launcher": runtime["launcher"],
              "launcher_execution_mode": runtime["launcher_execution_mode"], "desktop_architecture": desktop_architecture,
              "desktop_private_engine_handshake": True, "independent_xlsx_oracle": True}
    if assembly:
        if result["setup_sha256"] != assembly["setup_sha256"]:
            raise ValueError("Universal Windows installer changed during validation")
        result.update(assembly)
    evidence.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    return result


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "inspect-portable":
        parser = argparse.ArgumentParser(description="Verify the exact portable manifest and archive population; no execution acceptance claim")
        parser.add_argument("archive", type=Path)
        parser.add_argument("--expected-platform", choices=PLATFORMS, required=True)
        parser.add_argument("--version", required=True)
        parser.add_argument("--evidence", type=Path)
        args = parser.parse_args(sys.argv[2:])
        result = inspect_portable(args.archive, args.expected_platform, args.version)
        if args.evidence:
            args.evidence.parent.mkdir(parents=True, exist_ok=True)
            args.evidence.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    elif len(sys.argv) > 1 and sys.argv[1] == "prepare-portable":
        parser = argparse.ArgumentParser(description="Check and extract an exact architecture portable; no execution acceptance claim")
        parser.add_argument("archive", type=Path)
        parser.add_argument("destination", type=Path)
        parser.add_argument("--expected-platform", choices=PLATFORMS, required=True)
        parser.add_argument("--version", required=True)
        parser.add_argument("--evidence", type=Path)
        args = parser.parse_args(sys.argv[2:])
        result = prepare_portable(args.archive, args.destination, args.expected_platform, args.version)
        if args.evidence:
            args.evidence.parent.mkdir(parents=True, exist_ok=True)
            args.evidence.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("setup", type=Path)
        parser.add_argument("destination", type=Path)
        parser.add_argument("evidence", type=Path)
        parser.add_argument("--architecture", choices=("auto", "x64", "arm64", "x86"), default="auto")
        parser.add_argument("--expected-platform", choices=PLATFORMS, required=True)
        parser.add_argument("--x86-included", action="store_true", help="Require the tested universal installer to include its third x86 payload")
        args = parser.parse_args()
        result = verify_installer(args.setup, args.destination, args.evidence, args.architecture, args.expected_platform, args.x86_included)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
