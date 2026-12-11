"""Calendar periods and template-supplied offsets. All public date values are ISO days."""
import calendar
import re
from datetime import date, timedelta

_MONTHS = {name.casefold(): i for i in range(1, 13)
           for name in (calendar.month_name[i], calendar.month_abbr[i])}
_MONTHS["sept"] = 9
_MONTH = "(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + ")"
_YEAR = r"(?:[0-9]{4}|[0-9]{2})"
_SEP = r"[-./\s]+"
_NAMED = rf"(?:[0-9]{{1,2}}{_SEP})?{_MONTH}\.?(?:(?:['’]|[-,/\s]+['’]?){_YEAR})?"
_ISO = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_NUM = rf"[0-9]{{1,2}}[./-][0-9]{{1,2}}[./-]{_YEAR}"
_ISO_MONTH = r"[0-9]{4}-[0-9]{2}"
_ENDPOINT = rf"(?:{_ISO}|{_ISO_MONTH}|{_NUM}|{_NAMED})"
_RANGE = re.compile(rf"(?<![\w/])({_ENDPOINT})\s*(?:to|through|until|[-–—])\s*({_ENDPOINT})(?![\w/])", re.I)
_SINGLE = re.compile(rf"(?<![\w/])({_ENDPOINT})(?![\w/])", re.I)


def iso_day(value):
    if not isinstance(value, str) or not re.fullmatch(_ISO, value):
        raise ValueError("Expected an ISO calendar date (YYYY-MM-DD)")
    return date.fromisoformat(value)


def _year(token, companion=None):
    if token is None:
        return None
    if len(token) == 2:
        if companion is None or len(companion) != 4:
            raise _Ambiguous("A two-digit year needs an explicitly stated century in the other period endpoint")
        return int(companion) // 100 * 100 + int(token)
    return int(token)


class _Ambiguous(ValueError):
    pass


def _numeric_order(token):
    if re.fullmatch(_NUM, token):
        first, second, _ = re.split("[./-]", token)
        if int(first) > 12:
            return "day_first"
        if int(second) > 12:
            return "month_first"
    return None


def _endpoint(token, order):
    if re.fullmatch(_ISO, token):
        d = iso_day(token)
        return token[:4], d.month, d.day
    if re.fullmatch(_ISO_MONTH, token):
        year, month = token.split("-")
        return year, int(month), None
    if re.fullmatch(_NUM, token):
        a, b, year = re.split("[./-]", token)
        a, b = int(a), int(b)
        if order is None and 1 <= a <= 12 and 1 <= b <= 12 and a != b:
            raise _Ambiguous("Numeric day and month order is ambiguous")
        month, day = (b, a) if order == "day_first" else (a, b)
        return year, month, day
    match = re.fullmatch(rf"(?:([0-9]{{1,2}}){_SEP})?({_MONTH})\.?(?:(?:['’]|[-,/\s]+['’]?)({_YEAR}))?", token, re.I)
    day, month, year = match.groups()
    return year, _MONTHS[month.casefold()], int(day) if day else None


