"""Measured process architecture and immutable native application identity.

Host architecture is not an update target: an existing x64 installation on an
ARM64 host must keep receiving x64 updates until an explicit native reinstall.
PE/ELF/Mach-O inspection validates identity only, not evidence that code ran.
"""
from __future__ import annotations

import ctypes
import errno
import json
import os
import platform
import struct
import sys
from contextlib import nullcontext
from pathlib import Path


ESTABLISHED_PACKAGE_TARGETS = frozenset({"win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64", "osx-x64", "osx-arm64"})
# A build/receipt identity is not evidence that an installable release exists.
# ARM32 preparation retains the same native execution gates as other targets.
CANDIDATE_PLATFORMS = frozenset({"linux-arm32"})
SUPPORTED_PLATFORMS = ESTABLISHED_PACKAGE_TARGETS
PLATFORM_MARKER = "engine/getittaxed/release-platform.txt"
NATIVE_PAYLOAD_FILES = ("GetItTaxed.Desktop.exe", "engine/python.exe", "engine/python312.dll")
_PE_ARCHITECTURES = {0x014c: "x86", 0x8664: "x64", 0xaa64: "arm64"}
WINDOWS_10_FIRST_BUILD = 10240
WINDOWS_10_1709_BUILD = 16299
WINDOWS_11_FIRST_BUILD = 22000
_MACH_ARCHITECTURES = {0x01000007: "x64", 0x0100000c: "arm64"}
_ELF_RELEASE_ARCHITECTURES = frozenset({"x86", "x64", "arm64"})
_LINUX_PROCESS_EXECUTABLE = "/proc/self/exe"
_PLATFORM_FORMATS = {"win": "PE", "linux": "ELF", "osx": "Mach-O"}
POSIX_NATIVE_PAYLOAD_FILES = ("GetItTaxed.Desktop", "engine/runtime/bin/python3.12")


class ArchitectureError(ValueError):
    pass


def _elf_header(header):
    if (len(header) < 52 or header[:4] != b"\x7fELF" or header[4] not in (1, 2)
            or header[5] not in (1, 2) or header[6] != 1):
        raise ArchitectureError("A native ELF component has an invalid executable header.")
    bits, byte_order = (32 if header[4] == 1 else 64), ("little" if header[5] == 1 else "big")
    endian = "<" if byte_order == "little" else ">"
    expected_size = 52 if bits == 32 else 64
    if len(header) < expected_size:
        raise ArchitectureError("A native ELF component has a truncated executable header.")
    kind, machine, version = struct.unpack_from(endian + "HHI", header, 16)
    arch = _LINUX_ELF_ABIS.get((machine, header[4], header[5]))
    if arch is None or kind not in (2, 3) or version != 1:
        raise ArchitectureError("A native ELF component has an unsupported architecture, byte order or image type.")
    size = struct.unpack_from(endian + "H", header, 40 if bits == 32 else 52)[0]
    if size != expected_size:
        raise ArchitectureError("A native ELF component has an invalid executable header size.")
    flags = struct.unpack_from(endian + "I", header, 36 if bits == 32 else 48)[0]
    float_abi = None
    if machine == 40:
        if flags & 0x600 == 0x600:
            raise ArchitectureError("An ARM ELF header declares contradictory floating-point ABIs.")
        float_abi = "hard" if flags & 0x400 else "soft" if flags & 0x200 else "unknown"
    if machine == 243:
        if flags & 0x20:
            raise ArchitectureError("The RV64ILP32 ELF ABI is not supported by this identity checker.")
        float_abi = {0: "soft", 2: "single", 4: "double", 6: "quad"}[flags & 6]
    return {"architecture": arch, "bits": bits, "byte_order": byte_order,
            "machine": machine, "flags": flags, "float_abi": float_abi,
            "os_abi": header[7], "abi_version": header[8]}


