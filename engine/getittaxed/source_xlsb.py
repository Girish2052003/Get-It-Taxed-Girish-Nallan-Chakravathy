"""Read ordinary BIFF12 (.xlsb) source grids without using formula caches.

Record IDs and layouts follow MS-XLSB. The reader never executes workbook code,
opens external references, or interprets a cached formula as a constant.
"""
import datetime as dt
import math
import posixpath
import re
import struct
import zipfile
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from urllib.parse import urlsplit

from lxml import etree as ET
from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format, is_timedelta_format
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel


class UnsupportedXlsbWorkbook(ValueError):
    """A recognized feature whose evidence cannot safely be interpreted."""


# MS-XLSB 2.3.2 uses decoded record numbers, not the encoded header bytes.
_CELLS = set(range(1, 12)) | {62}
_FORMULAS = {8, 9, 10, 11}
_MAX_RECORD = 32 * 1024 * 1024
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
_CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"


def _take(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Truncated BIFF12 record")
    return data


def _records(stream):
    while first := stream.read(1):
        kind = first[0] & 127
        if first[0] & 128:
            kind |= (_take(stream, 1)[0] & 127) << 7
            if kind < 128:
                raise ValueError("Invalid BIFF12 record type encoding")
        size = 0
        for index in range(4):
            b = _take(stream, 1)[0]
            size |= (b & 127) << (7 * index)
            if not b & 128 or index == 3:
                break
        if size > _MAX_RECORD:
            raise UnsupportedXlsbWorkbook("BIFF12 record exceeds the 32 MiB reader resource limit")
        yield kind, _take(stream, size)


def _part_records(package, part, begin, end):
    with package.open(part) as stream:
        records = iter(_records(stream))
        if next(records, None) != (begin, b""):
            raise ValueError("Missing BIFF12 part begin record")
        for kind, body in records:
            if kind == end:
                if body or next(records, None) is not None:
                    raise ValueError("Unexpected records after BIFF12 part end")
                return
            if kind == begin:
                raise ValueError("Repeated BIFF12 part begin record")
            yield kind, body
    raise ValueError("Missing BIFF12 part end record")


def _xml(package, part):
    with package.open(part) as stream:
        raw = stream.read(_MAX_RECORD + 1)
    if len(raw) > _MAX_RECORD:
        raise UnsupportedXlsbWorkbook("BIFF12 package XML exceeds the reader resource limit")
    root = ET.fromstring(raw, ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    if root.getroottree().docinfo.doctype:
        raise ValueError("BIFF12 package XML must not contain a DTD")
    return root


def _links(package, part, optional=False):
    folder, base = posixpath.split(part)
    path = posixpath.join(folder, "_rels", base + ".rels")
    if optional and path not in package.namelist():
        return {}
    root = _xml(package, path)
    if root.tag != _REL + "Relationships":
        raise ValueError("Invalid BIFF12 relationship part")
    links = {}
    for node in root:
        if node.tag != _REL + "Relationship":
            raise ValueError("Unexpected BIFF12 relationship element")
        identity, kind, target = (node.get(k, "") for k in ("Id", "Type", "Target"))
        if not identity or identity in links or not kind or not target:
            raise ValueError("Missing or repeated BIFF12 relationship")
        if node.get("TargetMode") == "External":
            links[identity] = (kind, None)
            continue
        uri = urlsplit(target)
        if node.get("TargetMode", "Internal") != "Internal" or uri.scheme or uri.netloc or uri.query or uri.fragment or "\\" in target:
            raise ValueError("Invalid internal BIFF12 relationship target")
        resolved = posixpath.normpath(target[1:] if target.startswith("/") else posixpath.join(folder, target))
        if resolved in {"", ".", ".."} or resolved.startswith("../") or resolved.startswith("/"):
            raise ValueError("BIFF12 relationship escapes the package")
        links[identity] = (kind, resolved)
    return links


def _one_link(links, kind, required=False):
    candidates = [p for t, p in links.values() if t == _DOC_REL + kind]
    if len(candidates) > 1 or (candidates and candidates[0] is None) or (required and not candidates):
        raise ValueError(f"Missing, external or ambiguous BIFF12 {kind} part")
    return candidates[0] if candidates else None


def _wide(data, offset=0, maximum=32767):
    if len(data) < offset + 4:
        raise ValueError("Truncated BIFF12 string length")
    size, = struct.unpack_from("<I", data, offset)
    end = offset + 4 + 2 * size
    if size > maximum or end > len(data):
        raise ValueError("Invalid BIFF12 string length")
    return data[offset + 4:end].decode("utf-16le", errors="strict"), end


def _rich(data):
    if not data:
        raise ValueError("Missing BIFF12 rich string flags")
    flags = data[0]
    text, offset = _wide(data, 1)
    if flags & 2:
        raise UnsupportedXlsbWorkbook("BIFF12 phonetic rich strings are not supported")
    if flags & 1:
        if len(data) < offset + 4:
            raise ValueError("Truncated BIFF12 rich string runs")
        count, = struct.unpack_from("<I", data, offset)
        offset += 4
        if count > 32767 or len(data) != offset + 4 * count:
            raise ValueError("Invalid BIFF12 rich string runs")
        previous = -1
        text_units = len(text.encode("utf-16le")) // 2
        for index in range(count):
            start, _ = struct.unpack_from("<HH", data, offset + 4 * index)
            if not previous < start < text_units:
                raise ValueError("Invalid BIFF12 rich string run offset")
            previous = start
        offset += 4 * count
    if offset != len(data):
        raise ValueError("Unexpected BIFF12 rich string payload")
    return text


def _strings(package, part):
    if not part:
        return []
    with package.open(part) as stream:
        records = iter(_records(stream))
        kind, data = next(records, (None, b""))
        if kind != 159 or len(data) != 8:
            raise ValueError("Missing BIFF12 shared string header")
        total, unique = struct.unpack("<II", data)
        if unique > total or total > 0x7fffffff:
            raise ValueError("Invalid BIFF12 shared string counts")
        values = []
        for kind, data in records:
            if kind == 160:
                if data or len(values) != unique or next(records, None) is not None:
                    raise ValueError("BIFF12 shared string count or end differs")
                return values
            if kind != 19 or len(values) >= unique:
                raise UnsupportedXlsbWorkbook("Unsupported or excess BIFF12 shared string record")
            values.append(_rich(data))
    raise ValueError("Missing BIFF12 shared string end")


def _layout(package):
    names = package.namelist()
    if len({n.casefold() for n in names}) != len(names):
        raise ValueError("Ambiguous duplicate BIFF12 package parts")
    workbook = _one_link(_links(package, ""), "officeDocument", required=True)
    types = _xml(package, "[Content_Types].xml")
    if types.tag != _CT + "Types":
        raise ValueError("Invalid BIFF12 content types")
    # OPC defaults describe file extensions; per-part overrides take priority.
    # Never choose between duplicate declarations by order.
    defaults, overrides = {}, {}
    for node in types:
        kind = node.get("ContentType", "").casefold()
        if node.tag == _CT + "Default":
            key = node.get("Extension", "").casefold()
            target = defaults
            if not key or any(c in key for c in ".\\/:?#"):
                raise ValueError("Invalid BIFF12 default extension")
        elif node.tag == _CT + "Override":
            part = node.get("PartName", "")
            key = part.casefold()
            target = overrides
            if not part.startswith("/") or posixpath.normpath(part) != part or part == "/":
                raise ValueError("Invalid BIFF12 override part name")
        else:
            raise ValueError("Unknown BIFF12 content type declaration")
        if not kind or key in target:
            raise ValueError("Missing or repeated BIFF12 content type")
        target[key] = kind

    def content_type(part):
        return overrides.get("/" + part.casefold(), defaults.get(posixpath.splitext(part)[1][1:].casefold()))

    if content_type(workbook) != "application/vnd.ms-excel.sheet.binary.macroenabled.main":
        raise UnsupportedXlsbWorkbook("The package is not a recognized Excel binary workbook")
    links = _links(package, workbook)
    sheets, seen, ids, targets = [], set(), set(), set()
    epoch, prop, bundle = False, False, 0
    for kind, data in _part_records(package, workbook, 131, 132):
        if kind == 153:
            if prop or len(data) < 8:
                raise ValueError("Repeated or truncated BIFF12 workbook properties")
            epoch, prop = bool(data[0] & 1), True
        elif kind == 143:
            if bundle or data:
                raise ValueError("Repeated BIFF12 sheet bundle")
            bundle = 1
        elif kind == 144:
            if bundle != 1 or data:
                raise ValueError("Invalid BIFF12 sheet bundle end")
            bundle = 2
        elif kind == 156:
            if bundle != 1 or len(data) < 8:
                raise ValueError("Invalid BIFF12 sheet declaration")
            visibility, identity = struct.unpack_from("<II", data)
            rel, offset = _wide(data, 8)
            name, offset = _wide(data, offset, maximum=31)
            if (offset != len(data) or visibility > 2 or not identity or identity in ids
                    or not name or name.casefold() in seen or rel not in links):
                raise ValueError("Invalid or repeated BIFF12 sheet identity")
            typ, part = links[rel]
            if typ != _DOC_REL + "worksheet" or not part:
                raise UnsupportedXlsbWorkbook("Non-worksheet or external BIFF12 sheet is unsupported")
            if part in targets:
                raise ValueError("Multiple BIFF12 sheets share the same source part")
            ids.add(identity)
            seen.add(name.casefold())
            targets.add(part)
            sheets.append((name, visibility, part))
    if bundle != 2 or not sheets:
        raise ValueError("Missing BIFF12 worksheet declarations")
    declared = {p for t, p in links.values() if t == _DOC_REL + "worksheet"}
    typed = {part for part in names if not part.endswith("/")
             and content_type(part) == "application/vnd.ms-excel.worksheet"}
    # A missing overridden worksheet is also part of the promised population.
    name_keys = {n.casefold() for n in names}
    if any(kind == "application/vnd.ms-excel.worksheet" and key[1:] not in name_keys
           for key, kind in overrides.items()):
        raise ValueError("A declared BIFF12 worksheet part is missing")
    if targets != declared or typed != targets:
        raise ValueError("Unaccounted BIFF12 worksheet relationship")
    return sheets, epoch, links


def _number_formats(package, part):
    if not part:
        return [0], dict(BUILTIN_FORMATS)
    formats, cells, parents = dict(BUILTIN_FORMATS), [], []
    custom = set()
    mode, expected = None, 0
    completed = set()
    for kind, data in _part_records(package, part, 278, 279):
        if kind in (615, 617, 626):
            if mode is not None or kind in completed or len(data) != 4:
                raise ValueError("Invalid BIFF12 format collection")
            mode, expected = kind, struct.unpack("<I", data)[0]
        elif kind in (616, 618, 627):
            if mode != kind - 1 or expected or data:
                raise ValueError("BIFF12 format collection count differs")
            completed.add(mode)
            mode = None
        elif kind == 44:
            if mode != 615 or not expected or len(data) < 2:
                raise ValueError("Unexpected BIFF12 number format")
            number, = struct.unpack_from("<H", data)
            code, end = _wide(data, 2, maximum=255)
            if number in custom or not code or end != len(data):
                raise ValueError("Invalid or repeated BIFF12 number format")
            custom.add(number)
            formats[number] = code
            expected -= 1
        elif kind == 47:
            if mode not in (617, 626) or not expected or len(data) != 16:
                raise ValueError("Unexpected BIFF12 cell style")
            parent, fmt = struct.unpack_from("<HH", data)
            if mode == 626:
                if parent != 0xffff:
                    raise ValueError("Invalid BIFF12 parent style")
                parents.append(fmt)
            else:
                cells.append((parent, fmt))
            expected -= 1
        elif mode is not None:
            raise UnsupportedXlsbWorkbook("Unsupported record inside a BIFF12 format collection")
    if mode is not None or not cells or any(parent >= len(parents) for parent, _ in cells):
        raise ValueError("Incomplete BIFF12 cell style collection")
    # BrtXF.iFmt is the stored cell display format, not a guessed format by name.
    return [fmt for _, fmt in cells], formats


def _elapsed_time(serial):
    """Normalize elapsed Excel days to ISO duration text at millisecond precision.

    The stored serial is retained separately. Text prevents a duration from
    silently becoming a monetary amount or a fictitious calendar date.
    """
    with localcontext() as context:
        context.prec = 400  # accommodates the complete finite binary64 range
        milliseconds = int((Decimal(serial) * 86400000).to_integral_value(rounding=ROUND_HALF_EVEN))
    sign = "-" if milliseconds < 0 else ""
    days, remaining = divmod(abs(milliseconds), 86400000)
    hours, remaining = divmod(remaining, 3600000)
    minutes, remaining = divmod(remaining, 60000)
    seconds, fraction = divmod(remaining, 1000)
    second_text = str(seconds) + ((f".{fraction:03d}".rstrip("0")) if fraction else "")
    return (sign + "P" + (f"{days}D" if days else "") + "T"
            + (f"{hours}H" if hours else "") + (f"{minutes}M" if minutes else "")
            + (second_text + "S" if seconds or fraction or not (hours or minutes) else ""))


def _number(value, style, styles, formats, epoch1904):
    if not math.isfinite(value):
        raise ValueError("Non-finite BIFF12 source number")
    code = formats.get(styles[style])
    if code is None:
        raise UnsupportedXlsbWorkbook("Unknown BIFF12 number format; numeric/date meaning is not established")
    if any(is_date_format(section) for section in code.split(";")) and (";" in code or re.search(r"\[[<>=]", code)):
        raise UnsupportedXlsbWorkbook("Conditional or multi-section BIFF12 date format has ambiguous value semantics")
    serial = format(Decimal(repr(value)), "f")
    if is_timedelta_format(code):
        return _elapsed_time(serial), {"kind": "elapsed_time", "serial_days": serial,
                                       "number_format": code, "precision": "millisecond"}
    if is_date_format(code):
        if not epoch1904 and 60 <= value < 61:
            raise UnsupportedXlsbWorkbook("The fictitious Excel 1900-02-29 date is not a real source date")
        stamp = from_excel(value, CALENDAR_MAC_1904 if epoch1904 else CALENDAR_WINDOWS_1900)
        # Excel's 1904 serial zero is a valid date, whereas a time-only cell
        # should retain a time. Avoid inferring a date from a time-only format.
        if isinstance(stamp, dt.time) and any(ch in code.lower() for ch in "dy"):
            if not epoch1904:
                raise UnsupportedXlsbWorkbook("Ambiguous sub-day serial in a BIFF12 1900 date format")
            stamp = dt.datetime.combine(CALENDAR_MAC_1904.date(), stamp)
        normalized = stamp.date().isoformat() if isinstance(stamp, dt.datetime) and stamp.time() == dt.time() else stamp.isoformat()
        return normalized, {"kind": "calendar_or_time", "serial_days": serial,
                            "number_format": code, "precision": "millisecond"}
    return serial, None


def _formula_payload(kind, data):
    if kind == 8:
        _, offset = _wide(data)
    else:
        offset = 8 if kind == 9 else 1
    offset += 2  # GrbitFmla
    if len(data) < offset + 8:
        raise ValueError("Truncated BIFF12 formula record")
    count, = struct.unpack_from("<I", data, offset)
    extra = offset + 4 + count
    if not 0 < count <= 16384 or extra + 4 > len(data):
        raise ValueError("Invalid BIFF12 formula token bounds")
    extra_count, = struct.unpack_from("<I", data, extra)
    if extra + 4 + extra_count != len(data):
        raise ValueError("Invalid BIFF12 formula extra-data bounds")


def _cell(kind, data, strings):
    if kind in _FORMULAS:
        _formula_payload(kind, data)
        return None, "=BIFF12 formula (stored result is unverified; not recalculated)"
    if kind in (1, 2, 3, 4, 5, 7):
        length = {1: 0, 2: 4, 3: 1, 4: 1, 5: 8, 7: 4}[kind]
        if len(data) != length:
            raise ValueError("Invalid BIFF12 constant cell length")
    if kind == 1:
        return None, None
    if kind == 3:
        return None, f"Stored BIFF12 cell error 0x{data[0]:02x}"
    if kind == 4:
        if data[0] not in (0, 1):
            raise ValueError("Invalid BIFF12 Boolean")
        return bool(data[0]), None
    if kind == 6:
        value, end = _wide(data)
        if end != len(data):
            raise ValueError("Unexpected BIFF12 text payload")
        return value, None
    if kind == 7:
        index, = struct.unpack("<I", data)
        if index >= len(strings):
            raise ValueError("Invalid BIFF12 shared string index")
        return strings[index], None
    if kind == 62:
        return _rich(data), None
    if kind == 2:
        raw, = struct.unpack("<I", data)
        if raw & 2:
            signed, = struct.unpack("<i", data)
            value = float(signed >> 2)
        else:
            value, = struct.unpack("<d", struct.pack("<Q", (raw & 0xfffffffc) << 32))
        if raw & 1:
            value /= 100
    else:
        value, = struct.unpack("<d", data)
    # The caller binds the exact style via the cell's 24-bit iStyleRef.
    return value, None


def _sheet_records(package, part):
    """Validate complete worksheet boundaries and prohibit skipped cell records."""
    state, alternate = 0, None
    for kind, data in _part_records(package, part, 129, 130):
        # Excel writers commonly wrap BrtRwDescent in BrtACBegin/End.
        # Admit only this known formatting alternative; a cell or unknown
        # record inside it must never vanish from the source population.
        if alternate is not None:
            if kind == 1024 and alternate == 0:
                if len(data) != 2 or struct.unpack("<H", data)[0] > 255:
                    raise ValueError("Invalid BIFF12 row descent")
                alternate = 1
            elif kind == 38 and alternate == 1 and not data:
                alternate = None
            else:
                raise UnsupportedXlsbWorkbook("Unsupported or malformed BIFF12 row alternate content")
            continue
        if kind == 37 and state == 1:
            count = struct.unpack_from("<H", data)[0] if len(data) >= 2 else 0
            if not count or len(data) != 2 + 4 * count:
                raise ValueError("Invalid BIFF12 alternate content version list")
            alternate = 0
            continue
        if kind == 145:
            if state or data:
                raise ValueError("Repeated BIFF12 sheet data")
            state = 1
        elif kind == 146:
            if state != 1 or data:
                raise ValueError("Unexpected BIFF12 sheet data end")
            state = 2
        elif kind == 0 or kind in _CELLS:
            if state != 1:
                raise ValueError("BIFF12 cell or row outside sheet data")
        elif kind == 1024 and state == 1:  # BrtRwDescent: formatting only
            if len(data) != 2 or struct.unpack("<H", data)[0] > 255:
                raise ValueError("Invalid BIFF12 row descent")
        elif kind in {660, 661, 662}:
            raise UnsupportedXlsbWorkbook("BIFF12 named tables require a separate population reader")
        elif state == 1:
            raise UnsupportedXlsbWorkbook(f"Unsupported BIFF12 sheet-data record {kind}; no partial population admitted")
        yield kind, data
    if state != 2 or alternate is not None:
        raise ValueError("Missing BIFF12 sheet data boundaries")


def _sheet_info(package, part):
    merges, count = {}, 0
    expected = None
    for kind, data in _sheet_records(package, part):
        if kind in _FORMULAS:
            count += 1
        elif kind == 177:
            if expected is not None or len(data) != 4:
                raise ValueError("Invalid BIFF12 merged-cell collection")
            expected, = struct.unpack("<I", data)
        elif kind == 176:
            if not expected or len(data) != 16:
                raise ValueError("Invalid BIFF12 merged range")
            r1, r2, c1, c2 = struct.unpack("<IIII", data)
            if not (r1 <= r2 < 1048576 and c1 <= c2 < 16384):
                raise ValueError("BIFF12 merged range outside worksheet grid")
            if r1 == r2 and c1 < c2:
                merges.setdefault(r1, []).append(f"{get_column_letter(c1+1)}{r1+1}:{get_column_letter(c2+1)}{r1+1}")
            expected -= 1
        elif kind == 178:
            if expected != 0 or data:
                raise ValueError("BIFF12 merged-cell count differs")
            expected = None
    if expected is not None:
        raise ValueError("Missing BIFF12 merged-cell end")
    return merges, count


def _sheet_rows(package, part, strings, styles, formats, epoch, merges):
    row, col, spans = -1, -1, []
    values, unavailable, temporal = [], {}, {}
    def finish():
        info = {"unavailable_cells": unavailable} if unavailable else {}
        if temporal:
            info["temporal_cells"] = temporal
        if row in merges:
            info["horizontal_merges"] = merges[row]
        return row + 1, values, info
    for kind, data in _sheet_records(package, part):
        if kind == 0:
            if row >= 0:
                yield finish()
            if len(data) < 17:
                raise ValueError("Truncated BIFF12 row header")
            new, = struct.unpack_from("<I", data)
            span_count, = struct.unpack_from("<I", data, 13)
            if not row < new < 1048576 or span_count > 16 or len(data) != 17 + 8 * span_count:
                raise ValueError("Invalid or repeated BIFF12 row")
            spans = [struct.unpack_from("<II", data, 17 + 8 * i) for i in range(span_count)]
            if any(not (a <= b < 16384 and a // 1024 == b // 1024) or (i and spans[i-1][1] >= a)
                   for i, (a, b) in enumerate(spans)):
                raise ValueError("Invalid BIFF12 row column spans")
            row, col, values, unavailable, temporal = new, -1, [], {}, {}
        elif kind in _CELLS:
            if row < 0 or len(data) < 8:
                raise ValueError("BIFF12 cell without a valid row")
            new, style_flags = struct.unpack_from("<II", data)
            style = style_flags & 0xffffff
            if not col < new < 16384 or not any(a <= new <= b for a, b in spans) or style >= len(styles):
                raise ValueError("Invalid or repeated BIFF12 cell coordinate/style")
            col = new
            value, issue = _cell(kind, data[8:], strings)
            if kind in (2, 5):
                value, temporal_info = _number(value, style, styles, formats, epoch)
                if temporal_info:
                    temporal[f"{get_column_letter(col+1)}{row+1}"] = temporal_info
            if value is not None or issue:
                values.extend([None] * (col + 1 - len(values)))
                values[col] = value
                if issue:
                    unavailable[f"{get_column_letter(col+1)}{row+1}"] = issue
        elif kind == 146 and row >= 0:
            yield finish()


def xlsb_grids(path):
    """Yield worksheet metadata and streaming physical rows, no extraction."""
    with open(path, "rb") as stream:
        if stream.read(8) == bytes.fromhex("d0cf11e0a1b11ae1"):
            raise UnsupportedXlsbWorkbook("Encrypted/compound XLSB requires a separately decrypted binary workbook")
    with zipfile.ZipFile(path) as package:
        sheets, epoch, links = _layout(package)
        strings = _strings(package, _one_link(links, "sharedStrings"))
        styles, formats = _number_formats(package, _one_link(links, "styles"))
        for name, visibility, part in sheets:
            sheet_links = _links(package, part, optional=True)
            if any(t.rsplit("/", 1)[-1] in {"table", "pivotTable", "queryTable"} for t, _ in sheet_links.values()):
                raise UnsupportedXlsbWorkbook("BIFF12 named tables, pivots and query tables require a separate population reader")
            merges, formula_count = _sheet_info(package, part)
            metadata = {"binary_format": "BIFF12", "sheet_visibility": visibility,
                        "date_system": "1904" if epoch else "1900", "formula_cell_count": formula_count,
                        "numeric_storage": "BIFF12 RK/binary64; shortest round-trip decimal serialization",
                        "limitations": "Read-only ordinary grids; formula caches and workbook code are never evaluated."}
            yield name, metadata, _sheet_rows(package, part, strings, styles, formats, epoch, merges)


def xlsb_tables(path):
    from .source_grid import grid_tables
    for name, metadata, rows in xlsb_grids(path):
        for sheet, columns, details, records in grid_tables(rows, name, "xlsb"):
            details.update(metadata)
            yield sheet, columns, details, records
