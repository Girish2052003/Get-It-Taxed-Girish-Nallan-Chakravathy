"""Observed comparisons from scoped bill, batch, customer and order reports.

The source rates identify membership. A benchmark, sign and denominator for a
derived variance require separate authority. No such convention is implicit.
"""
import re
from collections import defaultdict
from fractions import Fraction
from itertools import groupby

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .invoice_reports import _day, _key, _layout, _scope
from . import order_reports
from .relation_schema import RelationError, demand, source_labels, validate_query_schema
from .source_scope import contains_identity, metadata_scope, normalized

_CAPTIONS = {
    "customer_margin": re.compile(
        r"(?:instances? (?:of|for)|show|report|list(?: of)?) "
        r"(?:customer[ -]wise sales?|sales? by customer|customers? with sales?) below cost(?: price)?"
        r"(?:\s*[-–—]\s*(?:need to )?(?:review|check|verify) "
        r"(?:(?:whether|if) (?:these|sales) are covered (?:under|by) (?:a )?claims? and "
        r"(?:we )?received (?:the )?)?(?:claims?|(?:claim )?(?:credit notes?|cn)))?\.?"),
    "bill": re.compile(
        r"(?:list(?: of)?|report|show) (?:items?\s*(?:wise|by item)\s*(?:&|and)\s*bill\s*wise |"
        r"items? (?:by|per) (?:bill|invoice) (?:with )?)"
        r"(?:selling|sales?) rate(?:s)? (?:below|less than) (?:both )?(?:the )?"
        r"(?:price to retailer|retail(?:er)? (?:rate|price)|ptr) and (?:the )?purchase (?:rate|price)\.?"),
    "batch": re.compile(
        r"(?:list(?: of)?|report|show) (?:same[ -]batch (?:items?|products?)|(?:items?|products?) "
        r"(?:in|of|from) the same batch) (?:with|having) (?:multiple|different|distinct) (?:rates|prices)\.?"),
}
_TITLES = {
    "customer_margin": {"grossprofitcustomerwise", "grossprofitbycustomer", "customergrossprofit",
                        "customerwisegrossprofit"},
    "order": {"lossoforder", "lossoforders", "ordershortfalls"},
    "bill": {"listofitemssoldbelowptr", "itemssoldbelowptr", "itemssoldbelowretailprice",
             "itemssoldbelowretailerrate", "itemssoldbelowpricetoretailer"},
    "batch": {"multirateitem", "multirateitems", "multipleitemrates", "multiplebatchrates", "multirateproducts"},
}
_COMMON = {
    "item": {"item", "itemname", "product", "productname"},
    "batch": {"batch", "batchno", "lot", "lotno"},
    "pack": {"pack", "packsize"},
    "quantity": {"quantity", "qty", "units"},
}
_FIELDS = {
    "customer_margin": {
        "code": {"code", "customercode", "customerid", "accountcode"},
        "customer": {"name", "customer", "customername", "partyname"},
        "quantity": {"quantity", "qty", "units"},
        "sale": {"sale", "sales", "saleamount", "salesamount", "saleamt"},
        "cost": {"cost", "costamount", "costamt"},
        "profit": {"gpamt", "grossprofit", "grossprofitamount"},
        "points": {"gp%", "grossprofit%", "grossprofitpercentage"},
    },
    "order": order_reports.FIELDS,
    "batch": {**_COMMON, "company": {"company", "manufacturer", "maker"}, "rate": {"rate", "price", "unitprice"}},
    "bill": {**_COMMON, "code": {"barcode", "code", "itemcode", "productcode"},
             "date": {"date", "salesdate", "invoicedate", "billdate"},
             "bill": {"salesbillno", "sbillno", "invoiceno", "billno", "invoicenumber"},
             "party": {"party", "partyname", "customer", "customername"},
             "sale": {"srate", "salerate", "salesrate", "sellingrate"},
             "purchase": {"prate", "purchaserate", "purchaseprice"},
             "retail": {"ptr", "pricetoretailer", "retailprice", "retailerrate"}},
}
_VARIATIONS = {
    "customer_margin": {},
    "order": {},
    "bill": {"unit_gap": {"variationperunit", "varianceperunit", "unitvariance"},
             "value_gap": {"variationinvalue", "valuevariation", "valuevariance"}},
    "batch": {"percent_gap": {"variation%", "variance%", "variationpercentage", "percentagevariation"}},
}
_PENDING = {
    "bill": "The benchmark and sign for the variation are absent. The retailer and purchase rates are separate measures.",
    "batch": "A percentage variation requires an explicit reference rate, sign and denominator.",
}
_NUMERIC = {"quantity", "rate", "sale", "purchase", "retail", "profit"} | order_reports.NUMERIC
_KEYS = ("company", "item", "pack", "batch")
_RATE = {"selling rate": "sale", "purchase rate": "purchase", "retail price": "retail",
         "retail rate": "retail"}
