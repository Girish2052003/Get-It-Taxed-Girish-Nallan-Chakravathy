"""Bounded worksheet depreciation, day-count and audit population calculations.

The exact arithmetic engine verifies each supported form; non-admitted Excel
coercions, ambiguous populations and unsupported day-count conventions fail
explicitly rather than approximating a financial answer.
"""
from collections import Counter
from datetime import date
from functools import cmp_to_key
from calendar import monthrange

from . import formula_functions as base

FINANCIAL = {"DB", "VDB", "ISPMT"}
CALENDAR = {"DAYS360", "YEARFRAC"}
STATS = {"TRIMMEAN", "HARMEAN", "MODE.SNGL", "MODE", "SUMX2MY2", "SUMX2PY2", "SUMXMY2"}
FUNCTIONS = FINANCIAL | CALENDAR | STATS
RANGE_FUNCTIONS = STATS
MAX_LIFE = 1000


def _add(ev, a, b):
    return ev.arithmetic("+", a, b)


def _sub(ev, a, b):
    return ev.arithmetic("-", a, b)


def _mul(ev, a, b):
    return ev.arithmetic("*", a, b)


def _div(ev, a, b):
    return ev.arithmetic("/", a, b)


def _sum(ev, values):
    result = ev.number(0)
    for value in values:
        result = _add(ev, result, value)
    return result


def _power(ev, value, exponent):
    result = ev.number(1)
    while exponent:
        if exponent & 1:
            result = _mul(ev, result, value)
        exponent //= 2
        if exponent:
            value = _mul(ev, value, value)
    return result


def _min(ev, a, b):
    return a if ev.compare(a, b) <= 0 else b


def _boolean(ev, value):
    if type(value) is bool:
        return value
    ev.numbers([value])
    if value.denominator != 1 or value.numerator not in (0, 1):
        raise ValueError("This worksheet option requires TRUE, FALSE, 1 or 0")
    return bool(value.numerator)


def _life(value):
    count = base._integer(value)
    if count <= 0:
        raise base.FormulaError("#NUM!", "Depreciation life must be positive")
    if count > MAX_LIFE:
        raise ValueError("Depreciation life exceeds the bounded exact schedule")
    return count


def _depreciation_inputs(ev, cost, salvage):
    ev.numbers([cost, salvage])
    if cost.numerator < 0 or salvage.numerator < 0:
        raise base.FormulaError("#NUM!", "Depreciation cost and salvage must be nonnegative")
    if ev.compare(salvage, cost) > 0:
        raise ValueError("An increasing-value asset needs a separately declared appreciation calculation")


def _rounded_db_rate(ev, cost, salvage, life):
    """Compute Excel's three-place fixed rate with an exact root-boundary test.

    The root of salvage/cost is never rounded using floating point. The
    production path searches half-up rate thresholds. The verifier obtains
    the least integer not below 2000 times the root, using a distinct grid.
    """
    if not cost.numerator:
        return ev.number(0)
    numerator = salvage.numerator * cost.denominator
    denominator = salvage.denominator * cost.numerator
    scaled = numerator * pow(2000, life)
    if ev.independent:
        lo, hi = 0, 2000
        while lo < hi:
            mid = (lo + hi) // 2
            if pow(mid, life) * denominator >= scaled:
                hi = mid
            else:
                lo = mid + 1
        milli = (2001 - lo) // 2
    else:
        lo, hi = 0, 1000
        while lo < hi:
            candidate = (lo + hi + 1) // 2
            boundary = 2001 - 2 * candidate
            if pow(boundary, life) * denominator >= scaled:
                lo = candidate
            else:
                hi = candidate - 1
        milli = lo
    return _div(ev, ev.number(milli), ev.number(1000))


def _fixed_declining(ev, args):
    base._arity("DB", args, 4, 5)
    ev.numbers(args)
    cost, salvage, lifetime, period = args[:4]
    _depreciation_inputs(ev, cost, salvage)
    life, index = _life(lifetime), base._integer(period)
    months = base._integer(args[4]) if len(args) == 5 else 12
    if not 1 <= months <= 12 or not 1 <= index <= life + int(months != 12):
        raise base.FormulaError("#NUM!", "DB period or first-year month count is outside its schedule")
    rate = _rounded_db_rate(ev, cost, salvage, life)

    def prorate(amount, months):
        return _div(ev, _mul(ev, amount, ev.number(months)), ev.number(12))

    if ev.independent:
        remaining = cost
        for step in range(1, index + 1):
            charge = _mul(ev, remaining, rate)
            if step == 1:
                charge = prorate(charge, months)
            elif step == life + 1:
                charge = prorate(charge, 12 - months)
            remaining = _sub(ev, remaining, charge)
        return charge
    first = prorate(_mul(ev, cost, rate), months)
    if index == 1:
        return first
    prior = _mul(ev, _sub(ev, cost, first), _power(ev, _sub(ev, ev.number(1), rate), index - 2))
    charge = _mul(ev, prior, rate)
    return prorate(charge, 12 - months) if index == life + 1 else charge


