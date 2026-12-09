"""Financial admission of retained source populations, separate from history reads."""

import re

from .contracts import PlanError


# These older inferred roles were stored outside the executable record body.
# Native declared_total has a distinct, explicit workbook contract and is not
# included. Current ambiguous_* candidates remain in the body and are also not
# included. Compatibility depends on actual exclusions, not a version label.
_REMOVED_INFERRED_ROLES = ("summary", "section", "repeated_header", "repeated_preamble")
_DETAIL_LIMIT = 16


class SourcePopulationIncompatible(PlanError):
    category = "source_population_incompatible"

    def __init__(self, affected, examples):
        self.details = {"affected_table_count": affected, "affected_tables": examples,
                        "affected_tables_truncated": affected > len(examples)}
        super().__init__(
            "This retained source population used automatic inferred row exclusions "
            "that require a fresh audit under the current engine. Start a new audit "
            "from the current original SOURCE files. Existing reports, evidence, "
            "attempt counters and spent budgets remain retained as historical records."
        )


def require_compatible_source_population(inventory):
    """Reject proven old inferred omissions using bounded catalog metadata only.

    This performs no source/index I/O, row enumeration, reindexing or mutation.
    The application proves retained metadata against its committed catalog
    before financial dispatch; existing independent verification keeps that
    integrity proof. Historical readers deliberately do not call this gate.
    The whole retained SOURCE is checked because an omitted row can contain a
    scope identity that never reached any previously selected financial task.
    """
    affected, examples = 0, []
    for table in inventory.get("tables", ()):
        metadata = table.get("metadata", {})
        counts = metadata.get("structural_counts", {})
        removed = {role: counts[role] for role in _REMOVED_INFERRED_ROLES
                   if type(counts.get(role)) is int and counts[role] > 0}
        # Older ordinary grids kept their inferred header and preamble only in
        # metadata, outside records. A text/numeric transition cannot prove
        # that these were not records. Current grids retain their candidates
        # in records and have header_row=None; intrinsic named-record formats
        # have no such omission, and native Table ranges declare their layout.
        if (not metadata.get("native_range") and metadata.get("header_row") is not None
                and isinstance(metadata.get("header_values"), list)):
            removed["inferred_header"] = 1
            if metadata.get("preamble"):
                removed["inferred_preamble"] = len(metadata["preamble"])
        if not removed:
            continue
        affected += 1
        if len(examples) < _DETAIL_LIMIT:
            identity = table.get("id", "")
            examples.append({"table_id": identity if isinstance(identity, str) and
                             re.fullmatch(r"[a-fA-F0-9]{64}", identity) else "unavailable",
                             "excluded_inferred_role_counts": removed})
    if affected:
        raise SourcePopulationIncompatible(affected, examples)
