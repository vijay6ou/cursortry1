"""REST API routes for the options trading module."""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from app.runtime_access import broker, market_data
from app.core.enums import Exchange, PredefinedStrategy
from app.core.settings import get_settings, reload_settings
from app.engine.portfolio_engine import engine
from app.engine.strategies import STRATEGY_DESCRIPTIONS, build_strategy_legs
from app.market.instruments import UNDERLYINGS, instrument_master
from app.models.schemas import (
    ApiResponse,
    PartEntryExitRequest,
    PortfolioCloneRequest,
    PositionActionRequest,
    PortfolioConfig,
    StrategyTag,
    UserAccount,
)

router = APIRouter()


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
    confirm: Optional[str] = None


@router.post("/broker/mode")
def set_trading_mode(req: ModeRequest):
    import os

    mode = req.mode.upper().strip()
    if mode not in ("SIM", "LIVE"):
        raise HTTPException(400, "mode must be SIM or LIVE")
    settings = get_settings()
    if mode == "LIVE" and req.confirm != settings.live_confirm_phrase:
        raise HTTPException(
            400,
            f"LIVE mode requires confirm='{settings.live_confirm_phrase}' — real money orders",
        )
    os.environ["TRADING_MODE"] = mode
    # persist into process .env memory
    reload_settings()
    from app.brokers.runtime import runtime

    # Mode switch alone does not rotate tokens — UI "Go LIVE + Login" calls /login next.
    # Avoid double-login races that invalidate the session mid-feed.
    runtime.ensure_started(do_login=False)
    return {"ok": True, "trading_mode": mode, **broker_status()}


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
        result = jainam_client.login_all()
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


@router.post("/broker/logout")
def broker_logout():
    from app.brokers.jainam_xts import jainam_client

    jainam_client.logout()
    return {"ok": True, "status": jainam_client.status()}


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


@router.get("/market/chain/{symbol}")
def option_chain(symbol: str, expiry: Optional[str] = None):
    if symbol not in UNDERLYINGS:
        raise HTTPException(404, "Unknown symbol")
    settings = get_settings()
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
        strikes = live_instruments.strikes(symbol, exp, snap.spot, depth=12)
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
            try:
                live_market._poll_once()
            except Exception:
                pass
        rows = []
        for inst, strike, opt in meta_rows:
            q = (
                live_market.quote_by_id(inst.exchange_instrument_id)
                or live_market.quote(inst.trading_symbol)
            )
            rows.append(
                {
                    "trading_symbol": inst.trading_symbol,
                    "strike": strike,
                    "type": opt,
                    "ltp": q.ltp if q else 0,
                    "bid": q.bid if q else 0,
                    "ask": q.ask if q else 0,
                    "oi": q.oi if q else 0,
                    "volume": q.volume if q else 0,
                    "exchange_instrument_id": inst.exchange_instrument_id,
                }
            )
        rows.sort(key=lambda r: (r["strike"], r["type"]))
        return {
            "symbol": symbol,
            "expiry": exp.isoformat(),
            "spot": live_market.get_spot(symbol),
            "future": live_market.get_future(symbol),
            "chain": rows,
        }

    exp = date.fromisoformat(expiry) if expiry else instrument_master.expiries(symbol)[0]
    rows = []
    for tsym, q in snap.quotes.items():
        inst = instrument_master.get(tsym)
        if not inst or inst.expiry != exp or inst.instrument_type not in ("CE", "PE"):
            continue
        rows.append(
            {
                "trading_symbol": tsym,
                "strike": inst.strike,
                "type": inst.instrument_type,
                "ltp": q.ltp,
                "bid": q.bid,
                "ask": q.ask,
                "oi": q.oi,
                "volume": q.volume,
            }
        )
    rows.sort(key=lambda r: (r["strike"], r["type"]))
    return {
        "symbol": symbol,
        "expiry": exp.isoformat(),
        "spot": snap.spot,
        "future": snap.future,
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
    if req.speed is not None:
        market_data.speed = max(0.1, min(req.speed, 20))
    if req.paused is not None:
        market_data.paused = req.paused
    return {"speed": market_data.speed, "paused": market_data.paused}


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
    return tag


@router.post("/strategies/{tag}/squareoff")
def strategy_sqoff(tag: str):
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
    return user


@router.post("/users/{user_id}/squareoff")
def user_sqoff(user_id: str):
    done = engine.user_square_off(user_id)
    return ApiResponse(message=f"User sqoff {len(done)} portfolios", data=done)


# --------------------------------------------------------------------------- portfolios
@router.get("/portfolios")
def list_portfolios():
    return [p.model_dump(mode="json") for p in engine.list_portfolios()]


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
    rt = engine.create_portfolio(config)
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


@router.post("/portfolios/{pid}/execute")
def execute_portfolio(pid: str, confirm: Optional[str] = None):
    settings = get_settings()
    if settings.is_live:
        if confirm != settings.live_confirm_phrase:
            raise HTTPException(
                400,
                f"LIVE execute requires confirm query/body phrase '{settings.live_confirm_phrase}'",
            )
        from app.brokers.jainam_xts import jainam_client

        if not jainam_client.interactive_logged_in:
            raise HTTPException(400, "Login to Jainam first (POST /api/broker/login)")
    try:
        return engine.execute(pid, manual=True).model_dump(mode="json")
    except KeyError:
        raise HTTPException(404, "Not found")
    except Exception as e:
        raise HTTPException(400, str(e))


class ExecuteBody(BaseModel):
    confirm: Optional[str] = None


@router.post("/portfolios/{pid}/execute-live")
def execute_portfolio_live(pid: str, body: ExecuteBody):
    return execute_portfolio(pid, confirm=body.confirm)


@router.post("/portfolios/{pid}/squareoff")
def squareoff_portfolio(pid: str):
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
    try:
        return engine.part_entry_exit(
            req.portfolio_id, req.leg_id, req.value, req.action
        ).model_dump(mode="json")
    except Exception as e:
        raise HTTPException(400, str(e))


# --------------------------------------------------------------------------- orders / positions
@router.get("/orders")
def list_orders(portfolio_id: Optional[str] = None):
    return [o.model_dump(mode="json") for o in broker.list_orders(portfolio_id)]


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str):
    o = broker.cancel_order(order_id)
    if not o:
        raise HTTPException(404, "Order not found")
    return o.model_dump(mode="json")


