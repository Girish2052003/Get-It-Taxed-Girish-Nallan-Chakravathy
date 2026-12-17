"""Cooperate with the independent launcher without killing a client or its parent."""
from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
import os
from pathlib import Path
import re
import stat
import threading
import time


def _installed_root():
    app = Path(__file__).resolve().parents[2]
    if os.name == "nt" and app.name == "app" and (app.parent / "GetItTaxed.Launcher.exe").is_file():
        return app.parent
    return None


def _directory(root):
    from .audit_memory import checked_path
    folder = checked_path(root / ".update-clients", directory=True, must_exist=False)
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


@contextmanager
def drain_clients(root, owners):
    """Serialize plugin admission with the final journal write.

    Processes running a legacy isolated audit defer staging. Idle clients can
    finish their response and exit. Stale files do not establish ownership.
    """
    from .intelligence.alia.lifecycle import FileLock, locked
    folder = _directory(root)
    with FileLock(folder / "gate", timeout=5):
        live = set(owners)
        for marker in folder.iterdir():
            match = re.fullmatch(r"(reader|audit)-([1-9][0-9]{0,9})", marker.name)
            if not match:
                continue
            if not locked(marker):
                marker.unlink(missing_ok=True)
                continue
            if match[1] == "audit":
                raise ValueError("Finish the local assistant audit before installing an update.")
            pid = int(match[2])
            if pid > 0x7fffffff:
                raise ValueError("Cannot verify a local assistant session.")
            live.add(pid)
        yield sorted(live)


def _register(root, role):
    from .intelligence.alia.lifecycle import FileLock
    folder = _directory(root)
    with FileLock(folder / "gate", timeout=5):
        if (root / "update-transaction.json").exists():
            raise ValueError("The application is restarting. Reconnect after it opens.")
        return FileLock(folder / f"{role}-{os.getpid()}", timeout=1).acquire()


def protect_isolated_audit(start):
    """Keep the original, private audit permission separate from live desktop work."""
    @wraps(start)
    def protected(workspace):
        root = _installed_root()
        if root is None:
            return start(workspace)
        lease = _register(root, "audit")
        try:
            return start(workspace)
        finally:
            app = workspace.app
            if app is None or not app.active:
                lease.close()
            else:
                def finish():
                    try:
                        while app.active:
                            time.sleep(.25)
                    finally:
                        lease.close()
                threading.Thread(target=finish, daemon=True, name="GetItTaxed-assistant-audit").start()
    return protected


class _PipeReader:
    """Bounded MCP line reader. A client can leave stdin open indefinitely."""
    def __init__(self, source, root):
        self.fd = source.fileno()
        self.journal = root / "update-transaction.json"
        self.buffer = bytearray()
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            import msvcrt
            peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
            peek.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD,
                             wintypes.LPDWORD, wintypes.LPDWORD]
            peek.restype = wintypes.BOOL
            pipe_handle = msvcrt.get_osfhandle(self.fd)
            msvcrt.setmode(self.fd, os.O_BINARY)

            def read():
                n = wintypes.DWORD()
                if not peek(pipe_handle, None, 0, None, ctypes.byref(n), None):
                    if ctypes.get_last_error() in (109, 232, 233):
                        return b""
                    raise ctypes.WinError(ctypes.get_last_error())
                if n.value:
                    return os.read(self.fd, min(n.value, 65536))
                time.sleep(.2)
                return None
        else:
            import select

            def read():
                return os.read(self.fd, 65536) if select.select([self.fd], [], [], .2)[0] else None
        self.read = read

    def readline(self, limit):
        while not self.journal.exists():
            end = self.buffer.find(b"\n", 0, limit)
            if end >= 0 or len(self.buffer) >= limit:
                length = end + 1 if end >= 0 else limit
                result = bytes(self.buffer[:length])
                del self.buffer[:length]
                return result
            chunk = self.read()
            if chunk is None:
                continue
            if not chunk:
                result = bytes(self.buffer)
                self.buffer.clear()
                return result
            self.buffer.extend(chunk)
        return b""


@contextmanager
def plugin_input(source):
    root = _installed_root()
    if root is None:
        yield source
        return
    with _register(root, "reader"):
        if stat.S_ISFIFO(os.fstat(source.fileno()).st_mode):
            yield _PipeReader(source, root)
        else:
            yield source
