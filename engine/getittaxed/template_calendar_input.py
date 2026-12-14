"""Static workbook-local calendar inputs, never stale formula caches or guessed epochs."""
from decimal import Decimal, InvalidOperation
import re

from openpyxl.styles.numbers import is_datetime, is_timedelta_format

from .calendar_math import iso_day, serial_date
from .number_formats import analyze_number_format, covers


def date_input(cell, format_fields, sheet, address, template):
    """Decode an actual current day; retain the raw literal separately in citations."""
    if cell.get("formula") or cell.get("value") is None:
        raise ValueError("A calendar cutoff requires an observed static cell, not a formula cache")
    value = cell["value"]
    kind = cell.get("data_type")
    if kind in {"inlineStr", "s", "str", "d"}:
        if not isinstance(value, str):
            raise ValueError("A calendar cell requires a typed date or exact ISO day")
        if kind == "d":
            value = re.sub(r"T00:00:00(?:\.0+)?$", "", value)
        return iso_day(value).isoformat()
    if kind != "n":
        raise ValueError("A calendar cutoff requires a date cell or exact ISO calendar text")
    if format_fields.get("number_format_status") != "resolved":
        raise ValueError("The calendar cell has an unresolved current number format")
    for override in sheet.get("number_format_overrides", []):
        if any(covers(area, address) for area in override.get("ranges", [])):
            raise ValueError("A calendar cell's number format is subject to unresolved conditional overrides")
    semantics = analyze_number_format(format_fields.get("number_format"), value)
    code = semantics.get("section_code")
    if (semantics.get("status") != "resolved" or not code or is_datetime(code) not in {"date", "datetime"}
            or is_timedelta_format(code) or semantics.get("percentage_scaling")):
        raise ValueError("A numeric calendar cutoff needs a confirmed date-format section")
    try:
        numeric = Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("The calendar serial is invalid") from exc
    if not numeric.is_finite() or numeric != numeric.to_integral_value() or not 0 <= numeric <= 3000000:
        raise ValueError("A calendar-day cutoff cannot use a fractional time or invalid serial")
    epoch = template.get("metadata", {}).get("date_system")
    if epoch not in {"1900", "1904"}:
        raise ValueError("The calendar input needs the current workbook's verified date epoch")
    try:
        serial = int(numeric)
        # Reconstruct through both date conversion paths, including rejection
        # of fictitious Excel serial 60 and unsupported epoch boundaries.
        actual = serial_date(serial, epoch)
        if serial_date(serial, epoch, True) != actual:
            raise ValueError("Independent calendar serial reconstruction differs")
        return actual.isoformat()
    except (ValueError, OverflowError) as exc:
        raise ValueError("Unsupported or nonexistent calendar date serial") from exc
