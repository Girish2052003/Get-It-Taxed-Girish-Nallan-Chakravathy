"""Private desktop maintenance. The publisher channel has no access to audit inputs."""
from __future__ import annotations

import json
import threading
from functools import wraps
from urllib.parse import urlsplit

from .config import atomic_json
from .update_trust import STABLE_UPDATE_FEED
from .updates import FeedUnavailable, UpdateError, UpdateManager, _ordinary_path, sha256_file, version_tuple

REPLACING = frozenset({"updates.automatic.install", "updates.install", "updates.rollback"})
DOWNLOADING = frozenset({"updates.automatic.check", "updates.automatic.fetch", "updates.download"})
PUBLISHER_TARGETS = frozenset({"win-x64", "win-arm64"})


class PublisherChannel(UpdateManager):
    """Only the signed built-in channel can trigger an unattended restart.

    This independent HTTPS client never receives user settings, provider keys,
    custom trust, file names or application data. The manual importer continues
    to have its own settings. Partial downloads use the normal verified cache.
    """
    allow_legacy_feed = False
    feed_timeout = 8

    def __init__(self, data_dir, *, install_root=None):
        super().__init__(data_dir, {"network_mode": "online", "allow_remote_ai": False,
                                   "updates": {"manifest_url": STABLE_UPDATE_FEED}},
                         install_root=install_root)
        self.pending = None
        self._known = None

    def _get(self, client, address, *, headers=None):
        # The base transport also rejects a downgrade at each redirect.
        if urlsplit(address).scheme != "https":
            raise UpdateError("Automatic updates require HTTPS.")
        return super()._get(client, address, headers=headers)

    def _journal(self):
        root = self._root()
        return _ordinary_path(root / "last-activation.json", root)

    def _required_path(self, platform):
        return _ordinary_path(self.data_dir / "updates" / ("required-" + platform + ".json"), self.data_dir)

    def _known_release(self, target):
        """Only an authentic publisher envelope can interrupt offline work."""
        release = self._known
        if release is not None and release["platform"] != target:
            release = None
        try:
            path = self._required_path(target)
            if path.is_file() and path.stat().st_size <= 1024 * 1024:
                cached = super()._select_release(json.loads(path.read_bytes()), target)
                # Another process can receive corrected signed bytes for the same version.
                if cached["available"] and (not release or version_tuple(cached["version"]) >= version_tuple(release["version"])):
                    release = cached
        except (UpdateError, ValueError, TypeError, OSError, RecursionError):
            # An invalid file must never gain the authority to lock the app.
            pass
        return release

    def _select_release(self, data, target):
        release = super()._select_release(data, target)
        if target not in PUBLISHER_TARGETS:
            return release
        known = self._known_release(target)
        if known and version_tuple(known["version"]) > version_tuple(release["version"]):
            return known
        if release["available"]:
            self._known = release
            envelope = data["releases"][target]
            # Keep the original signed public metadata only. Local settings or
            # caller-selected feeds have no authority over this requirement.
            atomic_json(self._required_path(target), {"releases": {target: {
                "release": envelope["release"], "signature": envelope["signature"]}}})
        return release

    def require_current(self):
        # Also consult the shared profile for isolated assistant processes that
        # started before the desktop discovered a required release.
        if self._known is None and not any(self._required_path(p).is_file() for p in PUBLISHER_TARGETS):
            return
        try:
            target = self._installed_platform()
        except UpdateError:
            if self.install_root is not None or self._known is not None:
                raise
            return  # Unpackaged developer or verification process.
        if target in PUBLISHER_TARGETS:
            release = self._known_release(target)
            if release:
                raise UpdateError("Install the required Get It Taxed update " + release["version"]
                                  + " before starting a new audit. Open Updates to continue.")

    def _candidate(self, *, discovery=False):
        target = self._installed_platform()
        if target not in PUBLISHER_TARGETS:
            return {"available": False, "version": "", "platform": target, "recovery_hold": False,
                    "message": "No automatic updates for this platform."}
        self._launcher(self._root())
        try:
            release = self.check()
        except FeedUnavailable:
            release = self._known_release(target)
            if not release:
                raise
            release = {**release, "message": "Offline. A previously verified update is required."}
        except (UpdateError, ValueError, OSError, RecursionError):
            # Keep the required-update screen in sync with the audit gate. A
            # rejected feed must never authorize a download, even on Retry.
            if not discovery:
                raise
            release = self._known_release(target)
            if not release:
                raise
            release = {**release, "message": "The latest update list could not be verified. "
                                            "A previously verified update is still required. Please retry."}
        release = {**release, "recovery_hold": False}
        if not release.get("available"):
            return release
        try:
            marker = self._journal()
            if not marker.exists():
                return release
            if not marker.is_file() or marker.stat().st_size > 4096:
                raise ValueError("Invalid activation record.")
            previous = json.loads(marker.read_text(encoding="utf-8"))
            if not isinstance(previous, dict) or previous.get("platform") not in PUBLISHER_TARGETS:
                raise ValueError("Invalid activation platform.")
            attempted = version_tuple(previous.get("version"))
            # A failed health check or an explicit rollback can return here with
            # an older running version. Never loop through the same restart.
            if previous["platform"] == target and attempted >= version_tuple(release["version"]):
                return {**release, "recovery_hold": True,
                        "message": "The previous update was rolled back or interrupted. Choose Retry to try again."}
        except (UpdateError, ValueError, TypeError, OSError, RecursionError):
            return {**release, "recovery_hold": True,
                    "message": "The previous activation record is unreadable. Choose Retry to try again."}
        return release

    def discover(self):
        """Check the official feed without downloading or staging a package."""
        release = self._candidate(discovery=True)
        return {key: release[key] for key in ("available", "version", "platform", "message", "recovery_hold")}

    def fetch(self, *, retry=False):
        self.pending = None
        release = self._candidate()
        if not release["available"] or (release["recovery_hold"] and retry is not True):
            return {"ready": False, "version": release["version"], "recovery_hold": release["recovery_hold"],
                    "message": release["message"]}
        package = self._download_verified(release)
        self.pending = (release, package["package_path"])
        self._notify("ready", "Signed update verified. Waiting for active work to finish…", 65)
        return {"ready": True, "platform": release["platform"], "version": release["version"],
                "message": "Signed update verified. Installation waits for active work to finish."}

    def stage_pending(self):
        if self.pending is None:
            raise UpdateError("No verified automatic update is ready.")
        release, path = self.pending
        self.pending = None
        known = self._known_release(release["platform"])
        if known and (known["version"], known["sha256"]) != (release["version"], release["sha256"]):
            raise UpdateError("The required update changed. Check for the signed update again.")
        self._notify("inspect", "Rechecking the signed package before installation…", 66)
        if sha256_file(_ordinary_path(path, self.data_dir)) != release["sha256"]:
            raise UpdateError("The downloaded update changed. Check for the signed update again.")
        # An automatic install cannot replace the verification key for future
        # releases. A publisher transition requires an explicit installer.
        return self.install(path, expected_release=release)


