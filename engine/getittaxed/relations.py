"""Reconciled source unions and keyed joins. The checker uses a separate pair enumerator."""

import hashlib
import itertools
import json
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from operator import itemgetter

from . import execution as ev
from .calendar_math import iso_day
from .catalog_proof import catalog_commitment, verify_catalog
from .contracts import canonical
from .relation_schema import (
    compile_query,
    demand,
    excluded_members,
    leaves,
    query_scope_bindings,
    query_scope_inputs,
    relation_specs,
    schema_family_id,
    source_labels,
    validate_query_schema,
)
from .source_scope import (
    contains_identity,
    metadata_period_matches,
    metadata_scope,
    normalized,
    remaining_scope,
    require_interval_coverage,
)
from .sources import encoded, iter_records
from .source_store import read_catalog
from .workbooks import digest_file

__all__ = [
    "catalog_commitment",
    "check_exclusions",
    "compile_query",
    "metadata_period_matches",
    "query_scope_bindings",
    "query_scope_inputs",
    "schema_family_id",
    "select_relation",
    "validate_query_schema",
    "verify_catalog",
    "verify_table",
]


def check_exclusions(op, context, root, *, verify=False, requirement_refs=()):
    excluded = op.get("population_exclusions", [])
    if not excluded:
        return []
    tables = context["inventory"]["tables"]
    mapped = {n.table["id"]: n.table for n in leaves(root)}
    cells = ev._template_cells(context)
    policy = ev.load_cell_input_policy(context)
    checked, receipt = {}, []
    files = {f["path"]: f for f in context["inventory"]["files"]}
    for rule in excluded:
        reviewed = rule.get("reason") == "different_dataset"
        ref = rule["requirement"] if reviewed else rule
        location = ref.get("instruction_id") or ref["cell"].upper()
        cell = cells.get((ref["sheet"], location), {})
        is_instruction = ref["text"] in cell.get("instruction_texts", [])
        demand(
            is_instruction
            or (
                cell.get("value") == ref["text"]
                and not cell.get("formula")
                and ev.static_input_allowed(ref["sheet"], location, policy)
            ),
            "ungrounded_requirement",
            "Source exclusion citation differs from the original static template instruction",
        )
        for table in excluded_members(rule, tables):
            if verify:
                verify_table(table, files, checked)
            if reviewed:
                demand(
                    any(
                        all(r.get(k) == ref.get(k) for k in ("sheet", "cell", "instruction_id", "text"))
                        for r in requirement_refs
                    ),
                    "ungrounded_requirement",
                    "Exclusion cites a different task requirement",
                )
                positive, negative = rule["selected"], rule["candidate"]
                source = mapped.get(positive.get("table_id"))
                kind = positive["kind"]
                demand(
                    source
                    and kind == negative["kind"]
                    and positive["value"] in source_labels(source, kind)
                    and negative["value"] in source_labels(table, kind),
                    "ungrounded_requirement",
                    "Claimed dataset labels differ from the actual source metadata",
                )
                # Distinct filenames or row data alone cannot remove comparable partitions.
                included = {normalized(x) for x in source_labels(source, kind) if x}
                omitted = {normalized(x) for x in source_labels(table, kind) if x}
                term = positive.get("term", positive["value"])
                demand(
                    normalized(positive["value"]) not in omitted
                    and normalized(negative["value"]) not in included
                    and contains_identity(positive["value"], term)
                    and not any(contains_identity(label, term) for label in omitted)
                    and contains_identity(ref["text"], term)
                    and not contains_identity(ref["text"], negative["value"]),
                    "ambiguous",
                    "Source citations do not distinguish the required population from this candidate",
                )
            else:
                locator = {k: table[k] for k in ("path", "sheet", "table_no")}
                demand(
                    ref["text"] == "Exclude source " + canonical(locator),
                    "ungrounded_requirement",
                    "Excluding a compatible source requires its exact source directive in the template",
                )
            receipt.append(
                {
                    "table_id": table["id"],
                    "sha256": table["sha256"],
                    "index_sha256": table["index_sha256"],
                    "rule": rule,
                }
            )
    demand(
        len({r["table_id"] for r in receipt}) == len(receipt), "ambiguous", "Population exclusions overlap"
    )
    return receipt


def verify_table(table, files, checked):
    source = files.get(table["path"])
    demand(
        source and table["sha256"] == source.get("sha256") and table["id"] in source.get("table_ids", []),
        "input_integrity",
        "Indexed table does not belong to its recorded snapshot",
    )
    for path, digest in [
        (source["snapshot_path"], source["sha256"]),
        (table["data_path"], table["index_sha256"]),
    ]:
        if path not in checked:
            checked[path] = digest_file(path)
        demand(checked[path] == digest, "input_integrity", "A source snapshot or index hash changed")

    ident = hashlib.sha256(encoded([table["path"], table["sha256"], table["table_no"]]).encode()).hexdigest()
    demand(
        ident == table["id"],
        "input_integrity",
        "Source table identity differs from its path, hash or ordinal",
    )
    key = (table["data_path"], table.get("index_backend"), table.get("index_member"), table["table_no"])
    if key not in checked:
        records = [details for ordinal, details in read_catalog(table) if ordinal == table["table_no"]]
        demand(len(records) == 1, "input_integrity", "Index catalog lacks the expected table descriptor")
        checked[key] = records[0]
    demand(
        all(table.get(k) == value for k, value in checked[key].items()),
        "input_integrity",
        "Source table metadata differs from its immutable index catalog",
    )


