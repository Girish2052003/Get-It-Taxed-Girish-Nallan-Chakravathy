"""One checked local workbook alongside a guided AI run.

The two runs have independent ledgers and output directories. Both read the
same captured evidence. A local result can never approve a model proposal.
"""
from __future__ import annotations

import copy
from pathlib import Path
import shutil
import time
from uuid import uuid4

from .config import atomic_json


def configure(record, params):
    enabled = params.get("local_preview", False)
    headings = params.get("preview_first_row_headings", False)
    if type(enabled) is not bool or type(headings) is not bool or headings and not enabled:
        raise ValueError("Choose local Excel results before confirming their source headings.")
    if not enabled:
        return
    if (record.get("execution_mode") != "agentic" or not record.get("guided_output")
            or any(record.get(field) for field in ("demonstration", "model_acceptance", "imported_plan_path",
                                                    "review_context", "requirements_origin"))):
        raise ValueError("Local previews are for new AI-led template audits without an imported plan.")
    record["local_preview"] = True
    record["preview_first_row_headings"] = headings


def prepare(app, parent, cancel):
    """Run inside the existing watchdog. Never retry a cancelled or rejected preview on AI resume."""
    from .service import now
    run = parent["run_id"]
    if not parent.get("local_preview") or parent["execution_mode"] != "agentic" or cancel.is_set():
        return parent
    previous = parent.get("local_preview_run_id")
    if previous:
        if parent.get("local_preview_status") != "running":
            return parent
        # A previous invocation may have stopped between the two durable writes.
        try:
            result = app.record(previous)
            if result.get("preview_of") == run and result.get("status") in {"verified", "partial"}:
                return _attach(app, parent, result)
        except (ValueError, OSError):
            pass
        return app._update(run, local_preview_status="interrupted")
    from .modes.controller import validate_run_mode
    new_id = uuid4().hex
    target = app._run_path(new_id)
    parent = app._update(run, local_preview_run_id=new_id, local_preview_status="running", status="planning")
    app._progress(run, {"phase": "planning", "message": "Preparing local Excel results before the first AI request."})
    started = time.monotonic()
    try:
        # Keep a separate checkpoint and charge only the parent's real elapsed
        # time. No provider, new crawl, repair counter reset or change to the AI plan.
        target.mkdir()
        selected = {k: copy.deepcopy(parent[k]) for k in (
            "template_path", "source_path", "snapshot_sha256", "snapshot_source_path", "source_capture",
            "extra_source_paths", "include_hidden_sources", "engine_version", "intelligence_config",
            "intelligence_namespace_available", "resource_selection", "intelligence_contract",
            "agent_intelligence_contract", "execution_mode_contract") if k in parent}
        snapshot = target / ("template" + Path(parent["snapshot_path"]).suffix)
        shutil.copyfile(parent["snapshot_path"], snapshot)
        shutil.copyfile(app._run_path(run) / "source-inventory.json", target / "source-inventory.json")
        settings = {**copy.deepcopy(parent["settings"]), "execution_mode": "deterministic",
                    "network_mode": "offline", "allow_remote_ai": False, "roles": {}, "profiles": []}
        record = {**selected, "run_id": new_id, "preview_of": run, "status": "queued", "created_at": now(),
                  "snapshot_path": str(snapshot), "execution_mode": "deterministic", "settings": settings,
                  "initial_execution_settings": settings, "configuration_revisions": [], "guided_output": True,
                  "output_dir": str(Path(parent["output_dir"]).parent / new_id), "reports": [], "issues": [],
                  "summary": {}, "progress": {"message": "Preparing a local copy"}, "elapsed_seconds": 0,
                  "demonstration": False, "model_acceptance": False, "imported_plan_path": None}
        if parent.get("preview_first_row_headings") is True:
            record["first_row_headings"] = True
        validate_run_mode(record)
        atomic_json(target / "run.json", record)

        def forward(event):
            if event.get("event") == "progress" and event.get("run_id") == new_id:
                data = event.get("data") or {}
                app._progress(run, {"phase": "planning", "message": "Local Excel check · " +
                                    str(data.get("message") or "Checking source evidence")[:360]})

        worker = copy.copy(app)
        worker.emit = forward
        worker._run(new_id, cancel)
        result = app._update(new_id, elapsed_seconds=time.monotonic() - started)
        return _attach(app, parent, result)
    except Exception as exc:
        # Optional local work must not hide a provider failure, poison the
        # permanent AI plan, or be silently labelled as a successful audit.
        if (target / "run.json").is_file():
            try:
                if app.record(new_id).get("status") not in {"verified", "partial", "cancelled", "failed"}:
                    app._update(new_id, status="failed", issues=[{"category": "processing_failure", "reason": str(exc)}])
            except (OSError, ValueError):
                pass
        return app._update(run, local_preview_status="failed", local_preview_error=str(exc)[:400])


def _attach(app, parent, child):
    status = child["status"]
    if (child.get("preview_of") != parent["run_id"] or child.get("execution_mode") != "deterministic"
            or child.get("snapshot_sha256") != parent["snapshot_sha256"]
            or child.get("source_capture") != parent["source_capture"]):
        raise ValueError("The local check belongs to different inputs.")
    meta = {"local_preview_status": status, "local_preview_cells": 0}
    count = child.get("filled_cells", child.get("summary", {}).get("verified_cells", 0))
    if (status in {"partial", "verified"} and count and child.get("filled_templates")
            and child.get("result_workbook") and child.get("result_dir")):
        path = Path(child["result_workbook"])
        folder = Path(child["result_dir"])
        if (path.parent != folder or folder.name != "Results" or path.resolve(strict=True) != path
                or folder.parent.parent != Path(parent["output_dir"]).parent
                or path.suffix.lower() not in {".xlsx", ".xlsm"} or not path.is_file()):
            raise ValueError("The local workbook location changed.")
        meta.update(local_preview_workbook=str(path), local_preview_dir=str(folder), local_preview_cells=count,
                    local_preview_kind=child.get("result_kind", "template"))
    return app._update(parent["run_id"], **meta)
