"""Exact template evidence handles; never inferred requirements or source facts.

Handles only select an original record. They are expanded before the existing
grounding checks and never replace those checks or independent semantic review.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import re

from .contracts import PlanError, fingerprint
from .requirements import instruction_id

# A 128-bit SHA-256 prefix reduces repeated page traffic. The registry retains
# the full identity digest and rejects collisions; the full template commitment
# and exact original citation remain authoritative. These IDs are selectors,
# not publisher signatures or evidence of semantic relevance.
REFERENCE_ID_PATTERN = r"^r_[A-Za-z0-9_-]{21}[AQgw]$"


def _short_id(identity_digest):
    return "r_" + base64.urlsafe_b64encode(bytes.fromhex(identity_digest)[:16]).rstrip(b"=").decode("ascii")


class TemplateReferences:
    def __init__(self, template_sha256):
        self.template_sha256 = template_sha256
        self._references = {}
        self._identities = {}
        self._records = {}

    def annotate(self, sheet, record):
        """Called only while rendering original template cells/instructions."""
        if "cell" in record:
            cell = record["cell"]
            value = cell.get("formula") or cell.get("value")
            if value is None or not str(value).strip():
                return record
            ref = {"sheet": sheet, "cell": cell["address"], "text": str(value)}
            kind = "formula" if cell.get("formula") else "cell_value"
        elif "instructions" in record:
            note = record["instructions"]
            if not isinstance(note.get("text"), str) or not note["text"].strip():
                return record
            # An anchored comment has its own identity, even when its cell has
            # another visible value or another comment with identical wording.
            ref = {"sheet": sheet, "instruction_id": instruction_id(note), "text": note["text"]}
            kind = "instruction"
        else:
            return record
        if not isinstance(self.template_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", self.template_sha256) is None:
            raise PlanError("An original template snapshot hash is required to issue reference IDs.")
        digest = fingerprint({"template_sha256": self.template_sha256, "kind": kind, "ref": ref})
        ident = _short_id(digest)
        if ident in self._identities and self._identities[ident] != digest:
            raise PlanError("Template reference identity collision.")
        self._identities[ident] = digest
        self._references[ident] = ref
        annotated = {**record, "ref_id": ident}
        self._records[fingerprint(annotated)] = ident
        return annotated

    def is_template_record(self, record_id):
        return record_id in self._records

    def available(self, records):
        """Admit only complete original records from actually delivered pages.

        A fragment can expose an ID before its evidence has been delivered. Its
        ID is unusable until all contiguous fragments reproduce the exact hash
        of the original annotated record. Notes and source records never enter
        this registry, even if they contain a copied handle.
        """
        available, fragments = set(), {}
        for record in records:
            if "json_fragment" not in record:
                ident = self._records.get(fingerprint(record))
                if ident:
                    available.add(ident)
                continue
            record_id = record.get("record_id")
            if record_id not in self._records:
                continue
            offset, text, final = record.get("offset"), record.get("json_fragment"), record.get("final")
            if type(offset) is not int or offset < 0 or not isinstance(text, str) or type(final) is not bool:
                raise PlanError("Invalid delivered template fragment.")
            parts = fragments.setdefault(record_id, {})
            item = (text, final)
            if offset in parts and parts[offset] != item:
                raise PlanError("Conflicting delivered template fragments.")
            parts[offset] = item
        for record_id, parts in fragments.items():
            expected_offset, ended, digest = 0, False, hashlib.sha256()
            for offset, (text, final) in sorted(parts.items()):
                if ended or offset != expected_offset:
                    break
                digest.update(text.encode("utf-8"))
                expected_offset += len(text)
                ended = final
            else:
                if ended and digest.hexdigest() == record_id:
                    available.add(self._records[record_id])
        return available

    def resolve_inventory(self, proposal, available):
        """Expand only known inventory citation fields, leaving legacy refs intact."""
        result = copy.deepcopy(proposal)

        def references(value, path):
            if not isinstance(value, list):
                raise PlanError(f"{path} must list original template citations.")
            resolved = []
            for index, ref in enumerate(value):
                location = f"{path}[{index}]"
                if not isinstance(ref, dict):
                    raise PlanError(f"{location} must identify one original template reference.")
                if "ref_id" not in ref:
                    # Preserve the original exact citation API, including its
                    # optional-text and ambiguous-location validation behavior.
                    resolved.append(ref)
                    continue
                if set(ref) != {"ref_id"}:
                    raise PlanError(f"{location}: ref_id cannot be combined with text or another location.")
                ident = ref["ref_id"]
                if not isinstance(ident, str) or re.fullmatch(REFERENCE_ID_PATTERN, ident) is None:
                    raise PlanError(f"{location}: invalid template reference ID.")
                if ident not in self._references:
                    raise PlanError(f"{location}: reference ID is not from this exact template snapshot.")
                if ident not in available:
                    raise PlanError(f"{location}: read the complete original template record before citing its ID.")
                resolved.append(copy.deepcopy(self._references[ident]))
            return resolved

        def scope(value, path):
            if not isinstance(value, dict):
                raise PlanError(f"{path} must be an object.")
            metadata = value.get("metadata", {})
            if not isinstance(metadata, dict):
                raise PlanError(f"{path}.metadata must be an object.")
            for key in ("requirement_refs", "period_refs"):
                if key in metadata:
                    metadata[key] = references(metadata[key], f"{path}.metadata.{key}")
            if "companies" in value:
                if not isinstance(value["companies"], list):
                    raise PlanError(f"{path}.companies must list scope declarations.")
                for index, company in enumerate(value["companies"]):
                    scope(company, f"{path}.companies[{index}]")

        for index, requirement in enumerate(result["requirements"]):
            path = f"requirements[{index}]"
            requirement["refs"] = references(requirement["refs"], path + ".refs")
            for column_index, column in enumerate(requirement.get("output_columns", [])):
                column["refs"] = references(column["refs"], f"{path}.output_columns[{column_index}].refs")
        scope(result["scope"], "scope")
        return result
