"""Reporting-period returns and independently dated closing stock.

The customer path lists only observations in a current performance export.
The item path groups two complete, explicitly named populations before joining.
Both retain a separate coverage obligation for what the exports cannot prove.
"""
from collections import defaultdict
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .calendar_math import iso_day
from .invoice_reports import _day, _key, _layout, _scope
from .relation_schema import demand
from .source_scope import metadata_scope, normalized

_CAPTION = re.compile(
    r"(?:instances? (?:of|for)|list(?: of)?|show|report) (items?|products?|customers?|clients?)"
    r"(?: (?:where|whose|with))? (absolute )?sales? returns?"
    r"(?: by (amount|value|quantity|qty|units))? (?:are |is )?"
    r"(above|more than|over|at least|>=|>)\s*(\d+(?:\.\d+)?)\s*%"
    r"(?: (?:from|of) (?:the )?sales?(?: made)?)?"
    r"(?: during (?:the )?(year|period|audit period|sample period))?\.?"
)
_CONTROLS = re.compile(
    r"(?:compare by (amount|value|quantity|qty|units)\. ?)?"
    r"(?:use (?:closing )?(?:stock|quantity) (?:from|on|at) (?:the )?"
    r"(sales (?:export|snapshot) date|period end|\d{4}-\d{2}-\d{2})\. ?)?"
    r"(?:(?P<magnitude>use absolute returns)\. ?)?"
    r"(?:(?P<exact_text>preserve long amounts as text)\. ?)?"
    r"(?:round percentage points half (?P<rounding>up|even) to (?P<places>\d{1,2}) decimal places?\.?)?"
)
_CUSTOMER = {
    "code": {"code", "customercode", "clientcode"},
    "name": {"customer", "customername", "client", "clientname", "partyname"},
    "sales": {"sales", "salesamount", "saleamount"},
    "returns": {"sreturn", "salesreturn", "salesreturns", "returnamount", "salesreturnamount"},
    "points": {"return%", "salesreturn%"},
    "breakage": {"brkexp", "breakageexpiry"},
    "breakage_points": {"brkexp%", "breakageexpiry%"},
    "due": {"dueamt", "dueamount", "amountdue"},
}
_ITEM = {
    "code": {"code", "barcode", "itemcode", "productcode"},
    "name": {"item", "itemname", "product", "productname"},
    "sales": {"sales", "salesamount", "salesvalue", "salesquantity", "salesqty", "salesunits"},
    "returns": {"sreturn", "salesreturn", "salesreturns", "returnamount", "salesreturnamount", "sreturnamount",
                "returnvalue", "salesreturnvalue", "returnquantity", "returnqty", "returnunits", "salesreturnqty",
                "salesreturnquantity", "sreturnqty"},
    "points": {"%", "return%", "salesreturn%", "returnpercentage"},
    "stock": {"closingqty", "closingquantity", "closingstock", "clqty", "stockqty", "closingstockqty"},
}
_DATED = re.compile(
    r"(?:cl\.?|closing) (?:stock|qty\.?|quantity)(?: qty\.?)? (?:as on|as of|on|at)\s*:?\s*(.+)"
)


def _roles(labels, definitions):
    roles = []
    for label in labels:
        key = _key(label)
        role = next((name for name, keys in definitions.items() if key in keys), None)
        if definitions is _ITEM and _DATED.fullmatch(normalized(label)):
            role = "stock"
        if definitions is _CUSTOMER and key == "%" and roles:
            role = {"returns": "points", "breakage": "breakage_points"}.get(roles[-1])
        roles.append(role)
    return roles


def _basis(value):
    if re.search(r"(?:qty|quantity|units)$", value):
        return "quantity"
    if re.search(r"(?:value|amount)$", value):
        return "amount"


def _date_rule(text):
    if text in {"sales export date", "sales snapshot date"}:
        return "sales_snapshot"
    if text in {"period end", "sample end"}:
        return "period_end"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text


