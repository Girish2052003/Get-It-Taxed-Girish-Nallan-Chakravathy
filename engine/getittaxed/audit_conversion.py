"""Explicit, exact, field-local conversions in template-driven audits.

No live FX lookups, currency inference, implicit unit conversion or raw amount
relabeling. Physical units use exact defined factors; FX uses a dated observed
rate in the declared direction. The verifier uses the independent rational
evaluator and rechecks every pair, validity interval and source binding.
"""
from datetime import date
from decimal import Decimal
import re

FUNCTIONS = {"FX_CONVERT", "UNIT_CONVERT"}
# All factors are exact definitions relative to a base unit. Symbols are
# case-sensitive; in particular m (metre) and M (mega prefix) are not aliases.
UNITS = {
    "mg": ("mass", "0.000001"), "g": ("mass", "0.001"), "kg": ("mass", "1"),
    "t": ("mass", "1000"), "ug": ("mass", "0.000000001"), "µg": ("mass", "0.000000001"),
    "mm": ("length", "0.001"), "cm": ("length", "0.01"), "m": ("length", "1"),
    "km": ("length", "1000"), "in": ("length", "0.0254"), "ft": ("length", "0.3048"),
    "yd": ("length", "0.9144"), "mi": ("length", "1609.344"),
    "mL": ("volume", "0.001"), "L": ("volume", "1"), "m3": ("volume", "1000"),
    "cm3": ("volume", "0.001"), "s": ("time", "1"), "min": ("time", "60"),
    "h": ("time", "3600"), "d": ("time", "86400"),
    "mm2": ("area", "0.000001"), "cm2": ("area", "0.0001"), "m2": ("area", "1"),
    "km2": ("area", "1000000"), "ha": ("area", "10000"),
}
_CODE = re.compile(r"[A-Z]{3}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def validate_args(function, args):
    expected = 9 if function == "FX_CONVERT" else 3
    if (len(args) != expected or any(arg[0] != "variable" for arg in args[:-1])
            or args[-1][0] != "string"):
        raise ValueError(f"{function} needs {expected-1} explicit source fields and one quoted target unit")
    fields = tuple(arg[1] for arg in args[:-1])
    target = args[-1][1]
    if len(set(fields)) != len(fields):
        raise ValueError("A conversion requires distinct physical input roles")
    if function == "FX_CONVERT" and not _CODE.fullmatch(target):
        raise ValueError("FX conversion target must be an explicit uppercase three-letter currency code")
    if function == "UNIT_CONVERT" and target not in UNITS:
        raise ValueError("Unknown or unsupported target measurement unit")
    return function, fields, target


def _code(value):
    if not isinstance(value, str) or not _CODE.fullmatch(value):
        raise ValueError("A currency code must be an observed uppercase three-letter code")
    return value


def _date(value, independent):
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        raise ValueError("Conversion dates must be explicit ISO calendar days")
    if independent:
        y, m, d = map(int, value.split("-"))
        return date(y, m, d).toordinal()
    return date.fromisoformat(value)


def evaluate(ev, binding):
    function, fields, target = binding
    values = [ev.variables[field] for field in fields]
    if function == "FX_CONVERT":
        amount, source, rate, base, quote, event, start, end = values
        if _code(source) != _code(base) or _code(quote) != target:
            raise ValueError("Observed FX pair or rate direction differs from the requested conversion")
        day, first, last = [_date(v, ev.independent) for v in (event, start, end)]
        if not first <= day <= last:
            raise ValueError("The observed FX rate is outside its inclusive effective dates")
        number, factor = ev.number(amount), ev.number(rate)
        if factor.numerator <= 0 or source == target and factor.numerator != factor.denominator:
            raise ValueError("FX rate must be positive; a same-currency rate must equal one")
        return ev.arithmetic("*", number, factor)
    quantity, source = values
    if not isinstance(source, str) or source not in UNITS or UNITS[source][0] != UNITS[target][0]:
        raise ValueError("Measurement conversion needs observed compatible dimensions and units")
    a, b = UNITS[source][1], UNITS[target][1]
    if ev.independent:
        # Form a separate integer-ratio conversion from the exact factors.
        p, q = Decimal(a).as_integer_ratio()
        r, s = Decimal(b).as_integer_ratio()
        return ev.arithmetic("/", ev.arithmetic("*", ev.number(quantity), ev.number(p*s)), ev.number(q*r))
    return ev.arithmetic("/", ev.arithmetic("*", ev.number(quantity), ev.number(a)), ev.number(b))


def direct_binding(expression):
    from .expressions import _Parser
    parser = _Parser(expression)
    tree = parser.parse()
    if parser.items[parser.index][0] != "end":
        raise ValueError("Unexpected trailing conversion expression")
    if tree[0] == "call" and tree[1] in FUNCTIONS:
        return validate_args(tree[1], tree[2])
    return None


_TOKEN = re.compile(r"\b(?:FX_CONVERT|UNIT_CONVERT)\s*\(", re.I)
_CITED = re.compile(r'\b(FX_CONVERT|UNIT_CONVERT)\s*\(\s*((?:\[[^\[\]\r\n]+\]\s*,\s*)+)"([^"\r\n]+)"\s*\)', re.I)


def cites_conversion(text):
    return bool(_TOKEN.search(text))


def cited_bindings(text):
    result = set()
    for match in _CITED.finditer(text):
        fields = re.findall(r"\[([^\[\]\r\n]+)\]", match[2])
        result.add(validate_args(match[1].upper(), [("variable", field) for field in fields] + [("string", match[3])]))
    return result


def _fx_topology(node, binding):
    """The rate must be the direct dated right-side lookup, never a derived constant."""
    from .relation_schema import relation_specs
    _, fields, _ = binding
    amount, currency, rate, base, quote, event, start, end = fields
    join = node.get("input", {})
    window = join.get("as_of", {})
    if (join.get("type") != "join" or join.get("how") != "left"
            or join.get("cardinality") != "many_to_one"
            or not window.get("inclusive") or
            (window.get("event"), window.get("start"), window.get("end")) != (event, start, end)
            or not any(k == {"left": currency, "right": base, "type": "exact"} for k in join.get("on", []))):
        raise ValueError("FX conversion needs a complete left effective-dated many-to-one join on the explicit currency pair")
    for side, required in (("left", {amount, currency, event}), ("right", {rate, base, quote, start, end})):
        nodes = list(relation_specs(join.get(side)))
        leaves = [n for n in nodes if n.get("type") == "source"]
        if not leaves or any(n.get("type") not in {"source", "union"} for n in nodes) or any(
                not required <= set(n.get("fields", {})) for n in leaves):
            raise ValueError("FX amounts and rate evidence must bind to their own original joined source fields")


def verify_contract(task, cells):
    """Only direct relation projections may create converted values."""
    from .relation_schema import relation_specs
    op = task["operation"]
    actual, expected = set(), set()
    stages = list(relation_specs(op.get("relation")))
    for holder in [op, *stages]:
        items = [*holder.get("columns", []), *holder.get("measures", [])]
        if holder is op and op.get("expression"):
            items.append({"expression": op["expression"]})
        for item in items:
            expression = item.get("expression", "")
            if not cites_conversion(expression):
                continue
            binding = direct_binding(expression)
            if holder is op or holder.get("type") != "project" or not binding or item.get("unit"):
                raise ValueError("A conversion must be a named direct source projection, before reduction or output")
            if binding[0] == "FX_CONVERT":
                _fx_topology(holder, binding)
            actual.add(binding)
    for ref in task.get("requirement_refs", []):
        text = ref.get("text", "")
        if not cites_conversion(text):
            continue
        location = ref.get("instruction_id") or str(ref.get("cell", "")).upper()
        cell = cells.get((ref.get("sheet"), location), {})
        original = text if text in cell.get("instruction_texts", []) else cell.get("formula") or cell.get("value")
        if original is None or str(original) != text:
            raise ValueError("Conversion citation differs from the original template")
        cited = cited_bindings(text)
        if not cited:
            raise ValueError("A conversion requires complete explicit source fields and target in the current instruction")
        expected.update(cited)
    if not actual or actual != expected:
        raise ValueError("Converted operands, rate direction, dates or target differ from the current instruction")


def expression_guard(row, expression):
    """Do not combine converted and raw dimensions in untyped arithmetic."""
    from .expressions import inspect_expression
    from .execution import need
    if not row.get("conversion_basis"):
        return
    used = inspect_expression(expression)["variables"]
    need(not used.intersection(row["conversion_basis"]), "ambiguous",
         "Arithmetic on already converted fields requires a separate compatible-dimension expression contract")


def projection_basis(row, column):
    from .execution import need, observed_currencies, require_value
    if "field" in column:
        return row.get("conversion_basis", {}).get(column["field"])
    expression = column.get("expression", "")
    if not expression:
        return None
    expression_guard(row, expression)
    binding = direct_binding(expression) if cites_conversion(expression) else None
    if not binding:
        return None
    function, fields, target = binding
    need(not any(row.get("units", {}).get(field) for field in fields), "ambiguous",
         "Percentage-valued fields cannot be relabelled as physical or monetary conversion inputs")
    if function == "FX_CONVERT":
        original = observed_currencies(row)
        code = require_value(row, fields[1])
        need(not original or original == (code.casefold(),), "ambiguous",
             "FX operand contradicts the captured original currency basis")
        return {"kind": "currency", "unit": target}
    return {"kind": "measurement", "dimension": UNITS[target][0], "unit": target}


def reduction_basis(records, field):
    from .execution import need
    basis = [row.get("conversion_basis", {}).get(field) for row in records]
    known = next((value for value in basis if value is not None), None)
    if known is not None:
        need(all(value == known for value in basis), "ambiguous",
             "A reduction mixes converted and unconverted values or different target units")
    return known
