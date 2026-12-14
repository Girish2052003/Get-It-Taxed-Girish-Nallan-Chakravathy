"""Reconcile current customer-grain profit exports without using formula caches."""
from fractions import Fraction
import re

from .relation_schema import demand
from .source_scope import normalized


def _binary64(value):
    """Encode the exact nearest normal binary64 grid point with integers only."""
    absolute = abs(value)
    exponent = absolute.numerator.bit_length() - absolute.denominator.bit_length()
    if absolute < Fraction(2) ** exponent:
        exponent -= 1
    demand(-1022 <= exponent <= 1023, "unsupported", "Customer amount is outside normal binary64 range")
    step = Fraction(2) ** (exponent - 52)
    nearest = round(value / step) * step  # Fraction uses exact half-even for IEEE ties.
    demand(abs(nearest) < 2**1024, "unsupported", "Customer amount overflows binary64")
    return nearest, step


def _source_reader(node, path, observations):
    """Only numeric cells with a fixed decimal source format establish precision."""
    from openpyxl.utils.cell import get_column_letter
    from . import execution as ev
    from .number_formats import SnapshotNumberFormats
    from .workbooks import inspect_template

    template = inspect_template(path)
    demand(template["sha256"] == node.table["sha256"], "input_integrity", "Changed customer snapshot")
    sheet, = [s for s in template["sheets"] if s["name"] == node.table["sheet"]]
    styles = SnapshotNumberFormats(sheet, template["metadata"]["number_formats"])
    demand(not styles.overrides, "ambiguous", "Customer number formats have conditional overrides")
    positions = node.table["metadata"]["column_positions"]
    columns = {key: get_column_letter(positions[column]) for key, column in node.mapping.items()}

    def read(row, field):
        literal = Fraction(ev.number(ev.require_value(row, field)))
        address = columns[field] + str(row["row"])
        fields = styles.fields(address)
        fmt = fields.get("number_format")
        demand(fields["number_format_status"] == "resolved" and fmt and
               (fmt == "General" or re.fullmatch(r"0(?:\.0+)?", fmt)),
               "unsupported", "A customer source amount has scaling or an unproved numeric format")
        if fmt == "General":
            return literal, None
        places = len(fmt.partition(".")[2])
        quantum = Fraction(1, 10 ** places)
        if styles.cells[address].get("data_type") != "n":
            # A printed decimal in a fixed-format cell may carry its own
            # explicit scale. Text never receives a binary equivalence.
            text = str(row["values"][field])
            if not places or not re.fullmatch(rf"-?[0-9]+\.[0-9]{{{places}}}", text):
                return literal, None
            return literal, quantum
        displayed = round(literal / quantum) * quantum
        if literal != displayed:
            # Printed precision alone cannot authorize an adjustment. Prove that
            # both literals encode the identical stored number, with a unique
            # decimal at the source precision. Never change the output value.
            stored, step = _binary64(literal)
            demand(displayed and step < quantum and stored == _binary64(displayed)[0],
                   "contradictory", "Hidden digits are not a serialization of the displayed amount")
            observations.append({"cell": address, "stored": str(literal), "displayed": str(displayed),
                                 "format": fmt, "common_binary64": str(stored)})
        return displayed, quantum
    return read


def _check_points(profit, sale, points, quantum, verify):
    # No rounding allowance without a declared scale. An exact tie at
    # a declared source precision needs a separate rounding instruction.
    if verify:
        difference = abs(points - 100 * profit / sale)
        matches = not difference or quantum is not None and 2 * difference < quantum
    else:
        residual = abs(points * sale - 100 * profit)
        matches = not residual or quantum is not None and 2 * residual < quantum * sale
    demand(matches, "contradictory", "Gross profit percentage does not reconcile to positive sales")


