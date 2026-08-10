"""Parsing helpers for points / percentage / absolute values."""

from __future__ import annotations

from typing import Optional, Tuple


def parse_value(raw: Optional[str | float | int]) -> Tuple[Optional[float], str]:
    """
    Parse a value that may be points, percentage, or absolute.
    Returns (number, kind) where kind in {'points', 'percent', 'absolute', 'empty'}.
    Absolute is only when caller treats AbsolutePremium specially; here % vs points.
    """
    if raw is None:
        return None, "empty"
    if isinstance(raw, (int, float)):
        return float(raw), "points"
    s = str(raw).strip()
    if not s:
        return None, "empty"
    if s.endswith("%"):
        try:
            return float(s[:-1].strip()), "percent"
        except ValueError:
            return None, "empty"
    try:
        return float(s), "points"
    except ValueError:
        return None, "empty"


def apply_offset(base: float, raw: Optional[str | float], sell_side: bool = False) -> float:
    """
    Apply points/% offset to a base premium.
    For sell legs, positive target % means premium decreases (profit).
    Caller decides direction; this just computes magnitude offset from base.
    """
    val, kind = parse_value(raw)
    if val is None:
        return base
    if kind == "percent":
        return base * (val / 100.0)
    return val


def adjust_price(base: float, adjust: Optional[str], is_buy: bool) -> float:
    """Limit price adjust: for BUY add buffer, for SELL subtract (unless negative adjust)."""
    val, kind = parse_value(adjust)
    if val is None:
        return base
    delta = base * (val / 100.0) if kind == "percent" else val
    if is_buy:
        return round(base + delta, 2)
    return round(base - delta, 2)


def wait_and_trade_price(ltp: float, wt: Optional[str]) -> Optional[float]:
    """
    Negative WT: wait for price <= ltp + offset (offset negative).
    Positive WT: wait for price >= ltp + offset.
    """
    val, kind = parse_value(wt)
    if val is None:
        return None
    if kind == "percent":
        return round(ltp * (1 + val / 100.0), 2)
    return round(ltp + val, 2)


def premium_gap_ok(p1: float, p2: float, gap: Optional[str]) -> bool:
    val, kind = parse_value(gap)
    if val is None:
        return True
    if p1 == 0 and p2 == 0:
        return True
    diff = abs(p1 - p2)
    if kind == "percent":
        base = max(abs(p1), abs(p2), 1e-9)
        return (diff / base) * 100.0 <= val
    return diff <= val


def signed_premium(transaction: str, premium: float, lots: int = 1) -> float:
    """Credit (SELL) is negative combined premium convention used by Stoxxo."""
    sign = -1 if transaction.upper() == "SELL" else 1
    return sign * premium * lots


def within_time(now_t, start, end) -> bool:
    if start is None and end is None:
        return True
    if start and end and start <= end:
        return start <= now_t <= end
    if start and end and start > end:
        # overnight
        return now_t >= start or now_t <= end
    if start:
        return now_t >= start
    return now_t <= end