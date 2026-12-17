"""Explicit removal of saved audits, separate from report files and audit memory.

History is discovered by runs/<id>/run.json. Journal the checkpoint identities
before renaming them in place. A single SQLite transaction removes the matching
ledger rows and marks the batch committed. Restart restores all uncommitted
checkpoints or finishes cleaning the committed private copies.
"""
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from .audit_memory import checked_path


_ID = re.compile(r"[a-f0-9]{32}")
_IDLE = {"verified", "partial", "waiting", "failed", "cancelled", "interrupted"}
# Never recursively delete a folder. A user may have placed an unrelated file,
# even a report, inside private storage. Match only engine-owned artifacts.
_FILES = re.compile(
    r"(?:active-scopes|cell-input-policy|configuration-switch|deterministic-compilation|"
    r"deterministic-inventory|hybrid-decisions|imported-plan|input-commitment|inventory-capacity|"
    r"inventory-progress|model-budget|plan|planning-checkpoints|planning-page-selection|"
    r"publication-policy|requirement-manifest|scope-[a-f0-9]{32}-[0-9]+|source-inventory|"
    r"template-inventory|uncommitted-plan)\.json|failure\.txt|imported-plan\.part|"
    r"template\.(?:xlsx|xlsm|xltx)(?:\.part)?|(?:model-budget|repair-reviews)\.sqlite(?:-journal|-wal|-shm)?|"
    r"acceptance/[a-f0-9]{32}\.json|"
    r"(?:deterministic-planning|intelligence-context|intelligence-investigations|memory-context|"
    r"repair-checkpoints)/[a-f0-9]{64}\.json|"
    r"evidence(?:-recapture-[a-z0-9_]+)?/(?:R[0-9]+/)?(?:[a-f0-9]{64}\.source|"
    r"(?:shards/[a-f0-9]{64}|source-index-locations)\.sqlite3(?:-journal|-wal|-shm)?)")
_FOLDERS = re.compile(
    r"acceptance|deterministic-planning|intelligence-context|intelligence-investigations|"
    r"memory-context|repair-checkpoints|evidence(?:-recapture-[a-z0-9_]+)?(?:/R[0-9]+)?(?:/shards)?")


def _tidy(root, directory):
    for path in directory.iterdir():
        relative = path.relative_to(root).as_posix()
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            continue
        if stat.S_ISREG(info.st_mode) and _FILES.fullmatch(relative):
            path.unlink()
        elif stat.S_ISDIR(info.st_mode) and _FOLDERS.fullmatch(relative) and not path.is_mount():
            _tidy(root, path)
            _remove_empty(path)


def _remove_empty(directory):
    try:
        directory.rmdir()
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
            raise


def _paths(app, run, batch):
    if not _ID.fullmatch(batch):
        raise ValueError("Invalid history removal journal.")
    directory = app._run_path(run)
    return directory / "run.json", directory / (".removing-" + batch)


def _present(path):
    # A sharing or permissions error must never masquerade as an absent file.
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def _check_file(path, digest):
    if checked_path(path) != path or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("An audit checkpoint changed during history removal. Check the saved audit folder.")


def _recover(app):
    """Called under exclusive foreground ownership, including on startup."""
    with app.ledger._connection() as db:
        rows = db.execute("SELECT run,batch,sha256,committed FROM audit_history_removals").fetchall()
    complete = []
    for run, batch, digest, committed in rows:
        live, staged = _paths(app, run, batch)
        try:
            if _present(staged):
                _check_file(staged, digest)
                if _present(live):
                    raise ValueError("Two audit checkpoints conflict. Resolve the saved audit folder before reopening.")
                if not committed:
                    staged.rename(live)
            elif committed and _present(live):
                # If only the SQLite commit survived a power loss, never readmit
                # a checkpoint with no remaining counters.
                _check_file(live, digest)
                live.rename(staged)
            elif not committed and not _present(live):
                raise ValueError("Cannot restore a missing audit checkpoint.")
            if committed and _present(staged):
                _tidy(live.parent, live.parent)
                staged.unlink()
                _remove_empty(live.parent)
            complete.append((run, batch))
        except OSError:
            # Windows may retain an open handle after a successful commit.
            # Only deferred removal of invisible artifacts can be retried later.
            if not committed or _present(live):
                raise
    if complete:
        with app.ledger._transaction() as db:
            db.executemany("DELETE FROM audit_history_removals WHERE run=? AND batch=?", complete)
    return len(rows) - len(complete)


