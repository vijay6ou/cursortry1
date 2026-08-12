"""REST API routes for the options trading module."""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from app.runtime_access import broker, market_data
from app.core.enums import (
    Exchange,
    OptionType,
    OrderType,
    PredefinedStrategy,
    Product,
    TransactionType,
)
from app.core.settings import get_settings, reload_settings
from app.engine.portfolio_engine import engine
from app.engine.strategies import STRATEGY_DESCRIPTIONS, build_strategy_legs
from app.market.greeks import atm_strike, bs_greeks
from app.market.instruments import UNDERLYINGS, instrument_master
from app.models.schemas import (
    ApiResponse,
    Order,
    PartEntryExitRequest,
    PortfolioCloneRequest,
    PositionActionRequest,
    PortfolioConfig,
    QuickTradeRequest,
    StrategyTag,
    UserAccount,
)

router = APIRouter()


def _http_persist(exc: Exception) -> HTTPException:
    from app.core.persist_errors import PersistError

    if isinstance(exc, PersistError):
        return HTTPException(503, str(exc))
    return HTTPException(400, str(exc))


# --------------------------------------------------------------------------- broker / mode
@router.get("/broker/status")
def broker_status():
    from app.brokers.runtime import broker_status as status_fn

    return status_fn()


@router.get("/broker/ping")
def broker_ping(repair: bool = True):
    """Active heartbeat against Jainam interactive + market data."""
    from app.brokers.runtime import broker_ping as ping_fn

    return ping_fn(auto_repair=repair)


class ModeRequest(BaseModel):
    mode: str  # SIM | LIVE


def _persist_trading_mode(mode: str) -> None:
    """Write TRADING_MODE to env, durable state, and .env (best-effort)."""
    import os

    os.environ["TRADING_MODE"] = mode
    try:
        from app.storage.dashboard_store import save_state

        save_state("trading_mode", {"mode": mode})
    except Exception:
        pass
    try:
        from pathlib import Path

        env_path = Path(__file__).resolve().parents[2] / ".env"
        lines = []
        if env_path.exists():
            lines = env_path.read_text(encoding="utf-8").splitlines()
        lines = [l for l in lines if not l.startswith("TRADING_MODE=")]
        lines.append(f"TRADING_MODE={mode}")
        env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        pass


@router.post("/broker/mode")
def set_trading_mode(req: ModeRequest):
    mode = req.mode.upper().strip()
    if mode not in ("SIM", "LIVE"):
        raise HTTPException(400, "mode must be SIM or LIVE")
    if mode == "LIVE":
        from app.api import auth as auth_api

        if not auth_api.auth_required():
            raise HTTPException(
                400,
                "Set a 6-digit DASHBOARD_PIN before switching to LIVE",
            )
    _persist_trading_mode(mode)
    reload_settings()
    from app.brokers.runtime import runtime

    # Mode switch alone does not rotate tokens — UI "Go LIVE + Login" calls /login next.
    # Avoid double-login races that invalidate the session mid-feed.
    runtime.ensure_started(do_login=False)
    status = broker_status()
    try:
        from app.engine.activity import record_event

        record_event(
            level="ok",
            kind="mode",
            text=f"Trading mode → {mode}",
            details={"mode": mode, "broker": status},
        )
    except Exception:
        pass
    return {"ok": True, "trading_mode": mode, **status}


@router.post("/broker/login")
def broker_login():
    settings = get_settings()
    if not settings.is_live:
        raise HTTPException(400, "Switch to LIVE mode before broker login")
    if not settings.interactive_ready() or not settings.market_ready():
        raise HTTPException(
            400,
            "Set JAINAM_INTERACTIVE_* and JAINAM_MARKET_* keys in environment / .env",
        )
    from app.brokers.jainam_xts import JainamAPIError, jainam_client
    from app.brokers.runtime import activate_live_after_login, broker_status as status_fn
    from app.market.live_feed import live_market
    from app.market.live_instruments import live_instruments

    try:
        # Stop feed before rotating tokens
        try:
            live_market.stop()
        except Exception:
            pass
        # force=True — explicit user action may refresh tokens
        result = jainam_client.login_all(force=True)
        try:
            count = live_instruments.load(force=True)
            result["instruments_loaded"] = count
        except Exception as exc:
            result["instruments_loaded"] = 0
            result["instruments_error"] = str(exc)
        feed = activate_live_after_login()
        result["live_feed"] = feed
        return {"ok": True, "data": result, "status": status_fn()}
    except JainamAPIError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(503, f"Broker login failed: {exc}")


@router.post("/broker/logout")
def broker_logout():
    """Logout Jainam sessions and stop the live market feed (mode unchanged)."""
    from app.brokers.jainam_xts import jainam_client
    from app.market.live_feed import live_market

    try:
        live_market.stop()
    except Exception:
        pass
    jainam_client.logout()
    return {"ok": True, "status": jainam_client.status()}


@router.post("/broker/stop")
def broker_stop(force: bool = False):
    """Disarm LIVE: flatten (or park) risk, logout Jainam, switch to SIM.

    Soft stop (force=false) refuses if residual engine/broker risk remains.
    force=true parks open books as RecoveryRequired so SIM never manages LIVE legs.
    """
    from app.brokers.jainam_xts import jainam_client
    from app.brokers.runtime import runtime
    from app.market.live_feed import live_market

    settings = get_settings()
    disarm = {"ok": True, "skipped": "not_live"}
    if settings.is_live:
        disarm = engine.disarm_live(force=force)
        if not disarm.get("ok"):
            raise HTTPException(409, disarm.get("detail") or "Stop LIVE refused — residual risk")

    try:
        live_market.stop()
    except Exception:
        pass
    try:
        jainam_client.logout()
    except Exception as exc:
        logger = __import__("logging").getLogger("options.api")
        logger.warning("Jainam logout during stop: %s", exc)

    _persist_trading_mode("SIM")
    reload_settings()
    runtime.ensure_started(do_login=False)
    status = broker_status()
    try:
        from app.engine.activity import record_event

        record_event(
            level="ok",
            kind="mode",
            text="Stopped LIVE — flattened/parked, logged out Jainam, back to Simulator",
            details={"mode": "SIM", "disarm": disarm, "broker": status},
        )
    except Exception:
        pass
    return {
        "ok": True,
        "trading_mode": "SIM",
        "disarmed": True,
        "disarm": disarm,
        **status,
    }


