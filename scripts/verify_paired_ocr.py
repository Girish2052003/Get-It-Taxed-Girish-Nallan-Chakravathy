"""Verify reviewed scan actions using real local Tesseract and a synthetic PNG.

The default path only uses already installed tools. The explicit hosted option
builds the approved backend in a disposable Windows job. It never ships the
backend in the app, changes the product tool lookup or reuses a user's profile.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from engine.tests.test_paired_ocr import checksum, exercise, require
from getittaxed import __version__, source_ocr
from getittaxed.architecture import architecture_info, binary_identity


# The pinned Microsoft port checks Tesseract source SHA-512 and includes the
# Windows ARM64 compiler patch. Only the core CLI and local raster readers run.
PORTS = "128b6e2fda15c95abecae4d5185bdb97510e2903"
OCR_VERSION = "5.5.5"
LANGUAGE_REVISION = "87416418657359cb625c412a48b6e1d6d41c29bd"
LANGUAGE_SHA256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
LANGUAGE_URL = f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{LANGUAGE_REVISION}/eng.traineddata"


def build(root, architecture, receipt):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "VCPKG_ROOT": str(root),
           "VCPKG_DISABLE_METRICS": "1", "VCPKG_DOWNLOADS": str(root / "downloads"),
           "VCPKG_BINARY_SOURCES": "clear"}

    def run(*command):
        subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL, check=True, timeout=2400)

    receipt["stage"] = "checkout"
    run("git", "init", "--quiet")
    run("git", "fetch", "--depth=1", "--no-tags", "https://github.com/microsoft/vcpkg.git", PORTS)
    run("git", "checkout", "--detach", PORTS)
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    require(actual == PORTS, "Microsoft vcpkg source checkout does not match the pinned commit.")
    port = root / "ports" / "tesseract"
    require(json.loads((port / "vcpkg.json").read_text(encoding="utf-8"))["version"] == OCR_VERSION
            and (port / "fix-arm64-windows.patch").is_file(), "Unexpected Tesseract port.")
    receipt["backend"] = {"ports_repository": "https://github.com/microsoft/vcpkg", "commit": actual,
        "version": OCR_VERSION, "port_sha256": checksum(port / "portfile.cmake"),
        "language_url": LANGUAGE_URL, "language_sha256": LANGUAGE_SHA256}
    receipt["stage"] = "native_build"
    run(str(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"),
        "/d", "/c", "bootstrap-vcpkg.bat", "-disableMetrics")
    triplet = architecture + "-windows"
    overlay = root / "release-triplets"
    overlay.mkdir()
    triplet_file = triplet + ".cmake"
    contents = (root / "triplets" / triplet_file).read_text(encoding="utf-8")
    (overlay / triplet_file).write_text(contents + "\nset(VCPKG_BUILD_TYPE release)\n", encoding="utf-8")
    run(str(root / "vcpkg.exe"), "install", "tesseract[core]:" + triplet,
        "--overlay-triplets=" + str(overlay), "--clean-after-build", "--disable-metrics")
    installed = root / "installed" / triplet
    tools = installed / "tools" / "tesseract"
    files = {"tesseract.exe": tools / "tesseract.exe"}
    for folder in (tools, installed / "bin"):
        for dll in folder.glob("*.dll"):
            existing = files.setdefault(dll.name.casefold(), dll)
            require(checksum(existing) == checksum(dll), "Conflicting DLLs in the native build.")
    for path in files.values():
        require(binary_identity(path) == ("PE", {architecture}), "Non-native binary in the OCR build.")
    receipt["backend"]["files"] = {name: checksum(path) for name, path in files.items()}
    language = root / "eng.traineddata"
    with urllib.request.urlopen(LANGUAGE_URL, timeout=60) as response:
        require(response.geturl() == LANGUAGE_URL, "Unexpected language data redirect.")
        language.write_bytes(response.read(8 * 1024**2))
    require(checksum(language) == LANGUAGE_SHA256, "The English recognition data differs from its pin.")
    return files, language


@contextmanager
def hosted_backend(architecture, receipt):
    host = architecture_info()
    require(os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("OCR_RUNNER_ENVIRONMENT") == "github-hosted"
            and os.environ.get("RUNNER_OS") == "Windows"
            and host["native_arch"] == host["process_arch"] == architecture
            and host["emulated"] is False, "Setup requires a disposable native GitHub-hosted Windows job.")
    folder = ctypes.create_unicode_buffer(260)
    require(ctypes.windll.shell32.SHGetFolderPathW(None, 38, None, 0, folder) == 0,
            "Cannot locate native Program Files.")
    destination = Path(folder.value) / "Tesseract-OCR"
    require(not os.path.lexists(destination), "Refusing to alter an existing OCR installation.")
    with tempfile.TemporaryDirectory(prefix="ocr-", dir=os.environ["RUNNER_TEMP"]) as temp:
        files, language = build(Path(temp).resolve(), architecture, receipt)
        # The product deliberately permits only a fixed system tool directory.
        # Create it exclusively on this runner. Nothing is installed in PATH.
        destination.mkdir(exist_ok=False)
        try:
            for name, path in files.items():
                shutil.copyfile(path, destination / name)
                require(checksum(destination / name) == receipt["backend"]["files"][name],
                        "A native OCR binary changed during staging.")
            data = destination / "tessdata"
            data.mkdir()
            shutil.copyfile(language, data / language.name)
            require(checksum(data / language.name) == LANGUAGE_SHA256,
                    "The language file changed during staging.")
            require(source_ocr._tool("tesseract") == destination / "tesseract.exe",
                    "The product did not accept the staged tool through normal discovery.")
            yield
        finally:
            shutil.rmtree(destination)
            receipt["temporary_backend_removed"] = not os.path.lexists(destination)
            require(receipt["temporary_backend_removed"], "Temporary OCR installation remains.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--hosted-native-ocr", choices=("x64", "arm64"),
                        help="Provision only on a separate disposable GitHub-hosted Windows runner.")
    args = parser.parse_args()
    started = time.monotonic()
    receipt = {"schema": 1, "passed": False, "stage": "preflight", "version": __version__,
               "started_at": datetime.now(timezone.utc).isoformat(),
               "kind": "Control.call with local system Tesseract and a known synthetic amount",
               "chatgpt_ui_tested": False, "customer_data_used": False, "financial_acceptance": False}
    try:
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        if args.hosted_native_ocr:
            require(head == os.environ.get("GITHUB_SHA"), "Unexpected source revision.")
        receipt["run"] = os.environ.get("GITHUB_RUN_ID")
        receipt["code_identity"] = {"git_head": head, "test_sha256": checksum(
            ROOT / "engine" / "tests" / "test_paired_ocr.py")}
        host = architecture_info()
        receipt.update(platform=host["native_platform"], process_arch=host["process_arch"],
                       native_arch=host["native_arch"], emulated=host["emulated"])
        backend = hosted_backend(args.hosted_native_ocr, receipt) if args.hosted_native_ocr else nullcontext()
        with backend, tempfile.TemporaryDirectory(prefix="scan-case-") as work:
            tool = source_ocr._tool("tesseract")
            require(tool is not None, "A working approved local OCR installation is required.")
            kind, architectures = binary_identity(tool)
            require(architectures == {host["native_arch"]} and host["native_arch"] == host["process_arch"]
                    and host["emulated"] is not True, "Host, process and OCR executable must match.")
            if host["system"] == "Windows":
                require(kind == "PE" and host["emulated"] is False, "Native Windows execution unproven.")
            version = subprocess.check_output([str(tool), "--version"], cwd=work, timeout=15,
                                              stderr=subprocess.STDOUT).decode("utf-8").splitlines()[0]
            if args.hosted_native_ocr:
                require(re.search(r"^tesseract\s+v?" + re.escape(OCR_VERSION) + r"\b", version, re.IGNORECASE),
                        "Unexpected Tesseract version.")
            receipt["executable"] = dict(sha256=checksum(tool), format=kind, version=version,
                                         architecture=host["native_arch"])
            exercise(Path(work).resolve(), receipt, required=True)
            require(set(receipt["verified"]) == {"workspace.ocr.inspect", "workspace.ocr.confirm"}
                    and receipt["denied"] == ["unconfirmed", "stale_review"]
                    and receipt["verified"]["workspace.ocr.inspect"]["engines"]["tesseract"] ==
                    receipt["executable"]["sha256"], "Missing native OCR postconditions.")
        receipt.update(stage="complete", passed=True)
    except Exception as exc:
        receipt.update(error_type=type(exc).__name__)
    finally:
        receipt["elapsed_seconds"] = round(time.monotonic() - started, 2)
        receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(receipt, sort_keys=True, indent=2, ensure_ascii=False)
        args.evidence.write_text(encoded + "\n", encoding="utf-8")
        print(encoded)
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