def _typed(value, kind):
    if kind == "decimal":
        text = ev.decimal_string(ev.number(value))
        return text.rstrip("0").rstrip(".") if "." in text else text
    if kind == "date":
        return ev.date_value(value).isoformat()
    if kind == "text":
        return str(value)
    return value


def _key(row, specs, side):
    values = []
    for spec in specs:
        value = ev.require_value(row, spec[side])
        mode = spec["type"]
        # Explicit wire types prevent an identifier "001" from becoming 1, or
        # an exact Boolean matching an integer simply by Python equality.
        if mode == "exact":
            values.append(canonical(value))
        else:
            values.append(ev.coerce(value, mode))
    return tuple(values)


def _assert_multiplicity(keys, cardinality, side):
    unique = cardinality.startswith("one_to") if side == "left" else cardinality.endswith("to_one")
    demand(
        not unique or len(set(keys)) == len(keys),
        "contradictory",
        f"Join {cardinality} is contradicted by duplicate {side} keys",
    )


def join_pairs(left, right, spec, limit):
    left_keys = [_key(row, spec["on"], "left") for row in left]
    right_keys = [_key(row, spec["on"], "right") for row in right]
    _assert_multiplicity(left_keys, spec["cardinality"], "left")
    _assert_multiplicity(right_keys, spec["cardinality"], "right")
    index = defaultdict(list)
    for position, key in enumerate(right_keys):
        index[key].append(position)
    pair_count = sum(len(index.get(key, ())) for key in left_keys)
    demand(
        pair_count <= limit,
        "resource_limit",
        f"Join produces {pair_count} matched pairs, exceeding limit {limit}",
    )
    pairs = [(i, j) for i, key in enumerate(left_keys) for j in index.get(key, ())]
    return pairs


def reconstruct_pairs(left, right, spec, limit):
    """Sort indexed keys, check adjacent duplicates, binary-search each equal range."""
    keys = [
        [_key(row, spec["on"], side) for row in records]
        for side, records in (("left", left), ("right", right))
    ]
    unique = {
        "one_to_one": (True, True),
        "many_to_one": (False, True),
        "one_to_many": (True, False),
        "many_to_many": (False, False),
    }[spec["cardinality"]]
    for values, expected_unique in zip(keys, unique):
        if expected_unique:
            ordered = sorted(values)
            demand(
                all(a != b for a, b in itertools.pairwise(ordered)),
                "contradictory",
                "Verifier found a repeated unique join key",
            )
    right_index = sorted(enumerate(keys[1]), key=itemgetter(1))
    sorted_keys = [key for _, key in right_index]
    pairs = []
    for i, key in enumerate(keys[0]):
        lo, hi = bisect_left(sorted_keys, key), bisect_right(sorted_keys, key)
        demand(
            len(pairs) + hi - lo <= limit, "resource_limit", "Verified join exceeds the matched-pair limit"
        )
        pairs.extend((i, right_index[pos][0]) for pos in range(lo, hi))
    return pairs


def _effective_pairs(left, right, spec, limit, verify):
    """Search dated schedules per key and cross-check by an ordered sweep."""
    window = spec["as_of"]

    def day(row, field):
        value = ev.require_value(row, window[field])
        try:
            return iso_day(value).toordinal()
        except ValueError as exc:
            raise ev.EvidenceError("ambiguous", "Effective dates must be complete ISO calendar days") from exc

    schedules = defaultdict(list)
    for j, row in enumerate(right):
        key = _key(row, spec["on"], "right")
        # Half-open ordinals include the final day even at 9999-12-31.
        start, stop = day(row, "start"), day(row, "end") + int(window["inclusive"])
        demand(start < stop, "contradictory", "A master validity interval is reversed or empty")
        schedules[key].append((start, stop, j))
    for intervals in schedules.values():
        intervals.sort()
        demand(all(a[1] <= b[0] for a, b in itertools.pairwise(intervals)),
               "contradictory", "Overlapping validity intervals contradict the declared many-to-one relationship")

    pairs = []
    if verify:
        events = defaultdict(list)
        for i, row in enumerate(left):
            events[_key(row, spec["on"], "left")].append((day(row, "event"), i))
        for key, positions in events.items():
            schedule = iter(schedules.get(key, ()))
            entry = next(schedule, None)
            for when, i in sorted(positions):
                while entry and entry[1] <= when:
                    entry = next(schedule, None)
                if entry and entry[0] <= when:
                    pairs.append((i, entry[2]))
        pairs.sort()
    else:
        starts = {key: [entry[0] for entry in intervals] for key, intervals in schedules.items()}
        for i, row in enumerate(left):
            key, when = _key(row, spec["on"], "left"), day(row, "event")
            position = bisect_right(starts.get(key, ()), when) - 1
            if position >= 0:
                _, stop, j = schedules[key][position]
                if when < stop:
                    pairs.append((i, j))
    demand(len(pairs) <= limit, "resource_limit", "Effective join exceeds the matched-pair limit")
    return pairs


