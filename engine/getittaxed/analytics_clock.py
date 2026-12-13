"""Preserve calendar precision, local clock and explicit offsets from the source."""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, time
import re


def observation(raw, pattern=None, *, allow_year=False):
    """Return (date or datetime, smallest evidenced clock/calendar unit).

    Python silently truncates extra fractional seconds. Require an exactly
    representable timestamp instead. A year/month label denotes its whole
    period, even though its comparable lower boundary is the first day.
    """
    text = str(raw).strip()
    if pattern:
        if not isinstance(pattern, str) or "%Y" not in pattern or "%y" in pattern:
            raise ValueError("Choose a date pattern with the four-digit year %Y")
        stamp = datetime.strptime(text, pattern)
        fields = set(re.findall(r"%([A-Za-z])", pattern.replace("%%", "")))
        if not fields.intersection("dEj"):
            if fields.intersection("HIMfSz"):
                raise ValueError("A clock requires a complete date")
            return stamp.date(), "month" if fields.intersection("mbB") else "year"
        if not fields.intersection("HI"):
            if fields.intersection("MfSz"):
                raise ValueError("A clock requires an hour with its date")
            return stamp.date(), "day"
        if "I" in fields and "p" not in fields:
            raise ValueError("Specify AM or PM for a twelve-hour clock")
        return stamp, next((unit for code, unit in (("f", "microsecond"), ("S", "second"), ("M", "minute"))
                            if code in fields), "hour")
    if allow_year and re.fullmatch(r"[0-9]{4}", text):
        return date(int(text), 1, 1), "year"
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}", text):
        return date.fromisoformat(text + "-01"), "month"
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        return date.fromisoformat(text), "day"
    clock = re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ]\d{2}(?::?(\d{2})(?::?(\d{2})([.,]\d{1,6})?)?)?"
        r"(?:Z|[+-]\d{2}(?::?[0-5]\d)?)?", text)
    if clock:
        precision = "microsecond" if clock[3] else "second" if clock[2] else "minute" if clock[1] else "hour"
        return datetime.fromisoformat(text), precision
    if re.fullmatch(r"[0-9]{1,2}[- ]?[a-zA-Z]{3}[- ]?[0-9]{4}", text):
        return datetime.strptime(re.sub("[- ]", "", text), "%d%b%Y").date(), "day"
    raise ValueError("Supply ISO dates or timestamps, or an explicit date_format such as %d/%m/%Y")


def as_day(stamp):
    return stamp.date() if isinstance(stamp, datetime) else stamp


def clock_bound(raw):
    if not raw:
        return None
    stamp, precision = observation(raw)
    if precision == "month":
        raise ValueError("Provide inclusive start and end dates or timestamps")
    return stamp


def as_clock(stamp, upper=False):
    if isinstance(stamp, datetime):
        return stamp
    return datetime.combine(stamp, time.max if upper else time.min)


def ending_day(record):
    if record.precision == "year":
        return record.when.replace(month=12, day=31)
    if record.precision == "month":
        return record.when.replace(day=monthrange(record.when.year, record.when.month)[1])
    return record.when


def in_bounds(record, start, end):
    for bound in (start, end):
        if isinstance(bound, datetime):
            if (not isinstance(record.instant, datetime) or
                    bound.utcoffset() != record.instant.utcoffset()):
                raise ValueError("Timestamp filters need timestamp observations with the same UTC offset.")
    if record.precision in ("month", "year"):
        last = ending_day(record)
        if ((start and record.when < start <= last) or (end and record.when <= end < last)):
            raise ValueError(f"A date filter would split an observed {record.precision}. Use complete periods.")
    if isinstance(start, datetime) and record.instant < start:
        return False
    if isinstance(end, datetime) and record.instant > end:
        return False
    return ((not start or record.when >= as_day(start)) and (not end or record.when <= as_day(end)))