class Maintenance:
    """One admission gate shared by desktop, background requests and local MCP."""
    def __init__(self, data_dir):
        self.publisher = PublisherChannel(data_dir)
        self.lock = threading.Lock()
        self.requests = 0
        self.downloading = False
        self.replacing = False

    def stage(self, app, method, params, updater):
        if (app.active or app.reconfiguring or app.workspace_cancel is not None
                or app.intelligence_busy or app.local_models.is_busy
                or (app.ml_provisioner is not None and app.ml_provisioner.busy)):
            raise ValueError("Finish the current operation before replacing the application.")
        controller = app._update_controller()
        try:
            if controller is not None:
                controller.quiesce_for_update()
            if method == "updates.automatic.install":
                response = self.publisher.stage_pending()
            elif method == "updates.install":
                response = updater.install(params["package_path"])
            else:
                response = updater.rollback()
            return response
        except Exception:
            if controller is not None:
                controller.resume_after_update_failure()
            raise


def maintenance_guard(dispatch):
    """Do not hold the application lock while network or audit work is active."""
    @wraps(dispatch)
    def protected(app, method, params):
        gate = app.maintenance
        replacing, download = method in REPLACING, method in DOWNLOADING
        with gate.lock:
            if gate.replacing:
                raise UpdateError("An application restart is pending.")
            if replacing and gate.requests:
                raise ValueError("Finish the current operation before replacing the application.")
            if download and gate.downloading:
                raise UpdateError("An update download is already running.")
            gate.requests += 1
            if replacing:
                gate.replacing = True
            if download:
                gate.downloading = True
        committed = False
        try:
            result = dispatch(app, method, params)
            committed = replacing and result.get("restart_required") is True
            return result
        finally:
            with gate.lock:
                gate.requests -= 1
                if replacing and not committed:
                    gate.replacing = False
                if download:
                    gate.downloading = False
    return protected
