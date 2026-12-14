"""Exact statistical worksheet reductions with separate arithmetic reconstructions.

These functions do not train models, extrapolate missing observations, execute
external code, or silently approximate a nonterminating decimal result.
"""
from functools import cmp_to_key
from . import formula_functions as base

MOMENTS = {"VAR.P", "VAR.S", "VARP", "VAR", "DEVSQ", "AVERAGEDEV", "AVEDEV"}
PAIRED = {"COVARIANCE.P", "COVARIANCE.S", "COVAR", "SLOPE", "INTERCEPT", "FORECAST.LINEAR", "FORECAST", "RSQ"}
QUANTILES = {"PERCENTILE.INC", "PERCENTILE.EXC", "PERCENTILE", "QUARTILE.INC", "QUARTILE.EXC", "QUARTILE"}
FUNCTIONS = MOMENTS | PAIRED | QUANTILES | {"RANK.AVG"}


def _numeric(value):
    return not isinstance(value, bool) and hasattr(value, "denominator") and hasattr(value, "numerator")


def _number_list(ev, args):
    if not args:
        raise ValueError("A statistical function requires an observed population")
    result = []
    for arg in args:
        if isinstance(arg, base.Area):
            result.extend(cell for cell in base._flat(arg) if _numeric(cell))
        else:
            ev.numbers([arg])
            result.append(arg)
    if len(result) > 100000:
        raise ValueError("Statistical population exceeds the existing bounded range contract")
    return result


def _sum(ev, values):
    result = ev.number(0)
    for value in values:
        result = ev.arithmetic("+", result, value)
    return result


def _product(ev, a, b):
    return ev.arithmetic("*", a, b)


def _mean(ev, values):
    return ev.arithmetic("/", _sum(ev, values), ev.number(len(values)))


def _centered(ev, x, y):
    if ev.independent:
        # Independent raw-moment identity; unlike floating point, exact
        # rational cancellation cannot lose a small variance at high offsets.
        total = _sum(ev, (_product(ev, a, b) for a, b in reversed(list(zip(x, y, strict=True)))))
        correction = ev.arithmetic("/", _product(ev, _sum(ev, x), _sum(ev, y)), ev.number(len(x)))
        return ev.arithmetic("-", total, correction)
    mx, my = _mean(ev, x), _mean(ev, y)
    return _sum(ev, (_product(ev, ev.arithmetic("-", a, mx), ev.arithmetic("-", b, my))
                     for a, b in zip(x, y, strict=True)))


def _moments(ev, name, args):
    values = _number_list(ev, args)
    sample = name in {"VAR.S", "VAR"}
    if len(values) < (2 if sample else 1):
        raise base.FormulaError("#DIV/0!", "Insufficient numeric observations")
    if name in {"AVEDEV", "AVERAGEDEV"}:
        mean = _mean(ev, values)
        if ev.independent:
            deviations = [ev.arithmetic("-", max((value, mean), key=cmp_to_key(ev.compare)),
                                        min((value, mean), key=cmp_to_key(ev.compare))) for value in values]
        else:
            zero = ev.number(0)
            deviations = [d if d.numerator >= 0 else ev.arithmetic("-", zero, d)
                          for d in (ev.arithmetic("-", value, mean) for value in values)]
        return _mean(ev, deviations)
    squares = _centered(ev, values, values)
    return squares if name == "DEVSQ" else ev.arithmetic("/", squares, ev.number(len(values) - int(sample)))