def elf_metadata(source):
    """Read bounded ELF identity and PT_INTERP, without invoking its loader.

    A missing interpreter is recorded as such; it does not prove that the file
    has no dynamic libraries or that it can execute on this machine.
    """
    context = nullcontext(source) if hasattr(source, "read") else open(source, "rb")
    with context as handle:
        handle.seek(0)
        header = handle.read(64)
        result = _elf_header(header)
        bits, endian = result["bits"], "<" if result["byte_order"] == "little" else ">"
        offset = struct.unpack_from(endian + ("I" if bits == 32 else "Q"), header, 28 if bits == 32 else 32)[0]
        stride, count = struct.unpack_from(endian + "HH", header, 42 if bits == 32 else 54)
        result["interpreter"] = None
        if count == 0:
            return result
        expected_stride = 32 if bits == 32 else 56
        if (stride != expected_stride or not 1 <= count <= 4096
                or not len(header[:52 if bits == 32 else 64]) <= offset <= 16 * 1024**2
                or offset + stride * count > 16 * 1024**2):
            raise ArchitectureError("An ELF program table exceeds its metadata bounds.")
        handle.seek(offset)
        records = handle.read(stride * count)
        if len(records) != stride * count:
            raise ArchitectureError("An ELF program table is truncated.")
        for index in range(count):
            record = struct.unpack_from(endian + ("IIIIIIII" if bits == 32 else "IIQQQQQQ"), records, index * stride)
            if record[0] != 3:  # PT_INTERP
                continue
            position, length = (record[1], record[4]) if bits == 32 else (record[2], record[5])
            if result["interpreter"] is not None or not 2 <= length <= 4096 or not 0 <= position <= 16 * 1024**2:
                raise ArchitectureError("An ELF interpreter has duplicate or invalid metadata.")
            handle.seek(position)
            raw = handle.read(length)
            if len(raw) != length or not raw.endswith(b"\0") or b"\0" in raw[:-1]:
                raise ArchitectureError("An ELF interpreter string is truncated or invalid.")
            try:
                value = raw[:-1].decode("ascii")
            except UnicodeDecodeError as exc:
                raise ArchitectureError("An ELF interpreter path is invalid.") from exc
            if not value.startswith("/") or ".." in value.split("/") or any(ord(char) < 33 for char in value):
                raise ArchitectureError("An ELF interpreter path is not a bounded absolute path.")
            result["interpreter"] = value
        return result


def validate_platform(value, *, allow_preparation=False):
    allowed = SUPPORTED_PLATFORMS | CANDIDATE_PLATFORMS if allow_preparation else SUPPORTED_PLATFORMS
    if not isinstance(value, str) or value not in allowed:
        raise ArchitectureError("This operating system and processor combination has no supported native application payload.")
    return value


def native_payload_files(target, *, allow_preparation=False):
    return NATIVE_PAYLOAD_FILES if validate_platform(target, allow_preparation=allow_preparation).startswith("win-") else POSIX_NATIVE_PAYLOAD_FILES


# Observed ELF machine/class/byte-order combinations are broader than the
# released package allowlist. Recognition alone must never authorize updates.
_LINUX_ELF_ABIS = {
    (3, 1, 1): "x86", (62, 2, 1): "x64", (62, 1, 1): "x32",
    (183, 2, 1): "arm64", (183, 2, 2): "arm64be", (183, 1, 1): "arm64-ilp32",
    (40, 1, 1): "arm32", (40, 1, 2): "arm32be",
    (243, 1, 1): "riscv32", (243, 2, 1): "riscv64",
    (20, 1, 2): "ppc", (20, 1, 1): "ppcle",
    (21, 2, 2): "ppc64", (21, 2, 1): "ppc64le",
    (22, 1, 2): "s390", (22, 2, 2): "s390x",
    (258, 2, 1): "loongarch64",
    (8, 1, 1): "mipsel", (8, 1, 2): "mips",
    (8, 2, 1): "mips64el", (8, 2, 2): "mips64",
}


