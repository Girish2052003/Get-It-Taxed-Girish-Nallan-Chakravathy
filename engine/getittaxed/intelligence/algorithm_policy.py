"""Registry-driven, reviewed exclusions shared by AICL and UFE.

An allowed adapter is not necessarily installed, eligible or qualified.
Neither this editor nor its factory reset downloads models or dependencies.
"""
from ..forecast_models import MODELS


def options(registry, current):
    by_id = {}
    for spec in registry.specifications():
        by_id[spec["id"]] = {
            "id": spec["id"], "domain": spec["domain"], "backend": spec["backend"],
            "engines": ["AICL"], "mandatory": False,
        }
    for key in MODELS:
        if key in by_id:
            by_id[key]["engines"].append("UFE")
        else:
            by_id[key] = {"id": key, "domain": "forecasting", "backend": "builtin",
                          "engines": ["UFE"], "mandatory": False}
    by_id["naive"]["mandatory"] = True
    for key in current:
        if key not in by_id:
            by_id[key] = {"id": key, "domain": "retired_or_unknown", "backend": "unknown",
                          "engines": [], "mandatory": False, "retired": True}
    return sorted(by_id.values(), key=lambda row: (row["domain"], row["id"]))


def validate_exclusions(registry, requested, current):
    if (not isinstance(requested, list) or any(not isinstance(key, str) or not key or len(key)>128 for key in requested)
            or len(set(requested)) != len(requested)):
        raise ValueError("Choose distinct algorithm identifiers from the registered catalogue.")
    allowed = {row["id"] for row in options(registry, current)}
    if set(requested) - allowed:
        raise ValueError("Unknown algorithm identifier. Refresh the settings catalogue.")
    if "naive" in requested and "naive" not in current:
        raise ValueError("The naive forecast comparison is mandatory for independent validation.")
