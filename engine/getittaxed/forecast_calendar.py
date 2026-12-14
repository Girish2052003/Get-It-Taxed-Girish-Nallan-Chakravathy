"""One calendar for aggregation, comparisons across resolutions and forecasting.

Calendar dates and wall times use a single explicit UTC offset when supplied.
A label denotes a period start, except rolling windows labelled by ending day.
Fixed-size workday periods count eligible dates. Closed dates contribute no
observations. Week and month boundaries remain civil boundaries.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from calendar import monthrange
from collections import Counter
from datetime import date, datetime, time, timedelta
from math import gcd
import re

from .calendar_math import add_months, iso_day

MAX_PERIODS = date.max.toordinal() * 24 * 60
FREQUENCIES = ("auto", "minutely", "hourly", "daily", "weekly", "fortnightly",
               "monthly", "quarterly", "half_yearly", "yearly", "financial_year",
               "rolling", "custom")
_UNITS = ("minute", "hour", "day", "week", "fortnight", "month", "quarter", "half_year", "year")
_ALIASES = {**dict(zip(_UNITS, FREQUENCIES[1:])), "annual": "yearly", "annually": "yearly",
            "half_yearly": "half_yearly", "semiannual": "half_yearly", "biweekly": "fortnightly",
            "fiscal_year": "financial_year", "financial_yearly": "financial_year",
            "minute_wise": "minutely", "automatic": "auto"}
_CLOCK = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:[0-5][0-9])?")
_MONTHS = {"monthly": 1, "quarterly": 3, "half_yearly": 6, "yearly": 12, "financial_year": 12}
_DAYS = {"daily": 1, "rolling": 1, "weekly": 7, "fortnightly": 14}
_MINUTES = {"minutely": 1, "hourly": 60}


def frequency(value):
    if not isinstance(value, str):
        raise ValueError("A frequency name is required.")
    key = value.strip().casefold().replace("-", "_").replace(" ", "_")
    if key.endswith("s") and key[:-1] in _UNITS:
        key = key[:-1]
    result = _ALIASES.get(key, key)
    if result not in FREQUENCIES:
        raise ValueError("Unknown frequency. Choose one of " + ", ".join(FREQUENCIES) + ".")
    return result


def stamp(value):
    if isinstance(value, date):
        return value
    if isinstance(value, str) and _CLOCK.fullmatch(value):
        return datetime.fromisoformat(value)
    return iso_day(value)


def _day(value):
    return value.date() if isinstance(value, datetime) else value


def _midnight(value, tz):
    return datetime.combine(_day(value), time.min, tz)


def _positive(value, key):
    if type(value) is not int or not 1 <= value <= MAX_PERIODS:
        raise ValueError(f"{key} must be a positive whole number within the calendar.")
    return value


def _zone(values):
    offsets = {v.utcoffset() for v in values if isinstance(v, datetime)}
    if len(offsets) > 1 or (offsets - {None} and any(not isinstance(v, datetime) for v in values)):
        raise ValueError("Use one declared UTC offset or one local wall clock throughout the series.")
    return next((v.tzinfo for v in values if isinstance(v, datetime)), None)


def _month_day(days):
    """Recover a fixed day clipped to the month's last day, including leap years."""
    largest = max((d.day for d in days), default=0)
    if largest and all(d.day == min(largest, monthrange(d.year, d.month)[1]) for d in days):
        return largest
    return None


