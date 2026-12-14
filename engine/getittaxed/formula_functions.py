"""Checked Excel functions over typed scalar bindings and rectangular references."""
from dataclasses import dataclass
from datetime import date
import re

from . import calendar_math as dates
from .formula_wildcards import wildcard_pattern

AGGREGATES = {"SUM", "PRODUCT", "AVERAGE", "COUNT", "COUNTA", "MIN", "MAX"}
CRITERIA = {"COUNTIF", "COUNTIFS", "SUMIF", "SUMIFS", "AVERAGEIF", "AVERAGEIFS", "MINIFS", "MAXIFS"}
LOOKUPS = {"INDEX", "MATCH", "VLOOKUP", "HLOOKUP", "XLOOKUP"}
RANGE_FUNCTIONS = AGGREGATES | CRITERIA | LOOKUPS | {"AND", "OR", "COUNTBLANK"}
EXTRA = RANGE_FUNCTIONS | {"NOT", "DATE", "EDATE", "EOMONTH", "YEAR", "MONTH", "DAY", "DAYS",
                           "LOWER", "UPPER", "LEN", "TRIM", "LEFT", "RIGHT", "MID", "EXACT", "CONCATENATE"}


@dataclass(frozen=True)
class Scalar:
    kind: str
    value: object


@dataclass(frozen=True)
class Area:
    rows: tuple


class ScalarFilterFallback(Area):
    """A scalar if_empty value is publishable, but its dimensions are ambiguous."""


@dataclass(frozen=True)
class Blank:
    """An explicitly verified empty worksheet cell, never missing evidence."""


BLANK = Blank()


class FormulaError(ValueError):
    """An Excel calculation error; unresolved evidence is a different error."""
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _integer(value):
    if isinstance(value, bool) or getattr(value, "denominator", None) != 1:
        raise ValueError("Formula requires an integer operand")
    return value.numerator


def _matrix(value):
    return value.rows if isinstance(value, Area) else ((value,),)


def _flat(value):
    return [cell for row in _matrix(value) for cell in row]


def _arity(name, args, lo, hi=None):
    if not lo <= len(args) <= (lo if hi is None else hi):
        raise ValueError(f"Incorrect number of arguments for {name}")


def _text(value):
    if not isinstance(value, str):
        raise ValueError("Text function requires a text argument")
    return value


