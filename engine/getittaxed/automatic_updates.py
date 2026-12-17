"""Private desktop maintenance. The publisher channel has no access to audit inputs."""
from __future__ import annotations

import json
import threading
from functools import wraps
from urllib.parse import urlsplit

from .update_trust import STABLE_UPDATE_FEED
from .updates import UpdateError, UpdateManager, _ordinary_path, sha256_file, version_tuple

REPLACING = frozenset({"updates.automatic.install", "updates.install", "updates.rollback"})
DOWNLOADING = frozenset({"updates.automatic.fetch", "updates.download"})


class PublisherChannel(UpdateManager):
    """Only the signed built-in channel can trigger an unattended restart.

    This independent HTTPS client never receives user settings, provider keys,
    custom trust, file names or application data. The manual importer continues
    to have its own settings. Partial downloads use the normal verified cache.
    """
    allow_legacy_feed = False

    def __init__(self, data_dir, *, install_root=None):
        super().__init__(data_dir, {"network_mode": "online", "allow_remote_ai": False,
                                   "updates": {"manifest_url": STABLE_UPDATE_FEED}},
                         install_root=install_root)
        self.pending = None

    def _get(self, client, address, *, headers=None):
        # The base transport also rejects a downgrade at each redirect.
        if urlsplit(address).scheme != "https":
            raise UpdateError("Automatic updates require HTTPS.")
        return super()._get(client, address, headers=headers)

    def _journal(self):
        root = self._root()
        return _ordinary_path(root / "last-activation.json", root)

    def fetch(self):
        self.pending = None
        target = self._installed_platform()
        if target not in {"win-x64", "win-arm64"}:
            return {"ready": False, "message": "No automatic updates for this platform."}
        self._launcher(self._root())
        release = self.check()
        if not release.get("available"):
            return {"ready": False, "message": release["message"]}
        marker = self._journal()
        if marker.is_file():
            if marker.stat().st_size > 4096:
                raise UpdateError("The previous activation record is too large.")
            previous = json.loads(marker.read_text(encoding="utf-8"))
            # A failed health check or an explicit rollback can return here with
            # an older running version. Never loop through the same restart.
            if (previous["platform"] == target
                    and version_tuple(previous["version"]) >= version_tuple(release["version"])):
                return {"ready": False, "version": release["version"], "recovery_hold": True,
                        "message": "Previous update rolled back or interrupted. Waiting for a newer signed release. "
                                   "You can retry this one manually."}
        package = self._download_verified(release)
        self.pending = (release, package["package_path"])
        return {"ready": True, "platform": target, "version": release["version"],
                "message": "Signed update verified. Installation waits for active work to finish."}

    def stage_pending(self):
        if self.pending is None:
            raise UpdateError("No verified automatic update is ready.")
        release, path = self.pending
        self.pending = None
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
