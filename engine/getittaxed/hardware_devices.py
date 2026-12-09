"""Bounded, read-only OS and vendor observations; no inference benchmarking.

Native graphics APIs run in a disposable subprocess so a stalled driver cannot
block the host indefinitely. All commands are fixed argument lists without a
shell, setters, downloaded helpers or privileged operations.
"""
from __future__ import annotations

import csv
import ctypes
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import uuid


MIB = 1024 ** 2
MAX_OUTPUT = MIB


def bounded_command(arguments, *, timeout=5, max_bytes=MAX_OUTPUT):
    """Return bounded stdout or an explicit unavailable reason, never stderr."""
    output = bytearray()
    overflow = threading.Event()
    try:
        process = subprocess.Popen(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, shell=False,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                                   start_new_session=os.name != "nt")
    except (OSError, ValueError):
        return None, "The read-only hardware query is unavailable."

    def terminate():
        try:
            if os.name != "nt":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except (OSError, ProcessLookupError):
            pass

    def collect():
        try:
            while True:
                block = process.stdout.read(65536)
                if not block:
                    return
                if len(output) + len(block) > max_bytes:
                    overflow.set()
                    terminate()
                    return
                output.extend(block)
        except (OSError, ValueError):
            pass

    reader = threading.Thread(target=collect, daemon=True)
    reader.start()
    error = None
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        error = "The read-only hardware query exceeded its time budget."
        terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
    reader.join(timeout=1)
    if reader.is_alive():
        terminate()
        return None, "The hardware query did not close its output stream."
    process.stdout.close()
    if overflow.is_set():
        return None, "The hardware query exceeded its output budget."
    if error or process.returncode != 0:
        return None, error or "The read-only hardware query failed."
    try:
        return output.decode("utf-8", errors="strict"), None
    except UnicodeError:
        return None, "The hardware query returned an unsupported encoding."


def _read(path, limit=65536):
    try:
        with Path(path).open("r", encoding="utf-8", errors="strict") as stream:
            value = stream.read(limit + 1)
        return value if len(value) <= limit else None
    except (OSError, UnicodeError):
        return None


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
        return result if result >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def _pci(value):
    match = re.fullmatch(r"([0-9a-fA-F]{4,8}):([0-9a-fA-F]{2}):([0-9a-fA-F]{2})\.([0-7])", str(value).strip())
    return f"{int(match[1], 16):04x}:{match[2].lower()}:{match[3].lower()}.{match[4]}" if match else None


def _nvidia_devices(text):
    """Parse the explicitly requested vendor CSV; N/A stays unknown."""
    devices = []
    for fields in csv.reader(io.StringIO(text), skipinitialspace=True):
        if not fields or not any(item.strip() for item in fields):
            continue
        if len(fields) != 6:
            raise ValueError("NVIDIA returned an unexpected telemetry row.")
        index, name, bus, total, free, driver = (item.strip() for item in fields)
        total, free = _number(total), _number(free)
        if not name or _number(index) is None or total is not None and free is not None and free > total:
            raise ValueError("NVIDIA returned inconsistent telemetry.")
        devices.append({"id": "nvidia:" + index, "name": name, "vendor": "NVIDIA",
                        "pci_bus_id": _pci(bus), "memory_total_bytes": total * MIB if total is not None else None,
                        "memory_available_bytes": free * MIB if free is not None else None,
                        "memory_kind": "device", "unified_memory": None, "software": False,
                        "driver_version": driver or None, "sources": ["NVIDIA nvidia-smi read-only GPU query"],
                        "acceleration": [{"backend": "CUDA", "status": "driver_detected",
                                          "inference_verified": False, "source": "NVIDIA driver telemetry"}]})
    return devices


