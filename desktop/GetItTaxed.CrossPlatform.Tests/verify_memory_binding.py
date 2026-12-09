"""Independent readback of synthetic UI changes through the production memory retriever."""
import json
from pathlib import Path
import sys

from getittaxed.audit_memory import MemoryStore
from getittaxed.workbooks import inspect_template


def main():
    data, run_id, phase = sys.argv[1:]
    directory = Path(data) / "runs" / run_id
    record = json.loads((directory / "run.json").read_text(encoding="utf-8"))
    if record.get("demonstration") is not True or record.get("status") != "verified":
        raise AssertionError("The observer accepts only a completed synthetic demonstration")
    template = inspect_template(record["snapshot_path"])
    inventory = json.loads((directory / "source-inventory.json").read_text(encoding="utf-8"))
    store = MemoryStore(data)
    hints = store.retrieve(template, inventory, {"company": "Example Trading"})["hints"]
    foreign = store.retrieve(template, inventory, {"company": "Unrelated Synthetic Company"})["hints"]
    if foreign:
        raise AssertionError("Company-scoped hints leaked to an unrelated company")
    if phase in {"pending", "invalidated"} and hints:
        raise AssertionError("Unapproved or revoked hints remained eligible")
    if phase == "approved" and not hints:
        raise AssertionError("Approved historical patterns did not reach actual retrieval")
    print(json.dumps({"hint_count": len(hints), "unrelated_company_hint_count": len(foreign), "phase": phase}))


if __name__ == "__main__":
    main()
