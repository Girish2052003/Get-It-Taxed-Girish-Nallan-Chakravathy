"""One explicitly scoped debit/credit convention for an additive fact field.

No source values are rewritten. The standalone numeric grammar, expression
evaluator and lookup identifiers retain their context-free contracts.
"""
from __future__ import annotations

from fractions import Fraction
import re


_POLICIES = ("reject", "debit_positive", "credit_positive")
_KINDS = {"dr": "debit", "debit": "debit", "cr": "credit", "credit": "credit"}
_INDICATOR = re.compile(
    r"(?:(?:dr cr|cr dr|drcr|crdr|d c|c d|debit credit|credit debit|debitcredit|creditdebit|"
    r"debit or credit|credit or debit)(?: indicator| flag| type| sign| code| side)?|dc indicator)")
_POSSIBLE = {"entry type", "posting side", "sign", "type", "indicator", "direction", "side", "nature"}
_PREFIX = re.compile(r"(debit|credit|dr|cr)(?:\.(?=\s)|:)?\s*", re.I | re.ASCII)
_SUFFIX = re.compile(r"(debit|credit|dr|cr)\.?$", re.I | re.ASCII)
_IDENTIFIER = re.compile(r"(?:^| )(?:id|identifier|no|code|number|sku|year|zip|postal|phone|account|reference|ref)$")


def policy(params):
    value = params.get("accounting_sign", "reject")
    if not isinstance(value, str) or value not in _POLICIES:
        raise ValueError("accounting_sign must be reject, debit_positive or credit_positive.")
    return value


def _marker(raw):
    if not isinstance(raw, str):
        return None
    match = _SUFFIX.fullmatch(raw.strip())
    return _KINDS[match[1].lower()] if match else None


def indicator_heading(normalized):
    return bool(_INDICATOR.fullmatch(normalized))


def _indicator(table, normalize):
    fields = [c for c in table.columns if indicator_heading(normalize(c)) or
              (normalize(c) in _POSSIBLE and any(_marker(r.fields[c]) for r in table.records))]
    if len(fields) > 1:
        raise ValueError("Multiple debit/credit indicator fields. Supply one unambiguous source column.")
    if fields and fields[0] not in table.info["columns"]:
        raise ValueError("A debit/credit indicator must belong to each fact, not a joined lookup.")
    return fields[0] if fields else None


def _parts(raw, companion, *, ref, column, short_codes):
    if isinstance(raw, (bool, float)) or raw is None:
        raise ValueError(f"{ref}: missing or invalid accounting amount.")
    token = str(raw).strip()
    if not token or len(token) > 180:
        raise ValueError(f"{ref}: missing or oversized accounting amount.")
    # An entire marked literal may be parenthesized as a negative. Keep
    # accounting parentheses on the quantity for the ordinary decimal grammar.
    wrapped = token.startswith("(") and token.endswith(")")
    inside = token[1:-1].strip() if wrapped else token
    left, right = _PREFIX.match(inside), _SUFFIX.search(inside)
    if left and inside[left.end():].startswith(".") and left[0][-1].isalpha():
        raise ValueError(f"{ref}: separate a leading decimal point from the debit/credit marker.")
    if left and right:
        raise ValueError(f"{ref}: repeated or conflicting debit/credit markers.")
    if column:
        kind = _marker(companion)
        if isinstance(companion, str) and short_codes:
            kind = kind or {"d": "debit", "c": "credit"}.get(companion.strip().casefold())
        if not kind:
            raise ValueError(f"{ref}: missing or unknown debit/credit indicator in {column}.")
        if left or right:
            raise ValueError(f"{ref}: repeated or conflicting inline and column debit/credit markers.")
        return token, kind, "column"
    if not left and not right:
        raise ValueError(f"{ref}: every accounting amount requires a DR, CR, Debit or Credit marker.")
    kind = _KINDS[(left or right)[1].lower()]
    quantity = (inside[left.end():] if left else inside[:right.start()]).strip()
    if wrapped:
        quantity = "(" + quantity + ")"
    return quantity, kind, "prefix" if left else "suffix"


