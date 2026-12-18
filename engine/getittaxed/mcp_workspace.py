"""One local, pre-approved audit workspace. Never take paths from MCP messages."""
from __future__ import annotations

import base64
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

from . import __version__
from .diagnostics import _GUIDANCE, _STATUSES, _run_id, _version
from .paths import normalize_system_path, within_protected_path
from .plugin_maintenance import protect_isolated_audit

CHUNK = 48 * 1024
PAGE = 50
GUIDANCE = {
    **_GUIDANCE,
    "planning_budget_insufficient": "Review request and token limits before starting a new audit. Resuming preserves existing limits.",
    "cancelled": "Check saved progress before resuming the audit.",
    "delivery_unavailable": "Check free space and write permissions in the output folder.",
    "requirement_inventory_incomplete": "Review unclear instructions in the template.",
    "planning_contract_incompatible": "Check the new planning rules before starting a fresh audit.",
    "model_interrupted": "Check the provider connection and request timeout.",
    "source_contract_incompatible": "Start a new audit with the original input files.",
}


class ToolError(Exception):
    """Only fixed, user-facing messages are allowed here."""


def _path(value):
    path = Path(value)
    if (not path.is_absolute() or str(path).startswith(("//", "\\\\")) or
            any(":" in p for p in path.parts[1:]) or ".." in path.parts):
        raise ToolError("Choose absolute local paths without parent traversal.")
    return normalize_system_path(path)


def _check(path, *, file=False, missing_ok=False):
    """Reject links, Windows junctions, special files and aliased ancestors."""
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            if missing_ok:
                return None
            raise
        regular = file and part == path
        if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (regular and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
                or (not regular and not stat.S_ISDIR(info.st_mode))):
            raise ToolError("Choose ordinary local folders and files without links or redirects.")
    if path.resolve(strict=True) != path:
        raise ToolError("A local path was redirected. Reselect the folders in the app.")
    return info


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _open(path, identity):
    """Check both the path and the opened object before and after each read."""
    changed = "The file changed. Check the original result on this computer."
    located = _check(path, file=True)
    if _identity(located) != identity:
        raise ToolError(changed)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as stream:
        # Windows path-stat and fd-stat can report different ctimes.
        opened = os.fstat(fd)
        if not os.path.samestat(opened, located):
            raise ToolError(changed)
        yield stream
        if _identity(os.fstat(fd)) != _identity(opened) or _identity(_check(path, file=True)) != identity:
            raise ToolError(changed)


def _read(path, identity, offset, maximum):
    with _open(path, identity) as stream:
        stream.seek(offset)
        return stream.read(maximum)


def _numbers(data, names):
    return {k: data[k] for k in names if type(data.get(k)) is int and 0 <= data[k] < 2**53}


def _summary(record):
    status = record.get("status")
    mode = record.get("execution_mode")
    result = {"status": status if status in _STATUSES or status == "reporting" else "unknown",
              "mode": mode if mode in ("deterministic", "agentic", "hybrid") else "unknown",
              "engine_version": _version(record.get("engine_version")),
              "counts": _numbers(record.get("summary", {}), (
                  "required_cells", "verified_cells", "unresolved_cells", "no_matching_cells",
                  "branches", "repairs", "source_files", "source_tables")),
              "progress": _numbers(record.get("progress", {}), ("completed", "total", "tasks_done", "tasks_total", "worksheet_rows", "feature_rows"))}
    result["counts"].update(_numbers(record, ("filled_cells", "local_preview_cells")))
    if record.get("result_kind") in ("template", "summary", "review"):
        result["kind"] = record["result_kind"]
    # A stopped AI audit can have an independent, usable local workbook.
    # Never include that workbook's location or merge its counts into AI totals.
    if record.get("local_preview_status") in _STATUSES:
        result["local_preview_status"] = record["local_preview_status"]
    return result


