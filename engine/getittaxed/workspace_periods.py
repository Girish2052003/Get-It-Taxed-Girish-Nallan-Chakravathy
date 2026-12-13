"""Parse an output cadence separately from an elapsed horizon.

A calendar month has no fixed number of days. Never turn a question about
calendar months into a fictional fixed-length daily projection.
"""
import re

WORDS = "one two three four five six seven eight nine ten eleven twelve".split()
UNITS = {"minute": "minutely", "hour": "hourly", "day": "daily", "week": "weekly",
         "fortnight": "fortnightly", "month": "monthly", "quarter": "quarterly",
         "half-year": "half_yearly", "year": "yearly", "financial year": "financial_year",
         "fiscal year": "financial_year"}
CADENCE = {**{v: v for v in UNITS.values()}, "minute-wise": "minutely", "per minute": "minutely",
           "half-yearly": "half_yearly", "semiannual": "half_yearly", "annual": "yearly",
           "annually": "yearly", "financial year-wise": "financial_year",
           "financial-year": "financial_year", "fiscal-year": "financial_year",
           "financial year": "financial_year", "fiscal year": "financial_year"}
WINDOW = re.compile(r"\b(?:next|for|over)\s+(?:the\s+next\s+)?(?P<number>[+-]?\d+|" + "|".join(WORDS) +
                    r")\s+(?P<unit>" + "|".join(UNITS) + r")s?\b")
CUSTOM = re.compile(r"\bevery\s+([+-]?\d+|" + "|".join(WORDS) +
                    r")\s+(minute|hour|day|week|month|quarter|year)s?\b")
ROLLING = re.compile(r"\brolling\s+([+-]?\d+|" + "|".join(WORDS) + r")[ -]days?\b")
PERIOD_COUNT = re.compile(r"\b(?:for|next|over)\s+(?:the\s+next\s+)?([+-]?\d+|" + "|".join(WORDS) +
                          r")\s+(?:future\s+)?(?:periods?|intervals?)\b")
LABEL = re.compile(r"\b(?:" + "|".join(sorted(CADENCE, key=len, reverse=True)) + r")\b")
SINGLE = re.compile(r"\b(?:" + "|".join(sorted(UNITS, key=len, reverse=True)) + r")\b")
MINUTES = dict(minutely=1, hourly=60, daily=1440, weekly=10080, fortnightly=20160)
MONTHS = dict(monthly=1, quarterly=3, half_yearly=6, yearly=12, financial_year=12)


def periods(count, source, requested):
    for scale in (MINUTES, MONTHS):
        if source in scale and requested in scale:
            size, remainder = divmod(count * scale[source], scale[requested])
            if not remainder and size > 0:
                return size
    raise ValueError("This duration is not an exact whole number of the requested intervals. "
                     "Choose the output frequency and enter the number of periods ahead.")


def _count(value):
    count = WORDS.index(value) + 1 if value in WORDS else int(value)
    if count <= 0:
        raise ValueError("An interval or period count must be positive.")
    return count


def resolve(command, forecasting):
    words = re.sub(r'"[^"]*"|\[[^\]]*\]', "", command.casefold())
    windows = list(WINDOW.finditer(words)) if forecasting else []
    steps = PERIOD_COUNT.findall(words) if forecasting else []
    if len(windows) + len(steps) > 1:
        raise ValueError("Multiple forecast horizons. Use the calendar panel for individual period counts.")
    outside = WINDOW.sub("", words) if windows else words
    if steps:
        outside = PERIOD_COUNT.sub("", outside)
    intervals, rolling = CUSTOM.findall(outside), ROLLING.findall(outside)
    if len(intervals) + len(rolling) > 1:
        raise ValueError("Use the calendar panel for multiple custom schedules.")
    outside = CUSTOM.sub("", ROLLING.sub("", outside))
    if re.search(r"\b(?:every\s+[+-]?\d|rolling\b)", outside):
        raise ValueError("Specify a custom interval or a rolling window in days.")
    frequencies = list(dict.fromkeys(CADENCE[m[0]] for m in LABEL.finditer(outside)))
    edits = {"horizon": _count(steps[0])} if steps else {}
    if intervals or rolling:
        if frequencies and not (rolling and frequencies == ["daily"]):
            raise ValueError("Use the calendar panel for simultaneous custom and standard schedules.")
        if rolling:
            edits.update(frequency="rolling", rolling_days=_count(rolling[0]))
            interval, base = 1, "daily"
        else:
            amount, unit = intervals[0]
            interval, base = _count(amount), UNITS[unit]
            edits.update(frequency="custom", interval_size=interval, interval_unit=unit, custom_boundaries=[])
        if windows:
            number, unit = windows[0]["number"], UNITS[windows[0]["unit"]]
            length, extra = divmod(periods(_count(number), unit, base), interval)
            if extra or not length:
                raise ValueError("Choose a horizon covering a whole number of custom intervals.")
            edits["horizon"] = length
        return edits
    if windows:
        value, unit = windows[0]["number"], UNITS[windows[0]["unit"]]
        count = _count(value)
        frequencies = frequencies or [unit]
        sizes = {name: periods(count, unit, name) for name in frequencies}
        edits["horizon"] = sizes[frequencies[0]]
        if len(frequencies) > 1:
            edits["resolution_horizons"] = sizes
    elif not frequencies and (single := SINGLE.search(words)):
        frequencies = [UNITS[single[0]]]
    if frequencies:
        edits["frequency"] = frequencies[0]
    if forecasting and len(frequencies) > 1:
        edits.update(frequencies=frequencies, multiresolution=True)
    return edits