@router.post("/system/shutdown")
def system_shutdown(force: bool = False):
    """Stop the API process after disarming LIVE risk (systemd may restart the unit)."""
    import os
    import signal
    import threading

    from app.brokers.jainam_xts import jainam_client
    from app.market.live_feed import live_market

    settings = get_settings()
    disarm = {"ok": True, "skipped": "not_live"}
    if settings.is_live:
        disarm = engine.disarm_live(force=force)
        if not disarm.get("ok"):
            raise HTTPException(
                409,
                disarm.get("detail")
                or "Halt refused — residual LIVE risk (flatten or force=true)",
            )

    try:
        live_market.stop()
    except Exception:
        pass
    try:
        jainam_client.logout()
    except Exception:
        pass

    def _halt() -> None:
        try:
            os.kill(os.getpid(), signal.SIGTERM)
        except Exception:
            os._exit(0)

    threading.Timer(0.35, _halt).start()
    return {
        "ok": True,
        "halting": True,
        "disarm": disarm,
        "note": "API process stopping; if systemd Restart= is set the service may come back",
    }


@router.get("/broker/balance")
def broker_balance():
    settings = get_settings()
    if not settings.is_live:
        return {"mode": "SIM", "balance": None}
    from app.brokers.jainam_xts import JainamAPIError, jainam_client

    try:
        return {"mode": "LIVE", "balance": jainam_client.get_balance()}
    except JainamAPIError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        # Network / TLS timeouts must not surface as opaque 500s in the UI
        raise HTTPException(503, f"Broker balance unavailable: {e}")


@router.get("/broker/day-pnl")
def broker_day_pnl():
    """LIVE day PnL: positions/DayWise when present, else matched fill PnL from order book."""
    settings = get_settings()
    if not settings.is_live:
        from app.brokers.simulator import broker as sim_broker

        positions = sim_broker.list_positions()
        net = round(sum(float(p.pnl or 0) for p in positions), 2)
        return {
            "mode": "SIM",
            "net_pnl": net,
            "unrealized_pnl": net,
            "realized_pnl": 0.0,
            "source": "simulator_positions",
            "position_count": len(positions),
        }
    from app.brokers.jainam_xts import jainam_broker, jainam_client

    if not jainam_client.interactive_logged_in:
        raise HTTPException(400, "Login to Jainam first")
    return {"mode": "LIVE", **jainam_broker.live_day_pnl()}


