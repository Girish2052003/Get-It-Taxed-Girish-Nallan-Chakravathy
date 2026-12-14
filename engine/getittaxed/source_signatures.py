"""Recognize validated Office source packages from retained bytes, not suffix or magic alone."""
from __future__ import annotations

import io
from pathlib import Path
import struct
import zipfile

from lxml import etree as ET

from . import workbooks as wb

_WORKBOOK_TYPES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml": ".xlsx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml": ".xltx",
    "application/vnd.ms-excel.sheet.macroEnabled.main+xml": ".xlsm",
    "application/vnd.ms-excel.template.macroEnabled.main+xml": ".xltm",
}
_WORD_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_CONTENT_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_NATIVE_FORMATS = frozenset({".xlsx", ".xlsm", ".xltx", ".xltm", ".xls", ".xlsb", ".ods", ".docx"})
_ODS = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
_CFB = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _ods_signature(package):
    if ("mimetype" not in package.namelist() or package.getinfo("mimetype").file_size > 256
            or package.read("mimetype").strip() != b"application/vnd.oasis.opendocument.spreadsheet"):
        return False
    # Look only for the actual spreadsheet body in a bounded XML prefix.
    # The full source reader subsequently checks every table and stored row.
    parser = ET.XMLPullParser(events=("start",), resolve_entities=False, no_network=True, load_dtd=False)
    root = None
    with package.open("content.xml") as stream:
        for _ in range(128):
            block = stream.read(32768)
            if not block:
                break
            parser.feed(block)
            for _, node in parser.read_events():
                if root is None:
                    root = node
                    if root.tag != _ODS + "document-content" or root.getroottree().docinfo.doctype:
                        return False
                if node.tag == _ODS + "spreadsheet":
                    parent = node.getparent()
                    return parent is not None and parent.tag == _ODS + "body" and parent.getparent() is root
    return False


def _legacy_signature(path, magic):
    # A CFB container is not necessarily Excel (it can be Word or an
    # encrypted Office package). Admit only a recognized BIFF8 workbook.
    raw_biff = (len(magic) >= 8 and struct.unpack("<HHHH", magic[:8])[:1] == (0x0809,)
                and struct.unpack("<HHHH", magic[:8])[2:] == (0x0600, 0x0005))
    if magic[:8] != _CFB and not raw_biff:
        return None
    if Path(path).stat().st_size > 32 * 1024**2:
        # Keep probing bounded; explicit .xls input can use the full reader.
        return None
    import xlrd
    from xlrd.compdoc import CompDocError
    try:
        book = xlrd.open_workbook(str(path), on_demand=True, use_mmap=False,
                                  formatting_info=True, logfile=io.StringIO())
        try:
            if book.biff_version == 80 and book.nsheets > 0:
                return ".xls"
        finally:
            book.release_resources()
    except (xlrd.XLRDError, CompDocError, ValueError, IndexError, struct.error, OverflowError):
        return None
    return None


def detected_workbook(path, declared):
    """Recognize a supported Office source under a different, non-native name.

    Archive handling still precedes this probe. Explicit native suffixes use
    their respective full readers. A signature is routing evidence, never
    permission to ignore a malformed sheet, unavailable formula or later row.
    """
    if declared in _NATIVE_FORMATS:
        return None
    with Path(path).open("rb") as stream:
        magic = stream.read(8)
    if magic[:4] != b"PK\x03\x04":
        return _legacy_signature(path, magic)
    try:
        with zipfile.ZipFile(path) as package:
            names = package.namelist()
            if len(names) != len({name.casefold() for name in names}):
                return None
            if _ods_signature(package):
                return ".ods"
            if any(package.getinfo(name).file_size > 4 * 1024**2
                   for name in ("_rels/.rels", "[Content_Types].xml")):
                return None
            rels = wb.xml(package, "_rels/.rels")
            if rels.tag != _REL + "Relationships" or rels.getroottree().docinfo.doctype:
                return None
            identifiers = [node.get("Id") for node in rels]
            if any(not ident for ident in identifiers) or len(identifiers) != len(set(identifiers)):
                return None
            offices = [part for kind, part in wb.relationships(package, "").values() if kind == "officeDocument"]
            if len(offices) != 1 or package.getinfo(offices[0]).file_size > 32 * 1024**2:
                return None
            main = offices[0]
            types = wb.xml(package, "[Content_Types].xml")
            if types.tag != _CONTENT_TYPES + "Types" or types.getroottree().docinfo.doctype:
                return None
            overrides = [node.get("ContentType") for node in types.findall(_CONTENT_TYPES + "Override")
                         if node.get("PartName") == "/" + main]
            defaults = [node.get("ContentType") for node in types.findall(_CONTENT_TYPES + "Default")
                        if node.get("Extension", "").casefold() == Path(main).suffix.lstrip(".").casefold()]
            if len(overrides) > 1 or len(defaults) > 1:
                return None
            kind = (overrides or defaults or [None])[0]
            if not isinstance(kind, str):
                return None
            if kind.casefold() == "application/vnd.ms-excel.sheet.binary.macroenabled.main":
                if any(package.getinfo(name).file_size > 4 * 1024**2 for name in names if name.endswith(".rels")):
                    return None
                from .source_xlsb import _layout
                # Validate the actual binary workbook structure, sheet
                # declarations and package relationships before routing.
                _layout(package)
                return ".xlsb"
            if kind not in _WORKBOOK_TYPES and kind != _WORD_TYPE:
                return None
            root = wb.xml(package, main)
            if root.getroottree().docinfo.doctype:
                return None
            if kind == _WORD_TYPE:
                if main == "word/document.xml" and root.tag == _WORD + "document" and len(root.findall(_WORD + "body")) == 1:
                    return ".docx"
            elif root.tag == wb.tag("workbook"):
                return _WORKBOOK_TYPES[kind]
    except (zipfile.BadZipFile, KeyError, ValueError, RuntimeError, ET.XMLSyntaxError, struct.error):
        return None
    return None
