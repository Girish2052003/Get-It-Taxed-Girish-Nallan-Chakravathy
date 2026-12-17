"""Quantity exceptions in current promotion-issue exports.

The observed listing and the unresolved accounting total are separate obligations.
The source table title establishes its own contents, never completeness of other
promotion categories mentioned in the narrative.
"""

import re
from collections import defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .invoice_reports import _day, _key, _layout, _scope
from .relation_schema import demand
from .source_scope import normalized

_FIELDS = {
    "date": ("date", "saledate", "invoicedate"),
    "item_code": ("itemcode", "productcode"),
    "item": ("item", "itemname", "product", "productname"),
    "pack": ("pack", "packsize"),
    "bill": ("sbillno", "billno", "salesbillno", "invoiceno"),
    "party": ("partyname", "customername"),
    "batch": ("batch", "batchno"),
    "sold": ("qty", "quantity", "saleqty", "salequantity", "salesquantity"),
    "free": ("free", "freeqty", "freequantity"),
    "rate": ("srate", "salerate", "salesrate"),
    "scheme": ("actualscm", "actualscheme"),
    "difference": ("actualdiffscm", "actualdiffscmunits", "actualschemedifferenceunits"),
    "difference_value": ("diffvalue", "diffamount", "differencevalue", "differenceamount"),
}
_ROLE = {v: k for k, values in _FIELDS.items() for v in values}
_NUMERIC = {"sold", "free", "rate", "difference", "difference_value"}
_TOTAL = re.compile(
    r"total (?:amount|value) of .+?schemes?.+?(?:issued|provided|given) as schemes?.*", re.IGNORECASE
)
_LIST = re.compile(
    r"sales? (?:quantity|qty\.?)\s+(?:having )?(more than|above|at least|>=|>)\s*(\d+(?:\.\d+)?)\s*units? (?:listed|shown)(?: below)?\.?",
    re.IGNORECASE,
)


def discover(entries):
    sheets = defaultdict(lambda: defaultdict(list))
    for ref, cell in entries:
        if ref.get("cell"):
            row, col = coordinate_to_tuple(ref["cell"])
            sheets[ref["sheet"]][row].append((col, ref, cell))
    for sheet, rows in sheets.items():
        populated = sorted(rows)
        for i in range(len(populated) - 2):
            first, second, header = populated[i : i + 3]
            if len(rows[first]) != 1 or len(rows[second]) != 1:
                continue
            caption, condition = rows[first][0][1], rows[second][0][1]
            rule = _LIST.fullmatch(condition["text"].strip())
            if not rule or not _TOTAL.fullmatch(caption["text"].strip()):
                continue
            labels = sorted(rows[header])
            roles = [
                _ROLE.get(_key(ref["text"])) if _key(ref["text"]) != "code" else "item_code"
                for _, ref, _ in labels
            ]
            if len(roles) != len(set(roles)) or set(roles) != set(_FIELDS):
                continue
            if any(cell.get("formula") for _, _, cell in [*labels, *rows[first], *rows[second]]):
                continue
            origin = labels[0][0]
            columns = [
                {"heading": ref["text"], "role": "value", "refs": [ref], "column_offset": col - origin}
                for col, ref, _ in labels
            ]
            predicate = {
                "field": "sold",
                "op": "ge" if normalized(rule[1]) in {"at least", ">="} else "gt",
                "value": rule[2],
                "value_type": "decimal",
            }
            req = {
                "sheet": sheet,
                "target": get_column_letter(origin) + str(header + 1),
                "refs": [caption, condition],
                "description": condition["text"],
                "metric": "table",
                "output_columns": columns,
            }
            issue = {
                "category": "ambiguous",
                "sheet": sheet,
                "cell": caption["cell"],
                "reason": "The quantity list covers observed scheme exports only. The accounting total and coverage of all named categories remain unresolved.",
            }
            yield req, {"kind": "scheme_listing", "predicate": predicate, "roles": roles}, issue


