"""Pydantic domain models for portfolios, legs, orders and strategies."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from app.core.enums import (
    ConditionOp,
    DayOfWeek,
    Exchange,
    GreekSide,
    GreekValueType,
    LegsExecution,
    LegStatus,
    MonitoringType,
    OnAction,
    OnLegFail,
    OnSLActionOn,
    OnTargetActionOn,
    OnWaitAction,
    OptionType,
    OrderSlicing,
    OrderStatus,
    OrderType,
    PortfolioExecutionMode,
    PortfolioStatus,
    PredefinedStrategy,
    PriceType,
    Product,
    ReEntryTriggerOn,
    RelativeStrike,
    StrikeSelection,
    TargetSLType,
    TransactionType,
    UnderlyingType,
)


def _id() -> str:
    return uuid4().hex[:12]


class ProfitLockTrail(BaseModel):
    if_profit_reaches: Optional[float] = None
    lock_minimum_profit_at: Optional[float] = None
    for_every_increase: Optional[float] = None
    trail_by: Optional[float] = None


class SLTrail(BaseModel):
    for_every_increase: Optional[str] = None  # points or % e.g. "3%" or "5"
    trail_sl_by: Optional[str] = None


class GreekStrikeSelector(BaseModel):
    enabled: bool = False
    value_type: GreekValueType = GreekValueType.PREMIUM
    between_low: Optional[float] = None
    between_high: Optional[float] = None
    nearest_value: Optional[float] = None
    condition: ConditionOp = ConditionOp.NONE
    max_depth: int = 5
    side: GreekSide = GreekSide.BOTH


class LegConfig(BaseModel):
    id: int = 1
    idle: bool = False
    transaction: TransactionType = TransactionType.SELL
    option_type: OptionType = OptionType.CE
    lots: int = 1
    strike: Optional[float] = None
    relative_strike: Optional[RelativeStrike] = RelativeStrike.ATM
    expiry: Optional[date] = None
    hedge_required: bool = False
    wait_and_trade: Optional[str] = None  # e.g. "-1%" or "5"

    target_type: TargetSLType = TargetSLType.NONE
    target_value: Optional[str] = None
    sl_type: TargetSLType = TargetSLType.NONE
    sl_value: Optional[str] = None

    profit_lock: ProfitLockTrail = Field(default_factory=ProfitLockTrail)
    sl_trail: SLTrail = Field(default_factory=SLTrail)
    sl_wait_seconds: Optional[float] = None

    on_target: OnAction = OnAction.NONE
    on_sl: OnAction = OnAction.NONE
    on_target_leg_id: Optional[int] = None
    on_sl_leg_id: Optional[int] = None
    target_portfolio_name: Optional[str] = None
    sl_portfolio_name: Optional[str] = None

    start_time: Optional[time] = None
    start_datetime: Optional[datetime] = None
    spread_limit: Optional[float] = None

    greek_selector: GreekStrikeSelector = Field(default_factory=GreekStrikeSelector)
    breakout_not_required: bool = False


class LegRuntime(BaseModel):
    config: LegConfig
    status: LegStatus = LegStatus.PENDING
    resolved_strike: Optional[float] = None
    symbol_token: Optional[str] = None
    trading_symbol: Optional[str] = None
    ltp: Optional[float] = None
    bid: Optional[float] = None
    ask: Optional[float] = None
    avg_entry_price: Optional[float] = None
    original_avg_entry_price: Optional[float] = None
    qty: int = 0
    filled_qty: int = 0
    remaining_qty: int = 0
    pnl: float = 0.0
    target_price: Optional[float] = None
    sl_price: Optional[float] = None
    locked_profit: Optional[float] = None
    trailed_target: Optional[float] = None
    trailed_sl: Optional[float] = None
    wait_and_trade_price: Optional[float] = None
    force_execute_price: Optional[float] = None
    range_high: Optional[float] = None
    range_low: Optional[float] = None
    delta: Optional[float] = None
    theta: Optional[float] = None
    gamma: Optional[float] = None
    vega: Optional[float] = None
    iv: Optional[float] = None
    reentry_count: int = 0
    reexecute_count: int = 0
    linked_leg_ids: list[int] = Field(default_factory=list)
    parent_leg_id: Optional[int] = None
    moved_sl_to_cost: bool = False
    entry_underlying: Optional[float] = None
    entry_time: Optional[datetime] = None
    exit_price: Optional[float] = None
    exit_time: Optional[datetime] = None
    order_ids: list[str] = Field(default_factory=list)
    sl_order_id: Optional[str] = None
    # Durable AppOrderID ↔ leg mapping (survives restart via portfolio snapshot)
    broker_orders: dict[str, str] = Field(default_factory=dict)  # client_order_id → app_order_id
    pending_fills: list[dict] = Field(default_factory=list)
    # Bumped when a new trading intent starts (re-entry / re-exec) — keeps idempotency keys stable
    order_generation: int = 0
    # Scheduled SL confirm (mono timestamp) — replaces sleep under lock
    sl_confirm_after: Optional[float] = None
    notes: list[str] = Field(default_factory=list)


class RangeBreakoutSettings(BaseModel):
    enabled: bool = False
    opposite_side_sl: bool = False
    range_end_time: Optional[time] = None
    range_buffer: Optional[str] = None  # points or %
    breakout_not_req_legs: list[int] = Field(default_factory=list)


class DynamicHedgeSettings(BaseModel):
    enabled: bool = False
    min_hedge_distance: int = 10
    max_hedge_distance: int = 40
    max_premium: float = 5.0
    unsatisfied_action: str = "StopPortfolio"  # StopPortfolio | ContinueWithoutHedge
    max_ce_pe_spread: Optional[float] = None
    max_bid_ask_spread: Optional[float] = None
    strike_step: Optional[float] = None
    nifty_500_strikes_only: bool = False
    # OTM = away from spot (default); ITM = toward/through spot; BOTH = search both sides
    prefer_side: str = "OTM"  # ITM | OTM | BOTH


class ExtraConditions(BaseModel):
    min_gap_up: Optional[float] = None
    max_gap_up: Optional[float] = None
    min_gap_down: Optional[float] = None
    max_gap_down: Optional[float] = None
    day_open_condition: Optional[str] = None  # AbovePDH, BelowPDL, etc.
    combined_wait_and_trade: Optional[str] = None
    leg_day_open_condition: Optional[str] = None
    leg_min_day_change: Optional[float] = None
    leg_day_change_positive: bool = True
    if_leg_condition_fails: str = "StopPortfolio"
    wt_monitoring: MonitoringType = MonitoringType.REALTIME
    wt_minute_or_interval: int = 1
    force_other_legs_on_wt: bool = False
    wt_force_price_adjust: Optional[str] = None
    force_execute_time_seconds: Optional[float] = None
    all_ce_max_profit: Optional[float] = None
    all_ce_max_loss: Optional[float] = None
    all_pe_max_profit: Optional[float] = None
    all_pe_max_loss: Optional[float] = None


class EntrySettings(BaseModel):
    execution_mode: PortfolioExecutionMode = PortfolioExecutionMode.MANUAL
    entry_price: Optional[float] = None
    underlying_level: Optional[float] = None
    order_type: OrderType = OrderType.MARKET
    limit_price_adjust: Optional[str] = None
    wait_seconds: Optional[float] = None
    on_wait_action: OnWaitAction = OnWaitAction.CONVERT_TO_MARKET


class ExitSettings(BaseModel):
    order_type: OrderType = OrderType.MARKET
    limit_price_adjust: Optional[str] = None
    wait_seconds: Optional[float] = None
    exit_sell_trades_first: bool = True
    stop_if_no_positions: bool = False
    on_complete_reexecute: bool = False


class CombinedTargetSettings(BaseModel):
    target_type: TargetSLType = TargetSLType.NONE
    target_value: Optional[str] = None
    on_target: OnAction = OnAction.NONE
    portfolio_name: Optional[str] = None
    profit_protection: ProfitLockTrail = Field(default_factory=ProfitLockTrail)


class CombinedSLSettings(BaseModel):
    sl_type: TargetSLType = TargetSLType.NONE
    sl_value: Optional[str] = None
    underlying_range_below: Optional[str] = None
    underlying_range_above: Optional[str] = None
    delta_below: Optional[float] = None
    delta_above: Optional[float] = None
    theta_below: Optional[float] = None
    theta_above: Optional[float] = None
    sl_wait_seconds: Optional[float] = None
    sqoff_only_loss_making: bool = False
    on_sl: OnAction = OnAction.NONE
    portfolio_name: Optional[str] = None
    sl_trail: ProfitLockTrail = Field(default_factory=ProfitLockTrail)


class ReEntrySettings(BaseModel):
    monitoring_type: MonitoringType = MonitoringType.REALTIME
    minute_or_interval: int = 1
    min_delay_seconds: float = 0.0
    at_original_avg: bool = True
    order_type: OrderType = OrderType.MARKET
    trigger_on: ReEntryTriggerOn = ReEntryTriggerOn.NONE
    trigger_buffer: Optional[str] = None
    no_reentry_if_moved_sl_to_cost: bool = True


class OtherSettings(BaseModel):
    keep_users_in_sync: bool = False
    trail_wait_and_trade: bool = False
    execute_legs_delay_seconds: float = 0.0
    execute_portfolio_delay_seconds: float = 0.0
    straddle_width_multiplier: Optional[float] = None
    delay_between_legs_seconds: float = 0.0
    on_target_action_on: OnTargetActionOn = OnTargetActionOn.ON_TARGET_N_TRAILING_BOTH
    on_sl_action_on: OnSLActionOn = OnSLActionOn.ON_SL_N_TRAILING_BOTH
    reexecute_count: int = 0
    portfolio_reexec_safety_seconds: float = 5.0
    leg_reexec_safety_seconds: float = 3.0
    cancel_other_side_on_one_activated: bool = False
    order_slicing: OrderSlicing = OrderSlicing.NOT_REQD
    lots_per_order: int = 1
    slicing_wait_seconds: float = 0.1
    reentry: ReEntrySettings = Field(default_factory=ReEntrySettings)
    positional_tgt_start: time = time(9, 15)
    positional_tgt_end: time = time(15, 30)
    positional_sl_start: time = time(9, 15)
    positional_sl_end: time = time(15, 30)
    leg_tgt_monitoring: MonitoringType = MonitoringType.REALTIME
    leg_tgt_minute_or_interval: int = 1
    leg_sl_monitoring: MonitoringType = MonitoringType.REALTIME
    leg_sl_minute_or_interval: int = 1
    combined_monitoring: MonitoringType = MonitoringType.REALTIME
    combined_minute_or_interval: int = 1


class PortfolioConfig(BaseModel):
    id: str = Field(default_factory=_id)
    name: str = "Portfolio"
    exchange: Exchange = Exchange.NSEFO
    symbol: str = "NIFTY"
    expiry: Optional[date] = None
    default_lots: int = 1
    predefined_strategy: PredefinedStrategy = PredefinedStrategy.CUSTOM
    strike_selection: StrikeSelection = StrikeSelection.RELATIVE
    underlying: UnderlyingType = UnderlyingType.SPOT
    price_type: PriceType = PriceType.LTP
    strike_step: Optional[float] = None
    move_sl_to_cost: bool = False
    positional: bool = False
    buy_trades_first: bool = True
    allow_far_strikes: bool = False
    implied_future: bool = False
    trail_sl_only_after_move_to_cost: bool = False
    leg_sl_at_broker: bool = False
    tgt_sl_on_per_lot: bool = True
    premium_greek_legs: bool = False

    product: Product = Product.MIS
    strategy_tag: str = "DEFAULT"
    on_leg_fail: OnLegFail = OnLegFail.EXIT_PLACED_LEGS
    legs_execution: LegsExecution = LegsExecution.PARALLEL
    qty_by_exposure: Optional[float] = None
    max_lots: Optional[int] = None
    premium_gap: Optional[str] = None

    run_on_days: list[DayOfWeek] = Field(
        default_factory=lambda: [
            DayOfWeek.MON,
            DayOfWeek.TUE,
            DayOfWeek.WED,
            DayOfWeek.THU,
            DayOfWeek.FRI,
        ]
    )
    start_time: Optional[time] = time(9, 20)
    end_time: Optional[time] = time(15, 20)
    sqoff_time: Optional[time] = time(15, 25)

    legs: list[LegConfig] = Field(default_factory=list)
    entry: EntrySettings = Field(default_factory=EntrySettings)
    exit: ExitSettings = Field(default_factory=ExitSettings)
    range_breakout: RangeBreakoutSettings = Field(default_factory=RangeBreakoutSettings)
    dynamic_hedge: DynamicHedgeSettings = Field(default_factory=DynamicHedgeSettings)
    extra: ExtraConditions = Field(default_factory=ExtraConditions)
    combined_target: CombinedTargetSettings = Field(default_factory=CombinedTargetSettings)
    combined_sl: CombinedSLSettings = Field(default_factory=CombinedSLSettings)
    other: OtherSettings = Field(default_factory=OtherSettings)

    enabled: bool = True
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class PortfolioRuntime(BaseModel):
    config: PortfolioConfig
    status: PortfolioStatus = PortfolioStatus.DRAFT
    legs: list[LegRuntime] = Field(default_factory=list)
    entry_combined_premium: Optional[float] = None
    current_combined_premium: Optional[float] = None
    value_all_lots: Optional[float] = None
    value_per_lot: Optional[float] = None
    pnl: float = 0.0
    delta: Optional[float] = None
    theta: Optional[float] = None
    gamma: Optional[float] = None
    vega: Optional[float] = None
    underlying_price: Optional[float] = None
    locked_profit: Optional[float] = None
    trailed_sl: Optional[float] = None
    reexecute_count: int = 0
    original_name: Optional[str] = None
    last_execution_time: Optional[datetime] = None
    messages: list[str] = Field(default_factory=list)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class Order(BaseModel):
    id: str = Field(default_factory=_id)
    # Stable client key sent as orderUniqueIdentifier; survives AppOrderID overwrite of id
    client_order_id: Optional[str] = None
    app_order_id: Optional[str] = None
    portfolio_id: str
    portfolio_name: str
    leg_id: int
    exchange: Exchange
    trading_symbol: str
    transaction: TransactionType
    option_type: OptionType
    product: Product
    order_type: OrderType
    qty: int
    price: Optional[float] = None
    trigger_price: Optional[float] = None
    filled_qty: int = 0
    avg_price: Optional[float] = None
    status: OrderStatus = OrderStatus.PENDING
    strategy_tag: str = "DEFAULT"
    is_exit: bool = False
    is_sl_order: bool = False
    message: str = ""
    placed_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class Position(BaseModel):
    id: str = Field(default_factory=_id)
    portfolio_id: str
    portfolio_name: str
    leg_id: int
    exchange: Exchange
    trading_symbol: str
    option_type: OptionType
    product: Product
    transaction: TransactionType
    qty: int
    avg_price: float
    ltp: float = 0.0
    pnl: float = 0.0  # UnrealizedMTM + RealizedMTM (broker net)
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    mtm: float = 0.0
    strategy_tag: str = "DEFAULT"
    strike: Optional[float] = None
    expiry: Optional[date] = None
    exchange_instrument_id: Optional[int] = None


class StrategyGroupDefaults(BaseModel):
    """Full shared settings for a strategy tag — cascaded onto every portfolio in the group."""

    # —— Portfolio flags (checkboxes) ——
    product: Optional[str] = "NRML"
    buy_trades_first: Optional[bool] = True
    tgt_sl_on_per_lot: Optional[bool] = True
    move_sl_to_cost: Optional[bool] = True
    positional: Optional[bool] = False
    implied_future: Optional[bool] = True
    allow_far_strikes: Optional[bool] = True
    premium_greek_legs: Optional[bool] = True
    leg_sl_at_broker: Optional[bool] = False
    trail_sl_only_after_move_to_cost: Optional[bool] = False

    # —— Core / execution ——
    legs_execution: Optional[str] = "Parallel"
    on_leg_fail: Optional[str] = "ExitPlacedLegs"
    default_lots: Optional[int] = 1
    strike_selection: Optional[str] = "Relative"
    underlying: Optional[str] = "Spot"
    price_type: Optional[str] = "LTP"
    start_time: Optional[str] = "09:20:00"
    end_time: Optional[str] = "15:20:00"
    sqoff_time: Optional[str] = "15:25:00"
    entry_order_type: Optional[str] = "MARKET"
    exit_order_type: Optional[str] = "MARKET"
    execution_mode: Optional[str] = "Manual"

    # —— Leg-level defaults ——
    target_type: Optional[str] = "Premium"
    target_value: Optional[str] = "65%"
    sl_type: Optional[str] = "Premium"
    sl_value: Optional[str] = "125%"
    on_target: Optional[str] = "SqOff_Current_Portfolio"
    on_sl: Optional[str] = "SqOff_Current_Portfolio"
    leg_wait_and_trade: Optional[str] = None  # e.g. "-1%" applied to all non-hedge legs

    # —— Combined target / SL ——
    combined_target_type: Optional[str] = "None"
    combined_target_value: Optional[str] = None
    combined_on_target: Optional[str] = "None"
    combined_sl_type: Optional[str] = "None"
    combined_sl_value: Optional[str] = None
    combined_on_sl: Optional[str] = "None"

    # —— Wait & trade / timing ——
    combined_wait_and_trade: Optional[str] = None
    force_other_legs_on_wt: Optional[bool] = False
    delay_between_legs_seconds: Optional[float] = 0.0
    execute_legs_delay_seconds: Optional[float] = 0.0
    trail_wait_and_trade: Optional[bool] = False

    # —— Dynamic hedge (BUY far OTM, low premium) ——
    dynamic_hedge_enabled: Optional[bool] = False
    hedge_min_distance: Optional[int] = 10  # strikes from ATM
    hedge_max_distance: Optional[int] = 40
    hedge_max_premium: Optional[float] = 5.0
    hedge_unsatisfied_action: Optional[str] = "StopPortfolio"  # StopPortfolio | ContinueWithoutHedge
    hedge_prefer_side: Optional[str] = "OTM"  # ITM | OTM | BOTH

    # —— Range / extra ——
    range_breakout_enabled: Optional[bool] = False

    # —— Other / reexecute / monitoring ——
    reexecute_count: Optional[int] = 3
    order_slicing: Optional[str] = "NotReqd"
    straddle_width_multiplier: Optional[float] = None
    on_target_action_on: Optional[str] = "OnTarget_N_Trailing_Both"
    on_sl_action_on: Optional[str] = "OnSL_N_Trailing_Both"
    portfolio_reexec_safety_seconds: Optional[float] = 5.0
    leg_reexec_safety_seconds: Optional[float] = 3.0
    leg_tgt_monitoring: Optional[str] = "Realtime"
    leg_sl_monitoring: Optional[str] = "Realtime"
    combined_monitoring: Optional[str] = "Realtime"
    exit_sell_trades_first: Optional[bool] = True
    on_complete_reexecute: Optional[bool] = False


class StrategyTag(BaseModel):
    name: str
    max_profit: Optional[float] = None
    max_loss: Optional[float] = None
    profit_lock: ProfitLockTrail = Field(default_factory=ProfitLockTrail)
    users: list[str] = Field(default_factory=lambda: ["SIMULATOR"])
    retry_count: int = 3
    retry_delay_seconds: float = 1.0
    hold_sell_seconds: float = 0.0
    enabled: bool = True
    pnl: float = 0.0
    # Group defaults — edit once, apply to all portfolios with this tag
    defaults: StrategyGroupDefaults = Field(default_factory=StrategyGroupDefaults)


class UserAccount(BaseModel):
    id: str = Field(default_factory=_id)
    name: str = "Simulator"
    broker: str = "SIMULATOR"
    qty_multiplier: float = 1.0
    max_profit: Optional[float] = None
    max_loss: Optional[float] = None
    profit_lock: ProfitLockTrail = Field(default_factory=ProfitLockTrail)
    enabled: bool = True
    logged_in: bool = True
    pnl: float = 0.0


class Instrument(BaseModel):
    exchange: Exchange
    symbol: str
    trading_symbol: str
    token: str
    instrument_type: str  # CE, PE, FUT, INDEX
    expiry: Optional[date] = None
    strike: Optional[float] = None
    lot_size: int = 1
    tick_size: float = 0.05
    freeze_qty: int = 1800


class Quote(BaseModel):
    token: str
    trading_symbol: str
    ltp: float
    bid: float
    ask: float
    bid_qty: int = 0
    ask_qty: int = 0
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    close: float = 0.0
    volume: int = 0
    oi: int = 0
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    depth_bids: list[float] = Field(default_factory=list)
    depth_asks: list[float] = Field(default_factory=list)


class Greeks(BaseModel):
    delta: float = 0.0
    gamma: float = 0.0
    theta: float = 0.0
    vega: float = 0.0
    iv: float = 0.0
    theoretical: float = 0.0


class MarketSnapshot(BaseModel):
    underlying: str
    exchange: Exchange
    spot: float
    future: float
    day_open: float
    prev_close: float
    prev_high: float
    prev_low: float
    quotes: dict[str, Quote] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class PartEntryExitRequest(BaseModel):
    portfolio_id: str
    leg_id: Optional[int] = None  # None = all active legs
    value: str  # "1" or "50%"
    action: str  # "entry" | "exit"


class PositionActionRequest(BaseModel):
    """Quick actions on an open position (SIM engine leg or LIVE broker net)."""

    action: str  # buy | sell | part_exit | part_entry | squareoff | roll
    trading_symbol: str
    portfolio_id: Optional[str] = None
    leg_id: Optional[int] = None
    value: str = "100%"  # lots ("1") or percent ("50%")
    exchange: Optional[str] = None
    exchange_instrument_id: Optional[int] = None
    transaction: Optional[str] = None  # current position side BUY/SELL
    product: Optional[str] = "NRML"
    option_type: Optional[str] = None
    strike: Optional[float] = None
    expiry: Optional[str] = None  # ISO date of current leg
    # closer_atm | farther_atm (next_expiry removed from UI)
    roll_mode: Optional[str] = "closer_atm"
    steps: int = 1  # strike steps toward/away from ATM (1..5)
    dry_run: bool = False  # preview only — no orders


class PortfolioCloneRequest(BaseModel):
    symbol: Optional[str] = None  # retarget to another index/script
    name: Optional[str] = None
    strategy_tag: Optional[str] = None
    apply_group_defaults: bool = True


class QuickTradeLeg(BaseModel):
    trading_symbol: str
    transaction: str  # BUY | SELL
    option_type: str  # CE | PE
    strike: float
    lots: int = 1
    exchange_instrument_id: Optional[int] = None
    exchange: Optional[str] = None


class QuickTradeRequest(BaseModel):
    """Place one or more option legs from the Option Chain (SIM or LIVE)."""

    symbol: str
    expiry: str  # ISO date
    legs: list[QuickTradeLeg]
    lot_multiplier: int = 1  # multiplies each leg.lots
    product: str = "NRML"


class ApiResponse(BaseModel):
    ok: bool = True
    message: str = ""
    data: Any = None