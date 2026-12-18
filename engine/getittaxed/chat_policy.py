"""Desktop-owned ChatGPT consent and deadlines. No bearer survives restart."""
from __future__ import annotations

import hmac
import json
import re
import secrets
import sqlite3
import threading
import time

from .config import atomic_json, unique_fields
from .desktop_plugin import _read_checked, BAD_SOURCE
from .mcp_workspace import _check

_SECONDS = {"minutes": 60, "hours": 3600, "days": 86400, "years": 365 * 86400}
_NANO = 1_000_000_000
_DEFAULT = {"auto_reconnect": True, "idle": {"value": "0", "unit": "minutes"},
            "lifetime": {"value": "0", "unit": "years"}}


def preferences(changes):
    if (not changes or set(changes) - _DEFAULT.keys()
            or type(changes.get("auto_reconnect", False)) is not bool):
        raise ValueError("Choose automatic reconnection or a connection duration.")
    result = {}
    for key, value in changes.items():
        if key == "auto_reconnect":
            result[key] = value
        elif (isinstance(value, dict) and set(value) == {"value", "unit"}
              and isinstance(value["unit"], str) and value["unit"] in _SECONDS
              and isinstance(value["value"], str) and re.fullmatch("[0-9]+", value["value"])):
            result[key] = {"value": value["value"].lstrip("0") or "0", "unit": value["unit"]}
        else:
            raise ValueError("Use a whole number of minutes, hours, days or years. Zero disables the timer.")
    return result


def _elapsed(duration, elapsed_ns):
    # Compare whole units as decimal strings, so even very large preferences
    # never pass through floating point, datetime or a bounded timer API.
    count = duration["value"]
    if count == "0":
        return False
    units = str(elapsed_ns // (_SECONDS[duration["unit"]] * _NANO))
    return (len(units), units) >= (len(count), count)


def _path(root):
    return root / "assistant" / "chat-connection.json"


def forget(root):
    path = _path(root)
    if _check(path, file=True, missing_ok=True) is not None:
        path.unlink(missing_ok=True)


class Policy:
    """One exact full-control approval, optionally remembered for this profile.

    Change settings, pause and rotate listeners under lock. Never hold this
    lock across tool execution. An old request cannot revive withdrawn consent.
    """
    def __init__(self, root, binding):
        self.root, self.binding = root, binding
        self.lock = threading.RLock()
        self.action = threading.Lock()
        self.seen = None
        self.options = preferences(_DEFAULT)
        self.origin = self.grant_id = ""
        self.remembered = self.paused = self.expired = False
        self.started = self.last_action = 0
        self.wall_offset = time.time_ns() - time.monotonic_ns()

    def _tag(self, data):
        # The grant digest includes a random private 256-bit pairing secret
        # and commits to the precise owner, permissions and approved paths.
        payload = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        return hmac.digest(self.binding, b"chat-policy-v1\x00" + payload, "sha256").hex()

    @classmethod
    def load(cls, root, binding, validate_origin):
        policy = cls(root, binding)
        try:
            # Same resource budget as the private desktop request channel.
            record = json.loads(_read_checked(_path(root), 8 * 1024 * 1024 + 4096), object_pairs_hook=unique_fields)
            if (not isinstance(record, dict) or set(record) != {"data", "tag"}
                    or not hmac.compare_digest(policy._tag(record["data"]), record["tag"])):
                raise ValueError()
            data = record["data"]
            policy.options = preferences(data["options"])
            policy.expired = data["expired"] is True
            if data.get("session") and not policy.expired:
                session = data["session"]
                policy.origin = validate_origin(session["origin"])
                policy.grant_id = session["grant_id"]
                policy.paused = session["paused"] is True
                policy.remembered = True
                # Elapsed time while closed counts towards both deadlines.
                policy.started = session["started"] - policy.wall_offset
                policy.last_action = session["last_action"] - policy.wall_offset
                policy.current()
        except BAD_SOURCE + (OverflowError, RecursionError):
            return cls(root, binding)
        return policy

    def save(self):
        data = {"options": self.options, "expired": self.expired}
        if self.remembered:
            data["session"] = {"origin": self.origin, "grant_id": self.grant_id, "paused": self.paused,
                               "started": self.started + self.wall_offset,
                               "last_action": self.last_action + self.wall_offset}
        _check(_path(self.root), file=True, missing_ok=True)
        atomic_json(_path(self.root), {"data": data, "tag": self._tag(data)})

    def configure(self, changes):
        previous = self.options
        self.options = {**previous, **changes}
        try:
            self.save()
        except Exception:
            self.options = previous
            raise
        self.current()  # A newly shortened duration can expire immediately.

    def pause(self):
        self.paused = True
        try:
            self.save()
        except Exception:
            # A failed pause must never restore the old unpaused approval.
            forget(self.root)
            raise

    def start(self, origin, remember):
        self.close_ledger()
        self.origin, self.remembered = origin, remember
        self.grant_id = secrets.token_hex(16) if remember else ""
        self.expired = self.paused = False
        self.started = self.last_action = time.monotonic_ns()
        self.wall_offset = time.time_ns() - self.started
        self.save()

    def current(self):
        if not self.origin:
            return False
        now = time.monotonic_ns()
        # A backwards wall clock at restart cannot renew a finite approval.
        if ((now < self.last_action and any(self.options[k]["value"] != "0" for k in ("idle", "lifetime")))
                or _elapsed(self.options["lifetime"], now - self.started)
                or _elapsed(self.options["idle"], now - self.last_action)):
            self.end(expired=True)
            return False
        return True

    def end(self, *, expired=False):
        self.origin = self.grant_id = ""
        self.remembered = self.paused = False
        self.expired = expired
        self.close_ledger()
        try:
            self.save()
        except Exception:
            # A failed preference write must not leave the old consent live.
            forget(self.root)
            raise

    def status(self):
        return {**preferences(self.options), "remembered": self.remembered,
                "paused": self.paused, "expired": self.expired}

    def claim(self, uid):
        # A temporary database spills to disk, avoiding an ever-growing Python
        # set or eviction of old replay IDs. Listener rotation and pause retain
        # it. No names, arguments, credentials or results enter this table.
        if self.seen is None:
            self.seen = sqlite3.connect("", isolation_level=None, check_same_thread=False)
            self.seen.execute("CREATE TABLE actions(id BLOB PRIMARY KEY) WITHOUT ROWID")
        if not self.seen.execute("INSERT OR IGNORE INTO actions VALUES (?)", (uid.bytes,)).rowcount:
            return False
        self.last_action = time.monotonic_ns()
        if self.remembered:
            self.save()
        return True

    def close_ledger(self):
        if self.seen is not None:
            self.seen.close()
            self.seen = None
