"""A bounded decimal expression language. No Python or workbook code is executed."""
from dataclasses import dataclass
from decimal import Decimal, Inexact, InvalidOperation, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
from fractions import Fraction
from math import gcd
import re

from . import formula_functions as fx
from . import formula_extended as extended
from . import calendar_math, formula_arrays as arrays


class ExpressionError(ValueError):
    pass


_NUM = r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?"
_NUMERIC = re.compile(r"[+-]?" + _NUM + r"\Z")
# No grouping, currency, dates, exponent, padding or locale-sensitive separators.
# An integer spelled using up to 15 digits is representable exactly by Excel.
_EXCEL_INTEGER_TEXT = re.compile(r"(?:0|[1-9][0-9]{0,14})")
_ARITHMETIC = {"+", "-", "*", "/", "^"}
_TOKEN = re.compile(
    r"(?P<space>\s+)|(?P<number>" + _NUM + r")|"
    r"(?P<field>\[[^\[\]\r\n]+\])|(?P<string>\"(?:[^\"]|\"\")*\")|"
    r"(?P<excel>(?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!\$?[A-Za-z]{1,3}\$?[1-9][0-9]*)|"
    r"(?P<name>\$?[A-Za-z_][A-Za-z0-9_.$]*)|(?P<op><=|>=|<>|!=|==|[()+*/^&=<>,%\-])"
)
_BP = {"=": 10, "==": 10, "!=": 10, "<>": 10, "<": 10, ">": 10, "<=": 10, ">=": 10,
       "&": 15, "+": 20, "-": 20, "*": 30, "/": 30, "^": 50}
_FUNCTIONS = fx.EXTRA | extended.FUNCTIONS | arrays.FUNCTIONS | {"ABS", "ROUND", "IF", "PERCENT_POINTS", "POSTING_AMOUNT", "FX_CONVERT", "UNIT_CONVERT"}
fx.RANGE_FUNCTIONS.update(extended.RANGE_FUNCTIONS | arrays.FUNCTIONS)
_MODES = {"half_even", "half_up", "down"}
_MAX_BITS = 4096


def _tokens(source):
    if not isinstance(source, str) or not source or len(source) > 16000:
        raise ExpressionError("Expected an expression of at most 16000 characters")
    source = source.strip()
    if source.startswith("="):
        source = source[1:]
    tokens = []
    pos = 0
    while pos < len(source):
        m = _TOKEN.match(source, pos)
        if not m:
            raise ExpressionError(f"Unsupported character at position {pos + 1}")
        pos = m.end()
        if m.lastgroup != "space":
            tokens.append((m.lastgroup, m.group()))
            if len(tokens) > 1000:
                raise ExpressionError("Expression token limit exceeded")
    return tokens + [("end", "")]