@router.post("/orders/{order_id}/market")
def order_to_market(order_id: str):
    o = broker.modify_to_market(order_id)
    if not o:
        raise HTTPException(404, "Order not found")
    return o.model_dump(mode="json")


@router.get("/positions")
def list_positions(portfolio_id: Optional[str] = None):
    return [p.model_dump(mode="json") for p in broker.list_positions(portfolio_id)]


@router.post("/positions/action")
def position_action(req: PositionActionRequest):
    """Part exit/entry, square-off, or roll a position (LIVE or SIM portfolio leg)."""
    settings = get_settings()
    action = (req.action or "").strip().lower()
    if action not in ("part_exit", "part_entry", "squareoff", "roll"):
        raise HTTPException(400, "action must be part_exit|part_entry|squareoff|roll")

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
                roll_mode=req.roll_mode or "next_expiry",
                steps=steps,
                dry_run=True,
            )
        except JainamAPIError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            raise HTTPException(400, str(e))

    # SIM path — use engine when portfolio exists
    if not settings.is_live and req.portfolio_id and req.portfolio_id != "LIVE":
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
            raise HTTPException(400, "Roll is only supported in LIVE mode currently")
        except Exception as e:
            raise HTTPException(400, str(e))

    # LIVE path
    if settings.is_live:
        phrase = settings.live_confirm_phrase
        if req.confirm != phrase:
            raise HTTPException(
                400,
                f"LIVE position actions require confirm='{phrase}'",
            )
        from app.brokers.jainam_xts import JainamAPIError, jainam_broker

        try:
            if action == "roll":
                return jainam_broker.roll_live_position(
                    trading_symbol=req.trading_symbol,
                    exchange_instrument_id=req.exchange_instrument_id,
                    value=req.value or "100%",
                    option_type=req.option_type,
                    strike=req.strike,
                    expiry=req.expiry,
                    roll_mode=req.roll_mode or "next_expiry",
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