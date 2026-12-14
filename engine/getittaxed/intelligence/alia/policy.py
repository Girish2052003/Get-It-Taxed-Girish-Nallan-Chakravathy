"""Explicit per-user ALIA permission, without rewriting retained AICL choices."""
from __future__ import annotations

import copy
import time

from .lifecycle import FileLock, private_root, read_private_json, write_private_json


POLICY_VERSION = 1
DEFAULT_POLICY = {
    "version": POLICY_VERSION, "onboarding_completed": False,
    "persistent_runtime": False, "login_startup": False, "proactive": True,
    "autonomous_provisioning": False, "catalogue_sha256": None,
    "max_pack_bytes": 512 * 1024**2, "daily_download_bytes": 1024**3,
    "min_free_disk_mb": 1024, "experiment_interval_seconds": 3600,
    "recovery_interval_seconds": 300,
    "prepare_selected_sources": False, "source_permission_epoch": None,
    "preparation_max_bytes": 512 * 1024**2, "preparation_poll_seconds": 60,
    "preparation_timeout_seconds": 30,
}
PRIVACY_CHOICES = frozenset({"enabled", "auto_learn", "auto_promote", "behavior_enabled",
                            "behavior_personalization", "background_learning"})
POLICY_CHOICES = frozenset(DEFAULT_POLICY) - {"version", "onboarding_completed", "catalogue_sha256", "source_permission_epoch"}


# Resource-only changes never grant autonomy, login startup or data access.
RESOURCE_LIMITS = {
    "max_pack_bytes": (1024, 8 * 1024**3),
    "daily_download_bytes": (1024, 32 * 1024**3),
    "min_free_disk_mb": (128, 1048576),
    "experiment_interval_seconds": (60, 604800),
    "recovery_interval_seconds": (30, 86400),
    "preparation_max_bytes": (1024**2, 64 * 1024**3),
    "preparation_poll_seconds": (10, 86400),
    "preparation_timeout_seconds": (1, 300),
}


def validate_policy(value):
    if not isinstance(value, dict) or set(value) - (set(DEFAULT_POLICY) | {"updated_epoch", "consent_epoch"}):
        raise ValueError("Unknown persistent intelligence policy.")
    result = copy.deepcopy(DEFAULT_POLICY)
    result.update(value)
    if type(result["version"]) is not int or result["version"] != POLICY_VERSION:
        raise ValueError("This intelligence policy requires a compatible application version.")
    for key in ("onboarding_completed", "persistent_runtime", "login_startup", "proactive", "autonomous_provisioning", "prepare_selected_sources"):
        if type(result[key]) is not bool:
            raise ValueError("Intelligence permission switches must be true or false.")
    for key, (low, high) in RESOURCE_LIMITS.items():
        if type(result[key]) is not int or not low <= result[key] <= high:
            raise ValueError("The intelligence resource policy has an invalid bounded setting.")
    if result["max_pack_bytes"] > result["daily_download_bytes"]:
        raise ValueError("The individual library/model archive budget exceeds the daily download budget.")
    commitment = result["catalogue_sha256"]
    if commitment is not None:
        import re
        if not isinstance(commitment, str) or not re.fullmatch(r"[0-9a-f]{64}", commitment):
            raise ValueError("Authorize an exact verified catalogue fingerprint.")
    if result["autonomous_provisioning"] and not commitment:
        raise ValueError("Automatic provisioning needs an explicitly authorized catalogue.")
    if result["login_startup"] and not result["persistent_runtime"]:
        raise ValueError("Login startup requires permission for the persistent runtime.")
    epoch = result["source_permission_epoch"]
    if epoch is not None and (type(epoch) not in {int, float} or not 0 < epoch < 1e12):
        raise ValueError("The source preparation authorization time is invalid.")
    if result["prepare_selected_sources"] and epoch is None:
        raise ValueError("Selected-source preparation needs its disclosed authorization time.")
    if not result["onboarding_completed"] and (result["persistent_runtime"] or result["autonomous_provisioning"] or result["prepare_selected_sources"]):
        raise ValueError("Complete intelligence onboarding before authorizing autonomous work.")
    return result