class _Parser:
    def __init__(self, source):
        self.excel = isinstance(source, str) and source.lstrip().startswith("=")
        self.items = _tokens(source)
        self.index = 0

    def take(self):
        token = self.items[self.index]
        self.index += 1
        return token

    def expect(self, value):
        if self.take()[1] != value:
            raise ExpressionError(f"Expected {value!r}")

    def parse(self, minimum=0, depth=0):
        if depth > 64:
            raise ExpressionError("Expression nesting limit exceeded")
        kind, token = self.take()
        if kind == "number":
            left = ("number", token)
        elif kind == "string":
            left = ("string", token[1:-1].replace('""', '"'))
        elif kind == "field":
            left = ("variable", token[1:-1])
        elif kind in ("name", "excel"):
            if self.items[self.index][1] == "(":
                function = arrays.function_name(token)
                if function not in _FUNCTIONS:
                    raise ExpressionError(f"Unsupported function {token}")
                self.take()
                args = []
                if self.items[self.index][1] != ")":
                    while True:
                        if self.excel and function in arrays.OPTION_DEFAULTS and self.items[self.index][1] in (",", ")"):
                            args.append(arrays.default_operand(function, len(args)))
                        else:
                            args.append(self.parse(0, depth + 1))
                        if self.items[self.index][1] != ",":
                            break
                        self.take()
                self.expect(")")
                if function == "POSTING_AMOUNT":
                    from .audit_posting import validate_args
                    if self.excel:
                        raise ExpressionError("POSTING_AMOUNT is an audit primitive, not a native Excel function")
                    validate_args(args)
                elif function in {"FX_CONVERT", "UNIT_CONVERT"}:
                    from .audit_conversion import validate_args as validate_conversion
                    if self.excel:
                        raise ExpressionError("Conversion primitives are audit expressions, not native Excel functions")
                    validate_conversion(function, args)
                left = ("call", function, args)
            elif token.upper() in ("TRUE", "FALSE"):
                left = ("bool", token.upper() == "TRUE")
            else:
                left = ("variable", token)
        elif token in ("+", "-"):
            left = ("unary", token, self.parse(60 if self.excel else 40, depth + 1))
        elif token == "(":
            left = self.parse(0, depth + 1)
            self.expect(")")
        else:
            raise ExpressionError("Expected a value, variable or parenthesized expression")
        while True:
            op = self.items[self.index][1]
            if op == "%" and self.excel:
                if 70 < minimum:
                    return left
                self.take()
                left = ("unary", "%", left)
                continue
            power = _BP.get(op, -1)
            if power < minimum:
                return left
            self.take()
            right = self.parse(power if op == "^" and not self.excel else power + 1, depth + 1)
            left = ("binary", op, left, right)


def _literal_as_integer(node):
    """Only direct formula literals qualify. Never infer provenance from a runtime value."""
    if node[0] == "bool":
        return int(node[1])
    if node[0] == "string" and _EXCEL_INTEGER_TEXT.fullmatch(node[1]):
        return int(node[1])
    return None


def _excel_literal_rule(node):
    """The evaluator and generated-plan guard share the same syntactic boundary."""
    if node[0] == "binary":
        if node[1] in _ARITHMETIC and any(_literal_as_integer(arg) is not None for arg in node[2:]):
            return "arithmetic"
        if node[1] in {"=", "<>", "<", ">", "<=", ">="} and {node[2][0], node[3][0]} == {"number", "string"}:
            return "comparison"
    if node[:2] == ("call", "COUNT") and any(_literal_as_integer(arg) is not None for arg in node[2]):
        return "count"
    return None


def _decimal(value):
    if isinstance(value, Decimal):
        dec = value
    elif type(value) is int:
        if value.bit_length() > _MAX_BITS:
            raise ExpressionError("Numeric value is outside the supported magnitude")
        dec = Decimal(value)
    else:
        if not isinstance(value, str) or len(value) > 1300 or not _NUMERIC.fullmatch(value):
            raise ExpressionError("Expected an exact decimal value")
        try:
            dec = Decimal(value)
        except InvalidOperation as exc:
            raise ExpressionError("Invalid decimal literal") from exc
    if not dec.is_finite() or len(dec.as_tuple().digits) > 1200 or abs(dec.as_tuple().exponent) > 1200:
        raise ExpressionError("Numeric value is outside the supported magnitude")
    return dec


def _bounded(a, b):
    if not b:
        raise ExpressionError("Division by zero")
    if max(abs(a).bit_length(), abs(b).bit_length()) > _MAX_BITS:
        raise ExpressionError("Exact intermediate exceeds arithmetic limit")


def _finish(a, b, rounding):
    if rounding is not None:
        if not isinstance(rounding, dict):
            raise ExpressionError("Invalid rounding policy")
        places, mode = rounding.get("places"), rounding.get("mode")
        if type(places) is not int or abs(places) > 100 or not isinstance(mode, str) or mode not in _MODES:
            raise ExpressionError("Rounding needs places between -100 and 100 and an explicit mode")
        n, d = abs(a) * 10 ** max(places, 0), b * 10 ** max(-places, 0)
        q, r = divmod(n, d)
        tie_up = mode == "half_up" or (mode == "half_even" and q % 2)
        if mode != "down" and (2 * r > d or (2 * r == d and tie_up)):
            q += 1
        return Decimal((int(a < 0 and bool(q)), tuple(map(int, str(q))), -places))
    denom, twos, fives = b, 0, 0
    while denom % 2 == 0:
        denom //= 2
        twos += 1
    while denom % 5 == 0:
        denom //= 5
        fives += 1
    if denom != 1:
        raise ExpressionError("Nonterminating decimal result requires explicit rounding")
    places = max(twos, fives)
    coefficient = abs(a) * 2 ** (places - twos) * 5 ** (places - fives)
    return Decimal((int(a < 0), tuple(map(int, str(coefficient))), -places))