def parse_period(text):
    """Recognize a contiguous inclusive range or single dated month/day in prose."""
    result = {"status": "unrecognized", "start": None, "end": None, "evidence": "", "reason": "No recognized period"}
    if not isinstance(text, str):
        return result
    matches = list(_RANGE.finditer(text))
    if len(matches) == 1:
        m = matches[0]
        if _SINGLE.search(text[:m.start()]) or _SINGLE.search(text[m.end():]):
            return {**result, "status": "ambiguous", "evidence": text, "reason": "Multiple date expressions present"}
        a, b = m.groups()
    elif not matches:
        singles = list(_SINGLE.finditer(text))
        if not singles:
            return result
        if len(singles) != 1:
            return {**result, "status": "ambiguous", "evidence": text, "reason": "Multiple dates without a single clear range"}
        m = singles[0]
        if (re.search(r"(?:\bto|\bthrough|\buntil|[-–—])\s*$", text[:m.start()], re.I)
                or re.match(r"\s*(?:to\b|through\b|until\b|[-–—])", text[m.end():], re.I)):
            return {**result, "status": "invalid", "evidence": text, "reason": "Incomplete period range"}
        a = b = m.group()
    else:
        return {**result, "status": "ambiguous", "evidence": text, "reason": "Multiple periods present"}
    result["evidence"] = m.group().rstrip(".")
    try:
        orders = {_numeric_order(t) for t in (a, b)} - {None}
        if len(orders) > 1:
            raise _Ambiguous("Numeric day/month order conflicts across the range")
        order = next(iter(orders), None)
        a_year, am, ad = _endpoint(a, order)
        b_year, bm, bd = _endpoint(b, order)
        # Check impossible month/day values before reporting missing century
        # evidence. A leap year admits every otherwise possible month/day pair;
        # the actual resolved year is validated separately below.
        for month, day in ((am, ad), (bm, bd)):
            date(2000, month, day if day is not None else 1)
        if a_year is None and b_year is None:
            raise _Ambiguous("Period needs at least one stated year")
        crosses_year = (am, ad or 1) > (bm, bd or 31)
        ay, by = _year(a_year, b_year), _year(b_year, a_year)
        # Explicit adjacent 99-to-00 year tokens anchor a century rollover,
        # independent of the endpoints' month/day order. The month-order
        # heuristic below applies only when an endpoint omits its year.
        if a_year == "99" and b_year is not None and len(b_year) == 4 and by % 100 == 0:
            ay = by - 1
        if b_year == "00" and a_year is not None and len(a_year) == 4 and ay % 100 == 99:
            by = ay + 1
        if ay is None:
            ay = by - int(crosses_year)
        if by is None:
            by = ay + int(crosses_year)
        start = date(ay, am, ad if ad is not None else 1)
        end = date(by, bm, bd if bd is not None else calendar.monthrange(by, bm)[1])
        if start > end:
            raise ValueError("The explicit period ends before it starts")
    except _Ambiguous as exc:
        return {**result, "status": "ambiguous", "reason": str(exc)}
    except (ValueError, OverflowError) as exc:
        return {**result, "status": "invalid", "reason": str(exc)}
    return {**result, "status": "resolved", "start": start.isoformat(), "end": end.isoformat(), "reason": ""}


def _offset(iso, months, end_of_month, independent):
    start = iso_day(iso)
    if type(months) is not int or abs(months) > 120000 or type(end_of_month) is not bool:
        raise ValueError("Month offset requires an integer and a Boolean end_of_month flag")
    if independent:
        # Start at the first day of the destination month and walk back from the
        # requested day until it fits. This verifier never uses monthrange.
        years, remainder = divmod(months, 12)
        month = start.month + remainder
        year = start.year + years + int(month > 12)
        month = month - 12 if month > 12 else month
        first = date(year, month, 1)
        requested = 31 if end_of_month else start.day
        for day in range(requested, 0, -1):
            try:
                return first.replace(day=day).isoformat()
            except ValueError:
                continue
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, last if end_of_month else min(start.day, last)).isoformat()


def add_months(iso, months, end_of_month=False):
    return _offset(iso, months, end_of_month, False)


def resolve_date_bound(value, scope, *, independent=False):
    if isinstance(value, str):
        return iso_day(value).isoformat()
    if not isinstance(value, dict) or set(value) - {"base", "months", "days", "end_of_month"}:
        raise ValueError("Invalid calendar bound")
    base = value.get("base")
    if base not in ("period_start", "period_end") or not isinstance(scope, dict):
        raise ValueError("Calendar bound needs a resolved scope period_start or period_end")
    if "days" in value:
        days = value["days"]
        if "months" in value or "end_of_month" in value or type(days) is not int or abs(days) > 3650000:
            raise ValueError("A day offset requires a bounded integer and cannot also select months or month end")
        start = iso_day(scope.get(base))
        return (date.fromordinal(start.toordinal() + days) if independent else start + timedelta(days=days)).isoformat()
    return _offset(scope.get(base), value.get("months", 0), value.get("end_of_month", False), independent)


def date_serial(day, epoch, independent=False):
    """Excel numeric date in either workbook date system. Day 60 (1900) is fictitious."""
    base = date(1904, 1, 1) if epoch == "1904" else date(1899, 12, 31)
    count = day.toordinal() - base.toordinal() if independent else (day - base).days
    if count < 0 or (epoch == "1900" and count == 0):
        raise ValueError("Date predates the supported workbook calendar")
    return count + int(epoch == "1900" and day >= date(1900, 3, 1))


def serial_date(serial, epoch, independent=False):
    if serial < (0 if epoch == "1904" else 1) or serial > 3000000 or (epoch == "1900" and serial == 60):
        raise ValueError("Unsupported Excel calendar serial")
    base = date(1904, 1, 1) if epoch == "1904" else date(1899, 12, 31)
    elapsed = serial - int(epoch == "1900" and serial > 60)
    return date.fromordinal(base.toordinal() + elapsed) if independent else base + timedelta(days=elapsed)
