"""Bounded audit-oriented worksheet functions over exact rational operands.

No floating-point financial arithmetic, executable workbook code, external data
access, or implicit current date is used. Domain errors are distinguished from
unresolved evidence, unsupported syntax and resource limits.
"""
import re
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, Decimal, localcontext

from . import formula_functions as base, formula_statistics as statistics, formula_audit_extensions as audit_extensions
from .formula_wildcards import wildcard_pattern

MATH = {"ROUNDUP", "ROUNDDOWN", "TRUNC", "INT", "MOD", "QUOTIENT", "SIGN", "MROUND",
        "CEILING.MATH", "FLOOR.MATH", "POWER"}
STATS = {"SUMPRODUCT", "SUMSQ", "MEDIAN", "LARGE", "SMALL", "RANK.EQ", "ROWS", "COLUMNS"}
FINANCIAL = {"PMT", "PV", "FV", "NPV", "IPMT", "PPMT", "SLN", "SYD", "CUMIPMT", "CUMPRINC", "DDB", "FVSCHEDULE", "EFFECT", "DOLLARDE", "DOLLARFR"}
CLOCK = {"TIME", "HOUR", "MINUTE", "SECOND"}
CALENDAR = CLOCK | {"NETWORKDAYS", "NETWORKDAYS.INTL", "WORKDAY", "WORKDAY.INTL", "WEEKDAY", "ISOWEEKNUM"}
TEXT = {"SUBSTITUTE", "REPLACE", "FIND", "SEARCH", "REPT", "CONCAT", "TEXTJOIN", "NUMBERVALUE",
        "VALUE", "TEXT", "CLEAN", "PROPER"}
INFO = {"ISNUMBER", "ISTEXT", "ISLOGICAL", "ISBLANK", "N", "T"}
LAZY = {"IFERROR", "IFNA", "ISERROR", "ISNA", "IFS", "SWITCH", "CHOOSE", "NA"}
FUNCTIONS = MATH | STATS | FINANCIAL | CALENDAR | TEXT | INFO | LAZY | statistics.FUNCTIONS | audit_extensions.FUNCTIONS
RANGE_FUNCTIONS = STATS | statistics.FUNCTIONS | audit_extensions.RANGE_FUNCTIONS | {"NPV", "FVSCHEDULE", "NETWORKDAYS", "NETWORKDAYS.INTL", "WORKDAY", "WORKDAY.INTL",
                           "CONCAT", "TEXTJOIN"}


def _sum(ev, values):
    total = ev.number(0)
    for value in values:
        total = ev.arithmetic("+", total, value)
    return total


def _neg(ev, value):
    return ev.arithmetic("-", ev.number(0), value)


