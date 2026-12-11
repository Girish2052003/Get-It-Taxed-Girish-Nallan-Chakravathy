#!/usr/bin/env python3
"""Build the pinned private UnRAR decoder and exercise its actual native bytes.

This is a release-build tool, never a runtime downloader. It uses only the
reviewed upstream source archive and ships the full licence/acknowledgements.
The engine resolves its fixed private decoder; no end-user PATH is involved.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from getittaxed.architecture import architecture_info, binary_identity, matching_environment

VERSION = "7.3.2"
UPSTREAM_VERSION = "7.30 beta 2"
SOURCE_URL = "https://www.rarlab.com/rar/unrarsrc-7.3.2.tar.gz"
SOURCE_BYTES = 281897
SOURCE_SHA256 = "f61a1160d6e2ebbda2ad353c8e82f62ab4312f97fde23c6c2c982d25e0014f99"
RELEASE_TARGETS = {"win-x86", "win-x64", "win-arm64", "linux-x64", "linux-arm64"}
DIAGNOSTIC_TARGETS = {"osx-x64", "osx-arm64", "linux-arm32"}
FIXTURE = ROOT / "engine/tests/fixtures/archives/rar5-crc.rar"
FIXTURE_SHA256 = "9e42359428fe8d6c364536a3fe2ff4b705b4af63dfe0f56bd5cac8d042abd803"
MEMBER_SHA256 = "2eaebb4c18cdef7f20089f8a2fa3475bc59c2a193f66e2f1513609a4bef13e22"


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_bytes(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size != SOURCE_BYTES:
        raise ValueError("The UnRAR source is not the exact pinned regular archive.")
    with path.open("rb") as source:
        payload = source.read(SOURCE_BYTES + 1)
    if len(payload) != SOURCE_BYTES or hashlib.sha256(payload).hexdigest() != SOURCE_SHA256:
        raise ValueError("The UnRAR source failed its pinned size/hash check.")
    return payload


def download_source(cache):
    cache = Path(cache)
    if cache.is_symlink():
        raise ValueError("The source cache cannot be a symbolic link.")
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / "unrarsrc-7.3.2.tar.gz"
    if not path.exists():
        descriptor, name = tempfile.mkstemp(prefix=".unrar-source-", dir=cache)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as target, urllib.request.urlopen(SOURCE_URL, timeout=30) as source:
                location = urllib.parse.urlsplit(source.geturl())
                if (location.scheme != "https" or location.hostname not in {"www.rarlab.com", "rarlab.com"}
                        or location.username or location.password or location.port not in {None, 443}):
                    raise ValueError("The pinned source download left the publisher's HTTPS origin.")
                total = 0
                while block := source.read(65536):
                    total += len(block)
                    if total > SOURCE_BYTES:
                        raise ValueError("The source download exceeds its pinned size.")
                    target.write(block)
            source_bytes(temporary)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    source_bytes(path)
    return path


def extract_source(payload, destination):
    """Materialize bounded regular source files; never use archive path extraction."""
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError("Source extraction requires a fresh build directory.")
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        seen, entries, total = set(), [], 0
        for item in archive:
            name = item.name.rstrip("/") if item.isdir() else item.name
            parts = name.split("/")
            if (not name or PurePosixPath(name).is_absolute() or parts[0] != "unrar"
                    or any(part in {"", ".", ".."} for part in parts)
                    or any(character in name for character in "\\:\x00")
                    or any(ord(character) < 32 for character in name)
                    or len(parts) > 3 or len(name) > 256 or name.casefold() in seen
                    or not (item.isdir() or item.isreg()) or not 0 <= item.size <= 2 * 1024**2):
                raise ValueError("The source archive has an unsafe member or duplicate path.")
            seen.add(name.casefold())
            total += item.size
            if len(seen) > 1024 or total > 32 * 1024**2:
                raise ValueError("The source archive exceeds its bounded population.")
            entries.append((item, parts))
        kinds = {"/".join(parts).casefold(): item.isdir() for item, parts in entries}
        if any(kinds.get("/".join(parts[:index]).casefold()) is False
               for _, parts in entries for index in range(1, len(parts))):
            raise ValueError("The source archive places a member below an ordinary file.")
        for item, parts in entries:
            target = destination.joinpath(*parts)
            if item.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(item) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, 65536)
                target.chmod(0o644)
    source = destination / "unrar"
    for required in ("license.txt", "acknow.txt", "readme.txt", "makefile", "UnRAR.vcxproj", "version.hpp", "rar.cpp"):
        if not (source / required).is_file():
            raise ValueError("The pinned source population is incomplete.")
    version = (source / "version.hpp").read_text(encoding="ascii")
    for name, value in (("MAJOR", 7), ("MINOR", 30), ("BETA", 2)):
        if not re.search(r"^#define\s+RARVER_" + name + r"\s+" + str(value) + r"\s*$", version, re.MULTILINE):
            raise ValueError("The source version differs from the reviewed upstream beta.")
    return source


def require_host(target, *, allow_compatibility_host=False):
    info = architecture_info()
    compatible = (allow_compatibility_host and target == "win-x86" and info.get("system") == "Windows"
                  and info.get("native_arch") == "x64" and info.get("process_arch") == "x86"
                  and info.get("emulated") is True)
    if not compatible and not matching_environment(info, target, allow_preparation=True):
        raise ValueError("Decoder acceptance needs the matching measured execution environment, not a foreign cross-build.")
    return info


def windows_environment(target, host):
    """Select the installed MSVC developer environment without changing the user shell."""
    architecture = target.split("-")[1]
    requested = {"x86": "x86", "x64": "x64", "arm64": "arm64"}[architecture]
    current = os.environ.get("VSCMD_ARG_TGT_ARCH", "").lower()
    if current == requested and shutil.which("cl.exe"):
        environment = dict(os.environ)
    else:
        installations = []
        if os.environ.get("VSINSTALLDIR"):
            installations.append(Path(os.environ["VSINSTALLDIR"]))
        program_files = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles")
        finder = Path(program_files or "") / "Microsoft Visual Studio/Installer/vswhere.exe"
        if finder.is_file():
            found = subprocess.run([str(finder), "-products", "*", "-property", "installationPath"],
                                   check=True, capture_output=True, text=True, timeout=30)
            installations.extend(Path(value.strip()) for value in found.stdout.splitlines() if value.strip())
        setup = next((path / "VC/Auxiliary/Build/vcvarsall.bat" for path in installations
                      if (path / "VC/Auxiliary/Build/vcvarsall.bat").is_file()), None)
        if setup is None or any(character in str(setup) for character in '%!&|<>^"\r\n'):
            raise ValueError("The build machine needs the matching installed Microsoft C++ build tools.")
        argument = ("amd64_x86" if architecture == "x86" and host["native_arch"] == "x64"
                    else {"x86": "x86", "x64": "amd64", "arm64": "arm64"}[architecture])
        processor = os.environ.get("COMSPEC", "cmd.exe")
        if not processor or any(character in processor for character in '%!&|<>^"\r\n'):
            raise ValueError("The Windows command processor path is invalid.")
        # cmd.exe consumes shell syntax, not the C runtime quoting used by
        # subprocess.list2cmdline. Pass the exact command line so /s removes
        # only its outer quotes and preserves the spaced batch-file path.
        command = f'"{processor}" /d /s /v:off /c "call "{setup}" {argument} >nul && set"'
        try:
            result = subprocess.run(command, executable=processor, check=True,
                                    capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            # Failure output can contain the developer shell's environment.
            raise ValueError("The installed Microsoft C++ developer environment could not be initialized.") from None
        # Developer-shell output stays in memory; no environment values enter
        # the public build receipt or command log.
        environment = dict(os.environ)
        for line in result.stdout.splitlines():
            name, marker, value = line.partition("=")
            if marker and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9()]*", name):
                environment[name.upper()] = value
    for name in ("CL", "_CL_", "LINK"):
        environment.pop(name, None)
    if not shutil.which("cl.exe", path=environment.get("PATH", environment.get("Path", ""))):
        raise ValueError("The selected Microsoft C++ compiler is unavailable.")
    return environment


def windows_command(source, architecture, jobs):
    # Read only the compile-file inventory; do not invoke the old upstream
    # v140_xp project or import any external build targets.
    project = ET.parse(Path(source) / "UnRAR.vcxproj")
    sources = [node.get("Include") for node in project.iter("{http://schemas.microsoft.com/developer/msbuild/2003}ClCompile")
               if node.get("Include")]
    if (len(sources) != len(set(sources)) or not 40 <= len(sources) <= 80 or "rar.cpp" not in sources
            or any(not re.fullmatch(r"[A-Za-z0-9_]+\.cpp", name) or not (Path(source) / name).is_file() for name in sources)):
        raise ValueError("The Windows source inventory is not a finite regular-file list.")
    return ["cl.exe", "/nologo", "/O2", "/MT", "/EHsc", "/GR-", "/DUNRAR", "/D_CRT_SECURE_NO_WARNINGS",
            "/W3", "/wd4996", "/MP" + str(jobs), "/Foobj\\", "/Feunrar.exe",
            *(["/Gz", "/arch:IA32"] if architecture == "x86" else []), *sources,
            "/link", "/SUBSYSTEM:CONSOLE", "/INCREMENTAL:NO", "/OPT:REF", "/OPT:ICF",
            "/MACHINE:" + {"x86": "X86", "x64": "X64", "arm64": "ARM64"}[architecture],
            "kernel32.lib", "user32.lib", "advapi32.lib", "shell32.lib", "ole32.lib", "oleaut32.lib", "uuid.lib"]


def compile_source(source, target, jobs, host):
    if target.startswith("win-"):
        environment = windows_environment(target, host)
        compiler = shutil.which("cl.exe", path=environment.get("PATH", environment.get("Path", "")))
        if not compiler:
            raise ValueError("The selected Microsoft C++ compiler is unavailable.")
        command = windows_command(source, target.split("-")[1], jobs)
        # Windows CreateProcess resolves a bare name before applying the child
        # environment. Use the compiler found in the selected developer PATH,
        # not a parent-shell compiler or an executable in the source directory.
        command[0] = str(Path(compiler).absolute())
        (source / "obj").mkdir()
        subprocess.run(command, cwd=source, env=environment, check=True, timeout=900)
        return source / "unrar.exe"
    compiler = shutil.which("c++")
    make = shutil.which("make")
    if not compiler or not make:
        raise ValueError("The release build machine needs its native C++ compiler and make.")
    command = [make, "-j" + str(jobs), "unrar", "CXX=" + compiler,
               "CXXFLAGS=-O2 -std=c++11 -Wno-switch -Wno-dangling-else", "CPPFLAGS=",
               "DEFINES=-D_FILE_OFFSET_BITS=64 -D_LARGEFILE_SOURCE -DRAR_SMP", "LDFLAGS=-pthread", "LIBS="]
    subprocess.run(command, cwd=source, check=True, timeout=900)
    return source / "unrar"


def verify_decoder(binary, target):
    form, architectures = binary_identity(binary, allow_preparation=target == "linux-arm32")
    wanted_form = "PE" if target.startswith("win-") else "ELF" if target.startswith("linux-") else "Mach-O"
    if form != wanted_form or architectures != {target.split("-")[1]}:
        raise ValueError("The compiled archive decoder is not the exact requested native architecture.")
    help_result = subprocess.run([str(binary), "-?"], check=True, capture_output=True, timeout=20)
    banner = next((line.strip() for line in help_result.stdout.decode("utf-8", errors="replace").splitlines() if line.strip()), "")
    # The pinned cmdmix.cpp appends raros.hpp's exact _WIN_ARSTR on Windows.
    # Check that suffix against the independently measured binary target.
    suffix = {"win-x86": " x86", "win-x64": " x64", "win-arm64": " ARM64"}.get(target, "")
    expected = "UNRAR " + UPSTREAM_VERSION + suffix + " freeware"
    if banner != expected and not banner.startswith(expected + " "):
        raise ValueError("The executed decoder did not identify the pinned upstream version.")
    if FIXTURE.is_symlink() or sha256(FIXTURE) != FIXTURE_SHA256:
        raise ValueError("The committed compressed acceptance fixture has changed.")
    tested = []
    for member in ("stest1.txt", "stest2.txt"):
        result = subprocess.run([str(binary), "p", "-inul", "-cfg-", "-@-", "-p-", "-limm256m", "-limt300",
                                 "--", str(FIXTURE), member], check=True, capture_output=True, timeout=20)
        digest = hashlib.sha256(result.stdout).hexdigest()
        if len(result.stdout) != 2048 or digest != MEMBER_SHA256:
            raise ValueError("The native decoder returned different fixture bytes.")
        tested.append({"member": member, "bytes": len(result.stdout), "sha256": digest,
                       "compressed": member == "stest1.txt"})
    return {"format": form, "architectures": sorted(architectures), "help_banner": banner,
            "fixture_sha256": FIXTURE_SHA256, "members": tested}


def build_decoder(engine_dir, target, *, archive=None, cache=None, jobs=2, allow_compatibility_host=False):
    if target not in RELEASE_TARGETS | DIAGNOSTIC_TARGETS or type(jobs) is not int or not 1 <= jobs <= 32:
        raise ValueError("Unsupported decoder build target or worker count.")
    start = time.monotonic()
    host = require_host(target, allow_compatibility_host=allow_compatibility_host)
    cache = Path(cache or ROOT / "artifacts/archive-decoder-cache").resolve()
    selected = Path(archive) if archive else download_source(cache)
    payload = source_bytes(selected)
    engine_dir = Path(engine_dir).absolute()
    if any(path.is_symlink() for path in (engine_dir, *engine_dir.parents)):
        raise ValueError("The private decoder destination cannot traverse a symbolic link.")
    engine_dir.mkdir(parents=True, exist_ok=True)
    directory = engine_dir / "tools"
    if directory.is_symlink():
        raise ValueError("The private decoder directory cannot be a symbolic link.")
    directory.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="unrar-build-") as temporary:
        source = extract_source(payload, Path(temporary) / "source")
        binary = compile_source(source, target, jobs, host)
        observed = verify_decoder(binary, target)
        metadata = {"schema_version": 1, "version": VERSION, "upstream_version": UPSTREAM_VERSION,
                    "binary_sha256": sha256(binary), "source_sha256": SOURCE_SHA256, "source_url": SOURCE_URL,
                    "platform": target, "licence": "UNRAR-LICENSE.txt", "acknowledgements": "UNRAR-ACKNOWLEDGEMENTS.txt"}
        # Publish only tested bytes; decoder.json is the last commit marker.
        destination = directory / binary.name
        for source_file, name in ((binary, binary.name), (source / "license.txt", metadata["licence"]),
                                  (source / "acknow.txt", metadata["acknowledgements"])):
            descriptor, path = tempfile.mkstemp(prefix=".decoder-", dir=directory)
            os.close(descriptor)
            pending = Path(path)
            try:
                shutil.copyfile(source_file, pending)
                pending.chmod(0o755 if source_file == binary else 0o644)
                os.replace(pending, directory / name)
            finally:
                pending.unlink(missing_ok=True)
        if sha256(destination) != metadata["binary_sha256"]:
            raise ValueError("The installed decoder differs from the exercised build.")
        descriptor, path = tempfile.mkstemp(prefix=".decoder-manifest-", dir=directory)
        pending = Path(path)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                output.write(json.dumps(metadata, indent=2, sort_keys=True) + "\n")
            pending.chmod(0o644)
            os.replace(pending, directory / "decoder.json")
        finally:
            pending.unlink(missing_ok=True)
    return {"schema_version": 1, "status": "built_and_tested", "decoder": metadata,
            "builder_sha256": sha256(__file__), "host": host,
            "execution_mode": "compatibility_host" if host.get("emulated") else "matching_process_abi",
            "release_target": target in RELEASE_TARGETS, "native_observations": observed,
            "elapsed_seconds": round(time.monotonic() - start, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-dir", type=Path, required=True)
    parser.add_argument("--platform", choices=sorted(RELEASE_TARGETS | DIAGNOSTIC_TARGETS), required=True)
    parser.add_argument("--source-archive", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--allow-compatibility-host", action="store_true")
    parser.add_argument("--evidence", type=Path)
    arguments = parser.parse_args()
    receipt = build_decoder(arguments.engine_dir, arguments.platform, archive=arguments.source_archive,
                            cache=arguments.cache, jobs=arguments.jobs,
                            allow_compatibility_host=arguments.allow_compatibility_host)
    serialized = json.dumps(receipt, indent=2, sort_keys=True) + "\n"
    if arguments.evidence:
        arguments.evidence.parent.mkdir(parents=True, exist_ok=True)
        arguments.evidence.write_text(serialized, encoding="utf-8")
    print(serialized, end="")


if __name__ == "__main__":
    main()