class PolicyStore:
    def __init__(self, data_dir, *, fresh_install=False):
        self.root = private_root(data_dir)
        self.path = self.root / "policy.json"
        self.fresh_install = bool(fresh_install)

    def get(self):
        return validate_policy(read_private_json(self.path, default=DEFAULT_POLICY))

    def status(self, service=None):
        value = self.get()
        config = service.config() if service is not None else None
        recommendations = {"persistent_runtime": True, "login_startup": True, "proactive": True,
                           "prepare_selected_sources": True,
                           "behavior_enabled": True, "enabled": True, "auto_learn": True,
                           "auto_promote": True, "background_learning": True}
        return {"policy": value, "onboarding_required": not value["onboarding_completed"],
                "recommended_choices": recommendations,
                "current_privacy_choices": {k: config[k] for k in sorted(PRIVACY_CHOICES)} if config else {},
                "fresh_install": self.fresh_install,
                "disclosure": "Optional local intelligence uses approved audit experience and app interaction categories. "
                              "Login startup and work after closing the window require your permission. "
                              "Selected-source preparation reads folders you select in new audits after this permission and keeps private local snapshots; each folder can be revoked. "
                              "Automatic library and safe model-data downloads require a separately reviewed catalogue fingerprint and bounded download/storage budgets. "
                              "Interaction learning records app categories, without observing other applications or collecting typed text or credentials.",
                "existing_choices_preserved": True}

    def configure(self, choices, *, consent=False, service=None, catalogue_sha256=None):
        if not isinstance(choices, dict) or set(choices) - (POLICY_CHOICES | PRIVACY_CHOICES):
            raise ValueError("Choose the disclosed intelligence permission and resource settings.")
        privacy = {key: value for key, value in choices.items() if key in PRIVACY_CHOICES}
        if any(type(value) is not bool for value in privacy.values()):
            raise ValueError("Learning privacy choices must be true or false.")
        if privacy and service is None:
            raise ValueError("The existing learning service is required to save privacy choices.")
        with FileLock(self.root / "policy.lock", timeout=5):
            previous = self.get()
            proposed = {**previous, **{k: v for k, v in choices.items() if k in POLICY_CHOICES}}
            permission_increase = any(proposed[key] and not previous[key] for key in
                                      ("persistent_runtime", "login_startup", "autonomous_provisioning", "prepare_selected_sources"))
            if service is not None:
                old_privacy = service.config()
                permission_increase = permission_increase or any(value and not old_privacy[key] for key, value in privacy.items())
            if permission_increase and consent is not True:
                raise ValueError("Explicitly authorize these intelligence permissions first.")
            if consent is True:
                proposed.update(onboarding_completed=True, consent_epoch=time.time())
            if proposed["prepare_selected_sources"] and not previous["prepare_selected_sources"]:
                proposed["source_permission_epoch"] = time.time()
            if catalogue_sha256 is not None:
                if consent is not True:
                    raise ValueError("Authorize the selected catalogue before changing its trust commitment.")
                proposed["catalogue_sha256"] = catalogue_sha256
            if not proposed["persistent_runtime"]:
                proposed["login_startup"] = False
            proposed["updated_epoch"] = time.time()
            validated = validate_policy(proposed)
            # Permission reduction reaches the durable ALIA gate before changing
            # AICL; an interrupted save cannot leave autonomous collection on.
            write_private_json(self.path, validated)
            if privacy:
                service.configure(privacy)
        return self.status(service)

    def configure_resources(self, choices, *, expected):
        """Compare and replace only non-permission limits under the policy lock."""
        if not isinstance(choices, dict) or set(choices) - RESOURCE_LIMITS.keys():
            raise ValueError("Only shared intelligence resource limits can be changed here.")
        with FileLock(self.root / "policy.lock", timeout=5):
            current = self.get()
            if current != expected:
                raise ValueError("Shared intelligence policy changed. Review the current values again.")
            candidate = validate_policy({**current, **choices})
            if candidate != current:
                candidate["updated_epoch"] = time.time()
                write_private_json(self.path, candidate)
            return candidate

    def authorized(self, service=None):
        value = self.get()
        return bool(value["onboarding_completed"] and value["persistent_runtime"]
                    and (service is None or service.config()["enabled"]))