def linux_kernel_architecture(machine):
    """Normalize kernel-reported machine names, not CPU capability guesses."""
    machine = machine.strip().lower()
    aliases = {
        "amd64": "x64", "x86_64": "x64", "x86": "x86",
        "i386": "x86", "i486": "x86", "i586": "x86", "i686": "x86",
        "aarch64": "arm64", "arm64": "arm64", "aarch64_be": "arm64be",
        "arm64be": "arm64be", "arm64_be": "arm64be", "arm": "arm32", "armhf": "arm32",
        "armel": "arm32", "armeb": "arm32be",
        "riscv32": "riscv32", "riscv64": "riscv64",
        "ppc": "ppc", "powerpc": "ppc", "ppcle": "ppcle",
        "ppc64": "ppc64", "powerpc64": "ppc64", "ppc64le": "ppc64le",
        "powerpc64le": "ppc64le", "s390": "s390", "s390x": "s390x",
        "loongarch64": "loongarch64", "mips": "mips", "mipsel": "mipsel",
        "mips64": "mips64", "mips64el": "mips64el",
    }
    if machine in aliases:
        return aliases[machine]
    if machine in {"armv5l", "armv5tel", "armv6l", "armv7l", "armv7hl", "armv8l"}:
        return "arm32"
    if machine in {"armv5b", "armv6b", "armv7b", "armv8b"}:
        return "arm32be"
    return "unknown"


def linux_process_architecture(source):
    """Observe a running interpreter's executable without loading it."""
    context = nullcontext(source) if hasattr(source, "read") else open(source, "rb")
    with context as handle:
        handle.seek(0)
        return _elf_header(handle.read(64))["architecture"]


def binary_identity(source, *, allow_preparation=False):
    """Inspect bounded executable metadata without loading or running code.

    Fat Mach-O records must name valid, non-overlapping slices whose actual
    thin headers agree. The whole binary is still hash-verified by its caller.
    """
    context = nullcontext(source) if hasattr(source, "read") else open(source, "rb")
    with context as handle:
        handle.seek(0)
        header = handle.read(64)
        if header[:2] == b"MZ":
            handle.seek(0)
            return "PE", {pe_architecture(handle)}
        if header[:4] == b"\x7fELF":
            arch = _elf_header(header)["architecture"]
            if arch not in _ELF_RELEASE_ARCHITECTURES and not (allow_preparation and arch == "arm32"):
                raise ArchitectureError("A native ELF component has an unsupported release architecture.")
            return "ELF", {arch}

        def thin(value):
            if len(value) < 32 or value[:4] not in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"):
                raise ArchitectureError("A native Mach-O slice has an invalid 64-bit header.")
            endian = "<" if value[:4] == b"\xcf\xfa\xed\xfe" else ">"
            cpu, _, kind, count, size = struct.unpack_from(endian + "IIIII", value, 4)
            if cpu not in _MACH_ARCHITECTURES or kind not in (2, 6, 8) or count > 65536 or size > 64 * 1024**2:
                raise ArchitectureError("A native Mach-O component has unsupported executable metadata.")
            return _MACH_ARCHITECTURES[cpu]

        if header[:4] in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"):
            return "Mach-O", {thin(header)}
        fat = {b"\xca\xfe\xba\xbe": (">", False), b"\xbe\xba\xfe\xca": ("<", False),
               b"\xca\xfe\xba\xbf": (">", True), b"\xbf\xba\xfe\xca": ("<", True)}
        if header[:4] in fat:
            endian, wide = fat[header[:4]]
            if len(header) < 8:
                raise ArchitectureError("A universal Mach-O header is truncated.")
            count = struct.unpack_from(endian + "I", header, 4)[0]
            if not 1 <= count <= 16:
                raise ArchitectureError("A universal Mach-O slice count exceeds its inspection bound.")
            stride = 32 if wide else 20
            handle.seek(8)
            records = handle.read(stride * count)
            if len(records) != stride * count:
                raise ArchitectureError("A universal Mach-O slice table is truncated.")
            handle.seek(0, 2)
            total = handle.tell()
            slices, architectures = [], set()
            for index in range(count):
                record = struct.unpack_from(endian + ("IIQQII" if wide else "IIIII"), records, index * stride)
                cpu, _, offset, size, alignment = record[:5]
                if cpu not in _MACH_ARCHITECTURES or alignment > 30 or offset % (1 << alignment) or offset < 8 + len(records) or size < 32 or offset + size > total:
                    raise ArchitectureError("A universal Mach-O slice has invalid bounds or architecture.")
                if any(offset < end and start < offset + size for start, end in slices):
                    raise ArchitectureError("Universal Mach-O slices overlap.")
                handle.seek(offset)
                arch = thin(handle.read(32))
                if arch != _MACH_ARCHITECTURES[cpu] or arch in architectures:
                    raise ArchitectureError("A universal Mach-O slice disagrees with its architecture table.")
                slices.append((offset, offset + size))
                architectures.add(arch)
            return "Mach-O", architectures
        raise ArchitectureError("The native component has no supported PE, ELF or Mach-O executable header.")


