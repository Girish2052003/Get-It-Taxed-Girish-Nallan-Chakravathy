"""One-way, per-invocation stop requests for the scheduler process."""
from __future__ import annotations

import json
import re
import uuid

from .config import atomic_json


def publish(directory, scopes, plan):
    invocation = uuid.uuid4().hex
    view = {"invocation": invocation,
            "branches": [{"index": i, **{k: s.get(k) for k in (
                "company", "branch", "period_start", "period_end", "aliases", "branch_aliases")}}
                         for i, s in enumerate(scopes)],
            "tasks": [{k: t[k] for k in ("id", "sheet", "target")} for t in plan["tasks"]]}
    atomic_json(directory / "active-scopes.json", view)
    return invocation


def _path(directory, invocation, index):
    if not isinstance(invocation, str) or not re.fullmatch("[a-f0-9]{32}", invocation):
        raise ValueError("This audit is no longer executing. Refresh the scope list.")
    if type(index) is not int or index < 0:
        raise ValueError("Invalid branch index.")
    return directory / ("scope-" + invocation + "-" + str(index) + ".json")


def read(directory, invocation, index):
    path = _path(directory, invocation, index)
    try:
        request = json.loads(path.read_bytes())
    except FileNotFoundError:
        return False, set()
    if (request["invocation"] != invocation or request["index"] != index
            or type(request["all"]) is not bool or not isinstance(request["tasks"], list)
            or not all(isinstance(t, str) for t in request["tasks"])):
        raise ValueError("The audit stop request is invalid.")
    return request["all"], set(request["tasks"])


def dispatch(app, method, params):
    run = params["run_id"]
    directory = app._run_path(run)
    with app.lock:
        current = {"invocation": None, "branches": [], "tasks": []}
        if run in app.active and app.record(run).get("status") == "running":
            try:
                current = json.loads((directory / "active-scopes.json").read_bytes())
            except FileNotFoundError:
                pass
        if method == "audit.scopes":
            # Cancellation never needs aliases, dates or other review metadata.
            current["branches"] = [{k: b[k] for k in ("index", "company", "branch")} for b in current["branches"]]
            return current
        invocation, index = params.get("invocation"), params.get("index")
        path = _path(directory, invocation, index)
        if current["invocation"] != invocation or index >= len(current["branches"]):
            raise ValueError("This branch is unavailable. Refresh the scope list.")
        entire, tasks = read(directory, invocation, index)
        if "task_id" in params:
            task = params["task_id"]
            if not isinstance(task, str) or not any(task == t["id"] for t in current["tasks"]):
                raise ValueError("Select an existing audit task.")
            tasks.add(task)
        else:
            entire = True
        atomic_json(path, {"invocation": invocation, "index": index, "all": entire, "tasks": sorted(tasks)})
        return {"run_id": run, "cancellation_requested": True, "scope": "outstanding work only"}
