"""Timestamps: always YYYY-MM-DDTHH:MM:SS+06:00 (Problem Statement §7.2)."""
import re
from datetime import date, datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_ts(value) -> datetime | None:
    """Return an aware datetime, or None if the value is not a valid timestamp."""
    if not isinstance(value, str) or not _TS_RE.match(value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def parse_date(value) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def epoch(dt: datetime) -> int:
    return int(dt.timestamp())


def dhaka(dt: datetime) -> datetime:
    return dt.astimezone(DHAKA)