def binary_architectures(source):
    return binary_identity(source)[1]


def pe_architecture(source):
    """Read bounded DOS/PE headers from a path or an already open binary stream."""
    context = nullcontext(source) if hasattr(source, "read") else open(source, "rb")
    with context as handle:
        header = handle.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise ArchitectureError("A native application component has no valid DOS/PE header.")
        offset = struct.unpack_from("<I", header, 60)[0]
        if not 64 <= offset <= 1024 * 1024:
            raise ArchitectureError("A native application component has an invalid PE header offset.")
        handle.seek(offset)
        coff = handle.read(26)
        if len(coff) != 26 or coff[:4] != b"PE\0\0":
            raise ArchitectureError("A native application component has no valid PE signature.")
        architecture = _PE_ARCHITECTURES.get(struct.unpack_from("<H", coff, 4)[0])
        optional_size = struct.unpack_from("<H", coff, 20)[0]
        optional_magic = struct.unpack_from("<H", coff, 24)[0]
        if architecture is None or optional_size < 2 or optional_magic != (0x10b if architecture == "x86" else 0x20b):
            raise ArchitectureError("A native application component has an unsupported PE architecture.")
        return architecture


def pe_imports(source):
    """Read bounded direct/delayed PE imports without loading executable code.

    Only import metadata is read, even for large GPU libraries. Malformed or
    unsupported tables fail closed; an empty result is never a parsing fallback.
    """
    context = nullcontext(source) if hasattr(source, "read") else open(source, "rb")
    with context as handle:
        read_bytes = 0

        def read_at(position, count):
            nonlocal read_bytes
            if position < 0 or position + count > 8 * 1024**3 or not 0 <= count <= 1024**2:
                raise ArchitectureError("A PE import metadata read exceeds its bounds.")
            read_bytes += count
            if read_bytes > 8 * 1024**2:
                raise ArchitectureError("PE import metadata exceeds its inspection budget.")
            try:
                handle.seek(position)
                value = handle.read(count)
            except (OSError, ValueError) as exc:
                raise ArchitectureError("PE import metadata could not be read.") from exc
            if len(value) != count:
                raise ArchitectureError("A PE import header or table is truncated.")
            return value

        dos = read_at(0, 64)
        if dos[:2] != b"MZ":
            raise ArchitectureError("A PE import image has no DOS executable header.")
        pe = struct.unpack_from("<I", dos, 60)[0]
        if not 64 <= pe <= 1024**2:
            raise ArchitectureError("A PE import image has an invalid header offset.")
        coff = read_at(pe, 24)
        if coff[:4] != b"PE\0\0":
            raise ArchitectureError("A PE import image has no PE signature.")
        machine, section_count = struct.unpack_from("<HH", coff, 4)
        optional_size = struct.unpack_from("<H", coff, 20)[0]
        if machine not in _PE_ARCHITECTURES or not 1 <= section_count <= 96 or not 96 <= optional_size <= 4096:
            raise ArchitectureError("A PE import image has unsupported header bounds.")
        optional = read_at(pe + 24, optional_size)
        magic = struct.unpack_from("<H", optional)[0]
        if magic != (0x10b if machine == 0x14c else 0x20b):
            raise ArchitectureError("A PE import image has an incompatible optional header.")
        directory_start = 96 if magic == 0x10b else 112
        if optional_size < directory_start:
            raise ArchitectureError("A PE import image has a truncated data directory.")
        directory_count = struct.unpack_from("<I", optional, directory_start - 4)[0]
        if directory_count > (optional_size - directory_start) // 8:
            raise ArchitectureError("A PE data directory exceeds its optional header.")
        headers_size = struct.unpack_from("<I", optional, 60)[0]
        section_data = read_at(pe + 24 + optional_size, section_count * 40)
        sections = [struct.unpack_from("<IIII", section_data, index * 40 + 8) for index in range(section_count)]

        def location(rva, count=1):
            if not 0 < rva <= 0xffffffff or rva + count > 0x100000000:
                raise ArchitectureError("A PE import references an invalid address.")
            candidates = []
            if rva < headers_size and rva + count <= headers_size:
                candidates.append((rva, headers_size - rva))
            for virtual_size, virtual, raw_size, raw in sections:
                displacement = rva - virtual
                if 0 <= displacement < max(virtual_size, raw_size) and displacement + count <= raw_size:
                    candidates.append((raw + displacement, raw_size - displacement))
            if len(candidates) != 1:
                raise ArchitectureError("A PE import points outside a unique stored region.")
            return candidates[0]

        def name(rva):
            position, available = location(rva)
            value = read_at(position, min(available, 4096))
            end = value.find(b"\0")
            if end <= 0:
                raise ArchitectureError("A PE import library name is missing or unterminated.")
            try:
                text = value[:end].decode("ascii")
            except UnicodeDecodeError as exc:
                raise ArchitectureError("A PE import library name is invalid.") from exc
            if any(ord(character) < 33 or character in "/\\:" for character in text):
                raise ArchitectureError("A PE import library name contains an unsupported path.")
            return text.lower()

        imports = set()
        for index, stride, name_index in ((1, 20, 3), (13, 32, 1)):
            if index >= directory_count:
                continue
            rva, size = struct.unpack_from("<II", optional, directory_start + index * 8)
            if not rva and not size:
                continue
            if not rva or not stride <= size <= stride * 4096:
                raise ArchitectureError("A PE import table has an unsupported size.")
            start, _ = location(rva, size)
            table = read_at(start, size)
            terminated = False
            for offset in range(0, size - stride + 1, stride):
                descriptor = struct.unpack_from("<" + "I" * (stride // 4), table, offset)
                if not any(descriptor):
                    terminated = True
                    break
                # Absolute-address delay imports cannot establish a dependable
                # RVA without additional relocation semantics. Reject them.
                if index == 13 and descriptor[0] != 1:
                    raise ArchitectureError("Unsupported absolute-address PE delay imports.")
                imports.add(name(descriptor[name_index]))
            if not terminated:
                raise ArchitectureError("A PE import table is unterminated.")
        return sorted(imports)


class _SystemInfo(ctypes.Structure):
    _fields_ = [("architecture", ctypes.c_ushort), ("reserved", ctypes.c_ushort),
                ("page_size", ctypes.c_uint32), ("minimum_address", ctypes.c_void_p),
                ("maximum_address", ctypes.c_void_p), ("active_mask", ctypes.c_size_t),
                ("processors", ctypes.c_uint32), ("processor_type", ctypes.c_uint32),
                ("allocation_granularity", ctypes.c_uint32), ("processor_level", ctypes.c_ushort),
                ("processor_revision", ctypes.c_ushort)]


class ProcessMachineInformation(ctypes.Structure):
    _fields_ = [("ProcessMachine", ctypes.c_ushort), ("Res0", ctypes.c_ushort),
                ("MachineAttributes", ctypes.c_uint32)]


def windows_build_number():
    """Return a measured Windows 10+ build, or zero when it is unavailable."""
    try:
        version = sys.getwindowsversion()
        # A compatibility manifest can change the version reported to an app.
        major, _, build = getattr(version, "platform_version", None) or (
            version.major, version.minor, version.build)
        if type(major) is int and major >= 10 and type(build) is int and build > 0:
            return build
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    return 0


def _process_pe(executable):
    try:
        return pe_architecture(executable) if executable else "unknown"
    except (ArchitectureError, OSError):
        return "unknown"


def _legacy_windows_architecture(kernel32, executable):
    info = _SystemInfo()
    native_query = kernel32.GetNativeSystemInfo
    native_query.argtypes, native_query.restype = [ctypes.POINTER(_SystemInfo)], None
    native_query(ctypes.byref(info))
    process = _process_pe(executable)
    native = "arm64" if info.architecture == 12 else "unknown"
    # GetNativeSystemInfo can report Intel under ARM64 emulation. Accept x64
    # only before Windows 10 1709, when IsWow64Process2 could be absent and
    # x64 emulation on ARM64 was unavailable. Never mask a failed modern query.
    if (info.architecture == 9 and process == "x64" and not hasattr(kernel32, "IsWow64Process2")
            and WINDOWS_10_FIRST_BUILD <= windows_build_number() < WINDOWS_10_1709_BUILD):
        native = "x64"
    return native, process, "GetNativeSystemInfo+process_PE"


def windows_process_architecture(kernel32, process_handle, *, executable=None):
    """Measure an actual process, including x64 without WOW64 on ARM64.

    A zero IsWow64Process2 process machine means no WOW64 namespace, not native
    execution. Windows 11's explicit process-machine query resolves that case:
    https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/ns-processthreadsapi-process_machine_information
    https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/ne-processthreadsapi-machine_attributes
    """
    query = getattr(kernel32, "IsWow64Process2", None)
    if query is None:
        return _legacy_windows_architecture(kernel32, executable)
    query.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort)]
    query.restype = ctypes.c_int
    wow_machine, native_machine = ctypes.c_ushort(), ctypes.c_ushort()
    if not query(process_handle, ctypes.byref(wow_machine), ctypes.byref(native_machine)):
        raise OSError("IsWow64Process2 did not return a process/host observation.")
    native = _PE_ARCHITECTURES.get(native_machine.value, "unknown")
    try:
        actual_query = kernel32.GetProcessInformation
        actual_query.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                ctypes.POINTER(ProcessMachineInformation), ctypes.c_uint32]
        actual_query.restype = ctypes.c_int
        actual = ProcessMachineInformation()
        if actual_query(process_handle, 9, ctypes.byref(actual), ctypes.sizeof(actual)):
            process = _PE_ARCHITECTURES.get(actual.ProcessMachine, "unknown")
            if wow_machine.value and wow_machine.value != actual.ProcessMachine:
                process = "unknown"
            return native, process, "IsWow64Process2+GetProcessInformation(ProcessMachineTypeInfo)"
    except (AttributeError, OSError):
        pass
    if native == "arm64" and wow_machine.value == 0:
        # ProcessMachineTypeInfo arrived in Windows 11. On Windows 10 the
        # ARM64 host observation must agree with the running native PE image.
        if (WINDOWS_10_1709_BUILD <= windows_build_number() < WINDOWS_11_FIRST_BUILD
                and _process_pe(executable) == "arm64"):
            return native, "arm64", "IsWow64Process2+process_PE"
        return native, "unknown", "IsWow64Process2; explicit ARM64 process-machine query unavailable"
    # Windows 10 / Server 2022 may lack ProcessMachineTypeInfo. Their native
    # x64 and explicit WOW64 guest observations remain unambiguous.
    process = native if wow_machine.value == 0 else _PE_ARCHITECTURES.get(wow_machine.value, "unknown")
    return native, process, "IsWow64Process2"


