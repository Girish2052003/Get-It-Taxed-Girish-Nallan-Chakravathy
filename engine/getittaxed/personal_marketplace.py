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


def _catalog(raw, *, owned=False):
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
        if (not isinstance(name, str) or not name or name.strip() != name
                or (name.casefold() in names and not (owned and item == ENTRY))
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
        pending = record.get("pending", {})
        if (not isinstance(pending, dict) or ("pending" in record
                and (pending.get("action") not in ("install", "remove") or set(pending) != {"action", "prior"}))):
            raise ValueError(CONFLICT)
        prior = pending.get("prior", {})
        if (not isinstance(prior, dict) or not prior.keys() <= set(FILES)
                or any(not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value)
                       for value in prior.values())):
            raise ValueError(CONFLICT)
        return raw, record

    def files(self):
        return {name: _bytes(self.root / name) for name in FILES}

    def install(self, files, hashes, repair, *, automatic=False):
        previous, owner = self.owner()
        raw = _bytes(self.catalog)
        catalog = _catalog(raw, owned=owner is not None)
        count = catalog["plugins"].count(ENTRY)
        pending = (owner or {}).get("pending", {})
        if pending.get("action") == "remove":
            raise ValueError("A previous disconnection needs to finish first.")
        if automatic and (not owner or owner.get("marketplace", catalog["name"]) != catalog["name"]
                          or (not count and pending.get("action") != "install")):
            # Missing personal registration can mean the user withdrew it.
            # Only an explicit pair/repair may put a removed entry back.
            return "registration_missing"
        present = _check(self.root, missing_ok=True) is not None
        if not owner:
            if count or present:
                raise ValueError(CONFLICT)
            owner = {"plugin": NAME, "id": secrets.token_hex(16), "hashes": {}}
        token = owner["id"].encode("ascii")
        marker = _bytes(self.marker)
        if present and marker != token:
            # A crash can leave an empty, freshly created source directory.
            if marker is not None or not pending or any(self.root.iterdir()):
                raise ValueError(CONFLICT)
        old = self.files()
        prior = {name: hashlib.sha256(data).hexdigest() for name, data in old.items() if data is not None}
        if not repair and any(digest not in (owner["hashes"].get(name), pending.get("prior", {}).get(name))
                              for name, digest in prior.items()):
            raise ValueError(CONFLICT)
        record = {"plugin": NAME, "id": owner["id"], "hashes": hashes, "marketplace": catalog["name"]}
        if not count:
            catalog["plugins"].append(ENTRY)
        elif count > 1:
            # Only exact copies of an already owned entry are interchangeable.
            first = catalog["plugins"].index(ENTRY)
            catalog["plugins"] = [item for i, item in enumerate(catalog["plugins"]) if item != ENTRY or i == first]
        if owner == record and old == files and count == 1:
            return "current"
        # A durable intent records only hashes, never a launch command. On a
        # power loss a retry accepts an exact mixture of the old and new files,
        # including a rollback to a previous application revision.
        intent = _encode({**record, "pending": {"action": "install", "prior": prior}})
        changes = [(self.receipt, previous, intent), (self.marker, marker, token)]
        changes.extend((self.root / name, old[name], files[name]) for name in FILES)
        changes.append((self.catalog, raw, raw if count == 1 else _encode(catalog)))
        changes.append((self.receipt, intent, _encode(record)))
        try:
            _commit(changes)
        except Exception:
            if not present:
                self.prune()
            raise
        if pending:
            return "recovered"
        if count > 1:
            return "duplicates_removed"
        if previous is None:
            return "registered"
        return "restored" if len(prior) != len(FILES) else "refreshed"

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
        catalog = _catalog(raw, owned=True)
        prior = owner.get("pending", {}).get("prior", {})
        intent = _encode({**owner, "pending": {"action": "remove", "prior": prior}})
        changes = [(self.receipt, previous, intent)]
        if ENTRY in catalog["plugins"]:
            catalog["plugins"] = [item for item in catalog["plugins"] if item != ENTRY]
            changes.append((self.catalog, raw, _encode(catalog)))
        marker = _bytes(self.marker)
        if marker is not None and marker != owner["id"].encode("ascii"):
            raise ValueError(CONFLICT)
        if marker is not None:
            for name, data in self.files().items():
                if data is not None and hashlib.sha256(data).hexdigest() in (owner["hashes"][name], prior.get(name)):
                    changes.append((self.root / name, data, None))
            changes.append((self.marker, marker, None))
        changes.append((self.receipt, intent, None))
        _commit(changes)
        if marker is not None or owner.get("pending", {}).get("action") == "remove":
            self.prune()
        return self.status(False)


