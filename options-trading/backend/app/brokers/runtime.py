"""Broker / market-data factory — SIM vs LIVE Jainam."""

from __future__ import annotations

import logging

from app.brokers import simulator as sim_mod
from app.brokers.jainam_xts import jainam_broker, jainam_client
from app.core.settings import get_settings, reload_settings
from app.market import feed as sim_feed_mod
from app.market.live_feed import live_market

logger = logging.getLogger("options.runtime")


class Runtime:
    def __init__(self) -> None:
        self.mode = "SIM"
        self.broker = sim_mod.broker
        self.market = sim_feed_mod.market_data
        self._started = False

    def refresh(self, force: bool = False) -> None:
        settings = get_settings()
        mode = settings.trading_mode.upper()
        if not force and mode == self.mode and self._started:
            return
        prev = self.mode
        self.mode = mode
        if self.mode == "LIVE":
            self.broker = jainam_broker
            self.market = live_market
            if prev != "LIVE":
                logger.warning("TRADING_MODE=LIVE — real orders / real money via Jainam")
        else:
            self.broker = sim_mod.broker
            self.market = sim_feed_mod.market_data
            if prev != "SIM":
                logger.info("TRADING_MODE=SIM — paper trading")

    def ensure_started(self) -> None:
        reload_settings()
        self.refresh(force=True)
        if self.mode == "LIVE":
            try:
                sim_feed_mod.market_data.stop()
            except Exception:
                pass
            live_market.start()
        else:
            try:
                live_market.stop()
            except Exception:
                pass
            sim_feed_mod.market_data.start()
        self._started = True


runtime = Runtime()


def active_broker():
    runtime.refresh()
    return runtime.broker


def active_market():
    runtime.refresh()
    return runtime.market


def broker_status() -> dict:
    settings = get_settings()
    status = {
        "trading_mode": settings.trading_mode,
        "is_live": settings.is_live,
        "warning": (
            "LIVE mode sends REAL orders with REAL money"
            if settings.is_live
            else "Simulator mode — no real orders"
        ),
    }
    if settings.is_live:
        status["jainam"] = jainam_client.status()
    else:
        status["jainam"] = {
            "broker": "SIMULATOR",
            "interactive_logged_in": True,
            "market_logged_in": True,
        }
    return status
