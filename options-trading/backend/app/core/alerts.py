"""Off-host alert webhook (best-effort, never blocks the trading path)."""

from __future__ import annotations

import logging
import threading
from typing import Any

logger = logging.getLogger("options.alerts")

_ALERT_KINDS = {
    "freeze",
    "armed",
    "repair",
    "park",
    "fill_timeout",
    "disarm",
    "sqoff_blocked",
    "persist",
    "lease",
    "loss_kill",
    "account_flat",
}
_ALERT_LEVELS = {"warn", "err", "error", "critical"}


def should_alert(level: str, kind: str) -> bool:
    lv = (level or "").lower()
    kd = (kind or "").lower()
    if kd in _ALERT_KINDS:
        return True
    return lv in _ALERT_LEVELS


def send_alert_async(entry: dict[str, Any]) -> None:
    """Fire-and-forget POST to ALERT_WEBHOOK_URL when configured."""
    try:
        from app.core.settings import get_settings

        url = (get_settings().alert_webhook_url or "").strip()
    except Exception:
        return
    if not url:
        return
    if not should_alert(str(entry.get("level") or ""), str(entry.get("kind") or "")):
        return

    def _post() -> None:
        try:
            import httpx

            httpx.post(url, json=entry, timeout=4.0)
        except Exception as exc:
            logger.warning("Alert webhook failed: %s", exc)

    threading.Thread(target=_post, daemon=True, name="alert-webhook").start()
