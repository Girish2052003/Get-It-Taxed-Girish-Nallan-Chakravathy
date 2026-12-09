"""Minimal PE metadata for structural updater tests; these bytes cannot execute.

Native release acceptance uses the real built Windows payloads in CI instead.
"""
import struct

from getittaxed.architecture import NATIVE_PAYLOAD_FILES, PLATFORM_MARKER
from getittaxed.updates import REQUIRED_RELEASE_FILES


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
    values = {name: content for name in REQUIRED_RELEASE_FILES}
    for name in NATIVE_PAYLOAD_FILES:
        values["app/" + name] = pe_header(platform.removeprefix("win-"), content)
    if marker:
        values["app/" + PLATFORM_MARKER] = (platform + "\n").encode("ascii")
    return values


def write_payload(root, platform="win-x64", **kwargs):
    values = release_payload(platform, **kwargs)
    for name, value in values.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
    return values