def _item_rule(labels, roles, title, controls):
    bases, dates, unknown_day = set(), set(), False
    for role, label in zip(roles, labels):
        if role in {"sales", "returns"}:
            bases.add(_basis(_key(label)))
        if role == "stock" and (date := _DATED.fullmatch(normalized(label))):
            dates.add(_date_rule(date[1]))
            unknown_day = _date_rule(date[1]) is None and not re.fullmatch(r"(?:date of )?revi\w*", date[1])
    bases.add(_basis(title[3] or ""))
    rule = {"absolute": bool(title[2])}
    if controls:
        bases.add(_basis(controls[1] or ""))
        dates.add(_date_rule(controls[2] or ""))
        if controls["magnitude"]:
            rule["absolute"] = True
        if controls["exact_text"]:
            rule["exact_amount_text"] = True
        if controls["rounding"]:
            rule["rounding"] = {"places": int(controls["places"]), "mode": "half_" + controls["rounding"]}
    return {**rule, "bases": sorted(bases - {None}), "dates": [] if unknown_day else sorted(dates - {None})}


def _caption(text):
    """An approved control can share the original caption cell on a dense template."""
    caption, marker, detail = normalized(text).partition(" compare by ")
    title = _CAPTION.fullmatch(caption)
    if marker:
        controls = _CONTROLS.fullmatch("compare by " + detail)
        if not title or not controls or title[1].startswith(("customer", "client")):
            return None, None
        return title, controls
    return title, None


def cites_report(task):
    return any(_caption(ref["text"])[0] for ref in task.get("requirement_refs", []))


def discover(entries):
    pages = defaultdict(lambda: defaultdict(list))
    for ref, cell in entries:
        if ref.get("cell"):
            row, col = coordinate_to_tuple(ref["cell"])
            pages[ref["sheet"]][row].append((col, ref, cell))
    for sheet, rows in pages.items():
        populated = sorted(rows)
        for i, first in enumerate(populated[:-1]):
            if len(rows[first]) != 1:
                continue
            _, caption, cell = rows[first][0]
            title, controls = _caption(caption["text"])
            if not title or cell.get("formula"):
                continue
            customer = title[1].startswith(("customer", "client"))
            if customer and (title[2] or title[3] not in {None, "amount", "value"}):
                continue
            header = populated[i + 1]
            refs = [caption]
            if not customer and len(rows[header]) == 1 and i + 2 < len(populated):
                if controls:
                    continue  # never override another instruction
                _, ref, detail = rows[header][0]
                controls = _CONTROLS.fullmatch(normalized(ref["text"]))
                if not controls or detail.get("formula"):
                    continue
                refs.append(ref)
                header = populated[i + 2]
            labels = sorted(rows[header])
            names = [ref["text"] for _, ref, _ in labels]
            definitions = _CUSTOMER if customer else _ITEM
            roles = _roles(names, definitions)
            if set(roles) != set(definitions) or len(roles) != len(definitions) or any(
                cell.get("formula") for _, _, cell in labels
            ):
                continue
            origin = labels[0][0]
            req = {
                "sheet": sheet, "target": get_column_letter(origin) + str(header + 1),
                "description": "\n".join(ref["text"] for ref in refs), "refs": refs, "metric": "table",
                "output_columns": [{"heading": ref["text"], "role": "value", "refs": [ref],
                                    "column_offset": col - origin} for col, ref, _ in labels],
            }
            rule = {"grain": "customer" if customer else "item",
                    "operator": "ge" if title[4] in {"at least", ">="} else "gt", "points": title[5]}
            if not customer:
                rule.update(_item_rule(names, roles, title, controls))
            review = ("Only positive sales with numeric reported returns in the current performance export are tested. "
                      "Dashes are unavailable, never zero. Coverage of unreported customers remains unresolved."
                      if customer else
                      "Only matched codes with positive sales can establish a ratio. One-sided codes and "
                      "conflicting stock observations need separate review. No missing amount is assumed zero.")
            if title[6] == "year":
                review += " The sample period alone cannot establish full-year coverage."
            yield req, {"kind": "sales_return_report", "rule": rule, "roles": roles}, {
                "sheet": sheet, "cell": caption["cell"], "category": "ambiguous", "reason": review,
            }


