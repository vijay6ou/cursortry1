"""Core multi-leg options portfolio execution engine."""

from __future__ import annotations

import copy
import logging
import threading
import time
from datetime import date, datetime, time as dtime
from typing import Optional

from app.runtime_access import broker, market_data
from app.core.enums import (
    DayOfWeek,
    GreekSide,
    GreekValueType,
    LegsExecution,
    LegStatus,
    MonitoringType,
    OnAction,
    OnLegFail,
    OptionType,
    OrderType,
    PortfolioExecutionMode,
    PortfolioStatus,
    PriceType,
    RelativeStrike,
    TargetSLType,
    TransactionType,
    UnderlyingType,
)
from app.engine.market_clock import now_ist
from app.engine.strategies import build_strategy_legs
from app.engine.utils import (
    adjust_price,
    apply_offset,
    parse_value,
    premium_gap_ok,
    signed_premium,
    wait_and_trade_price,
    within_time,
)
from app.market.greeks import atm_strike, bs_greeks, round_to_strike
from app.market.instruments import UNDERLYINGS, instrument_master, trading_symbol
from app.models.schemas import (
    LegConfig,
    LegRuntime,
    Order,
    PortfolioConfig,
    PortfolioRuntime,
    StrategyTag,
    UserAccount,
)

logger = logging.getLogger("options.engine")


DAY_MAP = {
    0: DayOfWeek.MON,
    1: DayOfWeek.TUE,
    2: DayOfWeek.WED,
    3: DayOfWeek.THU,
    4: DayOfWeek.FRI,
}