def _windows_architecture(kernel32=None, executable=None):
    if kernel32 is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    current = kernel32.GetCurrentProcess
    current.argtypes, current.restype = [], ctypes.c_void_p
    try:
        return windows_process_architecture(kernel32, current(), executable=executable or sys.executable)
    except (AttributeError, OSError):
        return _legacy_windows_architecture(kernel32, executable or sys.executable)


def _darwin_sysctl_int(name):
    """Read exactly one native integer and preserve a missing-node errno."""
    try:
        library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        query = library.sysctlbyname
        query.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]
        query.restype = ctypes.c_int
        value, size = ctypes.c_int(), ctypes.c_size_t(ctypes.sizeof(ctypes.c_int))
        ctypes.set_errno(0)
        result = query(name.encode("ascii"), ctypes.byref(value), ctypes.byref(size), None, 0)
        if result != 0:
            return None, ctypes.get_errno() or errno.EIO
        if size.value != ctypes.sizeof(value):
            return None, errno.EIO
        return value.value, 0
    except (AttributeError, OSError):
        return None, errno.EIO


def _darwin_native_architecture(measured):
    """Use native CPU/translation facts; an x64 process label is insufficient.

    Intel macOS can omit hw.optional.arm64. Apple explicitly distinguishes
    ENOENT on sysctl.proc_translated (native) from other failures (unknown):
    https://developer.apple.com/documentation/apple-silicon/about-the-rosetta-translation-environment
    hw.cputype is the fixed-size hardware CPU-type query in XNU kern_mib.c.
    """
    names = ("hw.cputype", "hw.optional.arm64", "sysctl.proc_translated")
    observations = {name: _darwin_sysctl_int(name) for name in names}
    # Intel's hardware CPU family may be CPU_TYPE_X86 (7), unlike the
    # executable's CPU_TYPE_X86_64. Measure its 64-bit capability separately.
    if observations["hw.cputype"] == (7, 0):
        observations["hw.cpu64bit_capable"] = _darwin_sysctl_int("hw.cpu64bit_capable")
    source = "sysctlbyname " + "; ".join(
        name + "=" + (str(value) if error == 0 else "errno:" + str(error))
        for name, (value, error) in observations.items()) + "; executable header identifies process"
    (cpu_type, cpu_error), (arm, arm_error), (translated, translated_error) = (
        observations[name] for name in names)
    if cpu_error or cpu_type not in {7, *_MACH_ARCHITECTURES}:
        return "unknown", source
    if cpu_type == 7 and observations["hw.cpu64bit_capable"] != (1, 0):
        return "unknown", source
    if arm_error not in {0, errno.ENOENT} or arm_error == 0 and arm not in {0, 1}:
        return "unknown", source
    if translated_error not in {0, errno.ENOENT} or translated_error == 0 and translated not in {0, 1}:
        return "unknown", source
    if translated_error == 0 and translated == 1:
        # A positive Rosetta observation establishes Apple Silicon even if a
        # translated hw.cputype reports x64. Explicit contradictory facts fail.
        if arm_error == 0 and arm == 0 or measured not in {"x86_64", "amd64"}:
            return "unknown", source
        return "arm64", source
    cpu_arch = "x64" if cpu_type == 7 else _MACH_ARCHITECTURES[cpu_type]
    if cpu_arch == "x64" and (arm_error == errno.ENOENT or arm == 0) and measured in {"x86_64", "amd64"}:
        return "x64", source
    if cpu_arch == "arm64" and arm_error == 0 and arm == 1 and measured in {"arm64", "aarch64"}:
        return "arm64", source
    return "unknown", source