def bind(table, metric, params, normalize, decimal_value, tables):
    """Check all retained fact literals before any filtering or conversion."""
    choice = policy(params)
    companion = _indicator(table, normalize)
    if choice == "reject":
        if companion:
            raise ValueError("An explicit debit/credit indicator requires an accounting_sign convention.")
        return
    if not metric or metric == companion or params.get("unpivot"):
        raise ValueError("Choose one original monetary field for the accounting_sign convention.")
    if (_IDENTIFIER.search(normalize(metric)) or
            params.get("date_column") and normalize(params["date_column"]) == normalize(metric) or any(
            key not in ("amount", "cost", "returns") and value == metric for key, value in table.roles.items())):
        raise ValueError("The accounting_sign convention requires a monetary amount. Identifiers remain unchanged.")
    short_codes = companion and indicator_heading(normalize(companion))
    separator = params.get("decimal_separator", ".")
    maps = {t.info["id"]: {dest: original for original, dest in t.info["mapping"].items()}
            for t in tables if t.info.get("kind") == "facts"}
    for record in table.records:
        raw = record.fields[metric]
        marker = record.fields[companion] if companion else None
        quantity, direction, placement = _parts(raw, marker, ref=record.ref, column=companion,
                                                short_codes=short_codes)
        parsed = decimal_value(quantity, separator)
        if parsed is None:
            raise ValueError(f"{record.ref}: invalid accounting amount or ambiguous signs in {metric}.")
        negative = direction != choice.removesuffix("_positive")
        sign = quantity[0]
        if (sign in "−-(" and not negative) or (sign == "+" and negative):
            raise ValueError(f"{record.ref}: explicit polarity conflicts with {direction} under {choice}.")
        value = parsed.copy_abs()
        record.amount = value.copy_negate() if negative else value
        headings = maps[record.ref.split(":", 1)[0]]
        record.accounting = {"ref": record.ref, "field": headings[metric], "original": str(raw),
                             "indicator_field": headings.get(companion), "indicator_original": marker,
                             "placement": placement, "direction": direction, "accounting_sign": choice,
                             "signed_value": format(record.amount, "f")}


def numeric_spelling(row, metric):
    """Read the selected token after the original marker convention has been validated."""
    if row.accounting["indicator_field"]:
        return row.fields[metric]
    return _parts(row.fields[metric], None, ref=row.ref, column=None, short_codes=False)[0]


def reconcile(records, params, metric, base, normalize):
    """Reconstruct polarity from the original marker and magnitude as a fraction.

    Use a different marker scan, no decimal parser and no previously assigned
    sign. Amounts may still be in distinct currencies at this stage.
    """
    choice = policy(params)
    if choice == "reject":
        return []
    evidence = []
    companion = _indicator(base, normalize)
    for row in records:
        entry = row.accounting
        if (not entry or row.ref != entry["ref"] or entry["original"] != str(row.fields[metric])
                or normalize(entry["field"]) != normalize(metric)):
            raise ArithmeticError("Accounting evidence differs from its fact row.")
        raw = entry["original"]
        marker = row.fields[companion] if companion else raw
        if companion and (marker != entry["indicator_original"] or normalize(entry["indicator_field"]) != normalize(companion)):
            raise ArithmeticError("Accounting indicator differs from its fact row.")
        words = ([marker.strip()] if companion and len(marker.strip()) == 1
                 else re.findall(r"(?i:debit|credit|dr|cr)", marker, flags=re.ASCII))
        if len(words) != 1 or words[0].lower() not in ("debit", "credit", "dr", "cr", "d", "c"):
            raise ArithmeticError("Cannot independently identify a single accounting marker.")
        debit = words[0].lower().startswith("d")
        magnitude = re.sub(r"(?i:debit|credit|dr|cr)\.?:?", "", raw, flags=re.ASCII)
        magnitude = magnitude.strip().strip("()").strip().lstrip("+-−")
        if params.get("decimal_separator", ".") == ",":
            magnitude = magnitude.replace(".", "").replace(",", ".")
        else:
            magnitude = magnitude.replace(",", "")
        positive = debit == (choice == "debit_positive")
        target = Fraction(magnitude) * (1 if positive else -1)
        if (entry["direction"] != ("debit" if debit else "credit") or entry["accounting_sign"] != choice
                or Fraction(entry["signed_value"]) != target or Fraction(row.amount) != target
                or row.amount.is_signed() == positive):
            raise ArithmeticError("Independently reconstructed debit/credit polarity differs.")
        evidence.append(entry)
    return evidence