_OPERAND = "(" + "|".join(map(re.escape, _RATE)) + ")"
_VARIATION_HEADING = set().union(*_VARIATIONS["bill"].values(), *_VARIATIONS["batch"].values())
_SIGNED_BILL = re.compile(
    _CAPTIONS["bill"].pattern + r" variation per unit\s*=\s*" + _OPERAND + " minus " + _OPERAND
    + r"\. variation in value\s*=\s*quantity times variation per unit\.?"
)


def _difference(text):
    """A complete pair of signed declarations must name one observed benchmark."""
    clause = _SIGNED_BILL.fullmatch(normalized(text))
    if clause:
        left, right = map(_RATE.__getitem__, clause.groups())
        if (left == "sale") != (right == "sale"):
            return left, right


def _kind(text):
    if _difference(text):
        return "bill"
    return next((kind for kind, grammar in _CAPTIONS.items() if grammar.fullmatch(normalized(text))), None)


def cites_report(task):
    # A malformed or negated variation suffix must not bypass the comparison
    # guard by dropping its operation marker and becoming a generic table.
    return order_reports.cites_report(task) or any(
        _kind(ref["text"]) or _CAPTIONS["bill"].match(normalized(ref["text"]))
        for ref in task.get("requirement_refs", []))


def _bill_captions(cells, sheet):
    """Only independent current tables can have a separate signed convention."""
    entries = []
    for (name, loc), cell in cells.items():
        value = cell.get("formula") or cell.get("value")
        if name == sheet and cell.get("address") == loc and value is not None:
            entries.append(({"sheet": name, "cell": loc, "text": str(value)}, cell))
    return {req["refs"][0]["cell"] for req, intent, _ in discover(entries) if intent["comparison"] == "bill"}


def discover(entries):
    yield from order_reports.discover(entries)
    pages = defaultdict(lambda: defaultdict(list))
    for ref, cell in entries:
        if ref.get("cell"):
            row, col = coordinate_to_tuple(ref["cell"])
            pages[ref["sheet"]][row].append((col, ref, cell))
    for sheet, rows in pages.items():
        populated = sorted(rows)
        for first, header in zip(populated, populated[1:]):
            if len(rows[first]) != 1:
                continue
            _, caption, cell = rows[first][0]
            kind = _kind(caption["text"])
            if not kind or cell.get("formula"):
                continue
            labels = sorted(rows[header])
            keys = {key: role for role, choices in {**_FIELDS[kind], **_VARIATIONS[kind]}.items() for key in choices}
            roles = [keys.get(_key(ref["text"])) for _, ref, _ in labels]
            difference = _difference(caption["text"])
            if (None in roles or len(set(roles)) != len(roles) or not set(_FIELDS[kind]) <= set(roles)
                    or (difference and not set(_VARIATIONS[kind]) <= set(roles))
                    or any(record.get("formula") for _, _, record in labels)):
                continue
            origin = labels[0][0]
            requirement = {
                "sheet": sheet, "target": get_column_letter(origin) + str(header + 1), "refs": [caption],
                "metric": "table", "description": caption["text"],
                "output_columns": [{"heading": ref["text"], "role": "value", "refs": [ref],
                                    "column_offset": col - origin} for col, ref, _ in labels],
            }
            review = ("Observed bill lines only. The comparison tests rates, including reported zero quantities. "
                      "No purchase document reconciliation or positive sale volume is inferred."
                      if kind == "bill" else
                      "Observed batch prices only. A complete inventory of all transactions remains unproved.")
            if kind == "customer_margin":
                review = ("Observed customer totals with positive sales below cost only. "
                          "Returns, unreported customers and separate claims are not established.")
            if not difference and set(roles) & set(_VARIATIONS[kind]):
                review += " " + _PENDING[kind]
            yield requirement, {"kind": "observed_comparison", "comparison": kind, "roles": roles}, {
                "category": "ambiguous", "sheet": sheet, "cell": caption["cell"], "reason": review,
            }