def _finish_independent(a, b, rounding):
    # With at most B bits in each integer, 3B decimal digits suffice both for
    # every terminating quotient and to distinguish a non-tie from a tie.
    with localcontext() as ctx:
        ctx.prec = max(32, 3 * max(abs(a).bit_length(), b.bit_length()) + 256)
        if rounding is None:
            ctx.traps[Inexact] = True
            try:
                return Decimal(a) / Decimal(b)
            except Inexact as exc:
                raise ExpressionError("Nonterminating decimal result requires explicit rounding") from exc
        if not isinstance(rounding, dict):
            raise ExpressionError("Invalid rounding policy")
        places, mode = rounding.get("places"), rounding.get("mode")
        modes = {"half_even": ROUND_HALF_EVEN, "half_up": ROUND_HALF_UP, "down": ROUND_DOWN}
        if type(places) is not int or abs(places) > 100 or not isinstance(mode, str) or mode not in modes:
            raise ExpressionError("Invalid decimal rounding policy")
        ctx.traps[Inexact] = False
        return (Decimal(a) / Decimal(b)).quantize(Decimal((0, (1,), -places)), rounding=modes[mode])


@dataclass(frozen=True)
class _Ratio:
    """Independent representation for verification; integer arithmetic throughout."""
    numerator: int
    denominator: int

    @classmethod
    def make(cls, a, b=1):
        if not b:
            raise ExpressionError("Division by zero")
        factor = gcd(a, b) * (-1 if b < 0 else 1)
        a, b = a // factor, b // factor
        _bounded(a, b)
        return cls(a, b)

    def arithmetic(self, op, other):
        a, b, c, d = self.numerator, self.denominator, other.numerator, other.denominator
        if op == "+":
            return self.make(a*d + b*c, b*d)
        if op == "-":
            return self.make(a*d - b*c, b*d)
        if op == "*":
            return self.make(a*c, b*d)
        if op == "/":
            return self.make(a*d, b*c)
        if op == "^":
            if c < 0:
                return self.make(b**(-c), a**(-c))
            return self.make(a**c, b**c)
        raise ExpressionError("Unknown operator")


