"""Observed lost-order ratios with explicit population and unresolved period limits."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, localcontext
from fractions import Fraction
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .invoice_reports import _day, _key
from .relation_schema import demand
from .source_scope import normalized

FIELDS = {
    "date": {"orderdate", "orddate", "orddt"},
    "order": {"orderno", "ordno", "ordernumber"},
    "account": {"partycode", "customercode"},
    "customer": {"partyname", "customername"},
    "code": {"itemcode", "productcode"},
    "item": {"itemname", "productname"},
    "pack": {"pack", "packsize"},
    "average": {"avgsale3mon", "averagesales3months", "avgsales3months"},
    "ordered": {"ordqty", "orderqty", "orderedquantity"},
    "lost": {"lossord", "lossorder", "lostquantity"},
    "rate": {"salerate", "salesrate"},
    "amount": {"lossorderamt", "lossorderamount", "lostamount"},
    "issued": {"issqty", "issueqty", "issuedquantity"},
    "points": {"%", "loss%", "lost%"},
    "remarks": {"remark", "remarks"},
}
NUMERIC = {"average", "ordered", "lost", "rate", "amount", "issued", "points"}
_CAPTION = re.compile(
    r"(?:item[ -]wise )?list of (?:loss of orders?|order shortfalls)"
    r"(?: from mmm['’]00 to mmm['’]00)?\s*[-–—]?\s*(?:due to )?partial fulfill?ment\.?"
)
_RANGE = re.compile(
    r"(?:sample )?list of orders? (?:which were not fulfilled|not fulfilled|with loss)"
    r"\s*[-–—]?\s*(\d+(?:\.\d+)?)\s*% to (\d+(?:\.\d+)?)\s*%(?: listed)?\.?"
)
_SECTION = re.compile(r"(?:party|customer) name\s*:\s*(?:\[(\d+)\]\s*)?(.+)")


def cites_report(task):
    return any(_CAPTION.fullmatch(normalized(ref["text"])) for ref in task.get("requirement_refs", []))


def discover(entries):
    pages = defaultdict(lambda: defaultdict(list))
    for ref, cell in entries:
        if ref.get("cell"):
            row, col = coordinate_to_tuple(ref["cell"])
            pages[ref["sheet"]][row].append((col, ref, cell))
    keys = {key: role for role, choices in FIELDS.items() for key in choices}
    for sheet, rows in pages.items():
        numbers = sorted(rows)
        for first, second, header in zip(numbers, numbers[1:], numbers[2:]):
            if len(rows[first]) != 1 or len(rows[second]) != 1:
                continue
            caption, condition = rows[first][0][1], rows[second][0][1]
            bounds = _RANGE.fullmatch(normalized(condition["text"]))
            if not _CAPTION.fullmatch(normalized(caption["text"])) or not bounds:
                continue
            labels = sorted(rows[header])
            roles = [keys.get(_key(ref["text"])) for _, ref, _ in labels]
            if (set(roles) != set(FIELDS) or len(roles) != len(FIELDS)
                    or any(v.get("formula") for _, _, v in [*labels, *rows[first], *rows[second]])):
                continue
            origin = labels[0][0]
            req = {"sheet": sheet, "target": get_column_letter(origin) + str(header + 1), "refs": [caption, condition],
                   "metric": "table", "description": caption["text"] + "\n" + condition["text"],
                   "output_columns": [{"heading": ref["text"], "role": "value", "refs": [ref],
                                       "column_offset": col - origin} for col, ref, _ in labels]}
            issue = ("Observed partial orders in the current reporting period only. No completeness conclusion about "
                     "missing orders or other months. A zero order cannot establish a percentage.")
            if "mmm" in normalized(caption["text"]):
                issue += " Unfilled month placeholders leave the separate requested date range unresolved."
            yield req, {"kind": "observed_comparison", "comparison": "order", "roles": roles,
                        "bounds": [bounds[1], bounds[2]]}, {
                "category": "ambiguous", "sheet": sheet, "cell": caption["cell"], "reason": issue,
            }


def _dates(detail, period):
    # A slash-separated date can be either day-first or month-first. Accept a
    # single order only if the entire observed column and cited period agree.
    dates = [row["values"]["date"] for row in detail]
    if not any("/" in s for s in dates):
        resolved = [_day(s, period) for s in dates]
        demand(all(period["start"] <= v <= period["end"] for v in resolved),
               "contradictory", "Order date outside the report period")
        return "calendar"
    choices = []
    for fmt in ("%d/%m/%Y", "%m/%d/%Y"):
        try:
            resolved = [datetime.strptime(s, fmt).date().isoformat() for s in dates]
        except ValueError:
            continue
        if all(period["start"] <= v <= period["end"] for v in resolved):
            choices.append(fmt)
    demand(len(choices) == 1, "ambiguous", "An order date column lacks a single consistent reporting-period interpretation")
    return choices[0]


def records(body, period, node):
    from . import execution as ev

    detail, sections, excluded = [], [], defaultdict(list)
    for i, row in enumerate(body):
        evidence, values = row["evidence"], row["values"]
        role = evidence["row_role"]
        if role == "ambiguous_section":
            present = [v for v in values.values() if v not in (None, "")]
            marker = _SECTION.fullmatch(normalized(present[0])) if len(present) == 1 else None
            demand(marker and evidence.get("section_candidate") and not evidence["unavailable_fields"]
                   and (sections and sections[-1]["members"] or not sections and not detail),
                   "ambiguous", "Unproved customer section or incomplete order")
            sections.append({"row": row["row"], "customer": marker[2], "code": marker[1], "members": []})
            excluded["party_header"].append(row["row"])
            continue
        if role == "ambiguous_summary":
            col = get_column_letter(node.table["metadata"]["column_positions"][node.mapping["amount"]])
            heading = node.spec["header"]["row"]
            issues = evidence["unavailable_fields"]
            demand(i == len(body) - 1 and detail and normalized(values["order"]) in {"total", "total:"}
                   and all(v in (None, "") for key, v in values.items() if key != "order")
                   and set(issues) == {"amount"}
                   and issues["amount"]["detail"].upper() in {
                       f"=SUM({col}{start}:{col}{row['row']-1})" for start in (heading, heading + 1)
                   }, "ambiguous", "Order total does not cover the current detail population")
            excluded["terminal_total"].append(row["row"])
            continue
        demand(role == "detail" and not evidence["unavailable_fields"], "ambiguous", "Unproved order row or field")
        for field in FIELDS:
            if field in {"average", "remarks"} and values[field] in (None, "", "-"):
                values[field] = None
                continue
            value = ev.require_value(row, field)
            if field in NUMERIC:
                ev.number(value)
            else:
                demand(isinstance(value, str) and value.strip() not in {"", "-"}, "missing", "Invalid order identity")
        if sections:
            section = sections[-1]
            demand(normalized(values["customer"]) == section["customer"], "contradictory", "Section and order customer differ")
            section["members"].append(row["row"])
            values["section_code"] = section["code"]
        detail.append(row)
    demand(detail and (not sections or sections[-1]["members"]), "missing", "Empty order population or customer section")
    return detail, dict(excluded), {"detail_count": len(detail), "sections": sections, "date_format": _dates(detail, period)}


def reconcile(rows, bounds, verify):
    from . import execution as ev

    selected, conflicts, excluded = [], [], defaultdict(list)
    numeric = Fraction if verify else Decimal
    lower, upper = [numeric(v) for v in bounds]
    for row in rows:
        v = row["values"]
        ordered, lost, issued, points, rate, amount = (
            numeric(ev.number(v[k])) for k in ("ordered", "lost", "issued", "points", "rate", "amount"))
        with localcontext() as ctx:
            ctx.prec = 6500
            demand(min(ordered, issued, lost) >= 0 and ordered == lost + issued,
                   "contradictory", "Order quantities fail the issued plus lost reconciliation")
            demand(abs(amount - rate * lost) <= numeric("0.005"), "contradictory",
                   "Reported loss amount differs from quantity times sales rate")
            if not ordered:
                excluded["zero_order"].append(row["refs"])
                continue
            if verify:
                ratio = lost * 100 / ordered
                included = lower <= ratio <= upper
                valid = abs(points - ratio) <= Fraction(51, 10000)
            else:
                included = lower * ordered <= lost * 100 <= upper * ordered
                valid = abs(points * ordered - lost * 100) <= ordered * Decimal("0.0051")
            demand(valid and included == (lower <= points <= upper), "contradictory",
                   "The reported loss percentage or its range membership conflicts with observed order quantities")
        if not included:
            excluded["loss_range"].append(row["refs"])
            continue
        code = v.get("section_code")
        if code is not None and code != v["account"]:
            conflicts.append(row["refs"])
            row["evidence"]["unavailable_fields"]["account"] = {
                "category": "contradictory", "cell": "order section and detail",
                "detail": "Party code is not identical in the customer heading and order row",
            }
        selected.append(row)
    return selected, {"observed_count": len(rows), "selected_count": len(selected), "excluded": dict(excluded),
                      "party_code_conflicts": conflicts, "inclusive_points": bounds,
                      "amount_screen": "0.005", "percentage_point_screen": "0.0051",
                      "coverage": "Observed positive orders during the current reporting period only."}