def _closing_valuation(text):
    return re.fullmatch(r"(?:valuation of closing (?:stock|inventory)|closing (?:stock|inventory) valuation)",
                        normalized(text.replace("_", " ")))


def _valuation_exclusions(req, intent, tables, selected, candidates):
    """Distinguish a declared closing valuation from a period multi-rate register.

    Both can contain every requested physical field. A closing valuation
    alone cannot establish multiple observed rates during a period.
    Never infer a snapshot date, recast its quantities or rely on its filename.
    """
    citation = req["output_columns"][intent["roles"].index("rate")]["refs"][0]
    term = citation["text"].strip()
    positives = [(table["id"], text) for table in tables if table["id"] in selected
                 for text in source_labels(table, "preamble")
                 if _key(text) in _TITLES["batch"] and contains_identity(text, term)]
    if not positives:
        return []
    ident, title = positives[0]
    exclusions = []
    for table in tables:
        if table["id"] not in candidates:
            continue
        meta = table["metadata"]
        labels = source_labels(table, "preamble")
        # Demand affirmative evidence from the original preamble and header.
        # Generic stock lists, an undated export alone, or a filename cannot
        # rule out an additional rate partition.
        valuation = [s for s in labels if _closing_valuation(s)]
        header = (meta.get("header_candidate") or {}).get("values", [])
        if (len(valuation) != 1 or any(contains_identity(s, term) or re.search(
                r"\b(?:rates?|prices?)\b", normalized(s.replace("_", " "))) for s in labels)
                or any(len([v for v in row["values"] if v not in (None, "")]) != 1
                       for row in meta.get("preamble", []))
                or sum(_key(h) in {"value", "stockvalue", "inventoryvalue", "closingvalue"} for h in header) != 1
                or any(sum(_key(h) in _FIELDS["batch"][role] for h in header) != 1 for role in ("rate", "quantity"))):
            continue
        exclusions.append({
            "table_id": table["id"], "reason": "different_dataset", "requirement": citation,
            "selected": {"kind": "preamble", "table_id": ident, "value": title, "term": term},
            "candidate": {"kind": "preamble", "value": valuation[0]},
        })
    return exclusions


def _projection(req, intent):
    kind = intent["comparison"]
    difference = _difference(req["refs"][0]["text"]) if kind == "bill" else None
    formulas = {}
    if difference:
        left, right = difference
        unit = f"[variation_{left}]-[variation_{right}]"
        formulas = {"unit_gap": unit, "value_gap": f"[quantity]*({unit})"}
    columns = []
    for role, label in zip(intent["roles"], req["output_columns"]):
        title = label["heading"]
        if role in formulas:
            columns.append({"heading": title, "expression": formulas[role], "value_type": "decimal"})
        elif role in _VARIATIONS[kind]:
            columns.append({"heading": title, "unresolved": {
                "category": "ambiguous", "reason": _PENDING[kind], "requested_expression": title,
                "required_fields": ["rate"] if kind == "batch" else ["sale", "purchase", "retail"],
            }})
        else:
            columns.append({"heading": title, "field": role, "value_type": "decimal" if role in _NUMERIC else "text",
                            **({"unit": "percent_points"} if role == "points" else {})})
    return columns, difference


