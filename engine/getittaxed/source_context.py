"""Bind declared fields to captured section headings and retain their locations.

Only structural section rows established by extraction can supply this context.
Names and literal delimiters come from the current declarative source mapping;
this module contains no business-specific labels or positional defaults.
"""

from bisect import bisect_left

from openpyxl.utils.cell import get_column_letter

from .contracts import named, require
from .relation_schema import RelationError, demand
from .sources import iter_records, iter_structural_records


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
    def __init__(self, table, bindings):
        validate_context_fields(bindings)
        self.table, self.bindings = table, bindings
        self.sections, self.used, self.records = {}, {}, {}
        for record in iter_structural_records({"tables": [table]}, table["id"]):
            if record["evidence"].get("row_role") != "section":
                continue
            row = record["row"]
            demand(type(row) is int and row > 0 and row not in self.sections,
                   "input_integrity", "Source sections have invalid or duplicate row identities")
            self.sections[row] = record
        expected = table.get("metadata", {}).get("structural_counts", {}).get("section", 0)
        demand(len(self.sections) == expected, "input_integrity", "Source sections differ from the captured structural count")
        self.section_rows = sorted(self.sections)
        # A potentially new heading cannot silently inherit the preceding
        # account merely because its row was excluded from the detail table.
        self.uncertain = [{"row": record["row"], "role": record["evidence"]["row_role"]}
                          for record in iter_records({"tables": [table]}, table["id"])
                          if record["evidence"].get("row_role") in {"ambiguous_section", "ambiguous_header"}]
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
        row, section = record["row"], record["evidence"].get("section_row")
        position = bisect_left(self.section_rows, row)
        nearest = self.section_rows[position-1] if position else None
        demand(section == nearest, "input_integrity", "A detail record's context does not match its preceding source section")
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
                "sections": sorted(({**proof, "detail_rows": sorted(proof["detail_rows"])}
                                    for proof in self.used.values()),
                                   key=lambda value: (value["row"] or 0, value["field"],
                                                      value.get("unresolved_boundary_row", 0), value["detail_rows"])),
                "records": [self.records[key] for key in sorted(self.records)],
                "unresolved_boundaries": self.uncertain}