def _integer(ev, value, mode="down"):
    ev.numbers([value])
    a, b = value.numerator, value.denominator
    if ev.independent:
        with localcontext() as ctx:
            ctx.prec = max(32, 3 * max(abs(a).bit_length(), b.bit_length()) + 32)
            return int((Decimal(a) / Decimal(b)).to_integral_value(rounding={
                "down": ROUND_DOWN, "floor": ROUND_FLOOR, "ceiling": ROUND_CEILING}[mode]))
    if mode == "floor":
        return a // b
    if mode == "ceiling":
        return -((-a) // b)
    return (abs(a) // b) * (-1 if a < 0 else 1)


def _power(ev, value, exponent):
    if type(exponent) is not int or abs(exponent) > 10000:
        raise ValueError("Financial exponent exceeds resource budget")
    if exponent < 0:
        return ev.arithmetic("/", ev.number(1), _power(ev, value, -exponent))
    result = ev.number(1)
    # Each multiply is checked by the evaluator's exact intermediate limit.
    while exponent:
        if exponent & 1:
            result = ev.arithmetic("*", result, value)
        exponent //= 2
        if exponent:
            value = ev.arithmetic("*", value, value)
    return result


def _math(ev, name, args):
    base._arity(name, args, 1 if name in {"INT", "SIGN", "TRUNC", "CEILING.MATH", "FLOOR.MATH"} else 2,
                2 if name == "TRUNC" else 3 if name in {"CEILING.MATH", "FLOOR.MATH"} else
                1 if name in {"INT", "SIGN"} else 2)
    ev.numbers(args)
    value = args[0]
    if name == "SIGN":
        return ev.number((value.numerator > 0) - (value.numerator < 0))
    if name == "INT":
        return ev.number(_integer(ev, value, "floor"))
    if name in {"ROUNDUP", "ROUNDDOWN", "TRUNC"}:
        places = base._integer(args[1]) if len(args) > 1 else 0
        if abs(places) > 100:
            raise ValueError("Worksheet rounding exceeds decimal places limit")
        scale = _power(ev, ev.number(10), places)
        scaled = ev.arithmetic("*", value, scale)
        mode = ("ceiling" if scaled.numerator >= 0 else "floor") if name == "ROUNDUP" else "down"
        return ev.arithmetic("/", ev.number(_integer(ev, scaled, mode)), scale)
    if name == "POWER":
        return _power(ev, value, base._integer(args[1]))
    if name in {"MOD", "QUOTIENT"}:
        divided = ev.arithmetic("/", value, args[1])
        truncated = ev.number(_integer(ev, divided, "floor" if name == "MOD" else "down"))
        return ev.arithmetic("-", value, ev.arithmetic("*", args[1], truncated)) if name == "MOD" else truncated
    multiple = args[1] if len(args) > 1 else ev.number(1)
    if name == "MROUND":
        if value.numerator * multiple.numerator < 0:
            raise base.FormulaError("#NUM!", "MROUND operands must have the same sign")
        if not multiple.numerator:
            return ev.number(0)
        ratio = ev.arithmetic("/", value, multiple)
        rounded = ev.number(ev.finish(ratio, {"places": 0, "mode": "half_up"}))
        return ev.arithmetic("*", rounded, multiple)
    if multiple.numerator < 0:
        multiple = _neg(ev, multiple)
    if not multiple.numerator:
        return ev.number(0)
    mode = "ceiling" if name == "CEILING.MATH" else "floor"
    if value.numerator < 0 and len(args) == 3 and args[2].numerator:
        mode = "floor" if mode == "ceiling" else "ceiling"
    ratio = ev.arithmetic("/", value, multiple)
    return ev.arithmetic("*", ev.number(_integer(ev, ratio, mode)), multiple)


def _numeric_cells(ev, args):
    result = []
    for arg in args:
        if isinstance(arg, base.Area):
            result.extend(v for v in base._flat(arg) if hasattr(v, "denominator") and type(v) is not bool)
        else:
            ev.numbers([arg])
            result.append(arg)
    return result


def _stats(ev, name, args):
    if name in {"ROWS", "COLUMNS"}:
        base._arity(name, args, 1)
        if isinstance(args[0], base.ScalarFilterFallback):
            # Calc can return #VALUE! even when the direct fallback value
            # is valid. This is a compatibility gap, not an IFERROR input.
            raise ValueError(f"{name} cannot verify the shape of an empty FILTER with a scalar fallback")
        matrix = base._matrix(args[0])
        return ev.number(len(matrix) if name == "ROWS" else len(matrix[0]))
    if name == "SUMPRODUCT":
        if not args:
            raise ValueError("SUMPRODUCT requires an array")
        shapes = [(len(base._matrix(a)), len(base._matrix(a)[0])) for a in args]
        if len(set(shapes)) != 1:
            raise base.FormulaError("#VALUE!", "SUMPRODUCT arrays differ in shape")
        columns = [base._flat(a) for a in args]
        total = ev.number(0)
        # Reverse traversal provides a separate reduction path for verification.
        indices = range(len(columns[0])-1, -1, -1) if ev.independent else range(len(columns[0]))
        for i in indices:
            product = ev.number(1)
            for col in columns:
                value = col[i] if hasattr(col[i], "denominator") and type(col[i]) is not bool else ev.number(0)
                product = ev.arithmetic("*", product, value)
            total = ev.arithmetic("+", total, product)
        return total
    if name in {"LARGE", "SMALL", "RANK.EQ"}:
        base._arity(name, args, 2, 3 if name == "RANK.EQ" else 2)
        values = _numeric_cells(ev, [args[1] if name == "RANK.EQ" else args[0]])
    else:
        values = _numeric_cells(ev, args)
    if not values:
        if name == 'SUMSQ':
            return ev.number(0)
        raise base.FormulaError("#NUM!", name + " requires numeric values")
    if name == "SUMSQ":
        return _sum(ev, (ev.arithmetic("*", v, v) for v in values))
    if name == "RANK.EQ":
        ev.numbers([args[0]])
        order = base._integer(args[2]) if len(args) == 3 else 0
        if not any(ev.compare(args[0], v) == 0 for v in values):
            raise base.FormulaError("#N/A", "RANK.EQ number is absent")
        comparison = -1 if order == 0 else 1
        return ev.number(1 + sum(ev.compare(args[0], v) == comparison for v in values))
    from functools import cmp_to_key
    values = sorted(values, key=cmp_to_key(ev.compare))
    if name in {"LARGE", "SMALL"}:
        k = base._integer(args[1])
        if not 1 <= k <= len(values):
            raise base.FormulaError("#NUM!", "Order statistic outside verified population")
        return values[-k] if name == "LARGE" else values[k-1]
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else ev.arithmetic("/", ev.arithmetic("+", values[mid-1], values[mid]), ev.number(2))


def _cumulative(ev, name, args):
    """Reconcile a closed amortization interval against individual payments."""
    base._arity(name, args, 6)
    ev.numbers(args)
    rate, periods, present, first, last, timing = args
    n, start, end, due = (base._integer(value) for value in (periods, first, last, timing))
    if rate.numerator <= 0 or present.numerator <= 0 or not 1 <= start <= end <= n or due not in (0, 1):
        raise base.FormulaError("#NUM!", "Cumulative payments require positive rate and principal, valid periods and timing")
    payment = _financial(ev, "PMT", [rate, periods, present, ev.number(0), timing])
    if ev.independent:
        balance, result = present, ev.number(0)
        for index in range(1, end + 1):
            interest = ev.number(0) if due and index == 1 else _neg(ev, ev.arithmetic("*", balance, rate))
            principal = ev.arithmetic("-", payment, interest)
            balance = ev.arithmetic("+", balance, principal)
            if index >= start:
                result = ev.arithmetic("+", result, interest if name == "CUMIPMT" else principal)
        return result
    one = ev.number(1)
    growth = ev.arithmetic("+", one, rate)

    def after(count):
        if not count:
            return present
        factor = _power(ev, growth, count)
        annuity = ev.arithmetic("/", ev.arithmetic("-", factor, one), rate)
        principal = ev.arithmetic("*", present, ev.arithmetic("/", factor, growth) if due else factor)
        return ev.arithmetic("+", principal, ev.arithmetic("*", payment, annuity))

    principal = ev.arithmetic("-", after(end), after(start-1))
    if name == "CUMPRINC":
        return principal
    return ev.arithmetic("-", ev.arithmetic("*", payment, ev.number(end-start+1)), principal)


def _declining_balance(ev, args):
    base._arity("DDB", args, 4, 5)
    ev.numbers(args)
    cost, salvage, life, period = args[:4]
    factor = args[4] if len(args) == 5 else ev.number(2)
    duration, step = base._integer(life), base._integer(period)
    if min(cost.numerator, salvage.numerator) < 0 or factor.numerator <= 0 or not 1 <= step <= duration:
        raise base.FormulaError("#NUM!", "Invalid declining balance schedule")
    if step > 10000:
        raise ValueError("Depreciation period exceeds resource budget")
    rate = ev.arithmetic("/", factor, life)
    zero = ev.number(0)
    if ev.compare(cost, salvage) <= 0:
        return zero
    if ev.independent:
        value = cost
        for _ in range(step):
            cap = ev.arithmetic("-", value, salvage)
            charge = ev.arithmetic("*", value, rate)
            if ev.compare(charge, cap) > 0:
                charge = cap
            value = ev.arithmetic("-", value, charge)
        return charge
    remaining = ev.arithmetic("-", ev.number(1), rate)
    if remaining.numerator <= 0:
        return ev.arithmetic("-", cost, salvage) if step == 1 else zero
    prior = ev.arithmetic("*", cost, _power(ev, remaining, step-1))
    if ev.compare(prior, salvage) <= 0:
        return zero
    current = ev.arithmetic("*", prior, remaining)
    return ev.arithmetic("-", prior, current if ev.compare(current, salvage) >= 0 else salvage)


def _financial_additions(ev, name, args):
    base._arity(name, args, 2)
    if name == "FVSCHEDULE":
        ev.numbers([args[0]])
        # A rate schedule is positional: an observed blank is zero; text
        # or Boolean content is not guessed to be a rate or silently omitted.
        rates = [ev.number(0) if isinstance(v, base.Blank) else v for v in base._flat(args[1])]
        ev.numbers(rates)
        factors = [ev.arithmetic("+", ev.number(1), rate) for rate in rates]
        if ev.independent:
            product = ev.number(1)
            for factor in reversed(factors):
                product = ev.arithmetic("*", product, factor)
            return ev.arithmetic("*", args[0], product)
        balance = args[0]
        for factor in factors:
            balance = ev.arithmetic("*", balance, factor)
        return balance
    ev.numbers(args)
    if name == "EFFECT":
        rate, periods = args
        n = base._integer(periods)
        if rate.numerator <= 0 or n < 1:
            raise base.FormulaError("#NUM!", "EFFECT needs a positive nominal rate and compounding frequency")
        if n > 10000:
            raise ValueError("Compounding frequency exceeds the exact exponent budget")
        factor = ev.arithmetic("+", ev.number(1), ev.arithmetic("/", rate, periods))
        if ev.independent:
            # Sequential compounding, distinct from production squaring.
            power = ev.number(1)
            for _ in range(n):
                power = ev.arithmetic("*", power, factor)
        else:
            power = _power(ev, factor, n)
        return ev.arithmetic("-", power, ev.number(1))
    # Fractional-dollar quotation uses a decimal digit scale based on the
    # denominator's integer magnitude, not a percent or guessed currency.
    amount, denominator = args
    n = base._integer(denominator)
    if n < 0:
        raise base.FormulaError("#NUM!", "Fractional dollar denominator is negative")
    if n == 0:
        raise base.FormulaError("#DIV/0!", "Fractional dollar denominator is zero")
    if n > 1000000:
        raise ValueError("Fractional-dollar denominator exceeds the bounded contract")
    scale = ev.number(10 ** len(str(n - 1)) if n > 1 else 1)
    whole = ev.number(_integer(ev, amount))
    fraction = ev.arithmetic("-", amount, whole)
    if name == "DOLLARDE":
        converted = ev.arithmetic("/", ev.arithmetic("*", fraction, scale), denominator)
    else:
        converted = ev.arithmetic("/", ev.arithmetic("*", fraction, denominator), scale)
    return ev.arithmetic("+", whole, converted)


def _financial(ev, name, args):
    if name in {"FVSCHEDULE", "EFFECT", "DOLLARDE", "DOLLARFR"}:
        return _financial_additions(ev, name, args)
    if name in {"CUMIPMT", "CUMPRINC"}:
        return _cumulative(ev, name, args)
    if name == "DDB":
        return _declining_balance(ev, args)
    if name == "NPV":
        if len(args) < 2:
            raise ValueError("NPV requires a rate and future cash flows")
        rate = args[0]
        ev.numbers([rate])
        cashflows = _numeric_cells(ev, args[1:])
        oneplus = ev.arithmetic("+", ev.number(1), rate)
        if not oneplus.numerator:
            raise base.FormulaError("#DIV/0!", "NPV rate cannot be negative one")
        if ev.independent:
            # Horner form differs from discounting every period independently.
            result = ev.number(0)
            for cash in reversed(cashflows):
                result = ev.arithmetic("/", ev.arithmetic("+", result, cash), oneplus)
            return result
        return _sum(ev, (ev.arithmetic("/", cash, _power(ev, oneplus, i)) for i, cash in enumerate(cashflows, 1)))
    if name in {"SLN", "SYD"}:
        base._arity(name, args, 3 if name == "SLN" else 4)
        ev.numbers(args)
        cost, salvage, life = args[:3]
        if life.numerator <= 0:
            raise base.FormulaError("#NUM!", "Depreciation life must be positive")
        amount = ev.arithmetic("-", cost, salvage)
        if name == "SLN":
            return ev.arithmetic("/", amount, life)
        period = args[3]
        if ev.compare(period, ev.number(0)) <= 0 or ev.compare(period, life) > 0:
            raise base.FormulaError("#NUM!", "Depreciation period outside life")
        remaining = ev.arithmetic("+", ev.arithmetic("-", life, period), ev.number(1))
        return ev.arithmetic("/", ev.arithmetic("*", ev.arithmetic("*", amount, remaining), ev.number(2)),
                             ev.arithmetic("*", life, ev.arithmetic("+", life, ev.number(1))))
    is_interest = name in {"IPMT", "PPMT"}
    base._arity(name, args, 4 if is_interest else 3, 6 if is_interest else 5)
    ev.numbers(args)
    if is_interest:
        rate, per, periods, present = args[:4]
        period = base._integer(per)
        future = args[4] if len(args) >= 5 else ev.number(0)
        when = base._integer(args[5]) if len(args) == 6 else 0
    else:
        rate, periods, amount = args[:3]
        other = args[3] if len(args) >= 4 else ev.number(0)
        when = base._integer(args[4]) if len(args) == 5 else 0
        present, future = (amount, other) if name == "PMT" else (other, ev.number(0)) if name == "FV" else (ev.number(0), other)
    count = base._integer(periods)
    if not 1 <= count <= 10000 or when not in {0, 1}:
        raise base.FormulaError("#NUM!", "Financial functions require positive integral periods and payment timing zero or one")
    if is_interest and not 1 <= period <= count:
        raise base.FormulaError("#NUM!", "Interest period outside loan duration")
    one = ev.number(1)
    growth = ev.arithmetic("+", one, rate)
    if growth.numerator <= 0:
        raise base.FormulaError("#NUM!", "Rate must exceed negative one")
    power = _power(ev, growth, count)
    annuity = ev.number(count) if rate.numerator == 0 else ev.arithmetic("/", ev.arithmetic("-", power, one), rate)
    annuity = ev.arithmetic("*", annuity, ev.arithmetic("+", one, ev.arithmetic("*", rate, ev.number(when))))
    if name == "FV":
        return _neg(ev, ev.arithmetic("+", ev.arithmetic("*", present, power), ev.arithmetic("*", amount, annuity)))
    if name == "PV":
        return _neg(ev, ev.arithmetic("/", ev.arithmetic("+", future, ev.arithmetic("*", amount, annuity)), power))
    payment = _neg(ev, ev.arithmetic("/", ev.arithmetic("+", ev.arithmetic("*", present, power), future), annuity))
    if name == "PMT":
        return payment
    if when == 1 and period == 1:
        interest = ev.number(0)
    else:
        if ev.independent:
            balance = present
            for k in range(1, period):
                balance = ev.arithmetic("+", balance, payment) if when == 1 and k == 1 else ev.arithmetic("+", ev.arithmetic("*", balance, growth), payment)
            interest = _neg(ev, ev.arithmetic("*", balance, rate))
        else:
            elapsed = period - 1
            prior_growth = _power(ev, growth, elapsed)
            prior_annuity = ev.number(elapsed) if rate.numerator == 0 else ev.arithmetic("/", ev.arithmetic("-", prior_growth, one), rate)
            balance = ev.arithmetic("+", ev.arithmetic("*", present, prior_growth), ev.arithmetic("*", payment, ev.arithmetic("*", prior_annuity, growth if when else one)))
            interest = _neg(ev, ev.arithmetic("*", balance, rate))
            if when:
                interest = ev.arithmetic("/", interest, growth)
    return interest if name == "IPMT" else ev.arithmetic("-", payment, interest)


def _weekend(value):
    if isinstance(value, str):
        if not re.fullmatch("[01]{7}", value) or value == "1111111":
            raise base.FormulaError("#VALUE!", "Weekend mask must contain seven binary digits and a working day")
        return {i for i, c in enumerate(value) if c == "1"}
    code = base._integer(value)
    if 1 <= code <= 7:
        first = (code + 4) % 7
        return {first, (first + 1) % 7}
    if 11 <= code <= 17:
        return {(code - 5) % 7}
    raise base.FormulaError("#NUM!", "Invalid weekend code")


def _clock(ev, name, args):
    """Clock values are exact fractions of a day, independent of the workbook epoch."""
    base._arity(name, args, 3 if name == "TIME" else 1)
    ev.numbers(args)
    if name == "TIME":
        hour, minute, second = map(base._integer, args)
        if any(abs(component) > 32767 for component in (hour, minute, second)):
            raise ValueError("TIME component exceeds the supported integer range")
        if ev.independent:
            elapsed = timedelta(hours=hour, minutes=minute, seconds=second)
            valid, remainder = elapsed.days >= 0, elapsed.seconds
        else:
            total = (hour * 60 + minute) * 60 + second
            valid, remainder = total >= 0, total % 86400
        if not valid:
            raise base.FormulaError("#NUM!", "TIME cannot represent a negative duration")
        # Nonterminating seconds/day stay rational inside nested functions.
        # Publication still requires an explicit rounding rule in that case.
        return ev.arithmetic("/", ev.number(remainder), ev.number(86400))

    serial = args[0]
    if serial.numerator < 0:
        raise base.FormulaError("#NUM!", "Negative time serial")
    # Do not silently wrap an out-of-calendar serial into a valid clock time.
    limit = base.dates.date_serial(date.max, ev.date_system, ev.independent) + 1
    if serial.numerator >= limit * serial.denominator:
        raise ValueError("Time serial exceeds the workbook calendar")

    # OOXML day fractions can land just short of an integral minute when
    # serialized to 15 significant figures. Resolve HOURS and MINUTES at
    # millisecond precision. SECOND rounds within the minute independently.
    scale = 1 if name == "SECOND" else 1000
    if ev.independent:
        ticks = ev.arithmetic("*", serial, ev.number(86400 * scale))
        rounded = int(ev.finish(ticks, {"places": 0, "mode": "half_up"}))
        clock = timedelta(seconds=(rounded // scale) % 86400)
        hours, remainder = divmod(clock.seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return ev.number({"HOUR": hours, "MINUTE": minutes, "SECOND": seconds}[name])
    denominator = serial.denominator
    ticks = (serial.numerator % denominator) * (86400 * scale)
    rounded = (2 * ticks + denominator) // (2 * denominator)
    unit, modulus = {"HOUR": (3600, 24), "MINUTE": (60, 60), "SECOND": (1, 60)}[name]
    return ev.number((rounded // (scale * unit)) % modulus)


def _calendar(ev, name, args):
    if name in CLOCK:
        return _clock(ev, name, args)
    if name == "ISOWEEKNUM":
        base._arity(name, args, 1)
        return ev.number(base._day(ev, args[0]).isocalendar().week)
    if name == "WEEKDAY":
        base._arity(name, args, 1, 2)
        day = base._day(ev, args[0]).weekday()
        mode = base._integer(args[1]) if len(args) == 2 else 1
        if mode == 1:
            value = (day + 1) % 7 + 1
        elif mode in {2, 11}:
            value = day + 1
        elif mode == 3:
            value = day
        elif 12 <= mode <= 17:
            value = (day - (mode - 11)) % 7 + 1
        else:
            raise base.FormulaError("#NUM!", "Unsupported WEEKDAY return type")
        return ev.number(value)
    intl = name.endswith(".INTL")
    base._arity(name, args, 2, 4 if intl else 3)
    start = base._day(ev, args[0])
    weekends = _weekend(args[2]) if intl and len(args) >= 3 else {5, 6}
    holiday_arg = args[3] if intl and len(args) == 4 else args[2] if not intl and len(args) == 3 else None
    holidays = {base._day(ev, value) for value in base._flat(holiday_arg)} if holiday_arg is not None else set()
    def working(day):
        weekday = (day.toordinal() - 1) % 7 if ev.independent else day.weekday()
        return weekday not in weekends and day not in holidays
    if name.startswith("NETWORKDAYS"):
        end = base._day(ev, args[1])
        lo, hi = sorted((start, end))
        count = (hi - lo).days + 1
        if count > 366000:
            raise ValueError("Working-day interval exceeds resource budget")
        if ev.independent:
            total = sum(working(lo + timedelta(days=n)) for n in range(count))
        else:
            weeks, remainder = divmod(count, 7)
            total = weeks * (7 - len(weekends))
            total += sum((lo + timedelta(days=n)).weekday() not in weekends for n in range(remainder))
            total -= sum(lo <= h <= hi and h.weekday() not in weekends for h in holidays)
        return ev.number(total * (1 if end >= start else -1))
    offset = base._integer(args[1])
    if abs(offset) > 100000:
        raise ValueError("Working-day offset exceeds resource budget")
    remaining = abs(offset)
    step = timedelta(days=1 if offset >= 0 else -1)
    result = start
    scanned = 0
    while remaining:
        result += step
        scanned += 1
        if scanned > 800000:
            raise ValueError("Working-day search exceeds resource budget")
        remaining -= int(working(result))
    return ev.number(base.dates.date_serial(result, ev.date_system, ev.independent))


def _format(ev, value, pattern):
    base._text(pattern)
    date_patterns = {"yyyy-mm-dd": "%Y-%m-%d", "dd/mm/yyyy": "%d/%m/%Y", "mm/dd/yyyy": "%m/%d/%Y"}
    if pattern.lower() in date_patterns:
        return base._day(ev, value).strftime(date_patterns[pattern.lower()])
    match = re.fullmatch(r"(0|#,##0)(?:\.(0{1,100}))?(%)?", pattern)
    if not match:
        raise ValueError("TEXT requires a supported explicit decimal or calendar format")
    ev.numbers([value])
    whole, decimals, percent = match.groups()
    decimals = len(decimals or "")
    if percent:
        value = ev.arithmetic("*", value, ev.number(100))
    rounded = ev.finish(value, {"places": decimals, "mode": "half_up"})
    return format(rounded, ("," if whole.startswith("#") else "") + f".{decimals}f") + ("%" if percent else "")


def _text(ev, name, args):
    if name in {"CONCAT", "TEXTJOIN"}:
        if name == "TEXTJOIN":
            if len(args) < 3 or type(args[1]) is not bool:
                raise ValueError("TEXTJOIN requires delimiter, Boolean ignore-empty and values")
            delimiter, ignore, values = base._text(args[0]), args[1], args[2:]
        else:
            if not args:
                raise ValueError("CONCAT requires values")
            delimiter, ignore, values = "", False, args
        texts = [base.scalar_text(ev, v) for a in values for v in base._flat(a)]
        return delimiter.join(t for t in texts if not ignore or t != "")
    if name in {"NUMBERVALUE", "VALUE"}:
        base._arity(name, args, 1, 1 if name == "VALUE" else 3)
        text = base._text(args[0]).strip()
        if name == "VALUE" and text.startswith("("):
            from .numeric_literals import parse_number_literal
            parsed = parse_number_literal(text)
            if parsed is None:
                raise base.FormulaError("#VALUE!", "Invalid accounting amount")
            return ev.number(parsed)
        decimal = base._text(args[1]) if len(args) >= 2 else "."
        group = base._text(args[2]) if len(args) == 3 else ","
        if len(decimal) != 1 or len(group) != 1 or decimal == group or decimal.isdigit() or group.isdigit():
            raise ValueError("NUMBERVALUE needs distinct single-character separators")
        percentages = len(text) - len(text.rstrip("%"))
        if percentages > 4:
            raise ValueError("Percentage conversion exceeds limit")
        text = text.rstrip("%").replace(" ", "")
        if text.count(decimal) > 1 or (decimal in text and group in text.split(decimal)[1]):
            raise base.FormulaError("#VALUE!", "Invalid numeric grouping")
        normalized = text.replace(group, "").replace(decimal, ".")
        value = ev.number(normalized)
        return ev.arithmetic("/", value, _power(ev, ev.number(100), percentages))
    if name == "TEXT":
        base._arity(name, args, 2)
        return _format(ev, args[0], args[1])
    if name in {"CLEAN", "PROPER"}:
        base._arity(name, args, 1)
        value = base._text(args[0])
        return "".join(c for c in value if ord(c) >= 32) if name == "CLEAN" else value.title()
    if name == "REPT":
        base._arity(name, args, 2)
        text, count = base._text(args[0]), base._integer(args[1])
        if count < 0 or count * len(text.encode("utf-16-le")) // 2 > 32767:
            raise ValueError("REPT exceeds cell capacity or has a negative count")
        return text * count
    if name == "SUBSTITUTE":
        base._arity(name, args, 3, 4)
        text, old, new = map(base._text, args[:3])
        if not old:
            return text
        if len(args) == 3:
            return text.replace(old, new)
        instance = base._integer(args[3])
        if instance <= 0:
            raise base.FormulaError("#VALUE!", "SUBSTITUTE instance must be positive")
        position, start = -1, 0
        for _ in range(min(instance, len(text) + 1)):
            position = text.find(old, start)
            if position < 0:
                return text
            start = position + len(old)
        return text[:position] + new + text[position+len(old):]
    if name == "REPLACE":
        base._arity(name, args, 4)
        text, start, count, new = base._text(args[0]), base._integer(args[1]), base._integer(args[2]), base._text(args[3])
        if start < 1 or count < 0:
            raise base.FormulaError("#VALUE!", "Invalid replacement span")
        return text[:start-1] + new + text[start-1+count:]
    base._arity(name, args, 2, 3)
    needle, text = base._text(args[0]), base._text(args[1])
    start = base._integer(args[2]) if len(args) == 3 else 1
    if not 1 <= start <= len(text) + 1:
        raise base.FormulaError("#VALUE!", "Text search starts outside the string")
    if name == "FIND":
        found = text.find(needle, start-1)
    else:
        match = re.search(wildcard_pattern(needle, whole=False), text[start-1:], re.IGNORECASE | re.DOTALL)
        found = match.start() + start - 1 if match else -1
    if found < 0:
        raise base.FormulaError("#VALUE!", "Text search has no match")
    return ev.number(found + 1)


def apply(ev, name, args):
    if name in audit_extensions.FUNCTIONS:
        return audit_extensions.apply(ev, name, args)
    if name in statistics.FUNCTIONS:
        return statistics.apply(ev, name, args)
    if name in MATH:
        return _math(ev, name, args)
    if name in STATS:
        return _stats(ev, name, args)
    if name in FINANCIAL:
        return _financial(ev, name, args)
    if name in CALENDAR:
        return _calendar(ev, name, args)
    if name in TEXT:
        return _text(ev, name, args)
    base._arity(name, args, 1)
    value = args[0]
    numeric = hasattr(value, "denominator") and type(value) is not bool
    if name == "N":
        return value if numeric else ev.number(int(value) if type(value) is bool else 0)
    if name == "T":
        return value if isinstance(value, str) else ""
    return {"ISNUMBER": numeric, "ISTEXT": isinstance(value, str), "ISLOGICAL": type(value) is bool,
            "ISBLANK": isinstance(value, base.Blank)}[name]


def lazy(ev, name, args, child):
    if name == "NA":
        base._arity(name, args, 0)
        raise base.FormulaError("#N/A", "Explicit NA worksheet result")
    if name in {"IFERROR", "IFNA", "ISERROR", "ISNA"}:
        base._arity(name, args, 1 if name.startswith("IS") else 2)
        try:
            result = child(args[0])
        except base.FormulaError as exc:
            if name in {"IFNA", "ISNA"} and exc.code != "#N/A":
                if name == "ISNA":
                    return False
                raise
            return True if name.startswith("IS") else child(args[1])
        return False if name.startswith("IS") else result
    if name == "CHOOSE":
        if len(args) < 2:
            raise ValueError("CHOOSE requires an index and values")
        index = base._integer(child(args[0]))
        if not 1 <= index < len(args):
            raise base.FormulaError("#VALUE!", "CHOOSE index is out of range")
        return child(args[index])
    if name == "IFS":
        if not args or len(args) % 2:
            raise ValueError("IFS requires condition/value pairs")
        for condition, result in zip(args[::2], args[1::2]):
            tested = child(condition)
            if type(tested) is not bool:
                raise ValueError("IFS conditions must be explicit Booleans")
            if tested:
                return child(result)
        raise base.FormulaError("#N/A", "No IFS condition is true")
    if len(args) < 3:
        raise ValueError("SWITCH requires a value and match/result pairs")
    tested = child(args[0])
    for i in range(1, len(args)-1, 2):
        if ev.compare(tested, child(args[i])) == 0:
            return child(args[i+1])
    if len(args) % 2 == 0:
        return child(args[-1])
    raise base.FormulaError("#N/A", "SWITCH has no matching value or default")