def recommend(stamps):
    """Infer a cadence from timestamps alone. Never infer zero on an absent date."""
    raw = [stamp(v) for v in stamps]
    zone = _zone(raw)
    clocks = sorted({v if isinstance(v, datetime) else _midnight(v, zone) for v in raw})
    if len(clocks) < 2:
        return {"frequency": "daily", "reason": "Fewer than two distinct instants. Daily display only."}
    dates = sorted({v.date() for v in clocks})
    if len(dates) == len(clocks):
        months = [d.year * 12 + d.month for d in dates]
        same_day = _month_day(dates)
        if same_day and len(months) == len(set(months)):
            stride = gcd(*(b-a for a, b in zip(months, months[1:])))
            label = {1: "monthly", 3: "quarterly", 6: "half_yearly", 12: "yearly"}.get(stride)
            return ({"frequency": label} if label else
                    {"frequency": "custom", "interval_size": stride, "interval_unit": "month"}) | {
                        "reason": "Repeated calendar day, clipped day or month end with aligned month spacing."}
    gaps = [b - a for a, b in zip(clocks, clocks[1:])]
    # Irregular transaction times are events, not evidence that every minute is measured.
    if len(dates) == len(clocks) and (len(set(gaps)) > 1 or gaps[0] >= timedelta(days=1)):
        distances = [(b-a).days for a, b in zip(dates, dates[1:])]
        days = gcd(*distances)
        if days in (7, 14):
            return {"frequency": "weekly" if days == 7 else "fortnightly", "reason": "Aligned weekday spacing."}
        # A common divisor alone is not evidence for a sampling interval.
        # Require repeated occurrences and keep skipped slots visible.
        if (days > 1 and distances.count(days) >= 2 and distances.count(days) * 2 >= len(gaps)
                and len({d.time() for d in clocks}) == 1):
            return dict(frequency="custom", interval_size=days, interval_unit="day",
                        reason="Repeated whole-day spacing.")
        return {"frequency": "daily", "reason": "Distinct calendar dates. Missing days remain unobserved."}
    seconds = [int(g.total_seconds()) for g in gaps]
    if all(not g.microseconds and g.seconds % 60 == 0 for g in gaps):
        unit = gcd(*seconds) // 60
        if unit and (len(set(seconds)) == 1 or Counter(seconds)[unit * 60] * 2 >= len(seconds)):
            if unit in (1, 60):
                return {"frequency": "minutely" if unit == 1 else "hourly",
                        "reason": "Repeated clock interval."}
            return dict(frequency="custom", interval_size=unit // 60 if unit % 60 == 0 else unit,
                        interval_unit="hour" if unit % 60 == 0 else "minute",
                        reason="Repeated subday clock interval.")
    return {"frequency": "daily" if len(dates) > 1 else "hourly",
            "reason": "Irregular event times. Group events without synthesizing missing intervals."}


