"""India market clock helpers.

All portfolio session times (start / end / SqOff) are Indian Standard Time
(Asia/Kolkata). Hosts often run UTC/GMT (e.g. Oracle Cloud VPS); comparing
those wall clocks to 15:25 IST falsely squares off every portfolio.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def now_ist() -> datetime:
    """Naive datetime whose clock components are IST (for time() comparisons)."""
    return datetime.now(IST).replace(tzinfo=None)


def today_ist() -> date:
    return now_ist().date()


def as_ist_naive(dt: datetime | None) -> datetime | None:
    """Normalize aware/naive datetimes to naive IST for session comparisons."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(IST).replace(tzinfo=None)
    # Assume already-IST naive values from engine.now(); leave unchanged.
    return dt


def is_after_session_sqoff(now_t: time, sqoff: time | None) -> bool:
    if sqoff is None:
        return False
    if sqoff in (time(0, 0), time(23, 59, 59)):
        return False
    return now_t >= sqoff