def _variable_declining(ev, args):
    base._arity("VDB", args, 5, 7)
    ev.numbers(args[:6])
    cost, salvage, lifetime, start, end = args[:5]
    _depreciation_inputs(ev, cost, salvage)
    life = _life(lifetime)
    factor = args[5] if len(args) >= 6 else ev.number(2)
    no_switch = _boolean(ev, args[6]) if len(args) == 7 else False
    if start.denominator != 1 or end.denominator != 1:
        raise ValueError("VDB currently requires whole-period boundaries; fractional switch schedules need separate verification")
    first, last = base._integer(start), base._integer(end)
    if not 0 <= first <= last <= life or factor.numerator <= 0:
        raise base.FormulaError("#NUM!", "VDB interval or factor is outside the depreciation schedule")
    rate = _div(ev, factor, lifetime)
    zero = ev.number(0)
    if ev.independent:
        balance, switched, observed = cost, False, []
        for step in range(last):
            available = _sub(ev, balance, salvage)
            declining = _min(ev, available, _mul(ev, balance, rate))
            linear = _div(ev, available, ev.number(life - step))
            switched = switched or (not no_switch and ev.compare(linear, declining) > 0)
            charge = linear if switched else declining
            if step >= first:
                observed.append(charge)
            balance = _sub(ev, balance, charge)
        return _sum(ev, reversed(observed))
    accumulated, start_balance, linear_charge = zero, cost, None
    for step in range(last):
        if step == first:
            start_balance = _sub(ev, cost, accumulated)
        balance = _sub(ev, cost, accumulated)
        available = _sub(ev, balance, salvage)
        charge = _min(ev, available, _mul(ev, balance, rate))
        if not no_switch and linear_charge is None:
            candidate = _div(ev, available, ev.number(life - step))
            if ev.compare(candidate, charge) > 0:
                linear_charge = candidate
        if linear_charge is not None:
            charge = _min(ev, available, linear_charge)
        accumulated = _add(ev, accumulated, charge)
    if first == last:
        return zero
    return _sub(ev, start_balance, _sub(ev, cost, accumulated))


def _is_pmt(ev, args):
    base._arity("ISPMT", args, 4)
    ev.numbers(args)
    rate, period, duration, principal = args
    count, index = base._integer(duration), base._integer(period)
    if count <= 0 or not 0 <= index < count:
        raise base.FormulaError("#NUM!", "ISPMT requires a zero-based period within the stated loan life")
    if ev.independent:
        remaining = _sub(ev, principal, _mul(ev, _div(ev, principal, duration), period))
        return _mul(ev, _sub(ev, ev.number(0), rate), remaining)
    return _mul(ev, _mul(ev, principal, rate), _sub(ev, _div(ev, period, duration), ev.number(1)))


def _days_360(start, end, european, independent):
    first, last = start.day, end.day
    if european:
        first, last = min(first, 30), min(last, 30)
    else:
        # Keep the known conflicting February month-end conventions out of
        # the accepted US contract until explicitly tested across engines.
        if any(day.month == 2 and day.day == monthrange(day.year, 2)[1] for day in (start, end)):
            raise ValueError("US 30/360 February month-end convention needs separate explicit verification")
        first = min(first, 30)
        if last == 31 and first >= 30:
            last = 30
    if independent:
        return (end.year * 360 + (end.month - 1) * 30 + last) - (start.year * 360 + (start.month - 1) * 30 + first)
    return 360 * (end.year - start.year) + 30 * (end.month - start.month) + last - first


def _calendar(ev, name, args):
    base._arity(name, args, 2, 3)
    start, end = base._day(ev, args[0]), base._day(ev, args[1])
    if name == "DAYS360":
        european = _boolean(ev, args[2]) if len(args) == 3 else False
        return ev.number(_days_360(start, end, european, ev.independent))
    basis = base._integer(args[2]) if len(args) == 3 else 0
    if basis not in range(5):
        raise base.FormulaError("#NUM!", "YEARFRAC basis must be between zero and four")
    if basis == 1:
        raise ValueError("Actual/actual YEARFRAC needs separate year-boundary compatibility verification")
    start, end = sorted((start, end))
    if basis in {0, 4}:
        days = _days_360(start, end, basis == 4, ev.independent)
        denominator = 360
    else:
        if ev.date_system == "1900" and start < date(1900, 3, 1) <= end:
            raise ValueError("Day-count spanning Excel's fictitious 1900 leap day needs explicit reconciliation")
        days = end.toordinal() - start.toordinal() if ev.independent else (end - start).days
        denominator = 360 if basis == 2 else 365
    return _div(ev, ev.number(days), ev.number(denominator))


