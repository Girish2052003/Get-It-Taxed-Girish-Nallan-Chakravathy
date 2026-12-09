"""Bind declared fields to captured section headings and retain their locations.

Fresh inferred headings remain candidate records. A section candidate can supply
context only after the task's physical detail-key rule excludes it. Legacy
captured section rows remain distinguishable in receipts. Names and delimiters
come from the current mapping; no business labels or positions are assumed.
"""

from bisect import bisect_left

from openpyxl.utils.cell import get_column_letter

from .contracts import named, require
from .relation_schema import RelationError, demand
from .sources import iter_structural_records


def validate_context_fields(bindings):
    require(isinstance(bindings, dict) and bool(bindings), "Context fields must be a nonempty named mapping")
    for name, location in bindings.items():
        require(named(name) and isinstance(location, dict), "Invalid source context field")
        require(set(location) <= {"kind", "column", "prefix", "suffix", "after", "before"}
                and location.get("kind") == "section", "Only a declared section-cell context locator is supported")
        require(type(location.get("column")) is int and 1 <= location["column"] <= 16384,
                "A context column must be a positive physical spreadsheet column")
        for key in ("prefix", "suffix", "after", "before"):
            if key in location:
                value = location[key]
                require(isinstance(value, str) and 0 < len(value) <= 32767 and "\0" not in value,
                        "Context delimiters must be nonempty literal cell text")


def _extract(raw, locator):
    demand(isinstance(raw, str) and raw.strip(), "missing", "The declared source section cell has no text")
    text = raw.strip()
    for key in ("prefix", "suffix"):
        if key in locator:
            value = locator[key]
            matches = text.startswith(value) if key == "prefix" else text.endswith(value)
            demand(matches, "contradictory", "The section delimiter differs from its actual source text")
            text = (text[len(value):] if key == "prefix" else text[:-len(value)]).strip()
    for key in ("after", "before"):
        if key in locator:
            value = locator[key]
            demand(text.count(value) == 1, "ambiguous", "The section delimiter must identify exactly one text boundary")
            position = text.index(value)
            text = (text[position + len(value):] if key == "after" else text[:position]).strip()
    demand(bool(text), "missing", "The section binding yields no current source value")
    return text


def _reconstruct(raw, locator):
    """Independent boundary reconstruction for the verification pass."""
    demand(isinstance(raw, str) and raw.strip(), "missing", "The declared source section cell has no text")
    value = raw.strip()
    prefix, suffix = locator.get("prefix"), locator.get("suffix")
    if prefix is not None:
        head, separator, tail = value.partition(prefix)
        demand(separator == prefix and head == "", "contradictory", "The section delimiter differs from its actual source text")
        value = tail.strip()
    if suffix is not None:
        head, separator, tail = value.rpartition(suffix)
        demand(separator == suffix and tail == "", "contradictory", "The section delimiter differs from its actual source text")
        value = head.strip()
    for name in ("after", "before"):
        if name in locator:
            parts = value.split(locator[name])
            demand(len(parts) == 2, "ambiguous", "The section delimiter must identify exactly one text boundary")
            value = parts[1 if name == "after" else 0].strip()
    demand(bool(value), "missing", "The section binding yields no current source value")
    return value


