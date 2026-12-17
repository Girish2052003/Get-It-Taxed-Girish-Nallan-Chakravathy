"""One reviewed text clarification creates a separate, hash-bound master revision."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import tempfile
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .paths import within_protected_path
from .config import atomic_json
from .deterministic.language import RuleError, parse_instruction, field_key
from .intelligence.store import digest
from .number_formats import SnapshotNumberFormats, covers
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


def _ratio_places(master, req, roles):
    """Suggest precision only for plain percentage formats on the first output row.

    No worksheet style grants permission to round. The wording must be reviewed
    and written to a new master before the calculation can use the proposal.
    """
    tab = next(s for s in master["sheets"] if s["name"] == req["sheet"])
    row, col = coordinate_to_tuple(req["target"])
    offset = req["output_columns"][roles.index("points")]["column_offset"]
    address = get_column_letter(col + offset) + str(row)
    catalogue = master.get("metadata", {}).get("number_formats")
    if not catalogue:
        return None
    formats = SnapshotNumberFormats(tab, catalogue)
    if any(covers(area, address) for entry in formats.overrides for area in entry["ranges"]):
        return None
    fields = formats.fields(address)
    if fields.get("number_format_status") != "resolved":
        return None
    match = re.fullmatch(r"0(?:\.(0{1,12}))?%", fields.get("number_format") or "")
    return len(match[1] or "") if match else None


def choices(master):
    """Offer alternatives to the author. No selection is a financial default."""
    from . import comparison_reports as prices, sales_return_reports as returns
    from .deterministic.template_semantics import records

    entries = list(records(master))
    options = []

    def offer(ref, label, clause):
        instruction = ref["text"].rstrip() + " " + clause
        if len(instruction) <= 32767:
            options.append({**ref, "label": label, "instruction": instruction})

    for req, intent, _ in prices.discover(entries):
        ref = req["refs"][0]
        if (intent.get("comparison") != "bill" or prices._difference(ref["text"]) or
                not {"unit_gap", "value_gap"}.issubset(intent["roles"])):
            continue
        for rate in ("purchase rate", "retail price"):
            for left, right in ((rate, "selling rate"), ("selling rate", rate)):
                offer(ref, f"{left.capitalize()} minus {right}",
                      f"Variation per unit = {left} minus {right}. Variation in value = quantity times variation per unit.")
    for req, intent, _ in returns.discover(entries):
        rule = intent["rule"]
        ref = req["refs"][0]
        if (rule["grain"] != "item" or len(req["refs"]) != 1 or returns._caption(ref["text"])[1]
                or rule["bases"] or rule["dates"]):
            continue
        places = _ratio_places(master, req, intent["roles"])
        suffix = "" if places is None else f" Round percentage points half up to {places} decimal places."
        hint = "" if places is None else f" (round % half up to {places} places)"
        for basis in ("amount", "quantity"):
            precision = " Preserve long amounts as text." if basis == "amount" else ""
            note = " · exact text over 15 digits" if precision else ""
            for date in ("sales export date", "period end"):
                clause = f"Compare by {basis}. Use stock from the {date}."
                offer(ref, f"{basis.capitalize()} with stock at {date}" + hint + note, clause + precision + suffix)
                if not rule["absolute"]:
                    offer(ref, f"Absolute returns by {basis} with stock at {date}" + hint + note,
                          clause + " Use absolute returns." + precision + suffix)
    return {"template_sha256": master["sha256"], "choices": options}


def clarify(app, params):
    source = Path(params["template_path"]).absolute()
    if source.is_symlink() or source.suffix.lower() not in {".xlsx", ".xlsm", ".xltx"}:
        raise ValueError("Select a regular Excel template.")
    master = inspect_template(source)
    if params.get("action") == "choices":
        result = choices(master)
        if params.get("reference_path"):
            from .prior_formulas import annotate
            annotate(params["reference_path"], result["choices"])
        return result
    if params.get("expected_template_sha256", master["sha256"]) != master["sha256"]:
        raise ValueError("This template has changed. Check its rules again before choosing a calculation.")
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