def compile_report(req, intent, inventory, scope):
    kind = intent["comparison"]
    if kind == "order":
        from .execution import number
        low, high = map(number, intent["bounds"])
        demand(0 < low < high < 100, "ambiguous", "A partial order range requires two percentages strictly between zero and one hundred")
    columns, difference = _projection(req, intent)
    inputs, offices = [], set()
    for table in inventory["tables"]:
        meta = table["metadata"]
        declarations = [s for row in meta.get("preamble", []) for s in row["values"]
                        if isinstance(s, str) and _key(s) in _TITLES[kind]]
        if not declarations:
            continue
        demand(len(declarations) == 1, "ambiguous", "Multiple declarations for one physical report")
        if kind == "batch":
            demand(not any(_closing_valuation(s) for s in source_labels(table, "preamble")), "ambiguous",
                   "A single export declares both closing valuation and multiple rates")
        evidence = _scope(table, scope, inventory)
        dimensions, _ = metadata_scope(table, evidence)
        office = normalized(dimensions["branch"])
        demand(office not in offices, "ambiguous", "Multiple competing exports for one office and period")
        offices.add(office)
        labels = (meta.get("header_candidate") or {}).get("values", [])
        positions = meta.get("column_positions", {})
        demand(labels and all(type(positions.get(col)) is int and positions[col] >= 1 for col in table["columns"]),
               "ambiguous", "The comparison requires captured physical column headings")
        fields = {}
        for role, names in _FIELDS[kind].items():
            matches = [col for col in table["columns"] if positions[col] <= len(labels)
                       and _key(labels[positions[col] - 1]) in names]
            demand(len(matches) == 1, "ambiguous" if matches else "missing",
                   f"Exactly one observed {role} field is required in each comparison export")
            fields[role] = matches[0]
        if difference:
            # Keep original observed rates separate from the calculation operands.
            fields.update({"variation_" + field: fields[field] for field in difference})
        inputs.append({"type": "source", "table_id": table["id"], "fields": fields, "scope_fields": {},
                       "scope_evidence": evidence, "header": _layout(table, req["output_columns"][0]["refs"][0])})
    demand(inputs, "missing", "No current export establishes the requested population")
    op = {"type": "table", "observed_comparison": kind, "partial_output_contract": 1,
          **({"order_loss_bounds": intent["bounds"]} if kind == "order" else {}),
          "columns": columns, "column_offsets": [h["column_offset"] for h in req["output_columns"]],
          "include_headers": False, "relation": inputs[0] if len(inputs) == 1 else {"type": "union", "inputs": inputs}}
    # Check before emitting a compiled task. Unproved partitions must block this
    # comparison without invalidating the structural plan for unrelated tasks.
    try:
        validate_query_schema(op, inventory)
    except RelationError as exc:
        candidates = set(getattr(exc, "candidate_ids", []))
        if kind != "batch" or not candidates:
            raise
        exclusions = _valuation_exclusions(req, intent, inventory["tables"], {i["table_id"] for i in inputs}, candidates)
        if not exclusions:
            raise
        op["population_exclusions"] = exclusions
        validate_query_schema(op, inventory)
    return op