def install(home: Path, files: dict[str, bytes], *, repair=False):
    """Expose the approved source. Explicit repair may restore edited generated files."""
    hashes = _hashes(files)
    if type(repair) is not bool:
        raise ValueError("Invalid local plugin repair request.")
    with _guard(home) as base:
        state = _Registration(base)
        with state.lock():
            _, owner = state.owner()
            if owner and owner.get("pending", {}).get("action") == "remove":
                state.remove()
            state.install(files, hashes, repair)
            return state.status(True)


def refresh(home, files, approved):
    """Refresh only an owned registration while the same grant is active."""
    hashes = _hashes(files)
    with _guard(home) as base:
        state = _Registration(base)
        if not approved():
            return "withdrawn"
        if _bytes(state.receipt) is None:
            return "registration_missing"
        with state.lock():
            if not approved():
                return "withdrawn"
            return state.install(files, hashes, False, automatic=True)


def finish_removal(home):
    """Resume only a journaled removal. Never create an entry or new permission."""
    with _guard(home) as base:
        state = _Registration(base)
        if _bytes(state.receipt) is not None:
            with state.lock():
                _, owner = state.owner()
                if owner and owner.get("pending", {}).get("action") == "remove":
                    state.remove()


def inspect_marketplace(home, files):
    """Read-only check of the source and discovery entry, independent of host enablement."""
    state = _Registration(Path(home).absolute())
    try:
        with _guard(home) as base:
            state = _Registration(base)
            _, owner = state.owner()
            valid = (owner is not None and not owner.get("pending") and owner["hashes"] == _hashes(files)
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


def _cached_copy(directory, expected):
    """Compare only fixed, known files. Never follow or run a cached command."""
    _check(directory)
    cached = {name: _bytes(directory / name) for name in FILES}
    config = cached["mcp.json"]
    if config is None:
        return {"reason": "incomplete", "binding_current": False}
    digest = hashlib.sha256(config).hexdigest()
    result = {"config_sha256": digest, "binding_current": False, "reason": "invalid"}
    try:
        actual = _json(config)
        target = _json(expected["mcp.json"])
        if actual != target:
            # Never include paths, raw arguments or IDs in diagnostics.
            server = actual["mcpServers"][NAME]
            wanted = target["mcpServers"][NAME]
            if (isinstance(server.get("args"), list) and server["args"][:-1] == wanted["args"][:-1]
                    and server["args"][-1] != wanted["args"][-1]):
                reason = "expired_binding"
            elif server.get("command") != wanted["command"] or server.get("cwd") != wanted["cwd"]:
                reason = "launch_location"
            else:
                reason = "launcher_changed"
            return {**result, "reason": reason}
        result["binding_current"] = True
        if cached["plugin.json"] is None or cached[FILES[2]] is None:
            return {**result, "reason": "incomplete"}
        manifest = _json(cached["plugin.json"])
        version = manifest["version"]
        if manifest["name"] != NAME or not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){2}", version):
            return result
        result.update(version=version, hashes=_hashes(cached))
        if version != _json(expected["plugin.json"])["version"]:
            return {**result, "reason": "plugin_version"}
        if manifest != _json(expected["plugin.json"]) or cached[FILES[2]] != expected[FILES[2]]:
            return {**result, "reason": "source_changed"}
        return {**result, "reason": "current"}
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return result


def inspect_cache(home, files):
    """Observe our local copies only. Presence cannot establish host enablement."""
    unknown = {"state": "unverified", "copies": []}
    try:
        with _guard(home) as base:
            state = _Registration(base)
            _, owner = state.owner()
            if not owner or owner.get("pending") or owner["hashes"] != _hashes(files):
                return unknown
            catalog = _catalog(_bytes(state.catalog))
            name = catalog["name"]
            if (name != owner.get("marketplace") or ENTRY not in catalog["plugins"]
                    or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}", name)
                    or name.endswith(".") or re.fullmatch(r"(?i)(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", name)
                    or _bytes(state.marker) != owner["id"].encode("ascii")):
                return unknown
            folder = base / ".codex/plugins/cache" / name / NAME
            copies = []
            if _check(folder, missing_ok=True) is not None:
                # The supported local host uses "local". Earlier versions
                # may retain numbered copies. Do not recurse into other names.
                with os.scandir(folder) as entries:
                    for index, item in enumerate(entries):
                        if index >= 32:
                            return unknown
                        if re.fullmatch(r"local|[0-9]{1,9}(?:\.[0-9]{1,9}){2}", item.name):
                            copies.append(_cached_copy(folder / item.name, files))
            if len(copies) > 1:
                result = "multiple"
            elif not copies:
                result = "missing"
            elif copies[0]["reason"] == "current":
                result = "current"
            else:
                result = "stale"
            return {"state": result, "copies": copies}
    except (OSError, ValueError):
        return unknown