@router.get("/system/version")
def system_version():
    """Deploy identity + recent deploy history for the dashboard header."""
    from pathlib import Path
    import json as _json
    from datetime import datetime, timezone

    root = Path(__file__).resolve().parents[2]  # backend/
    app_root = root.parent  # options-trading/ or /opt/apex-fo
    commit = None
    commit_message = None
    commit_path = app_root / "DEPLOY_COMMIT.txt"
    if commit_path.exists():
        lines = [ln.strip() for ln in commit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if lines:
            first = lines[0]
            commit = first.split("=", 1)[-1].strip() if "commit=" in first else first.split()[0]
            if len(lines) > 1:
                commit_message = lines[1]
            elif " " in first and not first.startswith("commit="):
                commit_message = first
    history = []
    hist_path = app_root / "DEPLOY_HISTORY.jsonl"
    if hist_path.exists():
        try:
            for ln in hist_path.read_text(encoding="utf-8").splitlines()[-30:]:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    history.append(_json.loads(ln))
                except Exception:
                    history.append({"raw": ln})
        except Exception:
            pass
    history = list(reversed(history))
    latest = history[0] if history else None
    return {
        "ok": True,
        "commit": commit,
        "commit_message": commit_message,
        "deployed_at": (latest or {}).get("deployed_at"),
        "deployed_by": (latest or {}).get("deployed_by"),
        "server_time": datetime.now(timezone.utc).isoformat(),
        "trading_mode": get_settings().trading_mode,
        "history": history[:20],
    }


@router.post("/broker/refresh-master")
def refresh_master():
    from app.brokers.jainam_xts import JainamAPIError
    from app.market.live_instruments import live_instruments

    try:
        n = live_instruments.load(force=True)
        return {"ok": True, "count": n}
    except JainamAPIError as e:
        raise HTTPException(400, str(e))


# --------------------------------------------------------------------------- market
@router.get("/market/underlyings")
def list_underlyings(exchange: Optional[str] = None):
    items = []
    for sym, meta in UNDERLYINGS.items():
        if exchange and meta["exchange"].value != exchange:
            continue
        items.append(
            {
                "symbol": sym,
                "exchange": meta["exchange"].value,
                "lot_size": meta["lot_size"],
                "strike_step": meta["strike_step"],
                "spot": market_data.get_spot(sym),
                "future": market_data.get_future(sym),
                "day_open": market_data.day_open(sym),
                "prev_close": market_data.prev_close(sym),
                "index": meta.get("index", False),
            }
        )
    return items


@router.get("/market/expiries/{symbol}")
def get_expiries(symbol: str):
    if symbol not in UNDERLYINGS:
        raise HTTPException(404, "Unknown symbol")
    settings = get_settings()
    if settings.is_live:
        from app.market.live_instruments import live_instruments

        if not live_instruments.loaded:
            try:
                live_instruments.load()
            except Exception:
                pass
        exps = live_instruments.expiries(symbol)
        if exps:
            return [e.isoformat() for e in exps]
    return [e.isoformat() for e in instrument_master.expiries(symbol)]


@router.get("/market/strikes/{symbol}")
def get_strikes(symbol: str, depth: int = 20, strike_step: Optional[float] = None):
    if symbol not in UNDERLYINGS:
        raise HTTPException(404, "Unknown symbol")
    spot = market_data.get_spot(symbol)
    settings = get_settings()
    if settings.is_live:
        from app.market.live_instruments import live_instruments

        exps = live_instruments.expiries(symbol)
        if exps:
            return {
                "spot": spot,
                "strikes": live_instruments.strikes(symbol, exps[0], spot, depth),
            }
    return {
        "spot": spot,
        "strikes": instrument_master.strikes_around(symbol, spot, depth, strike_step),
    }


def _enrich_chain_row(
    *,
    row: dict,
    spot: float,
    expiry: date,
) -> dict:
    """Attach Black–Scholes greeks from LTP (works for SIM + LIVE)."""
    premium = float(row.get("ltp") or 0)
    is_call = str(row.get("type") or "").upper() == "CE"
    strike = float(row.get("strike") or 0)
    try:
        g = bs_greeks(spot, strike, expiry, max(premium, 0.05), is_call)
        row["delta"] = round(g.delta, 4)
        row["gamma"] = round(g.gamma, 6)
        row["theta"] = round(g.theta, 4)
        row["vega"] = round(g.vega, 4)
        row["iv"] = round(g.iv * 100, 2)  # percent
    except Exception:
        row.setdefault("delta", 0)
        row.setdefault("gamma", 0)
        row.setdefault("theta", 0)
        row.setdefault("vega", 0)
        row.setdefault("iv", 0)
    return row


@router.get("/market/chain/{symbol}")
def option_chain(symbol: str, expiry: Optional[str] = None):
    if symbol not in UNDERLYINGS:
        raise HTTPException(404, "Unknown symbol")
    settings = get_settings()
    meta = UNDERLYINGS[symbol]
    step = float(meta.get("strike_step") or 50)
    lot_size = int(meta.get("lot_size") or 1)
    snap = market_data.snapshot(symbol)
    if settings.is_live:
        from app.brokers.jainam_xts import SEGMENT_CODE
        from app.market.live_feed import live_market
        from app.market.live_instruments import live_instruments

        if not live_instruments.loaded:
            try:
                live_instruments.load()
            except Exception:
                pass
        exps = live_instruments.expiries(symbol)
        if not exps:
            raise HTTPException(400, "No live expiries — refresh instrument master after login")
        exp = date.fromisoformat(expiry) if expiry else exps[0]
        spot = float(live_market.get_spot(symbol) or snap.spot or 0)
        strikes = live_instruments.strikes(symbol, exp, spot, depth=15)
        watch = []
        meta_rows = []
        for strike in strikes:
            for opt in ("CE", "PE"):
                key = live_instruments._key(symbol, exp, strike, opt)
                inst = live_instruments.by_key.get(key)
                if not inst:
                    continue
                seg = SEGMENT_CODE.get(inst.exchange_segment, 2)
                watch.append(
                    {
                        "exchangeSegment": seg,
                        "exchangeInstrumentID": inst.exchange_instrument_id,
                        "tradingSymbol": inst.trading_symbol,
                    }
                )
                meta_rows.append((inst, strike, opt))
        if watch:
            live_market.watch_instruments(watch)
            # Do NOT call _poll_once() here — the live feed thread already
            # polls ~700ms. Sync poll on every chain GET blocked the UI 2–5s.
        rows = []
        for inst, strike, opt in meta_rows:
            q = (
                live_market.quote_by_id(inst.exchange_instrument_id)
                or live_market.quote(inst.trading_symbol)
            )
            row = {
                "trading_symbol": inst.trading_symbol,
                "strike": strike,
                "type": opt,
                "ltp": q.ltp if q else 0,
                "bid": q.bid if q else 0,
                "ask": q.ask if q else 0,
                "oi": q.oi if q else 0,
                "volume": q.volume if q else 0,
                "exchange_instrument_id": inst.exchange_instrument_id,
                "lot_size": getattr(inst, "lot_size", None) or lot_size,
            }
            rows.append(_enrich_chain_row(row=row, spot=spot, expiry=exp))
        rows.sort(key=lambda r: (r["strike"], r["type"]))
        atm = atm_strike(spot, step)
        return {
            "symbol": symbol,
            "expiry": exp.isoformat(),
            "spot": spot,
            "future": live_market.get_future(symbol),
            "atm": atm,
            "strike_step": step,
            "lot_size": lot_size,
            "chain": rows,
        }

    exp = date.fromisoformat(expiry) if expiry else instrument_master.expiries(symbol)[0]
    spot = float(snap.spot or 0)
    rows = []
    for tsym, q in snap.quotes.items():
        inst = instrument_master.get(tsym)
        if not inst or inst.expiry != exp or inst.instrument_type not in ("CE", "PE"):
            continue
        iid = None
        try:
            iid = int(inst.token) if str(inst.token).isdigit() else None
        except Exception:
            iid = None
        row = {
            "trading_symbol": tsym,
            "strike": inst.strike,
            "type": inst.instrument_type,
            "ltp": q.ltp,
            "bid": q.bid,
            "ask": q.ask,
            "oi": q.oi,
            "volume": q.volume,
            "exchange_instrument_id": iid,
            "lot_size": inst.lot_size or lot_size,
        }
        rows.append(_enrich_chain_row(row=row, spot=spot, expiry=exp))
    rows.sort(key=lambda r: (r["strike"], r["type"]))
    atm = atm_strike(spot, step)
    return {
        "symbol": symbol,
        "expiry": exp.isoformat(),
        "spot": spot,
        "future": snap.future,
        "atm": atm,
        "strike_step": step,
        "lot_size": lot_size,
        "chain": rows,
    }


@router.get("/market/snapshot/{symbol}")
def snapshot(symbol: str):
    if symbol not in UNDERLYINGS:
        raise HTTPException(404, "Unknown symbol")
    snap = market_data.snapshot(symbol)
    return snap.model_dump(mode="json")


class BumpRequest(BaseModel):
    symbol: str
    points: float


@router.post("/market/bump")
def bump_market(req: BumpRequest):
    if req.symbol not in UNDERLYINGS:
        raise HTTPException(404, "Unknown symbol")
    market_data.bump(req.symbol, req.points)
    return {"ok": True, "spot": market_data.get_spot(req.symbol)}


class SimControl(BaseModel):
    speed: Optional[float] = None
    paused: Optional[bool] = None


@router.post("/market/sim")
def sim_control(req: SimControl):
    # This endpoint is deliberately simulator-only. Using the runtime proxy here
    # previously let the "Pause SIM feed" control freeze LIVE market data.
    from app.market.feed import market_data as simulator_market

    if req.speed is not None:
        simulator_market.speed = max(0.1, min(req.speed, 20))
    if req.paused is not None:
        simulator_market.paused = req.paused
    state = {"speed": simulator_market.speed, "paused": simulator_market.paused}
    try:
        from app.storage.dashboard_store import save_state

        save_state("simulator_feed", state)
    except Exception:
        pass
    return state


# --------------------------------------------------------------------------- strategies
@router.get("/strategies/templates")
def strategy_templates():
    return [
        {
            "name": s.value,
            "description": STRATEGY_DESCRIPTIONS.get(s.value, ""),
            "legs": [l.model_dump(mode="json") for l in build_strategy_legs(s)],
        }
        for s in PredefinedStrategy
    ]


@router.get("/strategies/tags")
def list_strategy_tags():
    return [s.model_dump(mode="json") for s in engine.strategies.values()]


@router.post("/strategies/tags")
def upsert_strategy_tag(tag: StrategyTag):
    engine.strategies[tag.name] = tag
    engine.persist_tags()
    return tag


@router.delete("/strategies/tags/{tag}")
def delete_strategy_tag(tag: str):
    if tag in ("DEFAULT",):
        raise HTTPException(400, "Cannot delete the DEFAULT tag")
    in_use = [
        p.config.name for p in engine.list_portfolios() if p.config.strategy_tag == tag
    ]
    if in_use:
        raise HTTPException(400, f"Tag in use by: {', '.join(in_use[:5])}")
    if tag not in engine.strategies:
        raise HTTPException(404, "Tag not found")
    del engine.strategies[tag]
    engine.persist_tags()
    return ApiResponse(message=f"Deleted tag {tag}")


@router.post("/strategies/{tag}/squareoff")
def strategy_sqoff(tag: str):
    settings = get_settings()
    if settings.is_live:
        _require_interactive_emergency()
    done = engine.strategy_square_off(tag)
    return ApiResponse(message=f"Squared off {len(done)} portfolios", data=done)


@router.post("/strategies/{tag}/apply-defaults")
def apply_strategy_defaults(tag: str):
    """Push strategy-group defaults onto all inactive portfolios under this tag."""
    try:
        updated = engine.apply_tag_defaults_to_group(tag)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ApiResponse(
        message=f"Applied group defaults to {len(updated)} portfolios",
        data=updated,
    )


# --------------------------------------------------------------------------- users
@router.get("/users")
def list_users():
    return [u.model_dump(mode="json") for u in engine.users.values()]


@router.post("/users")
def upsert_user(user: UserAccount):
    engine.users[user.id] = user
    engine.persist_users()
    return user


@router.post("/users/{user_id}/squareoff")
def user_sqoff(user_id: str):
    settings = get_settings()
    if settings.is_live:
        # User SqOff is a SIM-book emergency flatten — refuse in LIVE to avoid false safety
        raise HTTPException(
            400,
            "User SqOff targets the SIMULATOR book only — use portfolio/strategy SqOff or Stop LIVE in LIVE mode",
        )
    done = engine.user_square_off(user_id)
    return ApiResponse(message=f"User sqoff {len(done)} portfolios", data=done)


# --------------------------------------------------------------------------- portfolios
@router.get("/portfolios")
def list_portfolios():
    return [p.model_dump(mode="json") for p in engine.list_portfolios()]


@router.get("/portfolios/_meta/storage")
def portfolio_storage_info():
    from app.storage.portfolio_store import data_dir, portfolios_path
    from app.storage.dashboard_store import storage_status

    path = portfolios_path()
    return {
        "data_dir": str(data_dir()),
        "portfolios_file": str(path),
        "exists": path.exists(),
        "count": len(engine.list_portfolios()),
        "dashboard_memory": storage_status(),
    }


@router.get("/portfolios/{pid}")
def get_portfolio(pid: str):
    rt = engine.get_portfolio(pid)
    if not rt:
        raise HTTPException(404, "Portfolio not found")
    return rt.model_dump(mode="json")


@router.post("/portfolios")
def create_portfolio(config: PortfolioConfig):
    # auto-set exchange from symbol
    meta = UNDERLYINGS.get(config.symbol)
    if meta:
        config.exchange = meta["exchange"]
    # Builder always sends explicit legs + On Target / On SL — preserve them.
    # Tag defaults only fill empty predefined templates (no legs yet).
    rt = engine.create_portfolio(config, apply_defaults=not bool(config.legs))
    return rt.model_dump(mode="json")


@router.post("/portfolios/{pid}/clone")
def clone_portfolio(pid: str, body: PortfolioCloneRequest | None = None):
    """Clone a portfolio, optionally retargeting symbol/index and applying group defaults."""
    req = body or PortfolioCloneRequest()
    try:
        rt = engine.clone_portfolio(
            pid,
            symbol=req.symbol,
            name=req.name,
            strategy_tag=req.strategy_tag,
            apply_group_defaults=req.apply_group_defaults,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return rt.model_dump(mode="json")


@router.put("/portfolios/{pid}")
def update_portfolio(pid: str, config: PortfolioConfig):
    config.id = pid
    try:
        rt = engine.update_portfolio(config)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return rt.model_dump(mode="json")


@router.delete("/portfolios/{pid}")
def delete_portfolio(pid: str):
    try:
        ok = engine.delete_portfolio(pid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not ok:
        raise HTTPException(404, "Not found")
    return ApiResponse(message="Deleted")


@router.post("/portfolios/{pid}/enable")
def enable_portfolio(pid: str):
    try:
        return engine.enable(pid).model_dump(mode="json")
    except KeyError:
        raise HTTPException(404, "Not found")
    except Exception as e:
        raise HTTPException(400, str(e))


@router.post("/portfolios/{pid}/disable")
def disable_portfolio(pid: str):
    try:
        return engine.disable(pid).model_dump(mode="json")
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e))


def _require_live_ready() -> None:
    """Gate LIVE order paths on Jainam login + healthy market feed."""
    settings = get_settings()
    if not settings.is_live:
        return
    from app.brokers.jainam_xts import jainam_client

    if not jainam_client.interactive_logged_in:
        raise HTTPException(400, "Login to Jainam before LIVE execution")
    from app.brokers.runtime import broker_status as live_status

    status = live_status()
    state = (status.get("connection") or {}).get("state")
    if state != "LIVE":
        detail = (status.get("connection") or {}).get("detail") or state or "unknown"
        raise HTTPException(409, f"LIVE execution blocked: market feed is {detail}")


def _require_interactive_emergency() -> None:
    """Emergency SqOff / cancel: allow when interactive session is up even if feed degraded."""
    settings = get_settings()
    if not settings.is_live:
        return
    from app.brokers.jainam_xts import jainam_client

    if not jainam_client.interactive_logged_in:
        raise HTTPException(400, "Login to Jainam before LIVE emergency exit")


@router.get("/broker/desk")
def broker_desk():
    """Operator desk health: ARMED/FROZEN, keepalive, repair, snapshot age."""
    from app.brokers.runtime import broker_status as status_fn

    status = status_fn()
    kill = engine.loss_kill_status()
    return {
        "ok": True,
        **(status.get("desk") or {}),
        "connection": status.get("connection"),
        "connection_state": status.get("connection_state"),
        "trading_mode": status.get("trading_mode"),
        "persist_frozen": bool(getattr(engine, "_persist_frozen", False)),
        "persist_error": getattr(engine, "_persist_error", None),
        "loss_kill": kill,
        "sl_mode": status.get("sl_mode")
        or ("engine_only" if get_settings().is_live else "sim_broker_stub"),
    }


@router.post("/broker/account-flat")
def broker_account_flat():
    """Emergency: flatten all engine books + all Jainam NetWise residuals (LIVE)."""
    _require_interactive_emergency()
    result = engine.account_flat_emergency("Operator account-flat")
    if not result.get("ok"):
        errs = result.get("errors") or []
        detail = (
            f"Account flat incomplete: {'; '.join(str(e) for e in errs[:5])}"
            if errs
            else "Account flat incomplete"
        )
        raise HTTPException(409, detail)
    return {"ok": True, **result}


@router.post("/broker/loss-kill/clear")
def broker_clear_loss_kill():
    """Operator acknowledge — allow new risk after max-loss kill switch."""
    return engine.clear_loss_kill()


@router.post("/portfolios/{pid}/execute")
def execute_portfolio(pid: str):
    settings = get_settings()
    if settings.is_live:
        _require_live_ready()
    try:
        return engine.execute(pid, manual=True).model_dump(mode="json")
    except KeyError:
        raise HTTPException(404, "Not found")
    except Exception as e:
        from app.core.persist_errors import PersistError

        if isinstance(e, PersistError):
            raise HTTPException(503, str(e))
        raise HTTPException(400, str(e))


@router.post("/portfolios/{pid}/execute-live")
def execute_portfolio_live(pid: str):
    return execute_portfolio(pid)


@router.post("/portfolios/{pid}/squareoff")
def squareoff_portfolio(pid: str):
    settings = get_settings()
    if settings.is_live:
        # Emergency exit allowed when interactive is up even if market feed is degraded
        _require_interactive_emergency()
    try:
        return engine.square_off(pid).model_dump(mode="json")
    except KeyError:
        raise HTTPException(404, "Not found")


@router.post("/portfolios/{pid}/complete")
def complete_portfolio(pid: str):
    try:
        return engine.mark_completed(pid).model_dump(mode="json")
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/portfolios/{pid}/resume-recovery")
def resume_recovery(pid: str):
    """Operator resumes auto-monitoring after RecoveryRequired review."""
    settings = get_settings()
    if settings.is_live:
        _require_live_ready()
    try:
        return engine.resume_after_recovery(pid).model_dump(mode="json")
    except KeyError:
        raise HTTPException(404, "Not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/broker/reconcile")
def broker_reconcile():
    """Re-run LIVE engine↔Jainam NetWise reconcile and park mismatches."""
    settings = get_settings()
    if not settings.is_live:
        return {"ok": True, "skipped": "not_live"}
    _require_live_ready()
    return engine.reconcile_live_books()


@router.post("/portfolios/{pid}/reset")
def reset_portfolio(pid: str):
    try:
        return engine.reset_portfolio(pid).model_dump(mode="json")
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e))