def _paired(ev, name, args):
    forecast = name in {"FORECAST.LINEAR", "FORECAST"}
    base._arity(name, args, 3 if forecast else 2)
    if forecast:
        ev.numbers([args[0]])
    a, b = args[-2:]
    # Require identical physical shapes and numeric pairs. Do not separately
    # compact each vector and accidentally match different source positions.
    left, right = base._matrix(a), base._matrix(b)
    if (len(left), len(left[0])) != (len(right), len(right[0])):
        raise base.FormulaError("#N/A", "Paired statistical ranges differ in shape")
    y, x = base._flat(a), base._flat(b)
    if len(x) > 100000:
        raise ValueError("Paired statistical population exceeds the range budget")
    if not all(_numeric(v) for v in x + y):
        raise ValueError("Paired statistics require corresponding numeric cells; normalize nonnumeric pairs explicitly")
    if len(x) < (1 if name in {"COVARIANCE.P", "COVAR"} else 2):
        raise base.FormulaError("#DIV/0!", "Insufficient corresponding numeric observations")
    cross = _centered(ev, x, y)
    if name in {"COVARIANCE.P", "COVARIANCE.S", "COVAR"}:
        return ev.arithmetic("/", cross, ev.number(len(x) - int(name == "COVARIANCE.S")))
    xx = _centered(ev, x, x)
    if xx.numerator == 0:
        raise base.FormulaError("#DIV/0!", "Regression input has no variation")
    if name == "RSQ":
        yy = _centered(ev, y, y)
        if yy.numerator == 0:
            raise base.FormulaError("#DIV/0!", "Regression response has no variation")
        return ev.arithmetic("/", _product(ev, cross, cross), _product(ev, xx, yy))
    slope = ev.arithmetic("/", cross, xx)
    if name == "SLOPE":
        return slope
    mx, my = _mean(ev, x), _mean(ev, y)
    if forecast and ev.independent:
        return ev.arithmetic("+", my, _product(ev, slope, ev.arithmetic("-", args[0], mx)))
    intercept = ev.arithmetic("-", my, _product(ev, slope, mx))
    return ev.arithmetic("+", intercept, _product(ev, slope, args[0])) if forecast else intercept


def _quantile(ev, name, args):
    base._arity(name, args, 2)
    values = _number_list(ev, args[:1])
    if not values:
        raise base.FormulaError("#NUM!", "An empty population has no quantile")
    values.sort(key=cmp_to_key(ev.compare))
    ev.numbers([args[1]])
    k = args[1]
    exclusive = name.endswith(".EXC")
    if name.startswith("QUARTILE"):
        q = base._integer(k)
        if not (1 <= q <= 3 if exclusive else 0 <= q <= 4):
            raise base.FormulaError("#NUM!", "Quartile index is outside the declared method")
        k = ev.arithmetic("/", ev.number(q), ev.number(4))
    if ev.compare(k, ev.number(0)) < 0 or ev.compare(k, ev.number(1)) > 0:
        raise base.FormulaError("#NUM!", "Quantile probability must lie between zero and one")
    n = len(values)
    rank = ev.arithmetic("*", k, ev.number(n + 1 if exclusive else n - 1))
    if exclusive:
        rank = ev.arithmetic("-", rank, ev.number(1))
    if ev.compare(rank, ev.number(0)) < 0 or ev.compare(rank, ev.number(n - 1)) > 0:
        raise base.FormulaError("#NUM!", "Exclusive quantile lies outside the observed interpolation range")
    index, residue = divmod(rank.numerator, rank.denominator)
    if not residue:
        return values[index]
    f = ev.arithmetic("/", ev.number(residue), ev.number(rank.denominator))
    lo, hi = values[index:index + 2]
    if ev.independent:
        return ev.arithmetic("+", _product(ev, lo, ev.arithmetic("-", ev.number(1), f)), _product(ev, hi, f))
    return ev.arithmetic("+", lo, _product(ev, f, ev.arithmetic("-", hi, lo)))


def _average_rank(ev, args):
    base._arity("RANK.AVG", args, 2, 3)
    target = args[0]
    ev.numbers([target])
    values = _number_list(ev, args[1:2])
    ascending = len(args) == 3 and base._integer(args[2]) != 0
    equal = sum(ev.compare(target, value) == 0 for value in values)
    if not equal:
        raise base.FormulaError("#N/A", "The ranked number is absent")
    if ev.independent:
        ordered = sorted(values, key=cmp_to_key(ev.compare), reverse=not ascending)
        ranks = [index for index, value in enumerate(ordered, 1) if ev.compare(target, value) == 0]
        return ev.arithmetic("/", ev.number(sum(ranks)), ev.number(len(ranks)))
    ahead = sum(ev.compare(target, value) == (1 if ascending else -1) for value in values)
    return ev.arithmetic("/", ev.number(2 * ahead + equal + 1), ev.number(2))


def apply(ev, name, args):
    if name in MOMENTS:
        return _moments(ev, name, args)
    if name in PAIRED:
        return _paired(ev, name, args)
    if name in QUANTILES:
        return _quantile(ev, name, args)
    if name == "RANK.AVG":
        return _average_rank(ev, args)
    raise ValueError("Unknown statistical function")
