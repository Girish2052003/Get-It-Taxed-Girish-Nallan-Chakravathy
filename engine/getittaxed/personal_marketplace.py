"""Register the generated plugin in the user's local marketplace.

Only the source and a single marketplace record are ours. The desktop host
owns its installation cache and enablement settings. A separate receipt lets
us unregister the source even if the user has since removed its directory.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack, suppress
import hashlib
import json
import ntpath
import os
from pathlib import Path
import re
import secrets
import tempfile
from urllib.parse import quote

from .config import _replace_with_retry, unique_fields
from .intelligence.alia.lifecycle import FileLock, OwnershipBusy
from .mcp_workspace import _check, _identity, _path, _read, ToolError


NAME = "get-it-taxed"
SOURCE = "./.codex/plugins/" + NAME
FILES = ("plugin.json", "mcp.json", "skills/get-it-taxed/SKILL.md")
ENTRY = {"name": NAME, "source": {"source": "local", "path": SOURCE},
         "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
         "category": "Productivity"}
MAX_BYTES = 4 * 1024 * 1024
CONFLICT = "Another plugin or unrecognized file already uses the Get It Taxed location."
INVALID = "The personal plugin marketplace is invalid or ambiguous. Its existing entries were preserved."


def _json(data):
    def invalid(_):
        raise ValueError(INVALID)
    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_fields, parse_constant=invalid)
    except (ValueError, RecursionError):
        raise ValueError(INVALID) from None


def _encode(value):
    data = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    if len(data) > MAX_BYTES:
        raise ValueError(INVALID)
    return data


def _catalog(raw):
    catalog = (_json(raw) if raw is not None else
               {"name": "local-personal", "interface": {"displayName": "Personal plugins"}, "plugins": []})
    if (not isinstance(catalog, dict) or not isinstance(catalog.get("name"), str)
            or not catalog["name"].strip() or not isinstance(catalog.get("plugins"), list)
            or not isinstance(catalog.get("interface", {}), dict)):
        raise ValueError(INVALID)
    names = set()
    for item in catalog["plugins"]:
        if not isinstance(item, dict):
            raise ValueError(INVALID)
        name = item.get("name")
        if (not isinstance(name, str) or not name or name.strip() != name or name.casefold() in names
                or not isinstance(item.get("policy", {}), dict)):
            raise ValueError(INVALID)
        names.add(name.casefold())
        source = item.get("source")
        if isinstance(source, dict):
            kind = source.get("source")
            if not isinstance(kind, str) or not kind.strip():
                raise ValueError(INVALID)
            field = {"local": "path", "npm": "package", "git-subdir": "url", "url": "url"}.get(kind)
            if field and (not isinstance(source.get(field), str) or not source[field].strip()):
                raise ValueError(INVALID)
            source = source["path"] if kind == "local" else None
        elif not isinstance(source, str) or not source.strip():
            raise ValueError(INVALID)
        points_here = source is not None and ntpath.normcase(ntpath.normpath(source)) == ntpath.normpath(SOURCE)
        if (name.casefold() == NAME or points_here) and item != ENTRY:
            # In particular, do not undo a user's or administrator's changed policy.
            raise ValueError(CONFLICT)
    return catalog


def _bytes(path):
    info = _check(path, file=True, missing_ok=True)
    if info is None:
        return None
    if info.st_size > MAX_BYTES:
        raise ValueError("A local marketplace file exceeds its size limit.")
    return _read(path, _identity(info), 0, info.st_size)


def _folder(path):
    if _check(path, missing_ok=True) is None:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check(path)


def _change(path, old, new):
    """Replace one ordinary file only if no intervening edit was observed."""
    def unchanged():
        if _bytes(path) != old:
            raise ValueError("The personal marketplace changed during registration. Retry the operation.")
    if new is None:
        unchanged()
        path.unlink()
        return
    _folder(path.parent)
    fd, temp = tempfile.mkstemp(prefix=".get-it-taxed-writing-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(new)
            stream.flush()
            os.fsync(stream.fileno())
        unchanged()
        if old is not None:
            _replace_with_retry(temp, path)
        elif os.name == "nt":
            os.rename(temp, path)  # On Windows rename never replaces a competing new file.
        else:
            os.link(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def _commit(changes):
    # Publish discovery last on install, withdraw it first on removal. Restore
    # only bytes written by this transaction if a later file cannot be changed.
    with ExitStack() as rollback:
        for path, before, after in changes:
            if before != after:
                _change(path, before, after)
                rollback.callback(_change, path, after, before)
        rollback.pop_all()


def _hashes(files):
    if (not isinstance(files, dict) or set(files) != set(FILES)
            or any(not isinstance(value, bytes) or not 0 < len(value) <= MAX_BYTES for value in files.values())):
        raise ValueError("The generated local plugin file list is invalid.")
    return {name: hashlib.sha256(files[name]).hexdigest() for name in FILES}


@contextmanager
def _guard(home):
    try:
        base = _path(home)
        _check(base)
        yield base
    except (ToolError, OwnershipBusy) as exc:
        raise ValueError("Use an available local user profile without links or redirected files.") from exc


class _Registration:
    def __init__(self, base):
        self.catalog = base / ".agents/plugins/marketplace.json"
        self.root = base / SOURCE
        self.marker = self.root / ".get-it-taxed-owner"
        self.receipt = self.catalog.with_name(".get-it-taxed-registration.json")

    def status(self, registered):
        return {"marketplace": registered, "marketplace_path": str(self.catalog),
                "install_url": "codex://plugins/" + NAME + "?marketplacePath=" + quote(str(self.catalog), safe=""),
                "config_path": str(self.root / "mcp.json")}

    def lock(self):
        _folder(self.catalog.parent)
        lock = self.catalog.with_name(".get-it-taxed.lock")
        info = _check(lock, file=True, missing_ok=True)
        if info and info.st_size != 1:
            raise ValueError(CONFLICT)
        return FileLock(lock, timeout=5)

    def owner(self):
        raw = _bytes(self.receipt)
        if raw is None:
            return None, None
        record = _json(raw)
        if (not isinstance(record, dict) or record.get("plugin") != NAME
                or not isinstance(record.get("id"), str) or not re.fullmatch("[a-f0-9]{32}", record["id"])
                or not isinstance(record.get("hashes"), dict) or set(record["hashes"]) != set(FILES)
                or any(not isinstance(v, str) or not re.fullmatch("[a-f0-9]{64}", v)
                       for v in record["hashes"].values())):
            raise ValueError(CONFLICT)
        return raw, record

    def files(self):
        return {name: _bytes(self.root / name) for name in FILES}

    def install(self, files, hashes, repair):
        raw = _bytes(self.catalog)
        catalog = _catalog(raw)
        registered = ENTRY in catalog["plugins"]
        previous, owner = self.owner()
        present = _check(self.root, missing_ok=True) is not None
        if not owner:
            if registered or present:
                raise ValueError(CONFLICT)
            owner = {"plugin": NAME, "id": secrets.token_hex(16), "hashes": {}}
        token = owner["id"].encode("ascii")
        marker = _bytes(self.marker)
        if present and marker != token:
            raise ValueError(CONFLICT)
        old = self.files()
        if not repair and any(data is not None and hashlib.sha256(data).hexdigest() != owner["hashes"].get(name)
                              for name, data in old.items()):
            raise ValueError(CONFLICT)
        receipt = _encode({**owner, "hashes": hashes})
        if not registered:
            catalog["plugins"].append(ENTRY)
        changes = [(self.receipt, previous, receipt), (self.marker, marker, token)]
        changes.extend((self.root / name, old[name], files[name]) for name in FILES)
        changes.append((self.catalog, raw, raw if registered else _encode(catalog)))
        try:
            _commit(changes)
        except Exception:
            if not present:
                self.prune()
            raise
        return self.status(True)

    def prune(self):
        for directory in (self.root / "skills" / NAME, self.root / "skills", self.root):
            with suppress(OSError, ToolError):
                _check(directory)
                directory.rmdir()  # Never recursively delete a personal directory.

    def remove(self):
        previous, owner = self.owner()
        if not owner:
            return self.status(False)
        raw = _bytes(self.catalog)
        catalog = _catalog(raw)
        changes = []
        if ENTRY in catalog["plugins"]:
            catalog["plugins"].remove(ENTRY)
            changes.append((self.catalog, raw, _encode(catalog)))
        marker = _bytes(self.marker)
        if marker is not None and marker != owner["id"].encode("ascii"):
            raise ValueError(CONFLICT)
        if marker is not None:
            for name, data in self.files().items():
                if data is not None and hashlib.sha256(data).hexdigest() == owner["hashes"][name]:
                    changes.append((self.root / name, data, None))
            changes.append((self.marker, marker, None))
        changes.append((self.receipt, previous, None))
        _commit(changes)
        if marker is not None:
            self.prune()
        return self.status(False)


def install(home: Path, files: dict[str, bytes], *, repair=False):
    """Expose the approved source. Startup repair may restore edited generated files."""
    hashes = _hashes(files)
    if type(repair) is not bool:
        raise ValueError("Invalid local plugin repair request.")
    with _guard(home) as base:
        state = _Registration(base)
        with state.lock():
            return state.install(files, hashes, repair)


def inspect_marketplace(home, files):
    """Read-only check of the source and discovery entry, independent of host enablement."""
    state = _Registration(Path(home).absolute())
    try:
        with _guard(home) as base:
            state = _Registration(base)
            _, owner = state.owner()
            valid = (owner is not None and owner["hashes"] == _hashes(files)
                     and _bytes(state.marker) == owner["id"].encode("ascii")
                     and state.files() == files and ENTRY in _catalog(_bytes(state.catalog))["plugins"])
            return state.status(valid)
    except (OSError, ValueError):
        return state.status(False)


def remove(home):
    """Remove only the matching discovery record and unchanged generated files."""
    with _guard(home) as base:
        state = _Registration(base)
        if _bytes(state.receipt) is None:
            return state.status(False)
        with state.lock():
            return state.remove()