def scalar_text(ev, value):
    if isinstance(value, Blank):
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    ev.numbers([value])
    dec = ev.finish(value)
    # Excel's implicit General conversion of long/fractional values depends on
    # display precision. Only canonical decimal spellings are supported here.
    text = format(dec, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if len(text.lstrip("-")) > 11 or (dec and dec.adjusted() < -4):
        raise ValueError("Explicit number formatting is required for this concatenation")
    return text


def _key(value):
    if isinstance(value, str):
        return ("text", value.casefold())
    if isinstance(value, bool):
        return ("boolean", value)
    if hasattr(value, "numerator"):
        return ("number", value.numerator, value.denominator)
    raise ValueError("Expected an exact scalar lookup key")


def _aggregate(ev, name, args):
    if not args:
        raise ValueError(f"{name} requires a value or range")
    values = []
    total_cells = 0
    for arg in args:
        cells = _flat(arg)
        total_cells += sum(not isinstance(v, Blank) for v in cells)
        if isinstance(arg, Area):
            values.extend(v for v in cells if hasattr(v, "denominator") and type(v) is not bool)
        elif isinstance(arg, Blank):
            continue
        elif name != "COUNTA":
            ev.numbers(cells)
            values.extend(cells)
    if name in {"COUNT", "COUNTA"}:
        return ev.number(len(values) if name == "COUNT" else total_cells)
    if not values:
        if name in {"SUM", "MIN", "MAX", "PRODUCT"}:
            return ev.number(0)
        raise FormulaError("#DIV/0!", f"{name} requires at least one verified numeric cell")
    if name in {"MIN", "MAX"}:
        best = values[0]
        for v in values[1:]:
            if ev.compare(v, best) == (-1 if name == "MIN" else 1):
                best = v
        return best
    op = "*" if name == "PRODUCT" else "+"
    acc = values[0]
    for v in values[1:]:
        acc = ev.arithmetic(op, acc, v)
    return ev.arithmetic("/", acc, ev.number(len(values))) if name == "AVERAGE" else acc


def _criterion(ev, criterion):
    if not isinstance(criterion, str):
        if type(criterion) is bool:
            return lambda item: type(item) is bool and item == criterion
        criterion = ev.finish(criterion).to_eng_string()
    match = re.fullmatch(r"(<>|>=|<=|=|<|>)?(.*)", criterion, re.DOTALL)
    operator, operand = match.groups()
    operator = operator or "="
    if not operand:
        if operator not in {"=", "<>"}:
            raise ValueError("Blank criteria require equality or inequality")
        return lambda item: (isinstance(item, Blank) or item == "") == (operator == "=")
    try:
        value = ev.number(operand)
    except ValueError:
        value = operand.casefold()
    if isinstance(value, str) and any(c in value for c in "*?~"):
        if operator not in {"=", "<>"}:
            raise ValueError("Wildcard text criteria require equality or inequality")
        pattern = re.compile(wildcard_pattern(value))

        def wildcard(item):
            if not isinstance(item, str):
                if operator == "<>":
                    raise ValueError("Mixed-type inequality criteria are unsupported")
                return False
            hit = pattern.fullmatch(item.casefold()) is not None
            return hit if operator == "=" else not hit
        return wildcard

    def matches(item):
        if isinstance(item, Blank):
            item = "" if isinstance(value, str) else ev.number(0)
        if isinstance(value, str):
            if not isinstance(item, str):
                if operator != "=":
                    raise ValueError("Mixed-type inequality criteria are unsupported")
                return False
            compared = ev.compare(item.casefold(), value)
        else:
            if isinstance(item, (bool, str)):
                if operator != "=":
                    raise ValueError("Mixed-type inequality criteria are unsupported")
                if isinstance(item, str) and re.fullmatch(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", item):
                    raise ValueError("Numeric-looking text in numeric criteria requires explicit normalization")
                return False
            compared = ev.compare(item, value)
        return {"=": compared == 0, "<>": compared != 0, "<": compared < 0, ">": compared > 0,
                "<=": compared <= 0, ">=": compared >= 0}[operator]
    return matches


def _criteria(ev, name, args):
    if name in {"SUMIF", "AVERAGEIF"}:
        _arity(name, args, 2, 3)
        sum_range = args[-1] if len(args) == 3 else args[0]
        pairs = args[:2]
    elif name in {"SUMIFS", "AVERAGEIFS", "MINIFS", "MAXIFS"}:
        sum_range, pairs = args[0] if args else None, args[1:]
    else:
        sum_range, pairs = None, args
        if name == "COUNTIF":
            _arity(name, args, 2)
    if not pairs or len(pairs) % 2:
        raise ValueError("Criteria require range/criterion pairs")
    first = _matrix(pairs[0])
    shape = len(first), len(first[0])
    ranges = []
    for arg in pairs[::2] + ([sum_range] if sum_range is not None else []):
        matrix = _matrix(arg)
        if (len(matrix), len(matrix[0])) != shape:
            raise ValueError("Criteria ranges must have identical rectangular shapes")
        ranges.append(_flat(arg))
    checks = [_criterion(ev, arg) for arg in pairs[1::2]]
    size = shape[0] * shape[1]
    if ev.independent:
        passing = set(range(size))
        for column, check in zip(ranges, checks):
            passing.intersection_update(i for i, val in enumerate(column) if check(val))
        selected = sorted(passing)
    else:
        selected = [i for i in range(size) if all(check(column[i]) for column, check in zip(ranges, checks))]
    if sum_range is None:
        return ev.number(len(selected))
    total = ev.number(0)
    values = []
    for index in selected:
        value = ranges[-1][index]
        if name in {'MINIFS', 'MAXIFS'} and isinstance(value, Blank):
            value = ev.number(0)
        if hasattr(value, "denominator") and type(value) is not bool:
            total = ev.arithmetic("+", total, value)
            values.append(value)
    if name.startswith("AVERAGE"):
        if not values:
            raise FormulaError("#DIV/0!", "Conditional average has no numeric matches")
        return ev.arithmetic("/", total, ev.number(len(values)))
    if name in {"MINIFS", "MAXIFS"}:
        if not values:
            return ev.number(0)
        best = values[0]
        for value in values[1:]:
            if ev.compare(value, best) == (-1 if name == "MINIFS" else 1):
                best = value
        return best
    return total


def _vector(value):
    matrix = _matrix(value)
    if len(matrix) != 1 and len(matrix[0]) != 1:
        raise ValueError("Lookup requires a single row or column")
    return _flat(value)


def _numeric_position(ev, wanted, keys, mode, search):
    """Verified numeric bands. A mixed key type or unproved binary order is a
    capability/evidence error, never a no-match which IFNA could hide.
    """
    ev.numbers([wanted, *keys])
    binary = abs(search) == 2
    if binary:
        direction = 1 if search == 2 else -1
        if any(ev.compare(a, b) != -direction for a, b in zip(keys, keys[1:])):
            raise ValueError("Binary lookup needs uniquely ordered numeric keys in the requested direction")
    if ev.independent:
        # Reconstruct the feasible set independently of the search algorithm.
        eligible = [(i, key) for i, key in enumerate(keys) if ev.compare(key, wanted) in (0, mode)]
        if not eligible:
            return None
        from functools import cmp_to_key
        best = (min if mode == 1 else max)((k for _, k in eligible), key=cmp_to_key(ev.compare))
        return (max if search == -1 else min)(i for i, key in eligible if ev.compare(key, best) == 0)
    if binary:
        lo, hi = 0, len(keys)
        while lo < hi:
            mid = (lo + hi) // 2
            comparison = ev.compare(keys[mid], wanted) * direction
            if comparison == 0:
                return mid
            if comparison < 0:
                lo = mid + 1
            else:
                hi = mid
        candidate = lo if mode == direction else lo - 1
        return candidate if mode and 0 <= candidate < len(keys) else None
    best = None
    for i in (reversed(range(len(keys))) if search == -1 else range(len(keys))):
        cmp = ev.compare(keys[i], wanted)
        if cmp == 0:
            return i
        if cmp == mode and (best is None or ev.compare(keys[i], keys[best]) == -mode):
            best = i
    return best


def _lookup(ev, name, args):
    if name == "INDEX":
        _arity(name, args, 2, 3)
        matrix = _matrix(args[0])
        row = _integer(args[1])
        col = _integer(args[2]) if len(args) == 3 else 1
        if len(args) == 2 and len(matrix) > 1 and len(matrix[0]) > 1:
            raise ValueError("A rectangular INDEX needs an explicit row and column")
        if len(args) == 2 and len(matrix) == 1:
            row, col = 1, row
        if row <= 0 or col <= 0:
            # Zero can request a whole vector. It is not a missing element
            # that IFERROR may replace with a fabricated scalar.
            raise ValueError("INDEX needs supported positive scalar coordinates")
        if row > len(matrix) or col > len(matrix[0]):
            raise FormulaError("#REF!", "INDEX is outside the verified range")
        return matrix[row-1][col-1]
    match_mode, search_mode = 0, 1
    if name in {"VLOOKUP", "HLOOKUP"}:
        _arity(name, args, 3, 4)
        approximate = True if len(args) == 3 else args[3] if type(args[3]) is bool else _integer(args[3])
        if approximate not in (0, 1):
            raise ValueError("Lookup match type must be TRUE or FALSE")
        if approximate:
            match_mode, search_mode = -1, 2
        matrix = _matrix(args[1])
        if name == "HLOOKUP":
            matrix = list(zip(*matrix))
        col = _integer(args[2]) - 1
        if not 0 <= col < len(matrix[0]):
            raise ValueError("Lookup return index outside verified range")
        keys = [r[0] for r in matrix]
        returned = [r[col] for r in matrix]
    else:
        _arity(name, args, 3 if name == "XLOOKUP" else 2, 6 if name == "XLOOKUP" else 3)
        keys = _vector(args[1])
        returned = _vector(args[2]) if name == "XLOOKUP" else None
        if name == "MATCH":
            kind = _integer(args[2]) if len(args) == 3 else 1
            if kind not in (-1, 0, 1):
                raise ValueError("Invalid MATCH mode")
            if kind:
                match_mode, search_mode = -kind, 2 * kind
        if returned is not None and (len(keys) != len(returned) or len(_matrix(args[1])) != len(_matrix(args[2]))):
            raise ValueError("Lookup and return ranges differ in length")
        if name == "XLOOKUP":
            match_mode = _integer(args[4]) if len(args) >= 5 else 0
            search_mode = _integer(args[5]) if len(args) == 6 else 1
            if match_mode not in (-1, 0, 1, 2):
                raise ValueError("Invalid XLOOKUP matching mode")
            if search_mode not in (1, -1, 2, -2) or (abs(search_mode) == 2 and match_mode == 2):
                raise ValueError("Invalid or incompatible XLOOKUP search mode")
            if match_mode == 2 and not isinstance(args[0], str):
                raise ValueError("XLOOKUP wildcard mode requires a text lookup key")
    if match_mode in (-1, 1) or abs(search_mode) == 2:
        index = _numeric_position(ev, args[0], keys, match_mode, search_mode)
    else:
        index = _linear_position(ev, name, args[0], keys, match_mode, search_mode)
    if index is None:
        if name == "XLOOKUP" and len(args) >= 4:
            return args[3]
        raise FormulaError("#N/A", "Lookup has no matching value")
    return ev.number(index + 1) if name == "MATCH" else returned[index]


def _linear_position(ev, name, target, keys, match_mode, search_mode):
    wildcard = isinstance(target, str) and (
        match_mode == 2 or (name != "XLOOKUP" and any(c in target for c in "*?~")))
    if wildcard:
        pattern = re.compile(wildcard_pattern(target.casefold()))
        matches = lambda value: isinstance(value, str) and pattern.fullmatch(value.casefold()) is not None
    else:
        wanted = _key(target)
        matches = lambda value: _key(value) == wanted
    if ev.independent:
        positions = [i for i, value in enumerate(keys) if matches(value)]
        index = (max if search_mode == -1 else min)(positions, default=None)
    else:
        order = range(len(keys) - 1, -1, -1) if search_mode == -1 else range(len(keys))
        index = next((i for i in order if matches(keys[i])), None)
    return index


def _day(ev, value):
    if isinstance(value, str):
        return dates.iso_day(value)
    return dates.serial_date(_integer(value), ev.date_system, ev.independent)


def _calendar(ev, name, args):
    if name == "DATE":
        _arity(name, args, 3)
        year, month, day = map(_integer, args)
        if not 0 <= year <= 9999:
            raise ValueError("DATE year is outside supported calendar")
        year += 1900 if year < 1900 else 0
        delta, month = divmod(month-1, 12)
        first = date(year + delta, month + 1, 1)
        serial = dates.date_serial(first, ev.date_system, ev.independent) + day - 1
        dates.serial_date(serial, ev.date_system, ev.independent)
        return ev.number(serial)
    if name in {"YEAR", "MONTH", "DAY"}:
        _arity(name, args, 1)
        return ev.number(getattr(_day(ev, args[0]), name.lower()))
    _arity(name, args, 2)
    start = _day(ev, args[0])
    if name == "DAYS":
        return ev.number(dates.date_serial(start, ev.date_system, ev.independent)
                         - dates.date_serial(_day(ev, args[1]), ev.date_system, ev.independent))
    bound = {"base": "period_start", "months": _integer(args[1]), "end_of_month": name == "EOMONTH"}
    end = dates.resolve_date_bound(bound, {"period_start": start.isoformat()}, independent=ev.independent)
    return ev.number(dates.date_serial(dates.iso_day(end), ev.date_system, ev.independent))


def apply(ev, name, args):
    if name == "COUNTBLANK":
        _arity(name, args, 1)
        return ev.number(sum(isinstance(v, Blank) or v == "" for v in _flat(args[0])))
    if name in AGGREGATES:
        return _aggregate(ev, name, args)
    if name in CRITERIA:
        return _criteria(ev, name, args)
    if name in LOOKUPS:
        return _lookup(ev, name, args)
    if name in {"DATE", "YEAR", "MONTH", "DAY", "EDATE", "EOMONTH", "DAYS"}:
        return _calendar(ev, name, args)
    if name in {"AND", "OR", "NOT"}:
        if name == "NOT":
            _arity(name, args, 1)
        values = [v for a in args for v in _flat(a)]
        if not values or any(type(v) is not bool for v in values):
            raise ValueError(f"{name} requires Boolean values")
        return (not values[0]) if name == "NOT" else (all(values) if name == "AND" else any(values))
    if name == "CONCATENATE":
        if not args:
            raise ValueError("CONCATENATE requires arguments")
        return "".join(scalar_text(ev, v) for v in args)
    if name == "EXACT":
        _arity(name, args, 2)
        return _text(args[0]) == _text(args[1])
    if name in {"LEFT", "RIGHT", "MID"}:
        _arity(name, args, 3 if name == "MID" else 1, 3 if name == "MID" else 2)
        text = _text(args[0])
        count = _integer(args[-1]) if len(args) > 1 else 1
        if count < 0:
            raise ValueError("Text length must be nonnegative")
        if name == "MID":
            start = _integer(args[1]) - 1
            if start < 0:
                raise ValueError("MID position must be positive")
            return text[start:start + count]
        return text[:count] if name == "LEFT" else text[max(0, len(text)-count):]
    _arity(name, args, 1)
    text = _text(args[0])
    if name == "LOWER":
        return text.lower()
    if name == "UPPER":
        return text.upper()
    if name == "LEN":
        return ev.number(len(text))
    if name == "TRIM":
        return " ".join(x for x in text.split(" ") if x)
    raise ValueError(f"Unsupported function {name}")
