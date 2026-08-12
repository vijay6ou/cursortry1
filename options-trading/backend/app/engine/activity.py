"""Helpers to record complete activity events (engine + API)."""

from __future__ import annotations

import time
from typing import Any, Optional

from app.engine.market_clock import now_ist
from app.storage.activity_store import append_activity


def ist_ts_str(dt=None) -> str:
    d = dt or now_ist()
    return d.strftime("%d/%m/%Y, %H:%M:%S")


def leg_snapshot(leg: Any) -> dict[str, Any]:
    cfg = getattr(leg, "config", None) or leg
    return {
        "leg_id": getattr(cfg, "id", None),
        "transaction": _enum(getattr(cfg, "transaction", None)),
        "option_type": _enum(getattr(cfg, "option_type", None)),
        "strike": getattr(leg, "resolved_strike", None)
        or getattr(cfg, "strike", None)
        or _enum(getattr(cfg, "relative_strike", None)),
        "expiry": str(getattr(cfg, "expiry", None) or "") or None,
        "trading_symbol": getattr(leg, "trading_symbol", None)
        or getattr(cfg, "trading_symbol", None),
        "lots": getattr(cfg, "lots", None),
        "product": _enum(getattr(cfg, "product", None)),
        "status": _enum(getattr(leg, "status", None)),
        "filled_qty": getattr(leg, "filled_qty", None),
        "avg_entry_price": getattr(leg, "avg_entry_price", None),
        "avg_exit_price": getattr(leg, "avg_exit_price", None),
        "ltp": getattr(leg, "ltp", None),
        "pnl": getattr(leg, "pnl", None),
        "unrealized_pnl": getattr(leg, "unrealized_pnl", None),
        "realized_pnl": getattr(leg, "realized_pnl", None),
        "entry_order_id": getattr(leg, "entry_order_id", None),
        "exit_order_id": getattr(leg, "exit_order_id", None),
        "notes": list(getattr(leg, "notes", None) or [])[-5:],
    }


def portfolio_snapshot(rt: Any) -> dict[str, Any]:
    cfg = getattr(rt, "config", None)
    return {
        "portfolio_id": getattr(cfg, "id", None),
        "portfolio_name": getattr(cfg, "name", None),
        "symbol": getattr(cfg, "symbol", None),
        "exchange": _enum(getattr(cfg, "exchange", None)),
        "status": _enum(getattr(rt, "status", None)),
        "pnl": getattr(rt, "pnl", None),
        "value_per_lot": getattr(rt, "value_per_lot", None),
        "value_all_lots": getattr(rt, "value_all_lots", None),
        "entry_combined_premium": getattr(rt, "entry_combined_premium", None),
        "strategy_tag": getattr(cfg, "strategy_tag", None),
        "legs": [leg_snapshot(l) for l in (getattr(rt, "legs", None) or [])],
        "messages_tail": list(getattr(rt, "messages", None) or [])[-5:],
    }


def book_signature(rt: Any) -> tuple:
    """Compact signature of fill/status/lots — ignores LTP/MTM noise."""
    parts = []
    for leg in getattr(rt, "legs", None) or []:
        cfg = getattr(leg, "config", None)
        parts.append(
            (
                getattr(cfg, "id", None),
                _enum(getattr(leg, "status", None)),
                int(getattr(leg, "filled_qty", 0) or 0),
                round(float(getattr(leg, "avg_entry_price", 0) or 0), 4),
                round(float(getattr(leg, "avg_exit_price", 0) or 0), 4),
                int(getattr(cfg, "lots", 0) or 0) if cfg else 0,
                str(getattr(leg, "trading_symbol", None) or ""),
            )
        )
    return (
        _enum(getattr(rt, "status", None)),
        round(float(getattr(rt, "entry_combined_premium", 0) or 0), 4),
        tuple(parts),
    )


def record_event(
    *,
    level: str = "info",
    kind: str = "event",
    text: str = "",
    details: Optional[dict[str, Any]] = None,
    entry_id: Optional[str] = None,
    ts: Optional[str] = None,
    ts_ms: Optional[int] = None,
) -> dict[str, Any]:
    ist = now_ist()
    day = ist.strftime("%Y-%m-%d")
    entry: dict[str, Any] = {
        "level": level or "info",
        "kind": kind or "event",
        "text": str(text or ""),
        "details": details or {},
        "ts": ts or ist_ts_str(ist),
        "ts_ms": int(ts_ms or time.time() * 1000),
        "source": "server",
    }
    if entry_id:
        entry["id"] = entry_id
    result = append_activity(day, entry)
    try:
        from app.core.alerts import send_alert_async

        send_alert_async(result if isinstance(result, dict) else entry)
    except Exception:
        pass
    return result


def record_portfolio_event(
    rt: Any,
    text: str,
    *,
    level: str = "info",
    kind: str = "engine",
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    details = portfolio_snapshot(rt)
    if extra:
        details = {**details, **extra}
    return record_event(level=level, kind=kind, text=text, details=details)


def _enum(v: Any) -> Any:
    if v is None:
        return None
    return getattr(v, "value", v)
