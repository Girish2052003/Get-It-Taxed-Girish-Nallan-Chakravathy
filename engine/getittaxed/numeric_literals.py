"""Exact bounded numeric wording shared by compilation and citation checks."""

import re
from decimal import Decimal, InvalidOperation, localcontext

SMALL = dict(zip("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), range(20)))
SMALL.update(dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10))))
SCALES = {"thousand": 1000, "million": 1000000, "billion": 1000000000, "lakh": 100000, "crore": 10000000}
_INTEGER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3}|[0-9]+)"
NUMBER = r"[+-]?(?:" + _INTEGER + r"(?:\.[0-9]+)?|\.[0-9]+)"
_DIGIT = re.compile(r"(?<![\w.])(?<![0-9],)([+-]?(?:" + _INTEGER + r"(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?)(?!\w|\.[\w.]|,[0-9])")
_WORD = "(?:" + "|".join([*SMALL, "hundred", *SCALES]) + ")"
_PHRASE = re.compile(r"(?<!\w)(?:(?:minus|negative)\s+)?" + _WORD + r"(?:(?:[\s-]+(?:and[\s-]+)?)" + _WORD + r"){0,40}(?!\w)", re.I)
_SCALE_SUFFIX = re.compile(r"\s+(thousand|million|billion|lakh|crore)s?\b", re.I)


def parse_number_literal(text, *, accounting=True):
    value = " ".join(str(text).strip().casefold().split()).replace("−", "-")
    if len(value) > 4096:
        raise ValueError("A numeric phrase exceeds its bounded length")
    if accounting and value.startswith("(") and value.endswith(")"):
        # A complete amount field can use the accounting convention. The
        # expression parser and natural-language predicates keep parentheses
        # as grouping syntax. A second sign would make the polarity unclear.
        inner = value[1:-1].strip()
        if inner.startswith(("+", "-")) or not re.fullmatch(NUMBER, inner):
            return None
        value = "-" + inner
    if re.fullmatch(NUMBER, value):
        result = Decimal(value.replace(",", ""))
        if len(result.as_tuple().digits) > 1000:
            raise ValueError("A numeric literal exceeds its digit budget")
        return format(result, "f")
    scaled = re.fullmatch(r"(" + NUMBER + r")\s+(thousand|million|billion|lakh|crore)s?", value)
    if scaled:
        number = Decimal(scaled[1].replace(",", ""))
        if len(number.as_tuple().digits) > 1000:
            raise ValueError("A numeric literal exceeds its digit budget")
        with localcontext() as context:
            context.prec = max(50, len(number.as_tuple().digits) + 20)
            return format(number * SCALES[scaled[2]], "f")
    negative = value.startswith(("minus ", "negative "))
    if negative:
        value = value.split(" ", 1)[1]
    words = value.replace("-", " ").split()
    def small(part):
        if len(part) == 1 and part[0] in SMALL:
            return SMALL[part[0]]
        if len(part) == 2 and SMALL.get(part[0], -1) >= 20 and SMALL[part[0]] % 10 == 0 and 0 < SMALL.get(part[1], -1) < 10:
            return SMALL[part[0]] + SMALL[part[1]]
        return None
    def hundreds(part):
        if "hundred" not in part:
            return small(part)
        if part.count("hundred") != 1 or len(part) < 2 or part[1] != "hundred" or not 1 <= SMALL.get(part[0], -1) <= 9:
            return None
        rest = part[2:]
        if rest[:1] == ["and"]:
            rest = rest[1:]
        tail = small(rest) if rest else 0
        return None if tail is None else SMALL[part[0]] * 100 + tail
    total, previous, begin = 0, float("inf"), 0
    for index, word in enumerate(words):
        if word not in SCALES:
            continue
        group = hundreds(words[begin:index])
        if not group or SCALES[word] >= previous:
            return None
        total += group * SCALES[word]
        previous, begin = SCALES[word], index + 1
    rest = words[begin:]
    if begin and rest[:1] == ["and"]:
        rest = rest[1:]
    tail = hundreds(rest) if rest else 0
    if tail is None or not (rest or begin):
        return None
    return str((-1 if negative else 1) * (total + tail))


def numeric_occurrences(text):
    """Return whole literal spans; a scaled number never also grants its prefix."""
    text = str(text).replace("−", "-")
    stripped = text.strip()
    if stripped.startswith("(") and stripped.endswith(")"):
        amount = parse_number_literal(stripped)
        if amount is not None:
            start = text.index("(")
            return [(start, start + len(stripped), Decimal(amount))]
    results = []
    spans = []
    for match in _DIGIT.finditer(text):
        end = match.end()
        suffix = _SCALE_SUFFIX.match(text, end)
        value = Decimal(match.group(1).replace(",", ""))
        if len(value.as_tuple().digits) > 1000:
            continue
        if suffix:
            with localcontext() as context:
                context.prec = max(50, len(value.as_tuple().digits) + 20)
                value *= SCALES[suffix[1].casefold()]
            end = suffix.end()
        if value.is_finite():
            results.append((match.start(), end, value))
            spans.append((match.start(), end))
    for match in _PHRASE.finditer(text):
        if any(match.start() < end and start < match.end() for start, end in spans):
            continue
        parsed = parse_number_literal(match.group())
        if parsed is not None:
            results.append((match.start(), match.end(), Decimal(parsed)))
    return sorted(results, key=lambda item: item[0])