def _check_effective_dates(root, context, requirement_refs):
    requested = [ref for ref in requirement_refs if re.search(r"\bas of\s+\[[^\]]+\]\s+valid from\b", ref["text"], re.I)]
    joins = [spec for spec in relation_specs(root.spec) if "as_of" in spec]
    if not joins and not requested:
        return
    demand(len(joins) == 1 and requested, "ungrounded_requirement",
           "A validity interval needs its own explicit current join requirement")
    join, = joins
    window = join["as_of"]
    def label(name):
        return r'(?:\[|")?' + re.escape(name) + r'(?:\]|")?'

    keys = [label(pair["left"]) + r"\s*=\s*" + label(pair["right"].removeprefix("join1.")) for pair in join["on"]]
    clause = ((r"(?:inner\s+)?" if join["how"] == "inner" else r"left\s+")
              + r"join\s+" + label(window["source"]) + r"\s+on\s+" + r"\s*(?:\band\b|,)\s*".join(keys)
              + r"\s+(?:as|using)\s+" + join["on"][0]["type"] + r"(?:\s+keys?)?\s+(?:cardinality\s+)?many to one"
              + r"\s+as of\s+\[" + re.escape(window["event"]) + r"\]\s+valid from\s+\[" + re.escape(window["start"])
              + r"\]\s+" + ("through" if window["inclusive"] else "until") + r"\s+\[" + re.escape(window["end"]) + r"\]")
    cells = ev._template_cells(context)
    policy = ev.load_cell_input_policy(context)
    for ref in requested:
        loc = ref.get("instruction_id") or ref["cell"].upper()
        cell = cells.get((ref["sheet"], loc), {})
        demand(all(key["type"] == join["on"][0]["type"] for key in join["on"])
               and re.search(r"(?:^|[;\n])\s*(?:[-•]\s+|\d+[.)]\s+)?" + clause, ref["text"], re.I)
               and (ref["text"] in cell.get("instruction_texts", []) or
                    str(cell.get("value")) == ref["text"] and not cell.get("formula")
                    and ev.static_input_allowed(ref["sheet"], loc, policy)),
               "ungrounded_requirement", "The dated join differs from its original cited instruction")


@dataclass
class Population:
    rows: list
    observed: bool
    periods: list | None = None


def _check_detail_rules(root, context, requirement_refs):
    from .source_headers import check_header_grounding

    _check_effective_dates(root, context, requirement_refs)
    for leaf in leaves(root):
        if leaf.validity:
            demand(any(normalized(value) == normalized(leaf.validity["source"])
                       for kind in ("sheet", "native_name", "header", "preamble")
                       for value in source_labels(leaf.table, kind)), "ungrounded_requirement",
                   "The declared validity source differs from the current population")
        if "header" in leaf.spec:
            check_header_grounding(leaf.spec["header"], context, requirement_refs)
        if "date_basis" in leaf.spec:
            basis = leaf.spec["date_basis"]
            ref = basis["requirement"]
            loc = ref.get("instruction_id") or ref["cell"].upper()
            cell = ev._template_cells(context).get((ref["sheet"], loc), {})
            policy = ev.load_cell_input_policy(context)
            demand(ref in requirement_refs and (ref["text"] in cell.get("instruction_texts", []) or
                   str(cell.get("value")) == ref["text"] and not cell.get("formula")
                   and ev.static_input_allowed(ref["sheet"], loc, policy)), "ungrounded_requirement",
                   "Snapshot date basis differs from the original cited requirement")
            source = basis.get("source")
            named_source = r"\s+for\s+" + re.escape(source) if source else ""
            mode = r"snapshot\s+start" if basis["mode"] == "snapshot_start" else r"snapshot(?:\s+end)?(?!\s+start\b)"
            directive = r"(?:^|[;\n])\s*(?:date basis" + named_source + r"\s*:?\s*" + mode + r"\b)"
            natural = r"(?:^|[;\n])\s*as (?:of|at) (?:the )?(?:sample|period|audit) " + ("start" if basis["mode"] == "snapshot_start" else "end") + r"\b"
            demand(bool(re.search(directive, ref["text"], re.I) or not source and re.search(natural, ref["text"], re.I)),
                   "ungrounded_requirement", "The original instruction does not establish this exact snapshot boundary")
            if source:
                demand(any(normalized(value) == normalized(source) for kind in ("sheet", "native_name", "header", "preamble")
                           for value in source_labels(leaf.table, kind)), "ungrounded_requirement",
                       "The snapshot date basis names a different current source population")
    rules = [n.spec["detail_key"] for n in leaves(root) if "detail_key" in n.spec]
    if not rules:
        return
    cells = ev._template_cells(context)
    policy = ev.load_cell_input_policy(context)
    for rule in rules:
        ref = rule["requirement"]
        loc = ref.get("instruction_id") or ref["cell"].upper()
        cell = cells.get((ref["sheet"], loc), {})
        demand(
            ref in requirement_refs
            and (
                ref["text"] in cell.get("instruction_texts", [])
                or (
                    str(cell.get("value")) == ref["text"]
                    and not cell.get("formula")
                    and ev.static_input_allowed(ref["sheet"], loc, policy)
                )
            ),
            "ungrounded_requirement",
            "Detail identifier citation differs from the original requirement",
        )
        demand(
            all(contains_identity(ref["text"], field) for field in rule["fields"]),
            "ungrounded_requirement",
            "Required detail identifier names must occur in their cited instruction",
        )