def _customer_fields(labels, physical):
    roles = _roles(labels, _CUSTOMER)
    demand(all(roles.count(name) == 1 for name in _CUSTOMER),
           "ambiguous", "Customer performance exports require one binding for each heading, including each percentage")
    return {role: physical[roles.index(role)] for role in _CUSTOMER}, None


def _item_fields(labels, physical, side, rule, period):
    def one(name, test):
        values = [i for i, label in enumerate(labels) if test(label)]
        demand(len(values) == 1, "ambiguous", f"Item {side} needs exactly one {name} field")
        return values[0]

    measure = rule["bases"][0]
    keys = {"quantity": {"qty", "quantity", "units"}, "amount": {"amount", "value", "amt"}}[measure]
    form = {
        side + "_code": one("item identifier", lambda label: _key(label) in _ITEM["code"]),
        side + "_name": one("item name", lambda label: _key(label) in _ITEM["name"]),
        side: one(measure, lambda label: _key(label) in keys),
        side + "_stock": one("dated stock", lambda label: _DATED.fullmatch(normalized(label))),
    }
    stamp = _DATED.fullmatch(normalized(labels[form[side + "_stock"]]))[1]
    day = _day(stamp, period)
    if not re.search(r"\b\d{4}\b", stamp):
        demand(period["start"][:4] <= day[:4] <= period["end"][:4],
               "ambiguous", "A two-digit stock year outside the current report years needs a four-digit date")
    serial = [i for i, label in enumerate(labels) if _key(label) in {"sno", "srno", "serialno", "serialnumber"}]
    demand(len(serial) <= 1, "ambiguous", "Repeated item serial number headings")
    if serial:
        form[side + "_serial"] = serial[0]
    return {key: physical[i] for key, i in form.items()}, day


def _relation(sources):
    return sources[0] if len(sources) == 1 else {"type": "union", "inputs": sources}


def _group(side, sources):
    return {
        "type": "group", "input": _relation(sources), "group_by": [side + "_code"],
        "measures": [
            {"heading": side, "aggregate": "sum", "field": side},
            {"heading": side + "_name", "aggregate": "single", "field": side + "_name"},
            {"heading": side + "_stock", "aggregate": "single", "value_type": "decimal", "field": side + "_stock"},
        ],
    }


