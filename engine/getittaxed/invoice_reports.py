"""Reconcile invoice-grain margin reports from current report captions and physical headings.

The exported percentage is the requested metric. Sales- and cost-based margins
are never interchanged. The denominator for each export must be independently
consistent with its loss-bearing invoices.
"""

import re
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .calendar_math import iso_day, parse_period
from .relation_schema import demand
from .source_scope import normalized


def _key(text):
    return "".join(re.findall(r"[\w%]", normalized(text)))


_NAMES = {
    "date": {"date", "invoicedate", "invdate", "billdate", "transactiondate"},
    "number": {"trnno", "invoiceno", "invoicenumber", "invno", "billno", "transactionnumber", "transactionno"},
    "party": {"partyname", "customername", "customer", "clientname", "party"},
    "sale": {"saleamt", "saleamount", "salesamount", "sales", "sale", "revenue"},
    "cost": {"cost", "costamount", "costamt"},
    "profit": {"gpprofit", "grossprofit", "gp", "gpamt", "grossprofitamount"},
    "margin": {"gp%", "grossprofit%", "grossmargin%", "grossprofitpercentage", "margin%"},
}
_NAMES = {token: role for role, choices in _NAMES.items() for token in choices}
_CAPTION = re.compile(
    r"(?:instances? (?:of|for)|list(?: of)?|show|report)\s+(?:sales? )?(?:invoices?|bills?)"
    r"(?:\s+(?:which|that))?(?:\s+(?:are|were))?\s+sold below cost(?: price)?"
    r"(?:\s*[-–—]\s*(?P<review>(?:need to )?(?:review|check|verify)\b.+))?\.?$",
    re.IGNORECASE,
)
_CONDITION = re.compile(
    r"[*•]?\s*(?:gross loss|loss percentage)\s+(more than|above|at least|>=|>)\s*"
    r"(\d+(?:\.\d+)?)\s*%\s*(?:listed|shown|only)?(?: below)?\.?$",
    re.IGNORECASE,
)


def _criterion(text):
    match = _CONDITION.fullmatch(text.strip())
    if not match:
        return None
    return {"op": "ge" if normalized(match[1]) in {"at least", ">="} else "gt", "points": match[2]}


def discover(entries):
    """Match contiguous caption/criterion/heading blocks at their current coordinates."""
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
            title = _CAPTION.fullmatch(caption["text"].strip())
            test = _criterion(condition["text"])
            if not title or not test:
                continue
            labels = sorted(rows[header])
            roles = [_NAMES.get(_key(ref["text"])) for _, ref, _ in labels]
            if len(roles) != len(set(roles)) or set(roles) != set(_NAMES.values()):
                continue
            if any(cell.get("formula") for _, _, cell in [*labels, *rows[first], *rows[second]]):
                continue
            origin = labels[0][0]
            columns = [
                {"heading": ref["text"], "role": "value", "refs": [ref], "column_offset": col - origin}
                for col, ref, _ in labels
            ]
            req = {
                "sheet": sheet,
                "target": get_column_letter(origin) + str(header + 1),
                "refs": [caption, condition],
                "description": caption["text"] + "\n" + condition["text"],
                "metric": "table",
                "output_columns": columns,
            }
            review = None
            if title["review"]:
                review = {
                    "category": "unsupported",
                    "sheet": sheet,
                    "cell": caption["cell"],
                    "reason": "The separate request to review supporting documents remains unverified: "
                    + title["review"],
                }
            yield req, {"kind": "invoice_margin", "test": test}, review


def _layout(table, citation):
    meta = table["metadata"]
    candidate = meta.get("header_candidate")
    demand(
        candidate and all(r.get("row") < candidate["row"] for r in meta.get("preamble", [])),
        "ambiguous",
        "Invoice exports require a complete captured table heading and report declaration",
    )

    def capture(row):
        return {
            "mode": "header",
            "row": row["row"],
            "cells": [{"column": i, "value": v} for i, v in enumerate(row["values"], 1) if v not in (None, "")],
        }

    return {**capture(candidate), "preamble": [capture(row) for row in meta["preamble"]], "requirement": citation}