def _detail_records(mapped, rule):
    body, excluded = [], []
    for row in mapped:
        role = row["evidence"].get("row_role", "detail")
        if not rule:
            demand(
                not role.startswith("ambiguous_"),
                "ambiguous",
                "Source contains unresolved detail or summary rows",
            )
            body.append(row)
            continue
        keys = rule["fields"]
        for field in keys:
            if field in row["evidence"]["unavailable_fields"]:
                ev.require_value(row, field)
        values = {k: row["values"][k] for k in keys}
        if role.startswith("ambiguous_"):
            if role in rule.get("include_roles", []) and all(v not in ("", None) for v in values.values()):
                body.append(row)
                continue
            demand(
                role in rule["exclude_roles"] and all(v in ("", None) for v in values.values()),
                "ambiguous",
                "Uncertain row is not authorized by its explicit include/exclude roles and complete detail identifier",
            )
            excluded.append(
                {"row": row["row"], "role": role, "reason": row["evidence"]["role_reason"], "key": values}
            )
        else:
            for field in keys:
                ev.require_value(row, field)
            body.append(row)
    demand(not excluded or body, "ambiguous", "No observed detail record supports the declared identifier")
    return body, excluded


def _reconstruct_detail(mapped, rule):
    uncertain = {row["row"]: row for row in mapped if row["evidence"]["row_role"].startswith("ambiguous_")}
    if not rule:
        demand(not uncertain, "ambiguous", "Verification found an unresolved structural row")
        return mapped, []
    genuine = [row for row in mapped if row["row"] not in uncertain]
    for row in genuine:
        for field in rule["fields"]:
            ev.require_value(row, field)
    removed = []
    for index, row in uncertain.items():
        evidence = row["evidence"]
        for field in rule["fields"]:
            if field in evidence["unavailable_fields"]:
                ev.require_value(row, field)
        present = [field for field in rule["fields"] if row["values"][field] not in ("", None)]
        if len(present) == len(rule["fields"]) and evidence["row_role"] in rule.get("include_roles", []):
            genuine.append(row)
            continue
        demand(not present, "ambiguous", "Structural-row verifier could not prove an absent detail identifier")
        demand(evidence["row_role"] in rule["exclude_roles"], "ambiguous", "Unexpected structural exclusion")
        removed.append(
            {
                "row": index,
                "role": evidence["row_role"],
                "reason": evidence["role_reason"],
                "key": {field: row["values"][field] for field in rule["fields"]},
            }
        )
    demand(not removed or genuine, "ambiguous", "Unknown detail key population")
    selected = {row["row"] for row in genuine}
    # Keep physical order, including explicitly admitted ambiguous records.
    return [row for row in mapped if row["row"] in selected], removed


def _mapped_source_records(table, mapping, *, physical_identity=False):
    """Map captured physical cells before any inferred context can affect a key."""
    from .source_headers import candidate_cells

    mapped = []
    currency_fields = ev.currency_columns(table["columns"])
    for record in iter_records({"tables": [table]}, table["id"]):
        missing = record["evidence"].get("unavailable_fields", {})
        ref = [[table["id"], record["row"]]]
        mapped.append(
            {
                "row": record["row"],
                "refs": ref,
                "currency_basis": ev.observed_currencies(record, currency_fields),
                "values": {k: record["values"].get(v) for k, v in mapping.items()},
                "evidence": {
                    **({"physical_identity": hashlib.sha256(canonical(record["values"]).encode()).hexdigest()}
                       if physical_identity else {}),
                    "row_role": record["evidence"].get("row_role", "detail"),
                    "role_reason": record["evidence"].get("role_reason"),
                    "unavailable_fields": {k: missing[v] for k, v in mapping.items() if v in missing},
                    **{key: record["evidence"][key] for key in ("section_row", "section_candidate")
                       if key in record["evidence"]},
                    **candidate_cells(table, record),
                },
            }
        )
    demand(
        len(mapped) == table["row_count"] and len({r["row"] for r in mapped}) == len(mapped),
        "input_integrity",
        "Actual source population differs from its indexed count or contains duplicate row identities",
    )
    return mapped


