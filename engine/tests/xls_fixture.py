"""Small generated BIFF8/CFB source fixtures; no customer workbook bytes."""
import struct


def record(opcode, payload=b""):
    return struct.pack("<HH", opcode, len(payload)) + payload


def _bof(stream):
    return record(0x0809, struct.pack("<HHHHII", 0x0600, stream, 0x0DBB, 1997, 0x41, 6))


def _compound(workbook):
    """Place the workbook in regular CFB sectors, avoiding a mini-stream."""
    size = max(4096, ((len(workbook) + 511) // 512) * 512)
    count = size // 512
    if count > 124:
        raise ValueError("Synthetic fixture exceeds its single FAT sector")
    end, free, fat_marker = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD
    directory_sector, fat_sector = count, count + 1
    header = (bytes.fromhex("D0CF11E0A1B11AE1") + bytes(16)
              + struct.pack("<HHHHH", 0x003E, 3, 0xFFFE, 9, 6) + bytes(6)
              + struct.pack("<IIIIIIIII", 0, 1, directory_sector, 0, 4096, end, 0, end, 0)
              + struct.pack("<109I", fat_sector, *([free] * 108)))

    def entry(name, kind, child, start, stream_size):
        encoded = (name + "\0").encode("utf-16le")
        return (encoded.ljust(64, b"\0") + struct.pack("<HBBIII", len(encoded), kind, 1, free, free, child)
                + bytes(16) + struct.pack("<IQQIQ", 0, 0, 0, start, stream_size))

    directory = (entry("Root Entry", 5, 1, end, 0)
                 + entry("Workbook", 2, free, 0, size)).ljust(512, b"\0")
    fat = list(range(1, count)) + [end, end, fat_marker]
    fat.extend([free] * (128 - len(fat)))
    return header + workbook.ljust(size, b"\0") + directory + struct.pack("<128I", *fat)


def workbook_bytes(sheets, *, date_system=0, compound=True, global_records=b""):
    """Sheets are {name,cells:[(kind,row0,col0,value)],merges?,visibility?}."""
    texts = list(dict.fromkeys(cell[3] for sheet in sheets for cell in sheet["cells"] if cell[0] == "text"))
    sst = record(0x00FC, struct.pack("<II", len(texts), len(texts)) + b"".join(
        struct.pack("<HB", len(value), 1) + value.encode("utf-16le") for value in texts))
    # XF 0 is General, XF 1 is the built-in short date format.
    general = record(0x00E0, bytes(20))
    date_xf = record(0x00E0, struct.pack("<HH", 0, 14) + bytes(16))
    prefix = (_bof(5) + record(0x0042, struct.pack("<H", 1200))
              + record(0x0022, struct.pack("<H", date_system)) + general + date_xf + sst + global_records)
    bodies = []
    for sheet in sheets:
        cells = []
        for kind, row, col, value in sheet["cells"]:
            address = struct.pack("<HHH", row, col, 1 if kind == "date" else 0)
            if kind == "text":
                cells.append(record(0x00FD, address + struct.pack("<I", texts.index(value))))
            elif kind in {"number", "date"}:
                cells.append(record(0x0203, address + struct.pack("<d", value)))
            elif kind in {"boolean", "error"}:
                cells.append(record(0x0205, address + bytes([value, int(kind == "error")])))
            elif kind == "formula":
                # Syntactically valid constant formula 1+2, deliberately allow a
                # contradictory stored cache to exercise the reader's policy.
                tokens = b"\x1e\x01\x00\x1e\x02\x00\x03"
                if isinstance(value, str):
                    cached = b"\0" * 6 + b"\xff\xff"
                elif type(value) is bool:
                    cached = bytes([1, 0, int(value), 0, 0, 0, 255, 255])
                else:
                    cached = struct.pack("<d", value)
                cells.append(record(0x0006, address + cached + struct.pack("<HIH", 0, 0, len(tokens)) + tokens))
                if isinstance(value, str):
                    cells.append(record(0x0207, struct.pack("<HB", len(value), 1) + value.encode("utf-16le")))
            else:
                raise ValueError(kind)
        merges = sheet.get("merges", [])
        if merges:
            cells.append(record(0x00E5, struct.pack("<H", len(merges)) + b"".join(struct.pack("<4H", *m) for m in merges)))
        bodies.append(_bof(0x10) + b"".join(cells) + record(0x000A))

    def bounds(sheet, offset):
        name = sheet["name"]
        return record(0x0085, struct.pack("<IBBBB", offset, sheet.get("visibility", 0), 0, len(name), 1)
                      + name.encode("utf-16le"))

    offset = len(prefix) + sum(len(bounds(sheet, 0)) for sheet in sheets) + len(record(0x000A))
    entries = []
    for sheet, body in zip(sheets, bodies):
        entries.append(bounds(sheet, offset))
        offset += len(body)
    data = prefix + b"".join(entries) + record(0x000A) + b"".join(bodies)
    return _compound(data) if compound else data
