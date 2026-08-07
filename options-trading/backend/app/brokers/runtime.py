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

    def ensure_started(self, *, do_login: bool = True) -> None:
        reload_settings()
        self.refresh(force=True)
        if self.mode == "LIVE":
            logged_in = False
            if do_login:
                try:
                    from app.brokers.jainam_xts import JainamAPIError, jainam_client

                    # Pause feed so polls cannot race a token rotation
                    try:
                        live_market.stop()
                    except Exception:
                        pass
                    try:
                        jainam_client.login_all()
                        logger.info("Jainam LIVE login successful")
                        logged_in = True
                    except JainamAPIError as exc:
                        logger.error(
                            "Jainam LIVE login failed (%s). "
                            "Orders blocked until login works; using simulator market feed.",
                            exc,
                        )
                        self.market = sim_feed_mod.market_data
                        sim_feed_mod.market_data.start()
                        self._started = True
                        return
                except Exception as exc:
                    logger.error("LIVE startup error: %s", exc)
                    self.market = sim_feed_mod.market_data
                    sim_feed_mod.market_data.start()
                    self._started = True
                    return
            else:
                logged_in = (
                    jainam_client.interactive_logged_in and jainam_client.market_logged_in
                )

            try:
                sim_feed_mod.market_data.stop()
            except Exception:
                pass
            self.broker = jainam_broker
            self.market = live_market
            if logged_in:
                try:
                    from app.market.live_instruments import live_instruments

                    if not live_instruments.loaded:
                        live_instruments.load(force=True)
                except Exception as exc:
                    logger.warning("Instrument master load: %s", exc)
                live_market.activate()
        else:
            try:
                live_market.stop()
            except Exception:
                pass
            sim_feed_mod.market_data.start()
        self._started = True


runtime = Runtime()


def activate_live_after_login() -> dict:
    """Call after explicit /broker/login so UI gets live books + quotes."""
    reload_settings()
    runtime.refresh(force=True)
    runtime.broker = jainam_broker
    runtime.market = live_market
    try:
        sim_feed_mod.market_data.stop()
    except Exception:
        pass
    try:
        from app.market.live_instruments import live_instruments

        if not live_instruments.loaded:
            live_instruments.load(force=True)
    except Exception as exc:
        logger.warning("Instrument master load: %s", exc)
    feed_status = live_market.activate()
    runtime._started = True
    return feed_status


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
        status["live_feed"] = live_market.status()
        if not jstatus.get("interactive_logged_in") or not jstatus.get("market_logged_in"):
            status["warning"] = (
                "LIVE mode but Jainam not fully logged in. Click Go LIVE + Login. "
                "Market quotes stay empty until login succeeds."
            )
            status["login_required"] = True
        elif live_market.last_error:
            status["warning"] = f"LIVE connected but feed issue: {live_market.last_error}"
    else:
        status["jainam"] = {
            "broker": "SIMULATOR",
            "interactive_logged_in": True,
            "market_logged_in": True,
        }
        status["login_required"] = False
        status["live_feed"] = {"running": False}
    return status