def _anchor(start, end):
    # A two-digit year cannot choose between two centuries in one interval.
    # Four-digit years continue to work across the full supported calendar.
    first, last = iso_day(start), iso_day(end)
    return min(first.year, 9900) if last.year - first.year < 100 else None


def _scope(table, scope, inventory):
    start, end = scope.get("period_start"), scope.get("period_end")
    demand(
        start and end and scope.get("company") and iso_day(start) <= iso_day(end),
        "ambiguous",
        "A current company and explicit reporting interval are required",
    )
    current = {normalized(x) for x in [scope["company"], *scope.get("aliases", [])]}
    locations = defaultdict(list)
    singles = []
    for record in table["metadata"].get("preamble", []):
        values = [(i, s) for i, s in enumerate(record["values"], 1) if s not in (None, "")]
        demand(
            len(values) == 1 and isinstance(values[0][1], str),
            "ambiguous",
            "A preamble contains possible transactions",
        )
        col, value = values[0]
        address = {"kind": "preamble", "row": record["row"], "column": col}
        singles.append((value.strip(), address))
        pair = re.fullmatch(
            r"(company|organisation|organization|branch|office|location)\s*:\s*(.+)", value.strip(), re.IGNORECASE
        )
        if pair:
            dimension = "branch" if normalized(pair[1]) in {"branch", "office", "location"} else "company"
            locations[dimension].append({**address, "prefix": value.strip().split(":")[0] + ":"})
        elif normalized(value) in current:
            locations["company"].append(address)
        elif re.match(r"^(?:(?:from|period|report period)\b|date\s*:)", value.strip(), re.IGNORECASE):
            text = re.sub(r"\b(from|to|through|until)\s*:\s*", r"\1 ", value, flags=re.IGNORECASE)
            anchor = _anchor(start, end)
            period = parse_period(text, window_start=anchor)
            demand(
                (period["start"], period["end"]) == (start, end),
                "ambiguous",
                "Source reporting interval does not match the cited current period",
            )
            locations["date"].append({**address, "mode": "interval", **({"window_start": anchor} if anchor else {})})
    if not locations["branch"] and len(singles) >= 3 and singles[0][1] in locations["company"]:
        # Use the literal office address, never an abbreviated directory name.
        label, address = singles[1]
        if "\n" in label:
            title = label.splitlines()[0]
            suffix = label[len(title):]
            if re.match(r"^\s*(?:GST|CIN|VAT|Tax identification)\b", suffix, re.IGNORECASE):
                label, address = title, {**address, "suffix": suffix}
        if (
            re.search(r"\d", label)
            and "," in label
            and "\n" not in label
            and re.search(
                r"\b(?:road|street|avenue|floor|lane|building|tower|block|suite|plaza|district)\b|\b\d{5,6}\b",
                label,
                re.IGNORECASE,
            )
        ):
            # An address is a location, not a fuzzy match to a folder or an
            # alias for a different office. Require a second independent export
            # from that issuer before using the literal address as the office.
            producers = set()
            for other in inventory["tables"]:
                preamble = other.get("metadata", {}).get("preamble", [])
                if len(preamble) < 2:
                    continue
                labels = [str(v) for row in preamble[:2] for v in row.get("values", []) if v]
                if (
                    len(labels) == 2
                    and normalized(labels[0]) in current
                    and normalized(labels[1].splitlines()[0]) == normalized(label)
                ):
                    producers.add(other["sha256"])
            demand(len(producers) >= 2, "ambiguous", "A standalone address needs independent office corroboration")
            locations["branch"].append(address)
    demand(
        all(len(locations[d]) == 1 for d in ("company", "branch", "date")),
        "ambiguous",
        "Company, office and report period must each have one current declaration",
    )
    return {dim: items[0] for dim, items in locations.items()}