def _source_population(table, mapping, detail_key=None, context_fields=None, *, header=None, verify=False):
    """Use the same explicit physical population contract for execution and scopes.

    Callers establish requirement grounding first. The verifier still uses the
    separate detail reconstruction and section-text reconstruction paths.
    """
    section_context = None
    if context_fields:
        from .source_context import SectionContext

        section_context = SectionContext(table, context_fields, mapping=mapping,
                                         detail_key=detail_key, header=header, verify=verify)
        mapped = section_context.mapped_records
        heading = section_context.header_decisions
        body, structural = section_context.detail_records, section_context.detail_exclusions
        for record in body:
            contextual, unavailable = section_context.resolve(record, verify=verify)
            record["values"].update(contextual)
            record["evidence"]["unavailable_fields"].update(unavailable)
    else:
        from .source_headers import interpret_header

        mapped = _mapped_source_records(table, mapping)
        interpreted, heading = interpret_header(table, mapped, header, verify=verify)
        classify = _reconstruct_detail if verify else _detail_records
        body, structural = classify(interpreted, detail_key)
    return mapped, body, structural, section_context, heading


def duplicate_mode(value):
    return {"remove exact repeats": "remove", "remove exact duplicates": "remove",
            "keep all": "keep", "keep all rows": "keep", "count all rows": "keep",
            "review": "review", "review duplicates": "review"}.get(normalized(value))


def _source_policy(context):
    """Reconstruct any global repeat policy from original, adjacent static cells."""
    from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

    meta = context.get("scope", {}).get("metadata", {})
    mode, refs = meta.get("source_row_policy"), meta.get("requirement_refs", [])
    controls = []
    for ref in refs:
        key, sep, value = ref["text"].partition(":")
        if normalized(key) not in {"repeated source rows", "source duplicate policy", "duplicate source rows"}:
            continue
        controls.append(ref)
        if not sep:
            demand(ref.get("cell"), "ungrounded_requirement", "Missing adjacent duplicate policy")
            row, col = coordinate_to_tuple(ref["cell"])
            address = f"{get_column_letter(col + 1)}{row}"
            values = [v for v in refs if v["sheet"] == ref["sheet"] and v.get("cell") == address]
            demand(len(values) == 1, "ungrounded_requirement", "Cite the adjacent duplicate policy")
            controls.extend(values)
            value = values[0]["text"]
        demand(mode and duplicate_mode(value) == mode, "ungrounded_requirement",
               "Duplicate policy differs from its original cited declaration")
    if not mode:
        return None
    demand(controls, "ungrounded_requirement", "Duplicate policy must cite its original declaration")
    cells = ev._template_cells(context)
    policy = ev.load_cell_input_policy(context)
    for ref in controls:
        loc = ref.get("instruction_id") or ref["cell"].upper()
        cell = cells.get((ref["sheet"], loc), {})
        demand(ref["text"] in cell.get("instruction_texts", []) or
               str(cell.get("value")) == ref["text"] and not cell.get("formula")
               and ev.static_input_allowed(ref["sheet"], loc, policy),
               "ungrounded_requirement", "Source duplicate policy is not a current static declaration")
    return mode


def _physical_repeats(kept, table, dims, mode, seen, verify):
    """Compare every captured physical field before projection, grouping or joins."""
    current = {row["row"]: row for row in kept}
    keyed = []
    for record in iter_records({"tables": [table]}, table["id"]):
        row = current.get(record["row"])
        if row is None:
            continue
        demand(not record["evidence"].get("unavailable_fields") and not row["evidence"].get("unavailable_fields"),
               "ambiguous", "An unavailable physical field prevents proving exact row equality")
        # Include metadata and inherited section values. Do not equate transactions
        # from different named scopes because only their projected amounts match.
        key = canonical([record["values"], dims, row["values"], row.get("units", {})])
        keyed.append((key, row["refs"][0]))
    demand(len(keyed) == len(kept), "input_integrity", "Missing physical row during duplicate reconciliation")
    repeats = {}
    if verify:
        for key, group in itertools.groupby(sorted(keyed, key=itemgetter(0)), key=itemgetter(0)):
            positions = [position for _, position in group]
            if key not in seen:
                seen[key] = positions.pop(0)
            for position in positions:
                repeats[position[1]] = seen[key]
    else:
        for key, position in keyed:
            if key in seen:
                repeats[position[1]] = seen[key]
            else:
                seen[key] = position
    demand(not repeats or mode != "review", "ambiguous", "Exact source rows repeat and the current policy requires review")
    decisions = [{"row": r["row"], "first": repeats[r["row"]], "action": mode, "reason": "exact_source_row"}
                 for r in kept if r["row"] in repeats]
    if mode == "remove":
        kept = [row for row in kept if row["row"] not in repeats]
    return kept, decisions