class _Evaluator:
    def __init__(self, variables, independent, date_system="1900", excel=False):
        if not isinstance(variables, dict):
            raise ExpressionError("Variables must be a mapping")
        self.variables = variables
        self.independent = independent
        if date_system not in ("1900", "1904"):
            raise ExpressionError("Unknown workbook date system")
        self.date_system = date_system
        self.excel = excel
        self.arrays = False
        self.generated_cells = 0

    def array_result(self, value):
        self.generated_cells += len(value.rows) * len(value.rows[0])
        if self.generated_cells > 5 * arrays.LIMIT:
            raise ExpressionError("Dynamic formula intermediate cell budget exceeded")
        return value

    def finish(self, value, rounding=None):
        calculate = _finish_independent if self.independent else _finish
        return calculate(value.numerator, value.denominator, rounding)

    def bind(self, value):
        if isinstance(value, fx.Area):
            rows = value.rows
            if (not rows or not rows[0] or len(rows) * len(rows[0]) > 100000
                    or any(len(row) != len(rows[0]) for row in rows)):
                raise ExpressionError("Expected a bounded rectangular formula range")
            return fx.Area(tuple(tuple(self.bind(v) for v in row) for row in rows))
        if isinstance(value, fx.Scalar):
            if value.kind == "blank" and value.value is None:
                return fx.BLANK
            if value.kind == "e" and value.value in {"#N/A", "#VALUE!", "#REF!", "#DIV/0!", "#NUM!", "#NAME?", "#NULL!"}:
                raise fx.FormulaError(value.value, "Verified workbook error " + value.value)
            if value.kind in ("s", "str", "inlineStr", "text") and isinstance(value.value, str):
                return value.value
            if value.kind in ("b", "boolean") and isinstance(value.value, bool):
                return value.value
            if value.kind == "d":
                raw = re.sub(r"T00:00:00(?:\.0+)?$", "", value.value)
                day = calendar_math.iso_day(raw)
                return self.number(calendar_math.date_serial(day, self.date_system, self.independent))
            if value.kind in ("number", "decimal", "n"):
                return self.number(value.value)
            raise ExpressionError("Unsupported or missing workbook input type")
        if isinstance(value, bool) or (isinstance(value, str) and not _NUMERIC.fullmatch(value)):
            return value
        return self.number(value)

    def number(self, value):
        dec = _decimal(value)
        a, b = dec.as_integer_ratio()
        _bounded(a, b)
        return _Ratio.make(a, b) if self.independent else Fraction(a, b)

    def literal_operand(self, node, value):
        integer = _literal_as_integer(node)
        return self.number(integer) if integer is not None else value

    def arithmetic(self, op, left, right):
        if self.excel:
            left = self.number(0) if isinstance(left, fx.Blank) else left
            right = self.number(0) if isinstance(right, fx.Blank) else right
        self.numbers([left, right])
        if op == "^" and (right.denominator != 1 or abs(right.numerator) > 100):
            raise ExpressionError("Exponent must be an integer between -100 and 100")
        if (op == "/" and right.numerator == 0) or (op == "^" and left.numerator == 0 and right.numerator < 0):
            raise fx.FormulaError("#DIV/0!", "Division by zero")
        if self.independent:
            return left.arithmetic(op, right)
        if op == "+":
            value = left + right
        elif op == "-":
            value = left - right
        elif op == "*":
            value = left * right
        elif op == "/":
            value = left / right
        else:
            value = left ** right.numerator
        _bounded(value.numerator, value.denominator)
        return value

    @staticmethod
    def numbers(values):
        if not all(isinstance(v, (Fraction, _Ratio)) for v in values):
            raise ExpressionError("Arithmetic requires numeric operands")

    def compare(self, a, b):
        if isinstance(a, fx.Area) or isinstance(b, fx.Area):
            raise ExpressionError("Comparison requires scalar operands")
        if isinstance(a, (Fraction, _Ratio)):
            self.numbers([a, b])
            if self.independent:
                delta = a.numerator * b.denominator - a.denominator * b.numerator
                return (delta > 0) - (delta < 0)
        elif type(a) is not type(b):
            raise ExpressionError("Comparison requires compatible operand types")
        elif self.excel and isinstance(a, str):
            a, b = a.casefold(), b.casefold()
        return (a > b) - (a < b)

    def visit(self, node, depth=0):
        if depth > 100:
            raise ExpressionError("Expression depth limit exceeded")
        kind, value = node[:2]
        child = lambda term: self.visit(term, depth + 1)
        if kind == "number":
            return self.number(value)
        if kind in ("string", "bool"):
            return value
        if kind == "variable":
            if value not in self.variables:
                raise ExpressionError(f"Unknown variable {value}")
            return self.bind(self.variables[value])
        if kind == "unary":
            number = child(node[2])
            def unary(number):
                self.numbers([number])
                if value == '%':
                    return self.arithmetic('/', number, self.number(100))
                return number if value == "+" else self.arithmetic("-", self.number(0), number)
            if self.arrays and isinstance(number, fx.Area):
                return self.array_result(arrays.elementwise(number, self.number(0), lambda n, _: unary(n)))
            return unary(number)
        if kind == "binary":
            a, b = child(node[2]), child(node[3])
            rule = _excel_literal_rule(node) if self.excel else None
            if rule == "arithmetic":
                a = self.literal_operand(node[2], a)
                b = self.literal_operand(node[3], b)
            def calculate(a, b):
                if value in _ARITHMETIC:
                    return self.arithmetic(value, a, b)
                if value == "&":
                    return _bounded_text(fx.scalar_text(self, a) + fx.scalar_text(self, b))
                # Direct number and text literals remain distinct in Excel
                # comparisons, with numbers ordered before text.
                if rule == "comparison":
                    cmp = -1 if node[2][0] == "number" else 1
                else:
                    cmp = self.compare(a, b)
                return {"=": cmp == 0, "==": cmp == 0, "!=": cmp != 0, "<>": cmp != 0,
                        "<": cmp < 0, "<=": cmp <= 0, ">": cmp > 0, ">=": cmp >= 0}[value]
            if self.arrays and (isinstance(a, fx.Area) or isinstance(b, fx.Area)):
                return self.array_result(arrays.elementwise(a, b, calculate))
            return calculate(a, b)
        args = node[2]
        if value in {"FX_CONVERT", "UNIT_CONVERT"}:
            from .audit_conversion import evaluate, validate_args as validate_conversion
            binding = validate_conversion(value, args)
            if not all(name in self.variables for name in binding[1]):
                raise ExpressionError("A conversion has an unbound observed input")
            try:
                return evaluate(self, binding)
            except ValueError as exc:
                raise ExpressionError(str(exc)) from exc
        if value == "POSTING_AMOUNT":
            from .audit_posting import normalize, validate_args
            amount, marker, policy = validate_args(args)
            if amount not in self.variables or marker is not None and marker not in self.variables:
                raise ExpressionError("Posting amount or indicator has no current bound operand")
            return self.number(normalize(self.variables[amount], self.variables.get(marker), policy,
                                         inline=marker is None, independent=self.independent))
        if value == "PERCENT_POINTS":
            if self.excel:
                raise ExpressionError("PERCENT_POINTS is an audit-expression primitive, not an Excel function")
            if len(args) != 2:
                raise ExpressionError("PERCENT_POINTS requires a numerator and denominator")
            numerator, denominator = child(args[0]), child(args[1])
            return self.arithmetic("*", self.arithmetic("/", numerator, denominator), self.number(100))
        if value == "IF":
            if len(args) != 3:
                raise ExpressionError("IF requires condition, true value and false value")
            cond = child(args[0])
            if type(cond) is not bool:
                raise ExpressionError("IF condition must be Boolean")
            return child(args[1] if cond else args[2])
        if value in extended.LAZY:
            return extended.lazy(self, value, args, child)
        values = [child(n) for n in args]
        if self.excel and _excel_literal_rule(node) == "count":
            # COUNT accepts direct logical and numeric text arguments. Leave
            # reference and range operands typed for the existing reducer.
            values = [self.literal_operand(arg, raw) for arg, raw in zip(args, values)]
        if value in arrays.FUNCTIONS:
            try:
                return self.array_result(arrays.apply(self, value, values))
            except fx.FormulaError:
                raise
            except ValueError as exc:
                raise ExpressionError(str(exc)) from exc
        if value in extended.FUNCTIONS:
            return _bounded_text(extended.apply(self, value, values))
        if value in fx.EXTRA:
            try:
                return _bounded_text(fx.apply(self, value, values))
            except fx.FormulaError:
                raise
            except (ValueError, OverflowError) as exc:
                raise ExpressionError(str(exc)) from exc
        self.numbers(values)
        if not values:
            raise ExpressionError(f"{value} requires arguments")
        if value == "ABS" and len(values) == 1:
            v = values[0]
            return self.arithmetic("-", self.number(0), v) if v.numerator < 0 else v
        if value == "ROUND" and len(values) == 2 and values[1].denominator == 1:
            v = values[0]
            finish = _finish_independent if self.independent else _finish
            return self.number(finish(v.numerator, v.denominator, {"places": values[1].numerator, "mode": "half_up"}))
        raise ExpressionError(f"Invalid arguments for {value}")


