"""Secondary business KPIs for the already reconciled comparison populations.

Do not reopen inputs, invent missing events, total target rates, or convert an
unselected amount. All secondary measures share the comparison evidence IDs.
"""
from collections import Counter
from decimal import Decimal
from fractions import Fraction

from .analytics_input import decimal_value, missing
from .analytics_periods import checked, ratio, text


_COUNTS = (("invoice", "Distinct invoices"), ("customer", "Distinct customers"),
           ("product", "Distinct products"), ("area", "Distinct areas"),
           ("seller", "Distinct salespeople"), ("occasion", "Distinct visits"),
           ("transaction", "Distinct transactions"))


def _identity(rows, roles, role):
    keys = [roles[k] for k in ("company", "branch") if k in roles and k != role]
    if role in ("invoice", "occasion") and "customer" in roles:
        keys.append(roles["customer"])
    keys.append(roles[role])
    if any(missing(r.fields[k]) for r in rows for k in keys):
        return None
    primary = {tuple(r.fields[k] for k in keys) for r in rows}
    # Reconstruct the population in reverse using multiplicities, rather than
    # deriving another metric from the published count.
    independent = Counter(tuple(r.fields[k] for k in keys) for r in reversed(rows))
    if primary != independent.keys() or sum(independent.values()) != len(rows):
        raise ArithmeticError("Period business identity reconciliation failed")
    return Decimal(len(primary))


def _quantity(rows, name, separator, explicit):
    values = []
    for r in rows:
        raw = r.fields[name]
        value = decimal_value(raw, separator)
        if value is None:
            return None, "A quantity is missing or invalid."
        if not explicit and isinstance(raw, str) and ("." in raw or "," in raw):
            alternate = decimal_value(raw, "," if separator == "." else ".")
            if alternate is not None and alternate != value:
                return None, "An ambiguous quantity radix requires an explicit decimal separator."
        values.append(value)
    return checked(sum(values, Decimal(0)), sum((Fraction(v) for v in reversed(values)), Fraction(0))), None


def period_kpis(records, base, comparisons, group_windows, params, warnings):
    """Expand only observed comparison windows, without duplicating source evidence.

    Each output links to its overall or group comparison by period, dimension,
    group and missing_group. Empty periods and incomplete trailing open-day
    periods remain unavailable, even for counts. Distinct counts are not additive.
    """
    if not comparisons:
        return []
    places = params.get("places", 2)
    separator = params.get("decimal_separator", ".")
    roles = base.roles
    available = [("lines", "Observed lines")]
    available.extend((role, label) for role, label in _COUNTS if role in roles)
    if roles.get("quantity") in base.info["columns"]:
        available.append(("quantity", "Quantity"))
    by_ref = {r.ref: r for r in records}
    if len(by_ref) != len(records):
        raise ArithmeticError("Nonunique comparison source identity")
    limit = params.get("max_memory_mb", 256) * 1024 * 1024
    # Secondary display is optional when the full set cannot fit. Never
    # silently publish a truncated table or replace an unavailable value.
    pairs = len(comparisons) + len(group_windows or ())
    if pairs * len(available) * 2048 > limit // 4:
        warnings.append("Additional comparative KPIs exceed the memory budget. Narrow the scope or increase max_memory_mb. Primary comparisons remain available.")
        return []
    output = []
    for window in (*comparisons, *(group_windows or ())):
        members = []
        complete = []
        for side in ("current", "previous"):
            refs = window[side + "_evidence"]
            if len(set(refs)) != len(refs) or len(refs) != window[side + "_lines"]:
                raise ArithmeticError("Comparative KPI source membership differs")
            selected = [by_ref[ref] for ref in refs]
            members.append(selected)
            complete.append(bool(selected) and window[side] is not None)
        unit_name = roles.get("unit")
        units = {r.fields[unit_name] for rows in members for r in rows} if unit_name else set()
        compatible = not unit_name or (len(units) == 1 and not any(missing(u) for u in units))
        for kind, label in available:
            values, reasons = [], []
            for rows, present in zip(members, complete, strict=True):
                if not present:
                    value, reason = None, "No complete observed period."
                elif kind == "lines":
                    value, reason = Decimal(len(rows)), None
                elif kind == "quantity":
                    if compatible:
                        value, reason = _quantity(rows, roles[kind], separator, "decimal_separator" in params)
                    else:
                        value, reason = None, "Missing or incompatible quantity units across the compared periods."
                else:
                    value = _identity(rows, roles, kind)
                    reason = "Required scoped identity is missing." if value is None else None
                values.append(value)
                reasons.append(reason)
            current, previous = values
            delta = None if current is None or previous is None else checked(
                current - previous, Fraction(current) - Fraction(previous))
            output.append({
                "dimension": window.get("dimension"), "group": window.get("group"),
                "missing_group": window.get("missing_group"), "period": window["period"],
                "kpi": label, "current": text(current), "previous": text(previous),
                "difference": text(delta), "change_pct": ratio(delta, previous, places),
                "current_start": window["current_start"], "current_end": window["current_end"],
                "previous_start": window["previous_start"], "previous_end": window["previous_end"],
                "unit": (str(next(iter(units))) if kind == "quantity" and unit_name and compatible
                         else None if kind == "quantity" else "count"),
                "current_reason": reasons[0], "previous_reason": reasons[1],
                "evidence_basis": "Group comparison" if "dimension" in window else "Overall comparison",
            })
    if any(row["kpi"] == "Quantity" and row["unit"] is None for row in output) and not roles.get("unit"):
        warnings.append("Comparative quantities use the declared quantity field; no unit-of-measure column was supplied. Confirm a common unit.")
    return output