def recover_history(app):
    with app.ledger._connection() as db:
        pending = db.execute("SELECT 1 FROM audit_history_removals LIMIT 1").fetchone()
    if pending:
        with app._foreground("maintenance"), app.state_lock:
            _recover(app)


def _requested(method, params):
    single = method == "history.delete"
    key = "run_id" if single else "run_ids"
    if set(params) != {key, "confirmed"} or params["confirmed"] is not True:
        raise ValueError("Confirm the exact audits to remove from history.")
    ids = [params[key]] if single else params[key]
    if (not isinstance(ids, list) or not ids or any(not isinstance(run, str) or not _ID.fullmatch(run) for run in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("Choose saved audits from the current history list.")
    return set(ids)


def _prepare(app, requested, clear):
    root = checked_path(app.data_dir / "runs", directory=True)
    records = {}
    batch = uuid4().hex
    for folder in root.iterdir():
        if not _ID.fullmatch(folder.name):
            continue
        if checked_path(folder, directory=True) != folder or folder.is_mount():
            raise ValueError("The audit history folder has been redirected.")
        live, staged = _paths(app, folder.name, batch)
        if not _present(live):
            continue
        raw = checked_path(live).read_bytes()
        record = json.loads(raw)
        if record.get("run_id") != folder.name:
            raise ValueError("A saved checkpoint does not match the audit folder.")
        if record.get("preview_of") in requested and folder.name not in requested:
            raise ValueError("Remove the linked local check first, or clear both together. They share the saved source files.")
        # Avoid accessing unavailable/network sources. No input, report or
        # destination path from checkpoint content is ever passed to unlink.
        for value in (record.get("template_path"), record.get("snapshot_source_path"),
                      record.get("source_path"), record.get("output_dir"), record.get("imported_plan_path"),
                      record.get("guided_root"), record.get("result_dir"), record.get("result_workbook"),
                      *record.get("extra_source_paths", []), *record.get("filled_templates", []),
                      *(r.get("path") if isinstance(r, dict) else r for r in record.get("reports", []))):
            if value and (path := Path(os.path.abspath(value))).is_relative_to(root):
                parts = path.relative_to(root).parts
                if parts and parts[0].lower() in requested:
                    raise ValueError("An audit input or output is inside the selected private checkpoint folder.")
        if folder.name in requested:
            if (record.get("status") not in _IDLE or record.get("invocation_started_at")
                    or record.get("configuration_update_pending") or folder.name in app.supervisor_failures):
                raise ValueError("Finish the audit or resolve its pending changes before removing it.")
            if _present(staged):
                raise ValueError("History removal is already pending.")
        records[folder.name] = hashlib.sha256(raw).hexdigest()
    if not requested.issubset(records) or (clear and requested != set(records)):
        raise ValueError("Audit history changed. Refresh the list and confirm the selection again.")
    with app.ledger._transaction() as db:
        db.executemany("INSERT INTO audit_history_removals(run,batch,sha256) VALUES(?,?,?)",
                       [(run, batch, records[run]) for run in requested])
    return batch, records


def dispatch(app, method, params):
    ids = _requested(method, params)
    with app.lock:
        if (app.active or app.reconfiguring or app.workspace_cancel is not None or app.intelligence_busy
                or app.local_models.is_busy or (app.ml_provisioner is not None and app.ml_provisioner.busy)):
            raise ValueError("Finish or cancel the current audit or background operation before removing history.")
        app.intelligence_busy = True
    try:
        with app._foreground("maintenance"), app.state_lock:
            if checked_path(app.data_dir / "audit.db") != app.ledger.path:
                raise ValueError("The audit database has been redirected.")
            _recover(app)
            batch, records = _prepare(app, ids, method == "history.clear")
            try:
                for run in sorted(ids):
                    live, staged = _paths(app, run, batch)
                    _check_file(live, records[run])
                    live.rename(staged)
                app.ledger.commit_history_removal(batch)
            finally:
                pending = _recover(app)
            return {"deleted": len(ids), "cleanup_pending": pending}
    finally:
        with app.lock:
            app.intelligence_busy = False