def _bounded_text(value):
    if isinstance(value, str) and len(value.encode("utf-16-le")) // 2 > 32767:
        raise ExpressionError("Formula text exceeds Excel cell capacity")
    return value


def _evaluate(expression, variables, rounding, independent, date_system, array_context=False):
    parser = _Parser(expression)
    tree = parser.parse()
    if parser.items[parser.index][0] != "end":
        raise ExpressionError("Unexpected trailing tokens")
    try:
        evaluator = _Evaluator(variables, independent, date_system, parser.excel)
        evaluator.arrays = parser.excel and (array_context or any(
            t == "name" and arrays.function_name(name) in arrays.FUNCTIONS and parser.items[i+1][1] == "("
            for i, (t, name) in enumerate(parser.items)))
        result = evaluator.visit(tree)
    except fx.FormulaError as exc:
        raise ExpressionError(exc.code + ': ' + str(exc)) from exc
    if isinstance(result, fx.Blank) and parser.excel:
        return Decimal(0)
    if isinstance(result, fx.Area) and evaluator.arrays:
        def finish_cell(v):
            if isinstance(v, fx.Blank):
                return Decimal(0)
            if isinstance(v, (Fraction, _Ratio)):
                return evaluator.finish(v, rounding)
            return _bounded_text(v)
        return fx.Area(tuple(tuple(finish_cell(v) for v in row) for row in result.rows))
    if isinstance(result, fx.Area):
        raise ExpressionError("A rectangular result needs explicit scalar selection")
    if isinstance(result, (Fraction, _Ratio)):
        finish = _finish_independent if independent else _finish
        return finish(result.numerator, result.denominator, rounding)
    return result