def _linux_devices(root=Path("/sys/class/drm")):
    devices, warnings = [], []
    if not root.is_dir():
        return devices, ["Linux DRM graphics-device metadata is unavailable."]
    for card in sorted(root.glob("card[0-9]*")):
        if not re.fullmatch(r"card\d+", card.name):
            continue
        device = card / "device"
        vendor, product = [(_read(device / name) or "").strip() or None for name in ("vendor", "device")]
        values = {}
        for line in (_read(device / "uevent") or "").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value
        try:
            driver = (device / "driver").resolve().name if (device / "driver").is_symlink() else values.get("DRIVER")
        except OSError:
            driver = values.get("DRIVER")
        total, used = [_number((_read(device / name) or "").strip())
                       for name in ("mem_info_vram_total", "mem_info_vram_used")]
        available = total - used if total is not None and used is not None and used <= total else None
        if total is not None and used is not None and used > total:
            warnings.append("A Linux graphics driver returned inconsistent VRAM usage; available VRAM remains unknown.")
        sources = ["Linux DRM sysfs device metadata"]
        if total is not None:
            sources.append("Linux AMDGPU mem_info_vram_total/mem_info_vram_used")
        acceleration = []
        if driver == "amdgpu":
            acceleration.append({"backend": "ROCm", "status": "device_accessible" if os.access("/dev/kfd", os.R_OK | os.W_OK) else "kernel_driver_detected",
                                 "inference_verified": False, "source": "AMDGPU driver and /dev/kfd access"})
        elif driver == "nvidia":
            acceleration.append({"backend": "CUDA", "status": "kernel_driver_detected",
                                 "inference_verified": False, "source": "Linux DRM driver binding"})
        devices.append({"id": "drm:" + card.name, "name": (_read(device / "label") or "").strip() or None,
                        "vendor_id": vendor, "device_id": product, "driver": driver,
                        "pci_bus_id": _pci(values.get("PCI_SLOT_NAME")),
                        "memory_total_bytes": total, "memory_available_bytes": available,
                        "memory_kind": "device" if total else "unknown", "unified_memory": None,
                        "software": None, "sources": sources, "acceleration": acceleration})
    return devices, warnings


def _windows_devices():
    """DXGI adapter memory is capacity; it is not guessed free VRAM."""
    class Guid(ctypes.Structure):
        _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    class Luid(ctypes.Structure):
        _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_int32)]

    class Description(ctypes.Structure):
        _fields_ = [("description", ctypes.c_wchar * 128), ("vendor", ctypes.c_uint32),
                    ("device", ctypes.c_uint32), ("subsystem", ctypes.c_uint32), ("revision", ctypes.c_uint32),
                    ("dedicated_video", ctypes.c_size_t), ("dedicated_system", ctypes.c_size_t),
                    ("shared_system", ctypes.c_size_t), ("luid", Luid), ("flags", ctypes.c_uint32)]

    def method(pointer, index, result, *arguments):
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *arguments)(table[index])

    dxgi = ctypes.WinDLL("dxgi", use_last_error=True)
    dxgi.CreateDXGIFactory1.argtypes = [ctypes.POINTER(Guid), ctypes.POINTER(ctypes.c_void_p)]
    dxgi.CreateDXGIFactory1.restype = ctypes.c_int32
    identifier = Guid((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le))
    factory = ctypes.c_void_p()
    result = dxgi.CreateDXGIFactory1(ctypes.byref(identifier), ctypes.byref(factory))
    if result < 0 or not factory.value:
        raise OSError("DXGI adapter discovery failed.")
    devices, warnings = [], []
    try:
        enumerate_adapter = method(factory, 12, ctypes.c_int32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))
        for index in range(128):
            adapter = ctypes.c_void_p()
            result = enumerate_adapter(factory, index, ctypes.byref(adapter))
            if result & 0xFFFFFFFF == 0x887A0002:  # DXGI_ERROR_NOT_FOUND
                break
            if result < 0 or not adapter.value:
                raise OSError("DXGI could not enumerate every adapter.")
            try:
                description = Description()
                if method(adapter, 10, ctypes.c_int32, ctypes.POINTER(Description))(adapter, ctypes.byref(description)) < 0:
                    raise OSError("DXGI did not return adapter memory metadata.")
                devices.append({"id": f"dxgi:{description.luid.high & 0xFFFFFFFF:08x}{description.luid.low:08x}",
                                "name": description.description, "vendor_id": f"0x{description.vendor:04x}",
                                "device_id": f"0x{description.device:04x}", "memory_total_bytes": int(description.dedicated_video),
                                "memory_available_bytes": None, "shared_memory_limit_bytes": int(description.shared_system),
                                "memory_kind": "device", "unified_memory": None,
                                "software": bool(description.flags & 2), "sources": ["Windows DXGI GetDesc1"],
                                "acceleration": []})
            finally:
                method(adapter, 2, ctypes.c_uint32)(adapter)
        else:
            warnings.append("DXGI adapter inventory exceeded the 128-device observation budget; the inventory is incomplete.")
    finally:
        method(factory, 2, ctypes.c_uint32)(factory)
    return devices, warnings