def _footer(row, detail, verify, read, sale, profit):
    """Recognize only a terminal total with proven same-column full ranges."""
    values, unavailable = row["values"], row["evidence"]["unavailable_fields"]
    demand(detail and normalized(values["code"]) in {"total", "total:", "grand total"}
           and values["customer"] in (None, "") and values["quantity"] in (None, "")
           and set(unavailable) == {"sale", "cost", "profit"},
           "ambiguous", "Customer total is incomplete or could be a customer record")
    start, stop = detail[0]["row"], row["row"] - 1
    demand(len(detail) == stop - start + 1 and detail[-1]["row"] == stop,
           "ambiguous", "Customer totals require contiguous detail")
    for field in ("sale", "cost", "profit"):
        formula = unavailable[field]
        column = re.fullmatch(r"([A-Z]+)" + str(row["row"]), formula["cell"])
        demand(column and re.fullmatch(
                   rf"=SUM\(\$?{column[1]}\$?{start}:\$?{column[1]}\$?{stop}\)", formula["detail"], re.I),
               "ambiguous", "Customer total formula does not cover the full observed column")
    demand(sale > 0, "ambiguous", "A summary percentage needs positive total sales")
    _check_points(profit, sale, *read(row, "points"), verify)


def records(body, verify, node, source):
    from . import execution as ev

    demand(body, "missing", "No customer gross profit observations")
    footer = body[-1] if body[-1]["evidence"]["row_role"] == "ambiguous_summary" else None
    detail = body[:-1] if footer else body
    demand(detail, "missing", "No customer gross profit detail")
    observations = []
    read = _source_reader(node, source["snapshot_path"], observations)
    total_sales = total_profit = Fraction(0)
    for row in detail:
        evidence = row["evidence"]
        demand(evidence["row_role"] == "detail" and not evidence["unavailable_fields"],
               "ambiguous", "Unproved customer detail or calculation")
        for key in ("code", "customer"):
            value = ev.require_value(row, key)
            demand(isinstance(value, str) and value.strip() not in {"", "-"},
                   "missing", "Customer code and name must be present")
        sale, cost, profit = (read(row, key)[0] for key in ("sale", "cost", "profit"))
        points, precision = read(row, "points")
        read(row, "quantity")
        demand(profit + cost == sale if verify else sale - cost == profit,
               "contradictory", "Customer profit does not match sale less cost")
        quoted_sale, quoted_cost = (ev.number(row["values"][key]) for key in ("sale", "cost"))
        demand((0 < sale < cost) == (0 < quoted_sale < quoted_cost),
               "ambiguous", "Displayed and stored amounts disagree about the below-cost population")
        if sale > 0:
            demand(profit * points >= 0, "contradictory", "Customer profit rate has the wrong sign")
            _check_points(profit, sale, points, precision, verify)
        total_sales += sale
        total_profit += profit
    if footer:
        _footer(footer, detail, verify, read, total_sales, total_profit)
    return detail, {"terminal_total": [footer["row"]] if footer else []}, {
        "customer_rows": len(detail), "binary64_equivalences": observations,
        "amount_rule": "Exact at declared source precision after proven binary64 identity. Original values retained.",
        "rate_rule": "Percentage points on positive sales. Strict nearest declared decimal, exact otherwise.",
        "summary_reconstructed": bool(footer),
    }


def reconcile(rows, verify):
    from . import execution as ev

    currency = ev.currency_basis(rows)
    demand(not currency or len(currency) == 1 and currency[0], "ambiguous",
           "Customer report has mixed or missing declared currencies")
    codes, selected, excluded, nonpositive = set(), [], [], []
    for row in rows:
        code = normalized(row["values"]["code"])
        demand(code not in codes, "contradictory", "Conflicting customer totals for the same office and code")
        codes.add(code)
        sale, cost = (ev.number(row["values"][field]) for field in ("sale", "cost"))
        below = (0 < Fraction(sale) and Fraction(cost) - Fraction(sale) > 0) if verify else 0 < sale < cost
        if below:
            selected.append(row)
        elif sale <= 0:
            nonpositive.append(row["refs"])
        else:
            excluded.append(row["refs"])
    return selected, {"observed_customers": len(codes), "selected_count": len(selected),
                      "not_below_cost": excluded, "nonpositive_sales": nonpositive}