def compile_report(req, intent, inventory, scope):
    headings = req["output_columns"]
    columns = [
        {"field": role, "heading": heading["heading"], "value_type": "decimal" if role in _NUMERIC else "text"}
        for heading, role in zip(headings, intent["roles"])
    ]
    inputs = []
    for table in inventory["tables"]:
        matched = defaultdict(list)
        for heading in table["columns"]:
            role = _ROLE.get(_key(heading))
            if role:
                matched[role].append(heading)
        if not set(_FIELDS) - {"item_code", "party"} <= set(matched):
            continue
        titles = [
            normalized(v).replace("_", " ")
            for row in table["metadata"].get("preamble", [])
            for v in row["values"]
            if isinstance(v, str)
        ]
        demand(
            any(
                re.search(r"\bschemes?\b", title) and re.search(r"\b(?:issued|issue|provided)\b", title)
                for title in titles
            ),
            "ambiguous",
            "An otherwise compatible promotion export lacks a current issue-report declaration",
        )
        demand(
            all(len(values) == 1 for values in matched.values()), "ambiguous", "Repeated promotion export fields"
        )
        fields = {role: values[0] for role, values in matched.items()}
        inputs.append(
            {
                "type": "source",
                "table_id": table["id"],
                "fields": fields,
                "scope_fields": {},
                "scope_evidence": _scope(table, scope, inventory),
                "header": _layout(table, req["output_columns"][0]["refs"][0]),
                "conditional_fields": sorted(set(_FIELDS) - set(fields)),
            }
        )
    demand(inputs, "missing", "The requested promotion-issue tables are unavailable")
    if len(inputs) > 1:
        demand(
            scope.get("metadata", {}).get("source_row_policy") in {"keep", "remove", "review"},
            "ambiguous",
            "Multiple promotion exports require an explicit duplicate policy",
        )
    offsets = [c.get("column_offset", i) for i, c in enumerate(headings)]
    return {
        "type": "table",
        "partial_output_contract": 1,
        "columns": columns,
        "column_offsets": offsets,
        "include_headers": False,
        "filters": [intent["predicate"]],
        "observed_scheme_listing": True,
        "quantity_reconciliation": 1,
        "relation": inputs[0] if len(inputs) == 1 else {"type": "union", "inputs": inputs},
    }


def check_grounding(task, cells, context):
    found = []
    for ref in task["requirement_refs"]:
        cell = cells.get((ref["sheet"], ref.get("cell")), {})
        demand(
            str(cell.get("value")) == ref["text"] and not cell.get("formula"),
            "ungrounded_requirement",
            "Changed promotion issue declaration",
        )
        found.append((ref, cell))
    reports = list(discover(found))
    demand(
        len(reports) == 1,
        "ungrounded_requirement",
        "The promotion listing needs all original headings and threshold wording",
    )
    req, intent, _ = reports[0]
    op = task["operation"]
    demand(
        req["sheet"] == task["sheet"]
        and req["target"] == task["target"]
        and [intent["predicate"]] == op.get("filters")
        and op.get("observed_scheme_listing") is True,
        "ungrounded_requirement",
        "Changed promotion issue threshold or placement",
    )
    if context is not None and "inventory" in context:
        expected = compile_report(req, intent, context["inventory"], context["scope"])
        # Older retained plans still require an exact match to the same selection.
        if "quantity_reconciliation" not in op:
            expected.pop("quantity_reconciliation")
        else:
            demand(type(op["quantity_reconciliation"]) is int,
                   "ungrounded_requirement", "Invalid quantity reconciliation version")
        demand(
            expected == op,
            "ungrounded_requirement",
            "Changed source population or promotion field mapping",
        )


def compare_difference_values(selected, verify):
    """Compare two interpretations. Neither authorizes a replacement or a total."""
    from . import execution as ev

    compared = mismatches = 0
    maximum = Decimal(0)
    largest = None
    with localcontext() as arithmetic:
        # number() admits up to 1000 digits and an exponent of +/-1000.
        # The product and its difference from the export fit from 10^-2000 through 10^4000.
        arithmetic.prec = 6002
        for index, row in enumerate(selected, 1):
            try:
                rate, units, observed = (ev.number(ev.require_value(row, k))
                                         for k in ("rate", "difference", "difference_value"))
            except ev.EvidenceError:
                continue
            compared += 1
            if verify:
                exact = abs(Fraction(rate) * Fraction(units) - Fraction(observed))
                gap = Decimal(exact.numerator) / Decimal(exact.denominator)
            else:
                gap = abs(rate * units - observed)
            if gap:
                mismatches += 1
            if gap > maximum:
                maximum, largest = gap, index
    display = format(maximum, "f")
    if "." in display:
        display = display.rstrip("0").rstrip(".")
    return {"basis": "selling rate times difference units compared with the exported value",
            "compared": compared, "unavailable": len(selected) - compared, "unequal": mismatches,
            "largest_gap": display if compared else None,
            "largest_gap_listing_position": largest, "source_values_preserved": True,
            "accounting_rule_confirmed": False}


