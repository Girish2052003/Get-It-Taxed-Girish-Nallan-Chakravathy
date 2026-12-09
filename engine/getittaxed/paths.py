"""Normalize only observed OS-owned aliases before strict local path checks."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import sys


def normalize_system_path(value):
    """Map macOS's root-owned /var, /tmp and /etc aliases to /private.

    This does not follow a user symlink. Callers must still inspect every
    remaining component for their ordinary-file/directory policy. macOS uses
    /var for its normal per-user temporary directory; treating that immutable
    operating-system alias like a user-supplied redirect breaks real audits.
    """
    supplied = Path(value)
    if ".." in supplied.parts:
        raise ValueError("Local paths may not contain parent traversal.")
    path = Path(os.path.abspath(supplied))
    if sys.platform != "darwin" or len(path.parts) < 2 or path.parts[1] not in {"var", "tmp", "etc"}:
        return path
    alias = Path("/") / path.parts[1]
    try:
        metadata = os.lstat(alias)
    except FileNotFoundError:
        return path
    if not stat.S_ISLNK(metadata.st_mode):
        return path
    destination = Path("/private") / path.parts[1]
    target = os.readlink(alias)
    if metadata.st_uid != 0 or target not in {str(destination), str(destination).removeprefix("/")}:
        raise ValueError("The operating-system path alias has an unexpected owner or target.")
    for component in (Path("/"), Path("/private"), destination):
        info = os.lstat(component)
        writable_system_tmp = component == destination and path.parts[1] == "tmp" and info.st_mode & stat.S_ISVTX
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or (info.st_mode & 0o022 and not writable_system_tmp):
            raise ValueError("The operating-system path alias has an untrusted parent directory.")
    return destination.joinpath(*path.parts[2:])
