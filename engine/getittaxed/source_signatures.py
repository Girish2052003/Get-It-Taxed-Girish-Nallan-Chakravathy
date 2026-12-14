"""Recognize supported SpreadsheetML packages by retained bytes, never ZIP magic alone."""
from __future__ import annotations

from pathlib import Path
import zipfile

from lxml import etree as ET

from . import workbooks as wb

_WORKBOOK_TYPES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml": ".xlsx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml": ".xltx",
    "application/vnd.ms-excel.sheet.macroEnabled.main+xml": ".xlsm",
    "application/vnd.ms-excel.template.macroEnabled.main+xml": ".xltm",
}
_CONTENT_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_WORKBOOK_FORMATS = frozenset({".xlsx", ".xlsm", ".xltx", ".xltm"})


def detected_workbook(path, declared):
    """Recognize an exact supported workbook content type under a non-workbook name.

    Archive handling precedes this probe. Existing workbook readers still
    validate declared workbooks. Do not treat other Office or arbitrary ZIP
    containers as workbooks just because a part is named xl/workbook.xml.
    """
    if declared in _WORKBOOK_FORMATS:
        return None
    with Path(path).open("rb") as stream:
        if stream.read(4) != b"PK\x03\x04":
            return None
    try:
        with zipfile.ZipFile(path) as package:
            if len(package.namelist()) != len(set(package.namelist())):
                return None
            if any(package.getinfo(name).file_size > 4 * 1024**2
                   for name in ("_rels/.rels", "[Content_Types].xml")):
                return None
            links = wb.relationships(package, "")
            offices = [part for kind, part in links.values() if kind == "officeDocument"]
            if len(offices) != 1 or package.getinfo(offices[0]).file_size > 32 * 1024**2:
                return None
            types = wb.xml(package, "[Content_Types].xml")
            if types.tag != _CONTENT_TYPES + "Types":
                return None
            declarations = [node.get("ContentType") for node in types.findall(_CONTENT_TYPES + "Override")
                            if node.get("PartName") == "/" + offices[0]]
            if len(declarations) != 1 or declarations[0] not in _WORKBOOK_TYPES:
                return None
            workbook = wb.xml(package, offices[0])
            if workbook.tag == wb.tag("workbook"):
                return _WORKBOOK_TYPES[declarations[0]]
    except (zipfile.BadZipFile, KeyError, ValueError, RuntimeError, ET.XMLSyntaxError):
        return None
    return None