def _diagnostics(record):
    """Project onto a public vocabulary. No arbitrary strings, paths, prompts or raw errors."""
    issues = Counter()
    budget = {}
    for item in record.get("issues", []):
        category = item.get("category") if isinstance(item, dict) else None
        issues[category if isinstance(category, str) and category in GUIDANCE else "other"] += 1
        if category in ("model_budget_exhausted", "planning_budget_insufficient"):
            budget = _numbers(item, ("max_calls", "used_calls", "max_reserved_tokens",
                                     "reserved_tokens", "requested_reserved_tokens", "minimum_inventory_requests",
                                     "remaining_model_requests", "minimum_inventory_reserved_tokens",
                                     "remaining_reserved_tokens"))
    return {**_summary(record), "budget": budget, "issues": [
        {"category": key, "count": n, "next_step": GUIDANCE[key]} for key, n in sorted(issues.items())]}


class Workspace:
    def __init__(self, template, source, output, data_dir, share_results, first_row_headings):
        self.template, self.source, self.output, self.data = map(_path, (template, source, output, data_dir))
        self.share_results = share_results is True
        self.headings = first_row_headings is True
        self.app = self.private = None
        self.folders = {}
        self.artifacts = {}
        self._blocks = {}

    def _preflight(self):
        if self.template.suffix.lower() not in {".xlsx", ".xlsm", ".xltx"}:
            raise ToolError("Select an Excel template in Get It Taxed.")
        _check(self.template, file=True)
        _check(self.source)
        _check(self.output, missing_ok=True)
        _check(self.data, missing_ok=True)
        if any(within_protected_path(path, self.source) for path in (self.output, self.data)):
            raise ToolError("Choose output and application folders outside the source folder.")

    def _recent_desktop(self):
        # Do not open the desktop database or initialize the desktop Application.
        # Report only a recent checkpoint for this exact input/output selection.
        runs = self.data / "runs"
        if _check(runs, missing_ok=True) is None:
            return None
        candidates = []
        for folder in runs.iterdir():
            if not _run_id(folder.name):
                continue
            try:
                path = folder / "run.json"
                info = _check(path, file=True)
                if info.st_size <= 8_000_000:
                    candidates.append((info.st_mtime_ns, path, _identity(info)))
            except (OSError, ToolError):
                continue
        for _, path, identity in sorted(candidates, reverse=True)[:30]:
            try:
                record = json.loads(_read(path, identity, 0, identity[2]))
                target = Path(record.get("guided_root") or record["output_dir"])
                if (record.get("run_id") == path.parent.name and target.parent == self.output
                        and Path(record["template_path"]) == self.template
                        and Path(record["source_path"]) == self.source and not record.get("extra_source_paths")):
                    return _diagnostics(record)
            except (OSError, ToolError, KeyError, ValueError, TypeError, AttributeError, RecursionError):
                continue
        return None

    def info(self):
        self._preflight()
        return {"app": "Get It Taxed", "version": __version__, "mode": "deterministic",
                "share_results": self.share_results, "first_row_headings": self.headings,
                "recent_matching_desktop_audit": self._recent_desktop()}

    @protect_isolated_audit
    def start(self):
        self._preflight()
        if self.app is None:
            from .service import Application
            # A separate, private session avoids touching user credentials, global
            # preferences, learning databases or a running desktop's checkpoints.
            self.data.mkdir(parents=True, mode=0o700, exist_ok=True)
            _check(self.data)
            self.private = tempfile.TemporaryDirectory(prefix="mcp-", dir=self.data, ignore_cleanup_errors=True)
            self.app = Application(self.private.name, recover=False)
        if self.app.active:
            raise ToolError("An audit is already running. Check its status before starting another.")
        self.output.mkdir(parents=True, mode=0o700, exist_ok=True)
        _check(self.output)
        folder = Path(tempfile.mkdtemp(prefix="GetItTaxed-", dir=self.output))
        _check(folder)
        run = self.app.dispatch("audit.start", {
            "execution_mode": "deterministic", "guided_output": True, "first_row_headings": self.headings,
            "template_path": str(self.template), "source_path": str(self.source), "output_dir": str(folder)})["run_id"]
        self.folders[run] = folder
        return {"run_id": run, "folder": folder.name, "status": "queued", "mode": "deterministic"}

    def _capture(self, run, record):
        root = Path(record["result_dir"])
        if (root.name != "Results" or root.parent.parent != self.folders[run] or
                root.parent != Path(record["guided_root"])):
            raise ToolError("The results folder differs from the approved run.")
        _check(root)
        paths = dict.fromkeys([record["result_workbook"], *record.get("filled_templates", [])])
        captured = []
        for value in paths:
            path = Path(value)
            if path.parent != root or path.suffix.lower() not in {".xlsx", ".xlsm"}:
                raise ToolError("The result is outside the approved workbook folder.")
            captured.append((path, _identity(_check(path, file=True)), record.get("result_sha256", {}).get(path.name)))
        return captured

    def _results(self, run, record, offset):
        result = {**_summary(record), "folder": self.folders[run].name,
                  "active": record["invocation_active"], "artifacts": []}
        if result["active"]:
            raise ToolError("The audit is still running. Check its status again.")
        if record["status"] not in ("verified", "partial") or not record.get("result_workbook"):
            return {**result, "kind": "unavailable"}
        if run not in self.artifacts:
            self.artifacts[run] = self._capture(run, record)
        files = self.artifacts[run]
        kind = record.get("result_kind")
        if kind not in ("template", "summary", "review"):
            kind = "review" if not result["counts"].get("verified_cells") else "summary" if len(files) > 1 else "template"
        result.update(kind=kind, total_artifacts=len(files), filled_templates=len(record.get("filled_templates", [])))
        for i in range(offset, min(offset + PAGE, len(files))):
            path, identity, _ = files[i]
            if _identity(_check(path, file=True)) != identity:
                raise ToolError("A result changed. Check the workbook on this computer.")
            result["artifacts"].append({"artifact_id": i, "bytes": identity[2],
                                        "kind": kind if i == 0 else "template", "format": path.suffix.lower()[1:]})
        if offset + PAGE < len(files):
            result["next_offset"] = offset + PAGE
        return result

    def _read_artifact(self, run, index, offset):
        files = self.artifacts.get(run, [])
        if not self.share_results or not 0 <= index < len(files):
            raise ToolError("Use an artifact ID listed in results for this run with sharing enabled.")
        path, identity, digest = files[index]
        size = identity[2]
        if not 0 <= offset < size or offset % CHUNK:
            raise ToolError("Start at zero and use the next byte offset returned by the tool.")
        changed = "The workbook differs from the original audit. Review it locally."
        with _open(path, identity) as stream:
            # Commit every block to the worker's pre-publication digest before
            # handing out any bytes. Subsequent reads re-check only that block.
            if path not in self._blocks:
                blocks = []
                original = hashlib.sha256()
                for position in range(0, size, CHUNK):
                    block = stream.read(min(size - position, CHUNK))
                    original.update(block)
                    blocks.append(hashlib.sha256(block).digest())
                if original.hexdigest() != digest:
                    raise ToolError(changed)
                self._blocks[path] = blocks
            stream.seek(offset)
            data = stream.read(CHUNK)
            if hashlib.sha256(data).digest() != self._blocks[path][offset // CHUNK]:
                raise ToolError(changed)
        end = offset + len(data)
        return {"artifact_id": index, "sha256": digest, "offset": offset, "next_offset": end if end < size else None,
                "bytes": size, "base64": base64.b64encode(data).decode("ascii")}

    def call(self, operation, args):
        if operation == "info":
            return self.info()
        if operation == "start":
            return self.start()
        run = args["run_id"]
        if run not in self.folders:
            raise ToolError("Use a run ID started by this connection.")
        if operation == "read":
            return self._read_artifact(run, args["artifact_id"], args.get("offset", 0))
        record = self.app.dispatch("audit.status", {"run_id": run, "compact": operation == "status"})
        if operation == "status":
            return {**_summary(record), "engine_version": __version__, "active": record["invocation_active"],
                    **_numbers(record, ("elapsed", "branches_done", "branch_count"))}
        if operation == "diagnostics":
            return _diagnostics(record)
        if operation == "results":
            return self._results(run, record, args.get("offset", 0))
        if operation == "cancel":
            if not record["invocation_active"]:
                raise ToolError("This audit has already stopped.")
            self.app.dispatch("audit.cancel", {"run_id": run})
            return {"cancellation_requested": True}
        raise ToolError("Unknown action.")

    def close(self):
        if self.app is not None:
            self.app.shutdown()
        if self.private is not None and not (self.app and self.app.active):
            self.private.cleanup()