def _is_number(value):
    return type(value) is not bool and hasattr(value, "numerator") and hasattr(value, "denominator")


def _values(ev, args):
    if not args:
        raise ValueError("A statistical reduction needs an observed population")
    result = []
    for arg in args:
        if isinstance(arg, base.Area):
            result.extend(v for v in base._flat(arg) if _is_number(v))
        else:
            ev.numbers([arg])
            result.append(arg)
    if len(result) > 100000:
        raise ValueError("Statistical reduction exceeds the bounded range")
    if not result:
        raise base.FormulaError("#DIV/0!", "No numeric observations")
    return result


def _paired(ev, name, args):
    base._arity(name, args, 2)
    a, b = args
    shape = lambda value: (len(base._matrix(value)), len(base._matrix(value)[0]))
    if shape(a) != shape(b):
        raise base.FormulaError("#N/A", "Paired statistical ranges differ in physical shape")
    x, y = base._flat(a), base._flat(b)
    if len(x) > 100000:
        raise ValueError("Paired statistical reduction exceeds its range budget")
    if not all(_is_number(v) for v in x + y):
        raise ValueError("Paired statistics require corresponding numeric cells; normalize nonnumeric pairs explicitly")
    if ev.independent:
        if name == "SUMX2MY2":
            return _sum(ev, (_mul(ev, _sub(ev, p, q), _add(ev, p, q)) for p, q in reversed(list(zip(x, y, strict=True)))))
        squares = _add(ev, _sum(ev, (_mul(ev, p, p) for p in x)), _sum(ev, (_mul(ev, q, q) for q in y)))
        if name == "SUMX2PY2":
            return squares
        cross = _sum(ev, (_mul(ev, p, q) for p, q in zip(x, y, strict=True)))
        return _sub(ev, squares, _mul(ev, ev.number(2), cross))
    result = []
    for p, q in zip(x, y, strict=True):
        if name == "SUMXMY2":
            difference = _sub(ev, p, q)
            result.append(_mul(ev, difference, difference))
        else:
            square_p, square_q = _mul(ev, p, p), _mul(ev, q, q)
            result.append(_sub(ev, square_p, square_q) if name == "SUMX2MY2" else _add(ev, square_p, square_q))
    return _sum(ev, result)


def _statistics(ev, name, args):
    if name.startswith("SUMX"):
        return _paired(ev, name, args)
    if name == "TRIMMEAN":
        base._arity(name, args, 2)
        values = _values(ev, args[:1])
        share = args[1]
        ev.numbers([share])
        if share.numerator < 0 or ev.compare(share, ev.number(1)) >= 0:
            raise base.FormulaError("#NUM!", "TRIMMEAN proportion must be at least zero and below one")
        n = len(values)
        discarded = (n * share.numerator) // (2 * share.denominator)
        values.sort(key=cmp_to_key(ev.compare))
        if ev.independent:
            total = _sub(ev, _sub(ev, _sum(ev, values), _sum(ev, values[:discarded])),
                         _sum(ev, values[n-discarded:]))
        else:
            total = _sum(ev, values[discarded:n-discarded])
        return _div(ev, total, ev.number(n - 2 * discarded))
    values = _values(ev, args)
    if name == "HARMEAN":
        if any(v.numerator <= 0 for v in values):
            raise base.FormulaError("#NUM!", "HARMEAN requires strictly positive observations")
        reciprocals = (_div(ev, ev.number(1), v) for v in (reversed(values) if ev.independent else values))
        return _div(ev, ev.number(len(values)), _sum(ev, reciprocals))
    if ev.independent:
        from itertools import groupby
        ordered = sorted(values, key=cmp_to_key(ev.compare))
        counts = [(len(list(items)), key) for key, items in groupby(ordered, key=lambda v: (v.numerator, v.denominator))]
    else:
        counts = [(count, key) for key, count in Counter((v.numerator, v.denominator) for v in values).items()]
    highest = max(count for count, _ in counts)
    if highest < 2:
        raise base.FormulaError("#N/A", "No repeated observation establishes a mode")
    modes = [key for count, key in counts if count == highest]
    if len(modes) != 1:
        raise ValueError("Tied single-mode selection needs an explicit compatibility policy")
    n, d = modes[0]
    return _div(ev, ev.number(n), ev.number(d))


def apply(ev, name, args):
    if name == "DB":
        return _fixed_declining(ev, args)
    if name == "VDB":
        return _variable_declining(ev, args)
    if name == "ISPMT":
        return _is_pmt(ev, args)
    if name in CALENDAR:
        return _calendar(ev, name, args)
    if name in STATS:
        return _statistics(ev, name, args)
    raise ValueError("Unregistered audit worksheet calculation")
