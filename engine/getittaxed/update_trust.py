"""Built-in update trust generation selected by an explicitly installed release.

This changes no signing key and never imports trust from a feed. The trusted
installer supplies the new application and recovery bootstrap. Settings using
the previous built-in feed can then follow that installed publisher generation.
"""
from __future__ import annotations

LEGACY_UPDATE_FEED = "https://raw.githubusercontent.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/main/updates/stable.json"
TRANSITION_FEED = "https://raw.githubusercontent.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/main/updates/stable-v2.json"

STABLE_UPDATE_FEED = TRANSITION_FEED.removesuffix("v2.json") + "v3.json"


def migrate_builtin_update_settings(updates: dict) -> dict:
    """Return a copy, moving only the old built-in feed with bundled trust.

    An explicit trust override, custom URL or intentionally disabled feed is
    never changed. Automatic-check/download choices remain exactly as saved.
    Reading settings does not rewrite user files, which also preserves rollback.
    """
    result = dict(updates)
    if result.get("manifest_url") in (LEGACY_UPDATE_FEED, TRANSITION_FEED) and result.get("trusted_public_key", "") == "":
        result["manifest_url"] = STABLE_UPDATE_FEED
    return result
