"""Read a synthetic raster and independently check the released word ledger."""
from __future__ import annotations

from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from getittaxed import source_ocr
from getittaxed.control_service import Control, ToolError
from getittaxed.service import Application
from scripts.measure_control_coverage import verified


AMOUNT = "123.45"
WIDTH, HEIGHT = 380, 140


def scan():
    """Draw the printed amount in grayscale. No fonts, embedded text or client input."""
    glyphs = {
        "1": [(7, 17), (22, 4), (22, 68), None, (8, 68), (36, 68)],
        "2": [(5, 15), (10, 8), (18, 4), (27, 4), (35, 9), (39, 17), (38, 26),
              (32, 35), (5, 68), (40, 68)],
        "3": [(5, 11), (12, 6), (19, 4), (27, 4), (35, 8), (39, 15), (39, 22), (35, 30),
              (26, 34), (17, 34), (26, 34), (36, 38), (40, 46), (40, 55),
              (36, 63), (28, 68), (17, 68), (9, 65), (3, 59)],
        "4": [(34, 68), (34, 4), (2, 47), (44, 47)],
        "5": [(38, 4), (8, 4), (6, 34), (15, 29), (25, 29), (34, 33), (39, 42),
              (39, 54), (35, 63), (27, 68), (16, 68), (8, 65), (3, 60)],
        ".": [(2, 67), (3, 68)],
    }
    raster = [bytearray(b"\xff" * WIDTH) for _ in range(HEIGHT)]
    x = 35
    for char in AMOUNT:
        points = glyphs[char]
        for p, q in zip(points, points[1:]):
            if not p or not q:
                continue
            steps = max(abs(q[0] - p[0]), abs(q[1] - p[1]))
            for i in range(steps + 1):
                cx = x + round(p[0] + (q[0] - p[0]) * i / steps)
                cy = 34 + round(p[1] + (q[1] - p[1]) * i / steps)
                for dy in range(-4, 5):
                    w = math.isqrt(16 - dy * dy)
                    raster[cy + dy][cx - w:cx + w + 1] = bytes(2 * w + 1)
        x += 16 if char == "." else 58

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 0, 0, 0, 0)
    data = zlib.compress(b"".join(b"\x00" + row for row in raster))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", data) + chunk(b"IEND", b"")


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical_digest(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def exercise(root, receipt, *, required):
    """Require a real backend in a dedicated gate. Record absence separately elsewhere."""
    source, output = root / "scans", root / "reviewed"
    source.mkdir()
    output.mkdir()
    image, target = source / "amount.png", output / "amount.jsonl"
    image.write_bytes(scan())
    digest = checksum(image)
    receipt.update(verified={}, denied=[], source_sha256=digest, expected_text=AMOUNT,
                   document_type="single synthetic PNG", pdf_tested=False, corrections=0)
    app = Application(root / "private", recover=False)
    try:
        grant = dict(source_path=str(source), output_dir=str(output), confirmed=True,
                     full_control=True, autonomous=True, share_results=True)
        control = Control(app, grant, lambda: True, lambda op, params: False)

        def inspect():
            return control.call("query", {"operation": "workspace.ocr.inspect",
                "parameters": {"source": str(image), "language": "eng"}})

        def confirm(review_sha256, confirmed):
            return control.call("execute", {"operation": "workspace.ocr.confirm", "parameters": {
                "source": str(image), "language": "eng", "export_path": str(target),
                "confirmed": confirmed, "review_sha256": review_sha256}})

        tool = source_ocr._tool("tesseract")
        if not tool:
            try:
                inspect()
            except ToolError:
                receipt["denied"].append("backend_unavailable")
                require(not required, "The native gate needs an approved local Tesseract installation.")
                return
            raise AssertionError("Inspection unexpectedly succeeded without the approved backend.")
        receipt["stage"] = "workspace.ocr.inspect"
        preview = inspect()
        require(preview["pages"] == 1 and preview["status"] == "review_required" and not target.exists(),
                "A single scan must stay pending until explicit confirmation.")
        word, = preview["words"]
        require(word["text"] == AMOUNT and word["amount"] is True and word["review_required"] is True
                and Decimal(0) <= Decimal(word["confidence"]) <= 100,
                "The local OCR did not recognize and flag the exact amount before review.")
        require(0 <= word["left"] < word["left"] + word["width"] <= WIDTH
                and 0 <= word["top"] < word["top"] + word["height"] <= HEIGHT,
                "The amount's bounding box must be inside the test raster.")
        engine = checksum(tool)
        require(preview["engines"] == {"tesseract": engine} and preview["source_sha256"] == digest
                and preview["rasters"] == [dict(page=1, width=WIDTH, height=HEIGHT, sha256=digest)],
                "The tool or raster differs from the original synthetic evidence.")
        review = preview["review_sha256"]
        packet = {k: v for k, v in preview.items() if k not in {"status", "review_sha256", "summary"}}
        require(canonical_digest(packet) == review, "The review fingerprint does not match the preview.")
        receipt["verified"]["workspace.ocr.inspect"] = dict(engines=preview["engines"], recognized=word,
            review_sha256=review, review_required=True, rasters=preview["rasters"])
        verified("workspace.ocr.inspect")

        receipt["stage"] = "workspace.ocr.confirm"
        for reason, fingerprint, ready in (("unconfirmed", review, False), ("stale_review", "0" * 64, True)):
            try:
                confirm(fingerprint, ready)
            except ToolError:
                require(not target.exists(), "A refused review released an artifact.")
                receipt["denied"].append(reason)
            else:
                raise AssertionError("An unconfirmed or stale review was released.")
        result = confirm(review, True)
        require(result["status"] == "confirmed" and result["rows"] == 1
                and result["export_sha256"] == checksum(target) and checksum(image) == digest,
                "The exported ledger or original scan changed.")
        row, = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
        require(row["confirmed"] is True and row["corrected"] is False
                and row["original_text"] == row["text"] == AMOUNT and row["review_sha256"] == review
                and row["source_sha256"] == row["raster_sha256"] == digest
                and row["tesseract_sha256"] == engine and row["source_path"] == str(image)
                and all(row[k] == v for k, v in word.items())
                and row["confirmation_sha256"] == canonical_digest([review, {}, row["confirmed_utc"]]),
                "The released ledger lost the amount, provenance or confirmation commitment.")
        receipt["verified"]["workspace.ocr.confirm"] = dict(rows=1, export_sha256=checksum(target),
            confirmation_sha256=row["confirmation_sha256"], reviewed_amount=row["text"], input_unchanged=True)
        verified("workspace.ocr.confirm")
    finally:
        app.shutdown()


class PairedOcrTests(unittest.TestCase):
    def test_synthetic_amount_or_explicit_missing_backend(self):
        with tempfile.TemporaryDirectory() as work:
            receipt = {}
            exercise(Path(work).resolve(), receipt, required=False)
            if not source_ocr.capabilities()["images"]:
                self.assertEqual(receipt["denied"], ["backend_unavailable"])
                self.assertEqual(receipt["verified"], {})
                return
            self.assertEqual(receipt["denied"], ["unconfirmed", "stale_review"])
            self.assertEqual(set(receipt["verified"]), {"workspace.ocr.inspect", "workspace.ocr.confirm"})
