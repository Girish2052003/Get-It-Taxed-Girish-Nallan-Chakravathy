"""Explicit percentage units and literals, separate from financial thresholds."""

from decimal import Decimal, InvalidOperation
import re


UNITS = {"fraction", "percent_points"}
_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?"
_SUFFIX = r"(?:%|percent(?:age)?\b|per\s+cent\b)"
_LITERAL = re.compile(r"(" + _NUMBER + r")\s*" + _SUFFIX, re.I)
_CITATION = re.compile(r"(?<![\w.])(" + _NUMBER + r")\s*" + _SUFFIX, re.I)
_WORD = re.compile(r"%|\bpercent(?:age)?\b|\bper\s+cent\b", re.I)


class PercentageError(ValueError):
    category = "ambiguous"


def checked_unit(declared, inferred=None):
    for unit in (declared, inferred):
        if unit is not None and (not isinstance(unit, str) or unit not in UNITS):
            raise PercentageError("Percentage units must be fraction or percent_points")
    if declared is not None and inferred is not None and declared != inferred:
        raise PercentageError("Declared percentage unit contradicts its calculated input")
    return declared if declared is not None else inferred


def _decimal(value):
    if type(value) not in (str, int, Decimal):
        raise PercentageError("A percentage needs an observed exact numeric value")
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise PercentageError("Invalid percentage number") from exc
    if not number.is_finite() or len(number.as_tuple().digits) > 1000 or abs(number.as_tuple().exponent) > 1000:
        raise PercentageError("Nonfinite or oversized percentage")
    return number


def _fraction(points):
    number = _decimal(points)
    sign, digits, exponent = number.as_tuple()
    # Construct the exact decimal coefficient/scale directly. Decimal division
    # or scaleb under an ambient low-precision context could round a threshold.
    return Decimal((sign, digits, exponent - 2))


def percentage_literal(value):
    if not isinstance(value, str) or not (match := _LITERAL.fullmatch(value.strip())):
        raise PercentageError("A percentage threshold needs an explicit literal such as 25%")
    return _fraction(match.group(1))


def percentage_operand(value, unit=None):
    checked_unit(unit)
    if isinstance(value, str) and _LITERAL.fullmatch(value.strip()):
        return percentage_literal(value)
    return _fraction(value) if unit == "percent_points" else _decimal(value)


def cited_percentage_values(text):
    return {_fraction(match.group(1)) for match in _CITATION.finditer(str(text))}


def percentage_occurrences(text):
    """Original positions keep an independently cited comparator tied to its unit."""
    return [(match.start(), match.end(), _fraction(match.group(1)))
            for match in _CITATION.finditer(str(text))]


def has_percentage_word(text):
    return bool(_WORD.search(str(text)))


def infer_expression_unit(expression, input_units=None):
    """Infer known unit-preserving operations; refuse opaque typed transformations.

    Untyped source arithmetic remains untyped until its current plan declares
    units. A known percentage-point result cannot be relabelled as a fraction.
    """
    from .expressions import _Parser

    units = input_units or {}
    for unit in units.values():
        checked_unit(unit)
    parser = _Parser(expression)
    tree = parser.parse()
    if parser.items[parser.index][0] != "end":
        raise PercentageError("Unexpected trailing expression tokens")

    def consistent(values):
        known = {value for value in values if value is not None}
        if len(known) > 1:
            raise PercentageError("Expression combines incompatible percentage units")
        return next(iter(known), None)

    def walk(node):
        kind, value = node[:2]
        if kind == "variable":
            return units.get(value)
        if kind in ("number", "string", "bool"):
            return None
        if kind == "unary":
            inner = walk(node[2])
            if value == "%":
                if inner == "fraction":
                    raise PercentageError("Repeated percentage scaling requires an explicit current unit interpretation")
                return "fraction"
            return inner
        if kind == "binary":
            left, right = walk(node[2]), walk(node[3])
            if value in {"=", "==", "!=", "<>", "<", ">", "<=", ">="}:
                consistent([left, right])
                return None
            if value == "/" and left is not None and left == right:
                return "fraction"
            if value in {"+", "-", "*", "/"}:
                return consistent([left, right])
            if left is not None or right is not None:
                raise PercentageError("Percentage units are not defined for this expression operation")
            return None
        args = node[2]
        if value == "PERCENT_POINTS":
            # Argument mathematics and dimensional meaning remain checked by the
            # current task; the result's percentage-point representation is fixed.
            for arg in args:
                walk(arg)
            return "percent_points"
        if value == "IF":
            if args:
                walk(args[0])
            return consistent([walk(arg) for arg in args[1:]])
        if value in {"IFERROR", "IFNA", "SUM", "MIN", "MAX", "AVERAGE"}:
            return consistent([walk(arg) for arg in args])
        if value in {"ABS", "ROUND", "ROUNDUP", "ROUNDDOWN", "TRUNC", "INT", "CEILING", "FLOOR"}:
            first = walk(args[0]) if args else None
            if any(walk(arg) is not None for arg in args[1:]):
                raise PercentageError("Rounding parameters cannot carry a percentage unit")
            return first
        inferred = [walk(arg) for arg in args]
        if any(unit is not None for unit in inferred):
            raise PercentageError("Percentage units are not defined through this function")
        return None

    return walk(tree)