def check_grounding(task, cells, context):
    found = []
    for ref in task["requirement_refs"]:
        record = cells.get((ref["sheet"], ref.get("cell")), {})
        demand(not record.get("formula") and str(record.get("value")) == ref["text"],
               "ungrounded_requirement", "Changed comparison caption or heading")
        found.append((ref, record))
    reports = list(discover(found))
    demand(len(reports) == 1, "ungrounded_requirement", "A comparison requires its current caption and headings")
    req, intent, _ = reports[0]
    op = task["operation"]
    demand(task["kind"] == "table" and req["sheet"] == task["sheet"] and req["target"] == task["target"]
           and intent["comparison"] == op.get("observed_comparison")
           and intent.get("bounds") == op.get("order_loss_bounds"),
           "ungrounded_requirement", "Changed comparison or target")
    start = coordinate_to_tuple(req["refs"][0]["cell"])[0]
    stop = coordinate_to_tuple(req["target"])[0]
    cited = {ref["cell"] for ref, _ in found}
    if intent["comparison"] == "bill":
        columns, difference = _projection(req, intent)
        demand(columns == op.get("columns"), "ungrounded_requirement",
               "Changed bill variation, benchmark, sign or observed field")
        if difference:
            # A second instruction outside the declaration cannot override it.
            independent = None
            for (sheet, loc), cell in cells.items():
                if sheet != task["sheet"]:
                    continue
                for note in cell.get("instruction_texts", []):
                    demand(not re.search(r"\b(?:variance|variation)\b", normalized(note)),
                           "ungrounded_requirement", "A note may conflict with the bill variation instruction")
                text = cell.get("value")
                if loc not in cited and isinstance(text, str) and re.search(r"\b(?:variance|variation)\b", normalized(text)):
                    if _key(text) in _VARIATION_HEADING:
                        continue
                    if independent is None:
                        independent = _bill_captions(cells, sheet)
                    demand(loc in independent, "ungrounded_requirement",
                           "Conflicting or separate bill variation instruction")
    for (sheet, loc), cell in cells.items():
        if (sheet == task["sheet"] and loc not in cited and cell.get("address") == loc
                and (cell.get("formula") or cell.get("value") is not None)
                and start <= coordinate_to_tuple(loc)[0] < stop):
            demand(False, "ungrounded_requirement", "An intervening instruction or heading is missing")
    if context is not None and "inventory" in context:
        demand(compile_report(req, intent, context["inventory"], context["scope"]) == op,
               "ungrounded_requirement", "Changed report field, order, scope or source population")


def records(body, kind, period):
    """Separate explicitly merged manufacturer labels from all actual detail."""
    from . import execution as ev

    detail, sections = [], []
    for row in body:
        evidence, values = row["evidence"], row["values"]
        role = evidence["row_role"]
        if role == "ambiguous_section" and kind == "bill":
            populated = [v for v in values.values() if v not in (None, "")]
            marker = (re.fullmatch(r"(?:company|manufacturer)\s*:\s*(.+)", str(populated[0]).strip(), re.I)
                      if len(populated) == 1 else None)
            demand(marker and evidence.get("section_candidate") and not evidence["unavailable_fields"]
                   and (sections and sections[-1]["members"] or not sections and not detail),
                   "ambiguous", "An incomplete bill item or unproved company section cannot be discarded")
            sections.append({"row": row["row"], "company": marker[1].strip(), "members": []})
            continue
        demand(role == "detail" and not evidence["unavailable_fields"], "ambiguous",
               "A price detail field or source row role could not be established")
        for field in _FIELDS[kind]:
            value = ev.require_value(row, field)
            if field in _NUMERIC:
                ev.number(value)
            else:
                demand(isinstance(value, str) and value.strip() not in {"", "-"}, "missing",
                       f"The observed price comparison needs a valid {field}")
        if kind == "bill":
            day = _day(values["date"], period)
            demand(period["start"] <= day <= period["end"], "contradictory", "Bill date outside the report period")
            if sections:
                # A section is part of the duplicate identity even though the
                # template does not request it as a separate output column.
                values["manufacturer"] = sections[-1]["company"]
                sections[-1]["members"].append(row["row"])
        detail.append(row)
    demand(detail and (not sections or sections[-1]["members"]), "missing", "Empty price population or company section")
    return detail, {"company_section": [s["row"] for s in sections]}, {"detail_count": len(detail), "sections": sections}


def _batch_membership(rows, verify):
    from . import execution as ev

    def identity(row):
        return tuple(row["values"][key] for key in _KEYS)

    if verify:
        # Sort by exact text keys and compare endpoints in rational arithmetic.
        groups = {}
        for key, group in groupby(sorted(rows, key=identity), identity):
            prices = sorted(Fraction(ev.number(r["values"]["rate"])) for r in group)
            groups[key] = prices[0] != prices[-1]
    else:
        rates = defaultdict(set)
        for row in rows:
            rates[identity(row)].add(ev.number(row["values"]["rate"]))
        groups = {key: len(prices) > 1 for key, prices in rates.items()}
    return [groups[identity(row)] for row in rows], {"batch_groups": len(groups), "different_rate_groups": sum(groups.values())}