class Calendar:
    """A normalized, reusable period grid. All operations use Gregorian civil dates."""

    def __init__(self, params, stamps):
        if not isinstance(params, dict):
            raise ValueError("A calendar must be a settings object.")
        values = [stamp(v) for v in stamps]
        self.zone = _zone(values)
        requested = frequency(params.get("frequency", "monthly"))
        if requested == "auto":
            if not values:
                raise ValueError("Automatic granularity needs dated observations.")
            params = {**params, "custom_boundaries": [], "interval_anchor": "", **recommend(values)}
            if (params["frequency"] == "yearly" and params.get("fiscal_month", 1) != 1
                    and all(v.month == params["fiscal_month"] and v.day == 1 for v in values)):
                params["frequency"] = "financial_year"
        self.frequency = label = frequency(params.get("frequency", "monthly"))
        fiscal = _positive(params.get("fiscal_month", 1), "fiscal_month")
        if fiscal > 12:
            raise ValueError("fiscal_month must be from 1 to 12.")
        weekdays = params.get("working_days", list(range(1, 8)))
        if (not isinstance(weekdays, list) or not weekdays or
                any(type(x) is not int or not 1 <= x <= 7 for x in weekdays)
                or len(set(weekdays)) != len(weekdays)):
            raise ValueError("Use distinct ISO working days 1 (Monday) to 7 (Sunday).")
        self.week = tuple(sorted(weekdays))
        holidays = params.get("holidays", [])
        if not isinstance(holidays, list):
            raise ValueError("holidays must be a list of ISO dates.")
        off = sorted(iso_day(day) for day in holidays)
        if len(set(off)) != len(off):
            raise ValueError("Remove duplicate holiday dates.")
        self.closed = tuple(d.toordinal() for d in off if d.isoweekday() in self.week)
        self.restricted = bool(self.closed) or len(self.week) < 7
        self.settings = {"frequency": label}
        if self.restricted or off:
            self.settings.update(working_days=list(self.week), holidays=[d.isoformat() for d in off])
        if self.zone is not None:
            offset = int(self.zone.utcoffset(None).total_seconds() // 60)
            if params.get("utc_offset_minutes", offset) != offset:
                raise ValueError("The timestamp offset conflicts with the declared calendar.")
            self.settings["utc_offset_minutes"] = offset
        elif "utc_offset_minutes" in params:
            offset = params["utc_offset_minutes"]
            if type(offset) is not int or abs(offset) >= 1440 or any(isinstance(v, datetime) for v in values):
                raise ValueError("Use the original declared clock offset for every timestamp.")
            self.settings["utc_offset_minutes"] = offset
        if label in ("quarterly", "half_yearly", "financial_year", "custom"):
            self.settings["fiscal_month"] = fiscal
        self.rolling_days = 0
        self.boundaries = ()
        self.minutes = self.months = self.days = 0
        self.season = 0
        self.timed = False
        earliest = min((_day(v) for v in values if self.is_open(v)), default=date(1970, 1, 5))
        custom = params.get("custom_boundaries", []) if label == "custom" else []
        if not isinstance(custom, list):
            raise ValueError("custom_boundaries must be an ordered list.")
        if custom:
            edges = tuple(stamp(item) for item in custom)
            if len(edges) < 2 or len({type(d) for d in edges}) > 1:
                raise ValueError("Supply at least two boundaries with matching date or time precision.")
            self.timed = isinstance(edges[0], datetime)
            if self.timed and _zone(edges) != self.zone:
                raise ValueError("Custom boundaries must use the observations' clock.")
            if any(a >= b for a, b in zip(edges, edges[1:])):
                raise ValueError("Explicit calendar boundaries must increase strictly.")
            self.boundaries = edges
            self.settings["custom_boundaries"] = [v.isoformat() for v in edges]
            return
        base, size = label, 1
        anchor = None
        if label in ("custom", "fortnightly") and params.get("interval_anchor") not in (None, ""):
            anchor = stamp(params["interval_anchor"])
        if label == "custom":
            unit = params.get("interval_unit")
            if not isinstance(unit, str) or unit.removesuffix("s") not in _UNITS:
                raise ValueError("A custom interval requires a size and calendar unit or explicit boundaries.")
            unit = unit.removesuffix("s")
            base = frequency(unit)
            size = _positive(params.get("interval_size", 1), "interval_size")
            self.settings.update(interval_unit=unit, interval_size=size)
        if label == "rolling":
            self.rolling_days = _positive(params.get("rolling_days", 7), "rolling_days")
            self.settings["rolling_days"] = self.rolling_days
        if base in _MINUTES:
            self.minutes = size * _MINUTES[base]
            self.timed = True
            if requested == "auto" and label == "custom":
                first = min((v for v in values if self.is_open(v) and isinstance(v, datetime)), default=None)
                if first is not None:
                    anchor = first.replace(second=0, microsecond=0)
            if anchor is None:
                anchor = _midnight(earliest, self.zone)
            elif not isinstance(anchor, datetime):
                anchor = _midnight(anchor, self.zone)
            if anchor.tzinfo != self.zone or anchor.second or anchor.microsecond:
                raise ValueError("The interval anchor needs the same clock and whole-minute precision.")
            if not self.is_open(anchor):
                raise ValueError("Select an open day for the clock anchor.")
            self.season = 1440 // self.minutes if 1440 % self.minutes == 0 else 0
        elif base in _MONTHS:
            self.months = size * _MONTHS[base]
            self.season = 12 // self.months if 12 % self.months == 0 and self.months < 12 else 0
            origin = 1 if label in ("yearly", "monthly") else fiscal
            if anchor is None:
                index = (earliest.month - origin) % _MONTHS[base]
                anchor = iso_day(add_months(earliest.replace(day=1).isoformat(), -index))
            if isinstance(anchor, datetime) or anchor.day != 1:
                raise ValueError("Month-based custom anchors must be first-of-month dates.")
            self.month_ends = bool(values) and all(v.day == monthrange(v.year, v.month)[1] for v in values)
            self.month_day = _month_day(values)
            if (label == "custom" and self.month_day and self.month_day > 1
                    and (requested == "auto" or params.get("label_day") == self.month_day)):
                # Direct monthly series can be labelled on their usual due
                # date. Keep the bucket's opening day for aggregating events.
                self.settings["label_day"] = self.month_day
        else:
            self.days = size * _DAYS[base]
            self.business = base in ("daily", "rolling") and self.restricted
            if isinstance(anchor, datetime):
                raise ValueError("Day and week anchors require an ISO calendar date.")
            if base in ("weekly", "fortnightly"):
                anchor = anchor or earliest - timedelta(days=earliest.weekday())
                self.season = 364 // self.days if 364 % self.days == 0 else 0
            else:
                anchor = anchor or earliest
                if self.business and not self.is_open(anchor):
                    raise ValueError("Use a working date for the interval anchor.")
                self.season = len(self.week) // size if len(self.week) % size == 0 else 0
        self.anchor = anchor
        if label in ("custom", "fortnightly"):
            self.settings["interval_anchor"] = anchor.isoformat()

    def is_open(self, value):
        d = _day(value)
        i = bisect_left(self.closed, d.toordinal())
        return d.isoweekday() in self.week and (i == len(self.closed) or self.closed[i] != d.toordinal())

    def _rank(self, d):
        """Number of open dates strictly before d. Year 1 starts on a Monday."""
        ordinal = d.toordinal()
        weeks, day = divmod(ordinal - 1, 7)
        return weeks * len(self.week) + bisect_right(self.week, day) - bisect_left(self.closed, ordinal)

    def _date(self, rank):
        if not self.closed:
            weeks, i = divmod(rank, len(self.week))
            return date.fromordinal(weeks * 7 + self.week[i])
        low, high = 1, date.max.toordinal()
        while low < high:
            mid = (low + high + 1) // 2
            if self._rank(date.fromordinal(mid)) > rank:
                high = mid - 1
            else:
                low = mid
        d = date.fromordinal(low)
        if not self.is_open(d) or self._rank(d) != rank:
            raise ValueError("Working calendar exceeds supported civil dates.")
        return d

    def _index(self, value):
        if self.timed and (not isinstance(value, datetime) or value.tzinfo != self.zone):
            raise ValueError("Subday periods require timestamps on the declared clock.")
        if self.boundaries:
            i = bisect_right(self.boundaries, value if self.timed else _day(value)) - 1
            if not 0 <= i < len(self.boundaries) - 1:
                raise ValueError("Supply a custom calendar covering each observation and the final period end.")
            return i
        d = _day(value)
        if self.minutes:
            stride = self._rank(d) - self._rank(self.anchor)
            return (stride * 1440 + (value.hour-self.anchor.hour)*60 + value.minute-self.anchor.minute) // self.minutes
        if self.months:
            return ((d.year-self.anchor.year)*12 + d.month-self.anchor.month) // self.months
        days = self._rank(d) - self._rank(self.anchor) if self.business else (d-self.anchor).days
        return days // self.days

    def distance(self, earlier_bucket, later_bucket):
        return self._index(later_bucket) - self._index(earlier_bucket)

    def bucket(self, value):
        if self.boundaries:
            return self.boundaries[self._index(value)]
        return self.shift(self.anchor, self._index(value))

    def end(self, value):
        """Exclusive upper boundary, including the terminal fence of a custom grid."""
        if self.boundaries:
            return self.boundaries[self._index(value) + 1]
        return self.shift(value, 1)

    def shift(self, value, steps):
        """Shift an original grid anchor. Avoid repeated clipping at short month ends."""
        if type(steps) is not int:
            raise ValueError("A period offset must be an integer.")
        if self.boundaries:
            i = self._index(value) + steps
            if not 0 <= i < len(self.boundaries) - 1:
                raise ValueError("Extend the custom calendar through the last forecast period's exclusive end.")
            return self.boundaries[i]
        if self.minutes:
            if not isinstance(value, datetime) or value.tzinfo != self.zone:
                raise ValueError("Subday periods require timestamps on the declared clock.")
            if not self.restricted:
                return value + timedelta(minutes=self.minutes * steps)
            days, minute = divmod(value.hour * 60 + value.minute + self.minutes * steps, 1440)
            d = self._date(self._rank(value) + days)
            return value.replace(year=d.year, month=d.month, day=d.day, hour=minute // 60, minute=minute % 60)
        d = _day(value)
        if self.months:
            last_day = d.day > 1 and self.month_ends
            shifted = iso_day(add_months(d.isoformat(), self.months * steps, last_day))
            # A series may begin in a short February. A 29th/30th label
            # must recover its day on later months. Bucket anchors stay at 1.
            if d.day > 1 and self.month_day and not last_day:
                shifted = shifted.replace(day=min(self.month_day, monthrange(shifted.year, shifted.month)[1]))
            return shifted
        if self.business:
            return self._date(self._rank(d) + self.days * steps)
        return d + timedelta(days=self.days * steps)


def calendar_for(params, stamps=()):
    return Calendar(params, stamps)


def automatic_horizon(calendar, stamps):
    """Recommend up to one seasonal cycle, reserving four observed points per lead."""
    limit = max(1, len(stamps) // 4)
    if calendar.season > 1:
        limit = min(limit, calendar.season)
    if calendar.boundaries:
        available = len(calendar.boundaries) - 2 - calendar._index(max(stamps))
        if available < 1:
            raise ValueError("Extend the custom calendar through at least one future period.")
        limit = min(limit, available)
    return limit