class ApplyStrategyRequest(BaseModel):
    strategy: str


@router.post("/portfolios/{pid}/apply-strategy")
def apply_strategy(pid: str, req: ApplyStrategyRequest):
    try:
        return engine.apply_predefined(pid, req.strategy).model_dump(mode="json")
    except Exception as e:
        raise HTTPException(400, str(e))


@router.post("/portfolios/part")
def part_entry_exit(req: PartEntryExitRequest):
    settings = get_settings()
    if settings.is_live:
        _require_live_ready()
    try:
        return engine.part_entry_exit(
            req.portfolio_id, req.leg_id, req.value, req.action
        ).model_dump(mode="json")
    except Exception as e:
        raise HTTPException(400, str(e))


@router.post("/portfolios/{pid}/reexecute")
def reexecute_portfolio(pid: str):
    settings = get_settings()
    if settings.is_live:
        _require_live_ready()
    try:
        return engine.reexecute(pid).model_dump(mode="json")
    except KeyError:
        raise HTTPException(404, "Not found")
    except Exception as e:
        raise HTTPException(400, str(e))


@router.post("/portfolios/{pid}/sync-qty")
def sync_adjusted_qty(pid: str):
    """Save Adjust — commit part-entered/exited quantities into the leg configs
    so value, Greeks and monetary Target/SL evaluate on the adjusted book."""
    try:
        return engine.sync_adjusted_qty(pid).model_dump(mode="json")
    except KeyError:
        raise HTTPException(404, "Not found")
    except Exception as e:
        raise HTTPException(400, str(e))