def compile_report(req, intent, inventory, scope):
    rule = dict(intent["rule"])
    customer = rule["grain"] == "customer"
    demand(len(rule["points"]) <= 1000, "unsupported", "The percentage threshold exceeds exact numeric limits")
    if not customer:
        gaps = []
        if len(rule["bases"]) != 1:
            gaps.append("one measure for both sales and returns (amount or quantity)")
        if len(rule["dates"]) != 1:
            gaps.append("one stock date (sales export date, period end or exact ISO date)")
        demand(not gaps, "ambiguous", "Specify " + " and ".join(gaps) + " in the current item report.")
        demand(not rule.get("exact_amount_text") or rule["bases"] == ["amount"],
               "ambiguous", "Text preservation of monetary amounts requires an amount comparison.")
        basis = rule["dates"][0]
        if basis not in {"period_end", "sales_snapshot"}:
            iso_day(basis)
        rule["requested_day"] = scope.get("period_end") if basis == "period_end" else basis
    titles = ({"performance report": "customer", "customer performance report": "customer"} if customer else
              {"all item sales": "sales", "all item sales return": "returns", "all item sales returns": "returns",
               "all product sales": "sales", "all product sales returns": "returns"})
    sources, calendars, offices = defaultdict(list), {}, set()
    for table in inventory["tables"]:
        meta = table["metadata"]
        matches = [titles[normalized(value)] for r in meta.get("preamble", []) for value in r["values"]
                   if isinstance(value, str) and normalized(value) in titles]
        if not matches:
            continue
        demand(len(matches) == 1, "ambiguous", "Competing current sales report declarations")
        side = matches[0]
        evidence = _scope(table, scope, inventory)
        dimensions, _ = metadata_scope(table, evidence)
        office = (side, normalized(dimensions["branch"]))
        demand(office not in offices, "ambiguous", "Multiple complete exports for the same office and report population")
        offices.add(office)
        raw = (meta.get("header_candidate") or {}).get("values", [])
        positions = meta.get("column_positions", {})
        demand(raw and all(type(positions.get(key)) is int and positions[key] > 0 for key in table["columns"]),
               "ambiguous", "Sales comparisons require current physical headings")
        physical = sorted(table["columns"], key=positions.get)
        labels = [raw[positions[field] - 1] if positions[field] <= len(raw) else None for field in physical]
        if customer:
            fields, date = _customer_fields(labels, physical)
        else:
            fields, date = _item_fields(labels, physical, side, rule, dimensions["date"])
        calendars[table["id"]] = {"side": side, "date": date}
        sources[side].append({"type": "source", "table_id": table["id"], "fields": fields, "scope_fields": {},
                              "scope_evidence": evidence, "header": _layout(table, req["output_columns"][0]["refs"][0])})
    required = ("customer",) if customer else ("sales", "returns")
    demand(all(sources[s] for s in required), "missing", "Required current sales and return source reports are unavailable")
    if customer:
        relation = _relation(sources["customer"])
    else:
        relation = {"type": "join", "how": "full", "cardinality": "one_to_one",
                    "on": [{"left": "sales_code", "right": "returns_code", "type": "exact"}],
                    "left": _group("sales", sources["sales"]), "right": _group("returns", sources["returns"])}
    headings = req["output_columns"]
    columns = []
    for role, heading in zip(intent["roles"], headings):
        column = {"heading": heading["heading"], "value_type": "text" if role in {"name", "code"} else "decimal"}
        if role in {"points", "breakage_points"}:
            column["unit"] = "percent_points"
        if customer:
            column["field"] = role
        elif role == "points":
            column["expression"] = "PERCENT_POINTS(ABS([returns]),[sales])"
        else:
            column["field"] = "sales_" + role if role in {"code", "name", "stock"} else role
        columns.append(column)
    return {"type": "table", "partial_output_contract": 1, "columns": columns, "relation": relation,
            "column_offsets": [h["column_offset"] for h in headings], "include_headers": False,
            "sales_return_report": {**rule, "sources": calendars},
            **({"rounding": rule["rounding"]} if "rounding" in rule else {})}


def check_grounding(task, cells, context):
    found = []
    for ref in task["requirement_refs"]:
        cell = cells.get((ref["sheet"], ref.get("cell")), {})
        demand(str(cell.get("value")) == ref["text"] and not cell.get("formula"),
               "ungrounded_requirement", "Changed sales return instruction or heading")
        found.append((ref, cell))
    reports = list(discover(found))
    demand(len(reports) == 1, "ungrounded_requirement", "A return comparison requires all original instructions and headings")
    req, intent, _ = reports[0]
    op = task["operation"]
    captured = op.get("sales_return_report")
    demand(task["kind"] == "table" and req["sheet"] == task["sheet"] and req["target"] == task["target"]
           and isinstance(captured, dict)
           and {k: v for k, v in captured.items() if k not in {"sources", "requested_day"}} == intent["rule"],
           "ungrounded_requirement", "Changed sales return criterion or placement")
    top = coordinate_to_tuple(req["refs"][0]["cell"])[0]
    bottom = coordinate_to_tuple(req["target"])[0]
    occupied = {ref["cell"] for ref, _ in found}
    for (sheet, loc), cell in cells.items():
        if (sheet == task["sheet"] and loc not in occupied and cell.get("address") == loc
                and (cell.get("formula") or cell.get("value") is not None)
                and top <= coordinate_to_tuple(loc)[0] < bottom):
            demand(False, "ungrounded_requirement", "A current return instruction or heading was omitted")
    if context is not None and "inventory" in context:
        demand(compile_report(req, intent, context["inventory"], context["scope"]) == op,
               "ungrounded_requirement", "Changed return measure, stock date, field binding or source population")