def reconcile_quantities(population, selected, predicate, verify):
    """Recheck the sold units against the cited boundary after exact-row handling.

    An observed quantity range cannot account for an absent category. In particular
    no monetary total is inferred from this diagnostic.
    """
    from . import execution as ev

    demand(predicate.get("field") == "sold" and predicate.get("op") in {"gt", "ge"}
           and predicate.get("value_type") == "decimal", "input_integrity", "Missing sales quantity rule")
    threshold = ev.number(predicate["value"])
    boundary = Fraction(threshold) if verify else threshold
    inclusive = predicate["op"] == "ge"
    below = equal = above = count = 0
    low = high = None
    for row in population:
        value = ev.number(ev.require_value(row, "sold"))
        units = Fraction(value) if verify else value
        if units < boundary:
            below += 1
            continue
        if units == boundary:
            equal += 1
            if not inclusive:
                continue
        else:
            above += 1
        demand(count < len(selected) and selected[count]["refs"] == row["refs"],
               "verification_failed", "The quantity listing missed or substituted an eligible source row")
        count += 1
        low = value if low is None or value < low else low
        high = value if high is None or value > high else high
    demand(count == len(selected) and below + equal + above == len(population),
           "verification_failed", "The quantity listing includes an unexpected or repeated source row")
    return {
        "operator": predicate["op"], "threshold": ev.decimal_string(threshold),
        "observed_rows": len(population), "below": below, "equal": equal, "above": above,
        "listed": count, "lowest_listed": None if low is None else ev.decimal_string(low),
        "highest_listed": None if high is None else ev.decimal_string(high),
        "difference_value_review": compare_difference_values(selected, verify),
        "coverage": "Observed issue rows after the current repeat policy. Missing categories remain unverified.",
    }


def records(body, period, verify):
    from . import execution as ev

    selected, excluded, sections = [], defaultdict(list), []
    party = None
    running = []
    for i, row in enumerate(body):
        values = row["values"]
        role = row["evidence"].get("row_role")
        if role == "ambiguous_section":
            match = re.fullmatch(
                r"(?:party name|customer name)\s*:\s*(.+)", str(values.get("date", "")).strip(), re.IGNORECASE
            )
            demand(
                match and not running and all(not value for name, value in values.items() if name != "date"),
                "ambiguous",
                "An issuer heading does not uniquely establish party context",
            )
            party = match[1].strip()
            sections.append({"row": row["row"], "name": party, "members": []})
            excluded["party_heading"].append(row["row"])
            continue
        if role == "ambiguous_summary":
            demand(
                not any(values.get(k) for k in ("date", "item", "bill")),
                "ambiguous",
                "A summary has transaction identifiers",
            )
            grand = not values.get("pack") and i == len(body) - 1
            demand(grand or normalized(values.get("pack")) in {"total", "total:"}, "ambiguous", "Unproved summary")
            participants = selected if grand else running
            demand(participants, "ambiguous", "Empty group before source total")
            for field in ("sold", "free", "difference_value"):
                amounts = [ev.number(ev.require_value(r, field)) for r in participants]
                observed = ev.number(ev.require_value(row, field))
                delta = (
                    abs(sum(map(Fraction, amounts)) - Fraction(observed))
                    if verify
                    else abs(sum(amounts) - observed)
                )
                demand(
                    delta <= Decimal("0.000001"),
                    "contradictory",
                    "The printed subtotal does not match the detail records",
                )
            party = None
            running = []
            excluded["printed_total"].append(row["row"])
            continue
        demand(
            role == "detail" and not row["evidence"].get("unavailable_fields"),
            "ambiguous",
            "Unresolved scheme detail role",
        )
        for key in ("item", "bill", "date", "sold"):
            ev.require_value(row, key)
        day = _day(values["date"], period)
        demand(
            period["start"] <= day <= period["end"],
            "contradictory",
            "A scheme entry falls outside its declared period",
        )
        if party:
            demand(
                not values.get("party") or normalized(values["party"]) == normalized(party),
                "contradictory",
                "Conflicting customer identities",
            )
            values["party"] = party
            sections[-1]["members"].append(row["row"])
        ev.require_value(row, "party")
        ev.number(values["sold"])
        selected.append(row)
        running.append(row)
    demand(selected and not party, "ambiguous", "A customer section is unclosed or has no observed detail")
    return (
        selected,
        dict(excluded),
        {"detail_count": len(selected), "sections": sections, "coverage": "observed promotion exports only"},
    )
