"""Observe the installed launcher's progress and the real desktop restart in Windows CI.

The test stages an isolated copy of the current application. It proves the UI
handoff separately from an upgrade between two published versions.
"""
import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from getittaxed import __version__
from getittaxed.architecture import installed_platform
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.updates import UpdateManager, sha256_file


def observe(root, env):
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def api(dll, name, result, *arguments):
        function = getattr(dll, name)
        function.argtypes, function.restype = arguments, result
        return function

    enum = api(user, "EnumWindows", w.BOOL, callback, w.LPARAM)
    children = api(user, "EnumChildWindows", w.BOOL, w.HWND, callback, w.LPARAM)
    visible = api(user, "IsWindowVisible", w.BOOL, w.HWND)
    owner = api(user, "GetWindowThreadProcessId", w.DWORD, w.HWND, ctypes.POINTER(w.DWORD))
    title = api(user, "GetWindowTextW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
    classname = api(user, "GetClassNameW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
    send = api(user, "SendMessageTimeoutW", w.LPARAM, w.HWND, w.UINT, w.WPARAM,
               w.LPARAM, w.UINT, w.UINT, ctypes.POINTER(ctypes.c_size_t))
    post = api(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    create_job = api(kernel, "CreateJobObjectW", w.HANDLE, w.LPVOID, w.LPCWSTR)
    assign = api(kernel, "AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)
    in_job = api(kernel, "IsProcessInJob", w.BOOL, w.HANDLE, w.HANDLE, ctypes.POINTER(w.BOOL))
    terminate = api(kernel, "TerminateJobObject", w.BOOL, w.HANDLE, w.UINT)
    open_process = api(kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    image = api(kernel, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD,
                w.LPWSTR, ctypes.POINTER(w.DWORD))
    wait = api(kernel, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
    close = api(kernel, "CloseHandle", w.BOOL, w.HANDLE)

    def windows(parent=None):
        result = []

        @callback
        def capture(hwnd, _):
            if visible(hwnd):
                pid = w.DWORD()
                owner(hwnd, ctypes.byref(pid))
                text = ctypes.create_unicode_buffer(256)
                (title if parent is None else classname)(hwnd, text, len(text))
                result.append((hwnd, pid.value, text.value))
            return True

        if parent is None:
            enum(capture, 0)
        else:
            children(parent, capture, 0)
        return result

    levels = set()
    job = create_job(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    launcher = None
    try:
        launcher = subprocess.Popen([root / "GetItTaxed.Launcher.exe", "--activate"], env=env, cwd=root)
        if not assign(job, int(launcher._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        deadline = time.monotonic() + 210
        while launcher.poll() is None and time.monotonic() < deadline:
            for hwnd, pid, text in windows():
                if pid != launcher.pid or text != "Updating Get It Taxed":
                    continue
                for child, child_pid, kind in windows(hwnd):
                    if child_pid == pid and "progress" in kind.lower():
                        pos = ctypes.c_size_t()
                        # PBM_GETPOS, with SMTO_ABORTIFHUNG and a bounded wait.
                        if send(child, 0x0408, 0, 0, 2, 300, ctypes.byref(pos)):
                            levels.add(pos.value)
            time.sleep(.05)
        print("Observed progress", sorted(levels), flush=True)
        if launcher.poll() != 0:
            raise RuntimeError("Interactive activation failed or did not finish")
        # A window caption cannot establish ownership. Require membership in
        # the isolated job and the exact installed executable before WM_CLOSE.
        desktop = root / "app/GetItTaxed.Desktop.exe"
        for hwnd, pid, text in windows():
            if not text.startswith("Get It Taxed"):
                continue
            process = open_process(0x101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
            if not process:
                continue
            try:
                owned = w.BOOL()
                path = ctypes.create_unicode_buffer(32768)
                length = w.DWORD(len(path))
                if not (in_job(process, job, ctypes.byref(owned)) and owned.value
                        and image(process, 0, path, ctypes.byref(length)) and desktop.samefile(path.value)):
                    continue
                current = w.DWORD()
                owner(hwnd, ctypes.byref(current))
                if current.value != pid or not post(hwnd, 0x0010, 0, 0) or wait(process, 45000) != 0:
                    raise RuntimeError("The isolated desktop did not close normally")
                if 100 not in levels or not any(90 <= n < 100 for n in levels):
                    raise RuntimeError("Did not observe both update progress and completion")
                return sorted(levels)
            finally:
                close(process)
        raise RuntimeError("The isolated desktop was not visible after activation")
    finally:
        terminate(job, 1)  # Only this test's job can be affected, even after a timeout.
        close(job)
        if launcher is not None and launcher.poll() is None:
            launcher.terminate()
            launcher.wait(timeout=10)


def verify(source, evidence):
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Run on a disposable Windows Actions runner with a clean user profile.")
    with tempfile.TemporaryDirectory(prefix="git-ui-") as work:
        root = Path(work) / "p"
        home = Path(work) / "h"
        home.mkdir()
        env = dict(os.environ, USERPROFILE=str(home), LOCALAPPDATA=str(home), APPDATA=str(home))
        for key in ("PYTHONSTARTUP", "PYTHONHOME", "PYTHONPATH"):
            env.pop(key, None)
        app = root / "app"
        shutil.copytree(source / "app", app, ignore=shutil.ignore_patterns("__pycache__", "installed-release.json"))
        shutil.copy2(source / "GetItTaxed.Launcher.exe", root)
        manager = UpdateManager(home, DEFAULTS, install_root=root)
        manager._current_receipt(root)
        incoming = root / ".update-staging/app"
        shutil.copytree(app, incoming)
        manager._prepare_activation(root, incoming, rollback=False, wait_pids=[])
        log = root / "update-recovery.log"
        try:
            levels = observe(root, env)
        finally:
            if log.exists():
                print(log.read_text(encoding="utf-8-sig")[-1200:])
        record = log.read_text(encoding="utf-8-sig")
        assert "Restarted desktop confirmed settings and engine for version " + __version__ in record
        assert "Update committed after desktop/private-engine health verification. Version " + __version__ in record
        assert not (root / "update-transaction.json").exists()
        assert (root / "rollback/GetItTaxed.Desktop.exe").is_file()
        receipt = json.loads((app / "installed-release.json").read_bytes())
        assert receipt["version"] == __version__
        assert receipt["files"]["app/GetItTaxed.Desktop.exe"] == sha256_file(app / "GetItTaxed.Desktop.exe")
        atomic_json(evidence, {"passed": True, "platform": installed_platform(app), "version": __version__,
                               "same_version": True, "published_upgrade": False, "visible_progress": levels,
                               "desktop_ready": True, "committed": True, "normal_desktop_close": True})


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
