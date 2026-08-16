"""Desk arming / keepalive state for unmonitored LIVE readiness."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger("options.desk")

_lock = threading.RLock()
_keepalive_thread: Optional[threading.Thread] = None
_keepalive_stop = threading.Event()
_KEEPALIVE_INTERVAL_SEC = 20.0

# Durable-enough in-process desk metrics (also mirrored into broker_status)
_state: dict[str, Any] = {
    "last_ping_at": None,
    "last_ping_ok": None,
    "last_repair_at": None,
    "last_repair_ok": None,
    "repair_count": 0,
    "last_freeze_at": None,
    "last_freeze_reason": None,
    "last_armed_at": None,
    "frozen": False,
    "armed": True,  # SIM always armed; LIVE derived from connection
}


def snapshot_age_sec() -> Optional[float]:
    try:
        from app.storage.dashboard_store import load_state

        snap = load_state("minute_snapshot_meta", {}) or {}
        ts = snap.get("captured_at") or snap.get("updated_at")
        if not ts:
            # Fall back to portfolio persist mtime via workspace
            ws = load_state("workspace", {}) or {}
            ts = ws.get("updated_at")
        if not ts:
            return None
        if isinstance(ts, (int, float)):
            return max(0.0, time.time() - float(ts))
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds())
    except Exception:
        return None


def record_ping(*, ok: bool, repaired: bool = False, repair_ok: bool | None = None) -> None:
    now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    with _lock:
        _state["last_ping_at"] = now
        _state["last_ping_ok"] = bool(ok)
        if repaired:
            _state["last_repair_at"] = now
            _state["repair_count"] = int(_state.get("repair_count") or 0) + 1
            _state["last_repair_ok"] = True if repair_ok is None else bool(repair_ok)


def set_armed_from_connection(state: str, detail: str = "") -> dict[str, Any]:
    """Update armed/frozen from connection state. Returns desk dict."""
    with _lock:
        from app.core.settings import get_settings

        settings = get_settings()
        if not settings.is_live or state == "SIM":
            was_frozen = bool(_state.get("frozen"))
            _state["armed"] = True
            _state["frozen"] = False
            _state["last_freeze_reason"] = None
            if was_frozen:
                _state["last_armed_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
            return desk_dict_unlocked(connection_state=state)

        armed = state == "LIVE"
        was_frozen = bool(_state.get("frozen"))
        _state["armed"] = armed
        _state["frozen"] = not armed
        if not armed:
            reason = detail or f"connection={state}"
            if was_frozen is False or reason != _state.get("last_freeze_reason"):
                _state["last_freeze_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
                _state["last_freeze_reason"] = reason
                try:
                    from app.engine.activity import record_event

                    record_event(
                        level="warn",
                        kind="freeze",
                        text=f"Desk FROZEN — {reason}",
                        details={"connection_state": state, "reason": reason},
                    )
                except Exception:
                    pass
        elif was_frozen:
            _state["last_armed_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
            _state["last_freeze_reason"] = None
            try:
                from app.engine.activity import record_event

                record_event(
                    level="ok",
                    kind="armed",
                    text="Desk ARMED — feed LIVE",
                    details={"connection_state": state},
                )
            except Exception:
                pass
        return desk_dict_unlocked(connection_state=state)


def desk_dict_unlocked(*, connection_state: str | None = None) -> dict[str, Any]:
    age = snapshot_age_sec()
    return {
        "armed": bool(_state.get("armed")),
        "frozen": bool(_state.get("frozen")),
        "risk_mode": "ARMED" if _state.get("armed") else "FROZEN",
        "connection_state": connection_state,
        "last_ping_at": _state.get("last_ping_at"),
        "last_ping_ok": _state.get("last_ping_ok"),
        "last_repair_at": _state.get("last_repair_at"),
        "last_repair_ok": _state.get("last_repair_ok"),
        "repair_count": int(_state.get("repair_count") or 0),
        "last_freeze_at": _state.get("last_freeze_at"),
        "last_freeze_reason": _state.get("last_freeze_reason"),
        "last_armed_at": _state.get("last_armed_at"),
        "snapshot_age_sec": round(age, 1) if age is not None else None,
        "keepalive_running": bool(
            _keepalive_thread is not None and _keepalive_thread.is_alive()
        ),
    }


def desk_health(connection_state: str | None = None) -> dict[str, Any]:
    with _lock:
        return desk_dict_unlocked(connection_state=connection_state)


def is_live_armed() -> bool:
    """Engine fail-closed gate: True only when LIVE feed is healthy (or SIM)."""
    from app.core.settings import get_settings

    settings = get_settings()
    if not settings.is_live:
        return True
    with _lock:
        # Prefer desk cache maintained by keepalive / ping / status
        if _state.get("last_ping_at") is not None or _state.get("last_freeze_at") is not None or _state.get("last_armed_at") is not None:
            return bool(_state.get("armed"))
    try:
        from app.brokers.runtime import broker_status

        status = broker_status()
        state = (status.get("connection") or {}).get("state")
        return state == "LIVE"
    except Exception:
        return False


def interactive_ok_for_emergency() -> bool:
    """Emergency SqOff allowed when interactive session is up (feed may be degraded)."""
    from app.core.settings import get_settings

    if not get_settings().is_live:
        return True
    try:
        from app.brokers.jainam_xts import jainam_client

        return bool(jainam_client.interactive_logged_in)
    except Exception:
        return False


def _keepalive_loop() -> None:
    from app.core.settings import get_settings
    from app.brokers.runtime import broker_ping

    logger.info("Desk keepalive started (interval=%.0fs)", _KEEPALIVE_INTERVAL_SEC)
    while not _keepalive_stop.wait(_KEEPALIVE_INTERVAL_SEC):
        try:
            if not get_settings().is_live:
                set_armed_from_connection("SIM", "simulator")
                continue
            result = broker_ping(auto_repair=True)
            repaired = bool(result.get("repaired"))
            ok = bool(result.get("ok"))
            record_ping(
                ok=ok,
                repaired=repaired,
                repair_ok=ok if repaired else None,
            )
            if repaired:
                try:
                    from app.engine.activity import record_event

                    record_event(
                        level="ok" if ok else "err",
                        kind="repair",
                        text=(
                            "Session auto-repaired — feed resumed"
                            if ok
                            else f"Session repair failed: {result.get('repair_error') or 'unknown'}"
                        ),
                        details={
                            "connection_state": result.get("connection_state"),
                            "repair_error": result.get("repair_error"),
                        },
                    )
                except Exception:
                    pass
            conn = result.get("connection") or {}
            set_armed_from_connection(
                str(conn.get("state") or result.get("connection_state") or "LOGIN_REQUIRED"),
                str(conn.get("detail") or ""),
            )
        except Exception as exc:
            logger.warning("Keepalive tick failed: %s", exc)
            try:
                set_armed_from_connection("DEGRADED", f"keepalive error: {exc}")
            except Exception:
                pass
    logger.info("Desk keepalive stopped")


def start_keepalive() -> None:
    global _keepalive_thread
    with _lock:
        if _keepalive_thread is not None and _keepalive_thread.is_alive():
            return
        _keepalive_stop.clear()
        _keepalive_thread = threading.Thread(
            target=_keepalive_loop, daemon=True, name="desk-keepalive"
        )
        _keepalive_thread.start()


def stop_keepalive() -> None:
    _keepalive_stop.set()
    t = _keepalive_thread
    if t is not None and t.is_alive():
        t.join(timeout=2.0)
