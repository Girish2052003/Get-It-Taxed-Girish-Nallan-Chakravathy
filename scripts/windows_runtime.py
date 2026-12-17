"""Validate target-native Windows payloads independently of their filename labels.

Static PE checks and unit fixtures are not native acceptance. The ``verify``
command also starts the actual bundled interpreter and launcher on Windows.
Compatibility execution requires an explicit option and is never labelled
native OS acceptance. No native receipt is produced on another OS.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import inspect
import json
import os
import re
import struct
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


MACHINES = {"x64": 0x8664, "arm64": 0xAA64, "x86": 0x014C}
METADATA = Path(__file__).resolve().parents[1] / "packaging/windows-runtimes.json"


def runtime_metadata(architecture):
    if architecture not in MACHINES:
        raise ValueError("A declared Windows runtime architecture is required.")
    data = json.loads(METADATA.read_text(encoding="utf-8"))
    if data["schema"] != 1:
        raise ValueError("Unknown Windows runtime metadata schema.")
    return {**{key: value for key, value in data.items() if key != "architectures"},
            **data["architectures"][architecture]}


def select_requirements(source, architecture):
    """Keep the shared pinned dependencies, except an unavailable legacy reader.

    The application uses SQLite for current source indexes. Released 64-bit
    packages retain DuckDB solely to read their captured historical indexes.
    No other missing wheel is silently removed from a deployment.
    """
    metadata = runtime_metadata(architecture)
    lines, excluded = [], []
    for line in Path(source).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            lines.append(line)
            continue
        match = re.match(r"^\s*([A-Za-z0-9._-]+)==[^\s;]+(?:\s*;.*)?$", line)
        if match is None:
            raise ValueError("Native deployment dependencies must be explicit pinned requirements.")
        name = match.group(1).lower().replace("_", "-")
        if name == "duckdb" and not metadata["legacy_duckdb_reader"]:
            excluded.append(line)
        else:
            lines.append(line)
    if not metadata["legacy_duckdb_reader"] and len(excluded) != 1:
        raise ValueError("The unsupported legacy dependency must be identified exactly once.")
    return "\n".join(lines) + "\n", excluded


def sha256_file(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def pe_image(data):
    """Return machine and direct/delay imports; reject malformed PE boundaries."""
    def unpack(fmt, offset):
        size = struct.calcsize(fmt)
        if offset < 0 or offset + size > len(data):
            raise ValueError("Truncated portable executable header or table.")
        return struct.unpack_from(fmt, data, offset)

    if data[:2] != b"MZ":
        raise ValueError("Native payload file does not have a DOS executable header.")
    pe, = unpack("<I", 0x3C)
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Native payload file does not have a portable executable header.")
    machine, count = unpack("<HH", pe + 4)
    optional_size, = unpack("<H", pe + 20)
    optional = pe + 24
    magic, = unpack("<H", optional)
    if magic not in {0x10B, 0x20B}:
        raise ValueError("Unknown portable executable optional-header format.")
    if machine in MACHINES.values() and magic != (0x10B if machine == MACHINES["x86"] else 0x20B):
        raise ValueError("Portable executable machine and optional-header formats disagree.")
    directory_start = optional + (112 if magic == 0x20B else 96)
    directory_count, = unpack("<I", directory_start - 4)
    if optional_size < directory_start - optional or optional + optional_size > len(data):
        raise ValueError("Truncated portable executable optional header.")
    sections = []
    has_executable_section = False
    for index in range(count):
        section = optional + optional_size + index * 40
        size_virtual, virtual, size_raw, raw = unpack("<IIII", section + 8)
        if raw + size_raw > len(data):
            raise ValueError("Portable executable section exceeds its file.")
        sections.append((virtual, max(size_virtual, size_raw), raw, size_raw))
        characteristics, = unpack("<I", section + 36)
        has_executable_section |= bool(characteristics & 0x20000000)

    def offset(rva, size=1):
        for virtual, extent, raw, size_raw in sections:
            displacement = rva - virtual
            if 0 <= displacement < extent and displacement + size <= size_raw:
                return raw + displacement
        raise ValueError("Portable executable import points outside a stored section.")

    def string(rva):
        start = offset(rva)
        limit = min(len(data), start + 4096)
        end = data.find(b"\0", start, limit)
        if end < 0:
            raise ValueError("Unterminated portable executable import name.")
        return data[start:end].decode("ascii").lower()

    def directory(index):
        if index >= directory_count:
            return 0, 0
        position = directory_start + index * 8
        if position + 8 > optional + optional_size:
            raise ValueError("Portable executable directory exceeds optional header.")
        return unpack("<II", position)

    imports = set()
    rva, size = directory(1)
    if rva:
        if size < 20:
            raise ValueError("Invalid portable executable import table size.")
        start = offset(rva, size)
        terminated = False
        for index in range(size // 20):
            descriptor = unpack("<IIIII", start + index * 20)
            if not any(descriptor):
                terminated = True
                break
            imports.add(string(descriptor[3]))
        if not terminated:
            raise ValueError("Unterminated portable executable import table.")
    rva, size = directory(13)
    if rva:
        if size < 32:
            raise ValueError("Invalid portable executable delay-import table size.")
        start = offset(rva, size)
        terminated = False
        for index in range(size // 32):
            descriptor = unpack("<IIIIIIII", start + index * 32)
            if not any(descriptor):
                terminated = True
                break
            if not descriptor[0] & 1:
                raise ValueError("Unsupported absolute-address delay-import table.")
            imports.add(string(descriptor[1]))
        if not terminated:
            raise ValueError("Unterminated portable executable delay-import table.")
    portable_il = managed_il = False
    clr_rva, clr_size = directory(14)
    if clr_rva:
        if clr_size < 72:
            raise ValueError("Truncated CLR header.")
        clr = offset(clr_rva, 72)
        flags, = unpack("<I", clr + 16)
        native_header, native_size = unpack("<II", clr + 64)
        managed_il = (bool(flags & 1) and not flags & (2 | 0x10 | 0x20000)
                      and native_header == 0 and native_size == 0)
        portable_il = machine == 0x14C and managed_il
    entry_point, = unpack("<I", optional + 16)
    resource_rva, resource_size = directory(2)
    resource_only = (not clr_rva and entry_point == 0 and not has_executable_section and not imports
                     and bool(resource_rva) and bool(resource_size))
    if resource_only:
        offset(resource_rva, resource_size)
    return {"machine": machine, "imports": sorted(imports),
            "portable_il": portable_il, "managed_il": managed_il, "resource_only": resource_only}


def native_files(root):
    return sorted(path for path in Path(root).rglob("*")
                  if path.is_file() and path.suffix.lower() in {".dll", ".pyd", ".exe"})


def import_population(root):
    root = Path(root)
    if not root.is_dir():
        raise ValueError("The packaged import population directory is missing.")
    files = []
    for path in native_files(root):
        image = pe_image(path.read_bytes())
        files.append({"file": path.relative_to(root).as_posix(), "sha256": sha256_file(path),
                      "machine": image["machine"], "imports": image["imports"]})
    if not files:
        raise ValueError("There are no executable imports to inspect in the packaged population.")
    return {"schema": 1, "files": files}


def reviewed_crt_exclusions(root, architecture, payload_root=None):
    """Omit only reviewed foreign bytes after CRT and optional payload proof.

    Signature trust remains the Windows PowerShell caller's independent gate.
    A preflight without the payload cannot authorize copying into a package.
    """
    metadata = runtime_metadata(architecture)
    crt_files = import_population(root)["files"]
    payload_files = import_population(payload_root)["files"] if payload_root is not None else []
    exclusions = []
    for record in crt_files:
        if record["machine"] == MACHINES[architecture]:
            continue
        known = metadata["crt_unused_foreign_files"].get(record["file"])
        if (not known or record["sha256"] != known["sha256"]
                or record["machine"] != MACHINES[known["architecture"]]):
            raise ValueError("A foreign CRT component is not the exact reviewed upstream extra: " + record["file"])
        name = Path(record["file"]).name.lower()
        users = ["crt/" + item["file"] for item in crt_files
                 if item["file"] != record["file"] and name in item["imports"]]
        users.extend("payload/" + item["file"] for item in payload_files if name in item["imports"])
        if users:
            raise ValueError("A reviewed foreign CRT component is still imported: " + ", ".join(users))
        exclusions.append({"file": record["file"], **known,
                           "crt_files_checked": len(crt_files), "payload_files_checked": len(payload_files),
                           "proof_scope": "CRT and complete packaged executable population" if payload_root is not None else "CRT-only preflight; payload proof required before copying"})
    return {"schema": 1, "crt_files": crt_files, "payload_files": payload_files,
            "payload_checked": payload_root is not None, "exclusions": exclusions}


def require_pe_architecture(path, architecture):
    image = pe_image(Path(path).read_bytes())
    if image["machine"] != MACHINES[architecture]:
        raise ValueError(f"{Path(path).name} has PE machine 0x{image['machine']:04x}, not native {architecture}.")
    return image


def prepare_engine(engine, architecture):
    """Drop only a pinned, unreferenced foreign extra from the official ZIP."""
    engine = Path(engine)
    metadata = runtime_metadata(architecture)
    removed = []
    images = {path: pe_image(path.read_bytes()) for path in native_files(engine)}
    for name, known in metadata["unused_foreign_files"].items():
        path = engine / name
        if not path.exists() or images[path]["machine"] == MACHINES[architecture]:
            continue
        if images[path]["machine"] != MACHINES[known["architecture"]] or sha256_file(path) != known["sha256"]:
            raise ValueError("A foreign runtime file differs from the explicitly reviewed upstream extra.")
        users = [other.relative_to(engine).as_posix() for other, image in images.items()
                 if other != path and name.lower() in image["imports"]]
        if users:
            raise ValueError("Cannot remove a foreign runtime still imported by: " + ", ".join(users))
        path.unlink()
        removed.append({"file": name, "sha256": known["sha256"], "reason": known["reason"]})
    return {"architecture": architecture, "removed_unused_foreign_files": removed}


def measure_windows_process(kernel=None):
    """Standard-library-only actual machine probe, also sent to bundled Python.

    x64 on ARM64 has no WOW64 namespace. Its zero WOW64 machine must be
    resolved with GetProcessInformation(ProcessMachineTypeInfo), never assumed
    native: https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/ns-processthreadsapi-process_machine_information
    """
    # This entire function also runs inside the standalone interpreter probe.
    # Use the running executable for separate evidence on older Windows 10.
    import sys

    def legacy_process(minimum, maximum):
        try:
            major, _, build = sys.getwindowsversion().platform_version
            if major != 10 or not minimum <= build < maximum:
                return None
            with open(sys.executable, "rb") as image:
                header = image.read(64)
                if len(header) != 64 or header[:2] != b"MZ":
                    return None
                offset = int.from_bytes(header[60:64], "little")
                if not 64 <= offset <= 1024 * 1024:
                    return None
                image.seek(offset)
                pe = image.read(26)
                if len(pe) != 26 or pe[:4] != b"PE\0\0" or pe[24:] != b"\x0b\x02":
                    return None
                return int.from_bytes(pe[4:6], "little")
        except (AttributeError, OSError, TypeError, ValueError):
            return None

    kernel = kernel if kernel is not None else ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.argtypes, kernel.GetCurrentProcess.restype = [], ctypes.c_void_p
    handle = kernel.GetCurrentProcess()
    if not hasattr(kernel, "IsWow64Process2"):
        # Windows 10 builds before 1709 predate ARM64 x64 emulation.
        if legacy_process(10240, 16299) != 0x8664:
            raise OSError("Windows could not establish the running process architecture.")
        system_info = (ctypes.c_ushort * 32)()  # SYSTEM_INFO starts with wProcessorArchitecture
        kernel.GetNativeSystemInfo.argtypes = [ctypes.c_void_p]
        kernel.GetNativeSystemInfo.restype = None
        kernel.GetNativeSystemInfo(ctypes.byref(system_info))
        if system_info[0] != 9:
            raise OSError("The system did not confirm the x64 process architecture.")
        return {"native_arch": "x64", "process_arch": "x64", "emulated": False,
                "source": "GetNativeSystemInfo+process_PE", "wow64_process_machine": None,
                "native_machine": None, "explicit_process_machine": None, "machine_attributes": None}
    kernel.IsWow64Process2.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort)]
    kernel.IsWow64Process2.restype = ctypes.c_int
    wow, native = ctypes.c_ushort(), ctypes.c_ushort()
    if not kernel.IsWow64Process2(handle, ctypes.byref(wow), ctypes.byref(native)):
        raise OSError("IsWow64Process2 did not return the actual Windows host.")
    class MachineInformation(ctypes.Structure):
        _fields_ = [("ProcessMachine", ctypes.c_ushort), ("Res0", ctypes.c_ushort),
                    ("MachineAttributes", ctypes.c_uint32)]
    explicit, actual, attributes = False, None, None
    try:
        query = kernel.GetProcessInformation
        query.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(MachineInformation), ctypes.c_uint32]
        query.restype = ctypes.c_int
        info = MachineInformation()
        if query(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            explicit, actual, attributes = True, info.ProcessMachine, info.MachineAttributes
    except (AttributeError, OSError):
        pass
    names = {0x8664: "x64", 0xAA64: "arm64", 0x14C: "x86"}
    native_name = names.get(native.value, "unknown")
    if explicit:
        process_name = names.get(actual, "unknown")
        if wow.value and wow.value != actual:
            process_name = "unknown"
        source = "IsWow64Process2+GetProcessInformation(ProcessMachineTypeInfo)"
    elif native_name == "arm64" and wow.value == 0:
        process_name, source = "unknown", "IsWow64Process2; explicit ARM64 process-machine query unavailable"
        if legacy_process(16299, 22000) == 0xaa64:
            process_name, source = "arm64", "IsWow64Process2+process_PE"
    else:
        process_name, source = names.get(wow.value or native.value, "unknown"), "IsWow64Process2"
    known = native_name != "unknown" and process_name != "unknown"
    return {"native_arch": native_name, "process_arch": process_name,
            "emulated": native_name != process_name if known else None, "source": source,
            "wow64_process_machine": wow.value, "native_machine": native.value,
            "explicit_process_machine": actual, "machine_attributes": attributes}


def native_process():
    if os.name != "nt":
        raise RuntimeError("Native Windows architecture evidence requires Windows.")
    return {**measure_windows_process(), "python_version": ".".join(map(str, sys.version_info[:3]))}


def require_native(observed, architecture):
    if observed.get("native_arch") != architecture or observed.get("process_arch") != architecture or observed.get("emulated") is not False:
        raise ValueError(f"Native {architecture} acceptance requires that actual OS/process architecture without emulation.")


def require_execution(observed, architecture, allow_emulation=False):
    if allow_emulation and architecture == "x64" and observed.get("native_arch") == "arm64" and observed.get("process_arch") == "x64" and observed.get("emulated") is True:
        return "emulated_compatibility"
    if allow_emulation and architecture == "x86" and observed.get("native_arch") == "x64" and observed.get("process_arch") == "x86" and observed.get("emulated") is True:
        return "wow64_compatibility"
    require_native(observed, architecture)
    return "native"


def require_launcher_execution(observed, architecture, image, allow_emulation=False):
    """Check deployed identity separately from the CLR's measured JIT process.

    An explicitly measured ARM64 .NET Framework process with an x64 IL-only
    bootstrap is distinct from native x64 application acceptance. A zero WOW64
    process machine alone does not establish that bootstrap execution mode.
    """
    if image.get("machine") != MACHINES[architecture] or observed.get("launcher_pe_arch") != architecture:
        raise ValueError("The deployed launcher PE differs from its declared payload architecture.")
    if observed.get("launcher_managed_il") is not image.get("managed_il"):
        raise ValueError("The running launcher's managed-IL claim differs from its deployed PE bytes.")
    if (allow_emulation and architecture == "x64" and image.get("managed_il") is True
            and observed.get("native_arch") == "arm64" and observed.get("process_arch") == "arm64"
            and observed.get("emulated") is False
            and observed.get("source") == "IsWow64Process2+GetProcessInformation(ProcessMachineTypeInfo)"
            and type(observed.get("runtime_major")) is int and observed["runtime_major"] == 4):
        mode = "native_arm64_managed_bootstrap"
    else:
        mode = require_execution(observed, architecture, allow_emulation)
    if observed.get("launcher_execution_mode") != mode:
        raise ValueError("The launcher execution-mode claim differs from the independent measurement checks.")
    return mode


def verify_binary_population(root, architecture):
    root = Path(root)
    engine = root / "app/engine"
    marker = engine / "getittaxed/release-platform.txt"
    if marker.read_text(encoding="ascii").strip() != "win-" + architecture:
        raise ValueError("Packaged release-platform marker differs from requested architecture.")
    required = [root / "GetItTaxed.Launcher.exe", root / "app/GetItTaxed.Desktop.exe",
                root / "app/coreclr.dll", root / "app/clrjit.dll", root / "app/hostfxr.dll",
                engine / "python.exe", engine / "python312.dll", engine / "python3.dll",
                engine / "msvcp140.dll", engine / "vcruntime140.dll"]
    patterns = ["_cffi_backend*.pyd", "lxml/etree*.pyd", "cryptography/hazmat/bindings/_rust*.pyd"]
    if runtime_metadata(architecture)["legacy_duckdb_reader"]:
        patterns.append("_duckdb*.pyd")
    for pattern in patterns:
        if not list((engine / "Lib/site-packages").glob(pattern)):
            raise ValueError("A required native Python dependency is missing: " + pattern)
    required = set(required)
    candidates = required | set(native_files(root / "app"))
    result = {}
    for path in sorted(candidates):
        image = pe_image(path.read_bytes())
        if image["machine"] == MACHINES[architecture]:
            kind = "target_architecture"
        elif path not in required and not path.is_relative_to(engine) and path.suffix.lower() == ".dll" and image["portable_il"]:
            kind = "portable_managed_il"
        elif path not in required and not path.is_relative_to(engine) and path.suffix.lower() == ".dll" and image["resource_only"]:
            kind = "resources_only"
        else:
            raise ValueError(f"{path.name} has PE machine 0x{image['machine']:04x}, not native {architecture} or architecture-neutral managed/resources data.")
        result[path.relative_to(root).as_posix()] = {
            "machine": f"0x{image['machine']:04x}", "kind": kind, "sha256": sha256_file(path)}
        for dependency in image["imports"]:
            if dependency.startswith(("msvcp140", "vcruntime140", "concrt140")) and not dependency.endswith("_cor3.dll"):
                if not (engine / dependency).is_file() and not (path.parent / dependency).is_file():
                    raise ValueError("Required Visual C++ runtime is not bundled locally: " + dependency)
    return result


# The bundled interpreter executes this standard-library probe directly. It does
# not import this repository's current engine or depend on the CI Python process.
ENGINE_PROBE = 'import ctypes\n' + inspect.getsource(measure_windows_process) + r'''
import json,os,sys
from pathlib import Path
from ctypes import wintypes
identity=measure_windows_process()
kernel=ctypes.WinDLL('kernel32',use_last_error=True)
import sqlite3,lxml.etree,cryptography.hazmat.bindings._rust,_cffi_backend
with sqlite3.connect(':memory:') as db:
    assert db.execute("select '12345678901234567890.01'").fetchone()==('12345678901234567890.01',)
imports=['sqlite3','lxml.etree','cryptography.hazmat.bindings._rust','_cffi_backend']
if legacy_duckdb_reader:
    import duckdb
    with duckdb.connect() as db:
        assert db.execute('select 1').fetchone()==(1,)
    imports.append('duckdb')
engine=Path(sys.executable).resolve().parent
kernel.GetModuleHandleW.argtypes=[wintypes.LPCWSTR]
kernel.GetModuleHandleW.restype=wintypes.HMODULE
kernel.GetModuleFileNameW.argtypes=[wintypes.HMODULE,wintypes.LPWSTR,wintypes.DWORD]
kernel.GetModuleFileNameW.restype=wintypes.DWORD
loaded={}
for name in required_loaded_crt:
    handle=kernel.GetModuleHandleW(name)
    if not handle:raise RuntimeError('Required loaded CRT was not found: '+name)
    path=ctypes.create_unicode_buffer(32768)
    if not kernel.GetModuleFileNameW(handle,path,len(path)):raise ctypes.WinError(ctypes.get_last_error())
    if not Path(path.value).resolve().is_relative_to(engine):raise RuntimeError('CRT loaded outside the bundled engine: '+name)
    loaded[name]='bundled_engine'
print(json.dumps({**identity,'python_version':'.'.join(map(str,sys.version_info[:3])),
 'payload_platform':(engine/'getittaxed/release-platform.txt').read_text().strip(),'loaded_crt':loaded,
 'native_imports':imports,'legacy_duckdb_reader':legacy_duckdb_reader}))'''


def engine_probe(architecture):
    metadata = runtime_metadata(architecture)
    return ("legacy_duckdb_reader=" + repr(metadata["legacy_duckdb_reader"]) + "\n"
            + "required_loaded_crt=" + repr(metadata["required_loaded_crt"]) + "\n" + ENGINE_PROBE)


def run_json(arguments, root):
    completed = subprocess.run(arguments, cwd=root, capture_output=True, text=True, timeout=90, check=True)
    return json.loads(completed.stdout.strip().splitlines()[-1])


def verify_package_execution(root, architecture, allow_emulation=False, diagnostic_prefix=None):
    root = Path(root).resolve()
    host = native_process()
    if not allow_emulation:
        require_native(host, architecture)
    elif host["native_arch"] not in MACHINES:
        raise ValueError("The Windows verification host has an unsupported native architecture.")
    binaries = verify_binary_population(root, architecture)
    engine = run_json([str(root / "app/engine/python.exe"), "-B", "-c", engine_probe(architecture)], root)
    if diagnostic_prefix is not None:
        diagnostic_prefix = Path(diagnostic_prefix)
        diagnostic_prefix.parent.mkdir(parents=True, exist_ok=True)
        diagnostic_prefix.with_name(diagnostic_prefix.name + "-engine.json").write_text(json.dumps(engine, indent=2), encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="getittaxed-architecture-") as temporary:
        diagnostic = Path(temporary) / "launcher.json"
        try:
            subprocess.run([str(root / "GetItTaxed.Launcher.exe"), "--architecture", str(diagnostic)],
                           cwd=root, capture_output=True, text=True, timeout=30, check=True)
        finally:
            if diagnostic_prefix is not None:
                if diagnostic.is_file():
                    shutil.copyfile(diagnostic, diagnostic_prefix.with_name(diagnostic_prefix.name + "-launcher.json"))
                recovery = root / "update-recovery.log"
                if recovery.is_file():
                    shutil.copyfile(recovery, diagnostic_prefix.with_name(diagnostic_prefix.name + "-update-recovery.log"))
        launcher = json.loads(diagnostic.read_text(encoding="utf-8-sig"))
    mode = require_execution(engine, architecture, allow_emulation)
    launcher_mode = require_launcher_execution(launcher, architecture,
        pe_image((root / "GetItTaxed.Launcher.exe").read_bytes()), allow_emulation)
    for observed in (engine, launcher):
        if observed.get("native_arch") != host["native_arch"]:
            raise ValueError("The payload process and verification host reported different native machines.")
        if observed.get("payload_platform") != "win-" + architecture:
            raise ValueError("A running process reported a different payload architecture.")
    if engine["python_version"] != runtime_metadata(architecture)["python_version"]:
        raise ValueError("Bundled Python version differs from the pinned runtime.")
    return {"schema": 1, "passed": True, "platform": "win-" + architecture,
            "native_execution": mode == "native", "execution_mode": mode,
            "launcher_execution_mode": launcher_mode,
            "engine": engine, "launcher": launcher, "binaries": binaries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("host", "requirements", "prepare-runtime", "pe", "inspect-pe", "inspect-population", "crt-exclusions", "verify"))
    parser.add_argument("--architecture", choices=tuple(MACHINES), required=True)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--file", type=Path)
    parser.add_argument("--payload-root", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--requirements", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--allow-emulation", action="store_true", help="Verify explicit x64-on-ARM64 or x86-on-x64 compatibility; never label it native OS execution")
    args = parser.parse_args()
    if args.command == "host":
        result = native_process()
        result["execution_mode"] = require_execution(result, args.architecture, args.allow_emulation)
        result["native_execution"] = result["execution_mode"] == "native"
        if result["python_version"] != runtime_metadata(args.architecture)["python_version"]:
            raise ValueError("The Windows build gate requires the pinned native Python version.")
    elif args.command == "requirements":
        if not args.requirements or not args.output:
            parser.error("requirements requires --requirements and --output")
        selected, excluded = select_requirements(args.requirements, args.architecture)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(selected, encoding="utf-8")
        result = {"platform": "win-" + args.architecture, "excluded_legacy_dependencies": excluded,
                  "requirements_sha256": sha256_file(args.output),
                  "legacy_duckdb_reader": runtime_metadata(args.architecture)["legacy_duckdb_reader"]}
    elif args.command == "prepare-runtime":
        if not args.root:
            parser.error("prepare-runtime requires --root pointing at the bundled engine")
        result = prepare_engine(args.root, args.architecture)
    elif args.command in {"pe", "inspect-pe"}:
        if not args.file:
            parser.error("pe requires --file")
        if args.command == "pe":
            result = require_pe_architecture(args.file, args.architecture)
        else:
            result = pe_image(args.file.read_bytes())
            result["target_machine_matches"] = result["machine"] == MACHINES[args.architecture]
    elif args.command == "inspect-population":
        if not args.root:
            parser.error("inspect-population requires --root")
        result = import_population(args.root)
    elif args.command == "crt-exclusions":
        if not args.root:
            parser.error("crt-exclusions requires --root pointing at the Microsoft CRT directory")
        result = reviewed_crt_exclusions(args.root, args.architecture, args.payload_root)
    else:
        if not args.root:
            parser.error("verify requires --root pointing at a packaged or installed application")
        result = verify_package_execution(args.root, args.architecture, args.allow_emulation,
                                          args.evidence.with_suffix("") if args.evidence else None)
    if args.evidence:
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
