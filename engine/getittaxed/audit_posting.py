"""Exact, explicitly authorized debit/credit normalization for audit expressions."""
from decimal import Decimal
import re

from .numeric_literals import NUMBER

POLICIES = {"debit_positive", "credit_positive"}
SIDES = {"dr": "debit", "debit": "debit", "d": "debit",
         "cr": "credit", "credit": "credit", "c": "credit"}
_PREFIX = re.compile(r"^(debit|credit|dr|cr)(?:\.\s+|:\s*|\s+)", re.I | re.ASCII)
_SUFFIX = re.compile(r"(debit|credit|dr|cr)\.?$", re.I | re.ASCII)
_INLINE = re.compile(r"debit|credit|dr|cr", re.I | re.ASCII)
_EXP = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)[Ee][+-]?[0-9]{1,4}")


def _token(raw):
    if type(raw) not in (str, int, Decimal):
        raise ValueError("An accounting amount needs an observed exact scalar")
    text = str(raw).strip().replace("−", "-")
    if not text or len(text) > 1024:
        raise ValueError("An accounting amount is missing or exceeds its digit budget")
    return text


def _side(marker):
    if not isinstance(marker, str) or marker.strip().casefold().rstrip(".") not in SIDES:
        raise ValueError("A debit/credit indicator is missing or unknown")
    return SIDES[marker.strip().casefold().rstrip(".")]


def _unwrap(text):
    if text.startswith("(") and text.endswith(")"):
        return text[1:-1].strip(), True
    return text, False


def _production(raw, marker, inline, policy):
    text, wrapped = _unwrap(_token(raw))
    left, right = _PREFIX.match(text), _SUFFIX.search(text)
    if inline:
        if bool(left) == bool(right):
            raise ValueError("An inline posting requires exactly one debit/credit marker")
        side = _side((left or right)[1])
        quantity = text[left.end():] if left else text[:right.start()]
    else:
        if left or right:
            raise ValueError("Do not combine inline and separate debit/credit markers")
        side, quantity = _side(marker), text
    quantity, inner = _unwrap(quantity.strip())
    if wrapped and inner or (wrapped or inner) and quantity.startswith(("+", "-")):
        raise ValueError("An accounting amount has repeated sign declarations")
    sign = "-" if wrapped or inner or quantity.startswith("-") else "+" if quantity.startswith("+") else None
    if not re.fullmatch(NUMBER, quantity) and not _EXP.fullmatch(quantity):
        raise ValueError("Accounting magnitude must be an unambiguous exact decimal")
    value = Decimal(quantity.replace(",", ""))
    if not value.is_finite() or abs(value.as_tuple().exponent) > 1000:
        raise ValueError("Accounting magnitude exceeds the exact decimal budget")
    positive = side == policy.removesuffix("_positive")
    if sign is not None and (sign == "+") != positive:
        raise ValueError("Explicit amount polarity contradicts the selected debit/credit convention")
    return format(value.copy_abs() if positive or value.is_zero() else value.copy_abs().copy_negate(), "f")


def _independent(raw, marker, inline, policy):
    # Reconstruct the marker's exact location and decimal coefficient without
    # the production prefix/suffix parser or Decimal arithmetic.
    text, outer = _unwrap(_token(raw))
    found = list(_INLINE.finditer(text))
    if inline:
        if len(found) != 1:
            raise ValueError("The verifier needs one inline debit/credit marker")
        match, = found
        side = _side(match[0])
        if match.start() == 0:
            rest = text[match.end():]
            delimiter = re.match(r"(?:\.\s+|:\s*|\s+)", rest)
            if not delimiter:
                raise ValueError("A leading posting marker needs an explicit separator")
            quantity = rest[delimiter.end():]
        elif text[match.end():] in ("", "."):
            quantity = text[:match.start()]
        else:
            raise ValueError("The posting marker is not a prefix or suffix")
    else:
        if found:
            raise ValueError("The verifier found conflicting inline and separate markers")
        side, quantity = _side(marker), text
    quantity, inner = _unwrap(quantity.strip())
    if outer and inner or (outer or inner) and quantity.startswith(("+", "-")):
        raise ValueError("The verifier found repeated sign declarations")
    explicit = -1 if outer or inner or quantity.startswith("-") else 1 if quantity.startswith("+") else 0
    magnitude = quantity.lstrip("+-")
    if not re.fullmatch(NUMBER, quantity) and not _EXP.fullmatch(quantity):
        raise ValueError("The verifier could not establish the exact accounting magnitude")
    whole, _, exponent = magnitude.lower().replace(",", "").partition("e")
    integral, dot, fractional = whole.partition(".")
    coefficient = (integral + fractional).lstrip("0") or "0"
    scale = len(fractional) - int(exponent or "0")
    if abs(scale) > 1000:
        raise ValueError("Accounting magnitude exceeds the exact decimal budget")
    polarity = 1 if side == policy.removesuffix("_positive") else -1
    if explicit and explicit != polarity:
        raise ValueError("Explicit amount polarity contradicts the selected debit/credit convention")
    if coefficient == "0":
        return "0"
    if scale <= 0:
        result = coefficient + "0" * -scale
    else:
        digits = coefficient.zfill(scale + 1)
        result = digits[:-scale] + "." + digits[-scale:]
    return ("-" if polarity < 0 else "") + result


def normalize(raw, marker, policy, *, inline, independent=False):
    if policy not in POLICIES:
        raise ValueError("Choose debit_positive or credit_positive explicitly")
    return (_independent if independent else _production)(raw, marker, inline, policy)


# The user-facing syntax uses explicit bracketed fields; no model may infer
# the posting side from a column name or select a different policy per record.
_CITED = re.compile(
    r'\bPOSTING_AMOUNT\s*\(\s*\[([^\[\]\r\n]+)\]\s*,\s*'
    r'(?:\[([^\[\]\r\n]+)\]\s*,\s*)?"(debit_positive|credit_positive)"\s*\)', re.I)


def cited_bindings(text):
    return {(m[1], m[2], m[3]) for m in _CITED.finditer(text)}


def validate_args(args):
    if (len(args) not in (2, 3) or any(arg[0] != "variable" for arg in args[:-1])
            or args[-1][0] != "string" or args[-1][1] not in POLICIES
            or len(args) == 3 and args[0][1] == args[1][1]):
        raise ValueError("POSTING_AMOUNT requires an amount field, optional distinct indicator field and explicit policy")
    return args[0][1], args[1][1] if len(args) == 3 else None, args[-1][1]