def records(body, node, rule):
    """Check all physical rows, including the location and coverage of a terminal SUM."""
    from . import execution as ev

    side = rule["sources"][node.table["id"]]["side"]
    customer = side == "customer"
    code, name = ("code", "name") if customer else (side + "_code", side + "_name")
    kept, excluded, signs = [], {}, set()
    serial = None
    positions = node.table["metadata"]["column_positions"]
    for i, row in enumerate(body):
        v, evidence = row["values"], row["evidence"]
        if evidence["row_role"] == "ambiguous_summary":
            demand(i == len(body) - 1 and kept and normalized(v[code]) in {"total", "total:", "grand total"}
                   and not v[name] and not v.get(side + "_serial"),
                   "ambiguous", "The sales report has an unidentified summary or transaction")
            for key, issue in evidence["unavailable_fields"].items():
                col = get_column_letter(positions[node.mapping[key]])
                demand(key not in {code, name} and
                       issue["detail"].upper() == f"=SUM({col}{kept[0]['row']}:{col}{kept[-1]['row']})",
                       "ambiguous", "A summary formula does not cover the full observed detail interval")
            excluded["terminal_total"] = [row["row"]]
            continue
        demand(evidence["row_role"] == "detail" and not evidence["unavailable_fields"],
               "ambiguous", "Unproved row or formula in a sales report")
        for key in (code, name):
            value = ev.require_value(row, key)
            demand(isinstance(value, str) and value.strip() and value.strip() != "-",
                   "ambiguous", "The customer or item needs an observed text code and name")
        if not customer:
            amount = ev.number(ev.require_value(row, side))
            ev.number(ev.require_value(row, side + "_stock"))
            if side == "returns" and amount:
                signs.add(amount.is_signed())
                demand(len(signs) == 1, "ambiguous", "Mixed signs need a current return and reversal policy")
                demand(amount > 0 or rule["absolute"], "ambiguous",
                       "Negative returns require an explicit absolute return instruction")
            if side + "_serial" in v:
                number = ev.number(ev.require_value(row, side + "_serial"))
                demand(number == number.to_integral_value() and (serial is None or number == serial + 1),
                       "contradictory", "Repeated or incomplete sales export serial sequence")
                serial = number
        kept.append(row)
    demand(kept, "missing", "No current detail to compare in the declared sales report")
    currency = ev.currency_basis(kept)
    if customer or rule["bases"] == ["amount"]:
        demand(not currency or len(currency) == 1 and currency[0], "ambiguous",
               "A sales report has mixed or missing declared currencies")
    return kept, excluded, {**rule["sources"][node.table["id"]], "detail_count": len(kept),
                            "currency": list(currency)}


def _passes(sales, returns, rule, verify):
    threshold = Decimal(rule["points"])
    if verify:
        left, right = Fraction(returns) / Fraction(sales), Fraction(threshold) / 100
    else:
        with localcontext() as ctx:
            ctx.prec = max(2004, len(threshold.as_tuple().digits) + 1002)
            ctx.traps[Inexact] = True
            left, right = returns * 100, threshold * sales
    return left >= right if rule["operator"] == "ge" else left > right


