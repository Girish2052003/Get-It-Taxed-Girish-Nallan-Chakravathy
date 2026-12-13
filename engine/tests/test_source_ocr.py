"""Synthetic local OCR evidence and review-boundary tests for GIT-093."""
import unittest

from getittaxed import source_ocr as ocr


class SourceOCRTests(unittest.TestCase):
    def test_numeric_words_always_flagged_even_with_high_confidence(self):
        columns = "level page_num block_num par_num line_num word_num left top width height conf text"
        lines = [columns, "5 1 1 1 1 1 20 30 88 34 99.22 0012.34", "5 1 1 1 1 2 110 30 40 34 62.1 possible"]
        words = ocr._parse("\n".join(s.replace(" ", "\t") for s in lines).encode(), 2, 90)
        self.assertEqual([w["review_required"] for w in words], [True, True])
        self.assertEqual([w["uncertain"] for w in words], [False, True])
        self.assertEqual(words[0]["text"], "0012.34")
        self.assertEqual(words[0]["page"], 2)
        self.assertEqual(words[0]["left"], 20)

    def test_explicit_review_bound_to_unchanged_source_and_corrected_ledger(self):
        import hashlib
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from getittaxed import sources

        columns = "level page_num block_num par_num line_num word_num left top width height conf text"
        lines = [columns, "5 1 1 1 1 1 20 30 88 34 99.22 0012.34", "5 1 1 1 1 2 110 30 40 34 62.1 possible"]
        sample = "\n".join(s.replace(" ", "\t") for s in lines).encode()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            scan = root / "scan.png"
            scan.write_bytes(_png())
            evidence = root / "ledger"
            evidence.mkdir()
            target = evidence / "reviewed.jsonl"
            with patch.object(ocr, "_tool", return_value=Path(__file__)), patch.object(ocr, "_invoke", return_value=sample):
                pending = ocr.inspect_scan({"source": str(scan)})
                self.assertEqual(pending["status"], "review_required")
                self.assertFalse(target.exists())
                params = dict(source=str(scan), export_path=str(target), review_sha256=pending["review_sha256"])
                with self.assertRaisesRegex(ValueError, "explicitly confirm"):
                    ocr.confirm_scan(params)
                params["confirmed"] = True
                with self.assertRaisesRegex(ValueError, "changed"):
                    ocr.confirm_scan(dict(params, min_confidence=0))
                with self.assertRaisesRegex(ValueError, "correction"):
                    ocr.confirm_scan(dict(params, corrections={"99": "20"}))
                scan.write_bytes(_png() + b"changed")
                with self.assertRaisesRegex(ValueError, "changed"):
                    ocr.confirm_scan(params)
                scan.write_bytes(_png())
                result = ocr.confirm_scan(dict(params, corrections={"1.1": "0012.84"}))
                self.assertEqual(result["status"], "confirmed")
                self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), result["export_sha256"])
                data = [json.loads(row) for row in target.read_text().splitlines()]
                self.assertEqual(len(data), 2)
                self.assertEqual(data[0]["text"], "0012.84")
                self.assertEqual(data[0]["original_text"], "0012.34")
                self.assertEqual(data[0]["review_sha256"], pending["review_sha256"])
                with self.assertRaisesRegex(ValueError, "new .jsonl"):
                    ocr.confirm_scan(params)
                snapshot = sources.index_sources(evidence, root / "index")
                self.assertEqual(snapshot["errors"], [])
                rows = list(sources.iter_records(snapshot, snapshot["tables"][0]["id"]))
                self.assertEqual(rows[0]["values"]["text"], "0012.84")
                self.assertEqual(rows[1]["values"]["source_sha256"], pending["source_sha256"])

    def test_optional_tools_invalid_language_and_size_fail_closed(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scan.png"
            path.write_bytes(_png())
            with patch.object(ocr, "_tool", return_value=None):
                self.assertFalse(ocr.capabilities()["images"])
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    ocr.inspect_scan({"source": str(path)})
            for code in ("../../model", "eng;ignored", "--foo"):
                with self.assertRaisesRegex(ValueError, "language"):
                    ocr.inspect_scan({"source": str(path), "language": code})
            with patch.object(ocr, "MAX_PIXELS", 8):
                with self.assertRaisesRegex(ValueError, "size"):
                    ocr._dimensions(path)

    def test_real_local_scan_when_tools_installed(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for ext, make, cap in [("png", _png, "images"), ("pdf", _pdf, "pdf")]:
                path = root / ("scan." + ext)
                path.write_bytes(make())
                if not ocr.capabilities()[cap]:
                    with self.assertRaisesRegex(ValueError, "unavailable"):
                        ocr.inspect_scan({"source": str(path)})
                    continue
                actual = ocr.inspect_scan({"source": str(path)})
                self.assertEqual(actual["pages"], 2 if ext == "pdf" else 1)
                for page in range(1, actual["pages"]+1):
                    words = [w for w in actual["words"] if w["page"] == page]
                    self.assertTrue(any(w["amount"] and w["review_required"] for w in words), words)
                    self.assertTrue(all(w["width"] > 0 and w["height"] > 0 for w in words))


    def test_protocol_inspect_confirm_and_readback(self):
        import json
        import tempfile
        from pathlib import Path
        from scripts.universal_acceptance import host
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pdf = root / "example.pdf"
            pdf.write_bytes(_pdf())
            dest = root / "confirmed.jsonl"
            with host(root / "private") as call:
                if not ocr.capabilities()["pdf"]:
                    with self.assertRaisesRegex(ValueError, "unavailable"):
                        call("workspace.ocr.inspect", source=str(pdf))
                    return
                preview = call("workspace.ocr.inspect", source=str(pdf))
                self.assertEqual(preview["pages"], 2)
                self.assertFalse(dest.exists())
                params = dict(source=str(pdf), export_path=str(dest), review_sha256=preview["review_sha256"])
                with self.assertRaisesRegex(ValueError, "explicitly confirm"):
                    call("workspace.ocr.confirm", **params)
                self.assertFalse(dest.exists())
                corrected = {word["id"]: "12345" for word in preview["words"] if word["text"] != "12345"}
                result = call("workspace.ocr.confirm", **params, corrections=corrected, confirmed=True)
                self.assertEqual(result["status"], "confirmed")
                rows = [json.loads(line) for line in dest.read_text(encoding="utf-8").splitlines()]
                self.assertEqual({row["page"] for row in rows}, {1, 2})
                self.assertTrue(all(row["confirmed"] and row["text"] == "12345" for row in rows))


def _raster():
    # Deterministic test glyphs. No dependency on fonts, network or private files.
    chars = [[4, 12, 4, 4, 4, 4, 14], [14, 17, 1, 2, 4, 8, 31], [30, 1, 1, 14, 1, 1, 30],
             [2, 6, 10, 18, 31, 2, 2], [31, 16, 16, 30, 1, 1, 30]]
    blank = bytes([255] * 400)
    rows = [blank] * 34
    for line in range(7):
        row = bytearray([255] * 400)
        for i, glyph in enumerate(chars):
            for x in range(5):
                if glyph[line] & (16 >> x):
                    col = 30 + 70 * i + 10 * x
                    row[col:col+10] = b"\x00" * 10
        rows.extend([bytes(row)] * 10)
    return rows + [blank] * 36


def _png():
    import struct
    import zlib
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag+data))
    header = struct.pack(">IIBBBBB", 400, 140, 8, 0, 0, 0, 0)
    data = zlib.compress(b"".join(b"\x00" + row for row in _raster()))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", data) + chunk(b"IEND", b"")


def _pdf():
    # Two synthetic pages sharing the same image. No text layer.
    import io
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject
    writer = PdfWriter()
    image = DecodedStreamObject()
    image.set_data(b"".join(_raster()))
    image.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                  NameObject("/Width"): NumberObject(400), NameObject("/Height"): NumberObject(140),
                  NameObject("/BitsPerComponent"): NumberObject(8), NameObject("/ColorSpace"): NameObject("/DeviceGray")})
    reference = writer._add_object(image)
    for _ in range(2):
        page = writer.add_blank_page(width=400, height=1040)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/XObject"): DictionaryObject({NameObject("/I"): reference})})
        commands = DecodedStreamObject()
        commands.set_data(b"q 400 0 0 140 0 450 cm /I Do Q")
        page[NameObject("/Contents")] = writer._add_object(commands)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()