def evaluate(expression, variables, *, rounding=None, date_system="1900", array_context=False):
    """Evaluate an exact expression; nonterminating decimal results require rounding."""
    return _evaluate(expression, variables, rounding, False, date_system, array_context)


def evaluate_independent(expression, variables, *, rounding=None, date_system="1900", array_context=False):
    """Recalculate with independent rational arithmetic and a shared validated grammar."""
    return _evaluate(expression, variables, rounding, True, date_system, array_context)


def inspect_expression(expression, *, generated=False):
    """Return every referenced binding and literal, including unexecuted IF arms.

    Provenance validation must use the evaluation grammar rather than a loose regex:
    a number in a quoted field identifier is not an amount, and an unchosen branch
    still belongs to the proposed operation.
    """
    parser = _Parser(expression)
    pending = [parser.parse()]
    if parser.items[parser.index][0] != "end":
        raise ExpressionError("Unexpected trailing tokens")
    variables, numbers, strings, functions = set(), [], [], set()
    while pending:
        node = pending.pop()
        if generated and parser.excel and _excel_literal_rule(node):
            # The workbook path verifies exact formula bytes against the current
            # template. Generated plans must instead cite explicit numeric inputs,
            # even in an unchosen IF arm.
            raise ExpressionError("Implicit literal conversion requires a stored worksheet formula")
        if node[0] == "variable":
            variables.add(node[1])
        elif node[0] == "number":
            numbers.append(node[1])
        elif node[0] == "string":
            strings.append(node[1])
        elif node[0] == "unary" and node[2][0] == "number":
            numbers.append(("-" if node[1] == "-" else "") + node[2][1])
        elif node[0] in ("unary", "binary"):
            pending.extend(node[2:])
        elif node[0] == "call":
            functions.add(node[1])
            pending.extend(node[2])
    return {"variables": variables, "numbers": numbers, "strings": strings, "functions": functions}


def posting_bindings(expression):
    """Return every explicit posting contract, including inactive expression arms."""
    from .audit_posting import validate_args
    parser = _Parser(expression)
    pending = [parser.parse()]
    if parser.items[parser.index][0] != "end":
        raise ExpressionError("Unexpected trailing tokens")
    bindings = set()
    while pending:
        node = pending.pop()
        if node[0] == "call":
            if node[1] == "POSTING_AMOUNT":
                bindings.add(validate_args(node[2]))
            pending.extend(node[2])
        elif node[0] in ("unary", "binary"):
            pending.extend(node[2:])
    return bindings