class PortfolioEngine:
    """Manages portfolios, monitors market, executes multi-leg strategies."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.portfolios: dict[str, PortfolioRuntime] = {}
        from app.models.schemas import StrategyGroupDefaults

        self.strategies: dict[str, StrategyTag] = {
            "DEFAULT": StrategyTag(
                name="DEFAULT",
                defaults=StrategyGroupDefaults(
                    product="NRML",
                    buy_trades_first=True,
                    tgt_sl_on_per_lot=True,
                    move_sl_to_cost=True,
                    positional=False,
                    implied_future=True,
                    allow_far_strikes=True,
                    premium_greek_legs=True,
                    leg_sl_at_broker=False,
                    legs_execution="Parallel",
                    on_leg_fail="ExitPlacedLegs",
                    start_time="09:20:00",
                    end_time="15:20:00",
                    sqoff_time="15:25:00",
                    entry_order_type="MARKET",
                    exit_order_type="MARKET",
                    execution_mode="Manual",
                    target_type="Premium",
                    target_value="65%",
                    sl_type="Premium",
                    sl_value="125%",
                    on_target="SqOff_Current_Portfolio",
                    on_sl="SqOff_Current_Portfolio",
                    reexecute_count=3,
                ),
            ),
            "SCALPING": StrategyTag(
                name="SCALPING",
                max_loss=5000,
                defaults=StrategyGroupDefaults(
                    product="NRML",
                    buy_trades_first=True,
                    tgt_sl_on_per_lot=True,
                    move_sl_to_cost=True,
                    positional=False,
                    implied_future=True,
                    allow_far_strikes=True,
                    premium_greek_legs=True,
                    leg_sl_at_broker=False,
                    start_time="09:20:00",
                    end_time="15:15:00",
                    sqoff_time="15:20:00",
                    entry_order_type="MARKET",
                    exit_order_type="MARKET",
                    target_type="Premium",
                    target_value="30%",
                    sl_type="Premium",
                    sl_value="60%",
                    on_target="SqOff_Current_Portfolio",
                    on_sl="SqOff_Current_Portfolio",
                    reexecute_count=5,
                ),
            ),
            "POSITIONAL": StrategyTag(
                name="POSITIONAL",
                max_loss=15000,
                defaults=StrategyGroupDefaults(
                    product="NRML",
                    buy_trades_first=True,
                    tgt_sl_on_per_lot=True,
                    move_sl_to_cost=True,
                    positional=True,
                    implied_future=True,
                    allow_far_strikes=True,
                    premium_greek_legs=True,
                    leg_sl_at_broker=False,
                    start_time="09:20:00",
                    end_time="15:20:00",
                    sqoff_time="15:25:00",
                    entry_order_type="MARKET",
                    exit_order_type="MARKET",
                    target_type="Premium",
                    target_value="80%",
                    sl_type="Premium",
                    sl_value="150%",
                    on_target="SqOff_Current_Portfolio",
                    on_sl="SqOff_Current_Portfolio",
                    reexecute_count=1,
                ),
            ),
        }
        self.users: dict[str, UserAccount] = {
            "SIMULATOR": UserAccount(id="SIMULATOR", name="Simulator", broker="SIMULATOR")
        }
        self._running = False
        self._thread: Optional[threading.Thread] = None
        # book signatures for minute/tiny change activity (fills/status/lots)
        self._book_sigs: dict[str, tuple] = {}
        self._sim_clock: Optional[datetime] = None  # None = use wall clock
        self._use_sim_clock = False
        self._last_dashboard_minute: Optional[str] = None
        self._monitor_marks: dict[tuple[str, str], float | str] = {}
        # Non-blocking delayed actions: {due_mono, kind, portfolio_id, ...}
        self._scheduled: list[dict] = []
        # Idempotency: client_order_id → app_order_id (also mirrored on legs)
        self._client_order_index: dict[str, str] = {}
        # Chain / position actions placed with wait_fill=False
        self._orphan_fills: list[dict] = []
        # Fail-closed: disk checkpoint failed — reject new mutations until persist works
        self._persist_frozen: bool = False
        self._persist_error: str | None = None
        # Max-loss kill switch: blocks new risk until operator clears
        self._loss_kill_active: bool = False
        self._loss_kill_reason: str | None = None
        self._loss_kill_at: str | None = None

    # ------------------------------------------------------------------ clock
    def now(self) -> datetime:
        """Wall clock in IST (naive). Session times are always India market hours."""
        if self._use_sim_clock and self._sim_clock:
            return self._sim_clock
        return now_ist()

    def set_sim_time(self, dt: datetime | None) -> None:
        self._sim_clock = dt
        self._use_sim_clock = dt is not None

    def advance_sim_seconds(self, seconds: float) -> None:
        if self._sim_clock:
            from datetime import timedelta

            self._sim_clock += timedelta(seconds=seconds)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self.load_persisted()
        from app.brokers.runtime import runtime

        runtime.ensure_started()
        try:
            self.reconcile_live_books()
        except Exception as exc:
            logger.exception("LIVE book reconcile failed: %s", exc)
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True, name="engine")
        self._thread.start()

    def reconcile_live_books(self) -> dict:
        """Compare restored OPEN legs to Jainam NetWise; park mismatches as RecoveryRequired.

        Auto tgt/SL/exits stay paused until the operator resumes after review.
        Manual SqOff still works on RecoveryRequired books.
        """
        from app.core.settings import get_settings

        settings = get_settings()
        if not settings.is_live:
            return {"ok": True, "skipped": "not_live", "parked": []}

        from app.brokers.jainam_xts import jainam_broker, jainam_client

        parked: list[str] = []
        with self._lock:
            open_books = [
                rt
                for rt in self.portfolios.values()
                if rt.status
                in (
                    PortfolioStatus.ACTIVE,
                    PortfolioStatus.EXECUTING,
                    PortfolioStatus.MONITORING,
                    PortfolioStatus.WAITING_REENTRY,
                    PortfolioStatus.RECOVERY_REQUIRED,
                )
                and any(l.status in self._OPENISH for l in rt.legs)
            ]
            if not open_books:
                return {"ok": True, "parked": [], "checked": 0}

            if not jainam_client.interactive_logged_in:
                for rt in open_books:
                    if rt.status != PortfolioStatus.RECOVERY_REQUIRED:
                        rt.status = PortfolioStatus.RECOVERY_REQUIRED
                        self._note(
                            rt,
                            "LIVE restart: Jainam not logged in — auto exits paused (RecoveryRequired)",
                            level="warn",
                        )
                    parked.append(rt.config.id)
                if parked:
                    self.persist()
                return {
                    "ok": False,
                    "reason": "not_logged_in",
                    "parked": parked,
                    "checked": len(open_books),
                }

            try:
                broker_positions = jainam_broker.list_positions(use_cache=False) or []
            except Exception as exc:
                for rt in open_books:
                    rt.status = PortfolioStatus.RECOVERY_REQUIRED
                    self._note(
                        rt,
                        f"LIVE restart: position fetch failed ({exc}) — auto exits paused",
                        level="warn",
                    )
                    parked.append(rt.config.id)
                if parked:
                    self.persist()
                return {
                    "ok": False,
                    "reason": "position_fetch_failed",
                    "parked": parked,
                    "checked": len(open_books),
                    "error": str(exc),
                }

            broker_by_sym: dict[str, int] = {}
            for pos in broker_positions:
                sym = (getattr(pos, "trading_symbol", None) or "").strip()
                if not sym:
                    continue
                qty = abs(int(getattr(pos, "qty", 0) or 0))
                broker_by_sym[sym] = broker_by_sym.get(sym, 0) + qty

            for rt in open_books:
                problems = []
                for leg in rt.legs:
                    if leg.status not in self._OPENISH:
                        continue
                    sym = (leg.trading_symbol or "").strip()
                    want = abs(int(leg.filled_qty or 0))
                    if not sym or want <= 0:
                        problems.append(f"leg {leg.config.id}: missing symbol/qty")
                        continue
                    have = int(broker_by_sym.get(sym, 0))
                    if have == 0:
                        problems.append(f"{sym}: engine {want} qty, broker flat")
                    elif have != want:
                        problems.append(f"{sym}: engine {want} qty, broker {have}")
                    else:
                        # Consume matched qty so two legs can't claim the same broker row
                        broker_by_sym[sym] = have - want
                if problems:
                    rt.status = PortfolioStatus.RECOVERY_REQUIRED
                    self._note(
                        rt,
                        "LIVE reconcile mismatch — auto exits paused: " + "; ".join(problems[:4]),
                        level="warn",
                    )
                    parked.append(rt.config.id)
                elif rt.status == PortfolioStatus.RECOVERY_REQUIRED:
                    rt.status = PortfolioStatus.ACTIVE
                    self._note(rt, "LIVE reconcile OK — monitoring resumed")
                else:
                    self._note(rt, "LIVE reconcile OK — engine legs match Jainam NetWise")

            if parked:
                self.persist()
            return {
                "ok": not parked,
                "parked": parked,
                "checked": len(open_books),
            }

    def resume_after_recovery(self, pid: str) -> PortfolioRuntime:
        """Operator override after reviewing RecoveryRequired — rechecks then resumes."""
        with self._lock:
            rt = self._require(pid)
            if rt.status != PortfolioStatus.RECOVERY_REQUIRED:
                raise ValueError("Portfolio is not in RecoveryRequired")
        result = self.reconcile_live_books()
        rt = self._require(pid)
        if rt.status == PortfolioStatus.RECOVERY_REQUIRED:
            # Operator explicitly accepts residual mismatch and wants exits armed
            with self._lock:
                rt.status = PortfolioStatus.ACTIVE
                self._note(
                    rt,
                    "Operator resumed after RecoveryRequired "
                    f"(reconcile parked={result.get('parked')})",
                    level="warn",
                )
                self.persist()
        return rt

    def disarm_live(self, *, force: bool = False) -> dict:
        """Flatten (or park) LIVE risk before handing the desk to SIM.

        Refuse soft stop while engine-open legs or Jainam NetWise residuals remain,
        unless force=True — then park books as RecoveryRequired so SIM never
        "manages" real broker risk.
        """
        from app.core.settings import get_settings

        if not get_settings().is_live:
            return {"ok": True, "skipped": "not_live", "flattened": [], "parked": [], "residual": []}

        flattened: list[str] = []
        parked: list[str] = []
        with self._lock:
            targets = [
                rt
                for rt in self.portfolios.values()
                if rt.status
                in (
                    PortfolioStatus.ACTIVE,
                    PortfolioStatus.EXECUTING,
                    PortfolioStatus.MONITORING,
                    PortfolioStatus.WAITING_REENTRY,
                    PortfolioStatus.RECOVERY_REQUIRED,
                )
                or any(l.status in self._OPENISH for l in rt.legs)
            ]
            for rt in targets:
                try:
                    self._square_off_portfolio(rt, "Disarm LIVE")
                    flattened.append(rt.config.id)
                except Exception as exc:
                    logger.exception("disarm flatten %s: %s", rt.config.id, exc)
                    self._note(rt, f"Disarm flatten failed: {exc}", level="err")

        residual_engine: list[dict] = []
        with self._lock:
            for rt in self.portfolios.values():
                open_legs = [
                    {
                        "leg_id": l.config.id,
                        "symbol": l.trading_symbol,
                        "qty": int(l.filled_qty or 0),
                        "status": l.status.value if hasattr(l.status, "value") else str(l.status),
                    }
                    for l in rt.legs
                    if l.status in self._OPENISH and int(l.filled_qty or 0) > 0
                ]
                if open_legs or rt.status in (
                    PortfolioStatus.ACTIVE,
                    PortfolioStatus.EXECUTING,
                    PortfolioStatus.MONITORING,
                    PortfolioStatus.WAITING_REENTRY,
                ):
                    rt.status = PortfolioStatus.RECOVERY_REQUIRED
                    self._note(
                        rt,
                        "Parked RecoveryRequired on Stop LIVE — will not SIM-manage",
                        level="warn",
                        kind="park",
                    )
                    parked.append(rt.config.id)
                    residual_engine.extend(
                        {"portfolio_id": rt.config.id, "portfolio_name": rt.config.name, **leg}
                        for leg in open_legs
                    )
            self.persist()

        residual_broker: list[dict] = []
        tracked_symbols: set[str] = set()
        with self._lock:
            for rt in self.portfolios.values():
                for leg in rt.legs:
                    if leg.trading_symbol and (
                        leg.status in self._OPENISH
                        or int(leg.filled_qty or 0) > 0
                        or rt.config.id in flattened
                        or rt.config.id in parked
                    ):
                        tracked_symbols.add(str(leg.trading_symbol))
        try:
            from app.brokers.jainam_xts import jainam_broker

            for pos in jainam_broker.list_positions() or []:
                qty = int(getattr(pos, "qty", 0) or 0)
                sym = str(getattr(pos, "trading_symbol", "") or "")
                # Only engine-tracked symbols block Stop LIVE (ignore unrelated account risk)
                if qty != 0 and sym in tracked_symbols:
                    residual_broker.append(
                        {
                            "trading_symbol": sym,
                            "qty": qty,
                            "portfolio_id": getattr(pos, "portfolio_id", None),
                        }
                    )
        except Exception as exc:
            residual_broker.append({"error": str(exc)})

        has_residual = bool(residual_engine or residual_broker)
        if has_residual and not force:
            try:
                from app.engine.activity import record_event

                record_event(
                    level="err",
                    kind="disarm",
                    text="Stop LIVE refused — residual risk still open",
                    details={
                        "residual_engine": residual_engine,
                        "residual_broker": residual_broker,
                        "flattened": flattened,
                        "parked": parked,
                    },
                )
            except Exception:
                pass
            return {
                "ok": False,
                "detail": (
                    "Refuse Stop LIVE: open risk remains. Flatten manually or pass force=true "
                    "(force parks books as RecoveryRequired — does NOT leave SIM managing LIVE legs)."
                ),
                "flattened": flattened,
                "parked": parked,
                "residual_engine": residual_engine,
                "residual_broker": residual_broker,
            }

        try:
            from app.engine.activity import record_event

            record_event(
                level="warn" if has_residual else "ok",
                kind="disarm",
                text=(
                    "Stop LIVE with residual risk — books parked RecoveryRequired"
                    if has_residual
                    else "Stop LIVE — books flattened, desk clear to SIM"
                ),
                details={
                    "force": force,
                    "flattened": flattened,
                    "parked": parked,
                    "residual_engine": residual_engine,
                    "residual_broker": residual_broker,
                },
            )
        except Exception:
            pass
        return {
            "ok": True,
            "flattened": flattened,
            "parked": parked,
            "residual_engine": residual_engine,
            "residual_broker": residual_broker,
            "forced": force and has_residual,
        }

    def persist(self) -> None:
        """Write all portfolio configs + status to disk. Raises PersistError on failure."""
        from app.core.persist_errors import PersistError
        from app.storage.portfolio_store import runtime_to_snapshot, save_snapshots

        try:
            with self._lock:
                snaps = [runtime_to_snapshot(rt) for rt in self.portfolios.values()]
            save_snapshots(snaps)
            self._persist_frozen = False
            self._persist_error = None
        except PersistError as exc:
            self._mark_persist_frozen(str(exc))
            raise
        except Exception as exc:
            logger.exception("Portfolio persist failed: %s", exc)
            self._mark_persist_frozen(str(exc))
            raise PersistError(f"Portfolio persist failed: {exc}") from exc

    def persist_tags(self) -> None:
        """Write all strategy tags to disk (custom tags survive restart)."""
        from app.core.persist_errors import PersistError
        from app.storage.portfolio_store import save_tags

        try:
            with self._lock:
                tags = [t.model_dump(mode="json") for t in self.strategies.values()]
            save_tags(tags)
        except PersistError:
            raise
        except Exception as exc:
            logger.exception("Strategy tag persist failed: %s", exc)
            raise PersistError(f"Strategy tag persist failed: {exc}") from exc

    def _mark_persist_frozen(self, detail: str) -> None:
        self._persist_frozen = True
        self._persist_error = detail
        try:
            from app.engine.activity import record_event

            record_event(
                level="err",
                kind="persist",
                text=f"Persist failed — mutations frozen: {detail}",
                details={"error": detail},
            )
        except Exception:
            pass

    def require_writable(self) -> None:
        """Fail-closed gate for API/engine mutations after a disk failure."""
        from app.core.persist_errors import PersistError

        if self._persist_frozen:
            raise PersistError(
                self._persist_error
                or "Durable checkpoint failed — mutations frozen until persist recovers"
            )
        if self._loss_kill_active:
            raise ValueError(
                self._loss_kill_reason
                or "Max-loss kill switch active — clear kill switch before new risk"
            )

    def trip_loss_kill(self, reason: str) -> None:
        """Freeze new risk after account/strategy max-loss. Idempotent."""
        if self._loss_kill_active:
            return
        self._loss_kill_active = True
        self._loss_kill_reason = reason
        self._loss_kill_at = self.now().isoformat(timespec="seconds")
        try:
            from app.engine.activity import record_event

            record_event(
                level="err",
                kind="loss_kill",
                text=f"Max-loss kill switch TRIPPED — {reason}",
                details={"reason": reason, "at": self._loss_kill_at},
            )
        except Exception:
            pass

    def clear_loss_kill(self) -> dict:
        was = self._loss_kill_active
        reason = self._loss_kill_reason
        self._loss_kill_active = False
        self._loss_kill_reason = None
        self._loss_kill_at = None
        if was:
            try:
                from app.engine.activity import record_event

                record_event(
                    level="ok",
                    kind="loss_kill",
                    text="Max-loss kill switch CLEARED by operator",
                    details={"previous_reason": reason},
                )
            except Exception:
                pass
        return {"ok": True, "was_active": was, "previous_reason": reason}

    def loss_kill_status(self) -> dict:
        return {
            "active": bool(self._loss_kill_active),
            "reason": self._loss_kill_reason,
            "at": self._loss_kill_at,
        }

    def account_flat_emergency(self, reason: str = "Account flat emergency") -> dict:
        """Flatten engine books + all Jainam NetWise residuals (LIVE) / SIM books.

        Unlike Stop LIVE, this does not switch mode or logout — it only exits risk.
        """
        from app.core.settings import get_settings

        engine_done: list[str] = []
        broker_done: list[dict] = []
        errors: list[str] = []

        with self._lock:
            targets = [
                rt
                for rt in list(self.portfolios.values())
                if rt.status
                in (
                    PortfolioStatus.ACTIVE,
                    PortfolioStatus.EXECUTING,
                    PortfolioStatus.MONITORING,
                    PortfolioStatus.WAITING_REENTRY,
                    PortfolioStatus.RECOVERY_REQUIRED,
                )
                or any(
                    l.status in self._OPENISH and int(l.filled_qty or 0) > 0 for l in rt.legs
                )
            ]
            for rt in targets:
                try:
                    self._square_off_portfolio(rt, reason)
                    engine_done.append(rt.config.id)
                except Exception as exc:
                    logger.exception("account_flat engine %s: %s", rt.config.id, exc)
                    errors.append(f"engine:{rt.config.id}:{exc}")
            try:
                self.persist()
            except Exception as exc:
                errors.append(f"persist:{exc}")

        if get_settings().is_live:
            try:
                from app.brokers.jainam_xts import jainam_broker

                positions = jainam_broker.list_positions(use_cache=False) or []
                for pos in positions:
                    qty = int(getattr(pos, "qty", 0) or 0)
                    sym = str(getattr(pos, "trading_symbol", "") or "")
                    if qty == 0 or not sym:
                        continue
                    try:
                        res = jainam_broker.adjust_live_position(
                            trading_symbol=sym,
                            action="squareoff",
                            value="100%",
                            exchange=str(getattr(pos, "exchange", None) or "NSEFO"),
                            exchange_instrument_id=getattr(pos, "exchange_instrument_id", None),
                            product=str(
                                getattr(getattr(pos, "product", None), "value", None)
                                or getattr(pos, "product", None)
                                or "NRML"
                            ),
                        )
                        broker_done.append(
                            {
                                "trading_symbol": sym,
                                "qty": qty,
                                "ok": bool(res.get("ok")),
                                "order_id": (res.get("order") or {}).get("id")
                                or (res.get("order") or {}).get("app_order_id"),
                            }
                        )
                    except Exception as exc:
                        logger.exception("account_flat broker %s: %s", sym, exc)
                        errors.append(f"broker:{sym}:{exc}")
                        broker_done.append(
                            {
                                "trading_symbol": sym,
                                "qty": qty,
                                "ok": False,
                                "error": str(exc),
                            }
                        )
            except Exception as exc:
                errors.append(f"list_positions:{exc}")

        try:
            from app.engine.activity import record_event

            record_event(
                level="warn" if errors else "ok",
                kind="account_flat",
                text=f"{reason} — engine={len(engine_done)} broker={len(broker_done)}",
                details={
                    "engine_done": engine_done,
                    "broker_done": broker_done,
                    "errors": errors,
                },
            )
        except Exception:
            pass

        return {
            "ok": not errors,
            "engine_squared": engine_done,
            "broker_squared": broker_done,
            "errors": errors,
            "reason": reason,
        }

    def persist_users(self) -> None:
        """Persist account/risk parameters edited from the dashboard."""
        try:
            from app.storage.dashboard_store import save_state

            with self._lock:
                users = [u.model_dump(mode="json") for u in self.users.values()]
            save_state("users", {"version": 1, "users": users})
        except Exception as exc:
            logger.exception("User settings persist failed: %s", exc)

    def load_persisted(self) -> int:
        """Rehydrate portfolios + strategy tags from disk (as DISABLED — safe after restart)."""
        try:
            from app.storage.dashboard_store import load_state

            raw_users = load_state("users", {}) or {}
            for raw in raw_users.get("users") or []:
                try:
                    user = UserAccount.model_validate(raw)
                    self.users[user.id] = user
                except Exception as exc:
                    logger.warning("Skip bad user snapshot: %s", exc)
        except Exception as exc:
            logger.exception("User settings load failed: %s", exc)
        try:
            from app.storage.portfolio_store import load_tags

            for raw in load_tags():
                try:
                    tag = StrategyTag.model_validate(raw)
                    self.strategies[tag.name] = tag
                except Exception as exc:
                    logger.warning("Skip bad strategy tag snapshot: %s", exc)
        except Exception as exc:
            logger.exception("Strategy tag load failed: %s", exc)
        try:
            from app.models.schemas import PortfolioConfig
            from app.storage.portfolio_store import load_snapshots, portfolios_path

            snaps = load_snapshots()
            if not snaps:
                logger.info("No persisted portfolios at %s", portfolios_path())
                return 0
            n = 0
            with self._lock:
                for snap in snaps:
                    rt = None
                    try:
                        if snap.get("runtime"):
                            # v2 — full runtime with fills/PnL/baselines
                            rt = PortfolioRuntime.model_validate(snap["runtime"])
                        else:
                            # v1 legacy — config only, comes back disabled
                            cfg = PortfolioConfig.model_validate(snap.get("config") or snap)
                            rt = PortfolioRuntime(config=cfg, status=PortfolioStatus.DISABLED)
                            rt.legs = [
                                LegRuntime(
                                    config=leg,
                                    status=LegStatus.IDLE if leg.idle else LegStatus.PENDING,
                                )
                                for leg in cfg.legs
                            ]
                    except Exception as exc:
                        logger.warning("Skip bad portfolio snapshot: %s", exc)
                        continue
                    if rt.config.id in self.portfolios:
                        continue
                    self._restore_fixups(rt)
                    self.portfolios[rt.config.id] = rt
                    self._refresh_values(rt)
                    for leg in rt.legs:
                        for client_key, app_id in (leg.broker_orders or {}).items():
                            if client_key and app_id:
                                self._client_order_index[str(client_key)] = str(app_id)
                    try:
                        from app.engine.activity import book_signature

                        self._book_sigs[rt.config.id] = book_signature(rt)
                    except Exception:
                        pass
                    n += 1
            logger.info("Loaded %s portfolios from %s", n, portfolios_path())
            return n
        except Exception as exc:
            logger.exception("Portfolio load failed: %s", exc)
            return 0

    _OPENISH = (LegStatus.OPEN, LegStatus.PARTIAL)
    _CARRYABLE = (
        LegStatus.OPEN,
        LegStatus.PARTIAL,
        LegStatus.PENDING,
        LegStatus.IDLE,
        LegStatus.WAIT_AND_TRADE,
        LegStatus.RANGE_BREAKOUT,
        LegStatus.REENTRY_WAITING,
    )

    def _sweep_expired_legs(self, rt: PortfolioRuntime) -> bool:
        """Close legs whose contract expired (not carried to next day).

        Returns True when anything changed.
        """
        today = self.now().date()
        changed = False
        for leg in rt.legs:
            exp = leg.config.expiry or rt.config.expiry
            if not exp or exp >= today:
                continue
            if leg.status in self._CARRYABLE:
                if leg.status in self._OPENISH:
                    leg.notes.append(
                        f"Contract expired {exp} — settled by exchange, not carried"
                    )
                    leg.exit_time = self.now()
                else:
                    leg.notes.append(f"Contract expired {exp} — leg dropped")
                leg.status = LegStatus.COMPLETED
                leg.filled_qty = 0
                changed = True
        return changed

    def _note(
        self,
        rt: PortfolioRuntime,
        text: str,
        *,
        level: str = "info",
        kind: str = "engine",
        extra: Optional[dict] = None,
    ) -> None:
        """Append portfolio message AND persist a full activity event (complete info)."""
        msg = str(text)
        rt.messages = (list(rt.messages or []) + [msg])[-30:]
        try:
            from app.engine.activity import record_portfolio_event

            # Errors get err level when the message looks like a failure
            lvl = level
            if level == "info" and msg.lower().startswith("error"):
                lvl = "err"
            record_portfolio_event(rt, msg, level=lvl, kind=kind, extra=extra)
        except Exception as exc:
            logger.debug("activity note failed: %s", exc)

    def _watch_book_changes(self, rt: PortfolioRuntime) -> None:
        """Log every tiny book change (status/fill/lots/avg) with complete leg detail."""
        try:
            from app.engine.activity import book_signature, record_portfolio_event

            pid = rt.config.id
            sig = book_signature(rt)
            prev = self._book_sigs.get(pid)
            self._book_sigs[pid] = sig
            if prev is None or prev == sig:
                return
            record_portfolio_event(
                rt,
                f"Book change · {rt.config.name} · {rt.status.value if hasattr(rt.status, 'value') else rt.status}",
                level="ok",
                kind="book",
                extra={"change": "book_delta", "prev_status": prev[0] if prev else None},
            )
        except Exception as exc:
            logger.debug("book watch failed: %s", exc)

    def _restore_fixups(self, rt: PortfolioRuntime) -> None:
        """Post-restore sanity: expired contracts closed, running books resume."""
        rt.messages = list(rt.messages or [])[-30:]
        self._sweep_expired_legs(rt)
        still_open = any(l.status in self._OPENISH for l in rt.legs)
        if rt.status in (
            PortfolioStatus.ACTIVE,
            PortfolioStatus.EXECUTING,
            PortfolioStatus.MONITORING,
        ):
            if still_open:
                # Resume monitoring — fills, entry premiums and SL baselines are
                # intact, so Tgt/SL exit criteria keep working.
                if rt.status == PortfolioStatus.EXECUTING:
                    rt.status = PortfolioStatus.ACTIVE
                self._note(rt, 
                    "Restored after restart — monitoring resumed, PnL & exits intact"
                )
            else:
                rt.status = (
                    PortfolioStatus.COMPLETED
                    if any(l.status == LegStatus.COMPLETED for l in rt.legs)
                    else PortfolioStatus.DISABLED
                )
                rt.completed_at = rt.completed_at or self.now()
                self._note(rt, 
                    "Restored after restart — no open contracts (expired or closed)"
                )
        elif rt.status == PortfolioStatus.WAITING_REENTRY:
            rt.status = PortfolioStatus.ACTIVE if still_open else PortfolioStatus.DISABLED

    def stop(self) -> None:
        self._running = False
        self.persist()
        self.persist_users()
        self._record_dashboard_snapshot(force=True)
        from app.brokers.runtime import runtime

        try:
            runtime.market.stop()
        except Exception:
            pass

    # ------------------------------------------------------------------ CRUD
    def create_portfolio(self, config: PortfolioConfig, *, apply_defaults: bool = True) -> PortfolioRuntime:
        self.require_writable()
        with self._lock:
            # Builder/API payloads already carry explicit leg On Target / On SL —
            # only fill tag defaults when legs are empty (predefined template).
            has_legs = bool(config.legs)
            if apply_defaults:
                config = self.apply_group_defaults_to_config(
                    config, overwrite_legs=not has_legs
                )
            if not config.legs and config.predefined_strategy:
                config.legs = build_strategy_legs(config.predefined_strategy, config.default_lots)
                # re-apply leg-level defaults after strategy legs built
                if apply_defaults:
                    config = self.apply_group_defaults_to_config(
                        config, overwrite_legs=True
                    )
            if not config.expiry:
                exps = instrument_master.expiries(config.symbol)
                config.expiry = exps[0] if exps else date.today()
            for i, leg in enumerate(config.legs, start=1):
                leg.id = i
                if not leg.expiry:
                    leg.expiry = config.expiry
                if not leg.lots:
                    leg.lots = config.default_lots
            rt = PortfolioRuntime(config=config, status=PortfolioStatus.DISABLED)
            rt.legs = [LegRuntime(config=leg, status=LegStatus.IDLE if leg.idle else LegStatus.PENDING) for leg in config.legs]
            self.portfolios[config.id] = rt
            self._refresh_values(rt)
        self.persist()
        return rt

    def update_portfolio(self, config: PortfolioConfig, *, allow_active: bool = False) -> PortfolioRuntime:
        self.require_writable()
        with self._lock:
            existing = self.portfolios.get(config.id)
            if not existing:
                return self.create_portfolio(config)
            if existing.status in (PortfolioStatus.ACTIVE, PortfolioStatus.EXECUTING, PortfolioStatus.MONITORING):
                if not allow_active:
                    existing.config.name = config.name or existing.config.name
                    existing.config.strategy_tag = config.strategy_tag or existing.config.strategy_tag
                    existing.config.default_lots = config.default_lots or existing.config.default_lots
                    self.persist()
                    raise ValueError(
                        "Portfolio is running — use Running Adjust (add/exit qty, add/delete legs) "
                        "or SqOff/Complete first to rewrite the full template"
                    )
            for i, leg in enumerate(config.legs, start=1):
                leg.id = i
                if not leg.expiry:
                    leg.expiry = config.expiry
            rt = PortfolioRuntime(config=config, status=existing.status)
            rt.legs = [
                LegRuntime(config=leg, status=LegStatus.IDLE if leg.idle else LegStatus.PENDING)
                for leg in config.legs
            ]
            self.portfolios[config.id] = rt
            self._refresh_values(rt)
        self.persist()
        return rt

    def delete_portfolio(self, pid: str) -> bool:
        with self._lock:
            rt = self.portfolios.get(pid)
            if not rt:
                return False
            if rt.status in (PortfolioStatus.ACTIVE, PortfolioStatus.EXECUTING):
                raise ValueError("Square off or complete portfolio before delete")
            del self.portfolios[pid]
        self.persist()
        return True

    def list_portfolios(self) -> list[PortfolioRuntime]:
        with self._lock:
            for rt in self.portfolios.values():
                self._refresh_values(rt)
            return list(self.portfolios.values())

    def get_portfolio(self, pid: str) -> Optional[PortfolioRuntime]:
        with self._lock:
            rt = self.portfolios.get(pid)
            if rt:
                self._refresh_values(rt)
            return rt

    def apply_group_defaults_to_config(
        self, config: PortfolioConfig, *, overwrite_legs: bool = True
    ) -> PortfolioConfig:
        """Cascade strategy-tag group defaults onto a portfolio config (in place).

        When overwrite_legs is False (builder save with explicit legs), portfolio-level
        tag fields still apply only for unset/empty combined settings — leg On Target /
        On SL / Tgt / SL from the client are preserved.
        """
        from datetime import time as time_cls

        from app.core.enums import (
            LegsExecution,
            MonitoringType,
            OnAction,
            OnLegFail,
            OnSLActionOn,
            OnTargetActionOn,
            OrderSlicing,
            OrderType,
            PortfolioExecutionMode,
            PriceType,
            Product,
            StrikeSelection,
            TargetSLType,
            UnderlyingType,
        )

        tag = self.strategies.get(config.strategy_tag)
        if not tag or not tag.defaults:
            return config
        d = tag.defaults
        data = d.model_dump(exclude_none=True)
        if not data:
            return config

        def _parse_time(s: str):
            parts = [int(x) for x in str(s).split(":")]
            while len(parts) < 3:
                parts.append(0)
            return time_cls(parts[0], parts[1], parts[2])

        def _enum(enum_cls, value):
            if value is None:
                return None
            if isinstance(value, enum_cls):
                return value
            try:
                return enum_cls(value)
            except Exception:
                # try by name
                try:
                    return enum_cls[str(value)]
                except Exception:
                    return value

        if "product" in data:
            config.product = _enum(Product, data["product"])
        if "legs_execution" in data:
            config.legs_execution = _enum(LegsExecution, data["legs_execution"])
        if "on_leg_fail" in data:
            config.on_leg_fail = _enum(OnLegFail, data["on_leg_fail"])
        if "strike_selection" in data:
            config.strike_selection = _enum(StrikeSelection, data["strike_selection"])
        if "underlying" in data:
            config.underlying = _enum(UnderlyingType, data["underlying"])
        if "price_type" in data:
            config.price_type = _enum(PriceType, data["price_type"])

        for bool_key in (
            "buy_trades_first",
            "tgt_sl_on_per_lot",
            "move_sl_to_cost",
            "positional",
            "allow_far_strikes",
            "implied_future",
            "premium_greek_legs",
            "leg_sl_at_broker",
            "trail_sl_only_after_move_to_cost",
        ):
            if bool_key in data:
                setattr(config, bool_key, bool(data[bool_key]))
        if "default_lots" in data:
            config.default_lots = int(data["default_lots"])
        if "start_time" in data:
            config.start_time = _parse_time(data["start_time"])
        if "end_time" in data:
            config.end_time = _parse_time(data["end_time"])
        if "sqoff_time" in data:
            config.sqoff_time = _parse_time(data["sqoff_time"])

        if "entry_order_type" in data:
            config.entry.order_type = _enum(OrderType, data["entry_order_type"])
        if "exit_order_type" in data:
            config.exit.order_type = _enum(OrderType, data["exit_order_type"])
        if "execution_mode" in data:
            config.entry.execution_mode = _enum(PortfolioExecutionMode, data["execution_mode"])
        if "exit_sell_trades_first" in data:
            config.exit.exit_sell_trades_first = bool(data["exit_sell_trades_first"])
        if "on_complete_reexecute" in data:
            config.exit.on_complete_reexecute = bool(data["on_complete_reexecute"])

        if "combined_target_type" in data:
            config.combined_target.target_type = _enum(TargetSLType, data["combined_target_type"])
        if "combined_target_value" in data:
            config.combined_target.target_value = data["combined_target_value"]
        if "combined_on_target" in data:
            config.combined_target.on_target = _enum(OnAction, data["combined_on_target"])
        if "combined_sl_type" in data:
            config.combined_sl.sl_type = _enum(TargetSLType, data["combined_sl_type"])
        if "combined_sl_value" in data:
            config.combined_sl.sl_value = data["combined_sl_value"]
        if "combined_on_sl" in data:
            config.combined_sl.on_sl = _enum(OnAction, data["combined_on_sl"])

        if "combined_wait_and_trade" in data:
            config.extra.combined_wait_and_trade = data["combined_wait_and_trade"]
        if "force_other_legs_on_wt" in data:
            config.extra.force_other_legs_on_wt = bool(data["force_other_legs_on_wt"])
        if "range_breakout_enabled" in data:
            config.range_breakout.enabled = bool(data["range_breakout_enabled"])
        if "dynamic_hedge_enabled" in data:
            config.dynamic_hedge.enabled = bool(data["dynamic_hedge_enabled"])
        if "hedge_min_distance" in data:
            config.dynamic_hedge.min_hedge_distance = int(data["hedge_min_distance"])
        if "hedge_max_distance" in data:
            config.dynamic_hedge.max_hedge_distance = int(data["hedge_max_distance"])
        if "hedge_max_premium" in data:
            config.dynamic_hedge.max_premium = float(data["hedge_max_premium"])
        if "hedge_unsatisfied_action" in data:
            config.dynamic_hedge.unsatisfied_action = data["hedge_unsatisfied_action"]
        if "hedge_prefer_side" in data and data["hedge_prefer_side"]:
            config.dynamic_hedge.prefer_side = str(data["hedge_prefer_side"]).upper()
        if "execute_legs_delay_seconds" in data:
            config.other.execute_legs_delay_seconds = float(data["execute_legs_delay_seconds"])
        if "reexecute_count" in data:
            config.other.reexecute_count = int(data["reexecute_count"])
        if "order_slicing" in data:
            config.other.order_slicing = _enum(OrderSlicing, data["order_slicing"])
        if "trail_wait_and_trade" in data:
            config.other.trail_wait_and_trade = bool(data["trail_wait_and_trade"])
        if "straddle_width_multiplier" in data and data["straddle_width_multiplier"] is not None:
            config.other.straddle_width_multiplier = float(data["straddle_width_multiplier"])
        if "delay_between_legs_seconds" in data:
            config.other.delay_between_legs_seconds = float(data["delay_between_legs_seconds"])
        if "on_target_action_on" in data:
            config.other.on_target_action_on = _enum(OnTargetActionOn, data["on_target_action_on"])
        if "on_sl_action_on" in data:
            config.other.on_sl_action_on = _enum(OnSLActionOn, data["on_sl_action_on"])
        if "portfolio_reexec_safety_seconds" in data:
            config.other.portfolio_reexec_safety_seconds = float(data["portfolio_reexec_safety_seconds"])
        if "leg_reexec_safety_seconds" in data:
            config.other.leg_reexec_safety_seconds = float(data["leg_reexec_safety_seconds"])
        if "leg_tgt_monitoring" in data:
            config.other.leg_tgt_monitoring = _enum(MonitoringType, data["leg_tgt_monitoring"])
        if "leg_sl_monitoring" in data:
            config.other.leg_sl_monitoring = _enum(MonitoringType, data["leg_sl_monitoring"])
        if "combined_monitoring" in data:
            config.other.combined_monitoring = _enum(MonitoringType, data["combined_monitoring"])

        if overwrite_legs:
            for leg in config.legs:
                if "target_type" in data:
                    leg.target_type = _enum(TargetSLType, data["target_type"])
                if "target_value" in data:
                    leg.target_value = data["target_value"]
                if "sl_type" in data:
                    leg.sl_type = _enum(TargetSLType, data["sl_type"])
                if "sl_value" in data:
                    leg.sl_value = data["sl_value"]
                if "on_target" in data:
                    leg.on_target = _enum(OnAction, data["on_target"])
                if "on_sl" in data:
                    leg.on_sl = _enum(OnAction, data["on_sl"])
                if "default_lots" in data:
                    leg.lots = int(data["default_lots"])
                if "leg_wait_and_trade" in data and not leg.hedge_required:
                    leg.wait_and_trade = data["leg_wait_and_trade"] or None
                if data.get("dynamic_hedge_enabled"):
                    # mark far OTM buys as needing hedge resolution when tag enables hedge
                    pass
        return config

    def apply_tag_defaults_to_group(self, tag_name: str) -> list[str]:
        """Push group defaults onto every non-active portfolio with this strategy tag."""
        updated: list[str] = []
        with self._lock:
            tag = self.strategies.get(tag_name)
            if not tag:
                raise ValueError(f"Unknown strategy tag {tag_name}")
            for rt in list(self.portfolios.values()):
                if rt.config.strategy_tag != tag_name:
                    continue
                if rt.status in (
                    PortfolioStatus.ACTIVE,
                    PortfolioStatus.EXECUTING,
                    PortfolioStatus.MONITORING,
                ):
                    continue
                cfg = rt.config.model_copy(deep=True)
                cfg = self.apply_group_defaults_to_config(cfg, overwrite_legs=True)
                self.portfolios[cfg.id] = PortfolioRuntime(
                    config=cfg,
                    status=rt.status,
                    legs=[
                        LegRuntime(
                            config=leg,
                            status=LegStatus.IDLE if leg.idle else LegStatus.PENDING,
                        )
                        for leg in cfg.legs
                    ],
                )
                updated.append(cfg.id)
        if updated:
            self.persist()
        return updated

    def clone_portfolio(
        self,
        pid: str,
        *,
        symbol: str | None = None,
        name: str | None = None,
        strategy_tag: str | None = None,
        apply_group_defaults: bool = True,
    ) -> PortfolioRuntime:
        src = self.get_portfolio(pid)
        if not src:
            raise ValueError("Portfolio not found")
        cfg = src.config.model_copy(deep=True)
        from app.models.schemas import _id

        cfg.id = _id()
        cfg.name = name or f"{src.config.name} (clone)"
        if strategy_tag:
            cfg.strategy_tag = strategy_tag
        if symbol and symbol != cfg.symbol:
            cfg.symbol = symbol
            meta = UNDERLYINGS.get(symbol)
            if meta:
                cfg.exchange = meta["exchange"]
            exps = instrument_master.expiries(symbol)
            if not exps:
                try:
                    from app.market.live_instruments import live_instruments

                    if live_instruments.loaded:
                        exps = live_instruments.expiries(symbol)
                except Exception:
                    pass
            if exps:
                cfg.expiry = exps[0]
                for leg in cfg.legs:
                    leg.expiry = cfg.expiry
        return self.create_portfolio(cfg, apply_defaults=apply_group_defaults)

    # ------------------------------------------------------------------ actions
    def enable(self, pid: str) -> PortfolioRuntime:
        rt = self._require(pid)
        cfg = rt.config
        if cfg.entry.execution_mode == PortfolioExecutionMode.MANUAL:
            return self.execute(pid, manual=True)
        rt.status = PortfolioStatus.MONITORING
        self._note(rt, f"Monitoring for {cfg.entry.execution_mode.value}")
        self.persist()
        return rt

    def disable(self, pid: str) -> PortfolioRuntime:
        rt = self._require(pid)
        if rt.status == PortfolioStatus.ACTIVE:
            raise ValueError("Active portfolio — use square-off or mark completed")
        rt.status = PortfolioStatus.DISABLED
        self.persist()
        return rt

    def execute(self, pid: str, manual: bool = False) -> PortfolioRuntime:
        self.require_writable()
        if self._loss_kill_active:
            raise ValueError(
                self._loss_kill_reason
                or "Max-loss kill switch active — clear before Execute"
            )
        with self._lock:
            rt = self._require(pid)
            if "_REX" in rt.config.name and not rt.config.name.endswith("_REX"):
                pass  # allow
            now = self.now()
            # Manual/API Execute always allowed (testing); scheduled runs respect run_on_days
            if not manual and not self._day_allowed(rt.config, now):
                self._note(rt, "Not scheduled to run today", level="err", kind="fail")
                rt.status = PortfolioStatus.FAILED
                self.persist()
                return rt

            if not self._check_gap_conditions(rt):
                rt.status = PortfolioStatus.FAILED
                self._note(rt, "Gap / day-open conditions failed", level="err", kind="fail")
                self.persist()
                return rt

            rt.status = PortfolioStatus.EXECUTING
            rt.started_at = now
            rt.last_execution_time = now
            self._resolve_strikes(rt)
            self._apply_straddle_width(rt)

            if not self._premium_gap_ok(rt):
                rt.status = PortfolioStatus.MONITORING
                self._note(rt, "Premium gap condition not met — monitoring")
                self.persist()
                return rt

            # Combined wait & trade — do not place until combined premium crosses WT level
            if rt.config.extra.combined_wait_and_trade and not rt.config.range_breakout.enabled:
                self._setup_combined_wt(rt)
                if getattr(rt, "_combined_wt", None) is not None:
                    rt.status = PortfolioStatus.MONITORING
                    self._note(rt, 
                        f"Combined W&T armed @ {rt._combined_wt} — waiting before entry"
                    )
                    self.persist()
                    return rt

            # Range breakout setup
            if rt.config.range_breakout.enabled:
                self._setup_range_breakout(rt)
                rt.status = PortfolioStatus.MONITORING
                self._note(rt, "Range breakout armed")
                self.persist()
                return rt

            self._place_entry_legs(rt)
            self.persist()
            return rt

    def square_off(self, pid: str, reason: str = "Manual") -> PortfolioRuntime:
        # Emergency exits allowed even when persist is frozen — still try checkpoint after
        with self._lock:
            rt = self._require(pid)
            self._square_off_portfolio(rt, reason)
            try:
                self.persist()
            except Exception as exc:
                logger.error("Persist after square_off failed: %s", exc)
            return rt

    def mark_completed(self, pid: str) -> PortfolioRuntime:
        from app.core.settings import get_settings

        rt = self._require(pid)
        open_qty = sum(max(0, int(l.filled_qty or 0)) for l in rt.legs if l.status in self._OPENISH)
        if get_settings().is_live and (
            open_qty > 0
            or rt.status
            in (
                PortfolioStatus.ACTIVE,
                PortfolioStatus.EXECUTING,
                PortfolioStatus.MONITORING,
                PortfolioStatus.RECOVERY_REQUIRED,
                PortfolioStatus.WAITING_REENTRY,
            )
        ):
            raise ValueError(
                "Cannot mark completed in LIVE while portfolio still has open risk — SqOff first"
            )
        rt.status = PortfolioStatus.COMPLETED
        rt.completed_at = self.now()
        self._note(rt, "Marked completed — monitoring stopped")
        self.persist()
        return rt

    def reset_portfolio(self, pid: str) -> PortfolioRuntime:
        rt = self._require(pid)
        if rt.status in (PortfolioStatus.ACTIVE, PortfolioStatus.EXECUTING):
            raise ValueError("Cannot reset active portfolio")
        cfg = rt.config
        new_rt = PortfolioRuntime(config=cfg, status=PortfolioStatus.DISABLED)
        new_rt.legs = [
            LegRuntime(config=leg, status=LegStatus.IDLE if leg.idle else LegStatus.PENDING)
            for leg in cfg.legs
        ]
        self.portfolios[pid] = new_rt
        self._refresh_values(new_rt)
        self._note(new_rt, "Portfolio reset")
        self.persist()
        return new_rt

    def strategy_square_off(self, tag: str) -> list[str]:
        done = []
        with self._lock:
            for rt in self.portfolios.values():
                if rt.config.strategy_tag == tag and rt.status in (
                    PortfolioStatus.ACTIVE,
                    PortfolioStatus.EXECUTING,
                    PortfolioStatus.MONITORING,
                ):
                    self._square_off_portfolio(rt, f"Strategy SqOff ({tag})")
                    done.append(rt.config.id)
        if done:
            self.persist()
        return done

    def user_square_off(self, user_id: str = "SIMULATOR") -> list[str]:
        # Simulator has single user — sqoff all MIS (and NRML if configured)
        done = []
        with self._lock:
            for rt in list(self.portfolios.values()):
                if rt.status in (PortfolioStatus.ACTIVE, PortfolioStatus.EXECUTING):
                    self._square_off_portfolio(rt, f"User SqOff ({user_id})")
                    done.append(rt.config.id)
        if done:
            self.persist()
        return done

    def part_entry_exit(self, portfolio_id: str, leg_id: Optional[int], value: str, action: str) -> PortfolioRuntime:
        with self._lock:
            rt = self._require(portfolio_id)
            legs = rt.legs if leg_id is None else [l for l in rt.legs if l.config.id == leg_id]
            lot_size = instrument_master.lot_size(rt.config.symbol)
            for leg in legs:
                if action == "entry":
                    # Allow add-qty on open legs, or (re)enter pending/idle
                    if leg.status not in (
                        LegStatus.OPEN,
                        LegStatus.PARTIAL,
                        LegStatus.PENDING,
                        LegStatus.IDLE,
                    ):
                        continue
                else:
                    if leg.status not in (LegStatus.OPEN, LegStatus.PARTIAL):
                        continue
                qty = self._calc_part_qty(leg, value, action, lot_size)
                if qty <= 0:
                    continue
                if action == "exit":
                    self._exit_leg(rt, leg, qty=qty, reason="PartExit")
                else:
                    self._enter_leg(rt, leg, qty_override=qty, part_entry=True)
            # Auto-commit adjusted qty so Tgt/SL math tracks the real book
            self._sync_lots_to_filled(rt)
            self.persist()
            return rt

    def _sync_lots_to_filled(self, rt: PortfolioRuntime) -> None:
        """Align leg.config.lots (used by value/Greeks/monetary Tgt-SL math) to
        the actually filled qty, and re-baseline the combined entry premium to
        the adjusted book's average entries."""
        lot = max(1, int(instrument_master.lot_size(rt.config.symbol) or 1))
        changed = []
        entry_cp = 0.0
        entry_legs = 0
        for leg in rt.legs:
            if leg.status in (LegStatus.OPEN, LegStatus.PARTIAL) and leg.filled_qty:
                new_lots = max(1, round(leg.filled_qty / lot))
                if new_lots != leg.config.lots:
                    changed.append(f"L{leg.config.id} {leg.config.lots}→{new_lots} lots")
                    leg.config.lots = new_lots
            if (
                leg.status in (LegStatus.OPEN, LegStatus.PARTIAL)
                and leg.avg_entry_price
            ):
                entry_cp += signed_premium(
                    leg.config.transaction.value, leg.avg_entry_price, 1
                )
                entry_legs += 1
        if entry_legs and rt.status in (
            PortfolioStatus.ACTIVE,
            PortfolioStatus.EXECUTING,
            PortfolioStatus.MONITORING,
        ):
            rt.entry_combined_premium = round(entry_cp, 2)
        if changed:
            self._note(rt, "Adjusted qty saved: " + ", ".join(changed))
        self._refresh_values(rt)

    def sync_adjusted_qty(self, pid: str) -> PortfolioRuntime:
        """Save Adjust — commit adjusted quantities into the running config."""
        with self._lock:
            rt = self._require(pid)
            self._sync_lots_to_filled(rt)
            self.persist()
            return rt

    def reexecute(self, pid: str) -> PortfolioRuntime:
        """Clone the portfolio and execute the clone — never disturbs the source book.

        The running/completed original keeps its legs, fills, and PnL. A fresh
        copy named <name>_RE<n> is created and punched immediately.
        """
        import re as _re

        with self._lock:
            rt = self._require(pid)
            base = _re.sub(r"(?: \(clone\))?(_RE\d+)?$", "", rt.config.name or "Portfolio")
            existing = {p.config.name for p in self.portfolios.values()}
            n = 1
            while f"{base}_RE{n}" in existing:
                n += 1
            new_name = f"{base}_RE{n}"
        new_rt = self.clone_portfolio(pid, name=new_name, apply_group_defaults=False)
        return self.execute(new_rt.config.id, manual=True)

    def add_leg_running(self, pid: str, leg_cfg: "LegConfig", *, enter: bool = True) -> PortfolioRuntime:
        """Append a leg to a live portfolio and optionally enter it now."""
        with self._lock:
            rt = self._require(pid)
            if rt.status not in (
                PortfolioStatus.ACTIVE,
                PortfolioStatus.EXECUTING,
                PortfolioStatus.MONITORING,
                PortfolioStatus.DISABLED,
            ):
                raise ValueError("Can only add legs to active/disabled portfolios")
            new_id = max((l.config.id for l in rt.legs), default=0) + 1
            leg_cfg.id = new_id
            if not leg_cfg.expiry:
                leg_cfg.expiry = rt.config.expiry
            if not leg_cfg.lots:
                leg_cfg.lots = rt.config.default_lots
            rt.config.legs.append(leg_cfg)
            leg = LegRuntime(
                config=leg_cfg,
                status=LegStatus.IDLE if leg_cfg.idle else LegStatus.PENDING,
            )
            rt.legs.append(leg)
            if enter and not leg_cfg.idle and rt.status in (
                PortfolioStatus.ACTIVE,
                PortfolioStatus.EXECUTING,
                PortfolioStatus.MONITORING,
            ):
                self._resolve_leg_strike(rt, leg)
                self._enter_leg(rt, leg)
            self._note(rt, f"Added leg {new_id} {leg_cfg.transaction.value} {leg_cfg.option_type.value}")
            self._sync_lots_to_filled(rt)
            self.persist()
            return rt

    def delete_leg_running(self, pid: str, leg_id: int, *, exit_first: bool = True) -> PortfolioRuntime:
        """Exit (optional) and remove a leg from a running portfolio."""
        with self._lock:
            rt = self._require(pid)
            leg = next((l for l in rt.legs if l.config.id == leg_id), None)
            if not leg:
                raise ValueError(f"Leg {leg_id} not found")
            if exit_first and leg.status in (LegStatus.OPEN, LegStatus.PARTIAL):
                self._exit_leg(rt, leg, reason="DeleteLeg")
            rt.legs = [l for l in rt.legs if l.config.id != leg_id]
            rt.config.legs = [c for c in rt.config.legs if c.id != leg_id]
            # re-number kept for display stability — keep original ids
            self._note(rt, f"Deleted leg {leg_id}")
            self._sync_lots_to_filled(rt)
            self.persist()
            return rt

    def apply_predefined(self, pid: str, strategy_name: str) -> PortfolioRuntime:
        from app.core.enums import PredefinedStrategy

        rt = self._require(pid)
        strategy = PredefinedStrategy(strategy_name)
        rt.config.predefined_strategy = strategy
        rt.config.legs = build_strategy_legs(strategy, rt.config.default_lots)
        for i, leg in enumerate(rt.config.legs, start=1):
            leg.id = i
            leg.expiry = rt.config.expiry
        rt.legs = [
            LegRuntime(config=leg, status=LegStatus.IDLE if leg.idle else LegStatus.PENDING)
            for leg in rt.config.legs
        ]
        self._refresh_values(rt)
        self.persist()
        return rt

    # ------------------------------------------------------------------ monitor loop
    _last_persist_mono = 0.0
    _last_seen_ist_date: Optional[date] = None

    def _monitor_loop(self) -> None:
        while self._running:
            try:
                self._drain_scheduled()
                with self._lock:
                    self._poll_orphan_fills()
                    portfolio_ids = [rt.config.id for rt in self.portfolios.values()]
                for pid in portfolio_ids:
                    with self._lock:
                        rt = self.portfolios.get(pid)
                        if not rt:
                            continue
                        try:
                            self._poll_pending_fills(rt)
                            self._tick_portfolio(rt)
                            self._watch_book_changes(rt)
                        except Exception as exc:
                            logger.exception("tick error %s: %s", pid, exc)
                            self._note(rt, f"Error: {exc}", level="err")
                flat_reason = None
                with self._lock:
                    self._tick_strategy_limits()
                    flat_reason = self._tick_user_limits()
                    self._tick_day_rollover()
                if flat_reason:
                    try:
                        self.account_flat_emergency(flat_reason)
                    except Exception as exc:
                        logger.exception("max_loss account_flat failed: %s", exc)
                self._record_pnl_tick()
                self._record_dashboard_snapshot()
                # Continuous memory: snapshot the live book every ~15s so a
                # crash/deploy never loses fills, PnL baselines, or Tgt/SL state
                if time.monotonic() - self._last_persist_mono > 15.0:
                    self._last_persist_mono = time.monotonic()
                    try:
                        self.persist()
                    except Exception as exc:
                        logger.error("Periodic persist failed (fail-closed): %s", exc)
            except Exception:
                logger.exception("monitor loop error")
            time.sleep(0.35)

    def _schedule(self, delay_sec: float, kind: str, portfolio_id: str, **payload) -> None:
        """Queue a delayed action — never sleep under the risk lock."""
        self._scheduled.append(
            {
                "due_mono": time.monotonic() + max(0.0, float(delay_sec)),
                "kind": kind,
                "portfolio_id": portfolio_id,
                **payload,
            }
        )

    def _drain_scheduled(self) -> None:
        now = time.monotonic()
        due: list[dict] = []
        with self._lock:
            keep: list[dict] = []
            for item in self._scheduled:
                if float(item.get("due_mono") or 0) <= now:
                    due.append(item)
                else:
                    keep.append(item)
            self._scheduled = keep
        for item in due:
            with self._lock:
                try:
                    self._run_scheduled(item)
                except Exception as exc:
                    logger.exception("scheduled %s failed: %s", item.get("kind"), exc)

    def _run_scheduled(self, item: dict) -> None:
        kind = item.get("kind")
        pid = item.get("portfolio_id")
        rt = self.portfolios.get(pid) if pid else None
        if not rt:
            return
        if kind == "entry_continue":
            self._continue_entry_job(rt)
            return
        if kind == "sl_confirm":
            leg_id = item.get("leg_id")
            for leg in rt.legs:
                if leg.config.id == leg_id:
                    leg.sl_confirm_after = None
                    price = self._leg_price(rt, leg)
                    if self._leg_sl_hit(rt, leg, price) and self._live_risk_armed():
                        self._handle_leg_action(
                            rt, leg, is_target=False, trailing=leg.trailed_sl is not None
                        )
                    break
            return
        if kind == "execute_leg":
            if not self._new_risk_allowed():
                return
            lid = item.get("leg_id")
            for l in rt.legs:
                if l.config.id == lid and l.status in (LegStatus.IDLE, LegStatus.PENDING):
                    self._resolve_leg_strike(rt, l)
                    self._enter_leg(rt, l)
            return
        if kind == "execute_other_portfolio":
            if not self._new_risk_allowed():
                return
            name = item.get("name")
            if name:
                for other in self.portfolios.values():
                    if other.config.name == name and other.status == PortfolioStatus.DISABLED:
                        self.execute(other.config.id, manual=True)
            return
        if kind == "reexecute_leg":
            if not self._new_risk_allowed():
                return
            leg_id = item.get("leg_id")
            for leg in rt.legs:
                if leg.config.id == leg_id:
                    new_leg = self._clone_leg(rt, leg)
                    self._resolve_leg_strike(rt, new_leg)
                    self._enter_leg(rt, new_leg)
                    break
            return
        if kind == "combined_sl_confirm":
            if self._live_risk_armed():
                self._monitor_combined_tgt_sl(rt, sl_confirmed=True)
            return
        if kind == "sqoff_leg":
            leg_id = item.get("leg_id")
            reason = item.get("reason") or "SqOff"
            for leg in rt.legs:
                if leg.config.id == leg_id and leg.status in (LegStatus.OPEN, LegStatus.PARTIAL):
                    self._exit_leg(rt, leg, reason=reason)
            return
        if kind == "reexecute_portfolio":
            # Count already incremented when scheduled — run body with delay skipped
            reason = item.get("reason") or "ReExecute"
            at_entry = bool(item.get("at_entry_price"))
            cfg = rt.config
            new_cfg = copy.deepcopy(cfg)
            new_cfg.id = __import__("uuid").uuid4().hex[:12]
            base = (
                cfg.original_name
                if hasattr(cfg, "original_name") and cfg.original_name
                else cfg.name.split("_REX")[0]
            )
            new_cfg.name = f"{base}_REX{rt.reexecute_count}"
            new_rt = self.create_portfolio(new_cfg)
            new_rt.original_name = base
            new_rt.reexecute_count = rt.reexecute_count
            if at_entry and rt.entry_combined_premium is not None:
                new_rt.config.entry.execution_mode = PortfolioExecutionMode.COMBINED_PREMIUM
                new_rt.config.entry.entry_price = rt.entry_combined_premium
                new_rt.status = PortfolioStatus.MONITORING
                self._note(
                    new_rt,
                    f"ReExec at entry price {rt.entry_combined_premium} ({reason})",
                )
            else:
                self.execute(new_rt.config.id, manual=True)
                self._note(new_rt, f"ReExecuted from {cfg.name} ({reason})")
            return

    def watch_orphan_order(self, order: Order) -> None:
        """Track chain/position fire-and-forget orders until fill/reject."""
        with self._lock:
            if order.client_order_id and order.app_order_id:
                self._client_order_index[order.client_order_id] = str(order.app_order_id)
            self._orphan_fills.append(
                {
                    "order_id": str(order.app_order_id or order.id),
                    "client_order_id": order.client_order_id or order.id,
                    "since": time.monotonic(),
                    "symbol": order.trading_symbol,
                }
            )

    def _poll_orphan_fills(self) -> None:
        if not self._orphan_fills:
            return
        remaining: list[dict] = []
        for item in self._orphan_fills:
            oid = item.get("order_id")
            if not oid:
                continue
            try:
                order = broker.get_order(str(oid))
            except Exception:
                remaining.append(item)
                continue
            if order is None:
                remaining.append(item)
                continue
            status = getattr(order.status, "value", str(order.status))
            if status in ("COMPLETE", "REJECTED", "CANCELLED") or (
                status == "PARTIAL" and (order.filled_qty or 0) > 0
            ):
                try:
                    from app.engine.activity import record_event

                    record_event(
                        level="ok" if status == "COMPLETE" else "warn",
                        kind="fill",
                        text=f"Orphan order {oid} → {status} ({item.get('symbol')})",
                        details={
                            "order_id": oid,
                            "status": status,
                            "filled_qty": order.filled_qty,
                            "avg_price": order.avg_price,
                            "symbol": item.get("symbol"),
                        },
                    )
                except Exception:
                    pass
                continue
            if time.monotonic() - float(item.get("since") or time.monotonic()) > 600:
                continue
            remaining.append(item)
        self._orphan_fills = remaining

    def _live_risk_armed(self) -> bool:
        """Fail-closed: new risk + auto exits only when feed is LIVE (or SIM)."""
        try:
            from app.brokers.desk_health import is_live_armed

            return is_live_armed()
        except Exception:
            from app.core.settings import get_settings

            return not get_settings().is_live

    def _new_risk_allowed(self) -> bool:
        """Entries / re-entries blocked by feed freeze or max-loss kill switch."""
        return self._live_risk_armed() and not self._loss_kill_active

    def _track_broker_order(self, leg: LegRuntime, order: Order) -> None:
        client_key = order.client_order_id or order.id
        app_id = order.app_order_id or (
            order.id if order.app_order_id or (order.client_order_id and order.id != order.client_order_id) else None
        )
        if client_key and app_id:
            leg.broker_orders[client_key] = str(app_id)
            self._client_order_index[client_key] = str(app_id)
        oid = order.app_order_id or order.id
        if oid and oid not in leg.order_ids:
            leg.order_ids.append(str(oid))

    def _already_placed(self, client_key: str) -> bool:
        if not client_key:
            return False
        mapped = self._client_order_index.get(client_key)
        if mapped and mapped not in ("PENDING", "pending"):
            return True
        return False

    def _call_without_engine_lock(self, fn, *args, **kwargs):
        """Run broker I/O without holding the engine RLock (CPython RLock)."""
        depth = 0
        while getattr(self._lock, "_is_owned", lambda: False)():
            self._lock.release()
            depth += 1
        try:
            return fn(*args, **kwargs)
        finally:
            for _ in range(depth):
                self._lock.acquire()

    def _submit_broker_order(
        self,
        rt: PortfolioRuntime,
        leg: LegRuntime,
        order: Order,
        *,
        intent: str,
        slice_idx: int = 0,
    ) -> Order:
        """Place with deterministic idempotency key; LIVE never blocks on fill under the lock."""
        from app.core.settings import get_settings
        from app.engine.order_ids import make_client_order_id

        gen = int(getattr(leg, "order_generation", 0) or 0)
        client_key = make_client_order_id(
            portfolio_id=rt.config.id,
            leg_id=int(leg.config.id),
            intent=intent,
            slice_idx=slice_idx,
            generation=gen,
        )
        order.client_order_id = client_key
        order.id = client_key

        existing = self._client_order_index.get(client_key)
        if existing and existing not in ("PENDING", "pending"):
            try:
                prior = self._call_without_engine_lock(broker.get_order, str(existing))
                if prior is not None:
                    leg.notes.append(f"Idempotent reuse {client_key}→{existing}")
                    return prior
            except Exception:
                pass
            leg.notes.append(f"Skip duplicate client_order_id={client_key}→{existing}")
            order.status = __import__(
                "app.core.enums", fromlist=["OrderStatus"]
            ).OrderStatus.OPEN
            order.app_order_id = str(existing)
            order.id = str(existing)
            order.message = "Duplicate suppressed — prior AppOrderID"
            return order

        # Persist intent key before network call so crash/retry keeps the same key
        self.require_writable()
        leg.broker_orders[client_key] = "PENDING"
        self._client_order_index[client_key] = "PENDING"
        self.persist()

        is_live = bool(get_settings().is_live)
        def _place():
            try:
                return broker.place_order(order, wait_fill=not is_live)
            except TypeError:
                return broker.place_order(order)

        filled = self._call_without_engine_lock(_place)
        self._track_broker_order(leg, filled)
        if filled.app_order_id or (
            filled.client_order_id and filled.id != filled.client_order_id
        ):
            app_id = filled.app_order_id or filled.id
            leg.broker_orders[client_key] = str(app_id)
            self._client_order_index[client_key] = str(app_id)
        elif getattr(filled.status, "value", str(filled.status)) == "REJECTED":
            leg.broker_orders.pop(client_key, None)
            self._client_order_index.pop(client_key, None)
        return filled

    def _attach_pending_fill(
        self,
        leg: LegRuntime,
        order: Order,
        *,
        is_exit: bool,
        intended_qty: int,
    ) -> None:
        entry = {
            "order_id": str(order.app_order_id or order.id),
            "client_order_id": order.client_order_id or order.id,
            "is_exit": bool(is_exit),
            "qty": int(intended_qty),
            "filled_qty": int(order.filled_qty or 0),
            "avg_price": order.avg_price,
            "since": time.monotonic(),
        }
        # Replace existing watcher for same order
        leg.pending_fills = [
            p for p in (leg.pending_fills or []) if p.get("order_id") != entry["order_id"]
        ]
        leg.pending_fills.append(entry)

    def _poll_pending_fills(self, rt: PortfolioRuntime) -> None:
        """Continue polling OPEN fills after the initial place window."""
        for leg in rt.legs:
            pending = list(leg.pending_fills or [])
            if not pending:
                continue
            remaining: list[dict] = []
            for item in pending:
                oid = item.get("order_id")
                if not oid:
                    continue
                try:
                    order = broker.get_order(str(oid))
                except Exception:
                    remaining.append(item)
                    continue
                if order is None:
                    # Try refresh from broker history if supported
                    try:
                        refresh = getattr(broker, "refresh_order", None)
                        if callable(refresh):
                            order = refresh(str(oid))
                    except Exception:
                        order = None
                if order is None:
                    remaining.append(item)
                    continue
                status = getattr(order.status, "value", str(order.status))
                got = int(order.filled_qty or 0)
                if status == "COMPLETE" or (status == "PARTIAL" and got > 0):
                    if got <= 0 and status == "COMPLETE":
                        got = int(order.qty or item.get("qty") or 0)
                    avg = float(order.avg_price or 0)
                    if item.get("is_exit"):
                        self._apply_pending_exit_fill(rt, leg, got, avg, order)
                    else:
                        self._apply_pending_entry_fill(rt, leg, got, avg, order)
                    continue
                if status in ("REJECTED", "CANCELLED"):
                    leg.notes.append(f"Pending fill {status}: {order.message}")
                    if not item.get("is_exit") and (leg.filled_qty or 0) <= 0:
                        leg.status = LegStatus.REJECTED
                    continue
                # Still OPEN — escalate after 10 min (never silent drop)
                if time.monotonic() - float(item.get("since") or time.monotonic()) > 600:
                    leg.notes.append(f"Fill watcher timeout {oid} after 10m — parked")
                    rt.status = PortfolioStatus.RECOVERY_REQUIRED
                    try:
                        from app.engine.activity import record_event

                        record_event(
                            level="err",
                            kind="fill_timeout",
                            text=(
                                f"Fill watcher timeout for {oid} on {rt.config.name} "
                                f"leg {leg.config.id} — RecoveryRequired"
                            ),
                            details={
                                "portfolio_id": rt.config.id,
                                "leg_id": leg.config.id,
                                "order_id": oid,
                                "symbol": leg.trading_symbol,
                            },
                        )
                    except Exception:
                        pass
                    # Keep watching — do not drop; operator/reconcile must resolve
                    remaining.append(item)
                    continue
                remaining.append(item)
            leg.pending_fills = remaining

    def _apply_pending_entry_fill(
        self, rt: PortfolioRuntime, leg: LegRuntime, got: int, avg: float, order: Order
    ) -> None:
        if got <= 0:
            return
        if leg.avg_entry_price and leg.filled_qty:
            total = int(leg.filled_qty) + got
            leg.avg_entry_price = ((leg.avg_entry_price * leg.filled_qty) + avg * got) / total
            leg.filled_qty = total
            leg.qty = total
        else:
            leg.avg_entry_price = avg
            if leg.original_avg_entry_price is None:
                leg.original_avg_entry_price = avg
            leg.filled_qty = got
            leg.qty = got
        leg.entry_time = leg.entry_time or self.now()
        leg.status = LegStatus.OPEN
        leg.remaining_qty = 0
        self._set_leg_tgt_sl(rt, leg)
        self._track_broker_order(leg, order)
        leg.notes.append(f"Fill watcher entry @ {leg.avg_entry_price} qty={got}")
        if rt.status in (PortfolioStatus.EXECUTING, PortfolioStatus.MONITORING):
            rt.status = PortfolioStatus.ACTIVE

    def _apply_pending_exit_fill(
        self, rt: PortfolioRuntime, leg: LegRuntime, got: int, avg: float, order: Order
    ) -> None:
        if got <= 0:
            return
        rem = max(0, int(leg.filled_qty or 0) - got)
        leg.exit_price = avg
        leg.exit_time = self.now()
        self._track_broker_order(leg, order)
        if rem <= 0:
            leg.filled_qty = 0
            leg.status = LegStatus.COMPLETED
            leg.notes.append(f"Fill watcher exit @ {avg}")
        else:
            leg.filled_qty = rem
            leg.qty = rem
            leg.status = LegStatus.PARTIAL
            leg.notes.append(f"Fill watcher partial exit {got} @ {avg}")

    def _record_dashboard_snapshot(self, *, force: bool = False) -> None:
        """Save all running parameters and complete books once per IST minute."""
        captured = self.now()
        minute_key = captured.strftime("%Y-%m-%dT%H:%M")
        if not force and minute_key == self._last_dashboard_minute:
            return
        try:
            capture_errors: list[str] = []
            try:
                orders = [o.model_dump(mode="json") for o in broker.list_orders()]
            except Exception as exc:
                orders = []
                capture_errors.append(f"orders: {exc}")
            try:
                positions = [p.model_dump(mode="json") for p in broker.list_positions()]
            except Exception as exc:
                positions = []
                capture_errors.append(f"positions: {exc}")
            with self._lock:
                portfolios = [
                    rt.model_dump(mode="json") for rt in self.portfolios.values()
                ]
                users = [u.model_dump(mode="json") for u in self.users.values()]
                tags = [t.model_dump(mode="json") for t in self.strategies.values()]
            from app.brokers.runtime import broker_status
            from app.storage.dashboard_store import save_minute_snapshot

            try:
                status = broker_status()
            except Exception as exc:
                status = {"trading_mode": "UNKNOWN", "error": str(exc)}
                capture_errors.append(f"broker_status: {exc}")
            save_minute_snapshot(
                captured,
                {
                    "version": 1,
                    "captured_at": captured.isoformat(timespec="seconds"),
                    "trading_mode": status.get("trading_mode", "SIM"),
                    "broker": status,
                    "portfolios": portfolios,
                    "orders": orders,
                    "positions": positions,
                    "strategy_tags": tags,
                    "users": users,
                    "capture_errors": capture_errors,
                },
            )
            self._last_dashboard_minute = minute_key
        except Exception as exc:
            # Leave the key unchanged so the next monitor tick retries.
            logger.warning("Dashboard minute snapshot failed: %s", exc)

    def _tick_day_rollover(self) -> None:
        """Once per new IST day: close expired contracts, complete emptied books.

        Positional portfolios carry across days (sqoff-time already skips them);
        expired legs are settled by the exchange and must not be carried.
        """
        today = self.now().date()
        if self._last_seen_ist_date == today:
            return
        first_run = self._last_seen_ist_date is None
        self._last_seen_ist_date = today
        if first_run:
            return
        for rt in self.portfolios.values():
            if not self._sweep_expired_legs(rt):
                continue
            still_open = any(l.status in self._OPENISH for l in rt.legs)
            if not still_open and rt.status in (
                PortfolioStatus.ACTIVE,
                PortfolioStatus.EXECUTING,
                PortfolioStatus.MONITORING,
            ):
                rt.status = PortfolioStatus.COMPLETED
                rt.completed_at = self.now()
                self._note(rt, "Day rollover — all contracts expired, book closed")

    _PNL_SESSION_START = dtime(9, 15)
    _PNL_SESSION_END = dtime(15, 40)
    _pnl_last_sample = 0.0

    def _record_pnl_tick(self) -> None:
        """Server-side MTM memory: append broker Net PnL every ~3s during session.

        Survives browser refresh/deploys — the UI hydrates the chart from disk.
        """
        now_mono = time.monotonic()
        if now_mono - self._pnl_last_sample < 3.0:
            return
        ist = now_ist()
        t = ist.time()
        if t < self._PNL_SESSION_START or t > self._PNL_SESSION_END:
            return
        self._pnl_last_sample = now_mono
        try:
            positions = broker.list_positions()
            pnl = round(sum(float(p.pnl or 0) for p in positions), 2)
            if not positions:
                return
            from app.storage.portfolio_store import append_pnl_tick

            append_pnl_tick(
                ist.strftime("%Y-%m-%d"),
                {
                    "t": ist.isoformat(timespec="seconds"),
                    "ts": int(time.time() * 1000),
                    "minute": round(t.hour * 60 + t.minute + t.second / 60.0, 3),
                    "pnl": pnl,
                },
            )
        except Exception as exc:
            logger.debug("pnl tick failed: %s", exc)

    def _tick_portfolio(self, rt: PortfolioRuntime) -> None:
        if rt.status in (
            PortfolioStatus.DISABLED,
            PortfolioStatus.DRAFT,
            PortfolioStatus.COMPLETED,
            PortfolioStatus.SQUARED_OFF,
            PortfolioStatus.FAILED,
            PortfolioStatus.RECOVERY_REQUIRED,
        ):
            # Still refresh marks on recovery books so the desk can see live PnL
            if rt.status == PortfolioStatus.RECOVERY_REQUIRED:
                self._refresh_values(rt)
            return

        now = self.now()
        cfg = rt.config
        self._refresh_values(rt)

        # Continue multi-leg entry without sleeping under the lock
        if getattr(rt, "_entry_job", None):
            job = rt._entry_job  # type: ignore
            if float(job.get("due_mono") or 0) <= time.monotonic():
                if self._new_risk_allowed():
                    self._continue_entry_job(rt)
                # else: wait until armed / kill cleared
            # Still allow session sqoff while entry is queued
        # Fail-closed: when LIVE feed is not healthy, freeze new risk + auto exits.
        # Session SqOff time still fires (risk reduction). Manual API SqOff uses interactive gate.
        # Max-loss kill blocks new entries/re-entries but keeps protective tgt/SL exits.
        armed = self._live_risk_armed()
        allow_new = self._new_risk_allowed()

        # SqOff time (IST via self.now()). Do not instant-kill portfolios that were
        # manually fired at/after sqoff today — needed for SIM / after-hours testing.
        if cfg.sqoff_time and cfg.sqoff_time not in (dtime(0, 0), dtime(23, 59, 59)):
            if now.time() >= cfg.sqoff_time and rt.status in (
                PortfolioStatus.ACTIVE,
                PortfolioStatus.EXECUTING,
                PortfolioStatus.MONITORING,
            ):
                positional_hold = cfg.positional and not (
                    cfg.expiry and now.date() >= cfg.expiry
                )
                started = rt.started_at
                after_hours_entry = bool(
                    started
                    and started.date() == now.date()
                    and started.time() >= cfg.sqoff_time
                )
                if not positional_hold and not after_hours_entry:
                    # Under FROZEN: only flatten if interactive session is up; else park+alert
                    if not armed:
                        try:
                            from app.brokers.desk_health import interactive_ok_for_emergency

                            can_exit = interactive_ok_for_emergency()
                        except Exception:
                            can_exit = False
                        if not can_exit:
                            if rt.status != PortfolioStatus.RECOVERY_REQUIRED:
                                rt.status = PortfolioStatus.RECOVERY_REQUIRED
                                self._note(
                                    rt,
                                    "SqOff time while FROZEN and interactive down — parked",
                                    level="err",
                                    kind="park",
                                )
                                try:
                                    from app.engine.activity import record_event

                                    record_event(
                                        level="err",
                                        kind="sqoff_blocked",
                                        text=(
                                            f"EOD SqOff blocked for {rt.config.name} — "
                                            "desk FROZEN, no interactive session"
                                        ),
                                        details={"portfolio_id": rt.config.id},
                                    )
                                except Exception:
                                    pass
                            return
                    self._square_off_portfolio(rt, "SqOff Time")
                    return

        if not armed:
            # Keep marks fresh; skip entries / re-entries / tgt-SL auto exits
            return

        if rt.status == PortfolioStatus.MONITORING:
            if allow_new:
                self._tick_monitoring_entry(rt, now)
            return

        if rt.status in (PortfolioStatus.ACTIVE, PortfolioStatus.EXECUTING):
            # pending wait & trade / range / start time legs (blocked by kill switch)
            if allow_new:
                for leg in rt.legs:
                    if leg.status == LegStatus.WAIT_AND_TRADE:
                        self._check_wait_and_trade(rt, leg)
                    elif leg.status == LegStatus.RANGE_BREAKOUT:
                        self._check_range_breakout(rt, leg)
                    elif leg.status == LegStatus.IDLE and leg.config.start_time:
                        if now.time() >= leg.config.start_time:
                            self._enter_leg(rt, leg)
                    elif leg.status == LegStatus.REENTRY_WAITING:
                        if self._monitor_due(
                            rt.config.id,
                            f"reentry:{leg.config.id}",
                            cfg.other.reentry.monitoring_type,
                            cfg.other.reentry.minute_or_interval,
                            now,
                        ):
                            self._check_reentry(rt, leg)

            # targets / SL
            target_due = self._monitor_due(
                rt.config.id,
                "leg_target",
                cfg.other.leg_tgt_monitoring,
                cfg.other.leg_tgt_minute_or_interval,
                now,
            )
            sl_due = self._monitor_due(
                rt.config.id,
                "leg_sl",
                cfg.other.leg_sl_monitoring,
                cfg.other.leg_sl_minute_or_interval,
                now,
            )
            self._monitor_leg_tgt_sl(
                rt, check_target=target_due, check_sl=sl_due
            )
            if self._monitor_due(
                rt.config.id,
                "combined",
                cfg.other.combined_monitoring,
                cfg.other.combined_minute_or_interval,
                now,
            ):
                self._monitor_combined_tgt_sl(rt)
            self._monitor_ce_pe_pnl(rt)

            # all legs done?
            open_legs = [l for l in rt.legs if l.status in (LegStatus.OPEN, LegStatus.PARTIAL, LegStatus.WAIT_AND_TRADE, LegStatus.RANGE_BREAKOUT, LegStatus.REENTRY_WAITING, LegStatus.PENDING)]
            if not open_legs and any(l.status == LegStatus.COMPLETED for l in rt.legs):
                if cfg.exit.on_complete_reexecute:
                    self._reexecute_portfolio(rt, "OnComplete")
                else:
                    rt.status = PortfolioStatus.COMPLETED
                    rt.completed_at = now
                    self._note(rt, "Portfolio completed")

    def _monitor_due(
        self,
        portfolio_id: str,
        channel: str,
        monitoring: MonitoringType,
        interval_minutes: int,
        now: datetime,
    ) -> bool:
        """Honor Realtime, MinuteClose and N-minute monitoring UI settings."""
        if monitoring == MonitoringType.REALTIME:
            return True
        key = (portfolio_id, channel)
        if monitoring == MonitoringType.MINUTE_CLOSE:
            minute_key = now.strftime("%Y-%m-%dT%H:%M")
            previous = self._monitor_marks.get(key)
            self._monitor_marks[key] = minute_key
            # The first observation arms the channel; the next minute is the
            # first genuinely closed minute.
            return previous is not None and previous != minute_key
        interval_seconds = max(1, int(interval_minutes or 1)) * 60
        stamp = now.timestamp()
        previous = self._monitor_marks.get(key)
        if isinstance(previous, (int, float)) and stamp - previous < interval_seconds:
            return False
        self._monitor_marks[key] = stamp
        return True

    def _tick_monitoring_entry(self, rt: PortfolioRuntime, now: datetime) -> None:
        cfg = rt.config
        mode = cfg.entry.execution_mode
        t = now.time()

        # Gate new auto entries by run_on_days only — do not fail; wait for an allowed day.
        # Active portfolios are handled elsewhere and must not be failed on day change.
        if not self._day_allowed(cfg, now):
            return

        if cfg.start_time and t < cfg.start_time:
            return
        if cfg.end_time and t > cfg.end_time:
            rt.status = PortfolioStatus.FAILED
            self._note(rt, "End time reached without entry", level="err", kind="fail")
            return

        # Combined Wait & Trade — exclusive gate while armed
        if getattr(rt, "_combined_wt", None) is not None and cfg.extra.combined_wait_and_trade:
            if self._combined_wt_ready(rt):
                self._note(rt, f"Combined W&T hit @ {rt._combined_wt}")
                rt._combined_wt = None  # type: ignore
                self._place_entry_legs(rt)
            return

        if cfg.range_breakout.enabled and cfg.range_breakout.range_end_time:
            if t < cfg.range_breakout.range_end_time:
                return
            # arm breakout levels
            for leg in rt.legs:
                if leg.status == LegStatus.RANGE_BREAKOUT and leg.trading_symbol:
                    h, l = market_data.get_leg_range(leg.trading_symbol)
                    buf_val, buf_kind = parse_value(cfg.range_breakout.range_buffer)
                    buf = 0.0
                    if buf_val is not None:
                        buf = (h * buf_val / 100.0) if buf_kind == "percent" else buf_val
                    leg.range_high = h + buf
                    leg.range_low = max(0.05, l - buf)
                    if leg.config.id in cfg.range_breakout.breakout_not_req_legs or leg.config.breakout_not_required:
                        self._enter_leg(rt, leg)
            return

        if mode == PortfolioExecutionMode.START_TIME:
            if cfg.start_time is None or t >= cfg.start_time:
                if self._premium_gap_ok(rt):
                    self._place_entry_legs(rt)
            return

        if mode == PortfolioExecutionMode.COMBINED_PREMIUM:
            self._refresh_values(rt)
            entry = cfg.entry.entry_price
            if entry is None:
                return
            cp = rt.value_per_lot if cfg.tgt_sl_on_per_lot else rt.value_all_lots
            if cp is None:
                return
            # better price: for credit (negative) more negative is better; for debit lower is better
            if self._premium_better_or_equal(cp, entry):
                self._place_entry_legs(rt)
            return

        if mode == PortfolioExecutionMode.COMBINED_PREMIUM_CROSSOVER:
            self._refresh_values(rt)
            entry = cfg.entry.entry_price
            cp = rt.value_per_lot if cfg.tgt_sl_on_per_lot else rt.value_all_lots
            if entry is None or cp is None:
                return
            prev = getattr(rt, "_prev_cp", None)
            rt._prev_cp = cp  # type: ignore
            if prev is not None and self._crossed(prev, cp, entry):
                self._place_entry_legs(rt)
            return

        if mode == PortfolioExecutionMode.UNDERLYING_LEVEL:
            level = cfg.entry.underlying_level or cfg.entry.entry_price
            if level is None or rt.underlying_price is None:
                return
            prev = getattr(rt, "_prev_ul", None)
            rt._prev_ul = rt.underlying_price  # type: ignore
            if prev is not None and self._crossed(prev, rt.underlying_price, level):
                self._place_entry_legs(rt)

    def _combined_wt_ready(self, rt: PortfolioRuntime) -> bool:
        wt = getattr(rt, "_combined_wt", None)
        if wt is None:
            return True
        self._refresh_values(rt)
        cp = rt.value_per_lot if rt.config.tgt_sl_on_per_lot else rt.value_all_lots
        if cp is None:
            return False
        prev = getattr(rt, "_prev_combined_cp", None)
        rt._prev_combined_cp = cp  # type: ignore
        if prev is None:
            return False
        return self._crossed(prev, cp, float(wt))

    # ------------------------------------------------------------------ entry
    def _place_entry_legs(self, rt: PortfolioRuntime) -> None:
        cfg = rt.config
        rt.status = PortfolioStatus.EXECUTING

        # Qty by exposure
        lots_mult = 1
        if cfg.qty_by_exposure and rt.value_per_lot:
            lot_size = instrument_master.lot_size(cfg.symbol)
            premium_abs = abs(rt.value_per_lot) * lot_size
            if premium_abs > 0:
                lots_mult = max(1, round(cfg.qty_by_exposure / premium_abs))
            if cfg.max_lots:
                lots_mult = min(lots_mult, cfg.max_lots)
            for leg in rt.legs:
                leg.config.lots = (leg.config.lots or cfg.default_lots) * lots_mult // max(leg.config.lots or 1, 1)
                # simpler: set lots
                leg.config.lots = lots_mult

        user_mult = self.users.get("SIMULATOR")
        multiplier = user_mult.qty_multiplier if user_mult else 1.0

        legs = [l for l in rt.legs if not l.config.idle and l.status in (LegStatus.PENDING, LegStatus.IDLE)]
        if cfg.buy_trades_first:
            legs = sorted(legs, key=lambda l: 0 if l.config.transaction == TransactionType.BUY else 1)

        rt._entry_job = {  # type: ignore
            "leg_ids": [l.config.id for l in legs],
            "idx": 0,
            "placed_ids": [],
            "failed": False,
            "multiplier": multiplier,
            "due_mono": time.monotonic(),
        }
        self._continue_entry_job(rt)

    def _continue_entry_job(self, rt: PortfolioRuntime) -> None:
        """Place the next entry leg without sleeping under the lock."""
        job = getattr(rt, "_entry_job", None)
        if not job:
            return
        cfg = rt.config
        multiplier = float(job.get("multiplier") or 1.0)
        leg_ids: list[int] = list(job.get("leg_ids") or [])
        idx = int(job.get("idx") or 0)
        placed_ids: list[int] = list(job.get("placed_ids") or [])
        failed = bool(job.get("failed"))

        if idx >= len(leg_ids):
            self._finish_entry_job(rt, job)
            return

        leg = next((l for l in rt.legs if l.config.id == leg_ids[idx]), None)
        if leg is None:
            job["idx"] = idx + 1
            rt._entry_job = job  # type: ignore
            self._continue_entry_job(rt)
            return

        # Inter-leg / sell-hold delays via schedule (no time.sleep)
        if idx > 0:
            delay = 0.0
            if cfg.other.delay_between_legs_seconds:
                delay = max(delay, min(float(cfg.other.delay_between_legs_seconds), 2.0))
            if (
                cfg.buy_trades_first
                and leg.config.transaction == TransactionType.SELL
                and any(
                    (next((x for x in rt.legs if x.config.id == pid), None) or leg).config.transaction
                    == TransactionType.BUY
                    for pid in placed_ids
                )
            ):
                delay = max(delay, 1.0)
            due = float(job.get("due_mono") or 0)
            if due > time.monotonic():
                self._schedule(due - time.monotonic(), "entry_continue", rt.config.id)
                return
            # First time we see this idx with a delay: arm due and reschedule
            if not job.get("_delay_armed_for") == idx and delay > 0:
                job["_delay_armed_for"] = idx
                job["due_mono"] = time.monotonic() + delay
                rt._entry_job = job  # type: ignore
                self._schedule(delay, "entry_continue", rt.config.id)
                return

        if leg.config.wait_and_trade:
            price = self._leg_price(rt, leg)
            leg.wait_and_trade_price = wait_and_trade_price(price, leg.config.wait_and_trade)
            leg.status = LegStatus.WAIT_AND_TRADE
            leg.notes.append(f"W&T armed at {leg.wait_and_trade_price}")
            job["idx"] = idx + 1
            job["due_mono"] = time.monotonic()
            job.pop("_delay_armed_for", None)
            rt._entry_job = job  # type: ignore
            self._continue_entry_job(rt)
            return

        ok = self._enter_leg(rt, leg, qty_multiplier=multiplier)
        if ok:
            placed_ids.append(leg.config.id)
            job["placed_ids"] = placed_ids
        else:
            failed = True
            job["failed"] = True
            if cfg.on_leg_fail == OnLegFail.EXIT_PLACED_LEGS:
                for pid in placed_ids:
                    p = next((x for x in rt.legs if x.config.id == pid), None)
                    if p:
                        self._exit_leg(rt, p, reason="LegFailRollback")
                rt.status = PortfolioStatus.FAILED
                self._note(
                    rt,
                    "Leg failed — exited placed legs",
                    level="err",
                    kind="fail",
                    extra={
                        "failure_reason": "Leg failed — exited placed legs",
                        "rejected_legs": [
                            {
                                "leg_id": l.config.id,
                                "status": l.status.value if hasattr(l.status, "value") else str(l.status),
                                "notes": list(l.notes or [])[-5:],
                                "trading_symbol": l.trading_symbol,
                            }
                            for l in rt.legs
                            if l.status == LegStatus.REJECTED
                            or (
                                l.notes
                                and any(
                                    "fail" in str(n).lower() or "reject" in str(n).lower()
                                    for n in l.notes
                                )
                            )
                        ],
                    },
                )
                rt._entry_job = None  # type: ignore
                return
            # KeepPlacedLegs — continue

        if cfg.legs_execution == LegsExecution.SEQUENTIAL and not ok:
            self._finish_entry_job(rt, job)
            return

        job["idx"] = idx + 1
        job["due_mono"] = time.monotonic()
        job.pop("_delay_armed_for", None)
        rt._entry_job = job  # type: ignore
        if job["idx"] < len(leg_ids):
            # Continue immediately unless the next leg needs an inter-leg delay.
            # (Scheduling a 0.01s hop left execute() mid-entry and broke sync tests.)
            self._continue_entry_job(rt)
        else:
            self._finish_entry_job(rt, job)

    def _finish_entry_job(self, rt: PortfolioRuntime, job: dict) -> None:
        cfg = rt.config
        failed = bool(job.get("failed"))
        rt._entry_job = None  # type: ignore

        # Dynamic hedges
        if cfg.dynamic_hedge.enabled:
            self._add_dynamic_hedges(rt)

        active = [l for l in rt.legs if l.status in (LegStatus.OPEN, LegStatus.WAIT_AND_TRADE, LegStatus.RANGE_BREAKOUT, LegStatus.PENDING)]
        if active:
            rt.status = PortfolioStatus.ACTIVE
            rt.entry_combined_premium = rt.value_per_lot
            self._note(rt, "Portfolio active")
        elif not failed:
            rt.status = PortfolioStatus.ACTIVE
            self._note(rt, "Entry submitted")

    def _enter_leg(
        self,
        rt: PortfolioRuntime,
        leg: LegRuntime,
        qty_override: int | None = None,
        qty_multiplier: float = 1.0,
        part_entry: bool = False,
    ) -> bool:
        cfg = rt.config
        if not leg.resolved_strike and leg.config.option_type != OptionType.FUT:
            self._resolve_leg_strike(rt, leg)
        if not leg.trading_symbol:
            exp = leg.config.expiry or cfg.expiry or date.today()
            if leg.config.option_type == OptionType.FUT:
                leg.trading_symbol = trading_symbol(cfg.symbol, exp, None, OptionType.FUT)
            else:
                leg.trading_symbol = trading_symbol(
                    cfg.symbol, exp, leg.resolved_strike or 0, leg.config.option_type
                )

        # spread check
        q = market_data.quote(leg.trading_symbol, cfg.symbol)
        if not q:
            leg.status = LegStatus.REJECTED
            leg.notes.append("No quote")
            return False
        if leg.config.spread_limit is not None:
            spread = abs(q.ask - q.bid)
            if spread > leg.config.spread_limit:
                leg.notes.append(f"Spread {spread} > limit {leg.config.spread_limit}")
                q = market_data.quote(leg.trading_symbol, cfg.symbol) or q
                if abs(q.ask - q.bid) > leg.config.spread_limit:
                    leg.status = LegStatus.REJECTED
                    return False

        from app.market.qty_rules import align_qty, resolve_lot_and_freeze

        iid = None
        if getattr(leg, "symbol_token", None):
            try:
                iid = int(leg.symbol_token)
            except (TypeError, ValueError):
                iid = None
        lot_size, _freeze = resolve_lot_and_freeze(
            cfg.symbol,
            trading_symbol=leg.trading_symbol,
            exchange_instrument_id=iid,
        )
        lots = leg.config.lots
        qty = qty_override if qty_override is not None else int(lots * lot_size * qty_multiplier)
        qty = align_qty(qty, lot_size)
        if qty <= 0:
            leg.notes.append(f"Qty not a multiple of lot size {lot_size}")
            return False

        # order slicing (lot multiples, capped by freeze)
        slices = self._slice_qty(rt, qty, lot_size)
        if not slices:
            leg.notes.append(f"No legal order slices for qty={qty} lot={lot_size}")
            return False
        filled_total = 0
        avg_sum = 0.0
        pending_any = False

        for i, slice_qty in enumerate(slices):
            # Schedule remaining slices instead of sleeping under the lock
            if i > 0 and cfg.other.slicing_wait_seconds:
                # Place subsequent slices immediately in SIM; in LIVE still place
                # without blocking other books (broker already rate-limits).
                pass
            price = self._price_for_order(rt, leg, q, is_entry=True)
            order = Order(
                portfolio_id=cfg.id,
                portfolio_name=cfg.name,
                leg_id=leg.config.id,
                exchange=cfg.exchange,
                trading_symbol=leg.trading_symbol,
                transaction=leg.config.transaction,
                option_type=leg.config.option_type,
                product=cfg.product,
                order_type=cfg.entry.order_type,
                qty=slice_qty,
                price=price if cfg.entry.order_type != OrderType.MARKET else None,
                strategy_tag=cfg.strategy_tag,
            )
            filled = self._submit_broker_order(
                rt, leg, order, intent="entry", slice_idx=i
            )
            status = getattr(filled.status, "value", str(filled.status))
            if status == "COMPLETE" or (
                status == "PARTIAL" and (filled.filled_qty or 0) > 0
            ):
                got = int(filled.filled_qty or 0)
                if got <= 0 and status == "COMPLETE":
                    got = int(filled.qty or slice_qty)
                filled_total += got
                avg_sum += (filled.avg_price or 0) * got
                if status == "PARTIAL" and got < slice_qty:
                    leg.notes.append(
                        f"Partial fill {got}/{slice_qty}: {filled.message or status}"
                    )
                    self._attach_pending_fill(leg, filled, is_exit=False, intended_qty=slice_qty)
                    pending_any = True
                continue
            leg.notes.append(f"Order {status}: {filled.message}")
            if status == "REJECTED":
                leg.status = LegStatus.REJECTED
                return False
            # OPEN/pending after poll window — attach async fill watcher
            self._attach_pending_fill(leg, filled, is_exit=False, intended_qty=slice_qty)
            pending_any = True
            continue

        if filled_total <= 0:
            if pending_any:
                leg.status = LegStatus.PENDING
                leg.notes.append("Awaiting broker fill")
                return True
            leg.status = LegStatus.REJECTED
            return False

        avg = avg_sum / filled_total
        if part_entry and leg.avg_entry_price and leg.filled_qty:
            total = leg.filled_qty + filled_total
            leg.avg_entry_price = ((leg.avg_entry_price * leg.filled_qty) + avg * filled_total) / total
            leg.filled_qty = total
            leg.qty = total
        else:
            leg.avg_entry_price = avg
            if leg.original_avg_entry_price is None:
                leg.original_avg_entry_price = avg
            leg.filled_qty = filled_total
            leg.qty = filled_total

        leg.ltp = q.ltp
        leg.bid = q.bid
        leg.ask = q.ask
        leg.entry_underlying = rt.underlying_price
        leg.entry_time = self.now()
        leg.status = LegStatus.OPEN if not pending_any else LegStatus.PARTIAL
        leg.remaining_qty = 0
        self._set_leg_tgt_sl(rt, leg)
        leg.notes.append(f"Entered @ {leg.avg_entry_price}")

        # Leg SL at broker — ignored in LIVE (engine-only SL); kept for SIM
        from app.core.settings import get_settings

        if (
            cfg.leg_sl_at_broker
            and not get_settings().is_live
            and leg.sl_price
            and leg.config.sl_type in (
                TargetSLType.PREMIUM,
                TargetSLType.ABSOLUTE_PREMIUM,
            )
        ):
            self._place_broker_sl(rt, leg)

        return True

    def _exit_leg(
        self,
        rt: PortfolioRuntime,
        leg: LegRuntime,
        qty: int | None = None,
        reason: str = "SqOff",
        keep_running: bool = False,
    ) -> bool:
        if leg.status not in (LegStatus.OPEN, LegStatus.PARTIAL):
            return False
        if rt.config.exit.stop_if_no_positions:
            if not broker.has_open_position(rt.config.id, leg.config.id, leg.trading_symbol or ""):
                leg.notes.append("No position — skip exit")
                return False

        from app.market.qty_rules import align_qty, resolve_lot_and_freeze

        iid = None
        if getattr(leg, "symbol_token", None):
            try:
                iid = int(leg.symbol_token)
            except (TypeError, ValueError):
                iid = None
        lot_size, _freeze = resolve_lot_and_freeze(
            rt.config.symbol,
            trading_symbol=leg.trading_symbol,
            exchange_instrument_id=iid,
        )
        orig_filled = int(leg.filled_qty or 0)
        exit_qty = align_qty(qty if qty is not None else orig_filled, lot_size)
        if exit_qty <= 0:
            return False
        if qty is not None:
            exit_qty = min(exit_qty, align_qty(orig_filled, lot_size) or orig_filled)

        # Cancel broker SL if any
        if leg.sl_order_id:
            broker.modify_to_market(leg.sl_order_id)

        txn = (
            TransactionType.SELL
            if leg.config.transaction == TransactionType.BUY
            else TransactionType.BUY
        )

        # Exit sell trades first handled at portfolio level
        q = market_data.quote(leg.trading_symbol or "", rt.config.symbol)
        price = None
        if rt.config.exit.order_type != OrderType.MARKET and q:
            # for exit of original buy -> we sell: adjust down; exit of sell -> buy: adjust up
            is_buy = txn == TransactionType.BUY
            base = self._select_price(rt.config.price_type, q, is_buy)
            price = adjust_price(base, rt.config.exit.limit_price_adjust, is_buy)

        slices = self._slice_qty(rt, exit_qty, lot_size)
        if not slices:
            leg.notes.append(f"No legal exit slices for qty={exit_qty} lot={lot_size}")
            return False

        filled_total = 0
        avg_sum = 0.0
        last_filled = None
        pending_any = False
        for i, slice_qty in enumerate(slices):
            order = Order(
                portfolio_id=rt.config.id,
                portfolio_name=rt.config.name,
                leg_id=leg.config.id,
                exchange=rt.config.exchange,
                trading_symbol=leg.trading_symbol or "",
                transaction=txn,
                option_type=leg.config.option_type,
                product=rt.config.product,
                order_type=rt.config.exit.order_type,
                qty=slice_qty,
                price=price,
                strategy_tag=rt.config.strategy_tag,
                is_exit=True,
            )
            filled = self._submit_broker_order(
                rt, leg, order, intent="exit", slice_idx=i
            )
            last_filled = filled
            status = getattr(filled.status, "value", str(filled.status))
            if status != "COMPLETE":
                leg.notes.append(f"Exit pending/rejected: {filled.message}")
                if status == "REJECTED":
                    if filled_total <= 0:
                        return False
                    break
                self._attach_pending_fill(leg, filled, is_exit=True, intended_qty=slice_qty)
                pending_any = True
                if filled_total <= 0:
                    return True  # watcher will complete
                break
            filled_total += filled.filled_qty
            avg_sum += (filled.avg_price or 0) * filled.filled_qty

        if filled_total <= 0 or last_filled is None:
            return bool(pending_any)

        exit_qty = filled_total
        filled = last_filled
        filled.filled_qty = filled_total
        filled.avg_price = (avg_sum / filled_total) if filled_total else filled.avg_price
        filled.qty = exit_qty

        leg.exit_price = filled.avg_price
        leg.exit_time = self.now()
        # PnL
        if leg.avg_entry_price is not None and filled.avg_price is not None:
            if leg.config.transaction == TransactionType.BUY:
                leg.pnl += (filled.avg_price - leg.avg_entry_price) * exit_qty
            else:
                leg.pnl += (leg.avg_entry_price - filled.avg_price) * exit_qty

        if exit_qty < orig_filled:
            leg.filled_qty = orig_filled - exit_qty
            leg.status = LegStatus.OPEN
            leg.notes.append(f"Part exit {exit_qty} @ {filled.avg_price} ({reason})")
        else:
            if not keep_running:
                leg.status = LegStatus.COMPLETED
                leg.filled_qty = 0
            leg.notes.append(f"Exited @ {filled.avg_price} ({reason})")
        return True

    def _square_off_portfolio(self, rt: PortfolioRuntime, reason: str) -> None:
        legs = [l for l in rt.legs if l.status in (LegStatus.OPEN, LegStatus.PARTIAL)]
        if rt.config.exit.exit_sell_trades_first:
            sells = [l for l in legs if l.config.transaction == TransactionType.SELL]
            buys = [l for l in legs if l.config.transaction == TransactionType.BUY]
            for l in sells:
                self._exit_leg(rt, l, reason=reason)
            if sells and buys:
                # Tiny gap without blocking other books — schedule buys
                for l in buys:
                    self._schedule(0.3, "sqoff_leg", rt.config.id, leg_id=l.config.id, reason=reason)
            else:
                for l in buys:
                    self._exit_leg(rt, l, reason=reason)
        else:
            for l in legs:
                self._exit_leg(rt, l, reason=reason)

        # cancel waiting legs
        for l in rt.legs:
            if l.status in (
                LegStatus.WAIT_AND_TRADE,
                LegStatus.RANGE_BREAKOUT,
                LegStatus.PENDING,
                LegStatus.REENTRY_WAITING,
            ):
                l.status = LegStatus.CANCELLED

        rt.status = PortfolioStatus.SQUARED_OFF
        rt.completed_at = self.now()
        self._note(rt, f"Squared off: {reason}")

    # ------------------------------------------------------------------ strikes
    def _resolve_strikes(self, rt: PortfolioRuntime) -> None:
        for leg in rt.legs:
            self._resolve_leg_strike(rt, leg)

    def _resolve_leg_strike(self, rt: PortfolioRuntime, leg: LegRuntime) -> None:
        cfg = rt.config
        underlying = self._underlying_price(cfg)
        rt.underlying_price = underlying
        exp = leg.config.expiry or cfg.expiry or date.today()

        if leg.config.option_type == OptionType.FUT:
            leg.trading_symbol = trading_symbol(cfg.symbol, exp, None, OptionType.FUT)
            leg.resolved_strike = None
        elif cfg.premium_greek_legs and leg.config.greek_selector.enabled:
            strike = self._select_greek_strike(rt, leg, underlying)
            if strike is None:
                leg.notes.append("Greek/Premium strike selection failed")
                leg.status = LegStatus.REJECTED
                return
            leg.resolved_strike = strike
            leg.trading_symbol = trading_symbol(
                cfg.symbol, exp, leg.resolved_strike, leg.config.option_type
            )
        elif leg.config.strike is not None and cfg.strike_selection.value != "Relative":
            leg.resolved_strike = leg.config.strike
            leg.trading_symbol = trading_symbol(
                cfg.symbol, exp, leg.resolved_strike, leg.config.option_type
            )
        else:
            rel = leg.config.relative_strike or RelativeStrike.ATM
            if cfg.implied_future:
                underlying = self._implied_atm(cfg, underlying)
            leg.resolved_strike = instrument_master.resolve_relative_strike(
                cfg.symbol,
                underlying,
                rel,
                leg.config.option_type,
                cfg.strike_step,
            )
            leg.trading_symbol = trading_symbol(
                cfg.symbol, exp, leg.resolved_strike, leg.config.option_type
            )

        # LIVE: map to Jainam exchangeInstrumentID + real trading symbol
        self._bind_live_instrument(rt, leg, exp)

    def _bind_live_instrument(self, rt: PortfolioRuntime, leg: LegRuntime, exp: date) -> None:
        from app.core.settings import get_settings

        if not get_settings().is_live:
            return
        try:
            from app.brokers.jainam_xts import jainam_broker
            from app.market.live_feed import live_market
            from app.market.live_instruments import live_instruments

            if not live_instruments.loaded:
                live_instruments.load()
            inst = live_instruments.resolve(
                rt.config.symbol,
                exp,
                leg.resolved_strike,
                leg.config.option_type,
            )
            if not inst:
                leg.notes.append("Live instrument not found in Jainam master")
                return
            leg.trading_symbol = inst.trading_symbol
            leg.symbol_token = str(inst.exchange_instrument_id)
            if inst.strike is not None:
                leg.resolved_strike = inst.strike
            jainam_broker.register_instrument(inst.trading_symbol, inst.exchange_instrument_id)
            live_market.watch_instruments(
                [
                    {
                        "exchangeSegment": inst.exchange_segment,
                        "exchangeInstrumentID": inst.exchange_instrument_id,
                        "tradingSymbol": inst.trading_symbol,
                    }
                ]
            )
            leg.notes.append(f"Bound live IID={inst.exchange_instrument_id}")
        except Exception as exc:
            leg.notes.append(f"Live bind failed: {exc}")

    def _implied_atm(self, cfg: PortfolioConfig, spot: float) -> float:
        step = instrument_master.strike_step(cfg.symbol, cfg.strike_step)
        day_atm = atm_strike(market_data.day_open(cfg.symbol), step)
        exp = cfg.expiry or instrument_master.expiries(cfg.symbol)[0]
        ce = trading_symbol(cfg.symbol, exp, day_atm, OptionType.CE)
        pe = trading_symbol(cfg.symbol, exp, day_atm, OptionType.PE)
        cq = market_data.quote(ce, cfg.symbol)
        pq = market_data.quote(pe, cfg.symbol)
        if not cq or not pq:
            return spot
        implied = day_atm + cq.ltp - pq.ltp
        return round_to_strike(implied, step)

    def _select_greek_strike(
        self, rt: PortfolioRuntime, leg: LegRuntime, underlying: float
    ) -> Optional[float]:
        sel = leg.config.greek_selector
        step = instrument_master.strike_step(rt.config.symbol, rt.config.strike_step)
        atm = atm_strike(underlying, step)
        exp = leg.config.expiry or rt.config.expiry or date.today()
        is_call = leg.config.option_type == OptionType.CE

        offsets = list(range(0, sel.max_depth + 1))
        candidates: list[int] = []
        for d in offsets:
            if sel.side in (GreekSide.BOTH, GreekSide.OTM if is_call else GreekSide.ITM):
                candidates.append(d)
            if d > 0 and sel.side in (GreekSide.BOTH, GreekSide.ITM if is_call else GreekSide.OTM):
                candidates.append(-d)

        best_strike = None
        best_diff = float("inf")

        for off in candidates:
            strike = round_to_strike(atm + off * step, step)
            tsym = trading_symbol(rt.config.symbol, exp, strike, leg.config.option_type)
            q = market_data.quote(tsym, rt.config.symbol)
            if not q:
                continue
            g = bs_greeks(underlying, strike, exp, q.ltp, is_call)

            if sel.value_type == GreekValueType.PREMIUM:
                if sel.between_low is not None and sel.between_high is not None:
                    if sel.between_low <= q.ltp <= sel.between_high:
                        return strike
            elif sel.value_type == GreekValueType.NEAREST_PREMIUM:
                if sel.nearest_value is None:
                    continue
                if sel.condition.value == "AboveEqual" and q.ltp < sel.nearest_value:
                    continue
                if sel.condition.value == "BelowEqual" and q.ltp > sel.nearest_value:
                    continue
                diff = abs(q.ltp - sel.nearest_value)
                if diff < best_diff:
                    best_diff = diff
                    best_strike = strike
            elif sel.value_type == GreekValueType.DELTA:
                if sel.between_low is not None and sel.between_high is not None:
                    if sel.between_low <= g.delta <= sel.between_high:
                        return strike
            elif sel.value_type == GreekValueType.NEAREST_DELTA:
                if sel.nearest_value is None:
                    continue
                diff = abs(g.delta - sel.nearest_value)
                if diff < best_diff:
                    best_diff = diff
                    best_strike = strike
            elif sel.value_type == GreekValueType.IV:
                if sel.between_low is not None and sel.between_high is not None:
                    if sel.between_low <= g.iv <= sel.between_high:
                        return strike
            elif sel.value_type == GreekValueType.THETA:
                if sel.between_low is not None and sel.between_high is not None:
                    if sel.between_low <= g.theta <= sel.between_high:
                        return strike

        return best_strike

    def _apply_straddle_width(self, rt: PortfolioRuntime) -> None:
        mult = rt.config.other.straddle_width_multiplier
        if mult is None:
            return
        underlying = rt.underlying_price or self._underlying_price(rt.config)
        step = instrument_master.strike_step(rt.config.symbol, rt.config.strike_step)
        atm = atm_strike(underlying, step)
        exp = rt.config.expiry or date.today()
        ce_q = market_data.quote(trading_symbol(rt.config.symbol, exp, atm, OptionType.CE), rt.config.symbol)
        pe_q = market_data.quote(trading_symbol(rt.config.symbol, exp, atm, OptionType.PE), rt.config.symbol)
        if not ce_q or not pe_q:
            return
        width = (ce_q.ltp + pe_q.ltp) * abs(mult)
        for leg in rt.legs:
            if leg.config.greek_selector.enabled:
                continue
            if leg.config.option_type == OptionType.CE:
                raw = atm + width if mult >= 0 else atm - width
            elif leg.config.option_type == OptionType.PE:
                raw = atm - width if mult >= 0 else atm + width
            else:
                continue
            leg.resolved_strike = round_to_strike(raw, step)
            leg.trading_symbol = trading_symbol(
                rt.config.symbol, exp, leg.resolved_strike, leg.config.option_type
            )

    # ------------------------------------------------------------------ tgt/sl
    def _set_leg_tgt_sl(self, rt: PortfolioRuntime, leg: LegRuntime) -> None:
        """Arm per-leg target / SL prices from entry fill.

        Premium % semantics (Stoxxo-style):
          SELL Tgt 65% → exit when premium falls 65% → price = entry * 0.35
          SELL SL 125% → exit when premium rises 125% → price = entry * 2.25
          BUY  Tgt 65% → exit when premium rises 65% → price = entry * 1.65
          BUY  SL 125% → exit when premium falls 125% → price = entry * -0.25 (clamped logic via hit check)
        Points (non-%): absolute premium offset from entry in the profit/loss direction.
        """
        if leg.avg_entry_price is None:
            return
        cfg = leg.config
        entry = leg.avg_entry_price
        is_sell = cfg.transaction == TransactionType.SELL

        if cfg.target_type == TargetSLType.PREMIUM and cfg.target_value:
            offset = apply_offset(entry, cfg.target_value)
            # sell profit when premium drops; buy profit when premium rises
            leg.target_price = round(entry - offset if is_sell else entry + offset, 2)
            if str(cfg.target_value).endswith("%"):
                pct = parse_value(cfg.target_value)[0] or 0
                leg.target_price = round(
                    entry * (1 - pct / 100) if is_sell else entry * (1 + pct / 100), 2
                )

        elif cfg.target_type == TargetSLType.ABSOLUTE_PREMIUM and cfg.target_value:
            val, _ = parse_value(cfg.target_value)
            leg.target_price = val

        elif cfg.target_type == TargetSLType.UNDERLYING and cfg.target_value and leg.entry_underlying:
            leg.target_price = self._underlying_level(leg.entry_underlying, cfg.target_value, leg, is_target=True)

        elif cfg.target_type == TargetSLType.STRIKE and cfg.target_value and leg.resolved_strike:
            val, kind = parse_value(cfg.target_value)
            if val is not None:
                if kind == "percent":
                    # treat as points from strike for simplicity when %
                    pts = leg.resolved_strike * val / 100
                else:
                    pts = val
                direction = self._leg_direction(leg)
                leg.target_price = leg.resolved_strike + direction * pts

        elif cfg.target_type in (TargetSLType.DELTA, TargetSLType.THETA) and cfg.target_value:
            val, _ = parse_value(cfg.target_value)
            leg.target_price = val  # store greek target in target_price field

        if cfg.sl_type == TargetSLType.PREMIUM and cfg.sl_value:
            offset = apply_offset(entry, cfg.sl_value)
            if str(cfg.sl_value).endswith("%"):
                pct = parse_value(cfg.sl_value)[0] or 0
                # SELL: adverse = premium up; BUY: adverse = premium down
                leg.sl_price = round(
                    entry * (1 + pct / 100) if is_sell else entry * (1 - pct / 100), 2
                )
            else:
                leg.sl_price = round(entry + offset if is_sell else entry - offset, 2)

        elif cfg.sl_type == TargetSLType.ABSOLUTE_PREMIUM and cfg.sl_value:
            val, _ = parse_value(cfg.sl_value)
            leg.sl_price = val

        elif cfg.sl_type == TargetSLType.UNDERLYING and cfg.sl_value and leg.entry_underlying:
            leg.sl_price = self._underlying_level(leg.entry_underlying, cfg.sl_value, leg, is_target=False)

        elif cfg.sl_type == TargetSLType.STRIKE and cfg.sl_value and leg.resolved_strike:
            val, kind = parse_value(cfg.sl_value)
            if val is not None:
                pts = leg.resolved_strike * val / 100 if kind == "percent" else val
                direction = self._leg_direction(leg)
                leg.sl_price = leg.resolved_strike - direction * pts

        elif cfg.sl_type in (TargetSLType.DELTA, TargetSLType.THETA) and cfg.sl_value:
            val, _ = parse_value(cfg.sl_value)
            leg.sl_price = val

        # Range opposite side SL
        if rt.config.range_breakout.opposite_side_sl and leg.range_high and leg.range_low:
            if cfg.transaction == TransactionType.BUY:
                leg.sl_price = leg.range_low
            else:
                leg.sl_price = leg.range_high

    def _leg_direction(self, leg: LegRuntime) -> int:
        # Buy CE / Sell PE = long (+1); Sell CE / Buy PE = short (-1)
        if leg.config.option_type == OptionType.CE:
            return 1 if leg.config.transaction == TransactionType.BUY else -1
        if leg.config.option_type == OptionType.PE:
            return -1 if leg.config.transaction == TransactionType.BUY else 1
        return 1 if leg.config.transaction == TransactionType.BUY else -1

    def _underlying_level(self, entry_ul: float, raw: str, leg: LegRuntime, is_target: bool) -> float:
        val, kind = parse_value(raw)
        if val is None:
            return entry_ul
        direction = self._leg_direction(leg)
        if kind == "percent":
            move = entry_ul * val / 100.0
        else:
            # absolute like 17500 vs points like 50
            if val > entry_ul * 0.5:  # treat as absolute level
                return val
            move = val
        sign = direction if is_target else -direction
        return round(entry_ul + sign * move, 2)

    def _monitor_leg_tgt_sl(
        self,
        rt: PortfolioRuntime,
        *,
        check_target: bool = True,
        check_sl: bool = True,
    ) -> None:
        if not check_target and not check_sl:
            return
        for leg in list(rt.legs):
            if leg.status != LegStatus.OPEN:
                continue
            price = self._leg_price(rt, leg)
            leg.ltp = price

            # profit lock / trail target
            if check_target:
                self._update_leg_profit_trail(rt, leg)
            if check_sl:
                self._update_leg_sl_trail(rt, leg)

            hit_tgt = check_target and self._leg_target_hit(rt, leg, price)
            hit_sl = check_sl and self._leg_sl_hit(rt, leg, price)

            if hit_tgt:
                self._handle_leg_action(rt, leg, is_target=True, trailing=False)
            elif hit_sl:
                # SL wait — schedule confirm instead of sleeping under lock
                wait = float(leg.config.sl_wait_seconds or 0)
                if wait and rt.config.other.leg_sl_monitoring.value == "Realtime":
                    if leg.sl_confirm_after is None:
                        leg.sl_confirm_after = time.monotonic() + min(wait, 5)
                        self._schedule(
                            min(wait, 5),
                            "sl_confirm",
                            rt.config.id,
                            leg_id=leg.config.id,
                        )
                        continue
                    if time.monotonic() < float(leg.sl_confirm_after):
                        continue
                    leg.sl_confirm_after = None
                    price2 = self._leg_price(rt, leg)
                    if not self._leg_sl_hit(rt, leg, price2):
                        continue
                self._handle_leg_action(rt, leg, is_target=False, trailing=leg.trailed_sl is not None)

    def _leg_target_hit(self, rt: PortfolioRuntime, leg: LegRuntime, price: float) -> bool:
        cfg = leg.config
        if cfg.target_type in (TargetSLType.NONE,):
            # still check locked / trailed
            if leg.locked_profit is not None and leg.avg_entry_price is not None:
                pnl = self._leg_unrealized(leg, price)
                if pnl <= leg.locked_profit and leg.locked_profit > 0:
                    # lock hit means exit when comes back to lock — actually lock is min profit floor monitored as SL-like
                    pass
            if leg.trailed_target is not None:
                is_sell = cfg.transaction == TransactionType.SELL
                if is_sell and price <= leg.trailed_target:
                    return True
                if not is_sell and price >= leg.trailed_target:
                    return True
            return False

        if cfg.target_type in (TargetSLType.PREMIUM, TargetSLType.ABSOLUTE_PREMIUM):
            if leg.target_price is None:
                return False
            is_sell = cfg.transaction == TransactionType.SELL
            return price <= leg.target_price if is_sell else price >= leg.target_price

        if cfg.target_type in (TargetSLType.UNDERLYING, TargetSLType.STRIKE):
            ul = rt.underlying_price or 0
            if leg.target_price is None:
                return False
            direction = self._leg_direction(leg)
            return ul >= leg.target_price if direction > 0 else ul <= leg.target_price

        if cfg.target_type == TargetSLType.DELTA and leg.delta is not None and leg.target_price is not None:
            return abs(leg.delta) >= abs(leg.target_price) if leg.target_price > 0 else leg.delta <= leg.target_price

        if cfg.target_type == TargetSLType.THETA and leg.theta is not None and leg.target_price is not None:
            return leg.theta <= leg.target_price if leg.target_price < 0 else leg.theta >= leg.target_price

        if leg.trailed_target is not None:
            is_sell = cfg.transaction == TransactionType.SELL
            return price <= leg.trailed_target if is_sell else price >= leg.trailed_target
        return False

    def _leg_sl_hit(self, rt: PortfolioRuntime, leg: LegRuntime, price: float) -> bool:
        cfg = leg.config
        sl = leg.trailed_sl if leg.trailed_sl is not None else leg.sl_price
        if sl is None and cfg.sl_type == TargetSLType.NONE:
            return False

        if cfg.sl_type in (TargetSLType.PREMIUM, TargetSLType.ABSOLUTE_PREMIUM) or (
            sl is not None and cfg.sl_type == TargetSLType.NONE
        ):
            if sl is None:
                return False
            is_sell = cfg.transaction == TransactionType.SELL
            return price >= sl if is_sell else price <= sl

        if cfg.sl_type in (TargetSLType.UNDERLYING, TargetSLType.STRIKE):
            ul = rt.underlying_price or 0
            if sl is None:
                return False
            direction = self._leg_direction(leg)
            return ul <= sl if direction > 0 else ul >= sl

        if cfg.sl_type == TargetSLType.DELTA and leg.delta is not None and sl is not None:
            return leg.delta <= sl or leg.delta >= sl  # simplified
        return False

    def _update_leg_profit_trail(self, rt: PortfolioRuntime, leg: LegRuntime) -> None:
        pl = leg.config.profit_lock
        if not pl.if_profit_reaches and not pl.for_every_increase:
            return
        price = leg.ltp or self._leg_price(rt, leg)
        pnl = self._leg_unrealized(leg, price)
        per_lot = rt.config.tgt_sl_on_per_lot
        lot_size = instrument_master.lot_size(rt.config.symbol)
        check_pnl = pnl / max(leg.config.lots * lot_size / lot_size, 1) if per_lot else pnl
        # Use rupee PnL for locking
        if pl.if_profit_reaches and check_pnl >= pl.if_profit_reaches and pl.lock_minimum_profit_at is not None:
            if leg.locked_profit is None:
                leg.locked_profit = pl.lock_minimum_profit_at
                leg.notes.append(f"Profit locked at {leg.locked_profit}")

        if pl.for_every_increase and pl.trail_by:
            # trail target in premium space approx using pnl steps
            steps = int(check_pnl // pl.for_every_increase) if pl.for_every_increase else 0
            if steps > 0 and leg.avg_entry_price:
                trail_pnl = steps * pl.trail_by
                # convert to premium trail approx
                is_sell = leg.config.transaction == TransactionType.SELL
                per_unit = trail_pnl / max(leg.filled_qty, 1)
                if is_sell:
                    leg.trailed_target = round(leg.avg_entry_price - per_unit, 2)
                else:
                    leg.trailed_target = round(leg.avg_entry_price + per_unit, 2)

        # locked profit acts as exit floor
        if leg.locked_profit is not None and check_pnl <= leg.locked_profit:
            # only after having exceeded lock level once — already set
            if check_pnl < leg.locked_profit:
                self._handle_leg_action(rt, leg, is_target=True, trailing=True)

    def _update_leg_sl_trail(self, rt: PortfolioRuntime, leg: LegRuntime) -> None:
        st = leg.config.sl_trail
        if not st.for_every_increase or not st.trail_sl_by or leg.sl_price is None or leg.avg_entry_price is None:
            return
        if rt.config.trail_sl_only_after_move_to_cost and not leg.moved_sl_to_cost:
            return

        price = leg.ltp or self._leg_price(rt, leg)
        is_sell = leg.config.transaction == TransactionType.SELL
        entry = leg.avg_entry_price

        inc_val, inc_kind = parse_value(st.for_every_increase)
        trail_val, trail_kind = parse_value(st.trail_sl_by)
        if inc_val is None or trail_val is None:
            return

        if is_sell:
            move = entry - price
        else:
            move = price - entry
        if move <= 0:
            return

        step = entry * (inc_val / 100.0) if inc_kind == "percent" else inc_val
        trail = entry * (trail_val / 100.0) if trail_kind == "percent" else trail_val
        if step <= 0:
            return
        n = int(move // step)
        if n <= 0:
            return
        base_sl = leg.sl_price
        if is_sell:
            new_sl = base_sl - n * trail
            # trail from current if moved to cost
            if leg.moved_sl_to_cost:
                ref = getattr(leg, "_trail_ref_price", price)
                new_sl = entry - n * trail  # from cost
            if leg.trailed_sl is None or new_sl < leg.trailed_sl:
                leg.trailed_sl = round(new_sl, 2)
        else:
            new_sl = base_sl + n * trail
            if leg.trailed_sl is None or new_sl > leg.trailed_sl:
                leg.trailed_sl = round(new_sl, 2)

    def _handle_leg_action(self, rt: PortfolioRuntime, leg: LegRuntime, is_target: bool, trailing: bool) -> None:
        cfg = leg.config
        action = cfg.on_target if is_target else cfg.on_sl
        action_on = rt.config.other.on_target_action_on if is_target else rt.config.other.on_sl_action_on

        if trailing and action_on.value == "OnTarget_Only" and is_target:
            # trailing only shouldn't fire OnTarget_Only — still exit
            pass
        if trailing and "Trailing_Only" in action_on.value:
            pass

        reason = "Target" if is_target else "SL"
        keep = action == OnAction.KEEP_LEG_RUNNING or action == OnAction.PYRAMIDING

        if action != OnAction.KEEP_LEG_RUNNING:
            self._exit_leg(rt, leg, reason=reason, keep_running=keep)

        # Move SL to cost on other legs
        if not is_target and rt.config.move_sl_to_cost:
            self._move_sl_to_cost(rt, exclude_leg_id=leg.config.id)

        if action == OnAction.NONE:
            return
        if action == OnAction.SQOFF_CURRENT_PORTFOLIO:
            self._square_off_portfolio(rt, f"Leg {leg.config.id} {reason}")
            return
        if action == OnAction.SQOFF_LEG:
            lid = cfg.on_target_leg_id if is_target else cfg.on_sl_leg_id
            if lid:
                for l in rt.legs:
                    if l.config.id == lid:
                        self._exit_leg(rt, l, reason=f"Linked from leg {leg.config.id}")
            return
        if action == OnAction.EXECUTE_LEG:
            lid = cfg.on_target_leg_id if is_target else cfg.on_sl_leg_id
            delay = rt.config.other.execute_legs_delay_seconds
            if delay:
                self._schedule(min(delay, 2), "execute_leg", rt.config.id, leg_id=lid)
            else:
                for l in rt.legs:
                    if l.config.id == lid and l.status in (LegStatus.IDLE, LegStatus.PENDING):
                        self._resolve_leg_strike(rt, l)
                        self._enter_leg(rt, l)
            return
        if action == OnAction.SQOFF_OTHER_PORTFOLIO:
            name = cfg.target_portfolio_name if is_target else cfg.sl_portfolio_name
            if name:
                for other in self.portfolios.values():
                    if other.config.name == name:
                        self._square_off_portfolio(other, f"From {rt.config.name}")
            return
        if action == OnAction.EXECUTE_OTHER_PORTFOLIO:
            name = cfg.target_portfolio_name if is_target else cfg.sl_portfolio_name
            delay = rt.config.other.execute_portfolio_delay_seconds
            if delay:
                self._schedule(
                    min(delay, 2), "execute_other_portfolio", rt.config.id, name=name
                )
            elif name:
                for other in self.portfolios.values():
                    if other.config.name == name and other.status == PortfolioStatus.DISABLED:
                        self.execute(other.config.id, manual=True)
            return
        if action in (OnAction.REEXECUTE_CURRENT_PORTFOLIO, OnAction.REEXECUTE):
            self._reexecute_portfolio(rt, reason)
            return
        if action == OnAction.REEXECUTE_PORTFOLIO_ON_COMPLETE:
            open_left = [l for l in rt.legs if l.status == LegStatus.OPEN]
            if not open_left:
                self._reexecute_portfolio(rt, reason)
            return
        if action == OnAction.REEXECUTE_PORTFOLIO_AT_ENTRY_PRICE:
            self._reexecute_portfolio(rt, reason, at_entry_price=True)
            return
        if action == OnAction.REEXECUTE_LEG:
            max_count = 0
            name = cfg.target_portfolio_name if is_target else cfg.sl_portfolio_name
            if name and str(name).isdigit():
                max_count = int(name)
            if max_count and leg.reexecute_count >= max_count:
                return
            if not self._leg_reexec_safety(rt, leg):
                return
            delay = rt.config.other.execute_legs_delay_seconds
            if delay:
                self._schedule(
                    min(delay, 2), "reexecute_leg", rt.config.id, leg_id=leg.config.id
                )
                leg.reexecute_count += 1
                return
            new_leg = self._clone_leg(rt, leg)
            self._resolve_leg_strike(rt, new_leg)
            self._enter_leg(rt, new_leg)
            leg.reexecute_count += 1
            return
        if action == OnAction.REENTRY:
            if rt.config.other.reentry.no_reentry_if_moved_sl_to_cost and leg.moved_sl_to_cost:
                return
            max_count = 0
            name = cfg.target_portfolio_name if is_target else cfg.sl_portfolio_name
            if name and str(name).isdigit():
                max_count = int(name)
            if max_count and leg.reentry_count >= max_count:
                return
            leg.status = LegStatus.REENTRY_WAITING
            leg.reentry_count += 1
            leg.notes.append("Waiting for ReEntry price")
            return
        if action == OnAction.PYRAMIDING:
            new_leg = self._clone_leg(rt, leg, same_strike=True)
            self._enter_leg(rt, new_leg)
            return
        if action == OnAction.SQOFF_LINKED_LEGS:
            ids = set(leg.linked_leg_ids + [leg.config.id, leg.parent_leg_id or -1])
            for l in rt.legs:
                if l.config.id in ids or leg.config.id in l.linked_leg_ids:
                    self._exit_leg(rt, l, reason="SqOff Linked")
            return
        if action == OnAction.REEXECUTE_AT_OPPOSITE_LEG_LTP:
            opposite = self._opposite_leg(rt, leg)
            if opposite and opposite.ltp:
                new_leg = self._clone_leg(rt, leg)
                new_leg.config.greek_selector.enabled = True
                new_leg.config.greek_selector.value_type = GreekValueType.NEAREST_PREMIUM
                new_leg.config.greek_selector.nearest_value = opposite.ltp
                new_leg.config.greek_selector.max_depth = 10
                rt.config.premium_greek_legs = True
                self._resolve_leg_strike(rt, new_leg)
                self._enter_leg(rt, new_leg)
            return
        if action == OnAction.KEEP_LEG_RUNNING:
            return

    def _move_sl_to_cost(self, rt: PortfolioRuntime, exclude_leg_id: int) -> None:
        for leg in rt.legs:
            if leg.config.id == exclude_leg_id or leg.status != LegStatus.OPEN:
                continue
            price = self._leg_price(rt, leg)
            unreal = self._leg_unrealized(leg, price)
            if unreal <= 0 or leg.avg_entry_price is None:
                continue
            # BEP = avg + 0.05%
            if leg.config.transaction == TransactionType.BUY:
                leg.sl_price = round(leg.avg_entry_price * 1.0005, 2)
            else:
                leg.sl_price = round(leg.avg_entry_price * 0.9995, 2)
            leg.trailed_sl = leg.sl_price
            leg.moved_sl_to_cost = True
            leg._trail_ref_price = price  # type: ignore
            leg.notes.append(f"SL moved to cost @ {leg.sl_price}")

    def _monitor_combined_tgt_sl(self, rt: PortfolioRuntime, *, sl_confirmed: bool = False) -> None:
        cfg = rt.config
        self._refresh_values(rt)
        pnl = rt.pnl
        cp = rt.value_per_lot if cfg.tgt_sl_on_per_lot else rt.value_all_lots

        # profit protection
        pp = cfg.combined_target.profit_protection
        if pp.if_profit_reaches and pnl >= pp.if_profit_reaches and pp.lock_minimum_profit_at is not None:
            if rt.locked_profit is None:
                rt.locked_profit = pp.lock_minimum_profit_at
                self._note(rt, f"Portfolio profit locked at {rt.locked_profit}")
        # Only exit on lock once profit has been above the lock floor (avoid arm+fire same tick)
        if rt.locked_profit is not None and pnl < rt.locked_profit:
            peak = getattr(rt, "_profit_lock_peak", None)
            if peak is not None and peak > rt.locked_profit:
                self._square_off_portfolio(rt, "Profit Lock")
                self._portfolio_on_action(rt, cfg.combined_target.on_target, True)
                return
        if rt.locked_profit is not None:
            rt._profit_lock_peak = max(getattr(rt, "_profit_lock_peak", pnl) or pnl, pnl)  # type: ignore

        if pp.for_every_increase and pp.trail_by and pnl > 0:
            steps = int(pnl // pp.for_every_increase)
            if steps > 0:
                rt.locked_profit = max(rt.locked_profit or 0, steps * pp.trail_by)

        # Target
        ct = cfg.combined_target
        if ct.target_type != TargetSLType.NONE and ct.target_value:
            if self._combined_target_hit(rt, ct.target_type, ct.target_value, pnl, cp):
                self._square_off_portfolio(rt, "Combined Target")
                self._portfolio_on_action(rt, ct.on_target, True)
                return

        # SL
        cs = cfg.combined_sl
        if cs.sl_type != TargetSLType.NONE:
            if self._combined_sl_hit(rt, cs, pnl, cp):
                wait = float(cs.sl_wait_seconds or 0)
                if wait and not sl_confirmed:
                    self._schedule(min(wait, 5), "combined_sl_confirm", rt.config.id)
                    return
                if wait and sl_confirmed:
                    self._refresh_values(rt)
                    if not self._combined_sl_hit(
                        rt,
                        cs,
                        rt.pnl,
                        rt.value_per_lot if cfg.tgt_sl_on_per_lot else rt.value_all_lots,
                    ):
                        return
                if cs.sqoff_only_loss_making:
                    for leg in rt.legs:
                        if leg.status == LegStatus.OPEN and self._leg_unrealized(leg, leg.ltp or 0) < 0:
                            self._exit_leg(rt, leg, reason="CombinedSL LossLeg")
                else:
                    self._square_off_portfolio(rt, "Combined SL")
                self._portfolio_on_action(rt, cs.on_sl, False)

        # Combined SL trailing (rupees)
        if cs.sl_type == TargetSLType.COMBINED_LOSS and cs.sl_trail.for_every_increase and cs.sl_trail.trail_by:
            if pnl > 0:
                steps = int(pnl // cs.sl_trail.for_every_increase)
                if steps > 0 and cs.sl_value:
                    base, _ = parse_value(cs.sl_value)
                    if base:
                        rt.trailed_sl = base - steps * cs.sl_trail.trail_by

    def _combined_target_hit(self, rt, ttype, value, pnl, cp) -> bool:
        val, kind = parse_value(value)
        if val is None:
            return False
        if ttype == TargetSLType.COMBINED_PROFIT:
            if kind == "percent" and rt.entry_combined_premium:
                target = abs(rt.entry_combined_premium) * val / 100 * instrument_master.lot_size(rt.config.symbol)
                return pnl >= target
            return pnl >= val
        if ttype == TargetSLType.COMBINED_PREMIUM:
            if cp is None or rt.entry_combined_premium is None:
                return False
            # credit: entry -200, tgt 10% -> -180
            if kind == "percent":
                target_cp = rt.entry_combined_premium * (1 - val / 100) if rt.entry_combined_premium < 0 else rt.entry_combined_premium * (1 + val / 100)
            else:
                # points improvement
                target_cp = rt.entry_combined_premium + val if rt.entry_combined_premium < 0 else rt.entry_combined_premium - val
                if rt.entry_combined_premium < 0:
                    target_cp = rt.entry_combined_premium + val  # less negative
            if rt.entry_combined_premium < 0:
                return cp >= target_cp  # e.g. -180 >= -180
            return cp <= target_cp
        if ttype == TargetSLType.ABSOLUTE_COMBINED_PREMIUM:
            return cp is not None and ((cp >= val) if (rt.entry_combined_premium or 0) < 0 else cp <= val)
        if ttype == TargetSLType.UNDERLYING_MOVEMENT:
            ul = rt.underlying_price
            if ul is None:
                return False
            if kind == "percent":
                # need entry underlying — use first leg
                entry_ul = next((l.entry_underlying for l in rt.legs if l.entry_underlying), None)
                if entry_ul is None:
                    return False
                target = entry_ul * (1 + val / 100)
                return ul >= target if val >= 0 else ul <= target
            if val > (ul * 0.5):
                return ul >= val if val >= ul else ul <= val
            entry_ul = next((l.entry_underlying for l in rt.legs if l.entry_underlying), ul)
            return ul >= entry_ul + val
        if ttype in (TargetSLType.DELTA, TargetSLType.THETA):
            g = rt.delta if ttype == TargetSLType.DELTA else rt.theta
            return g is not None and abs(g) >= abs(val)
        return False

    def _combined_sl_hit(self, rt, cs, pnl, cp) -> bool:
        ttype = cs.sl_type
        if ttype == TargetSLType.COMBINED_LOSS or ttype == TargetSLType.LOSS_AND_UNDERLYING_RANGE:
            sl_limit = rt.trailed_sl
            if sl_limit is None:
                val, kind = parse_value(cs.sl_value)
                if val is not None:
                    sl_limit = val
            if sl_limit is not None and pnl <= -abs(sl_limit):
                return True
            if ttype == TargetSLType.LOSS_AND_UNDERLYING_RANGE:
                ul = rt.underlying_price
                if ul is not None:
                    below, _ = parse_value(cs.underlying_range_below)
                    above, _ = parse_value(cs.underlying_range_above)
                    if below is not None and ul <= below:
                        return True
                    if above is not None and ul >= above:
                        return True
            return False
        if ttype in (TargetSLType.COMBINED_PREMIUM, TargetSLType.ABSOLUTE_COMBINED_PREMIUM):
            return self._combined_premium_sl_hit(rt, ttype, cs.sl_value, cp)
        if ttype == TargetSLType.UNDERLYING_MOVEMENT:
            return self._combined_target_hit(rt, ttype, cs.sl_value, pnl, cp)
        if ttype == TargetSLType.DELTA:
            if rt.delta is None:
                return False
            if cs.delta_below is not None and rt.delta <= cs.delta_below:
                return True
            if cs.delta_above is not None and rt.delta >= cs.delta_above:
                return True
        if ttype == TargetSLType.THETA:
            if rt.theta is None:
                return False
            if cs.theta_below is not None and rt.theta <= cs.theta_below:
                return True
            if cs.theta_above is not None and rt.theta >= cs.theta_above:
                return True
        return False

    def _combined_premium_sl_hit(self, rt, ttype, value, cp) -> bool:
        """Adverse combined-premium move (opposite of target improvement)."""
        val, kind = parse_value(value)
        if val is None or cp is None or rt.entry_combined_premium is None:
            return False
        entry = rt.entry_combined_premium
        if ttype == TargetSLType.ABSOLUTE_COMBINED_PREMIUM:
            # Absolute adverse level: credit worsens below -val, debit worsens above +val
            if entry < 0:
                return cp <= -abs(val)
            return cp >= abs(val)
        # CombinedPremium % or points — adverse from entry
        if kind == "percent":
            if entry < 0:
                # credit -200, SL 50% → -300
                sl_cp = entry * (1 + val / 100.0)
                return cp <= sl_cp
            sl_cp = entry * (1 + val / 100.0)
            return cp >= sl_cp
        if entry < 0:
            return cp <= entry - abs(val)
        return cp >= entry + abs(val)

    def _monitor_ce_pe_pnl(self, rt: PortfolioRuntime) -> None:
        extra = rt.config.extra
        ce_pnl = sum(l.pnl + self._leg_unrealized(l, l.ltp or 0) for l in rt.legs if l.config.option_type == OptionType.CE)
        pe_pnl = sum(l.pnl + self._leg_unrealized(l, l.ltp or 0) for l in rt.legs if l.config.option_type == OptionType.PE)
        if extra.all_ce_max_loss is not None and ce_pnl <= -abs(extra.all_ce_max_loss):
            for l in rt.legs:
                if l.config.option_type == OptionType.CE and l.status == LegStatus.OPEN:
                    self._exit_leg(rt, l, reason="CE Max Loss")
        if extra.all_ce_max_profit is not None and ce_pnl >= extra.all_ce_max_profit:
            for l in rt.legs:
                if l.config.option_type == OptionType.CE and l.status == LegStatus.OPEN:
                    self._exit_leg(rt, l, reason="CE Max Profit")
        if extra.all_pe_max_loss is not None and pe_pnl <= -abs(extra.all_pe_max_loss):
            for l in rt.legs:
                if l.config.option_type == OptionType.PE and l.status == LegStatus.OPEN:
                    self._exit_leg(rt, l, reason="PE Max Loss")
        if extra.all_pe_max_profit is not None and pe_pnl >= extra.all_pe_max_profit:
            for l in rt.legs:
                if l.config.option_type == OptionType.PE and l.status == LegStatus.OPEN:
                    self._exit_leg(rt, l, reason="PE Max Profit")

    def _portfolio_on_action(self, rt: PortfolioRuntime, action: OnAction, is_target: bool) -> None:
        if action in (OnAction.REEXECUTE, OnAction.REEXECUTE_CURRENT_PORTFOLIO):
            self._reexecute_portfolio(rt, "Combined")
        elif action == OnAction.REEXECUTE_AT_ENTRY_PRICE:
            self._reexecute_portfolio(rt, "Combined", at_entry_price=True)
        elif action == OnAction.SQOFF_OTHER_PORTFOLIO:
            name = rt.config.combined_target.portfolio_name if is_target else rt.config.combined_sl.portfolio_name
            if name:
                for other in self.portfolios.values():
                    if other.config.name == name:
                        self._square_off_portfolio(other, "Combined action")
        elif action == OnAction.EXECUTE_OTHER_PORTFOLIO:
            name = rt.config.combined_target.portfolio_name if is_target else rt.config.combined_sl.portfolio_name
            if name:
                for other in self.portfolios.values():
                    if other.config.name == name:
                        self.execute(other.config.id, manual=True)

    # ------------------------------------------------------------------ W&T / range / reentry
    def _check_wait_and_trade(self, rt: PortfolioRuntime, leg: LegRuntime) -> None:
        price = self._leg_price(rt, leg)
        target = leg.wait_and_trade_price
        if target is None:
            return

        # trail W&T
        if rt.config.other.trail_wait_and_trade and leg.config.wait_and_trade:
            val, kind = parse_value(leg.config.wait_and_trade)
            if val is not None and val < 0:
                # trail up with LTP keeping gap
                gap = abs(price * val / 100) if kind == "percent" else abs(val)
                new_wt = price - gap
                if leg.wait_and_trade_price is None or new_wt > leg.wait_and_trade_price:
                    leg.wait_and_trade_price = round(new_wt, 2)
                    target = leg.wait_and_trade_price

        wt_val, _ = parse_value(leg.config.wait_and_trade)
        hit = False
        if wt_val is not None and wt_val < 0:
            hit = price <= target
        else:
            hit = price >= target

        # force execute price
        if not hit and leg.force_execute_price is not None:
            if leg.config.transaction == TransactionType.SELL:
                hit = price <= leg.force_execute_price
            else:
                hit = price >= leg.force_execute_price

        if hit:
            if rt.config.other.cancel_other_side_on_one_activated:
                for other in rt.legs:
                    if other.config.id != leg.config.id and other.status == LegStatus.WAIT_AND_TRADE:
                        other.status = LegStatus.CANCELLED
                        other.notes.append("Cancelled — other side activated")
            self._enter_leg(rt, leg)
            if rt.config.extra.force_other_legs_on_wt:
                self._arm_force_other_wt(rt, leg)

    def _arm_force_other_wt(self, rt: PortfolioRuntime, triggered: LegRuntime) -> None:
        adj = rt.config.extra.wt_force_price_adjust
        for leg in rt.legs:
            if leg.status != LegStatus.WAIT_AND_TRADE or leg.config.id == triggered.config.id:
                continue
            base = self._leg_price(rt, leg)
            # reverse of WT direction
            val, kind = parse_value(adj)
            if val is not None:
                delta = base * val / 100 if kind == "percent" else val
                # original WT positive -> force negative
                wt_val, _ = parse_value(leg.config.wait_and_trade)
                if wt_val and wt_val > 0:
                    leg.force_execute_price = round(base - delta, 2)
                else:
                    leg.force_execute_price = round(base + delta, 2)
            if rt.config.extra.force_execute_time_seconds:
                # schedule via note — check elapsed in subsequent ticks
                leg._force_deadline = time.time() + rt.config.extra.force_execute_time_seconds  # type: ignore

        # process deadlines
        for leg in rt.legs:
            deadline = getattr(leg, "_force_deadline", None)
            if deadline and time.time() >= deadline and leg.status == LegStatus.WAIT_AND_TRADE:
                self._enter_leg(rt, leg)

    def _setup_range_breakout(self, rt: PortfolioRuntime) -> None:
        self._resolve_strikes(rt)
        for leg in rt.legs:
            if leg.config.idle:
                continue
            if leg.trading_symbol:
                market_data.reset_leg_range(leg.trading_symbol)
            leg.status = LegStatus.RANGE_BREAKOUT

    def _check_range_breakout(self, rt: PortfolioRuntime, leg: LegRuntime) -> None:
        if leg.range_high is None or leg.range_low is None:
            return
        price = self._leg_price(rt, leg)
        hit = False
        if leg.config.transaction == TransactionType.BUY and price >= leg.range_high:
            hit = True
        if leg.config.transaction == TransactionType.SELL and price <= leg.range_low:
            hit = True
        if hit:
            if rt.config.other.cancel_other_side_on_one_activated:
                for other in rt.legs:
                    if other.config.id != leg.config.id and other.status == LegStatus.RANGE_BREAKOUT:
                        other.status = LegStatus.CANCELLED
            self._enter_leg(rt, leg)

    def _check_reentry(self, rt: PortfolioRuntime, leg: LegRuntime) -> None:
        re = rt.config.other.reentry
        delay = re.min_delay_seconds
        if leg.exit_time and (self.now() - leg.exit_time).total_seconds() < delay:
            return
        target = leg.original_avg_entry_price if re.at_original_avg else leg.avg_entry_price
        if target is None:
            return
        price = self._leg_price(rt, leg)

        # trigger gate
        if re.trigger_on.value != "None":
            trigger = leg.sl_price if re.trigger_on.value == "SLPrice" else leg.original_avg_entry_price
            if trigger is None:
                trigger = target
            buf_val, buf_kind = parse_value(re.trigger_buffer)
            buf = 0.0
            if buf_val is not None:
                buf = trigger * buf_val / 100 if buf_kind == "percent" else buf_val
            if leg.config.transaction == TransactionType.SELL:
                gate = trigger + buf
                if price < gate and not getattr(leg, "_reentry_triggered", False):
                    return
            else:
                gate = trigger - buf
                if price > gate and not getattr(leg, "_reentry_triggered", False):
                    return
            leg._reentry_triggered = True  # type: ignore

        hit = price <= target if leg.config.transaction == TransactionType.SELL else price >= target
        if hit:
            new_leg = self._clone_leg(rt, leg, same_strike=True)
            # keep same strike for reentry
            new_leg.resolved_strike = leg.resolved_strike
            new_leg.trading_symbol = leg.trading_symbol
            self._enter_leg(rt, new_leg)
            leg.status = LegStatus.COMPLETED

    # ------------------------------------------------------------------ helpers
    def _reexecute_portfolio(self, rt: PortfolioRuntime, reason: str, at_entry_price: bool = False) -> None:
        cfg = rt.config
        if cfg.other.reexecute_count and rt.reexecute_count >= cfg.other.reexecute_count:
            self._note(rt, "ReExecute count exceeded")
            return
        if rt.last_execution_time:
            elapsed = (self.now() - rt.last_execution_time).total_seconds()
            if elapsed < cfg.other.portfolio_reexec_safety_seconds:
                self._note(rt, "ReExecute blocked by safety seconds")
                return

        delay = cfg.other.execute_portfolio_delay_seconds
        if delay:
            # Defer via schedule so we don't block other books under the lock.
            # Mark count now so safety checks see the intent.
            rt.reexecute_count += 1
            self._schedule(
                min(delay, 2),
                "reexecute_portfolio",
                rt.config.id,
                reason=reason,
                at_entry_price=at_entry_price,
                from_reexecute_count=rt.reexecute_count,
            )
            return

        new_cfg = copy.deepcopy(cfg)
        rt.reexecute_count += 1
        new_cfg.id = __import__("uuid").uuid4().hex[:12]
        base = cfg.original_name if hasattr(cfg, "original_name") and cfg.original_name else cfg.name.split("_REX")[0]
        new_cfg.name = f"{base}_REX{rt.reexecute_count}"
        if "_REX" in cfg.name:
            pass
        new_rt = self.create_portfolio(new_cfg)
        new_rt.original_name = base
        new_rt.reexecute_count = rt.reexecute_count
        if at_entry_price and rt.entry_combined_premium is not None:
            new_rt.config.entry.execution_mode = PortfolioExecutionMode.COMBINED_PREMIUM
            new_rt.config.entry.entry_price = rt.entry_combined_premium
            new_rt.status = PortfolioStatus.MONITORING
            self._note(new_rt, f"ReExec at entry price {rt.entry_combined_premium} ({reason})")
        else:
            self.execute(new_rt.config.id, manual=True)
            self._note(new_rt, f"ReExecuted from {cfg.name} ({reason})")

    def _clone_leg(self, rt: PortfolioRuntime, leg: LegRuntime, same_strike: bool = False) -> LegRuntime:
        new_id = max((l.config.id for l in rt.legs), default=0) + 1
        cfg = copy.deepcopy(leg.config)
        cfg.id = new_id
        cfg.idle = False
        new_leg = LegRuntime(config=cfg, status=LegStatus.PENDING)
        new_leg.parent_leg_id = leg.config.id
        new_leg.order_generation = int(getattr(leg, "order_generation", 0) or 0) + 1
        leg.linked_leg_ids.append(new_id)
        new_leg.linked_leg_ids = list(set(leg.linked_leg_ids + [leg.config.id]))
        if same_strike:
            new_leg.resolved_strike = leg.resolved_strike
            new_leg.trading_symbol = leg.trading_symbol
        rt.legs.append(new_leg)
        rt.config.legs.append(cfg)
        return new_leg

    def _opposite_leg(self, rt: PortfolioRuntime, leg: LegRuntime) -> Optional[LegRuntime]:
        want = OptionType.PE if leg.config.option_type == OptionType.CE else OptionType.CE
        for l in rt.legs:
            if l.config.option_type == want and l.status == LegStatus.OPEN:
                return l
        return None

    def _leg_reexec_safety(self, rt: PortfolioRuntime, leg: LegRuntime) -> bool:
        if not leg.entry_time:
            return True
        need = float(
            getattr(rt.config.other, "leg_reexec_safety_seconds", None)
            or getattr(rt.config, "leg_reexec_safety_seconds", None)
            or 3
        )
        return (self.now() - leg.entry_time).total_seconds() >= need

    def _underlying_price(self, cfg: PortfolioConfig) -> float:
        if cfg.underlying == UnderlyingType.FUTURE:
            return market_data.get_future(cfg.symbol)
        return market_data.get_spot(cfg.symbol)

    def _leg_price(self, rt: PortfolioRuntime, leg: LegRuntime) -> float:
        if not leg.trading_symbol:
            return leg.ltp or 0.0
        q = market_data.quote(leg.trading_symbol, rt.config.symbol)
        if not q:
            return leg.ltp or 0.0
        is_buy = leg.config.transaction == TransactionType.BUY
        # For monitoring existing position, use LTP primarily; BidAsk for live valuation
        return self._select_price(rt.config.price_type, q, is_buy)

    def _select_price(self, price_type: PriceType, q, is_buy: bool) -> float:
        if price_type == PriceType.LTP:
            return q.ltp
        if price_type == PriceType.BID_ASK:
            return q.ask if is_buy else q.bid
        # BidAskAvg
        if is_buy:
            depths = q.depth_asks or [q.ask]
        else:
            depths = q.depth_bids or [q.bid]
        return sum(depths) / len(depths)

    def _price_for_order(self, rt, leg, q, is_entry: bool) -> Optional[float]:
        cfg = rt.config
        ot = cfg.entry.order_type if is_entry else cfg.exit.order_type
        if ot == OrderType.MARKET:
            return None
        is_buy = leg.config.transaction == TransactionType.BUY
        if not is_entry:
            is_buy = not is_buy
        base = self._select_price(cfg.price_type, q, is_buy)
        adj = cfg.entry.limit_price_adjust if is_entry else cfg.exit.limit_price_adjust
        return adjust_price(base, adj, is_buy)

    def _leg_unrealized(self, leg: LegRuntime, price: float) -> float:
        if leg.avg_entry_price is None or leg.filled_qty <= 0:
            return 0.0
        if leg.config.transaction == TransactionType.BUY:
            return (price - leg.avg_entry_price) * leg.filled_qty
        return (leg.avg_entry_price - price) * leg.filled_qty

    def _refresh_values(self, rt: PortfolioRuntime) -> None:
        cfg = rt.config
        rt.underlying_price = self._underlying_price(cfg)
        total = 0.0
        per_lot = 0.0
        pnl = 0.0
        delta = theta = gamma = vega = 0.0
        lot_size = instrument_master.lot_size(cfg.symbol)
        active = 0

        for leg in rt.legs:
            if leg.status in (LegStatus.CANCELLED, LegStatus.REJECTED):
                continue
            # ensure symbol
            if not leg.trading_symbol and leg.config.option_type != OptionType.FUT:
                if leg.resolved_strike or leg.config.strike or leg.config.relative_strike:
                    try:
                        self._resolve_leg_strike(rt, leg)
                    except Exception:
                        pass
            if not leg.trading_symbol:
                continue
            q = market_data.quote(leg.trading_symbol, cfg.symbol)
            if not q:
                continue
            price = self._select_price(cfg.price_type, q, leg.config.transaction == TransactionType.BUY)
            leg.ltp = price
            leg.bid = q.bid
            leg.ask = q.ask

            if leg.status != LegStatus.IDLE:
                sp = signed_premium(leg.config.transaction.value, price, leg.config.lots)
                total += signed_premium(leg.config.transaction.value, price, leg.config.lots) * lot_size
                per_lot += signed_premium(leg.config.transaction.value, price, 1)
                active += 1

            if leg.status in (LegStatus.OPEN, LegStatus.PARTIAL):
                pnl += leg.pnl + self._leg_unrealized(leg, price)

            if leg.config.option_type in (OptionType.CE, OptionType.PE) and leg.resolved_strike and leg.config.expiry:
                g = bs_greeks(
                    rt.underlying_price or q.ltp,
                    leg.resolved_strike,
                    leg.config.expiry,
                    price,
                    leg.config.option_type == OptionType.CE,
                )
                sign = 1 if leg.config.transaction == TransactionType.BUY else -1
                qty_lots = leg.config.lots
                leg.delta = g.delta * sign
                leg.theta = g.theta * sign
                leg.gamma = g.gamma * sign
                leg.vega = g.vega * sign
                leg.iv = g.iv
                delta += g.delta * sign * qty_lots
                theta += g.theta * sign * qty_lots
                gamma += g.gamma * sign * qty_lots
                vega += g.vega * sign * qty_lots

        rt.value_all_lots = round(total, 2) if active else None
        rt.value_per_lot = round(per_lot, 2) if active else None
        rt.current_combined_premium = rt.value_per_lot
        rt.pnl = round(pnl, 2)
        rt.delta = round(delta, 4)
        rt.theta = round(theta, 4)
        rt.gamma = round(gamma, 6)
        rt.vega = round(vega, 4)

    def _premium_gap_ok(self, rt: PortfolioRuntime) -> bool:
        if not rt.config.premium_gap:
            return True
        legs = [l for l in rt.legs if not l.config.idle][:2]
        if len(legs) < 2:
            return True
        for l in legs:
            if not l.trading_symbol:
                self._resolve_leg_strike(rt, l)
        p1 = self._leg_price(rt, legs[0])
        p2 = self._leg_price(rt, legs[1])
        return premium_gap_ok(p1, p2, rt.config.premium_gap)

    def _setup_combined_wt(self, rt: PortfolioRuntime) -> None:
        self._refresh_values(rt)
        cp = rt.value_per_lot
        if cp is None:
            return
        wt = wait_and_trade_price(abs(cp), rt.config.extra.combined_wait_and_trade)
        # store on runtime
        rt._combined_wt = wt  # type: ignore
        # sign preserve
        if cp < 0 and wt is not None:
            # for credit, positive WT% means wait for higher absolute credit? Doc: apply WT then wait to cross
            val, kind = parse_value(rt.config.extra.combined_wait_and_trade)
            if val is not None:
                if kind == "percent":
                    rt._combined_wt = round(cp * (1 + val / 100), 2)  # type: ignore
                else:
                    rt._combined_wt = round(cp + val, 2)  # type: ignore

    def _check_gap_conditions(self, rt: PortfolioRuntime) -> bool:
        symbol = rt.config.symbol
        spot = market_data.get_spot(symbol)
        prev = market_data.prev_close(symbol)
        day_open = market_data.day_open(symbol)
        gap_pct = ((day_open - prev) / prev) * 100 if prev else 0
        e = rt.config.extra
        if e.min_gap_up is not None and gap_pct < e.min_gap_up:
            return False
        if e.max_gap_up is not None and gap_pct > e.max_gap_up:
            return False
        if e.min_gap_down is not None and gap_pct > -abs(e.min_gap_down):
            return False
        if e.max_gap_down is not None and gap_pct < -abs(e.max_gap_down):
            return False
        if e.day_open_condition:
            ph, pl = market_data.prev_high(symbol), market_data.prev_low(symbol)
            cond = e.day_open_condition
            if cond == "AbovePDH" and day_open <= ph:
                return False
            if cond == "BelowPDL" and day_open >= pl:
                return False
            if cond == "Inside" and not (pl <= day_open <= ph):
                return False
        return True

    def _day_allowed(self, cfg: PortfolioConfig, now: datetime) -> bool:
        """True if today is in cfg.run_on_days. Empty run_on_days → allow all days.
        Weekends are not hard-rejected; they simply fail the membership check unless
        run_on_days is empty (Sat/Sun are absent from DAY_MAP / DayOfWeek).
        """
        if not cfg.run_on_days:
            return True
        day = DAY_MAP.get(now.weekday())
        if day is None:
            return False
        return day in cfg.run_on_days

    def _premium_better_or_equal(self, current: float, entry: float) -> bool:
        # credit (neg): current <= entry is better (more credit). Doc says entry 200 debit executes if current 200 getting better lower.
        # For credit entry -90, current -100 is better and executes for CombinedPremium.
        if entry < 0:
            return current <= entry
        return current <= entry

    def _crossed(self, prev: float, cur: float, level: float) -> bool:
        return (prev < level <= cur) or (prev > level >= cur)

    def _slice_qty(self, rt: PortfolioRuntime, qty: int, lot_size: int) -> list[int]:
        from app.market.qty_rules import resolve_lot_and_freeze, slice_quantity

        lot, freeze = resolve_lot_and_freeze(rt.config.symbol)
        lot = max(1, int(lot_size or lot))
        cfg = rt.config.other
        lots_per = None
        if cfg.order_slicing.value != "NotReqd":
            lots_per = max(1, int(cfg.lots_per_order or 1))
        return slice_quantity(qty, lot, freeze, lots_per_order=lots_per)

    def _calc_part_qty(self, leg: LegRuntime, value: str, action: str, lot_size: int) -> int:
        from app.market.qty_rules import align_qty

        val, kind = parse_value(value)
        if val is None:
            return 0
        lot = max(1, int(lot_size or 1))
        if kind == "percent":
            base = leg.filled_qty if action == "exit" else (leg.qty or leg.filled_qty)
            qty = int(base * val / 100)
        else:
            qty = int(val * lot)
        qty = align_qty(qty, lot)
        if action == "exit":
            qty = min(qty, align_qty(leg.filled_qty, lot) or leg.filled_qty)
        return qty

    def _place_broker_sl(self, rt: PortfolioRuntime, leg: LegRuntime) -> None:
        from app.core.settings import get_settings

        if get_settings().is_live:
            # Jainam exchange SL placement is not implemented — never fake a protective order.
            self._note(
                rt,
                f"Leg {leg.config.id}: Leg SL at Broker ignored in LIVE (not supported) — engine SL monitor only",
                level="warn",
            )
            return
        if not leg.sl_price or not leg.trading_symbol:
            return
        txn = (
            TransactionType.SELL
            if leg.config.transaction == TransactionType.BUY
            else TransactionType.BUY
        )
        order = Order(
            portfolio_id=rt.config.id,
            portfolio_name=rt.config.name,
            leg_id=leg.config.id,
            exchange=rt.config.exchange,
            trading_symbol=leg.trading_symbol,
            transaction=txn,
            option_type=leg.config.option_type,
            product=rt.config.product,
            order_type=OrderType.SL_LIMIT,
            qty=leg.filled_qty,
            price=leg.sl_price,
            trigger_price=leg.sl_price,
            strategy_tag=rt.config.strategy_tag,
            is_exit=True,
            is_sl_order=True,
        )
        # In simulator, leave as OPEN SL
        order.status = __import__("app.core.enums", fromlist=["OrderStatus"]).OrderStatus.OPEN
        order.message = "SL at broker (sim)"
        broker.orders[order.id] = order
        leg.sl_order_id = order.id

    def _add_dynamic_hedges(self, rt: PortfolioRuntime) -> None:
        dh = rt.config.dynamic_hedge
        if not dh.enabled:
            return
        underlying = rt.underlying_price or self._underlying_price(rt.config)
        step = dh.strike_step or instrument_master.strike_step(rt.config.symbol, rt.config.strike_step)
        if dh.nifty_500_strikes_only and rt.config.symbol in ("NIFTY", "BANKNIFTY"):
            step = 500
        atm = atm_strike(underlying, step)
        exp = rt.config.expiry or date.today()
        prefer = str(getattr(dh, "prefer_side", None) or "OTM").upper()

        for leg in list(rt.legs):
            if not leg.config.hedge_required or leg.config.transaction != TransactionType.SELL:
                continue
            if leg.status != LegStatus.OPEN:
                continue
            opt = leg.config.option_type
            best = None
            best_px = 1e9
            # Candidate strikes by prefer_side: OTM away from spot, ITM toward/through, BOTH
            candidates: list[float] = []
            for d in range(dh.min_hedge_distance, dh.max_hedge_distance + 1):
                if prefer in ("OTM", "BOTH"):
                    if opt == OptionType.CE:
                        candidates.append(round_to_strike(atm + d * step, step))
                    else:
                        candidates.append(round_to_strike(atm - d * step, step))
                if prefer in ("ITM", "BOTH"):
                    if opt == OptionType.CE:
                        candidates.append(round_to_strike(atm - d * step, step))
                    else:
                        candidates.append(round_to_strike(atm + d * step, step))
            seen: set[float] = set()
            for strike in candidates:
                if strike in seen or strike <= 0:
                    continue
                seen.add(strike)
                tsym = trading_symbol(rt.config.symbol, exp, strike, opt)
                q = market_data.quote(tsym, rt.config.symbol)
                if not q or q.ltp > dh.max_premium:
                    continue
                if dh.max_bid_ask_spread and abs(q.ask - q.bid) > dh.max_bid_ask_spread:
                    continue
                if q.ltp < best_px:
                    best_px = q.ltp
                    best = (strike, tsym)
            if not best:
                if dh.unsatisfied_action == "StopPortfolio":
                    self._note(rt, "Hedge not found — stopping")
                    self._square_off_portfolio(rt, "HedgeFail")
                    return
                continue
            hedge_cfg = LegConfig(
                id=max(l.config.id for l in rt.legs) + 1,
                transaction=TransactionType.BUY,
                option_type=opt,
                lots=leg.config.lots,
                strike=best[0],
                expiry=exp,
            )
            hedge = LegRuntime(config=hedge_cfg, status=LegStatus.PENDING)
            hedge.resolved_strike = best[0]
            hedge.trading_symbol = best[1]
            rt.legs.append(hedge)
            rt.config.legs.append(hedge_cfg)
            self._enter_leg(rt, hedge)

    def _tick_strategy_limits(self) -> None:
        for tag, strat in self.strategies.items():
            pnl = sum(
                rt.pnl for rt in self.portfolios.values() if rt.config.strategy_tag == tag
            )
            strat.pnl = pnl
            if strat.max_profit is not None and pnl >= strat.max_profit:
                self.strategy_square_off(tag)
            if strat.max_loss is not None and pnl <= -abs(strat.max_loss):
                self.strategy_square_off(tag)
                self.trip_loss_kill(
                    f"Strategy {tag} max_loss hit (pnl={pnl:.2f}, limit={strat.max_loss})"
                )
            pl = strat.profit_lock
            if pl.if_profit_reaches and pnl >= pl.if_profit_reaches and pl.lock_minimum_profit_at:
                if not hasattr(strat, "_locked"):
                    strat._locked = pl.lock_minimum_profit_at  # type: ignore
                elif pnl <= strat._locked:  # type: ignore
                    self.strategy_square_off(tag)

    def _tick_user_limits(self) -> str | None:
        """Apply user PnL limits. Returns account-flat reason when LIVE max_loss trips."""
        from app.core.settings import get_settings

        flat_reason: str | None = None
        for user in self.users.values():
            pnl = sum(rt.pnl for rt in self.portfolios.values())
            user.pnl = pnl
            if user.max_profit is not None and pnl >= user.max_profit:
                self.user_square_off(user.id)
            if user.max_loss is not None and pnl <= -abs(user.max_loss):
                # Engine flatten + trip kill (LIVE API user-sqoff remains blocked;
                # this path is the monitor kill switch).
                self.user_square_off(user.id)
                self.trip_loss_kill(
                    f"User {user.id} max_loss hit (pnl={pnl:.2f}, limit={user.max_loss})"
                )
                if get_settings().is_live:
                    flat_reason = f"User max_loss account flat ({user.id})"
        return flat_reason

    def _require(self, pid: str) -> PortfolioRuntime:
        rt = self.portfolios.get(pid)
        if not rt:
            raise KeyError(f"Portfolio {pid} not found")
        return rt


engine = PortfolioEngine()