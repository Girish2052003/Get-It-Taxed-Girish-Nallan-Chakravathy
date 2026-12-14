"""Read-only discovery and combined source snapshots with unambiguous per-root lineage."""
from __future__ import annotations

import hashlib
from importlib.util import find_spec
from pathlib import Path
import stat

from . import sources
from .catalog_proof import verify_catalog
from .expressions import _FUNCTIONS
from .forecast_models import MODELS, ML_MODELS
from .source_archives import ARCHIVE_SUFFIXES
from .workspace_settings import Profiles, schema

TEMPLATES = {".xlsx", ".xlsm", ".xltx"}


def discover(params):
    raw = params.get("directory")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Choose a workspace folder to inspect.")
    directory = Path(raw).absolute()
    if sources._redirected_source(directory.lstat()) or not directory.is_dir():
        raise ValueError("Choose a regular workspace directory.")
    options = []
    for path in sorted(directory.iterdir()):
        if path.suffix.casefold() not in TEMPLATES or path.name.startswith("~$"):
            continue
        attributes = path.lstat()
        if stat.S_ISREG(attributes.st_mode) and not sources._redirected_source(attributes):
            options.append({"name": path.name, "path": str(path), "bytes": attributes.st_size})
    return {"templates": options, "status": "missing" if not options else "ready" if len(options) == 1 else "ambiguous"}


def capabilities(app, params):
    from .modes import requested_mode
    profiles = Profiles(app)
    mode = requested_mode(params, profiles.default_mode)
    config = profiles.execution(mode, params)
    learning = profiles.learning
    result = []
    def add(family, label, status="usable", detail=""):
        result.append(dict(family=family, name=label, status=status, detail=detail))
    for label in sorted(sources.FORMATS):
        add("source", label, "unavailable" if label == ".parquet" and find_spec("duckdb") is None else "usable", detail="Subject to source structure and independent readback.")
    from .source_ocr import capabilities as ocr
    scan = ocr()
    for kind in ("images", "pdf"):
        add("review", "OCR " + kind, "usable" if scan[kind] else "unavailable", scan["detail"])
    for suffix in ARCHIVE_SUFFIXES:
        add("container", suffix, "unavailable" if suffix == ".rar" and not any(
            (Path(__file__).parent.parent / "tools").glob("**/unrar*")) else "usable",
            "Archive expansion and member identity checks apply.")
    for name in sorted(_FUNCTIONS):
        add("formula", name, detail="Checked expression subset. Unsupported argument forms remain unresolved.")
    for name in ("sum", "count", "min", "max", "average", "count_distinct", "single", "median"):
        add("aggregate", name)
    for name, (_, minimum, family) in MODELS.items():
        disabled = (name in learning["disabled_algorithms"] or name in ML_MODELS and not learning["enabled"]
                    or name == "lag_quantile" and "quantile_regression" in learning["disabled_algorithms"])
        condition = (" Requires two complete training seasons." if name in ("holt_winters_additive", "seasonal_drift")
                     else " Requires intermittent nonnegative demand with two positive occurrences."
                     if name in ("sba", "croston", "tsb") else "")
        add("forecast", name, "unavailable" if disabled else "experimental" if name == "neural" else "usable",
            f"{family}. At least {minimum} training periods plus chronological validation." + condition)
    for name in ("macro_execution", "unrestricted_sql", "arbitrary_external_workbook_links"):
        add("formula", name, "unsupported", "Outside the safe calculation contract.")
    add("routing", "planner", "unavailable" if mode == "deterministic" or not config["roles"].get("planner")
        else "experimental", "Availability requires a successful connection and permission checks.")
    for item in params.get("queries", []):
        if not any(r["name"] == item for r in result):
            add("unknown", item, "unsupported")
    return {"version": 1, "operations": result, "mode": mode, "settings": list(schema(mode, config))}


def index_roots(roots, cache, emit=None, *, include_hidden=True):
    """Treat each selected folder as an independent authorised population.

    Shared bytes may occur in multiple folders. Preserve each physical identity,
    then re-key each table against its new full logical path before verification.
    """
    if not roots or type(include_hidden) is not bool:
        raise ValueError("Choose source roots and a boolean hidden-file policy.")
    locations = []
    for root in roots:
        original = Path(root)
        if sources._redirected_source(original.lstat()):
            raise ValueError("Select the original evidence folder instead of a link.")
        path = original.resolve(strict=True)
        if not path.is_dir() or any(p.is_relative_to(path) or path.is_relative_to(p) or p.samefile(path) for p in locations):
            raise ValueError("Select separate, non-overlapping source folders.")
        if Path(cache).resolve().is_relative_to(path):
            raise ValueError("Private cache must be outside the selected source folders.")
        locations.append(path)
    files, tables, errors, mapping, exclusions = [], [], [], {}, []
    combined = {"root": str(locations[0]), "index_version": sources.INDEX_VERSION,
                "roots": mapping, "include_hidden_sources": include_hidden, "excluded_hidden": exclusions,
                "files": files, "tables": tables, "errors": errors}
    for n, location in enumerate(locations, 1):
        key = f"R{n}"
        mapping[key] = str(location)
        prefix = key + "/" if len(roots) > 1 else ""
        part = sources.index_sources(str(location), str(Path(cache) / key), emit, include_hidden=include_hidden)
        if Path(part["root"]) != location:
            raise ValueError("Evidence directory changed during source capture.")
        remap = {}
        for table in part["tables"]:
            table["path"] = prefix + table["path"]
            key_bytes = sources.encoded([table["path"], table["sha256"], table["table_no"]]).encode()
            remap[table["id"]] = table["id"] = hashlib.sha256(key_bytes).hexdigest()
            tables.append(table)
        for file in part["files"]:
            file["path"] = prefix + file["path"]
            file["table_ids"] = [remap[identity] for identity in file["table_ids"]]
            if file.get("archive_parent"):
                file["archive_parent"] = prefix + file["archive_parent"]
            files.append(file)
        if "archive_contract" in part:
            combined["archive_contract"] = part["archive_contract"]
        errors.extend({**err, "path": prefix + err["path"]} for err in part["errors"])
        exclusions.extend(prefix + p for p in part.get("excluded_hidden", []))
    combined["sha256"] = sources.inventory_fingerprint(files, errors, sources.INDEX_VERSION)
    verify_catalog(combined)
    return combined