def _linux_architecture():
    native = linux_kernel_architecture(platform.machine())
    source = "Linux uname (environment-visible kernel)"
    for executable, description in ((_LINUX_PROCESS_EXECUTABLE, "running process ELF"),
                                    (sys.executable, "interpreter file ELF")):
        try:
            process = linux_process_architecture(executable)
        except OSError:
            continue
        except ArchitectureError:
            break
        return native, process, source + "; " + description
    return native, "unknown", source + "; process ELF unavailable"


def architecture_info():
    system = platform.system()
    measured = platform.machine().lower()
    native = process = "unknown"
    source = "unavailable"
    if os.name == "nt":
        try:
            native, process, source = _windows_architecture()
        except (AttributeError, OSError):
            pass
    elif system == "Linux":
        native, process, source = _linux_architecture()
    else:
        native = process = linux_kernel_architecture(measured)
        source = "kernel machine and executable header"
        try:
            candidates = binary_architectures(sys.executable)
            process = next(iter(candidates)) if len(candidates) == 1 else process if process in candidates else "unknown"
        except (ArchitectureError, OSError):
            process = "unknown"
        if system == "Darwin":
            # A Rosetta process can report x86_64 even on an Apple Silicon host.
            native, source = _darwin_native_architecture(measured)
    known = native != "unknown" and process != "unknown"
    # Linux measurements describe the visible execution environment. Neither
    # compatibility ABIs nor a matching translated environment attest the host.
    emulated = native != process if known and system != "Linux" else None
    prefix = "win" if os.name == "nt" else {"Linux": "linux", "Darwin": "osx"}.get(system)
    native_platform, process_platform = f"{prefix}-{native}", f"{prefix}-{process}"
    return {"system": system, "native_arch": native, "process_arch": process,
            "emulated": emulated,
            "native_platform": native_platform if native_platform in SUPPORTED_PLATFORMS else None,
            "process_platform": process_platform if process_platform in SUPPORTED_PLATFORMS else None,
            "detected_native_platform": native_platform if prefix and native != "unknown" else None,
            "detected_process_platform": process_platform if prefix and process != "unknown" else None,
            "kernel_machine": measured, "process_bitness": struct.calcsize("P") * 8,
            "byte_order": sys.byteorder,
            "source": source}


