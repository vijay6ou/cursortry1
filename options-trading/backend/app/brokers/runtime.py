"""Broker / market-data factory — SIM vs LIVE Jainam."""

from __future__ import annotations

import logging

from app.brokers import simulator as sim_mod
from app.brokers.jainam_xts import (
    JainamAPIError,
    is_auth_session_error,
    is_transient_network_error,
    jainam_broker,
    jainam_client,
)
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
                            "Orders blocked until login works — keeping Jainam broker + live feed stopped "
                            "(no SIM price/broker mix).",
                            exc,
                        )
                        # Do NOT pair Jainam broker with simulator prices (audit latent trap).
                        self.broker = jainam_broker
                        self.market = live_market
                        try:
                            live_market.stop()
                        except Exception:
                            pass
                        self._started = True
                        return
                except Exception as exc:
                    logger.error("LIVE startup error: %s", exc)
                    self.broker = jainam_broker
                    self.market = live_market
                    try:
                        live_market.stop()
                    except Exception:
                        pass
                    self._started = True
                    return
            else:
                # Mode switch without re-login — keep existing Jainam session if present
                logged_in = bool(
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
            try:
                from app.storage.dashboard_store import load_state

                feed_state = load_state("simulator_feed", {}) or {}
                sim_feed_mod.market_data.speed = max(
                    0.1, min(float(feed_state.get("speed", 1.0)), 20.0)
                )
                sim_feed_mod.market_data.paused = bool(
                    feed_state.get("paused", False)
                )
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
    # Drop stale errors from previous session before first poll
    live_market.last_error = None
    jainam_client.last_error = None
    feed_status = live_market.activate()
    # One quick retry if the brand-new market token races on first quote
    if feed_status.get("last_error") and is_auth_session_error(feed_status.get("last_error")):
        import time as _time

        _time.sleep(0.6)
        try:
            live_market._poll_once()
            live_market.last_error = None
            feed_status = live_market.status()
        except Exception as exc:
            live_market.last_error = str(exc)
            feed_status = live_market.status()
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
        feed = live_market.status()
        status["jainam"] = jstatus
        status["live_feed"] = feed
        health = _derive_connection_health(jstatus, feed)
        status["connection"] = health
        status["connection_state"] = health["state"]
        if health["state"] != "LIVE":
            status["warning"] = health["detail"]
            status["login_required"] = health["state"] in ("DISCONNECTED", "LOGIN_REQUIRED")
        else:
            status["login_required"] = False
    else:
        status["jainam"] = {
            "broker": "SIMULATOR",
            "interactive_logged_in": True,
            "market_logged_in": True,
        }
        status["login_required"] = False
        status["live_feed"] = {"running": True}
        status["connection"] = {
            "state": "SIM",
            "detail": "Simulator mode — synthetic feed",
            "interactive_ok": True,
            "market_ok": True,
            "feed_ok": True,
            "last_tick_age_sec": 0,
            "ping_ms": None,
        }
        status["connection_state"] = "SIM"
    try:
        from app.brokers.desk_health import desk_health, set_armed_from_connection

        conn = status.get("connection") or {}
        desk = set_armed_from_connection(
            str(conn.get("state") or status.get("connection_state") or "UNKNOWN"),
            str(conn.get("detail") or ""),
        )
        status["desk"] = desk
        status["armed"] = desk.get("armed")
        status["frozen"] = desk.get("frozen")
        status["risk_mode"] = desk.get("risk_mode")
    except Exception as exc:
        logger.debug("desk health attach failed: %s", exc)
    try:
        from app.core.settings import get_settings
        from app.engine.portfolio_engine import engine as _engine

        settings = get_settings()
        kill = _engine.loss_kill_status()
        status["persist_frozen"] = bool(getattr(_engine, "_persist_frozen", False))
        status["persist_error"] = getattr(_engine, "_persist_error", None)
        status["loss_kill"] = kill
        status["sl_mode"] = "engine_only" if settings.is_live else "sim_broker_stub"
        if isinstance(status.get("desk"), dict):
            status["desk"]["persist_frozen"] = status["persist_frozen"]
            status["desk"]["persist_error"] = status["persist_error"]
            status["desk"]["loss_kill"] = kill
            status["desk"]["sl_mode"] = status["sl_mode"]
    except Exception as exc:
        logger.debug("persist/kill desk attach failed: %s", exc)
    return status


def _derive_connection_health(jstatus: dict, feed: dict) -> dict:
    """Truthful connection state — never report LIVE when tokens/feed are dead."""
    from datetime import datetime

    interactive = bool(jstatus.get("interactive_logged_in"))
    market = bool(jstatus.get("market_logged_in"))
    feed_running = bool(feed.get("running"))
    last_err = feed.get("last_error") or jstatus.get("last_error")
    last_poll = feed.get("last_poll_at")
    age = None
    if last_poll:
        try:
            age = (datetime.utcnow() - datetime.fromisoformat(last_poll)).total_seconds()
        except Exception:
            age = None

    auth_dead = bool(last_err and is_auth_session_error(last_err))
    transient = bool(last_err and is_transient_network_error(last_err))

    # Stale feed "Invalid Token" after a successful re-login must not kill a live session.
    if auth_dead and interactive and market:
        return {
            "state": "DEGRADED",
            "detail": f"Recovering from prior token error ({last_err}) — session still logged in",
            "interactive_ok": True,
            "market_ok": True,
            "feed_ok": bool(feed_running and age is not None and age <= 20),
            "last_tick_age_sec": age,
            "ping_ms": None,
        }

    # Only kill session flags on auth failures while flags already say logged-out / inconsistent
    if auth_dead:
        jainam_client.interactive_logged_in = False
        jainam_client.market_logged_in = False
        return {
            "state": "LOGIN_REQUIRED",
            "detail": f"Broker session dead ({last_err}). Click Go LIVE + Login.",
            "interactive_ok": False,
            "market_ok": False,
            "feed_ok": False,
            "last_tick_age_sec": age,
            "ping_ms": None,
        }

    if not interactive or not market:
        return {
            "state": "LOGIN_REQUIRED",
            "detail": (
                f"Broker network hiccup ({last_err}). Will retry — or click Go LIVE + Login."
                if transient and last_err
                else (
                    f"Not logged in to Jainam ({last_err}). Click Go LIVE + Login."
                    if last_err
                    else "Not logged in to Jainam. Click Go LIVE + Login."
                )
            ),
            "interactive_ok": False,
            "market_ok": False,
            "feed_ok": False,
            "last_tick_age_sec": age,
            "ping_ms": None,
        }

    if transient:
        return {
            "state": "DEGRADED",
            "detail": f"Broker network hiccup ({last_err}) — session kept, retrying",
            "interactive_ok": True,
            "market_ok": True,
            "feed_ok": bool(feed_running and age is not None and age <= 20),
            "last_tick_age_sec": age,
            "ping_ms": None,
        }

    if not feed_running:
        return {
            "state": "DEGRADED",
            "detail": "Logged in but live feed thread is stopped",
            "interactive_ok": True,
            "market_ok": True,
            "feed_ok": False,
            "last_tick_age_sec": age,
            "ping_ms": None,
        }

    if age is None or age > 20:
        return {
            "state": "DEGRADED",
            "detail": (
                f"Feed stale — last tick {age:.0f}s ago"
                if age is not None
                else "Feed has not received a tick yet"
            ),
            "interactive_ok": True,
            "market_ok": True,
            "feed_ok": False,
            "last_tick_age_sec": age,
            "ping_ms": None,
        }

    if last_err:
        return {
            "state": "DEGRADED",
            "detail": f"Feed warning: {last_err}",
            "interactive_ok": True,
            "market_ok": True,
            "feed_ok": True,
            "last_tick_age_sec": age,
            "ping_ms": None,
        }

    return {
        "state": "LIVE",
        "detail": f"Live — tick {age:.1f}s ago, watching {feed.get('watching', 0)}",
        "interactive_ok": True,
        "market_ok": True,
        "feed_ok": True,
        "last_tick_age_sec": age,
        "ping_ms": None,
    }


def broker_ping(*, auto_repair: bool = True) -> dict:
    """Active broker heartbeat: hit interactive + market APIs and refresh connection state."""
    import time

    settings = get_settings()
    started = time.perf_counter()
    result: dict = {
        "ok": False,
        "mode": settings.trading_mode,
        "ping_ms": None,
        "interactive": {"ok": False},
        "market": {"ok": False},
        "feed": live_market.status() if settings.is_live else {"running": True},
        "repaired": False,
    }

    if not settings.is_live:
        result["ok"] = True
        result["ping_ms"] = round((time.perf_counter() - started) * 1000, 1)
        result["connection"] = broker_status()["connection"]
        result["connection_state"] = "SIM"
        return result

    # Interactive ping — dealer order book is cheap and proves trading session
    try:
        book = jainam_client.get_order_book()
        result["interactive"] = {
            "ok": True,
            "orders": len(book) if isinstance(book, list) else 0,
        }
    except Exception as exc:
        err = str(exc)
        result["interactive"] = {"ok": False, "error": err}
        jainam_client.last_error = err
        # Only clear login flag on auth death — keep session across TLS hiccups
        if is_auth_session_error(err):
            jainam_client.interactive_logged_in = False

    # Market ping — one index quote
    try:
        from app.market.live_feed import INDEX_INSTRUMENTS

        seg, iid = INDEX_INSTRUMENTS.get("NIFTY", (1, 26000))
        q = jainam_client.get_quotes(
            [{"exchangeSegment": seg, "exchangeInstrumentID": iid}],
            xts_message_code=1501,
        )
        ltp = None
        rows = (q or {}).get("listQuotes") or []
        if rows:
            import json as _json

            row = rows[0]
            if isinstance(row, str):
                row = _json.loads(row)
            ltp = float(row.get("LastTradedPrice") or 0) or None
        if ltp:
            live_market.set_spot("NIFTY", ltp)
            live_market.last_error = None
        result["market"] = {"ok": True, "nifty_ltp": ltp}
        # Ensure feed is running after a good market ping
        if not live_market._running:
            live_market.activate()
            result["feed_restarted"] = True
    except Exception as exc:
        err = str(exc)
        result["market"] = {"ok": False, "error": err}
        jainam_client.last_error = err
        live_market.last_error = err
        if is_auth_session_error(err):
            jainam_client.market_logged_in = False

    # Auto-repair only on auth death — never re-login on handshake timeouts
    # (stacked logins invalidate the previous market token and cause e-session-0007).
    if auto_repair and (
        not result["interactive"]["ok"] or not result["market"]["ok"]
    ):
        err = str(
            result["interactive"].get("error")
            or result["market"].get("error")
            or ""
        )
        if is_auth_session_error(err):
            try:
                live_market.stop()
                jainam_client.login_all(force=True)
                activate_live_after_login()
                result["repaired"] = True
                repaired = broker_ping(auto_repair=False)
                try:
                    from app.brokers.desk_health import record_ping

                    record_ping(ok=bool(repaired.get("ok")), repaired=True, repair_ok=bool(repaired.get("ok")))
                except Exception:
                    pass
                return repaired
            except Exception as exc:
                result["repair_error"] = str(exc)
                try:
                    from app.brokers.desk_health import record_ping

                    record_ping(ok=False, repaired=True, repair_ok=False)
                except Exception:
                    pass
        elif is_transient_network_error(err):
            result["repair_skipped"] = "transient_network"

    result["ping_ms"] = round((time.perf_counter() - started) * 1000, 1)
    result["ok"] = bool(result["interactive"]["ok"] and result["market"]["ok"])
    status = broker_status()
    conn = status.get("connection") or {}
    if result["ok"] and conn.get("state") == "LIVE":
        conn = {**conn, "ping_ms": result["ping_ms"]}
    result["connection"] = conn
    result["connection_state"] = conn.get("state")
    result["live_feed"] = status.get("live_feed")
    result["jainam"] = status.get("jainam")
    result["desk"] = status.get("desk")
    result["armed"] = status.get("armed")
    result["frozen"] = status.get("frozen")
    result["risk_mode"] = status.get("risk_mode")
    try:
        from app.brokers.desk_health import record_ping

        if not result.get("repaired"):
            record_ping(ok=bool(result["ok"]), repaired=False)
    except Exception:
        pass
    return result