def _source(node, op, context, verify, trace, files, checked, seen):
    table = node.table
    if verify:
        verify_table(table, files, checked)
    selector = ev.reconstruct_selection if verify else ev.choose
    source_operation = {
        "scope_fields": node.scope_fields,
        "date_format": node.spec.get("date_format", op.get("date_format")),
    }
    dims, metadata = metadata_scope(table, node.spec.get("scope_evidence", {}))
    source_scope = dict(context.get("scope", {}))
    if node.validity:
        # A tariff starting before the reporting period can remain applicable.
        # Its event must still pass the full transaction scope.
        source_scope.pop("period_start", None)
        source_scope.pop("period_end", None)
    basis = node.spec.get("date_basis")
    snapshot = None
    if basis:
        anchor = "period_start" if basis["mode"] == "snapshot_start" else "period_end"
        boundary = source_scope.get(anchor)
        demand(boundary, "missing", "The requested snapshot boundary is absent from the current reporting period")
        # Snapshot scope is applied before the observed-population decision. A
        # missing closing snapshot can therefore never become an empty sum=0.
        source_scope["period_start"] = source_scope["period_end"] = boundary
        snapshot = {"mode": basis["mode"], "anchor": anchor, "boundary": boundary, "requirement": basis["requirement"]}
        if "date" in dims:
            demand(dims["date"]["start"] == dims["date"]["end"], "ambiguous",
                   "A source interval cannot establish one exact snapshot date")
    active, rejected = remaining_scope(source_scope, dims)
    scoped = ev.predicates(source_operation, active, independent=verify)
    section_context = None
    structural = []
    heading = []
    if rejected:
        mapped = _mapped_source_records(table, node.mapping)
        if node.spec.get("header"):
            from .source_headers import interpret_header

            # A proved table-wide scope exclusion does not make an invalid
            # supplied header declaration true. Check its cells, while keeping
            # every physical row attributed to the actual scope exclusion.
            _, heading = interpret_header(table, mapped, node.spec["header"], verify=verify)
        kept, excluded = [], {"metadata_" + rejected: [r["row"] for r in mapped]}
    elif "observed_comparison" in op:
        from .comparison_reports import records
        from .source_headers import interpret_header
        mapped = _mapped_source_records(table, node.mapping)
        detail, heading = interpret_header(table, mapped, node.spec["header"], verify=verify)
        if op["observed_comparison"] == "order":
            from .order_reports import records as orders
            kept, excluded, receipt = orders(detail, dims["date"], node)
        elif op["observed_comparison"] == "customer_margin":
            from .customer_margins import records as customers
            kept, excluded, receipt = customers(detail, verify, node, files[table["path"]])
        else:
            kept, excluded, receipt = records(detail, op["observed_comparison"], dims["date"])
        excluded["source_header"] = [item["row"] for item in heading]
        trace.setdefault("comparison_sources", []).append({"table_id": table["id"], **receipt})
    elif "sales_return_report" in op:
        from .sales_return_reports import records
        from .source_headers import interpret_header
        mapped = _mapped_source_records(table, node.mapping)
        detail, heading = interpret_header(table, mapped, node.spec["header"], verify=verify)
        kept, excluded, receipt = records(detail, node, op["sales_return_report"])
        excluded["source_header"] = [item["row"] for item in heading]
        trace.setdefault("return_sources", []).append({"table_id": table["id"], **receipt})
    elif "observed_scheme_listing" in op:
        from .scheme_reports import records
        from .source_headers import interpret_header
        mapped = _mapped_source_records(table, node.mapping)
        detail, heading = interpret_header(table, mapped, node.spec["header"], verify=verify)
        kept, excluded, receipt = records(detail, dims["date"], verify)
        excluded["source_header"] = [item["row"] for item in heading]
        trace.setdefault("scheme_reports", []).append({"table_id": table["id"], **receipt})
    elif "invoice_margin" in op:
        from .invoice_reports import invoices
        from .source_headers import interpret_header
        mapped = _mapped_source_records(table, node.mapping, physical_identity=True)
        detail, heading = interpret_header(table, mapped, node.spec["header"], verify=verify)
        kept, excluded, receipt = invoices(detail, op["invoice_margin"], dims, verify,
                                           seen.setdefault(("invoice_identities",), {}), trace.get("source_row_policy"))
        excluded["source_header"] = [item["row"] for item in heading]
        trace.setdefault("invoice_reports", []).append({"table_id": table["id"], **receipt})
    else:
        mapped, body, structural, section_context, heading = _source_population(
            table, node.mapping, node.spec.get("detail_key"), node.spec.get("context_fields"),
            header=node.spec.get("header"), verify=verify)
        kept, excluded = selector(body, scoped, source_operation)
        omitted_headers = [item["row"] for item in heading if item["mode"] == "header"]
        if omitted_headers:
            excluded["source_header"] = omitted_headers
    if structural:
        excluded["detail_key"] = [r["row"] for r in structural]
    row_policy = trace.get("source_row_policy")
    if not row_policy and "observed_comparison" in op:
        row_policy = "review"
    if row_policy and kept:
        kept, decisions = _physical_repeats(kept, table, dims, row_policy, seen, verify)
        if decisions:
            trace.setdefault("source_repeats", []).append({"table_id": table["id"], "decisions": decisions})
            if row_policy == "remove":
                excluded["exact_source_row"] = [item["row"] for item in decisions]
    demand(
        len(kept) + sum(map(len, excluded.values())) == len(mapped),
        "input_integrity",
        "Source selections do not account for every input row",
    )
    info = {k: table[k] for k in ("id", "path", "sheet", "sha256", "index_sha256", "row_count")}
    trace["inputs"].append(
        {
            **info,
            "fields": node.mapping,
            "scope_fields": node.scope_fields,
            "header_row": table["metadata"].get("header_row"),
            "structural_counts": table["metadata"].get("structural_counts", {}),
            "column_positions": table["metadata"].get("column_positions", {}),
            "selected_rows": [r["row"] for r in kept],
            "excluded_rows": excluded,
            "scope_evidence": metadata,
            "metadata_applies": rejected is None,
            "detail_key_exclusions": structural,
            **({"header_decisions": heading} if heading else {}),
            **({"context_evidence": section_context.receipt()} if section_context else {}),
            **({"snapshot_basis": snapshot} if snapshot else {}),
            **({"validity_basis": node.validity} if node.validity else {}),
        }
    )
    observed = not rejected and (bool(kept) or not scoped and not basis)
    interval = dims.get("date")
    periods = None
    if interval and interval["mode"] == "interval" and not basis:
        periods = [(interval["start"], interval["end"])] if observed else []
    return Population(kept, observed, periods)


