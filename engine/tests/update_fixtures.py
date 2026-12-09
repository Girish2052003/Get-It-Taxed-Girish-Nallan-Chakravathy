"""Minimal PE metadata for structural updater tests; these bytes cannot execute.

Native release acceptance uses the real built Windows payloads in CI instead.
"""
import struct

from getittaxed.architecture import NATIVE_PAYLOAD_FILES, PLATFORM_MARKER, native_payload_files
from getittaxed.updates import REQUIRED_RELEASE_FILES, required_release_files


def pe_header(architecture="x64", content=b""):
    machine = {"x64": 0x8664, "arm64": 0xaa64, "x86": 0x014c}[architecture]
    data = bytearray(128)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 64)
    data[64:68] = b"PE\0\0"
    struct.pack_into("<H", data, 68, machine)
    struct.pack_into("<H", data, 84, 2)
    struct.pack_into("<H", data, 88, 0x10b if architecture == "x86" else 0x20b)
    return bytes(data) + content


def release_payload(platform="win-x64", *, marker=True, content=b"synthetic metadata fixture"):
    values = {name: content for name in required_release_files(platform)}
    family, architecture = platform.split("-")
    header = {"win": pe_header, "linux": elf_header, "osx": macho_header}[family]
    for name in native_payload_files(platform):
        values["app/" + name] = header(architecture, content)
    if marker:
        values["app/" + PLATFORM_MARKER] = (platform + "\n").encode("ascii")
    return values


def elf_header(architecture="x64", content=b""):
    if architecture == "arm32":
        data = bytearray(52)
        data[:7] = b"\x7fELF\x01\x01\x01"
        struct.pack_into("<HHI", data, 16, 2, 40, 1)
        struct.pack_into("<I", data, 36, 0x05000400)
        struct.pack_into("<H", data, 40, 52)
        return bytes(data) + content
    data = bytearray(64)
    data[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHI", data, 16, 2, {"x64": 62, "arm64": 183}[architecture], 1)
    struct.pack_into("<H", data, 52, 64)
    return bytes(data) + content


def macho_header(architecture="x64", content=b""):
    data = bytearray(32)
    struct.pack_into("<IIIIIIII", data, 0, 0xfeedfacf, {"x64": 0x01000007, "arm64": 0x0100000c}[architecture], 0, 2, 0, 0, 0, 0)
    return bytes(data) + content


def write_payload(root, platform="win-x64", **kwargs):
    values = release_payload(platform, **kwargs)
    for name, value in values.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
        if not platform.startswith("win-"):
            path.chmod(0o755 if name.removeprefix("app/") in native_payload_files(platform) else 0o644)
    return values
