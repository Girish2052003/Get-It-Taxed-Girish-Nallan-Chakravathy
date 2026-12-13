"""Checked long-form data, exchange-rate application, pivots and ranked views."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction
import re

from .analytics_input import Record, decimal_value, normalize, resolve, roles_for
from .analytics_periods import checked, text, total


def unpivot(tables, params):
    fields = params.get("unpivot")
    if fields is None:
        return
    if (not isinstance(fields, list) or not fields or any(not isinstance(f, str) or not f for f in fields)
            or len(fields) != len(set(fields))):
        raise ValueError("unpivot needs a list of unique source field names")
    if params.get("metric") and normalize(params["metric"]) != "value":
        raise ValueError("The unpivoted measure is Value. Other fields would be repeated.")
    timed = all(re.fullmatch(r"[0-9]{4}(?:-[0-9]{2})?", key) for key in fields)
    if timed and len({len(key) for key in fields}) != 1:
        raise ValueError("Do not mix months and years in the unpivot selection")
    affected = 0
    for table in tables:
        present = set(table.columns).intersection(fields)
        if not present:
            continue
        if present != set(fields):
            raise ValueError("The selected unpivot fields are missing in a partition")
        kept = [c for c in table.columns if c not in fields]
        generated = ["Category", "Value"] + (["Period"] if timed else [])
        if any(normalize(c) in {normalize(g) for g in generated} for c in kept):
            raise ValueError("Unpivot would overwrite an existing Category, Value or Period")
        if timed and "date" in table.roles:
            raise ValueError("The source and unpivot headings both define dates. Choose a single time basis.")
        inherited = [role for role in ("amount", "quantity", "cost", "returns", "return_qty", "target")
                     if table.roles.get(role) in kept]
        if inherited:
            raise ValueError("Unpivot would multiply another measure. Include those measures or remove them first.")
        positions = dict(table.info["positions"])
        if not positions:
            positions = {c: index for index, c in enumerate(table.columns, 1)}
        output = []
        for original in table.records:
            keys = {c: original.fields[c] for c in kept}
            for c in fields:
                fields_out = {**keys, "Category": c, "Value": original.fields[c]}
                if timed:
                    stamp = c + ("-01-01" if len(c) == 4 else "-01")
                    fields_out["Period"] = date.fromisoformat(stamp).isoformat()
                output.append(Record(f"{original.ref}:{positions[c]}", fields_out))
        if (len(output) != len(table.records) * len(fields) or len({r.ref for r in output}) != len(output)):
            raise ArithmeticError("Unpivot cell coverage failed")
        for i, c in enumerate(fields):
            for src, dst in zip(table.records, output[i::len(fields)], strict=True):
                if (dst.fields["Value"] != src.fields[c] or dst.fields["Category"] != c or
                        dst.ref != f"{src.ref}:{positions[c]}"):
                    raise ArithmeticError("Unpivot value or coordinate changed")
        table.info["unpivot"] = {"fields": fields, "positions": positions, "result_rows": len(output),
                                 "reference": "source:row:column (one based)"}
        table.columns, table.records = kept + generated, output
        table.roles = roles_for(table.columns, params.get("roles", {}))
        affected += 1
    if not affected:
        raise ValueError("No current table contains the requested unpivot fields")


def currency_conversion(records, roles, metric, params):
    target = params.get("currency_to")
    quotes = params.get("exchange_rates")
    if not target and quotes is None:
        return []
    if (not isinstance(target, str) or not target.strip() or target.strip() != target or
            not isinstance(quotes, list) or not quotes or "currency" not in roles or "date" not in roles):
        raise ValueError("Currency conversion requires currency, date, currency_to and dated exchange_rates")
    if any(roles.get(key) == metric for key in ("quantity", "return_qty", "unit", "date", "currency")):
        raise ValueError("Choose a monetary measure for conversion")
    lookup = {}
    for number, quote in enumerate(quotes, 1):
        if (not isinstance(quote, dict) or set(quote) != {"from", "to", "rate", "date"} or
                not all(isinstance(v, str) and v and v == v.strip() for v in quote.values())):
            raise ValueError("Each rate requires from, to, ISO date and rate as exact text")
        effective = date.fromisoformat(quote["date"])
        rate = decimal_value(quote["rate"])
        key = (quote["from"], quote["to"], effective)
        if (quote["from"] == quote["to"] or quote["to"] != target or rate is None
                or rate <= 0 or key in lookup or effective.isoformat() != quote["date"]):
            raise ValueError("Invalid direction, nonpositive rate or duplicate dated currency pair")
        lookup[key] = (number, rate)
    applied = []
    for r in records:
        source = r.fields[roles["currency"]]
        amount = r.amount
        if source == target:
            quote_ref, rate = None, Decimal(1)
        elif r.precision in ("year", "month"):
            raise ValueError("Dated exchange rates require a transaction date. A whole month or year is insufficient.")
        elif (source, target, r.when) in lookup:
            quote_ref, rate = lookup[(source, target, r.when)]
        else:
            raise ValueError(f"{r.ref}: no direct exchange rate effective on the transaction date")
        r.amount = checked(amount * rate, Fraction(amount) * Fraction(rate))
        applied.append({"ref": r.ref, "from": source, "to": target, "date": r.when.isoformat(),
                        "rate_number": quote_ref, "rate": text(rate), "original": text(amount),
                        "converted": text(r.amount)})
    return applied


def pivot(records, dimensions, columns, params, grand):
    if not params.get("pivot"):
        return [], {}
    if not params.get("dimension") or len(dimensions) != 1:
        raise ValueError("Choose a row dimension for the pivot")
    row_field, col_field = dimensions[0], resolve(columns, params["pivot"])
    if row_field == col_field:
        raise ValueError("Choose different row and column fields")
    cells, vertical, horizontal = defaultdict(list), defaultdict(Fraction), defaultdict(Fraction)
    for record in records:
        x, y = record.fields[row_field], record.fields[col_field]
        cells[x, y].append(record)
    # Independent row and column reductions do not consume pivot values.
    for record in reversed(records):
        horizontal[record.fields[row_field]] += Fraction(record.amount)
        vertical[record.fields[col_field]] += Fraction(record.amount)
    rows, cols = defaultdict(Decimal), defaultdict(Decimal)
    result = []
    for (x, y), population in cells.items():
        amount = total(population)
        rows[x] += amount
        cols[y] += amount
        result.append({"row": x, "column": y, "lines": len(population), "value": text(amount),
                       "evidence": [r.ref for r in population]})
    if (rows != horizontal or cols != vertical or sum(rows.values()) != grand or sum(cols.values()) != grand
            or sum(cell["lines"] for cell in result) != len(records)):
        raise ArithmeticError("Pivot row or column reconciliation failed")
    # Keep a sparse matrix, never insert zero for an unobserved combination.
    def margins(axis):
        return [{"group": k, "value": text(v)} for k, v in axis.items()]
    return result, {"row_field": row_field, "column_field": col_field, "rows": margins(rows),
                    "columns": margins(cols), "total": text(grand), "missing": "unobserved"}


def ranked(rows, params):
    limit = params.get("rank_limit")
    if limit is None:
        return rows, []
    direction = params.get("rank_direction", "top")
    ties = params.get("include_ties", True)
    if type(limit) is not int or limit < 1 or direction not in ("top", "bottom") or type(ties) is not bool:
        raise ValueError("Choose a positive rank_limit, top or bottom, and a Boolean include_ties")
    by_dim = defaultdict(list)
    for row in rows:
        by_dim[row["dimension"]].append(row)
    if not by_dim:
        raise ValueError("Ranking needs at least one grouping dimension")
    report, details = [], []
    for field, groups in by_dim.items():
        sign = -1 if direction == "top" else 1
        ordered = sorted(groups, key=lambda g: (sign*Decimal(g["value"]), g["group"], g["missing_group"]))
        boundary = Decimal(ordered[min(limit, len(ordered))-1]["value"])
        prior, rank = None, 0
        chosen = []
        for position, row in enumerate(ordered, 1):
            value = Decimal(row["value"])
            if position > limit and not (ties and value == boundary):
                break
            if position == 1 or value != prior:
                rank = position
            prior = value
            chosen.append({**row, "rank": rank})
        included = sum(Decimal(g["value"]) for g in chosen)
        excluded = sum((Decimal(g["value"]) for g in ordered[len(chosen):]), Decimal(0))
        checked(included + excluded, sum(Fraction(g["value"]) for g in groups))
        report.extend(chosen)
        details.append({"dimension": field, "direction": direction, "limit": limit, "include_ties": ties,
                        "tie_breaker": "group text, then missing status", "boundary": text(boundary),
                        "groups_shown": len(chosen), "groups_omitted": len(groups)-len(chosen),
                        "shown_total": text(included), "omitted_total": text(excluded)})
    return report, details
