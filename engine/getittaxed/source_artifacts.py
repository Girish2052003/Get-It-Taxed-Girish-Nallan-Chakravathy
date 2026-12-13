"""Recognize retained application products without excluding a directory by name.

Only existing, immutable snapshots are inspected. Paths inside delivery receipts
are never opened. Recognition is structural provenance, not authentication.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path, PureWindowsPath
import re
import sqlite3
from contextlib import closing

from . import source_store


_LOOKUP = "source-index-locations.sqlite3"
_MANIFEST = "run-manifest.json"
MARKERS = frozenset({_LOOKUP, _MANIFEST})
_HASH = re.compile(r"[0-9a-f]{64}")
_REPORT = re.compile(r"(.+)-(VERIFIED|PARTIAL|MODEL-SAMPLE)\.(xlsx|xlsm|xltx|xltm)")
_DOCUMENT_LIMIT = 64 * 1024**2


def _document(path):
    if path.stat().st_size > _DOCUMENT_LIMIT:
        return None

    def unique(pairs):
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return values

    try:
        data = json.loads(path.read_bytes(), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _valid_hash(value):
    return isinstance(value, str) and _HASH.fullmatch(value) is not None


def _delivery(manifest):
    """Match the branch structure, independent publication and ledger commitments."""
    if (not manifest or not re.fullmatch(r"[a-f0-9]{32}", str(manifest.get("run_id", "")))
            or not _valid_hash(manifest.get("template_sha256"))
            or not _valid_hash(manifest.get("source_sha256"))
            or not isinstance(manifest.get("reports"), list)
            or not isinstance(manifest.get("branches"), list)
            or not isinstance(manifest.get("summary"), dict)
            or not isinstance(manifest.get("issues"), list)
            or not isinstance(manifest.get("engine_version"), str)):
        return None
    committed, evidence = {}, {}
    for branch in manifest["branches"]:
        if not isinstance(branch, dict) or not branch.get("report"):
            continue
        path, structure, ledger = branch["report"], branch.get("structure"), branch.get("accountability")
        if (not isinstance(path, str) or path not in manifest["reports"] or not isinstance(structure, dict)
                or not isinstance(ledger, dict) or structure.get("path") != path
                or structure.get("template_sha256") != manifest["template_sha256"]
                or not _valid_hash(structure.get("sha256")) or not _valid_hash(ledger.get("sha256"))):
            continue
        saved = structure.get("independent_saved_checks")
        if (not isinstance(saved, dict) or saved.get("original_parts_preserved") is not True
                or any(type(structure.get(k)) is not int or saved.get(k) != structure[k]
                       for k in ("writes", "annotations"))):
            continue
        name = PureWindowsPath(path).name
        match = _REPORT.fullmatch(name)
        if not match or ledger.get("name") != match[1] + "-accountability.json":
            continue
        committed[name] = ("audit_report", structure["sha256"])
        committed[ledger["name"]] = ("accountability", ledger["sha256"])
        evidence[match[1] + "-evidence.html"] = ledger["name"]
    if not committed:
        return None
    return committed, evidence


def _issues_digest(issues):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=["category", "sheet", "cell", "task_id", "reason"],
                            extrasaction="ignore")
    writer.writeheader()
    for issue in issues:
        if not isinstance(issue, dict):
            return None
        writer.writerow({k: ("'" + str(v) if str(v).startswith(("=", "+", "-", "@")) else v)
                         for k, v in issue.items()})
    return hashlib.sha256(stream.getvalue().encode("utf-8-sig")).hexdigest()


def _metadata(name, snapshot, sha, manifest, evidence):
    if name == "Unresolved issues.csv" and sha == _issues_digest(manifest["issues"]):
        return "issue_list"
    if name == "Audit Summary.html" or name in evidence:
        with snapshot.open("rb") as stream:
            prefix = stream.read(4096)
        if (name == "Audit Summary.html" and prefix.startswith(b'<!doctype html><html lang="en">')
                and b"<title>Get It Taxed audit result</title>" in prefix and b"<h1>Get It Taxed</h1>" in prefix):
            return "audit_summary"
        if (name in evidence and prefix.startswith('<!doctype html><meta charset="utf-8"><title>Get It Taxed — Evidence</title>'.encode())
                and b"Complete cell and row evidence ledger" in prefix):
            return "audit_evidence"
    if name == "Report status.json":
        if _document(snapshot) == {"run_id": manifest["run_id"], "status": manifest.get("status"),
                                  "current_reports": manifest["reports"],
                                  "historical_reports": manifest.get("historical_reports", [])}:
            return "report_status"
    if name == "audit-plan.json":
        plan = _document(snapshot)
        if (plan and plan.get("template_sha256") == manifest["template_sha256"] and plan.get("version") == 1
                and all(isinstance(plan.get(k), list) for k in ("tasks", "cells", "issues"))
                and isinstance(plan.get("scope"), dict)):
            return "audit_plan"
    if name == "source-inventory.json":
        inventory = _document(snapshot)
        if (inventory and inventory.get("sha256") == manifest["source_sha256"]
                and all(isinstance(inventory.get(k), list) for k in ("files", "tables", "errors"))):
            from .sources import inventory_fingerprint
            try:
                if inventory_fingerprint(inventory["files"], inventory["errors"],
                                         inventory.get("index_version")) == manifest["source_sha256"]:
                    return "source_inventory"
            except (TypeError, KeyError, ValueError):
                return None
    return None


def _database(snapshot, lookup=False):
    """Read a snapshot as immutable. Never create a journal or consult neighboring DB files."""
    try:
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            if not lookup:
                source_store._validate_shard(db)
                if {row[0] for row in db.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")} != {
                            "members", "catalog", "records", "structural"}:
                    return False
            else:
                objects = db.execute("SELECT type,name FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'").fetchall()
                if objects != [("table", "locations")]:
                    return False
                columns = list(db.execute("PRAGMA table_info(locations)"))
                if [(c[1], c[2], c[5]) for c in columns] != [
                    ("member_key", "TEXT", 1), ("source_sha256", "TEXT", 0), ("format", "TEXT", 0),
                    ("index_version", "TEXT", 0), ("shard", "TEXT", 0), ("digest", "TEXT", 0)
                ]:
                    return False
            query = ("SELECT member_key,source_sha256,format,index_version,shard,digest FROM locations"
                     if lookup else "SELECT member_key,source_sha256,format,index_version FROM members")
            for key, sha, fmt, version, *location in db.execute(query):
                if source_store.member_key(sha, fmt, version) != key:
                    return False
                if lookup and (not _valid_hash(location[1]) or location[0] != location[1] + ".sqlite3"):
                    return False
            return True
    except (sqlite3.Error, ValueError, TypeError):
        return False


class GeneratedArtifacts:
    """Track only structural markers from the same directory or archive member prefix."""

    def __init__(self, selected):
        if not isinstance(selected, (list, tuple, set, frozenset)) or not all(
                isinstance(p, str) and p and not p.startswith("/") and not {"", ".", ".."}.intersection(p.split("/"))
                for p in selected):
            raise ValueError("Explicit generated evidence requires exact relative file paths.")
        self.selected = frozenset(selected)
        self.deliveries = {}
        self.caches = {}

    def register(self, relative, sha, snapshot):
        parent, _, name = relative.rpartition("/")
        if name == _MANIFEST:
            manifest = _document(snapshot)
            receipt = _delivery(manifest)
            if receipt:
                self.deliveries[parent] = (sha, manifest, *receipt)
        elif name == _LOOKUP and _database(snapshot, lookup=True):
            self.caches[parent] = sha

    def classify(self, entry, snapshot):
        relative, sha = entry["path"], entry["sha256"]
        parent, _, name = relative.rpartition("/")
        role, anchor, mismatch = None, None, False
        if parent in self.deliveries:
            anchor, manifest, committed, evidence = self.deliveries[parent]
            if name == _MANIFEST and sha == anchor:
                role = "delivery_manifest"
            elif name in committed:
                role, expected = committed[name]
                mismatch = expected != sha
            else:
                role = _metadata(name, snapshot, sha, manifest, evidence)
        if not role and parent in self.caches:
            anchor = self.caches[parent]
            if name == _LOOKUP and sha == anchor:
                role = "cache_locator"
            elif name.endswith(".source") and _valid_hash(name[:-7]):
                role, mismatch = "cache_snapshot", name[:-7] != sha
        if not role and name.lower().endswith((".sqlite3", ".db", ".sqlite")):
            with snapshot.open("rb") as stream:
                header = stream.read(72)
            if (header.startswith(b"SQLite format 3\x00") and
                    int.from_bytes(header[68:72], "big") == source_store.APPLICATION_ID and _database(snapshot)):
                role, anchor = "cache_shard", sha
                stem = name.rsplit(".", 1)[0]
                mismatch = bool(_valid_hash(stem) and stem != sha)
        if not role:
            return False
        entry.update(generated_artifact=role, identified_by_sha256=anchor)
        if relative in self.selected:
            entry["explicit_evidence"] = True
            return False
        if mismatch:
            entry.update(status="ambiguous", error="The prior application artifact's recorded SHA-256 differs. "
                         "Review the changed file before explicitly selecting it as evidence.")
        else:
            entry.update(status="non_source", reason=f"Generated application artifact ({role}).")
        return True

def earlier_population_change(files):
    """Retained historical reports remain readable. Require a rescan to use old derived inputs."""
    known = GeneratedArtifacts(())
    for entry in files:
        if entry.get("snapshot_path") and entry["path"].rpartition("/")[2] in MARKERS:
            known.register(entry["path"], entry["sha256"], Path(entry["snapshot_path"]))
    for entry in files:
        if not entry.get("table_ids") or not entry.get("snapshot_path"):
            continue
        inspected = dict(entry)
        if known.classify(inspected, Path(entry["snapshot_path"])):
            return entry["path"], {"feature": "generated_input_population",
                                   "role": inspected["generated_artifact"]}
    return None