class SectionContext:
    def __init__(self, table, bindings, *, mapping=None, detail_key=None, header=None, verify=False):
        validate_context_fields(bindings)
        self.table, self.bindings = table, bindings
        mapping = mapping if mapping is not None else {name: name for name in table["columns"]}
        demand(set(mapping.values()) <= set(table["columns"]), "missing", "A physical source mapping is unavailable")
        demand(set((detail_key or {}).get("fields", [])) <= set(mapping), "missing",
               "Detail key identifiers must use physical source fields, never section context")
        # Reproduce the decision from captured physical values. The API accepts
        # a grounded rule, never a caller's asserted list of excluded headings.
        from .relations import _mapped_source_records, _detail_records, _reconstruct_detail
        from .source_headers import interpret_header

        self.mapped_records = _mapped_source_records(table, mapping)
        interpreted, self.header_decisions = interpret_header(table, self.mapped_records, header, verify=verify)
        classify = _reconstruct_detail if verify else _detail_records
        self.detail_records, self.detail_exclusions = classify(interpreted, detail_key)
        accepted_details = {record["row"] for record in self.detail_records}
        exclusions = {record["row"]: record for record in self.detail_exclusions}
        candidates = {record["row"]: record for record in self.mapped_records
                      if record["evidence"].get("section_candidate") is True}
        self.sections, self.used, self.records, self.section_sources = {}, {}, {}, {}
        legacy_sections = []
        isolated_text_boundaries = set()
        for record in iter_structural_records({"tables": [table]}, table["id"]):
            row = record["row"]
            role = record["evidence"].get("row_role")
            if row in exclusions:
                populated = [value for value in record["values"].values() if value not in (None, "")]
                if (len(populated) == 1 and isinstance(populated[0], str) and populated[0].strip()
                        and not record["evidence"].get("unavailable_fields")):
                    # The classifier's label category does not establish that
                    # an isolated text row cannot begin a different section.
                    isolated_text_boundaries.add(row)
            if role == "section":
                legacy_sections.append(row)
                basis = {"row": row, "basis": "legacy_index_section"}
            elif (role == "ambiguous_section" and record["evidence"].get("section_candidate") is True
                  and row in exclusions):
                exclusion, candidate = exclusions[row], candidates.get(row)
                demand(candidate is not None and exclusion["role"] == role
                       and candidate["evidence"]["row_role"] == role
                       and exclusion["reason"] == record["evidence"].get("role_reason")
                       and exclusion["key"] == {name: record["values"].get(mapping[name])
                                                for name in detail_key["fields"]},
                       "input_integrity", "Section candidate differs from its captured physical-key decision")
                basis = {"row": row, "basis": "detail_key_exclusion", "key": exclusion["key"],
                         "requirement": detail_key["requirement"]}
            else:
                continue
            demand(type(row) is int and row > 0 and row not in self.sections,
                   "input_integrity", "Source sections have invalid or duplicate row identities")
            self.sections[row] = record
            self.section_sources[row] = basis
        expected = table.get("metadata", {}).get("structural_counts", {}).get("section", 0)
        demand(len(legacy_sections) == expected, "input_integrity", "Source sections differ from the captured structural count")
        self.legacy_section_rows = sorted(legacy_sections)
        self.section_rows = sorted(self.sections)
        declared_headings = {item["row"] for item in self.header_decisions if item["mode"] == "header"}
        # A potentially new heading cannot silently inherit the preceding
        # account merely because its row was excluded from the detail table.
        self.uncertain = [{"row": record["row"], "role": record["evidence"]["row_role"]}
                          for record in self.mapped_records
                          if (record["evidence"].get("row_role") in {"ambiguous_section", "ambiguous_header"}
                              or record["row"] in isolated_text_boundaries)
                          and record["row"] not in self.sections and record["row"] not in accepted_details
                          and record["row"] not in declared_headings]
        self.uncertain.sort(key=lambda item: item["row"])
        self.uncertain_rows = [item["row"] for item in self.uncertain]
        positions = table.get("metadata", {}).get("column_positions", {})
        self.columns = {}
        for field in table["columns"]:
            position = positions.get(field)
            if type(position) is int:
                demand(position not in self.columns, "input_integrity", "Source context column coordinates are ambiguous")
                self.columns[position] = field

    def resolve(self, record, *, verify=False):
        row = record["row"]
        legacy_position = bisect_left(self.legacy_section_rows, row)
        legacy = self.legacy_section_rows[legacy_position-1] if legacy_position else None
        demand(record["evidence"].get("section_row") == legacy,
               "input_integrity", "A detail record's captured context differs from its legacy source section")
        position = bisect_left(self.section_rows, row)
        section = self.section_rows[position-1] if position else None
        self.records[row] = {"row": row, "section_row": section}
        values, unavailable = {}, {}
        for name, locator in self.bindings.items():
            column = locator["column"]
            cell = f"{get_column_letter(column)}{section}" if section is not None else None
            proof = {"field": name, "row": section, "column": column, "cell": cell}
            try:
                demand(section is not None, "missing", "This detail record has no preceding source section")
                boundary = bisect_left(self.uncertain_rows, row)
                unresolved = self.uncertain_rows[boundary-1] if boundary else None
                if unresolved is not None and unresolved > section:
                    proof["unresolved_boundary_row"] = unresolved
                    raise RelationError("ambiguous", "An unresolved source heading interrupts the preceding section context")
                field = self.columns.get(column)
                demand(field is not None, "missing", "The source section column is unavailable")
                source = self.sections[section]
                issue = source["evidence"].get("unavailable_fields", {}).get(field)
                demand(not issue, issue.get("category", "processing_failure") if issue else "processing_failure",
                       "The source section cell could not be extracted as a current literal value")
                raw = source["values"].get(field)
                proof["source_text"] = raw
                value = (_reconstruct if verify else _extract)(raw, locator)
                values[name] = value
                proof["value"] = value
            except RelationError as exc:
                values[name] = None
                unavailable[name] = {"category": exc.category, "cell": cell or f"section above row {row}",
                                     "detail": str(exc)}
                proof["unavailable"] = unavailable[name]
            # A later uncertain heading invalidates only later detail records.
            # Retain earlier successful section proofs with their own exact
            # applicability instead of overwriting them with the blocked state.
            key = (section, name, proof.get("unresolved_boundary_row"), row if section is None else None)
            existing = self.used.get(key)
            if existing is None:
                self.used[key] = {**proof, "detail_rows": [row]}
            elif row not in existing["detail_rows"]:
                existing["detail_rows"].append(row)
        return values, unavailable

    def receipt(self):
        return {"bindings": self.bindings,
                "section_sources": [self.section_sources[row] for row in sorted(self.section_sources)],
                "sections": sorted(({**proof, "detail_rows": sorted(proof["detail_rows"])}
                                    for proof in self.used.values()),
                                   key=lambda value: (value["row"] or 0, value["field"],
                                                      value.get("unresolved_boundary_row", 0), value["detail_rows"])),
                "records": [self.records[key] for key in sorted(self.records)],
                "unresolved_boundaries": self.uncertain}