@router.get("/pnl/today")
def pnl_today():
    """Server-recorded Net PnL / MTM ticks for today's IST session (survives refresh)."""
    from app.engine.market_clock import now_ist
    from app.storage.portfolio_store import load_pnl_ticks

    day = now_ist().strftime("%Y-%m-%d")
    return {"date": day, "samples": load_pnl_ticks(day)}


# --------------------------------------------------------------------------- durable dashboard memory
@router.get("/dashboard/workspace")
def dashboard_workspace():
    """Cross-refresh/device builder and navigation state."""
    from app.storage.dashboard_store import load_state

    return load_state("dashboard_workspace", {}) or {}


@router.put("/dashboard/workspace")
def save_dashboard_workspace(body: dict):
    """Persist non-secret UI state; trading truth remains server-owned."""
    from app.storage.dashboard_store import save_state

    if len(str(body)) > 1_000_000:
        raise HTTPException(413, "Dashboard workspace is too large")
    save_state("dashboard_workspace", body)
    return {"ok": True}


@router.get("/dashboard/history")
def dashboard_history(
    day: Optional[str] = None,
    minute: Optional[str] = None,
    limit: int = 1440,
    details: bool = True,
):
    """Every-minute portfolios, component legs, orders, positions and PnL."""
    from app.engine.market_clock import now_ist
    from app.storage.dashboard_store import load_minute_snapshots

    selected_day = day or now_ist().strftime("%Y-%m-%d")
    try:
        date.fromisoformat(selected_day)
    except ValueError:
        raise HTTPException(400, "day must be YYYY-MM-DD")
    if minute:
        try:
            hour, minute_part = (int(x) for x in minute.split(":", 1))
            if not (0 <= hour <= 23 and 0 <= minute_part <= 59):
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(400, "minute must be HH:MM")
    return {
        "date": selected_day,
        "snapshots": load_minute_snapshots(
            selected_day,
            limit=limit,
            include_payload=details,
            minute=minute,
        ),
    }


