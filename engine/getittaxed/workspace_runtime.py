"""Atomic reset and scoped recovery of the eight shared execution budgets.

Only the original settings file represents committed state. A recovery record
is staged first and is usable only against its exact expected post-reset
configuration. It contains no copy of model profiles or credentials.
"""

from __future__ import annotations

import json
from contextlib import suppress

from .config import DEFAULTS, atomic_json
from .intelligence.store import digest
from .workspace_catalog import RUNTIME


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Resolve duplicate application settings before restoring runtime limits.")
    return result


def _read(path):
    if path.is_symlink():
        raise ValueError("Shared settings recovery requires a local regular file.")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)


def _limits(settings):
    # A missing file has automatic selectors. Legacy files without selectors
    # retain the manual operating policy, even when the numeric values match.
    values = {key: DEFAULTS[key] for key in RUNTIME}
    if settings is None:
        values.update(worker_selection="automatic", planning_page_selection="automatic")
        return values
    if not isinstance(settings, dict) or type(settings.get("version", 1)) is not int or settings.get("version", 1) != 1:
        raise ValueError("Unsupported shared settings version.")
    for key, default in values.items():
        value = settings.get(key, default)
        if key in ("worker_selection", "planning_page_selection"):
            valid = value in ("manual", "automatic")
        elif key in ("task_timeout_seconds", "run_timeout_seconds"):
            valid = type(value) in (float, int) and 1 <= value <= 604800
        elif key == "planning_page_bytes":
            valid = type(value) is int and 2048 <= value <= 22000
        else:
            valid = type(value) is int and value > 0
        if not valid:
            raise ValueError("Invalid shared execution limit. Repair the setting first.")
        values[key] = value
    return values


def _restore(current, backup):
    if not backup.is_file() or backup.stat().st_size > 65536:
        raise ValueError("No matching shared runtime limits to recover.")
    record = _read(backup)
    if (
        not isinstance(record, dict)
        or set(record) != {"version", "before", "after", "limits"}
        or type(record["version"]) is not int
        or record["version"] != 1
        or record["after"] != digest(current)
        or not isinstance(record["limits"], dict)
        or set(record["limits"]) - set(RUNTIME)
    ):
        raise ValueError("The shared settings changed or the recovery record is invalid.")
    candidate = {key: value for key, value in current.items() if key not in RUNTIME or key in record["limits"]}
    candidate.update(record["limits"])
    _limits(candidate)
    if record["before"] != digest(candidate) or record["before"] == record["after"]:
        raise ValueError("The previous shared runtime settings could not be verified.")
    return candidate


def can_recover(path, root):
    if root is None:
        return False
    backup = root / "runtime-recovery.json"
    try:
        if backup.exists() and path.is_file():
            _restore(_read(path), backup)
            return True
    except (ValueError, TypeError, OSError, AttributeError, RecursionError):
        return False
    return False


class RuntimeChange:
    """Prepare a bounded operation while the host owns its application lock."""

    def __init__(self, path, root, undo):
        self.path = path
        self.backup = root / "runtime-recovery.json"
        if path.is_symlink() or self.backup.is_symlink():
            raise ValueError("Shared settings recovery requires local regular files.")
        self.current = _read(path) if path.exists() else None
        self.previous = _limits(self.current)
        self.undo = undo
        if undo:
            if self.current is None:
                raise ValueError("No shared runtime settings to recover.")
            self.candidate = _restore(self.current, self.backup)
            self.proposed = _limits(self.candidate)
        else:
            self.proposed = _limits(None)
            self.candidate = dict(self.current or {})
            for key, value in self.proposed.items():
                if self.previous[key] != value:
                    self.candidate[key] = value
        self.changes = [
            {
                "key": key,
                "before": self.previous[key],
                "after": value,
                "reason": "The shared limit applies only where no more specific override exists.",
            }
            for key, value in self.proposed.items()
            if self.previous[key] != value
        ]

    def commit(self):
        if not self.changes:
            return
        if not self.undo:
            record = {
                "version": 1,
                "before": digest(self.current),
                "after": digest(self.candidate),
                "limits": {key: self.current[key] for key in RUNTIME if key in self.current},
            }
            atomic_json(self.backup, record)
            if _restore(self.candidate, self.backup) != self.current:
                raise ValueError("Could not validate shared runtime recovery.")
        if digest(_read(self.path)) != digest(self.current):
            raise ValueError("Shared settings changed. Review the operation again.")
        # The single commit point. Before this replacement all original values
        # are intact. Afterwards recovery is already bound to this exact file.
        atomic_json(self.path, self.candidate)
        if self.undo:
            # Even if removal fails, the restored configuration no longer
            # matches the recovery record, so it cannot be applied twice.
            with suppress(OSError):
                self.backup.unlink()