def compile_report(req, inventory, scope):
    """Use only the complete ordered output contract and corroborated source columns."""
    headings = req["output_columns"]
    columns = []
    for heading in headings:
        role = _NAMES[_key(heading["heading"])]
        column = {
            "field": role,
            "heading": heading["heading"],
            "value_type": "text" if role in {"number", "party", "date"} else "decimal",
        }
        if role == "margin":
            column["unit"] = "percent_points"
        columns.append(column)
    criterion = _criterion(req["refs"][1]["text"])
    inputs, line_reports = [], []
    for table in inventory["tables"]:
        matches = defaultdict(list)
        for label in table["columns"]:
            key = _key(label)
            if key in _NAMES:
                matches[_NAMES[key]].append(label)
            elif key in {"sno", "serialno", "serialnumber", "srno"}:
                matches["serial"].append(label)
        if not set(_NAMES.values()) <= set(matches):
            continue
        headings_set = {_key(label) for label in table["columns"]}
        if {"qty", "costperqty", "saleperqty"} <= headings_set:
            line_reports.append({"table_id": table["id"], "reason": "quantity_and_per_unit_price_columns"})
            continue
        demand(all(len(values) == 1 for values in matches.values()), "ambiguous", "Repeated invoice report field")
        fields = {role: names[0] for role, names in matches.items()}
        inputs.append(
            {
                "type": "source",
                "table_id": table["id"],
                "fields": fields,
                "scope_fields": {},
                "header": _layout(table, req["output_columns"][0]["refs"][0]),
                "scope_evidence": _scope(table, scope, inventory),
            }
        )
    demand(inputs, "missing", "No current invoice population contains all requested margin report fields")
    relation = inputs[0] if len(inputs) == 1 else {"type": "union", "inputs": inputs}
    offsets = [c.get("column_offset", i) for i, c in enumerate(headings)]
    return {
        "type": "table",
        "columns": columns,
        "column_offsets": offsets,
        "include_headers": False,
        "invoice_margin": criterion,
        "line_grain_tables": line_reports,
        "relation": relation,
    }


def check_grounding(task, cells, context):
    found = []
    for ref in task["requirement_refs"]:
        cell = cells.get((ref["sheet"], ref.get("cell")), {})
        demand(
            str(cell.get("value")) == ref["text"] and not cell.get("formula"),
            "ungrounded_requirement",
            "Changed invoice report instruction",
        )
        found.append((ref, cell))
    reports = list(discover(found))
    demand(
        len(reports) == 1,
        "ungrounded_requirement",
        "The invoice report requires its complete current caption and headings",
    )
    req, intent, _ = reports[0]
    demand(
        req["sheet"] == task["sheet"]
        and req["target"] == task["target"]
        and intent["test"] == task["operation"].get("invoice_margin"),
        "ungrounded_requirement",
        "The reported loss cutoff or placement changed",
    )
    if context is not None and "inventory" in context:
        demand(
            compile_report(req, context["inventory"], context["scope"]) == task["operation"],
            "ungrounded_requirement",
            "The invoice mapping or population differs from the original declarations",
        )


def _day(text, period):
    try:
        return iso_day(text).isoformat()
    except ValueError:
        day = parse_period(text, window_start=_anchor(period["start"], period["end"]))
        demand(
            day["status"] == "resolved" and day["start"] == day["end"] and day["evidence"] == text,
            "ambiguous",
            "An invoice detail date is incomplete or ambiguous",
        )
        return day["start"]