@router.get("/dashboard/recovery")
def dashboard_recovery():
    """Persistence integrity and deployment-volume readiness."""
    from app.storage.dashboard_store import storage_status

    return storage_status()


class ActivityEntry(BaseModel):
    id: Optional[str] = None
    ts: Optional[str] = None
    ts_ms: Optional[int] = None
    level: str = "info"
    kind: str = "event"
    text: str = ""
    details: dict = {}


class ActivityBatch(BaseModel):
    entries: list[ActivityEntry] = []


@router.get("/activity/today")
def activity_today(limit: int = 5000):
    """Server-recorded activity log for today's IST session (complete event history)."""
    from app.engine.market_clock import now_ist
    from app.storage.activity_store import load_activity

    day = now_ist().strftime("%Y-%m-%d")
    lim = max(1, min(int(limit or 5000), 20000))
    return {"date": day, "entries": load_activity(day, limit=lim)}


@router.post("/activity")
def post_activity(entry: ActivityEntry):
    """Append one client-side activity event (punches, adjusts, mode, etc.)."""
    from app.engine.activity import record_event

    saved = record_event(
        level=entry.level,
        kind=entry.kind,
        text=entry.text,
        details=entry.details or {},
        entry_id=entry.id,
        ts=entry.ts,
        ts_ms=entry.ts_ms,
    )
    return {"ok": True, "entry": saved}


@router.post("/activity/batch")
def post_activity_batch(body: ActivityBatch):
    """Append many client activity events (hydrate / catch-up)."""
    from app.engine.market_clock import now_ist
    from app.storage.activity_store import append_activity_many

    day = now_ist().strftime("%Y-%m-%d")
    raw = [
        {
            "id": e.id,
            "ts": e.ts,
            "ts_ms": e.ts_ms,
            "level": e.level,
            "kind": e.kind,
            "text": e.text,
            "details": e.details or {},
            "source": "client",
        }
        for e in (body.entries or [])
    ]
    saved = append_activity_many(day, raw)
    return {"ok": True, "count": len(saved), "date": day}


@router.delete("/activity/today")
def clear_activity_today():
    """Clear today's activity file (Activity tab Clear)."""
    from app.engine.market_clock import now_ist
    from app.storage.activity_store import clear_activity

    day = now_ist().strftime("%Y-%m-%d")
    n = clear_activity(day)
    return {"ok": True, "cleared": n, "date": day}


class AddLegBody(BaseModel):
    leg: dict
    enter: bool = True


@router.post("/portfolios/{pid}/legs")
def add_portfolio_leg(pid: str, body: AddLegBody):
    settings = get_settings()
    if settings.is_live:
        _require_live_ready()
    try:
        from app.models.schemas import LegConfig

        leg = LegConfig.model_validate(body.leg)
        return engine.add_leg_running(pid, leg, enter=body.enter).model_dump(mode="json")
    except KeyError:
        raise HTTPException(404, "Not found")
    except Exception as e:
        raise HTTPException(400, str(e))


@router.delete("/portfolios/{pid}/legs/{leg_id}")
def delete_portfolio_leg(pid: str, leg_id: int, exit_first: bool = True):
    settings = get_settings()
    if settings.is_live:
        _require_live_ready()
    try:
        return engine.delete_leg_running(pid, leg_id, exit_first=exit_first).model_dump(
            mode="json"
        )
    except KeyError:
        raise HTTPException(404, "Not found")
    except Exception as e:
        raise HTTPException(400, str(e))


# --------------------------------------------------------------------------- orders / positions
@router.get("/orders")
def list_orders(portfolio_id: Optional[str] = None):
    return [o.model_dump(mode="json") for o in broker.list_orders(portfolio_id)]


