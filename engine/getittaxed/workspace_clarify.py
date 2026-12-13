"""One reviewed text clarification creates a separate, hash-bound master revision."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile

from .paths import within_protected_path
from .config import atomic_json
from .deterministic.language import RuleError, parse_instruction, field_key
from .intelligence.store import digest
from .workbooks import inspect_template, write_report, digest_file


def _meaning(text):
    try:
        intent = parse_instruction(text)
        if intent:
            return {k: v for k, v in intent.items() if k in
                    {"kind", "metric", "field", "aggregate", "group_by", "filters", "where", "predicate", "expression"}}
    except RuleError:
        pass
    return {"field_hint": field_key(text), "binding": "requires current source and full-template review"}


def _lookup(master, sheet, address):
    row = next((cell for tab in master["sheets"] if tab["name"] == sheet
                for cell in tab["cells"] if cell["address"] == address), None)
    if not row or row.get("formula") or not isinstance(row.get("value"), str):
        raise ValueError("Select an existing text instruction or heading. Formulas and result cells cannot be rewritten here.")
    return row["value"]


def clarify(app, params):
    source = Path(params["template_path"]).absolute()
    if source.is_symlink() or source.suffix.lower() not in {".xlsx", ".xlsm", ".xltx"}:
        raise ValueError("Select a regular Excel template.")
    master = inspect_template(source)
    sheet = params["sheet"]
    address = params["cell"].strip().upper()
    original = _lookup(master, sheet, address)
    replacement = params["instruction"]
    if (not isinstance(replacement, str) or not replacement.strip() or len(replacement) > 32767 or
            replacement == original or replacement.lstrip().startswith(("=", "+", "-", "@"))):
        raise ValueError("Enter a changed, nonempty text instruction, without formula prefixes.")
    learning, ready = app._capture_learning()
    if not ready:
        raise ValueError("Restore your local profile before reviewing a permanent clarification.")
    scope = digest([learning["organization_id"], learning["user_id"]])
    binding = {"version": 1, "template_sha256": master["sha256"], "sheet": sheet, "cell": address,
               "original": original, "proposed": replacement, "scope_sha256": scope,
               "before": _meaning(original), "after": _meaning(replacement)}
    review = digest(binding)
    reply = {**binding, "review_sha256": review, "message":
             f"Review {sheet}!{address}. This changes only the new master. Its source selection, affected calculations "
             "and dependent cells will be determined again during the next audit."}
    if params.get("confirmed") is not True:
        return reply
    if params.get("review_sha256") != review:
        raise ValueError("The template, explanation or user scope changed after review. Preview again.")
    destination = Path(params["export_path"]).absolute()
    if (source.suffix.casefold() != destination.suffix.casefold() or destination.exists() or destination.is_symlink()
            or within_protected_path(destination, app.data_dir)):
        raise ValueError("Choose a new file of the same type outside private application data.")
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / destination.name
        receipt = write_report(source, staged, [{"sheet": sheet, "cell": address, "kind": "value", "value": replacement}])
        if (receipt["template_sha256"] != master["sha256"] or digest_file(source) != master["sha256"] or
                _lookup(inspect_template(staged), sheet, address) != replacement):
            raise ValueError("The source changed or the clarified text failed readback.")
        decision = {**binding, "approved_at": datetime.now(timezone.utc).isoformat(),
                    "review_sha256": review, "revision_sha256": receipt["sha256"]}
        # Save the scoped decision before delivering the file. The decision never
        # grants automatic authority to modify another revision or to reuse results.
        atomic_json(app.data_dir / "workspace" / scope / "clarifications" / (digest(decision) + ".json"), decision)
        os.link(staged, destination)
    return {**reply, "message": "New master saved. Run a fresh audit to verify the changed interpretation.",
            "export_path": str(destination), "sha256": receipt["sha256"]}