def _join_row(left, right, left_cols, right_cols, how):
    if how in ("semi", "anti"):
        return {**left}
    values, blank, unavailable, refs, units, converted = {}, [], {}, [], {}, {}
    for row, columns in ((left, left_cols), (right, right_cols)):
        if row is None:
            values.update(dict.fromkeys(columns))
            blank.extend(columns)
        else:
            values.update(row["values"])
            units.update(row.get("units", {}))
            converted.update(row.get("conversion_basis", {}))
            blank.extend(row.get("outer_nulls", []))
            unavailable.update(row["evidence"].get("unavailable_fields", {}))
            refs.extend(row["refs"])
    return {
        "values": values,
        "currency_basis": ev.currency_basis((r for r in (left, right) if r is not None), joined=True),
        "outer_nulls": blank,
        "refs": refs,
        "units": units,
        **({"conversion_basis": converted} if converted else {}),
        "evidence": {"unavailable_fields": unavailable},
    }


def _joined(node, inputs, verify, trace, limit):
    left, right = (p.rows for p in inputs)
    demand(
        all(p.observed for p in inputs),
        "missing",
        "A joined input has no observed records in the active scope",
    )
    spec = node.spec
    how = spec["how"]
    for key in spec["on"]:
        left_units = {row.get("units", {}).get(key["left"]) for row in left}
        right_units = {row.get("units", {}).get(key["right"]) for row in right}
        demand(len(left_units) <= 1 and len(right_units) <= 1
               and (not left_units or not right_units or left_units == right_units),
               "ambiguous", "Join keys have incompatible or partly unknown percentage units")
    if "as_of" in spec:
        pairs = _effective_pairs(left, right, spec, limit, verify)
    else:
        pairs = (reconstruct_pairs if verify else join_pairs)(left, right, spec, limit)
    matched_left = {i for i, _ in pairs}
    matched_right = {j for _, j in pairs}
    unmatched_left = [i for i in range(len(left)) if i not in matched_left]
    unmatched_right = [j for j in range(len(right)) if j not in matched_right]
    trace["joins"].append(
        {
            "how": how,
            "cardinality": spec["cardinality"],
            **({"as_of": spec["as_of"]} if "as_of" in spec else {}),
            "left_rows": [r["refs"] for r in left],
            "right_rows": [r["refs"] for r in right],
            "pairs": [list(pair) for pair in pairs],
            "unmatched_left": unmatched_left,
            "unmatched_right": unmatched_right,
        }
    )
    if how == "right":
        # A right outer join owns the order and complete population of the
        # right input. Preserve left/right provenance and cardinality labels.
        if verify:
            left_matches = defaultdict(list)
            for i, j in pairs:
                left_matches[j].append(i)
            positions = [(i, j) for j in range(len(right)) for i in left_matches.get(j, (None,))]
        else:
            positions = sorted([*pairs, *((None, j) for j in unmatched_right)], key=itemgetter(1))
    elif verify:
        positions = []
        matches = defaultdict(list)
        for i, j in pairs:
            matches[i].append(j)
        for i in range(len(left)):
            hits = matches.get(i, [])
            if how == "anti" and not hits or how == "semi" and hits:
                positions.append((i, None))
            if how in ("inner", "left", "full"):
                positions.extend((i, j) for j in hits)
                if not hits and how != "inner":
                    positions.append((i, None))
        if how == "full":
            positions.extend((None, j) for j in range(len(right)) if j not in matched_right)
    elif how == "semi":
        positions = [(i, None) for i in sorted(matched_left)]
    elif how == "anti":
        positions = [(i, None) for i in unmatched_left]
    else:
        positions = list(pairs)
        if how in ("left", "full"):
            positions.extend((i, None) for i in unmatched_left)
            positions.sort(key=itemgetter(0))
        if how == "full":
            positions.extend((None, j) for j in unmatched_right)
    demand(len(positions) <= limit, "resource_limit", "Joined result exceeds the configured row limit")
    rows = [
        _join_row(
            None if i is None else left[i],
            None if j is None else right[j],
            node.children[0].columns,
            node.children[1].columns,
            how,
        )
        for i, j in positions
    ]
    return Population(rows, True)