def _metal_devices():
    """Query actual Metal devices; unified memory is never added to RAM twice."""
    metal = ctypes.CDLL("/System/Library/Frameworks/Metal.framework/Metal")
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    address = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

    def message(obj, selector, result=ctypes.c_void_p, arguments=(), values=()):
        function = ctypes.CFUNCTYPE(result, ctypes.c_void_p, ctypes.c_void_p, *arguments)(address)
        return function(obj, objc.sel_registerName(selector.encode("ascii")), *values)

    def supports(obj, selector):
        return bool(message(obj, "respondsToSelector:", ctypes.c_bool, (ctypes.c_void_p,),
                            (objc.sel_registerName(selector.encode("ascii")),)))

    metal.MTLCopyAllDevices.argtypes = []
    metal.MTLCopyAllDevices.restype = ctypes.c_void_p
    array = metal.MTLCopyAllDevices()
    if not array:
        raise OSError("Metal did not return an adapter inventory.")
    devices, warnings = [], []
    try:
        count = int(message(array, "count", ctypes.c_size_t))
        if count > 128:
            warnings.append("Metal adapter inventory exceeded the 128-device observation budget; the inventory is incomplete.")
        for index in range(min(count, 128)):
            item = message(array, "objectAtIndex:", arguments=(ctypes.c_size_t,), values=(index,))
            name_object = message(item, "name")
            encoded = message(name_object, "UTF8String", ctypes.c_char_p)
            name = encoded.decode("utf-8", "replace")[:512] if encoded else None
            unified = bool(message(item, "hasUnifiedMemory", ctypes.c_bool)) if supports(item, "hasUnifiedMemory") else None
            working_set = int(message(item, "recommendedMaxWorkingSetSize", ctypes.c_uint64)) if supports(item, "recommendedMaxWorkingSetSize") else None
            devices.append({"id": "metal:" + str(index), "name": name, "memory_total_bytes": None,
                            "memory_available_bytes": None, "memory_kind": "unified" if unified else "unknown",
                            "unified_memory": unified, "recommended_working_set_bytes": working_set,
                            "software": False, "sources": ["Apple Metal MTLDevice"],
                            "acceleration": [{"backend": "Metal", "status": "device_enumerated",
                                              "inference_verified": False, "source": "MTLCopyAllDevices"}]})
    finally:
        message(array, "release", None)
    return devices, warnings


def _native_probe(kind):
    # Bind this helper to the engine already loaded by the parent. Source tools
    # need not export PYTHONPATH, and an unrelated current directory must never
    # provide executable probe code or fabricated adapter observations.
    program = ("import sys,runpy; root,kind=sys.argv[1:]; sys.path.insert(0,root); "
               "sys.argv=['getittaxed.hardware_devices',kind]; "
               "runpy.run_module('getittaxed.hardware_devices',run_name='__main__')")
    text, error = bounded_command([sys.executable, "-I", "-B", "-c", program,
                                   str(Path(__file__).resolve().parents[1]), kind], timeout=6)
    if error:
        return [], [error]
    try:
        result = json.loads(text)
        if not isinstance(result, dict) or not isinstance(result.get("devices"), list) or not isinstance(result.get("warnings"), list):
            raise ValueError()
        return result["devices"], result["warnings"]
    except (ValueError, TypeError):
        return [], ["The native graphics query returned invalid metadata."]


def _storage_usage(path):
    """Resolve and query the data volume only in the probe child."""
    location = Path(path).expanduser().resolve()
    while not location.exists() and location != location.parent:
        location = location.parent
    usage = shutil.disk_usage(location)
    return {"path": str(location), "total_bytes": usage.total,
            "used_bytes": usage.used, "available_bytes": usage.free}


def observe_storage(path):
    """Return a version-1 storage observation even if the volume stalls."""
    requested = os.fsdecode(path) if path is not None else "."
    storage = {"status": "unknown", "path": requested, "total_bytes": None,
               "used_bytes": None, "available_bytes": None, "source": "shutil.disk_usage"}
    # Preserve the caller's working directory for relative data paths while
    # binding probe code to this loaded engine, never an ambient Python package.
    program = ("import sys,runpy; root,path=sys.argv[1:]; sys.path.insert(0,root); "
               "sys.argv=['getittaxed.hardware_devices','storage',path]; "
               "runpy.run_module('getittaxed.hardware_devices',run_name='__main__')")
    text, error = bounded_command(
        [sys.executable, "-I", "-B", "-c", program,
         str(Path(__file__).resolve().parents[1]), requested], timeout=5
    )
    if error:
        return storage, error
    try:
        result = json.loads(text)
        location = result["path"]
        total, used, available = (result[key] for key in ("total_bytes", "used_bytes", "available_bytes"))
        if (not isinstance(location, str) or not Path(location).is_absolute()
                or any(type(count) is not int or count < 0 for count in (total, used, available))
                or used + available > total):
            raise ValueError("Invalid storage sample")
    except (ValueError, KeyError, TypeError):
        return storage, "The read-only hardware query returned an invalid storage observation."
    storage.update(status="observed", path=location, total_bytes=total,
                   used_bytes=used, available_bytes=available)
    return storage, None


