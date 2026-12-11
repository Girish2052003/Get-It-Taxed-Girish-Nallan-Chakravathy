"""Windows cache invalidation independent of creation-time stat fingerprints."""
from __future__ import annotations

import ctypes
from pathlib import Path
import threading
import weakref


def _close_notification(lock, close, handle):
    # Automatic finalization must use the same lock as explicit closure. The
    # callback retains the lock/native function, never the watched object.
    with lock:
        close(handle)


class WindowsDirectoryChanges:
    """A signalled/failed handle is never reused as evidence of no changes."""

    def __init__(self, path, identity):
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        first = kernel.FindFirstChangeNotificationW
        first.argtypes = [wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD]
        first.restype = wintypes.HANDLE
        self._wait = kernel.WaitForSingleObject
        self._wait.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._wait.restype = wintypes.DWORD
        close = kernel.FindCloseChangeNotification
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        drive = kernel.GetDriveTypeW
        drive.argtypes = [wintypes.LPCWSTR]
        drive.restype = wintypes.UINT
        # Remote filesystems may not deliver notifications. Their contents are
        # hashed on each admission instead of receiving cached-hash authority.
        if drive(str(Path(path).anchor)) not in (2, 3, 5, 6):
            raise OSError("This filesystem has no local change-notification guard")
        absolute = str(Path(path).absolute())
        if not absolute.startswith("\\\\?\\"):
            absolute = "\\\\?\\" + absolute
        # Names, directories, attributes, size, last-write and security. The
        # explicit last-access flag is excluded, but a filesystem may report
        # delayed metadata updates through attributes. Such a signal always
        # invalidates the current admission; it is never reset for cache reuse.
        handle = first(absolute, True, 0x11F)
        if handle in (None, ctypes.c_void_p(-1).value):
            raise ctypes.WinError(ctypes.get_last_error())
        self.identity = identity
        self._handle = handle
        self.last_wait_result = None
        self._lock = threading.RLock()
        self._finalizer = weakref.finalize(self, _close_notification, self._lock, close, handle)

    def unchanged(self):
        with self._lock:
            if not self._finalizer.alive:
                return False
            result = self._wait(self._handle, 0)
            self.last_wait_result = result
            if not self._finalizer.alive:
                return False
            if result == 258:  # WAIT_TIMEOUT: no observed change, never block.
                return True
            if result == 0:  # WAIT_OBJECT_0: keep it signalled until discarded.
                return False
            raise OSError("The optional-library change notification failed (wait result " + str(result) + ")")

    def close(self):
        with self._lock:
            self._finalizer()


def current_change_guard(path, previous=None, *, required=False):
    """Return (guard, may_reuse_cache); unsupported guards force fresh hashes."""
    if not required:
        if previous is not None:
            previous.close()
        return None, True
    try:
        observed = path.lstat()
        identity = (str(path.absolute()), observed.st_dev, observed.st_ino)
        if previous is not None and previous.identity == identity and previous.unchanged():
            return previous, True
    except OSError:
        identity = None
    if previous is not None:
        previous.close()
    if identity is not None:
        try:
            return WindowsDirectoryChanges(path, identity), False
        except (AttributeError, OSError):
            pass
    return None, False


def guard_unchanged(guard):
    try:
        return guard is None or guard.unchanged()
    except OSError:
        return False
