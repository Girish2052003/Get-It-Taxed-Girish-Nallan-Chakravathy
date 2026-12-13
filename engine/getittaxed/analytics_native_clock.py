"""Recover a typed Excel midnight only when the original cell proves it."""
from __future__ import annotations

from datetime import datetime, time
from decimal import Decimal
import re
import zipfile

from lxml import etree as ET
from openpyxl.styles.numbers import BUILTIN_FORMATS
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel

from . import workbooks as wb


def _clock_styles(package, links):
    part = next((p for t, p in links.values() if t == "styles"), None)
    if not part:
        return set()
    styles = wb.xml(package, part)
    formats = dict(BUILTIN_FORMATS)
    formats.update({int(n.get("numFmtId")): n.get("formatCode") for n in styles.iter(wb.tag("numFmt"))})
    found = set()
    xfs = styles.find(wb.tag("cellXfs"))
    for i, xf in enumerate(xfs if xfs is not None else ()):
        code = formats.get(int(xf.get("numFmtId", "0")), "").casefold().split(";", 1)[0]
        # Never mistake literals, bracketed controls or escaped text for a clock.
        code = re.sub(r'"[^"]*"|\[[^]]*\]|\\.|_.|\*.', "", code)
        if re.search("[yd]", code) and re.search("h+:m+", code):
            found.add(i)
    return found


def restore_midnight(inventory, table, normalize):
    """The shared audit reader renders all midnight serials as ISO dates.

    A time-bearing column may include midnight. Do not assign midnight to
    date-only cells or text. Check the original stored serial, epoch, clock
    format and exact coordinate before restoring the typed value.
    """
    info = table.info
    if info["format"] not in ("xlsx", "xlsm", "xltx", "xltm"):
        return
    candidates = {}
    for key, position in info["positions"].items():
        if not (normalize(key) in {"timestamp", "transaction timestamp", "datetime", "date time"}
                or any(re.match(r"\d{4}-\d\d-\d\dT\d\d:", str(r.fields[key])) for r in table.records)):
            continue
        for row in table.records:
            if re.fullmatch(r"\d{4}-\d\d-\d\d", str(row.fields[key])):
                candidates[int(row.ref.split(":")[1]), position] = row, key
    if not candidates:
        return
    source = next(f["snapshot_path"] for f in inventory["files"] if f["path"] == info["path"])
    with zipfile.ZipFile(source) as package:
        root, links, layout = wb.package_layout(package)
        styles = _clock_styles(package, links)
        if not styles:
            return
        props = root.find(wb.tag("workbookPr"))
        epoch = (CALENDAR_MAC_1904 if props is not None and props.get("date1904") in ("1", "true")
                 else CALENDAR_WINDOWS_1900)
        parts = [part for name, _, kind, part in layout if name == info["sheet"] and kind == "worksheet"]
        if len(parts) != 1:
            raise ValueError("A worksheet clock cannot be matched to one source sheet.")
        with package.open(parts[0]) as stream:
            for _, row in ET.iterparse(stream, events=("end",), tag=wb.tag("row"),
                                        resolve_entities=False, no_network=True, load_dtd=False):
                for cell in row.findall(wb.tag("c")):
                    coordinate = wb.coordinates(cell.get("r"))
                    if (coordinate not in candidates or int(cell.get("s", "0")) not in styles
                            or cell.get("t", "n") != "n" or cell.find(wb.tag("f")) is not None):
                        continue
                    record, name = candidates[coordinate]
                    serial = cell.findtext(wb.tag("v"))
                    value = Decimal(serial)
                    instant = from_excel(float(serial), epoch)
                    if (value != int(value) or not isinstance(instant, datetime) or instant.time() != time.min
                            or instant.date().isoformat() != record.fields[name]):
                        raise ValueError("A midnight timestamp cannot be verified against its stored value.")
                    record.fields[name] = instant.isoformat()
                    record.midnight[name] = {"cell": cell.get("r"), "serial": serial,
                                             "epoch": epoch.date().isoformat()}
                row.clear()
                while row.getprevious() is not None:
                    del row.getparent()[0]
    if wb.digest_file(source) != info["sha256"]:
        raise ValueError("The verified source changed during timestamp checks.")