def select_relation(op, context, *, verify=False, requirement_refs=()):
    root = compile_query(op, context["inventory"])
    _check_detail_rules(root, context, requirement_refs)
    exclusions = check_exclusions(op, context, root, verify=verify, requirement_refs=requirement_refs)
    trace = {"inputs": [], "joins": [], "population_exclusions": exclusions}
    if policy := _source_policy(context):
        demand(not any(s.get("deduplicate") or s.get("deduplicate_by") for s in (op, *relation_specs(root.spec))),
               "ambiguous", "A global source repeat policy and a separate duplicate key require explicit reconciliation")
        trace["source_row_policy"] = policy
    files = {f["path"]: f for f in context["inventory"]["files"]}
    checked = {}
    limit = context.get("settings", {}).get("relation_max_rows", 1048576)
    demand(type(limit) is int and limit > 0, "unsupported", "Invalid join row budget")

    def visit(node, seen):
        if node.kind == "source":
            return _source(node, op, context, verify, trace, files, checked, seen)
        # Union partitions share the policy. Each input of a join represents a
        # separate population and has its own ledger of previously seen rows.
        inputs = [visit(child, {} if node.kind == "join" else seen) for child in node.children]
        if node.kind == "join":
            for child in inputs:
                require_interval_coverage(child.periods, context.get("scope", {}))
            return _joined(node, inputs, verify, trace, limit)
        if node.kind in ("group", "project"):
            from . import relation_stages

            child = inputs[0]
            if node.kind == "group":
                reduce = relation_stages.reconstruct_groups if verify else relation_stages.group_rows
                rows, receipt = reduce(child.rows, node.spec, context.get("scope", {}), limit)
            else:
                project = relation_stages.reconstruct_projection if verify else relation_stages.project_rows
                rows, receipt = project(child.rows, node.spec, op.get("constants", {}), limit, scope=context.get("scope", {}))
            trace.setdefault("stages", []).append(receipt)
            return Population(rows, child.observed, child.periods)
        combined = []
        for child in inputs:
            for row in child.rows:
                for name, kind in node.spec.get("types", {}).items():
                    demand(not row.get("units", {}).get(name) or kind in {"exact", "decimal"},
                           "unsupported", "A typed percentage cannot be silently cast to text or date")
                    value = row["values"][name]
                    if value not in (None, ""):
                        row["values"][name] = _typed(ev.require_value(row, name), kind)
                combined.append(row)
        periods = None
        known_windows = [p.periods for p in inputs if p.observed and p.periods is not None]
        if known_windows:
            periods = [pair for window in known_windows for pair in window]
        return Population(combined, any(p.observed for p in inputs), periods)

    population = visit(root, {})
    demand(
        population.observed, "missing", "No source records establish the active company, branch and period"
    )
    require_interval_coverage(population.periods, context.get("scope", {}))
    if "sales_return_report" in op:
        from .sales_return_reports import reconcile
        population.rows, trace["return_comparison"] = reconcile(
            population.rows, op["sales_return_report"], trace["return_sources"], verify)
    if "observed_comparison" in op:
        from .comparison_reports import reconcile, variation_operands
        if op["observed_comparison"] == "order":
            from .order_reports import reconcile as reconcile_orders
            demand(len(trace["comparison_sources"]) == 1, "ambiguous", "Order comparisons require one current office")
            population.rows, trace["order_comparison"] = reconcile_orders(population.rows, op["order_loss_bounds"], verify)
        elif op["observed_comparison"] == "customer_margin":
            from .customer_margins import reconcile as reconcile_customers
            demand(len(trace["comparison_sources"]) == 1, "ambiguous", "Compare one office at a time")
            population.rows, trace["customer_comparison"] = reconcile_customers(population.rows, verify)
        else:
            population.rows, trace["price_comparison"] = reconcile(
                population.rows, op["observed_comparison"], trace["comparison_sources"], verify)
            if op["observed_comparison"] == "bill" and any("expression" in col for col in op["columns"]):
                trace["price_comparison"]["variation"] = variation_operands(population.rows, trace["inputs"], files, verify)
    demand(
        set(op.get("constants", {})).isdisjoint(root.columns),
        "ambiguous",
        "Projection constants cannot replace source fields",
    )
    # Keep compound row identities throughout predicate evaluation and duplicate reconciliation.
    for row in population.rows:
        row["row"] = row["refs"]
    selector = ev.reconstruct_selection if verify else ev.choose
    clauses = ev.predicates(op, {}, independent=verify, bound_scope=context.get("scope", {}))
    selected, excluded = selector(population.rows, clauses, op)
    if op.get("observed_scheme_listing"):
        from .scheme_reports import reconcile_quantities
        proof = reconcile_quantities(population.rows, selected, op["filters"][0], verify)
        if op.get("quantity_reconciliation") == 1:
            trace["quantity_reconciliation"] = proof
    return selected, {
        **trace,
        "inventory_sha256": context["inventory"]["sha256"],
        "operation": op,
        "scope": context.get("scope", {}),
        "source_count": sum(i["row_count"] for i in trace["inputs"]),
        "relation_count": len(population.rows),
        "selected_count": len(selected),
        "matching_records": len(selected),
        "selected_rows": [row["row"] for row in selected],
        "excluded_rows": excluded,
    }