def _check_percentage(value, base, amount, verify):
    """Screen a reported two-place percentage. The comparison uses the exact underlying ratio."""
    if verify:
        valid = abs(Fraction(value) - Fraction(amount) * 100 / Fraction(base)) <= Fraction(1, 200)
    else:
        with localcontext() as ctx:
            ctx.prec = 6500
            ctx.traps[Inexact] = True
            valid = abs(value * base - amount * 100) <= base * Decimal("0.005")
    demand(valid, "contradictory", "Reported percentage does not reconcile to the current positive sales amount")


def reconcile(rows, rule, sources, verify):
    """After scope, duplicate reconciliation and grouping, decide by exact cross products."""
    from . import execution as ev

    selected, omitted, conflicts, codes = [], defaultdict(list), [], set()
    customer = rule["grain"] == "customer"
    demand(sorted(s["side"] for s in sources) == (["customer"] if customer else ["returns", "sales"]),
           "ambiguous", "A return comparison requires one declared source per side and a single active office")
    dates = {s["side"]: s["date"] for s in sources}
    if not customer:
        demand(rule["bases"] != ["amount"] or sources[0]["currency"] == sources[1]["currency"],
               "ambiguous", "Sales and return amounts use different currency declarations")
        demand(rule["requested_day"] in {"sales_snapshot", dates["sales"]},
               "missing", "The printed closing stock date differs from the requested stock observation date")
    for row in rows:
        values = row["values"]
        if customer:
            demand(values["code"] not in codes, "contradictory", "Repeated customer identity in a performance export")
            codes.add(values["code"])
            for name in ("sales", "returns", "points", "breakage", "breakage_points", "due"):
                if values[name] == "-":
                    values[name] = None
                else:
                    ev.number(ev.require_value(row, name))
            if values["sales"] is None:
                omitted["sales_unreported"].append(row["refs"])
                continue
            if values["returns"] is None:
                demand(values["points"] is None, "contradictory", "Reported ratio without a return operand")
                omitted["returns_unreported"].append(row["refs"])
                continue
        else:
            if values["sales_code"] is None or values["returns_code"] is None:
                omitted["unmatched_code"].append(row["refs"])
                continue
            demand(values["sales_name"] == values["returns_name"], "contradictory",
                   "The same item code names different items across sales and returns")
            if dates["sales"] != dates["returns"] or ev.number(values["sales_stock"]) != ev.number(values["returns_stock"]):
                conflicts.append(row["refs"])
                values["sales_stock"] = None
                row["evidence"]["unavailable_fields"]["sales_stock"] = {
                    "category": "contradictory", "cell": "joined source rows",
                    "detail": "Sales and returns disagree on the closing quantity or observation date",
                }
        sales, returns = ev.number(values["sales"]), ev.number(values["returns"])
        if sales <= 0:
            omitted["nonpositive_sales"].append(row["refs"])
            continue
        if customer:
            demand(returns >= 0, "ambiguous", "Signed customer returns require an explicit sign convention")
            for amount, field in (("returns", "points"), ("breakage", "breakage_points")):
                if values[field] is not None:
                    _check_percentage(ev.number(values[field]), sales, ev.number(ev.require_value(row, amount)), verify)
        elif rule["absolute"]:
            returns = returns.copy_abs()
            values["returns"] = ev.decimal_string(returns)
        if _passes(sales, returns, rule, verify):
            selected.append(row)
        else:
            omitted["threshold"].append(row["refs"])
    demand(len(selected) + sum(map(len, omitted.values())) == len(rows),
           "input_integrity", "Missing return population accounting")
    return selected, {
        "population": len(rows), "compared_by": "numeric return amount over positive sales" if customer else rule["bases"][0],
        "excluded": dict(omitted), "selected_count": len(selected), "stock_dates": dates, "stock_exceptions": conflicts,
        "coverage": "Observed current period only. No completeness assertion for absent measures or unmatched codes.",
        "selection": "Exact unrounded amounts. Printed percentages are checked within half a hundredth of a point.",
    }
