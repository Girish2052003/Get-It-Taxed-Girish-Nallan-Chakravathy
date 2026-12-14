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


def _year(token, companion=None, window_start=None):
    if token is None:
        return None
    if len(token) == 2:
        if window_start is not None:
            return window_start + (int(token) - window_start) % 100
        if companion is None or len(companion) != 4:
            raise _Ambiguous("Specify the century using four-digit years or set 'Year window starts' to the first year of the 100-year window.")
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


PERIOD_OPTIONS = {"year window starts": "window_start", "two-digit year window starts": "window_start",
                  "period date order": "date_order"}


def period_options(settings):
    """Decode only current explicit settings. Never use a wall clock or OS pivot year."""
    options = {}
    for label, value in settings:
        key = PERIOD_OPTIONS[label]
        value = str(value).strip().lower()
        if key == "window_start":
            if not re.fullmatch(r"[0-9]{4}", value) or not 1 <= int(value) <= 9900:
                raise ValueError("Year window starts needs a four-digit year from 0001 through 9900.")
            value = int(value)
        else:
            value = {"day first": "day_first", "month first": "month_first",
                     "dmy": "day_first", "mdy": "month_first"}.get(value.replace("-", " "))
            if not value:
                raise ValueError("Period date order must say day first (DMY) or month first (MDY).")
        if options.setdefault(key, value) != value:
            raise ValueError("Conflicting current declarations for " + label + ".")
    return options


def _named_period(text):
    """Return a complete calendar/fiscal period, or None for ordinary date syntax."""
    # The year on fiscal declarations denotes the start year, never a guess about
    # the user's jurisdiction or accounting calendar. The starting month is required.
    prefix = r"(?:(?:sample |audit |report(?:ing)? )?period\s*:\s*)?"
    declaration = re.fullmatch(prefix + r"(.+?)\.?\s*", text.strip(), re.I)
    if not declaration:
        return None
    label = declaration[1]
    quarter = re.fullmatch(r"(?:calendar\s+)?(?:q|quarter\s*)([1-4])\s+(?:of\s+)?(\d{4})", label, re.I)
    year = re.fullmatch(r"calendar year\s+(\d{4})", label, re.I)
    fiscal = re.fullmatch(
        rf"(?:(?:q|quarter\s*)([1-4])\s+(?:of\s+)?)?(?:fy|fiscal year|financial year)\s+"
        rf"(?:(\d{{4}})(?:[-/](\d{{2}}|\d{{4}}))?\s+)?(?:starting|starts|beginning)\s+"
        rf"(?:0?1[\s-]+)?({_MONTH})(?:[\s-]+(\d{{4}}))?", label, re.I)
    if quarter:
        first = date(int(quarter[2]), 1 + (int(quarter[1]) - 1) * 3, 1)
        duration = 3
    elif year:
        first = date(int(year[1]), 1, 1)
        duration = 12
    elif fiscal:
        q, initial, end_year, month, anchor_year = fiscal.groups()
        if not (initial or anchor_year) or initial and anchor_year and initial != anchor_year:
            raise _Ambiguous("Specify one fiscal start year and month.")
        initial = int(initial or anchor_year)
        start_month = _MONTHS[month.casefold()]
        final = initial + int(start_month != 1)
        if end_year and str(final).zfill(4)[-len(end_year):] != end_year:
            raise ValueError("Fiscal year label contradicts the starting month and year.")
        first = date(initial, start_month, 1)
        if q:
            first = iso_day(add_months(first.isoformat(), (int(q) - 1) * 3))
        duration = 3 if q else 12
    elif re.search(r"\b(?:fy|fiscal year|financial year|calendar year|quarter|q[0-9])\b", label, re.I):
        raise _Ambiguous("Give one complete quarter or year with its calendar basis, or a full date range.")
    else:
        return None
    return first.isoformat(), add_months(first.isoformat(), duration - 1, True), label


def parse_period(text, *, window_start=None, date_order=None):
    """Recognize a contiguous inclusive range or single dated month/day in prose."""
    result = {"status": "unrecognized", "start": None, "end": None, "evidence": "", "reason": "No recognized period"}
    if not isinstance(text, str):
        return result
    try:
        if window_start is not None and (type(window_start) is not int or not 1 <= window_start <= 9900):
            raise ValueError("Invalid 100-year window.")
        if date_order not in (None, "day_first", "month_first"):
            raise ValueError("Invalid explicit date order.")
        named = _named_period(text)
        if named:
            start, end, label = named
            return {**result, "status": "resolved", "start": start, "end": end, "evidence": label, "reason": ""}
    except (_Ambiguous, ValueError, OverflowError) as exc:
        return {**result, "status": "ambiguous" if isinstance(exc, _Ambiguous) else "invalid",
                "evidence": text, "reason": str(exc)}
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
        orders = {_numeric_order(a), _numeric_order(b), date_order} - {None}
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
        ay, by = _year(a_year, b_year, window_start), _year(b_year, a_year, window_start)
        # Explicit adjacent 99-to-00 year tokens anchor a century rollover,
        # independent of the endpoints' month/day order. The month-order
        # heuristic below applies only when an endpoint omits its year.
        if window_start is None and a_year == "99" and b_year is not None and len(b_year) == 4 and by % 100 == 0:
            ay = by - 1
        if window_start is None and b_year == "00" and a_year is not None and len(a_year) == 4 and ay % 100 == 99:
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