@router.post("/orders/quick")
def quick_trade(req: QuickTradeRequest):
    """Place one or many option legs from the Option Chain."""
    settings = get_settings()
    if not req.legs:
        raise HTTPException(400, "No legs to place")
    if req.symbol not in UNDERLYINGS:
        raise HTTPException(404, "Unknown symbol")
    mult = max(1, int(req.lot_multiplier or 1))
    meta = UNDERLYINGS[req.symbol]
    from app.market.qty_rules import resolve_lot_and_freeze

    lot_size, _freeze = resolve_lot_and_freeze(req.symbol)
    # Prefer first leg's live contract lot when provided
    if req.legs:
        first = req.legs[0]
        lot_size, _freeze = resolve_lot_and_freeze(
            req.symbol,
            trading_symbol=getattr(first, "trading_symbol", None),
            exchange_instrument_id=getattr(first, "exchange_instrument_id", None),
        )
    exchange = meta["exchange"]
    product = Product.NRML if str(req.product).upper() != "MIS" else Product.MIS

    # LIVE path
    if settings.is_live:
        from app.brokers.jainam_xts import JainamAPIError, jainam_broker, jainam_client

        _require_live_ready()

        results = []
        for i, leg in enumerate(req.legs):
            side = str(leg.transaction or "").upper()
            if side not in ("BUY", "SELL"):
                raise HTTPException(400, f"Invalid transaction on leg {i}: {leg.transaction}")
            opt = str(leg.option_type or "").upper()
            if opt not in ("CE", "PE"):
                raise HTTPException(400, f"Invalid option_type on leg {i}")
            leg_lot, _ = resolve_lot_and_freeze(
                req.symbol,
                trading_symbol=leg.trading_symbol,
                exchange_instrument_id=getattr(leg, "exchange_instrument_id", None),
            )
            lots = max(1, int(leg.lots or 1)) * mult
            qty = lots * leg_lot
            tsym = leg.trading_symbol
            order = Order(
                portfolio_id="CHAIN",
                portfolio_name=f"Chain {req.symbol}",
                leg_id=i + 1,
                exchange=exchange,
                trading_symbol=tsym,
                transaction=TransactionType.BUY if side == "BUY" else TransactionType.SELL,
                option_type=OptionType.CE if opt == "CE" else OptionType.PE,
                product=product,
                order_type=OrderType.MARKET,
                qty=qty,
                strategy_tag="CHAIN",
            )
            iid = leg.exchange_instrument_id
            if iid:
                jainam_broker.register_instrument(tsym, int(iid))
            placed = jainam_broker.place_order(order, wait_fill=False)
            try:
                engine.watch_orphan_order(placed)
            except Exception:
                pass
            results.append(placed.model_dump(mode="json"))

        ok = all(str(r.get("status") or "").upper() != "REJECTED" for r in results)
        return {
            "ok": ok,
            "count": len(results),
            "lot_multiplier": mult,
            "lot_size": lot_size,
            "orders": results,
        }

    # SIM path
    results = []
    for i, leg in enumerate(req.legs):
        side = str(leg.transaction or "").upper()
        if side not in ("BUY", "SELL"):
            raise HTTPException(400, f"Invalid transaction on leg {i}: {leg.transaction}")
        opt = str(leg.option_type or "").upper()
        if opt not in ("CE", "PE"):
            raise HTTPException(400, f"Invalid option_type on leg {i}")
        leg_lot, _ = resolve_lot_and_freeze(
            req.symbol,
            trading_symbol=leg.trading_symbol,
            exchange_instrument_id=getattr(leg, "exchange_instrument_id", None),
        )
        lots = max(1, int(leg.lots or 1)) * mult
        qty = lots * leg_lot
        tsym = leg.trading_symbol
        order = Order(
            portfolio_id="CHAIN",
            portfolio_name=f"Chain {req.symbol}",
            leg_id=i + 1,
            exchange=exchange,
            trading_symbol=tsym,
            transaction=TransactionType.BUY if side == "BUY" else TransactionType.SELL,
            option_type=OptionType.CE if opt == "CE" else OptionType.PE,
            product=product,
            order_type=OrderType.MARKET,
            qty=qty,
            strategy_tag="CHAIN",
        )
        placed = broker.place_order(order)
        results.append(placed.model_dump(mode="json"))

    ok = all(str(r.get("status") or "").upper() != "REJECTED" for r in results)
    return {
        "ok": ok,
        "count": len(results),
        "lot_multiplier": mult,
        "lot_size": lot_size,
        "orders": results,
    }


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str):
    """Cancel a pending/open broker order from the Orders tab."""
    settings = get_settings()
    if settings.is_live:
        _require_live_ready()
    o = broker.cancel_order(order_id)
    if not o:
        raise HTTPException(404, "Order not found")
    return o.model_dump(mode="json")


@router.post("/orders/{order_id}/market")
def order_to_market(order_id: str):
    settings = get_settings()
    if settings.is_live:
        _require_live_ready()
    o = broker.modify_to_market(order_id)
    if not o:
        raise HTTPException(404, "Order not found")
    return o.model_dump(mode="json")


@router.get("/positions")
def list_positions(portfolio_id: Optional[str] = None):
    settings = get_settings()
    if settings.is_live:
        from app.brokers.jainam_xts import jainam_broker

        # Always fresh for UI Net PnL (adjust path still uses short cache)
        jainam_broker.invalidate_positions_cache()
        return [
            p.model_dump(mode="json")
            for p in jainam_broker.list_positions(portfolio_id, use_cache=False)
        ]
    return [p.model_dump(mode="json") for p in broker.list_positions(portfolio_id)]


