"""Bounded native-slice dependency inspection for authenticated macOS runtimes."""
from __future__ import annotations

from pathlib import Path
import posixpath
import struct

from .architecture import ArchitectureError, binary_identity


def macho_dependencies(path, architecture):
    kind, architectures = binary_identity(path)
    if kind != "Mach-O" or architecture not in architectures:
        raise ArchitectureError("A macOS runtime image has no matching native Mach-O slice.")
    cpu = {"x64": 0x01000007, "arm64": 0x0100000C}[architecture]
    with Path(path).open("rb") as handle:
        slice_size = Path(path).stat().st_size
        header = handle.read(64)
        offset = 0
        fat = {b"\xca\xfe\xba\xbe": (">", False), b"\xbe\xba\xfe\xca": ("<", False),
               b"\xca\xfe\xba\xbf": (">", True), b"\xbf\xba\xfe\xca": ("<", True)}
        if header[:4] in fat:
            endian, wide = fat[header[:4]]
            count = struct.unpack_from(endian + "I", header, 4)[0]
            stride = 32 if wide else 20
            handle.seek(8)
            entries = handle.read(stride * count)
            for index in range(count):
                record = struct.unpack_from(endian + ("IIQQII" if wide else "IIIII"), entries, stride * index)
                if record[0] == cpu:
                    offset = record[2]
                    slice_size = record[3]
                    break
            handle.seek(offset)
            header = handle.read(32)
        endian = "<" if header[:4] == b"\xcf\xfa\xed\xfe" else ">"
        count, length = struct.unpack_from(endian + "II", header, 16)
        if count > 8192 or length > 1024**2 or length + 32 > slice_size:
            raise ArchitectureError("Mach-O loader commands exceed their inspection budget.")
        handle.seek(offset + 32)
        commands = handle.read(length)
    if len(commands) != length:
        raise ArchitectureError("Mach-O loader commands are truncated.")
    libraries, rpaths, minimum = [], [], None
    cursor = 0
    for _ in range(count):
        if cursor + 8 > length:
            raise ArchitectureError("Mach-O loader command count is inconsistent.")
        command, size = struct.unpack_from(endian + "II", commands, cursor)
        if size < 8 or size % 8 or cursor + size > length:
            raise ArchitectureError("Mach-O loader command has invalid bounds.")
        entry = commands[cursor:cursor + size]
        if command in {0xC, 0x80000018, 0x8000001F, 0x20, 0x80000023, 0x8000001C}:
            minimum_size = 12 if command == 0x8000001C else 24
            if size < minimum_size:
                raise ArchitectureError("Mach-O library/rpath command is truncated.")
            start = struct.unpack_from(endian + "I", entry, 8)[0]
            end = entry.find(b"\0", start)
            if start < minimum_size or end < start or end - start > 4096:
                raise ArchitectureError("Mach-O library/rpath text has invalid bounds.")
            try:
                name = entry[start:end].decode("utf-8", "strict")
            except UnicodeError as exc:
                raise ArchitectureError("Mach-O library/rpath text has invalid encoding.") from exc
            if not name:
                raise ArchitectureError("Mach-O library/rpath text is empty.")
            if command == 0x8000001C:
                rpaths.append(name)
            else:
                libraries.append({"path": name, "weak": command == 0x80000018})
        elif command in {0x24, 0x32}:
            position = 12 if command == 0x32 else 8
            if size < position + 4:
                raise ArchitectureError("Mach-O minimum-system command is truncated.")
            value = struct.unpack_from(endian + "I", entry, position)[0]
            minimum = [value >> 16, value >> 8 & 255, value & 255]
        cursor += size
    if cursor != length:
        raise ArchitectureError("Mach-O loader commands do not cover their declared region.")
    return {"libraries": libraries, "rpaths": rpaths, "minimum_macos": minimum}


def validate_macho_dependencies(directory, executable, population, architecture):
    root = Path(directory).resolve()
    main_directory = (root / executable).parent
    native = {item["path"] for item in population if architecture in item["architectures"]}
    parsed = {name: macho_dependencies(root / name, architecture) for name in native}
    checked = []

    def expand(value, loader):
        if value == "@loader_path" or value.startswith("@loader_path/"):
            path = loader.parent / value.removeprefix("@loader_path").lstrip("/")
        elif value == "@executable_path" or value.startswith("@executable_path/"):
            path = main_directory / value.removeprefix("@executable_path").lstrip("/")
        elif not value.startswith(("@", "/")):
            path = loader.parent / value
        else:
            return None
        resolved = path.resolve()
        return resolved.relative_to(root).as_posix() if resolved.is_relative_to(root) else None

    for name in sorted(native):
        loader = root / name
        data = parsed[name]
        for library in data["libraries"]:
            value = library["path"]
            if value.startswith("/") and posixpath.normpath(value).startswith(("/usr/lib/", "/System/Library/")):
                checked.append({"image": name, "reference": value, "resolution": "system_library"})
                continue
            candidates = []
            if value.startswith("@rpath/"):
                suffix = value[len("@rpath/"):]
                for rpath in [*data["rpaths"], *parsed[executable]["rpaths"]]:
                    resolved = expand(rpath.rstrip("/") + "/" + suffix, loader)
                    if resolved is not None:
                        candidates.append(resolved)
            else:
                resolved = expand(value, loader)
                if resolved is not None:
                    candidates.append(resolved)
            selected = next((candidate for candidate in candidates if candidate in native), None)
            if selected is None:
                raise ArchitectureError("A native Mach-O loader reference has no matching authenticated in-package or system library: " + name + " -> " + value)
            checked.append({"image": name, "reference": value, "resolution": selected})
    return {"native_slice_loader_references": checked,
            "minimum_macos_by_native_image": {name: value["minimum_macos"] for name, value in parsed.items()},
            "scope": "Declared native Mach-O dependencies; arbitrary dynamic loading and inference still require native runtime testing."}