def matching_environment(info, target, *, allow_preparation=False):
    """Check execution ABI identity for a separate, exercised platform gate."""
    prefix = "detected_" if allow_preparation and target in CANDIDATE_PLATFORMS else ""
    if info.get(prefix + "native_platform") != target or info.get(prefix + "process_platform") != target:
        return False
    if target.startswith("linux-"):
        source = info.get("source")
        return ("emulated" in info and info["emulated"] is None
                and isinstance(source, str) and source.endswith("; running process ELF"))
    return info.get("emulated") is False


def validate_payload_platform(expected, opener, marker_present=False, *, allow_preparation=False):
    """Validate already authenticated payload bytes without executing them."""
    expected = validate_platform(expected, allow_preparation=allow_preparation)
    if marker_present:
        with opener(PLATFORM_MARKER) as handle:
            raw = handle.read(65)
        if len(raw) > 64:
            raise ArchitectureError("The application platform marker is invalid.")
        try:
            marker = raw.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise ArchitectureError("The application platform marker is invalid.") from exc
        if marker != expected:
            raise ArchitectureError("The application platform marker disagrees with its release manifest.")
    expected_os, expected_arch = expected.split("-")
    for relative in native_payload_files(expected, allow_preparation=allow_preparation):
        with opener(relative) as handle:
            actual_format, architectures = binary_identity(handle, allow_preparation=allow_preparation)
        if actual_format != _PLATFORM_FORMATS[expected_os] or architectures != {expected_arch}:
            raise ArchitectureError("A native application component does not match the release platform: " + relative)
        if expected == "linux-arm32":
            with opener(relative) as handle:
                if elf_metadata(handle)["float_abi"] != "hard":
                    raise ArchitectureError("An ARM32 application component does not declare the required hard-float ABI: " + relative)
    return expected