def _apple_display_memory(text):
    value = json.loads(text)
    rows = value.get("SPDisplaysDataType") if isinstance(value, dict) else None
    if not isinstance(rows, list):
        raise ValueError("macOS did not return a display-device inventory.")
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("macOS returned malformed display-device metadata.")
        name = row.get("sppci_model") or row.get("_name")
        if not isinstance(name, str):
            continue
        data = {"name": name}
        for field, destination in (("spdisplays_vram", "memory_total_bytes"),
                                   ("spdisplays_vram_shared", "shared_memory_limit_bytes")):
            match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(MB|GB|MiB|GiB)\s*", str(row.get(field, "")))
            if match:
                # Provider strings use binary memory units, not disk capacity.
                from decimal import Decimal
                data[destination] = int(Decimal(match[1]) * (1024 ** (3 if match[2] in {"GB", "GiB"} else 2)))
        result.append(data)
    return result


def discover_devices():
    devices, warnings = [], []
    observed = False
    if os.name == "nt":
        devices, warnings = _native_probe("windows-dxgi")
        observed = not warnings
    elif sys.platform == "darwin":
        devices, warnings = _native_probe("apple-metal")
        observed = not warnings
        text, error = bounded_command(["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json", "-detailLevel", "mini"], timeout=5)
        if error:
            warnings.append("macOS dedicated VRAM metadata is unavailable: " + error)
        else:
            try:
                for display in _apple_display_memory(text):
                    matches = [device for device in devices if device.get("name") == display["name"]]
                    if len(matches) == 1:
                        device = matches[0]
                        if device.get("unified_memory") is not True and "memory_total_bytes" in display:
                            device["memory_total_bytes"] = display["memory_total_bytes"]
                            device["memory_kind"] = "device"
                        if "shared_memory_limit_bytes" in display:
                            device["shared_memory_limit_bytes"] = display["shared_memory_limit_bytes"]
                        device["sources"].append("macOS system_profiler display metadata")
            except (ValueError, TypeError):
                warnings.append("macOS display memory metadata could not be interpreted; unknown values were retained.")
    elif sys.platform.startswith("linux"):
        devices, warnings = _linux_devices()
        observed = not warnings
    else:
        warnings.append("Graphics discovery is not implemented for this operating system.")
    executable = shutil.which("nvidia-smi") if os.name == "nt" or sys.platform.startswith("linux") else None
    if executable:
        text, error = bounded_command([executable, "--query-gpu=index,name,pci.bus_id,memory.total,memory.free,driver_version",
                                       "--format=csv,noheader,nounits"], timeout=5)
        if error:
            warnings.append("NVIDIA telemetry is unavailable: " + error)
        else:
            try:
                for vendor in _nvidia_devices(text):
                    matches = [device for device in devices if vendor.get("pci_bus_id") and device.get("pci_bus_id") == vendor["pci_bus_id"]]
                    if not matches:
                        matches = [device for device in devices if device.get("name") == vendor["name"]]
                    if len(matches) == 1:
                        original = matches[0]
                        sources = original["sources"] + vendor["sources"]
                        original.update(vendor)
                        original["sources"] = sources
                    else:
                        vendor["possible_duplicate_observation"] = bool(matches)
                        devices.append(vendor)
                observed = True
            except ValueError as exc:
                warnings.append(str(exc))
    if not devices:
        warnings.append("No usable GPU telemetry was observed; absence of telemetry does not establish that no GPU exists.")
    return {"status": "observed" if devices and not warnings else "partial" if devices else "not_observed" if observed else "unknown",
            "devices": devices, "warnings": warnings,
            "inference_verified": False,
            "note": "Adapter/driver observations do not establish that the selected model or inference runtime can use GPU acceleration."}


if __name__ == "__main__":
    probes = {"windows-dxgi": _windows_devices, "apple-metal": _metal_devices}
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "storage":
            result = _storage_usage(sys.argv[2])
        elif len(sys.argv) == 2 and sys.argv[1] in probes:
            found, issues = probes[sys.argv[1]]()
            result = {"devices": found, "warnings": issues}
        else:
            raise SystemExit(2)
        print(json.dumps(result, allow_nan=False))
    except Exception:
        raise SystemExit(1)