def invoices(records, criterion, dimensions, verify, ledger, duplicate_policy):
    """Separate invoice rows, total labels and proved item subrows before selecting losses."""
    from . import execution as ev

    period = dimensions["date"]
    selected, excluded = [], defaultdict(list)
    identities, basis = set(), {"sales", "cost"}
    nested = False
    parent, previous_serial = None, None
    threshold = Decimal(criterion["points"])
    residuals = []
    for i, row in enumerate(records):
        v = row["values"]
        role = row["evidence"].get("row_role")
        if role == "ambiguous_summary":
            demand(
                i == len(records) - 1
                and not v["number"]
                and not v.get("serial")
                and any(normalized(v[k]) in {"total", "total:", "grand total"} for k in ("date", "party")),
                "ambiguous",
                "A possible summary is not a terminal invoice total",
            )
            excluded["terminal_total"].append(row["row"])
            continue
        if role == "ambiguous_header" or i == 0 and _key(v["date"]) == "itemname" and _key(v["party"]) == "qty":
            labels = {_key(value) for value in v.values() if value}
            demand(
                i == 0
                and "serial" in v
                and not v["serial"]
                and {"itemname", "pack", "qty", "rate"} <= labels
                and _key(v["date"]) == "itemname"
                and _key(v["party"]) == "qty",
                "ambiguous",
                "An alternate report heading is not a supported nested item layout",
            )
            nested = True
            excluded["item_header"].append(row["row"])
            continue
        demand(
            role == "detail" and not row["evidence"].get("unavailable_fields"),
            "ambiguous",
            "Unresolved source row role",
        )
        if nested and not v["serial"]:
            demand(
                parent
                and v["date"]
                and not re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{1,2}[-/]\w+[-/]\d{2,4}", v["date"])
                and ev.number(v["party"]).is_finite(),
                "ambiguous",
                "A child record does not match the declared item layout",
            )
            excluded["nested_item"].append(row["row"])
            continue
        day = _day(ev.require_value(row, "date"), period)
        if "serial" in v:
            serial = ev.number(ev.require_value(row, "serial"))
            demand(
                serial == serial.to_integral_value()
                and (previous_serial is None or serial == previous_serial + 1),
                "contradictory",
                "Invoice sequence is incomplete or repeated",
            )
            previous_serial = serial
        demand(
            period["start"] <= day <= period["end"],
            "contradictory",
            "An invoice falls outside its declared source period",
        )
        parent = (day, ev.require_value(row, "number"))
        ev.require_value(row, "party")
        # Reconcile the entire office across files before testing any threshold.
        # An invoice changing from a loss to a gain must also block the result.
        identity = (normalized(dimensions["company"]), normalized(dimensions["branch"]), *parent)
        signature = row["evidence"]["physical_identity"]
        if identity in ledger:
            demand(ledger[identity] == signature, "contradictory",
                   "Conflicting physical rows for the same office, invoice date and transaction number")
            demand(duplicate_policy in {"keep", "remove"}, "ambiguous",
                   "Repeated invoices across exports need a current duplicate policy")
        ledger[identity] = signature
        demand(parent not in identities, "contradictory", "The same dated invoice is present twice")
        identities.add(parent)
        sale, cost, profit, points = (
            ev.number(ev.require_value(row, key)) for key in ("sale", "cost", "profit", "margin")
        )
        # Binary spreadsheet serialization can leave a sub-micro-unit
        # residual. Keep the original values and compare signs exactly.
        residual = abs(Fraction(profit) + Fraction(cost) - Fraction(sale)) if verify else abs(sale - cost - profit)
        demand(
            residual <= Decimal("0.000001"), "contradictory", "Invoice profit does not reconcile to sale less cost"
        )
        if residual:
            residuals.append({"row": row["row"], "sale": str(sale), "cost": str(cost), "reported_profit": str(profit),
                              "residual_fraction": str(abs(Fraction(profit) + Fraction(cost) - Fraction(sale)))})
        if sale <= 0 or cost <= sale:
            excluded["not_below_cost_sale"].append(row["row"])
            continue
        demand(points <= 0, "contradictory", "Reported gross profit percentage has the opposite sign")
        for key, base in (("cost", cost), ("sales", sale)):
            if verify:
                valid = abs(Fraction(points) * Fraction(base) - 100 * Fraction(profit)) <= Fraction(
                    base
                ) * Fraction(51, 10000)
            else:
                valid = abs(100 * profit / base - points) <= Decimal("0.0051")
            if not valid:
                basis.discard(key)
        demand(basis, "contradictory", "The reported loss percentage is inconsistent with either sales or cost")
        passed = -points >= threshold if criterion["op"] == "ge" else -points > threshold
        if verify:
            passed = (
                Fraction(points) <= -Fraction(threshold)
                if criterion["op"] == "ge"
                else Fraction(points) < -Fraction(threshold)
            )
        if passed:
            selected.append(row)
        else:
            excluded["loss_threshold"].append(row["row"])
    demand(identities, "missing", "The source contains no independently identified invoices")
    return (
        selected,
        dict(excluded),
        {
            "invoice_count": len(identities),
            "reported_percentage_bases": sorted(basis),
            "source_consistency": {"profit_residuals": residuals,
                "profit_screen": "0.000001", "percentage_point_screen": "0.0051",
                "scope": "Source rounding and binary serialization screens only. "
                         "Selection uses the reported percentage exactly. All exported measures are copied "
                         "from the selected rows without adjustment. No reconciliation tolerance is granted."},
            "selected_count": len(selected),
        },
    )