@router.post("/positions/action")
def position_action(req: PositionActionRequest):
    """Part exit/entry, square-off, or roll a position (LIVE or SIM portfolio leg)."""
    settings = get_settings()
    action = (req.action or "").strip().lower()
    if action not in ("buy", "sell", "part_exit", "part_entry", "squareoff", "roll"):
        raise HTTPException(400, "action must be buy|sell|part_exit|part_entry|squareoff|roll")

    steps = max(1, min(5, int(req.steps or 1)))

    # Roll dry-run preview (LIVE or when broker available)
    if action == "roll" and req.dry_run:
        from app.brokers.jainam_xts import JainamAPIError, jainam_broker

        try:
            return jainam_broker.roll_live_position(
                trading_symbol=req.trading_symbol,
                exchange_instrument_id=req.exchange_instrument_id,
                value=req.value or "100%",
                option_type=req.option_type,
                strike=req.strike,
                expiry=req.expiry,
                roll_mode=req.roll_mode or "closer_atm",
                steps=steps,
                dry_run=True,
            )
        except JainamAPIError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            raise HTTPException(400, str(e))

    # SIM path — engine portfolio legs when the portfolio exists
    if not settings.is_live and req.portfolio_id and req.portfolio_id not in ("LIVE", "CHAIN"):
        if req.portfolio_id in getattr(engine, "portfolios", {}):
            try:
                if action == "squareoff":
                    if req.leg_id is not None:
                        return engine.part_entry_exit(
                            req.portfolio_id, req.leg_id, "100%", "exit"
                        ).model_dump(mode="json")
                    return engine.square_off(req.portfolio_id, "Position SqOff").model_dump(
                        mode="json"
                    )
                if action in ("part_exit", "part_entry"):
                    return engine.part_entry_exit(
                        req.portfolio_id,
                        req.leg_id,
                        req.value,
                        "exit" if action == "part_exit" else "entry",
                    ).model_dump(mode="json")
                if action in ("buy", "sell"):
                    return broker.adjust_position(
                        trading_symbol=req.trading_symbol,
                        action=action,
                        value=req.value or "100%",
                        portfolio_id=req.portfolio_id,
                    )
                raise HTTPException(400, "Roll is only supported in LIVE mode currently")
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(400, str(e))

    # SIM broker positions (CHAIN quick-trades, orphaned legs, missing portfolio)
    if not settings.is_live:
        if action == "roll":
            raise HTTPException(400, "Roll is only supported in LIVE mode currently")
        try:
            return broker.adjust_position(
                trading_symbol=req.trading_symbol,
                action=action,
                value=req.value or ("100%" if action == "squareoff" else "1"),
                portfolio_id=req.portfolio_id,
            )
        except Exception as e:
            raise HTTPException(400, str(e))

    # LIVE path
    if settings.is_live:
        from app.brokers.jainam_xts import JainamAPIError, jainam_broker

        _require_live_ready()
        try:
            if action == "roll":
                return jainam_broker.roll_live_position(
                    trading_symbol=req.trading_symbol,
                    exchange_instrument_id=req.exchange_instrument_id,
                    value=req.value or "100%",
                    option_type=req.option_type,
                    strike=req.strike,
                    expiry=req.expiry,
                    roll_mode=req.roll_mode or "closer_atm",
                    steps=steps,
                    dry_run=False,
                )
            return jainam_broker.adjust_live_position(
                trading_symbol=req.trading_symbol,
                action=action,
                value=req.value or ("100%" if action == "squareoff" else "1"),
                exchange=req.exchange or "NSEFO",
                exchange_instrument_id=req.exchange_instrument_id,
                transaction=req.transaction or "BUY",
                product=req.product or "NRML",
            )
        except JainamAPIError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            raise HTTPException(400, str(e))

    raise HTTPException(400, "Provide portfolio_id for simulator position actions")


# --------------------------------------------------------------------------- enums helper for UI
@router.get("/meta/enums")
def meta_enums():
    from app.core import enums as e

    def vals(enum_cls):
        return [x.value for x in enum_cls]

    return {
        "exchanges": vals(e.Exchange),
        "option_types": vals(e.OptionType),
        "transactions": vals(e.TransactionType),
        "products": vals(e.Product),
        "strike_selection": vals(e.StrikeSelection),
        "price_types": vals(e.PriceType),
        "underlying_types": vals(e.UnderlyingType),
        "target_sl_types": vals(e.TargetSLType),
        "on_actions": vals(e.OnAction),
        "execution_modes": vals(e.PortfolioExecutionMode),
        "order_types": vals(e.OrderType),
        "legs_execution": vals(e.LegsExecution),
        "on_leg_fail": vals(e.OnLegFail),
        "order_slicing": vals(e.OrderSlicing),
        "on_target_action_on": vals(e.OnTargetActionOn),
        "on_sl_action_on": vals(e.OnSLActionOn),
        "predefined_strategies": vals(e.PredefinedStrategy),
        "relative_strikes": vals(e.RelativeStrike),
        "monitoring_types": vals(e.MonitoringType),
        "greek_value_types": vals(e.GreekValueType),
        "greek_sides": vals(e.GreekSide),
        "hedge_unsatisfied": ["StopPortfolio", "ContinueWithoutHedge"],
        "tgt_pct_presets": ["25%", "30%", "50%", "65%", "75%", "80%", "100%"],
        "sl_pct_presets": ["50%", "60%", "75%", "100%", "125%", "150%", "200%"],
        "wt_presets": ["", "-0.5%", "-1%", "-1.5%", "-2%", "1", "2", "5"],
        "hedge_distance_presets": [5, 10, 15, 20, 25, 30, 40, 50],
        "hedge_premium_presets": [1, 2, 3, 5, 8, 10, 15, 20],
    }


@router.websocket("/ws/market/{symbol}")
async def ws_market(websocket: WebSocket, symbol: str):
    await websocket.accept()
    if symbol not in UNDERLYINGS:
        await websocket.close()
        return
    import asyncio

    try:
        while True:
            snap = market_data.snapshot(symbol)
            # slim payload
            payload = {
                "symbol": symbol,
                "spot": snap.spot,
                "future": snap.future,
                "ts": snap.timestamp.isoformat(),
            }
            await websocket.send_json(payload)
            await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        return


@router.websocket("/ws/portfolios")
async def ws_portfolios(websocket: WebSocket):
    await websocket.accept()
    import asyncio

    try:
        while True:
            data = [p.model_dump(mode="json") for p in engine.list_portfolios()]
            await websocket.send_json(data)
            await asyncio.sleep(0.8)
    except WebSocketDisconnect:
        return