"""Source-relative plugin files shipped unchanged by Windows releases."""

from published_release_history import version_components


PLUGIN_ROOT = "engine/getittaxed/plugin_source/"
PLUGIN_FILES = frozenset(PLUGIN_ROOT + path for path in (
    "plugin.json", "mcp.json", "skills/get-it-taxed/SKILL.md",
))


def plugin_population(names, version, *, prefix=""):
    """Reject omissions, unreviewed additions, duplicates and case variants."""
    root = (prefix + PLUGIN_ROOT).casefold()
    actual = [name for name in names if name.casefold().startswith(root)]
    expected = {prefix + name for name in PLUGIN_FILES} if version_components(version) >= (0, 9, 0) else set()
    if len(actual) != len(expected) or set(actual) != expected:
        raise ValueError("Plugin source files differ from the required release population.")