def installed_platform(app_dir=None):
    """Pin updates to actual installed binaries, including legacy markerless x64."""
    app = Path(app_dir) if app_dir is not None else Path(__file__).resolve().parents[2]
    if not app.is_dir():
        raise ArchitectureError("The installed application architecture could not be established.")
    applications = [app / name for name in (NATIVE_PAYLOAD_FILES[0], POSIX_NATIVE_PAYLOAD_FILES[0]) if (app / name).is_file()]
    if len(applications) != 1:
        raise ArchitectureError("The installed application must have one unambiguous native desktop executable.")
    form, architectures = binary_identity(applications[0])
    if len(architectures) != 1:
        raise ArchitectureError("The installed application must declare one update architecture.")
    prefix = {value: key for key, value in _PLATFORM_FORMATS.items()}[form]
    actual = validate_platform(prefix + "-" + next(iter(architectures)))
    receipt = app / "installed-release.json"
    if receipt.exists():
        if receipt.stat().st_size > 16 * 1024 * 1024:
            raise ArchitectureError("The installed application receipt exceeds its resource budget.")
        try:
            manifest = json.loads(receipt.read_text(encoding="utf-8"))
            recorded = validate_platform(manifest.get("platform"))
        except (ValueError, AttributeError) as exc:
            raise ArchitectureError("The installed application has an invalid platform receipt.") from exc
        if recorded != actual:
            raise ArchitectureError("The installed release platform disagrees with its application binaries.")
    return validate_payload_platform(actual, lambda name: (app / name).open("rb"), (app / PLATFORM_MARKER).exists())
