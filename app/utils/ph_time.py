"""
Philippine calendar helpers (UTC+8, no daylight saving time)
"""

from datetime import date, datetime, timedelta, timezone

PH_TIMEZONE = timezone(timedelta(hours=8), "Asia/Manila")


def today_in_ph() -> date:
    """Today's date in the Philippines"""
    return datetime.now(PH_TIMEZONE).date()


def to_ph_month(value: datetime) -> str:
    """The YYYY-MM month a stored timestamp falls in, in Philippine time.

    MongoDB returns naive datetimes that are stored as UTC.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(PH_TIMEZONE).strftime("%Y-%m")


def ph_month_start(month: str) -> datetime:
    """Midnight on the first day of a YYYY-MM month, in Philippine time"""
    year, month_number = (int(part) for part in month.split("-"))
    return datetime(year, month_number, 1, tzinfo=PH_TIMEZONE)


def next_month(month: str) -> str:
    """The YYYY-MM month after the given one"""
    year, month_number = (int(part) for part in month.split("-"))
    return f"{year + month_number // 12}-{month_number % 12 + 1:02d}"
