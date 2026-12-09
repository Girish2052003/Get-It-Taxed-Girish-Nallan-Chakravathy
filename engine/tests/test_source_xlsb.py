"""Generated BIFF12/OPC records with independently specified expected values."""
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from decimal import Decimal

from getittaxed.source_xlsb import UnsupportedXlsbWorkbook, xlsb_grids, _elapsed_time


def varint(number):
    out = bytearray()
    while number > 127:
        out.append((number & 127) | 128)
        number >>= 7
    return bytes(out) + bytes([number])


def rec(kind, body=b""):
    return varint(kind) + varint(len(body)) + body


def wide(text):
    data = text.encode("utf-16le")
    return struct.pack("<I", len(data) // 2) + data


def row(index, first, last):
    return rec(0, struct.pack("<IIHBBBI", index, 0, 300, 0, 0, 0, 1) + struct.pack("<II", first, last))


def cell(kind, col, data=b"", style=0):
    return rec(kind, struct.pack("<II", col, style) + data)


def formula(kind, col, cache):
    # PtgInt(1) with zero extra data. A deliberately different cache must
    # never become an observed constant, regardless of cached result type.
    return cell(kind, col, cache + b"\x00\x00" + struct.pack("<I", 3) + b"\x1e\x01\x00" + struct.pack("<I", 0))


def text(col, value):
    return cell(6, col, wide(value))


def real(col, value, style=0):
    return cell(5, col, struct.pack("<d", value), style)


def rk(col, value, scaled=False):
    return cell(2, col, struct.pack("<i", (value << 2) | 2 | int(scaled)))


def sheet(body, tail=b""):
    return rec(129) + rec(148, struct.pack("<IIII", 0, 100, 0, 9)) + rec(145) + body + rec(146) + tail + rec(130)


def package(path, bodies, epoch=0, strings=(), extra=None, workbook_override=None):
    namespace = "http://schemas.openxmlformats.org/package/2006/relationships"
    doc = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
    root_rels = f'<Relationships xmlns="{namespace}"><Relationship Id="book" Type="{doc}officeDocument" Target="xl/workbook.bin"/></Relationships>'
    wb_rels = f'<Relationships xmlns="{namespace}">'
    types = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/xl/workbook.bin" ContentType="application/vnd.ms-excel.sheet.binary.macroEnabled.main"/><Override PartName="/xl/styles.bin" ContentType="application/vnd.ms-excel.styles"/>'
    wb = rec(131) + rec(153, struct.pack("<II", epoch, 0) + wide("")) + rec(143)
    files = {}
    for i, body in enumerate(bodies, 1):
        part = f"worksheets/sheet{i}.bin"
        wb += rec(156, struct.pack("<II", i - 1, i) + wide(f"rId{i}") + wide(f"Entries {i}"))
        wb_rels += f'<Relationship Id="rId{i}" Type="{doc}worksheet" Target="{part}"/>'
        types += f'<Override PartName="/xl/{part}" ContentType="application/vnd.ms-excel.worksheet"/>'
        files["xl/" + part] = body
    wb += rec(144) + rec(132)
    wb_rels += f'<Relationship Id="style" Type="{doc}styles" Target="styles.bin"/>'
    if strings:
        wb_rels += f'<Relationship Id="strings" Type="{doc}sharedStrings" Target="sharedStrings.bin"/>'
        types += '<Override PartName="/xl/sharedStrings.bin" ContentType="application/vnd.ms-excel.sharedStrings"/>'
        files["xl/sharedStrings.bin"] = rec(159, struct.pack("<II", len(strings), len(strings))) + b"".join(rec(19, b"\x00" + wide(v)) for v in strings) + rec(160)
    wb_rels += '</Relationships>'
    types += '</Types>'
    # General, built-in calendar-date and custom calendar-date styles.
    xf = lambda parent, fmt: struct.pack("<HH", parent, fmt) + bytes(12)
    styles = rec(278) + rec(615, struct.pack("<I", 1)) + rec(44, struct.pack("<H", 164) + wide("yyyy-mm-dd")) + rec(616)
    styles += rec(626, struct.pack("<I", 1)) + rec(47, xf(0xffff, 0)) + rec(627)
    styles += rec(617, struct.pack("<I", 3)) + rec(47, xf(0, 0)) + rec(47, xf(0, 14)) + rec(47, xf(0, 164)) + rec(618) + rec(279)
    files.update({"_rels/.rels": root_rels, "[Content_Types].xml": types, "xl/workbook.bin": wb if workbook_override is None else workbook_override,
                  "xl/_rels/workbook.bin.rels": wb_rels, "xl/styles.bin": styles})
    files.update(extra or {})
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    return path


class Binary12ReaderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "export.xlsb"

    def grids(self):
        return [(name, metadata, list(rows)) for name, metadata, rows in xlsb_grids(self.path)]

    def test_constants_dates_unicode_and_sparse_coordinates(self):
        data = row(0, 0, 0) + rec(1024, struct.pack("<H", 4)) + text(0, "Branch export")
        data += row(3, 0, 5) + text(0, "ID") + text(2, "Amount") + text(3, "Date") + text(4, "Enabled") + text(5, "Label")
        data += row(7, 0, 5) + cell(7, 0, struct.pack("<I", 0)) + rk(2, -125, True) + real(3, 45351, 2) + cell(4, 4, b"\x01") + text(5, "தமிழ் 😀")
        data += row(9, 0, 5) + text(0, "00018") + real(2, 0.125) + real(3, 45352, 1) + cell(4, 4, b"\x00") + cell(62, 5, b"\x01" + wide("rich") + struct.pack("<IHH", 1, 0, 0))
        merges = rec(177, struct.pack("<I", 1)) + rec(176, struct.pack("<IIII", 0, 0, 0, 5)) + rec(178)
        package(self.path, [sheet(data, merges), sheet(row(0, 0, 0) + rk(0, 42))], strings=["00017"])
        first, second = self.grids()
        self.assertEqual("Entries 1", first[0])
        self.assertEqual("BIFF12", first[1]["binary_format"])
        self.assertEqual([1, 4, 8, 10], [v[0] for v in first[2]])
        self.assertEqual({"horizontal_merges": ["A1:F1"]}, first[2][0][2])
        self.assertEqual(["00017", None, "-1.25", "2024-02-29", True, "தமிழ் 😀"], first[2][2][1])
        self.assertEqual(["00018", None, "0.125", "2024-03-01", False, "rich"], first[2][3][1])
        self.assertEqual(1, second[1]["sheet_visibility"])
        self.assertEqual(Decimal("42"), Decimal(second[2][0][1][0]))

    def test_1904_epoch_and_zero(self):
        package(self.path, [sheet(row(0, 0, 1) + real(0, 0, 1) + real(1, 1, 1))], epoch=1)
        self.assertEqual(["1904-01-01", "1904-01-02"], self.grids()[0][2][0][1])

    def test_all_formula_cache_types_are_unavailable(self):
        body = row(0, 0, 4) + text(0, "a") + formula(8, 1, wide("stale")) + formula(9, 2, struct.pack("<d", 777)) + formula(10, 3, b"\x01") + formula(11, 4, b"\x07")
        body += row(3, 0, 0) + cell(3, 0, b"\x07")
        package(self.path, [sheet(body)])
        _, meta, rows = self.grids()[0]
        self.assertEqual(4, meta["formula_cell_count"])
        self.assertEqual(["a", None, None, None, None], rows[0][1])
        self.assertEqual({"B1", "C1", "D1", "E1"}, set(rows[0][2]["unavailable_cells"]))
        self.assertTrue(all(v.startswith("=") for v in rows[0][2]["unavailable_cells"].values()))
        self.assertEqual({"A4": "Stored BIFF12 cell error 0x07"}, rows[1][2]["unavailable_cells"])

    def test_duplicate_cell_or_row_cannot_replace_a_formula(self):
        for body in (row(0, 0, 0) + formula(9, 0, struct.pack("<d", 777)) + real(0, 5), row(0, 0, 0) + real(0, 1) + row(0, 0, 0) + real(0, 2)):
            with self.subTest(body=body):
                package(self.path, [sheet(body)])
                with self.assertRaisesRegex(ValueError, "repeated"):
                    self.grids()

    def test_truncation_missing_end_and_invalid_formula_bounds(self):
        cases = [sheet(row(0, 0, 0) + real(0, 5))[:-1], sheet(row(0, 0, 0) + cell(9, 0, struct.pack("<d", 777))), sheet(row(0, 0, 0) + real(0, 5))[:-3]]
        for body in cases:
            with self.subTest(body=body):
                package(self.path, [body])
                with self.assertRaises(ValueError):
                    self.grids()

    def test_unavailable_semantics_do_not_silently_drop_source_rows(self):
        for kind in (49, 50, 426, 427, 428, 12):
            with self.subTest(kind=kind):
                package(self.path, [sheet(row(0, 0, 0) + real(0, 5) + rec(kind))])
                with self.assertRaises(UnsupportedXlsbWorkbook):
                    self.grids()
        package(self.path, [sheet(row(0, 0, 0) + real(0, 60, 1))])
        with self.assertRaisesRegex(UnsupportedXlsbWorkbook, "fictitious"):
            self.grids()

    def test_invalid_span_shared_index_and_boolean(self):
        for body in (row(0, 0, 0) + real(1, 1), row(0, 0, 0) + cell(7, 0, struct.pack("<I", 1)), row(0, 0, 0) + cell(4, 0, b"\x02")):
            with self.subTest(body=body):
                package(self.path, [sheet(body)])
                with self.assertRaises(ValueError):
                    self.grids()

    def test_duplicate_package_part_and_wrong_workbook_type(self):
        package(self.path, [sheet(row(0, 0, 0) + real(0, 5))])
        with zipfile.ZipFile(self.path, "a") as archive:
            archive.writestr("XL/WORKBOOK.BIN", b"extra")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.grids()
        package(self.path, [sheet(row(0, 0, 0) + real(0, 5))], extra={"[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'})
        with self.assertRaises(UnsupportedXlsbWorkbook):
            self.grids()

    def test_external_relationship_and_named_table_are_rejected(self):
        namespace = "http://schemas.openxmlformats.org/package/2006/relationships"
        doc = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
        package(self.path, [sheet(row(0, 0, 0) + real(0, 5))], extra={"_rels/.rels": f'<Relationships xmlns="{namespace}"><Relationship Id="book" Type="{doc}officeDocument" Target="https://example.invalid/evil.bin" TargetMode="External"/></Relationships>'})
        with self.assertRaises(ValueError):
            self.grids()
        package(self.path, [sheet(row(0, 0, 0) + real(0, 5), rec(660, struct.pack("<I", 1)))])
        with self.assertRaises(UnsupportedXlsbWorkbook):
            self.grids()

    def test_rk_high_binary_bits_and_percent_scaled_integer(self):
        # RK floating point stores the upper 30 bits of an IEEE-754 value.
        raw = struct.unpack("<Q", struct.pack("<d", -2.5))[0] >> 32
        body = row(0, 0, 1) + cell(2, 0, struct.pack("<I", raw)) + rk(1, 12345, True)
        package(self.path, [sheet(body)])
        self.assertEqual(["-2.5", "123.45"], self.grids()[0][2][0][1])

    def test_excel_default_content_type_and_wrapped_row_metadata(self):
        # External interoperability reproduction: an OPC default for .bin
        # identifies the workbook, while worksheet/style parts have overrides.
        wrapped = rec(37, struct.pack("<HHH", 1, 0x0e02, 0x8000))
        wrapped += rec(1024, struct.pack("<H", 5)) + rec(38)
        body = wrapped + row(0, 0, 1) + real(0, 44197, 2) + rk(1, 15)
        body += wrapped + row(1, 0, 1) + real(0, 44198, 2) + rk(1, 16)
        package(self.path, [sheet(body)])
        with zipfile.ZipFile(self.path) as archive:
            types = archive.read("[Content_Types].xml").decode()
        types = types.replace('<Override PartName="/xl/workbook.bin"', '<Default Extension="bin"')
        package(self.path, [sheet(body)], extra={"[Content_Types].xml": types})
        rows = self.grids()[0][2]
        self.assertEqual([["2021-01-01", "15.0"], ["2021-01-02", "16.0"]], [r[1] for r in rows])
        self.assertEqual("44197.0", rows[0][2]["temporal_cells"]["A1"]["serial_days"])
        # An explicit workbook override takes precedence over a valid default.
        bad = types.replace("</Types>", '<Override PartName="/xl/workbook.bin" ContentType="application/xml"/></Types>')
        package(self.path, [sheet(body)], extra={"[Content_Types].xml": bad})
        with self.assertRaises(UnsupportedXlsbWorkbook):
            self.grids()
        repeated = types.replace("</Types>", '<Default Extension="BIN" ContentType="application/xml"/></Types>')
        package(self.path, [sheet(body)], extra={"[Content_Types].xml": repeated})
        with self.assertRaisesRegex(ValueError, "repeated BIFF12 content type"):
            self.grids()

    def test_alternate_metadata_cannot_conceal_a_real_cell(self):
        start = rec(37, struct.pack("<HHH", 1, 0x0e02, 0x8000))
        original = row(0, 0, 1) + real(0, 5)
        variants = [start + real(1, 77) + rec(38), start + rec(1024, b"\x05\x00"),
                    start + start + rec(1024, b"\x05\x00") + rec(38) + rec(38)]
        for variant in variants:
            with self.subTest(variant=variant):
                package(self.path, [sheet(original + variant)])
                with self.assertRaises((ValueError, UnsupportedXlsbWorkbook)):
                    self.grids()
        package(self.path, [sheet(original + rec(37, b"\x01\x00") + rec(38))])
        with self.assertRaisesRegex(ValueError, "version list"):
            self.grids()

    def test_elapsed_time_uses_temporal_text_and_retains_stored_serial(self):
        body = row(0, 0, 2) + real(0, 10.6320601851852, 2) + real(1, -1.5, 2) + real(2, 1, 2)
        package(self.path, [sheet(body)])
        with zipfile.ZipFile(self.path) as archive:
            style = archive.read("xl/styles.bin")
        style = style.replace(rec(44, struct.pack("<H", 164) + wide("yyyy-mm-dd")),
                              rec(44, struct.pack("<H", 164) + wide("[hh]:mm:ss")))
        package(self.path, [sheet(body)], extra={"xl/styles.bin": style})
        _, _, rows = self.grids()[0]
        self.assertEqual(["P10DT15H10M10S", "-P1DT12H", "P1DT0S"], rows[0][1])
        self.assertEqual({"kind": "elapsed_time", "serial_days": "10.6320601851852",
                          "number_format": "[hh]:mm:ss", "precision": "millisecond"},
                         rows[0][2]["temporal_cells"]["A1"])
        self.assertEqual("PT0S", _elapsed_time("0"))
        self.assertEqual("PT0.864S", _elapsed_time("0.00001"))
        self.assertEqual("-PT0.864S", _elapsed_time("-0.00001"))

    def test_compound_encrypted_input_not_misclassified_as_missing(self):
        self.path.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1"))
        with self.assertRaises(UnsupportedXlsbWorkbook):
            self.grids()


if __name__ == "__main__":
    unittest.main()
