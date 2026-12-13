"""Offline OCR with review of all words, including high-confidence financial amounts.

Only system-installed tools in fixed application directories are used. A scan
never implicitly enters the audit. Reviewers explicitly release a new JSONL
word ledger, with the original content, corrections and source coordinates.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal

from .paths import normalize_system_path

MAX_SOURCE = 32 * 1024**2
MAX_PIXELS = 25000000
MAX_PAGES = 100
MAX_WORDS = 100000
MAX_TSV = 8 * 1024**2


def _tool(name):
    if name not in ("tesseract", "pdfinfo", "pdftoppm"):
        raise ValueError("Unsupported OCR tool.")
    if os.name == "nt":
        import ctypes
        folder = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 38, None, 0, folder):
            return None
        root = Path(folder.value)
        directories = ([root / "Tesseract-OCR"] if name == "tesseract" else
                       [root / "poppler" / "Library" / "bin", root / "poppler" / "bin"])
        name += ".exe"
    else:
        directories = [Path("/usr/bin"), Path("/usr/local/bin")]
    for directory in directories:
        path = directory / name
        if not path.is_file() or not os.access(path, os.X_OK):
            continue
        chain = (path, *path.parents)
        if any(p.is_symlink() or p.is_junction() for p in chain):
            continue
        if os.name != "nt" and any(p.stat().st_mode & 0o022 or (p.parent != p and os.access(p, os.W_OK)) for p in chain):
            continue
        return path
    return None


def capabilities():
    tools = {name: _tool(name) is not None for name in ("tesseract", "pdfinfo", "pdftoppm")}
    return {"images": tools["tesseract"], "pdf": all(tools.values()), "tools": tools,
            "detail": "Single PNG/JPEG scans require local Tesseract with language data. "
                      "PDF also requires Poppler pdfinfo and pdftoppm. Tools must be in system bin or "
                      "Program Files. Up to 32 MiB, 25 million pixels per image, 100 pages and 100000 words. "
                      "Compare every page and amount with the original before releasing a reviewed .jsonl ledger."}


def _parse(tsv, page, threshold):
    lines = tsv.decode("utf-8-sig").splitlines()
    if not lines or lines[0].split("\t") != (
            "level page_num block_num par_num line_num word_num left top width height conf text".split()):
        raise ValueError("Unknown Tesseract TSV contract.")
    words = []
    line = 0
    previous = None
    for raw in lines[1:]:
        fields = raw.split("\t")
        if len(fields) != 12:
            raise ValueError("Malformed OCR response.")
        if fields[0] != "5":
            continue
        if fields[1] != "1":
            raise ValueError("An input raster must contain a single page.")
        key = fields[2:5]
        if key != previous:
            line += 1
            previous = key
        x, y, w, h = map(int, fields[6:10])
        token = fields[11]
        if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,8})?", fields[10]):
            raise ValueError("Invalid OCR confidence.")
        confidence = Decimal(fields[10])
        if not token.strip() or len(token) > 1024 or confidence > 100 or min(x, y) < 0 or min(w, h) <= 0:
            raise ValueError("Invalid OCR word or region.")
        amount = any(c.isnumeric() or c in "$€£¥₹" for c in token)
        uncertain = confidence < threshold
        words.append(dict(id=f"{page}.{len(words)+1}", page=page, line=line, text=token,
                          left=x, top=y, width=w, height=h, confidence=str(confidence),
                          amount=amount, uncertain=uncertain, review_required=amount or uncertain))
    if not words:
        raise ValueError(f"No words recognized on page {page}. Check the image or language.")
    return words


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _dimensions(path):
    data = path.read_bytes()
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 33 and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        if b"acTL" in data:
            raise ValueError("Convert animated images to individual pages first.")
    elif data.startswith(b"\xff\xd8"):
        index = 2
        while index + 9 <= len(data):
            if data[index] != 255 or data[index+1] == 218:
                raise ValueError("Unsupported JPEG scan.")
            segment = int.from_bytes(data[index+2:index+4], "big")
            if segment < 2:
                raise ValueError("Invalid JPEG segment.")
            if data[index+1] in (192, 193, 194) and segment >= 8:
                height, width = struct.unpack(">HH", data[index+5:index+9])
                break
            index += segment + 2
        else:
            raise ValueError("Missing JPEG image dimensions.")
    else:
        raise ValueError("Supply a single valid PNG or JPEG scan.")
    if min(width, height) <= 0 or width * height > MAX_PIXELS:
        raise ValueError("Invalid image size or image exceeds the 25 million pixel budget.")
    return width, height


def _invoke(tool, args, folder, deadline, limit=MAX_TSV):
    # No shell, PATH lookup, user-supplied executable, environment language
    # search paths, native model downloads or inherited stdin.
    environment = {"LANG": "C", "LC_ALL": "C", "OMP_THREAD_LIMIT": "1",
                   "TEMP": str(folder), "TMP": str(folder), "TMPDIR": str(folder)}
    if os.name == "nt":
        environment["SystemRoot"] = os.environ["SystemRoot"]
    with tempfile.TemporaryFile(dir=folder) as output:
        with subprocess.Popen([str(tool), *args], cwd=folder, env=environment,
                              stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            try:
                while process.poll() is None:
                    if time.monotonic() > deadline or os.fstat(output.fileno()).st_size > limit:
                        raise ValueError("OCR exceeded its time or output budget. Partition the scan.")
                    try:
                        process.wait(timeout=.05)
                    except subprocess.TimeoutExpired:
                        pass
                if process.returncode:
                    raise ValueError(f"{tool.name} could not decode the scan. Verify language data and document integrity.")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        output.seek(0)
        data = output.read(limit+1)
        if len(data) > limit:
            raise ValueError("OCR tool output exceeds the permitted size.")
        return data


def _local(raw):
    if not isinstance(raw, (str, Path)) or not str(raw).strip() or str(raw).startswith(("//", "\\\\")):
        raise ValueError("Select a local scan or output file.")
    path = normalize_system_path(raw)
    if os.name == "nt" and (path.is_reserved() or ":" in str(path)[len(path.drive):]):
        raise ValueError("Unsupported local file path.")
    if any(p.is_symlink() or p.is_junction() for p in (path, *path.parents)):
        raise ValueError("Use the original file and directory, not links.")
    return path


def inspect_scan(params):
    """Recognize private copies. Redo OCR on confirmation to bind recognition, bytes and settings."""
    from .sources import _snapshot
    source = _local(params.get("source"))
    if source.suffix.lower() not in {".png", ".jpg", ".jpeg", ".pdf"}:
        raise ValueError("Choose a PNG, JPEG or PDF.")
    details = source.lstat()
    if not stat.S_ISREG(details.st_mode) or not 0 < details.st_size <= MAX_SOURCE:
        raise ValueError("Supply a regular scan up to 32 MiB.")
    language, threshold = params.get("language", "eng"), params.get("min_confidence", 90)
    if not isinstance(language, str) or not re.fullmatch(r"[a-zA-Z0-9_]{2,32}(?:\+[a-zA-Z0-9_]{2,32}){0,7}", language):
        raise ValueError("Use installed language codes such as eng or eng+tam.")
    if type(threshold) is not int or not 0 <= threshold <= 100:
        raise ValueError("Use a whole confidence threshold from 0 to 100.")
    pdf = source.suffix.lower() == ".pdf"
    tools = {}
    for name in (("tesseract", "pdfinfo", "pdftoppm") if pdf else ("tesseract",)):
        executable = _tool(name)
        if executable is None:
            raise ValueError(f"Local {name} unavailable. " + capabilities()["detail"])
        tools[name] = executable
    tool_hashes = {}
    for name, tool in tools.items():
        with tool.open("rb") as stream:
            tool_hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    deadline = time.monotonic() + 180
    with tempfile.TemporaryDirectory(prefix="git-ocr-") as directory:
        folder = Path(directory)
        source_hash, snapshot = _snapshot(source, folder)
        if snapshot.stat().st_size > MAX_SOURCE:
            raise ValueError("The scan changed or exceeded the source budget.")
        pages = 1
        if pdf:
            with snapshot.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    raise ValueError("The selected file is not a PDF.")
            info = _invoke(tools["pdfinfo"], [str(snapshot)], folder, deadline)
            counts = re.findall(rb"^Pages:\s*(\d+)\s*$", info, re.M)
            if len(counts) != 1 or not 1 <= int(counts[0]) <= MAX_PAGES:
                raise ValueError("Unable to establish a valid PDF population of up to 100 pages.")
            pages = int(counts[0])
        words, rasters = [], []
        tsv_bytes = 0
        for page in range(1, pages + 1):
            image = snapshot
            if pdf:
                image = folder / "page.png"
                image.write_bytes(_invoke(tools["pdftoppm"],
                    ["-q", "-f", str(page), "-l", str(page), "-singlefile", "-scale-to", "2600",
                     "-png", str(snapshot)], folder, deadline, MAX_SOURCE))
            width, height = _dimensions(image)
            with image.open("rb") as stream:
                checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            rasters.append({"page": page, "width": width, "height": height, "sha256": checksum})
            tsv = _invoke(tools["tesseract"], [str(image), "stdout", "-l", language,
                          "--psm", "6", "-c", "tessedit_create_tsv=1"], folder, deadline)
            tsv_bytes += len(tsv)
            if tsv_bytes > MAX_SOURCE:
                raise ValueError("The complete OCR transcript exceeds 32 MiB. Partition the document.")
            detected = _parse(tsv, page, threshold)
            if any(w["left"] + w["width"] > width or w["top"] + w["height"] > height for w in detected):
                raise ValueError("OCR produced an out-of-page region.")
            if len(words) + len(detected) > MAX_WORDS:
                raise ValueError("More than 100,000 words. Partition the scan into smaller documents.")
            words.extend(detected)
        with source.open("rb") as original:
            if hashlib.file_digest(original, "sha256").hexdigest() != source_hash:
                raise ValueError("Scan changed during recognition.")
    flags = sum(item["review_required"] for item in words)
    packet = dict(version=1, source=str(source), source_sha256=source_hash, engines=tool_hashes,
                  language=language, min_confidence=threshold, pages=pages, rasters=rasters, words=words)
    return {**packet, "status": "review_required", "review_sha256": _hash(packet),
            "summary": f"{len(words)} words on {pages} page(s). {flags} numbers or uncertain words flagged. "
                       "Compare every line and amount with the original. No evidence is released yet."}


def confirm_scan(params):
    """Publish only a fresh, explicitly acknowledged and content-bound word ledger."""
    if params.get("confirmed") is not True or not isinstance(params.get("review_sha256"), str):
        raise ValueError("Review and explicitly confirm every word and amount first.")
    target = _local(params.get("export_path"))
    if target.suffix.lower() != ".jsonl" or not target.parent.is_dir() or os.path.lexists(target):
        raise ValueError("Choose a new .jsonl evidence file in an existing folder.")
    review = inspect_scan(params)
    if review["review_sha256"] != params["review_sha256"]:
        raise ValueError("OCR review changed. Review the current document before exporting.")
    changes = params.get("corrections", {})
    ids = {w["id"] for w in review["words"]}
    if (not isinstance(changes, dict) or set(changes) - ids or any(
            not isinstance(word, str) or not word.strip() or len(word) > 1024 or
            not word.isprintable() for word in changes.values())):
        raise ValueError("Use one nonempty correction for each selected word ID.")
    approved = datetime.now(timezone.utc).isoformat()
    commitment = _hash([review["review_sha256"], changes, approved])
    def records():
        for word in review["words"]:
            raster = review["rasters"][word["page"] - 1]
            yield {**word, "original_text": word["text"], "text": changes.get(word["id"], word["text"]),
                   "corrected": word["id"] in changes, "confirmed": True, "confirmed_utc": approved,
                   "source_path": review["source"], "source_sha256": review["source_sha256"],
                   "review_sha256": review["review_sha256"], "confirmation_sha256": commitment,
                   "language": review["language"], "min_confidence": review["min_confidence"],
                   "raster_sha256": raster["sha256"], "raster_width": raster["width"], "raster_height": raster["height"],
                   "tesseract_sha256": review["engines"]["tesseract"],
                   "pdfinfo_sha256": review["engines"].get("pdfinfo"),
                   "pdftoppm_sha256": review["engines"].get("pdftoppm")}
    handle, staging = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as output:
            for record in records():
                output.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
        with open(staging, "rb") as check:
            digest = hashlib.sha256()
            for actual, expected in zip(check, records(), strict=True):
                if json.loads(actual) != expected:
                    raise ValueError("OCR evidence failed readback.")
                digest.update(actual)
        os.link(staging, target)
    finally:
        Path(staging).unlink(missing_ok=True)
    total = len(ids)
    return dict(status="confirmed", export_path=str(target), export_sha256=digest.hexdigest(),
                rows=total, summary=f"Exported {total} reviewed words including {len(changes)} corrections.")
