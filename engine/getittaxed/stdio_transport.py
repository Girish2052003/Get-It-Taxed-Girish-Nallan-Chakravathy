"""Keep the Windows host's request pipe out of spawned Python interpreters.

CPython initializes its standard streams before a multiprocessing target runs.
On Windows, that initialization can wait behind a pending synchronous read on
an inherited stdin pipe (CPython issue 78961). The host must claim a private
input descriptor before its reader or application threads start; changing
``sys.stdin`` inside the child is already too late.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import os
import sys
import threading
from typing import Iterator, TextIO


_IS_WINDOWS = os.name == "nt"
_input_lock = threading.Lock()


class InputIsolationError(RuntimeError):
    """The host cannot safely establish or restore its standard input."""


class _WindowsInputHandles:
    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        import msvcrt

        self._ctypes = ctypes
        self._msvcrt = msvcrt
        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel.GetStdHandle.argtypes = [wintypes.DWORD]
        self._kernel.GetStdHandle.restype = wintypes.HANDLE
        self._kernel.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
        self._kernel.SetStdHandle.restype = wintypes.BOOL

    def get(self) -> int:
        value = self._kernel.GetStdHandle(-10)  # STD_INPUT_HANDLE
        if value == self._ctypes.c_void_p(-1).value:
            raise self._ctypes.WinError(self._ctypes.get_last_error())
        return value or 0

    def for_fd(self, fd: int) -> int:
        return self._msvcrt.get_osfhandle(fd)

    def set(self, handle: int) -> None:
        if not self._kernel.SetStdHandle(-10, handle):
            raise self._ctypes.WinError(self._ctypes.get_last_error())


def _is_standard_input(stream: TextIO) -> bool:
    try:
        return stream.fileno() == 0
    except (AttributeError, OSError, ValueError):
        return False


@contextmanager
def isolated_protocol_input(stream: TextIO | None = None) -> Iterator[TextIO]:
    """Yield the host request stream, isolating real Windows stdin if needed.

    Enter before reading any requests or starting application threads, and exit
    after the request reader has stopped. POSIX and injected streams without
    descriptor zero are passed through without mutation or ownership changes.
    The caller continues to own ``stream``. This context owns only its private
    duplicate and null-device descriptor.

    Setup failures are errors, never permission to serve with partial isolation.
    If restoration fails, subsequent claims are refused because descriptor zero
    can no longer be assumed to contain the original protocol stream.
    """
    source = sys.stdin if stream is None else stream
    if not _IS_WINDOWS or not _is_standard_input(source):
        yield source
        return
    if not _input_lock.acquire(blocking=False):
        raise InputIsolationError("Host input isolation is active or was not safely restored.")

    restored = True
    try:
        with ExitStack() as owned:
            handles = _WindowsInputHandles()
            original_standard_handle = handles.get()
            original_fd_handle = handles.for_fd(0)
            original_inheritable = os.get_inheritable(0)
            saved_fd = os.dup(0)
            # A private transport must never occupy stdout or stderr. The real
            # desktop host opens all three descriptors before starting Python.
            if saved_fd <= 2:
                os.close(saved_fd)
                raise InputIsolationError("Host standard output and error must be open before input isolation.")
            try:
                os.set_inheritable(saved_fd, False)
                private = os.fdopen(saved_fd, "r", encoding=source.encoding or "utf-8",
                                    errors=source.errors or "strict", newline=None)
            except BaseException:
                # Text-wrapper construction may already have closed its raw
                # descriptor before raising (for example for a bad encoding).
                try:
                    os.close(saved_fd)
                except OSError:
                    pass
                raise
            owned.callback(private.close)
            null_fd = os.open(os.devnull, os.O_RDONLY)
            owned.callback(os.close, null_fd)
            os.set_inheritable(null_fd, False)

            # Mark restoration necessary before dup2: a failing replacement
            # must not silently leave a partly changed descriptor table behind.
            try:
                os.dup2(null_fd, 0, inheritable=False)
                handles.set(handles.for_fd(0))
                yield private
            finally:
                try:
                    os.dup2(private.fileno(), 0, inheritable=original_inheritable)
                    # dup2 closes the old handle. Its numeric value is stale;
                    # restore the freshly created handle for descriptor zero.
                    handle = (handles.for_fd(0) if original_standard_handle == original_fd_handle
                              else original_standard_handle)
                    handles.set(handle)
                except BaseException as exc:
                    restored = False
                    raise InputIsolationError("Host standard input could not be safely restored.") from exc
    finally:
        if restored:
            _input_lock.release()
