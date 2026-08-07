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
            # Attempt Jainam login; if broker rejects keys, keep LIVE config
            # but fall back market feed to simulator so the UI remains usable.
            try:
                from app.brokers.jainam_xts import JainamAPIError, jainam_client

                if not jainam_client.interactive_logged_in or not jainam_client.market_logged_in:
                    try:
                        jainam_client.login_all()
                        logger.info("Jainam LIVE login successful")
                    except JainamAPIError as exc:
                        logger.error(
                            "Jainam LIVE login failed (%s). "
                            "Orders blocked until login works; using simulator market feed.",
                            exc,
                        )
                        self.market = sim_feed_mod.market_data
                        sim_feed_mod.market_data.start()
                        try:
                            live_market.stop()
                        except Exception:
                            pass
                        self._started = True
                        return
            except Exception as exc:
                logger.error("LIVE startup error: %s", exc)
                self.market = sim_feed_mod.market_data
                sim_feed_mod.market_data.start()
                self._started = True
                return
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
        jstatus = jainam_client.status()
        status["jainam"] = jstatus
        if not jstatus.get("interactive_logged_in"):
            status["warning"] = (
                "LIVE configured but Jainam login failed (Data Not found). "
                "Fix/activate SMPC API keys, then click Go LIVE + Login. "
                "Market quotes may use simulator until login succeeds."
            )
            status["login_required"] = True
    else:
        status["jainam"] = {
            "broker": "SIMULATOR",
            "interactive_logged_in": True,
            "market_logged_in": True,
        }
        status["login_required"] = False
    return status