def reconcile(rows, kind, sources, verify):
    """Test exact rate membership on the complete scoped and deduplicated population."""
    from . import execution as ev

    demand(len(sources) == 1, "ambiguous", "Compare rates separately for each active office")
    currency = ev.currency_basis(rows)
    demand(not currency or len(currency) == 1 and currency[0], "ambiguous",
           "The price report has mixed or missing declared currencies")
    if kind == "bill":
        membership, info = [], {}
        for row in rows:
            sold, purchase, retail = [ev.number(row["values"][field]) for field in ("sale", "purchase", "retail")]
            if verify:
                membership.append(Fraction(sold) < min(Fraction(purchase), Fraction(retail)))
            else:
                membership.append(sold < purchase and sold < retail)
    else:
        membership, info = _batch_membership(rows, verify)
    selected, excluded, nonpositive = [], [], []
    for row, included in zip(rows, membership):
        if included:
            selected.append(row)
            if ev.number(row["values"]["quantity"]) <= 0:
                nonpositive.append(row["refs"])
        else:
            excluded.append(row["refs"])
    demand(len(selected) + len(excluded) == len(rows), "input_integrity", "Price population does not reconcile")
    return selected, {**info, "observed_count": len(rows), "selected_count": len(selected), "excluded": excluded,
                      "selected_nonpositive_quantities": nonpositive,
                      "coverage": "Observed rates only. No unreported variation convention is supplied."}


def variation_operands(rows, inputs, files, verify):
    """Prove fixed-scale OOXML identities after applying the original rate tests.

    The output rate fields and all decisions about row identity and membership
    keep the original operands. Only the two variation aliases can change.
    """
    from pathlib import Path
    from . import execution as ev
    from .number_formats import SnapshotNumberFormats
    from .observed_precision import fixed_equivalence
    from .workbooks import inspect_template

    source, = [item for item in inputs if item["metadata_applies"]]
    fields = source["fields"]
    rates = sorted(field for field in ("sale", "retail", "purchase") if "variation_" + field in fields)
    demand("sale" in rates and len(rates) == 2 and all(fields["variation_" + k] == fields[k] for k in rates),
           "input_integrity", "Variation operands do not match the observed rate columns")
    proofs = []
    receipt = {"source_id": source["id"], "rate_fields": rates, "binary64_equivalences": proofs,
               "rule": "Use observed rates unless a unique fixed-scale equivalent preserves the signed inequality."}
    file = files[source["path"]]
    fmt = file.get("detected_format", Path(file["path"]).suffix.lower())
    if not rows or fmt not in {".xlsx", ".xlsm", ".xltx", ".xltm"}:
        return receipt
    book = inspect_template(file["snapshot_path"])
    demand(book["sha256"] == source["sha256"] == file["sha256"], "input_integrity", "Changed bill snapshot")
    sheets = [s for s in book["sheets"] if s["name"] == source["sheet"]]
    demand(len(sheets) == 1, "input_integrity", "Missing or ambiguous bill worksheet")
    formats = SnapshotNumberFormats(sheets[0], book["metadata"]["number_formats"])
    columns = {key: get_column_letter(source["column_positions"][fields[key]]) for key in rates}
    benchmark = next(k for k in rates if k != "sale")
    for row in rows:
        proposed, changes = {}, []
        for field in rates:
            addr = columns[field] + str(row["row"])
            actual = formats.cells.get(addr, {})
            value = ev.number(ev.require_value(row, field))
            raw = actual.get("value")
            demand(not actual.get("formula") and raw is not None and ev.number(raw) == value
                   and ev.number(ev.require_value(row, "variation_" + field)) == value,
                   "input_integrity", "The captured variation operand differs from its physical bill rate")
            proposed[field] = value
            style = formats.fields(addr)
            if actual["data_type"] != "n" or formats.overrides or style["number_format_status"] != "resolved":
                continue
            proof = fixed_equivalence(raw, style["number_format"], verify=verify)
            if proof:
                proposed[field] = ev.number(proof["fixed_decimal"])
                changes.append({"field": field, "cell": addr, **proof})
        if changes and proposed["sale"] < proposed[benchmark]:
            for change in changes:
                row["values"]["variation_" + change["field"]] = change["fixed_decimal"]
            proofs.extend(changes)
    return receipt
